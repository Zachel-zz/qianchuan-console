"""直播场次只读探针（不改库、不建表、不触发同步、不改配置）。

背景：官方核实 report/live_room/analysis/get 属巨量引擎接口，千川应用无权限（40002）。
场次发现已切换 today_live/room/get；本探针用于实测今日场次、历史回溯能力与 B 场次指标。

探测内容（逐账户）：
1. 授权抖音号（QianchuanSource.fetch_aweme_authorized，只读）；
2. today_live/room/get：逐抖音号跑 3 次（room_status=LIVING / ad_status=DELIVERY_OK / 不过滤），
   打印请求参数、code/message、行数、每行原始字段与实际返回字段名；
   stat_cost 是标准推广口径，全域账户可能为 0，脚本只做参考，不作为本场消耗结论；
3. today_live/room/detail/get：对每个 room_id 打实际开播/结束/状态，与列表 start_time 算秒差；
4. date_time 历史回溯实测：T-1 / T-7 / T-30 / T-180 是否有场次；
5. B uni_promotion/dimension_data/room/get：对今天 / T-1 / T-7 的 room_id 逐个调用，
   今天在播场次 start_time 用 detail 实际开播，逐场分类 no_rows / zero_cost / nonzero，
   三项指标单位元；并在能读到本地 SQLite 时并排打印同场次快照差分估算；
   另对固定历史场次（7720982503498435362，12-19）跑 data_period 三档
   （ALL_DATA / OVER_ALL_DATA / UNI_DATA），打印是否被接受、行数、三项指标；
   并对 T-1 / T-7 的场次再各跑三档（最多 4 场），判断「换分区值历史场次是否有值」；
6. report/uni_promotion/config/get：逐 topic 传 data_topics（OVERALL_ROI_* 五个），
   紧凑打印 dimensions（是否含 room_id）/ metrics（名称/单位）/ query_limit；
   被拒的 topic 打印 code/message 后继续，不当成「不支持 room 维度」；
7. report/uni_promotion/data/get 替代路径：若某 topic 声明了 room_id，用
   dimensions=[room_id] + 显式 data_period 按场次窗口拉一次，看能否拿到非 0 消耗；
8. report/live/get：今日直播日聚合，只请求最小字段 stat_cost；data={} 就写「今日无返回」；
9. report/today_live/room/config|data/get：config 用 data_topics（JSON 数组）并紧凑打印声明
   （不打印 filter_config，避免截断）；data 用 data_topic 分别调
   ROOM_FLOW_PERFORMANCE / ROOM_PRODUCT_LIST，补 order_by（两种形状都试并打印被接受的）、
   page/page_size，metrics 只取 config 声明里存在的字段；
10. 本地 live_cost_snapshots / dim_live_room_session / 最后一条 DELIVERY_OK 并排比较；
11. 汇总表 + 结尾「结论」：历史回溯 / B（含三档 data_period）/ 大屏指标 /
    uni_promotion room 维度 / report/live 都带行数、code、字段值依据，
    不用 0 推断字段错误，也不因「文档没写」推断平台不支持。

用法（在仓库根目录）：
    探测直播场次.bat
    探测直播场次.bat --advertiser-id 1772821825448963
    探测直播场次.bat --advertiser-id 1772821825448963 --no-b

缺 token 时会提示去 backend/.env 配置 QC_ACCESS_TOKEN（或完成千川授权写入 credentials）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.datasource.auth import resolve_access_token  # noqa: E402
from app.datasource.qianchuan import QianchuanSource  # noqa: E402
from app.models.advertising import Advertiser  # noqa: E402
from app.models.live import LiveCostSnapshot, LivePlanStatusEvent  # noqa: E402
from app.models.live_analysis import DimLiveRoomSession  # noqa: E402
from app.services import live_analysis_service as svc  # noqa: E402
from app.services import live_audience_service, material_board_service  # noqa: E402

RAW_LIMIT = 2000  # 原始 JSON 只打印前 2000 字符，方便直接复制
DELIVERY_OK = "DELIVERY_OK"

# 官方文档：/open_api/v1.0/qianchuan/today_live/room/get/
TODAY_LIVE_LIST_PATH = "/open_api/v1.0/qianchuan/today_live/room/get/"
# 官方文档：/open_api/v1.0/qianchuan/today_live/room/detail/get/
TODAY_LIVE_DETAIL_PATH = "/open_api/v1.0/qianchuan/today_live/room/detail/get/"
# 官方文档：/open_api/v1.0/qianchuan/report/live/get/（金额单位：千分之一分）
REPORT_LIVE_PATH = "/open_api/v1.0/qianchuan/report/live/get/"
# 今日场次数据看板：用于今日本场消耗 / GMV / ROI
TODAY_ROOM_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/config/get/"
TODAY_ROOM_DATA_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/data/get/"
# 合法 topic：ROOM_TRADE_PERFORMANCE 不在官方枚举里（会报 40000），已删除
TODAY_ROOM_TOPICS = ("ROOM_FLOW_PERFORMANCE", "ROOM_PRODUCT_LIST")
# 千川风格：config 用 data_topics（JSON 字符串数组），data 用 data_topic（单个）
TODAY_ROOM_CONFIG_TOPICS = ["ROOM_FLOW_PERFORMANCE", "ROOM_PRODUCT_LIST"]
# 直播间数据看板 data/get 的必填/常用参数（按千川 report 接口风格补齐）
TODAY_ROOM_DIMENSIONS = ["room_id"]
TODAY_ROOM_METRICS = [
    "stat_cost",
    "stat_cost_for_roi2",
    "total_pay_order_gmv_for_roi2",
    "total_prepay_and_pay_order_roi2",
]
TODAY_ROOM_FILTERS: list[dict] = []
# order_by 形状官方没写清：先试千川常见的数组对象，被参数错误拒绝再试字段名字符串
ORDER_BY_SHAPES = (
    ("数组对象", lambda field: json.dumps([{"type": 2, "field": field}])),
    ("字段名字符串", lambda field: field),
)
# 全域推广配置：用来核对 room 维度到底声明了哪些消耗字段
UNI_PROMOTION_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/config/get/"
# 全域推广数据：若某个 topic 声明了 room_id 维度，用这条路径按 room 拉一次
UNI_PROMOTION_DATA_PATH = material_board_service.DATA_PATH
UNI_CONFIG_TOPICS = (
    "OVERALL_ROI_LIVE_AWEME",
    "OVERALL_ROI_LIVE_MATERIAL_LIVE",
    "OVERALL_ROI_LIVE_MATERIAL_VIDEO",
    "OVERALL_ROI_PRODUCT_PROJECT",
    "OVERALL_ROI_PRODUCT_PRODUCT",
)
# B 排查覆盖今天 / 昨天 / 7 天前
B_DIAG_DAYS = (0, 1, 7)
B_METRIC_FIELDS = (
    "stat_cost_for_roi2",
    "total_pay_order_gmv_for_roi2",
    "total_prepay_and_pay_order_roi2",
)
# 用户实测有真实花费、但 B 三项全 0 的历史场次（12-19 晚场，本地估算 2664.59 元）
B_DATA_PERIOD_TARGET_ROOM = "7720982503498435362"
# data_period 三档实测：确认「是否分区/分区值选错」导致的 0
B_DATA_PERIODS = ("ALL_DATA", "OVER_ALL_DATA", "UNI_DATA")
# 按 room 拉数时优先尝试的消耗/GMV/ROI 字段名（最终以 config 声明为准）
COST_METRIC_CANDIDATES = (
    "stat_cost",
    "stat_cost_for_roi2",
    "stat_cost_for_overall_roi2",
    "total_pay_order_gmv_for_roi2",
    "total_pay_order_gmv_include_coupon_for_roi2",
    "total_prepay_and_pay_order_roi2",
)

TODAY_LIVE_FIELDS = [
    "room_id",
    "room_status",
    "start_time",
    "end_time",
    "room_delivery",
    "stat_cost",
    "luban_live_pay_order_gmv",
    "ad_live_prepay_and_pay_order_gmv_roi",
    "luban_live_pay_order_count",
    "live_order_settle_amount_14d",
    "ad_live_order_settle_roi_14d",
]
TODAY_LIVE_RUNS = [
    ("room_status=LIVING", {"room_status": "LIVING"}),
    ("ad_status=DELIVERY_OK", {"ad_status": DELIVERY_OK}),
    ("不过滤", {}),
]
REPORT_LIVE_FIELDS = ["stat_cost"]


def _dump(payload, limit: int = RAW_LIMIT) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... （已截断，原始共 {len(text)} 字符）"


def _parse_bj(text) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _raw(value):
    """打印接口原值：不做单位换算，缺字段显式标注。"""
    return "（无该字段）" if value is None else value


def _num(value) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _cost_candidates(value) -> str:
    """today_live 金额未标单位：原值 / ÷100 / ÷100000 三种候选一起打印。"""
    number = _num(value)
    if number is None:
        return "（无该字段）"
    return (
        f"原值={number} / ÷100={round(number / 100, 4)} "
        f"/ ÷100000={round(number / 100000, 6)}"
    )


def _sqlite_path() -> Path | None:
    url = settings.database_url
    if not url.startswith("sqlite:///"):
        return None
    raw = url[len("sqlite:///") :]
    if raw.startswith(":memory:"):
        return None
    path = Path(raw)
    return path if path.is_absolute() else (BACKEND_DIR / raw).resolve()


def _open_db():
    """只读打开本地库：SQLite 文件不存在时直接跳过，避免创建空库文件。"""
    path = _sqlite_path()
    if path is not None and not path.exists():
        return None
    from app.db.session import SessionLocal

    return SessionLocal()


def _local_sessions(db, advertiser_id: str, day: date) -> list[DimLiveRoomSession]:
    if db is None:
        return []
    return list(
        db.scalars(
            select(DimLiveRoomSession)
            .where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.stat_date == day,
            )
            .order_by(DimLiveRoomSession.room_start_at)
        ).all()
    )


def _last_delivery_ok(db, advertiser_id: str) -> LivePlanStatusEvent | None:
    if db is None:
        return None
    return db.scalars(
        select(LivePlanStatusEvent)
        .where(
            LivePlanStatusEvent.advertiser_id == advertiser_id,
            LivePlanStatusEvent.status == DELIVERY_OK,
            LivePlanStatusEvent.is_baseline.is_(False),
        )
        .order_by(LivePlanStatusEvent.observed_at.desc(), LivePlanStatusEvent.id.desc())
    ).first()


def _account_cost_today(db, advertiser_id: str, day: date) -> LiveCostSnapshot | None:
    """本地账户当日累计消耗（scope=account 的最新一张快照）。"""
    if db is None:
        return None
    return db.scalars(
        select(LiveCostSnapshot)
        .where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == "account",
            LiveCostSnapshot.stat_date == day,
        )
        .order_by(LiveCostSnapshot.captured_at.desc(), LiveCostSnapshot.id.desc())
    ).first()


def _fetch_paged(path: str, params: dict, token: str, rows_key: str) -> tuple[list[dict], dict]:
    """分页取列表（只读）：返回行与「请求/返回摘要」，便于原样打印。"""
    rows: list[dict] = []
    pages: list[dict] = []
    for page in range(1, 6):
        query = dict(params, page=page, page_size=100)
        body, error = material_board_service._get(path, query, token, retries=1, ttl=0)
        if body is None:
            pages.append({"params": query, "error": error or "未知错误"})
            break
        data = body.get("data") or {}
        page_rows = data.get(rows_key) or []
        pages.append(
            {
                "params": query,
                "code": body.get("code"),
                "message": body.get("message"),
                "count": len(page_rows),
                "response": body,
            }
        )
        rows.extend(item for item in page_rows if isinstance(item, dict))
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if len(page_rows) < 100 or page >= total_page:
            break
    return rows, {"pages": pages, "count": len(rows)}


def _print_today_live(advertiser_id: str, aweme_ids: list[str], day: date, token: str) -> dict:
    """today_live/room/get 三种过滤各跑一遍（逐抖音号）。"""
    out = {"rows": [], "livingIds": [], "deliveryOkIds": [], "dup": []}
    seen_run: dict[str, list[str]] = {}
    for label, filters in TODAY_LIVE_RUNS:
        for aweme_id in aweme_ids:
            params = {
                "advertiser_id": advertiser_id,
                "aweme_id": aweme_id,
                "date_time": day.isoformat(),
                "fields": json.dumps(TODAY_LIVE_FIELDS),
            }
            params.update(filters)
            print(f"\n--- today_live/room/get  {label}  aweme_id={aweme_id} ---")
            print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
            rows, meta = _fetch_paged(TODAY_LIVE_LIST_PATH, params, token, "room_list")
            for page in meta["pages"]:
                if "error" in page:
                    print(f"调用失败：{page['error']}")
                else:
                    print(f"code={page['code']} message={page['message']} 行数={page['count']}")
            for row in rows:
                print(
                    "  room_id={} room_status={} start_time={} end_time={} room_delivery={}".format(
                        _raw(row.get("room_id")),
                        _raw(row.get("room_status")),
                        _raw(row.get("start_time")),
                        _raw(row.get("end_time")),
                        _raw(row.get("room_delivery")),
                    )
                )
                print(
                    "    stat_cost(标准口径，全域账户可能为 0，仅参考)={} | luban_live_pay_order_gmv={} "
                    "| ad_live_prepay_and_pay_order_gmv_roi={} "
                    "| luban_live_pay_order_count={} "
                    "| live_order_settle_amount_14d={} | ad_live_order_settle_roi_14d={}".format(
                        _cost_candidates(row.get("stat_cost")),
                        _raw(row.get("luban_live_pay_order_gmv")),
                        _raw(row.get("ad_live_prepay_and_pay_order_gmv_roi")),
                        _raw(row.get("luban_live_pay_order_count")),
                        _raw(row.get("live_order_settle_amount_14d")),
                        _raw(row.get("ad_live_order_settle_roi_14d")),
                    )
                )
                # 平台实际返回了哪些字段：用来判断是不是字段名不对（0/缺失 ≠ 没有数据）
                print(
                    "    实际返回字段：{}".format(
                        ", ".join(sorted(str(key) for key in row.keys()))
                    )
                )
            if meta["pages"]:
                print("原始返回（前 2000 字符）：")
                print(_dump(meta["pages"]))
            out["rows"].extend(rows)
            for row in rows:
                room_id = str(row.get("room_id") or "")
                if str(row.get("room_status") or "").upper() == "LIVING" and room_id:
                    seen_run.setdefault(room_id, []).append(label)
                    if label == "room_status=LIVING":
                        out["livingIds"].append(room_id)
                    if label == "ad_status=DELIVERY_OK":
                        out["deliveryOkIds"].append(room_id)
    out["livingIds"] = list(dict.fromkeys(out["livingIds"]))
    out["deliveryOkIds"] = list(dict.fromkeys(out["deliveryOkIds"]))
    out["dup"] = [room for room, labels in seen_run.items() if len(set(labels)) > 1]
    # 三个过滤会重复返回同一场：按 room_id 去重，避免 detail/汇总重复取数
    deduped: dict[str, dict] = {}
    for row in out["rows"]:
        room_id = str(row.get("room_id") or "")
        if room_id and room_id not in deduped:
            deduped[room_id] = row
    out["rows"] = list(deduped.values())
    return out


def _print_details(advertiser_id: str, rows: list[dict], token: str) -> dict:
    """today_live/room/detail/get：实际开播/结束/状态，并与列表 start_time 算秒差。"""
    list_start = {
        str(row.get("room_id") or ""): str(row.get("start_time") or "")
        for row in rows
        if row.get("room_id")
    }
    details: dict[str, dict] = {}
    for room_id, start_text in list_start.items():
        print(f"\n--- today_live/room/detail/get  room_id={room_id} ---")
        params = {"advertiser_id": advertiser_id, "room_id": room_id}
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            TODAY_LIVE_DETAIL_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            continue
        data = body.get("data") or {}
        print(f"code={body.get('code')} message={body.get('message')}")
        print(
            "  room_status={} start_time(实际开播)={} end_time={} room_delivery={}".format(
                _raw(data.get("room_status")),
                _raw(data.get("start_time")),
                _raw(data.get("end_time")),
                _raw(data.get("room_delivery")),
            )
        )
        detail_start = _parse_bj(data.get("start_time"))
        list_dt = _parse_bj(start_text)
        diff_seconds = None
        if detail_start and list_dt:
            diff_seconds = int((detail_start - list_dt).total_seconds())
        print(
            "  与列表 start_time 并排：列表={} 实际={} 相差={}".format(
                start_text or "（无）",
                str(data.get("start_time") or "（无）"),
                "（无法解析）" if diff_seconds is None else f"{diff_seconds} 秒",
            )
        )
        print("原始返回（前 2000 字符）：")
        print(_dump(body))
        details[room_id] = {
            "start": str(data.get("start_time") or ""),
            "end": str(data.get("end_time") or ""),
            "status": str(data.get("room_status") or ""),
            "listStart": start_text,
            "diffSeconds": diff_seconds,
        }
    return details


def _field_items(value):
    """config 里的 dimensions/metrics 可能是列表，也可能是 {field: {...}} 字典。"""
    if isinstance(value, dict):
        if isinstance(value.get("field_list"), list):
            value = value["field_list"]
        else:
            for key, item in value.items():
                if isinstance(item, dict):
                    merged = {"field": item.get("field") or key}
                    merged.update(item)
                    yield merged
                else:
                    yield {"field": str(key), "name": ""}
            return
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                yield item
            elif item:
                yield {"field": str(item), "name": ""}


def _compact_decl(node: dict) -> dict:
    """紧凑提取声明：dimensions 的 field/name、metrics 的 field/name/unit、query_limit。"""
    dimensions = []
    for item in _field_items(node.get("dimensions") or node.get("dimension_list") or []):
        field = str(item.get("field") or item.get("name") or "").strip()
        if not field:
            continue
        dimensions.append(
            {"field": field, "name": str(item.get("name") or item.get("desc") or "")}
        )
    metrics = []
    for item in _field_items(
        node.get("metrics") or node.get("metric_list") or node.get("fields") or []
    ):
        field = str(item.get("field") or item.get("name") or item.get("metric") or "").strip()
        if not field:
            continue
        metrics.append(
            {
                "field": field,
                "name": str(item.get("name") or item.get("desc") or ""),
                "unit": str(item.get("unit") or item.get("unit_name") or ""),
            }
        )
    return {
        "dimensions": dimensions,
        "metrics": metrics,
        "queryLimit": _raw(node.get("query_limit")),
    }


def _walk_topic_nodes(node):
    """递归找带 data_topic/topic 且声明了 dimensions/metrics 的节点。"""
    if isinstance(node, dict):
        topic = node.get("data_topic") or node.get("topic")
        if topic and (
            node.get("dimensions")
            or node.get("dimension_list")
            or node.get("metrics")
            or node.get("metric_list")
        ):
            yield str(topic), node
        for value in node.values():
            yield from _walk_topic_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_topic_nodes(item)


def _print_compact_topics(declared: dict[str, dict]) -> None:
    """紧凑打印每个 topic 的声明，避免 filter_config.range_values 把输出截断。"""
    if not declared:
        print("  未解析到 data_topic 声明（下面只打印顶层结构）")
        return
    for topic, compact in declared.items():
        dims = "，".join(
            "{}({})".format(item["field"], item["name"]) if item["name"] else item["field"]
            for item in compact["dimensions"]
        ) or "（未声明）"
        metrics = "，".join(
            "{}{}".format(item["field"], f"[{item['unit']}]" if item["unit"] else "[单位未声明]")
            + (f"({item['name']})" if item["name"] and item["name"] != item["field"] else "")
            for item in compact["metrics"]
        ) or "（未声明）"
        print(f"  [{topic}] query_limit={compact['queryLimit']}")
        print(f"    dimensions: {dims}")
        print(f"    metrics: {metrics}")


def _rows_of(body: dict) -> list[dict]:
    """报表返回行：data.rows / data.list / data 本身是汇总行。"""
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    rows = data.get("rows") or data.get("list")
    if isinstance(rows, list):
        return [item for item in rows if isinstance(item, dict)]
    # 只带分页信息、没有任何行的 data 不算汇总行
    if data and not ({"page_info", "total_page"} & set(data.keys())):
        return [data]
    return []


def _get_with_order_by(
    path: str, params: dict, token: str, order_field: str
) -> tuple[dict | None, str, str, dict]:
    """order_by 形状未写清：数组对象 / 字段名字符串两种都试。

    返回 (body, error, 被接受的形状, 实际发送的参数)。
    非参数类错误（网络/权限）不再换形状，避免放大请求。
    """
    last_error = ""
    last_shape = ""
    last_params: dict = dict(params)
    for shape, render in ORDER_BY_SHAPES:
        attempt = dict(params)
        attempt["order_by"] = render(order_field)
        body, error = material_board_service._get(
            path, attempt, token, retries=1, ttl=0
        )
        if body is not None:
            return body, "", shape, attempt
        last_error, last_shape, last_params = str(error or ""), shape, attempt
        if not any(
            token_text in last_error
            for token_text in ("400153", "order_by", "参数", "parameter")
        ):
            break
    return None, last_error, last_shape, last_params


def _print_today_room_report(advertiser_id: str, room_id: str, token: str, day: date) -> dict:
    """report/today_live/room/{config,data}/get：今日本场指标可用性。

    config 用 data_topics（JSON 数组）并紧凑打印声明（不打印 filter_config）；
    data 用 data_topic（单个）+ dimensions/metrics/filters/时间窗/page/page_size，
    order_by 两种形状都试并打印被接受的形状；metrics 优先用 config 声明里存在的字段。
    """
    out = {
        "roomId": room_id,
        "available": False,
        "field": "",
        "cost": "",
        "message": "",
        "configCode": None,
        "configMessage": "",
        "declared": {},
        "topics": [],
    }
    start_text = f"{day.isoformat()} 00:00:00"
    end_text = svc.bj_now().strftime("%Y-%m-%d %H:%M:%S")
    config_params = {
        "advertiser_id": advertiser_id,
        "room_id": room_id,
        # 千川风格：数组用 JSON 字符串传，字段名是复数 data_topics
        "data_topics": json.dumps(TODAY_ROOM_CONFIG_TOPICS),
    }
    print(f"\n--- report/today_live/room/config/get  room_id={room_id} ---")
    print(f"请求参数：{json.dumps(config_params, ensure_ascii=False)}")
    config_body, config_error = material_board_service._get(
        TODAY_ROOM_CONFIG_PATH, config_params, token, retries=1, ttl=0
    )
    if config_body is None:
        print(f"调用失败：{config_error or '未知错误'}")
        out["message"] = config_error or ""
    else:
        out["configCode"] = config_body.get("code")
        out["configMessage"] = str(config_body.get("message") or "")
        print(f"code={out['configCode']} message={out['configMessage']}")
        declared: dict[str, dict] = {}
        for topic, node in _walk_topic_nodes(config_body.get("data") or config_body):
            if topic not in declared:
                declared[topic] = _compact_decl(node)
        out["declared"] = declared
        if declared:
            print("config 声明（紧凑，只打 dimensions/metrics/query_limit）：")
            _print_compact_topics(declared)
        else:
            data = config_body.get("data")
            keys = sorted(str(key) for key in data.keys()) if isinstance(data, dict) else []
            print(f"  未解析到 data_topic 声明；data 顶层 keys={keys}")
            print("  原始返回（前 1500 字符，仅用于排查结构）：")
            print(_dump(config_body, 1500))
    for topic in TODAY_ROOM_TOPICS:
        compact = out["declared"].get(topic) or {}
        declared_metrics = [
            str(item.get("field") or "") for item in compact.get("metrics") or []
        ]
        metrics = [field for field in TODAY_ROOM_METRICS if field in declared_metrics]
        metric_source = "config 声明"
        if not metrics:
            # 声明里没有我们的候选字段（或没解析到声明）：退回候选清单，并明确标注
            metrics = list(TODAY_ROOM_METRICS)
            metric_source = "config 未声明/未解析到候选字段，退回候选清单"
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "data_topic": topic,
            "dimensions": json.dumps(TODAY_ROOM_DIMENSIONS),
            "metrics": json.dumps(metrics),
            "filters": json.dumps(TODAY_ROOM_FILTERS),
            "start_time": start_text,
            "end_time": end_text,
            "page": 1,
            "page_size": 10,
        }
        print(f"\n--- report/today_live/room/data/get  data_topic={topic} ---")
        print(f"metrics 来源：{metric_source}；metrics={metrics}")
        body, error, shape, sent = _get_with_order_by(
            TODAY_ROOM_DATA_PATH,
            params,
            token,
            metrics[0] if metrics else "stat_cost",
        )
        print(f"order_by 形状={shape or '未试成'}；实际请求参数：{json.dumps(sent, ensure_ascii=False)}")
        info = {
            "topic": topic,
            "code": None,
            "message": "",
            "rows": 0,
            "fields": [],
            "positive": False,
            "positiveField": "",
            "positiveValue": "",
            "metrics": metrics,
            "metricSource": metric_source,
            "orderByShape": shape,
            "accepted": False,
        }
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            info["message"] = error or ""
            out["message"] = error or out["message"]
            out["topics"].append(info)
            continue
        info["code"] = body.get("code")
        info["message"] = str(body.get("message") or "")
        info["accepted"] = int(body.get("code") or 0) == 0
        print(f"code={info['code']} message={info['message']}")
        rows = _rows_of(body)
        info["rows"] = len(rows)
        print(f"返回行数={len(rows)}")
        for row in rows[:3]:
            if not isinstance(row, dict):
                continue
            fields = sorted(str(key) for key in row.keys())
            info["fields"] = fields
            print("  字段名：{}".format(", ".join(fields)))
            print("  数据：{}".format(_dump(row, 1500)))
            for field in (
                "stat_cost",
                "stat_cost_for_roi2",
                "luban_live_pay_order_gmv",
                "total_pay_order_gmv_for_roi2",
                "ad_live_prepay_and_pay_order_gmv_roi",
                "total_prepay_and_pay_order_roi2",
            ):
                value = _num(row.get(field))
                if value is not None and value > 0 and not info["positive"]:
                    info.update(
                        {"positive": True, "positiveField": field, "positiveValue": value}
                    )
        print("原始返回（前 3000 字符）：")
        print(_dump(body, 3000))
        out["topics"].append(info)
        if info["positive"] and not out["available"]:
            out["available"] = True
            out["field"] = info["positiveField"]
            out["cost"] = info["positiveValue"]
    evidence = "；".join(
        "{}: code={} 行数={} {}".format(
            item["topic"],
            item["code"] if item["code"] is not None else "调用失败",
            item["rows"],
            "命中 {}={}".format(item["positiveField"], item["positiveValue"])
            if item["positive"]
            else "无 >0 指标（{}）".format(item["message"] or "字段缺失或全 0"),
        )
        for item in out["topics"]
    )
    print(
        "\n今日场次指标结论：{}（依据：{}）".format(
            f"可用，字段 {out['field']}={out['cost']}"
            if out["available"]
            else "未拿到可用指标",
            evidence or "无返回",
        )
    )
    return out


def _print_report_live(advertiser_id: str, aweme_ids: list[str], day: date, token: str) -> dict:
    """report/live/get：今日直播日聚合，只请求最小字段 stat_cost。

    该接口此前的 fields 可能不被接受：这次只传 stat_cost，若仍 data={} 就明确写
    「该接口今日无返回」，不再猜其他字段。
    """
    out: dict = {}
    for aweme_id in aweme_ids:
        params = {
            "advertiser_id": advertiser_id,
            "aweme_id": aweme_id,
            "start_time": f"{day.isoformat()} 00:00:00",
            "end_time": f"{day.isoformat()} 23:59:59",
            "fields": json.dumps(REPORT_LIVE_FIELDS),
            "stats_authority": "CURRENT",
        }
        print(f"\n--- report/live/get 今日直播日聚合（最小字段）  aweme_id={aweme_id} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(REPORT_LIVE_PATH, params, token, retries=1, ttl=0)
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            continue
        data = body.get("data") or {}
        print(f"code={body.get('code')} message={body.get('message')}")
        out["code"] = body.get("code")
        out["message"] = str(body.get("message") or "")
        if not data:
            print("  data={} → 该接口今日无返回（fields 只用 stat_cost）")
            out["empty"] = True
            continue
        out["empty"] = False
        print(f"  stat_cost={_cost_candidates(data.get('stat_cost'))}")
        print("原始返回（前 1200 字符）：")
        print(_dump(body, 1200))
        out.update(data if isinstance(data, dict) else {})
    return out


def _print_unit_compare(
    db, advertiser_id: str, day: date, live_rows: list[dict], report_live: dict
) -> None:
    """today_live stat_cost 三种换算 vs 本地账户累计消耗 / 本地场次，并排打印。"""
    print("\n--- 单位对比（today_live stat_cost vs 本地） ---")
    sample = None
    for row in live_rows:
        if _num(row.get("stat_cost")) is not None:
            sample = row
            break
    if sample is None:
        print("today_live 未返回可供对比的 stat_cost")
    else:
        print(
            "today_live 场 stat_cost（room_id={}）：{}".format(
                sample.get("room_id"), _cost_candidates(sample.get("stat_cost"))
            )
        )
    if report_live:
        print(f"report/live/get 今日 stat_cost：{_cost_candidates(report_live.get('stat_cost'))}")
    snapshot = _account_cost_today(db, advertiser_id, day)
    if snapshot is None:
        print("本地 live_cost_snapshots 今日账户累计：无记录")
    else:
        print(
            "本地 live_cost_snapshots 今日账户累计：cost={} captured_at={} stat_date={}".format(
                round(float(snapshot.cost or 0), 2),
                svc.bj_text(snapshot.captured_at),
                snapshot.stat_date,
            )
        )
    local_rows = _local_sessions(db, advertiser_id, day)
    if not local_rows:
        print("本地 dim_live_room_session 今日：无记录")
    else:
        print(
            "本地 dim_live_room_session 今日：{} 场 {}".format(
                len(local_rows),
                [
                    (row.room_id, svc.bj_text(row.room_start_at), row.room_status)
                    for row in local_rows
                ],
            )
        )
    print(
        "提示：today_live 的 stat_cost 属标准推广口径，全域账户可能为 0，只做参考；"
        "本场消耗/GMV/ROI 以 B（dimension_data/room/get，单位元）为准；"
        "report/live/get 官方标注金额单位为「千分之一分」。"
    )


def _print_history_backfill(advertiser_id: str, aweme_ids: list[str], token: str) -> dict:
    """today_live/room/get 的 date_time 回溯实测：T-1 / T-7 / T-30 / T-180。

    能返回历史场次就说明可以用于历史列表；全 0 说明只能保留本地已观测记录。
    """
    today = svc.bj_now().date()
    out = {"supported": False, "probes": [], "rowsByOffset": {}}
    print("\n--- today_live/room/get date_time 历史回溯实测 ---")
    for offset in (1, 7, 30, 180):
        day = today - timedelta(days=offset)
        total = 0
        day_rows: list[dict] = []
        for aweme_id in aweme_ids:
            params = {
                "advertiser_id": advertiser_id,
                "aweme_id": aweme_id,
                "date_time": day.isoformat(),
                "fields": json.dumps(TODAY_LIVE_FIELDS),
            }
            print(f"\n--- 回溯 T-{offset}（{day}）aweme_id={aweme_id} ---")
            print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
            body, error = material_board_service._get(
                TODAY_LIVE_LIST_PATH, params, token, retries=1, ttl=0
            )
            if body is None:
                print(f"调用失败：{error or '未知错误'}")
                continue
            data = body.get("data") or {}
            rows = data.get("room_list") or []
            print(f"code={body.get('code')} message={body.get('message')} 返回场次数={len(rows)}")
            for row in rows[:3]:
                print(
                    "  room_id={} room_status={} start_time={} end_time={} room_delivery={}".format(
                        _raw(row.get("room_id")),
                        _raw(row.get("room_status")),
                        _raw(row.get("start_time")),
                        _raw(row.get("end_time")),
                        _raw(row.get("room_delivery")),
                    )
                )
            total += len(rows)
            for row in rows:
                if isinstance(row, dict):
                    row["_probe_day"] = day.isoformat()
                    day_rows.append(row)
            print("原始返回（前 2000 字符）：")
            print(_dump(body))
        if total:
            out["supported"] = True
        out["probes"].append({"offset": offset, "date": day.isoformat(), "rooms": total})
        out["rowsByOffset"][offset] = day_rows
    print(
        "\n历史回溯结论：{}".format(
            "支持，可用于历史场次列表"
            if out["supported"]
            else "不支持：历史场次只保留本地观测（无法回补）"
        )
    )
    return out


def _local_session_cost(db, advertiser_id: str, start_local: datetime, end_local: datetime) -> dict | None:
    """本地 live_cost_snapshots（scope=account 累计值）差分估算同场消耗。

    只读本地 SQLite；库/表/当天快照不存在时返回 None，由调用方说明跳过。
    """
    if db is None:
        return None
    start_utc = svc.to_utc(start_local)
    end_utc = svc.to_utc(end_local)
    rows = list(
        db.scalars(
            select(LiveCostSnapshot)
            .where(
                LiveCostSnapshot.advertiser_id == advertiser_id,
                LiveCostSnapshot.scope == "account",
                LiveCostSnapshot.stat_date == start_local.date(),
            )
            .order_by(LiveCostSnapshot.captured_at)
        ).all()
    )
    if not rows:
        return None
    base = None
    last = None
    for row in rows:
        if row.captured_at <= start_utc:
            base = row
        if row.captured_at <= end_utc:
            last = row
    if last is None:
        last = rows[-1]
    cost = float(last.cost or 0) - float(base.cost or 0) if base is not None else float(last.cost or 0)
    return {
        "cost": round(cost, 2),
        "rows": len(rows),
        "baseAt": svc.bj_text(base.captured_at) if base is not None else "",
        "lastAt": svc.bj_text(last.captured_at),
    }


def _print_uni_promotion_config(advertiser_id: str, token: str) -> dict:
    """report/uni_promotion/config/get：逐 topic 传 data_topics，紧凑打印声明。

    目的：确认 room 维度到底存在不存在、用了哪个消耗字段。
    - 每个 topic 单独请求：某个 topic 被拒只影响它自己，其余继续；
    - 只打印 dimensions（字段/名称、是否含 room_id）、metrics（字段/名称/单位）、
      query_limit，不打印 filter_config.range_values，避免输出被截断；
    - 某 topic 被拒时打印 code/message 后继续下一个，不据此推断「不支持」。
    """
    out = {
        "code": None,
        "message": "",
        "topics": [],
        # 声明了 room_id 维度的 topic（后续替代路径只用这些 topic）
        "roomTopics": [],
    }
    for topic in UNI_CONFIG_TOPICS:
        params = {"advertiser_id": advertiser_id, "data_topics": json.dumps([topic])}
        print(f"\n--- report/uni_promotion/config/get  data_topic={topic} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            UNI_PROMOTION_CONFIG_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            # 平台只认单数 data_topic 时再试一次（打印两种参数形状的证据）
            if "data_topic" in str(error or "") and "data_topics" not in str(error or ""):
                params = {"advertiser_id": advertiser_id, "data_topic": topic}
                print(f"改用单数参数重试：{json.dumps(params, ensure_ascii=False)}")
                body, error = material_board_service._get(
                    UNI_PROMOTION_CONFIG_PATH, params, token, retries=1, ttl=0
                )
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            out["topics"].append(
                {
                    "topic": topic,
                    "code": None,
                    "message": error or "",
                    "dimensions": [],
                    "metrics": [],
                    "queryLimit": "",
                    "hasRoomId": False,
                }
            )
            continue
        code = body.get("code")
        message = str(body.get("message") or "")
        out["code"] = out["code"] if out["code"] is not None else code
        print(f"code={code} message={message}")
        if int(code or 0) != 0:
            # 平台拒绝这个 topic：留原文，继续下一个，不当成「不支持 room 维度」
            out["topics"].append(
                {
                    "topic": topic,
                    "code": code,
                    "message": message,
                    "dimensions": [],
                    "metrics": [],
                    "queryLimit": "",
                    "hasRoomId": False,
                }
            )
            continue
        nodes = list(_walk_topic_nodes(body.get("data") or body))
        node = next((item for name, item in nodes if name == topic), None)
        if node is None and nodes:
            # 返回里没有同名 topic 时退回第一个声明节点，并在输出里写明
            print(f"  返回里没有同名 topic，按第一个声明节点解析（{nodes[0][0]}）")
            node = nodes[0][1]
        compact = _compact_decl(node) if node is not None else {
            "dimensions": [],
            "metrics": [],
            "queryLimit": "",
        }
        has_room = any(item["field"] == "room_id" for item in compact["dimensions"])
        dims_text = "，".join(
            "{}({})".format(item["field"], item["name"]) if item["name"] else item["field"]
            for item in compact["dimensions"]
        ) or "（未声明）"
        print(f"  dimensions（含 room_id={has_room}）：{dims_text}")
        print(f"  query_limit={compact['queryLimit']}")
        if compact["metrics"]:
            print("  metrics：")
            for item in compact["metrics"]:
                print(
                    "    {}  名称={}  单位={}".format(
                        item["field"],
                        item["name"] or "（未声明）",
                        item["unit"] or "（未声明）",
                    )
                )
        else:
            print("  metrics：（未声明）")
        out["topics"].append(
            {
                "topic": topic,
                "code": code,
                "message": message,
                "dimensions": compact["dimensions"],
                "metrics": compact["metrics"],
                "queryLimit": compact["queryLimit"],
                "hasRoomId": has_room,
            }
        )
        if has_room:
            out["roomTopics"].append(topic)
    if out["roomTopics"]:
        print(f"\n  uni_promotion 含 room_id 维度的 topic：{out['roomTopics']}")
    else:
        print(
            "\n  uni_promotion 这 {} 个 topic 的声明里没有 room_id 维度"
            "（各 topic 的 dimensions 见上；被拒的 topic 以 code/message 为准，"
            "不代表不支持）".format(len(UNI_CONFIG_TOPICS))
        )
    return out


def _print_b_metrics(db, advertiser_id: str, rooms: list[dict], token: str) -> dict:
    """B uni_promotion/dimension_data/room/get：逐场调用并分类 no_rows/zero_cost/nonzero。

    room_id 来自 today_live（今天/T-1/T-7）；今天在播场次 start 用 detail 实际开播。
    三项指标单位元，只按实际返回值判定，不用 0 推断不可用。
    """
    out = {
        "rooms": len(rooms),
        "ok": 0,
        "noRows": 0,
        "zeroCost": 0,
        "nonzero": 0,
        "cost": "",
        "gmv": "",
        "roi": "",
        "roomId": "",
        "details": [],
    }
    for item in rooms:
        room_id = str(item.get("room_id") or "").strip()
        if not room_id:
            continue
        day = item.get("day") or svc.bj_now().date()
        start_local = _parse_bj(item.get("start_time")) or datetime.combine(day, datetime.min.time())
        end_local = _parse_bj(item.get("end_time")) or svc.bj_now()
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": max(end_local, start_local).strftime("%Y-%m-%d %H:%M:%S"),
            "metrics": json.dumps(list(B_METRIC_FIELDS)),
            # 与业务链路一致：显式传整体数据口径，实测平台是否接受（拒绝则下面去掉重试）
            "data_period": settings.report_data_period,
            "order_field": "stat_cost_for_roi2",
            "order_type": "DESC",
            "page": 1,
            "page_size": 10,
        }
        print(f"\n--- B dimension_data/room  room_id={room_id}  date={day} ---")
        print(
            "开播时间来源：{}".format(
                "today_live/room/detail（实际开播）"
                if item.get("start_basis") == "platform_detail"
                else "today_live/room/get 列表 start_time（历史场次，未取 detail）"
            )
        )
        if str(item.get("status") or "").upper() in ("FINISH", "END", "PAUSE") and not item.get(
            "end_time"
        ):
            print(
                "注意：已结束场次没有平台 end_time，探针按 now 兜底仅用于看接口是否有值；"
                "业务链路会跳过不查（避免把后续场次算进本场）"
            )
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            svc.ROOM_METRICS_PATH, params, token, retries=1, ttl=0
        )
        if body is None and any(
            token_text in str(error or "")
            for token_text in ("400153", "参数", "parameter")
        ):
            # data_period 被平台按参数错误拒绝：去掉再试一次，结论里单独写明
            print(f"data_period={params.get('data_period')} 被平台拒绝：{error}")
            params.pop("data_period", None)
            print("已去掉 data_period 重试；结论里会标注该参数不被接受")
            body, error = material_board_service._get(
                svc.ROOM_METRICS_PATH, params, token, retries=1, ttl=0
            )
        detail = {
            "roomId": room_id,
            "day": str(day),
            "start": params["start_time"],
            "end": params["end_time"],
            "status": item.get("status") or "",
            "classification": "",
            # data_period 是否被平台接受（被拒绝时这里为空，并在控制台打印原文）
            "dataPeriod": params.get("data_period") or "",
            "rows": 0,
            "cost": None,
            "gmv": None,
            "roi": None,
        }
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            detail.update({"classification": "no_rows", "error": error or "调用失败"})
            out["noRows"] += 1
            out["details"].append(detail)
            continue
        print(f"code={body.get('code')} message={body.get('message')}")
        metric_rows = svc._metric_rows(body.get("data") or {})
        detail["rows"] = len(metric_rows)
        print(f"返回行数={len(metric_rows)}（单位：元）")
        cost_sum = 0.0
        gmv_sum = 0.0
        roi_value = None
        for row in metric_rows:
            cost = _num(row.get("stat_cost_for_roi2"))
            gmv = _num(row.get("total_pay_order_gmv_for_roi2"))
            roi = _num(row.get("total_prepay_and_pay_order_roi2"))
            cost_sum += cost or 0.0
            gmv_sum += gmv or 0.0
            if roi is not None:
                roi_value = roi
            print(
                "  stat_cost_for_roi2={} total_pay_order_gmv_for_roi2={} "
                "total_prepay_and_pay_order_roi2={}".format(
                    _raw(row.get("stat_cost_for_roi2")),
                    _raw(row.get("total_pay_order_gmv_for_roi2")),
                    _raw(row.get("total_prepay_and_pay_order_roi2")),
                )
            )
            print("  实际返回字段：{}".format(", ".join(sorted(str(key) for key in row.keys()))))
        if not metric_rows:
            classification = "no_rows"
            out["noRows"] += 1
        elif cost_sum > 0:
            classification = "nonzero"
            out["nonzero"] += 1
        else:
            classification = "zero_cost"
            out["zeroCost"] += 1
        if metric_rows:
            out["ok"] += 1
        detail.update(
            {
                "classification": classification,
                "cost": round(cost_sum, 2) if metric_rows else None,
                "gmv": round(gmv_sum, 2) if metric_rows else None,
                "roi": roi_value,
            }
        )
        if classification == "no_rows":
            print("  分类=no_rows（返回 0 行，code/message 见上）")
        elif classification == "zero_cost":
            print(
                "  分类=zero_cost（有行但 stat_cost_for_roi2 合计=0 元；"
                "GMV 合计={}，ROI={}）".format(round(gmv_sum, 2), _raw(roi_value))
            )
        else:
            print(
                "  分类=nonzero（stat_cost_for_roi2={} 元，GMV={}，ROI={}）".format(
                    round(cost_sum, 2), round(gmv_sum, 2), _raw(roi_value)
                )
            )
        print("原始返回（前 2000 字符）：")
        print(_dump(body, 2000))
        # 本地小时快照估算（只读 SQLite）：同场并排对比
        local = _local_session_cost(db, advertiser_id, start_local, max(end_local, start_local))
        if local is None:
            print("  本地快照对比：本地库/快照无记录，跳过（不影响平台值判断）")
        else:
            print(
                "  本地快照差分估算：cost={} 元（快照 {} 张，{} → {}）".format(
                    local["cost"], local["rows"], local["baseAt"] or "场次前无快照", local["lastAt"]
                )
            )
        out["details"].append(detail)
        if classification == "nonzero" and not out["cost"]:
            out.update(
                {
                    "cost": detail["cost"],
                    "gmv": detail["gmv"],
                    "roi": detail["roi"],
                    "roomId": room_id,
                }
            )
    print(
        "\nB 统计：有行={} / 无行={} / 有行但消耗合计 0={} / 非 0={}{}".format(
            out["ok"],
            out["noRows"],
            out["zeroCost"],
            out["nonzero"],
            f"；首个非 0：room_id={out['roomId']} stat_cost_for_roi2={out['cost']} 元"
            if out["nonzero"]
            else "",
        )
    )
    return out


def _resolve_probe_target(db, advertiser_id: str, b_targets: list[dict]) -> dict | None:
    """定位固定的对照场次：先看本轮 B 目标，再退回本地 dim 表。"""
    for item in b_targets:
        if str(item.get("room_id") or "") == B_DATA_PERIOD_TARGET_ROOM:
            return item
    if db is None:
        return None
    row = db.scalars(
        select(DimLiveRoomSession).where(
            DimLiveRoomSession.advertiser_id == advertiser_id,
            DimLiveRoomSession.room_id == B_DATA_PERIOD_TARGET_ROOM,
        )
    ).first()
    if row is None:
        return None
    return {
        "room_id": row.room_id,
        "day": row.stat_date,
        "status": row.room_status,
        "start_time": svc.bj_text(row.room_start_at),
        "end_time": svc.bj_text(row.room_end_at),
        "start_basis": row.start_basis,
        # 标记来源，输出里能看出是本地补的窗口
        "_fromLocal": True,
    }


def _print_b_dimension_alternatives(
    db, advertiser_id: str, target: dict | None, token: str
) -> dict:
    """B 换路径：用 config 声明里的 room_name / anchor_show_id / 日 / 小时维度重试。"""
    print("\n--- 替代路径 report/uni_promotion/data/get（声明维度，非 room_id） ---")
    if target is None:
        print("  没有可用的对照场次，未调用")
        return {"roomId": "", "strategies": []}
    room_id = str(target.get("room_id") or "")
    day = target.get("day") or svc.bj_now().date()
    start_local = _parse_bj(target.get("start_time")) or datetime.combine(day, datetime.min.time())
    end_local = max(_parse_bj(target.get("end_time")) or svc.bj_now(), start_local)
    room_title = ""
    aweme_id = ""
    if db is not None and room_id:
        row = db.scalars(
            select(DimLiveRoomSession).where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.room_id == room_id,
            )
        ).first()
        if row is not None:
            room_title = str(row.room_title or "")
            aweme_id = str(row.aweme_id or "")
    print(
        f"  room_id={room_id} 窗口={start_local}~{end_local} "
        f"room_title={room_title or '（本地无）'} aweme_id={aweme_id or '（本地无）'}"
    )
    results = live_analysis_service.probe_room_metric_dimensions(
        advertiser_id, room_id, room_title, aweme_id, start_local, end_local, token
    )
    for item in results:
        if item.get("skipped"):
            print(f"  跳过：{item['skipped']}")
            continue
        print(
            "  [{strategy}] dimensions={dims} filters={filters} → {status} code={code} "
            "rows={rows} request_id={rid}".format(
                strategy=item["strategy"],
                dims=",".join(item["dimensions"]),
                filters=json.dumps(item["filters"], ensure_ascii=False),
                status=item["status"],
                code=item["code"],
                rows=item["rows"],
                rid=item.get("requestId") or "-",
            )
        )
        print(f"    totals={json.dumps(item.get('totals') or {}, ensure_ascii=False)}")
        print(f"    说明：{item.get('note')}")
        if item.get("message"):
            print(f"    message={item['message'][:200]}")
        if item.get("sample"):
            print(f"    sample={item['sample']}")
    return {"roomId": room_id, "strategies": results}


def _print_b_data_period_variants(db, advertiser_id: str, target: dict | None, token: str) -> dict:
    """B 的 data_period 三档实测：同一历史场次各跑一次，看分区值是否导致全 0。"""
    out = {"roomId": "", "localCost": None, "results": []}
    if target is None:
        print(
            f"\n--- B data_period 三档实测：未找到对照场次 {B_DATA_PERIOD_TARGET_ROOM}"
            "（本轮未返回且本地库无该场），跳过 ---"
        )
        return out
    room_id = str(target.get("room_id") or "")
    day = target.get("day") or svc.bj_now().date()
    start_local = _parse_bj(target.get("start_time")) or datetime.combine(day, datetime.min.time())
    end_local = _parse_bj(target.get("end_time")) or svc.bj_now()
    end_local = max(end_local, start_local)
    local = _local_session_cost(db, advertiser_id, start_local, end_local)
    out["roomId"] = room_id
    out["localCost"] = local["cost"] if local else None
    print(
        f"\n--- B data_period 三档实测  room_id={room_id}  窗口={start_local}~{end_local} ---"
    )
    if target.get("_fromLocal"):
        print("窗口来源：本地 dim_live_room_session（本轮 B 目标里没有该场）")
    if local is None:
        print("本地快照对比：无记录（不影响平台返回判断）")
    else:
        print(
            "本地快照差分估算：cost={} 元（快照 {} 张，{} → {}）".format(
                local["cost"], local["rows"], local["baseAt"] or "场次前无快照", local["lastAt"]
            )
        )
    for period in B_DATA_PERIODS:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": end_local.strftime("%Y-%m-%d %H:%M:%S"),
            "metrics": json.dumps(list(B_METRIC_FIELDS)),
            "data_period": period,
            "order_field": "stat_cost_for_roi2",
            "order_type": "DESC",
            "page": 1,
            "page_size": 10,
        }
        print(f"\n  --- data_period={period} ---")
        print(f"  请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            svc.ROOM_METRICS_PATH, params, token, retries=1, ttl=0
        )
        result = {
            "dataPeriod": period,
            "code": None,
            "message": "",
            "accepted": False,
            "rows": 0,
            "cost": None,
            "gmv": None,
            "roi": None,
        }
        if body is None:
            result["message"] = error or ""
            print(f"  是否被接受：否（{error or '调用失败'}）")
            out["results"].append(result)
            continue
        result["code"] = body.get("code")
        result["message"] = str(body.get("message") or "")
        result["accepted"] = int(body.get("code") or 0) == 0
        print(f"  code={result['code']} message={result['message']}")
        rows = svc._metric_rows(body.get("data") or {})
        result["rows"] = len(rows)
        cost_sum = 0.0
        gmv_sum = 0.0
        roi_value = None
        for row in rows:
            cost_sum += _num(row.get("stat_cost_for_roi2")) or 0.0
            gmv_sum += _num(row.get("total_pay_order_gmv_for_roi2")) or 0.0
            roi = _num(row.get("total_prepay_and_pay_order_roi2"))
            if roi is not None:
                roi_value = roi
        result.update(
            {
                "cost": round(cost_sum, 2) if rows else None,
                "gmv": round(gmv_sum, 2) if rows else None,
                "roi": roi_value,
            }
        )
        print(
            "  是否被接受：{}；返回行数={}；stat_cost_for_roi2={} 元，"
            "GMV={}，ROI={}".format(
                "是" if result["accepted"] else "否",
                len(rows),
                round(cost_sum, 2) if rows else "-",
                round(gmv_sum, 2) if rows else "-",
                _raw(roi_value) if rows else "-",
            )
        )
        if rows:
            print("  实际返回字段：{}".format(", ".join(sorted(str(key) for key in rows[0].keys()))))
        print("  原始返回（前 1200 字符）：")
        print(_dump(body, 1200))
        out["results"].append(result)
    print(
        "\n  对照：上方 B 单次结果使用 data_period={}（settings.report_data_period）。".format(
            settings.report_data_period
        )
    )
    return out


def _print_uni_room_dimension_probe(
    advertiser_id: str, token: str, uni_config: dict, target: dict | None
) -> dict:
    """替代路径：若 uni_promotion 某 topic 声明了 room_id，用 data/get 按 room 拉一次。"""
    out = {
        "available": False,
        "topic": "",
        "code": None,
        "message": "",
        "rows": 0,
        "cost": "",
        "costField": "",
        "reason": "",
        "allowedDimensions": [],
    }
    room_topics = uni_config.get("roomTopics") or []
    declared_map = {
        item["topic"]: item for item in (uni_config.get("topics") or [])
    }
    out["allowedDimensions"] = sorted(
        {
            dim["field"]
            for item in (uni_config.get("topics") or [])
            for dim in item.get("dimensions") or []
        }
    )
    print("\n--- 替代路径 report/uni_promotion/data/get（dimensions=[room_id]） ---")
    if target is None:
        out["reason"] = "没有可用的对照场次，未调用"
        print("  没有可用的对照场次，未调用")
        return out
    if not room_topics:
        out["reason"] = "所有 topic 声明里没有 room_id 维度"
        print("  跳过：uni_promotion config 的 topic 声明里没有 room_id 维度")
        print("  各 topic 允许的 dimensions（并集）：{}".format(out["allowedDimensions"] or "（未声明）"))
        for item in uni_config.get("topics") or []:
            dims = "，".join(dim["field"] for dim in item.get("dimensions") or []) or "（未声明）"
            print(
                "    {}：dimensions={} code={} message={}".format(
                    item["topic"], dims, item.get("code"), item.get("message") or ""
                )
            )
        return out
    day = target.get("day") or svc.bj_now().date()
    start_local = _parse_bj(target.get("start_time")) or datetime.combine(day, datetime.min.time())
    end_local = max(_parse_bj(target.get("end_time")) or svc.bj_now(), start_local)
    print(
        "  对照场次 room_id={} 窗口={}~{}".format(
            target.get("room_id"), start_local, end_local
        )
    )
    for topic in room_topics:
        declared = declared_map.get(topic) or {}
        allowed = [dim["field"] for dim in declared.get("dimensions") or []]
        metrics = [
            item["field"]
            for item in declared.get("metrics") or []
            if item["field"] in COST_METRIC_CANDIDATES
        ]
        metric_source = "声明里命中的消耗/GMV/ROI 字段"
        if not metrics:
            metrics = [item["field"] for item in declared.get("metrics") or []][:8]
            metric_source = "声明里没有候选字段，取声明前 8 个"
        if not metrics:
            metrics = list(B_METRIC_FIELDS)
            metric_source = "声明未解析到 metrics，退回 B 的候选清单"
        params = {
            "advertiser_id": advertiser_id,
            "data_topic": topic,
            "data_period": settings.report_data_period,
            "dimensions": json.dumps(["room_id"]),
            "metrics": json.dumps(metrics),
            "filters": json.dumps([]),
            "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": end_local.strftime("%Y-%m-%d %H:%M:%S"),
            "page": 1,
            "page_size": 20,
        }
        print(f"\n  --- data_topic={topic}（声明含 room_id） ---")
        print(f"  允许的 dimensions：{allowed or '（未声明）'}")
        print(f"  metrics 来源：{metric_source}；metrics={metrics}")
        body, error, shape, sent = _get_with_order_by(
            UNI_PROMOTION_DATA_PATH, params, token, metrics[0]
        )
        print(
            f"  order_by 形状={shape or '未试成'}；实际请求参数："
            f"{json.dumps(sent, ensure_ascii=False)}"
        )
        out["topic"] = topic
        if body is None:
            out["message"] = error or ""
            print(f"  调用失败：{error or '未知错误'}")
            print(f"  该 topic 允许的 dimensions：{allowed or '（未声明）'}")
            continue
        out["code"] = body.get("code")
        out["message"] = str(body.get("message") or "")
        print(f"  code={out['code']} message={out['message']}")
        rows = _rows_of(body)
        out["rows"] = len(rows)
        print(f"  返回行数={len(rows)}")
        for row in rows[:3]:
            if not isinstance(row, dict):
                continue
            print("    字段名：{}".format(", ".join(sorted(str(key) for key in row.keys()))))
            for field in COST_METRIC_CANDIDATES:
                if field in row and _num(row.get(field)) is not None:
                    print(f"    {field}={_raw(row.get(field))}")
        print("  原始返回（前 1200 字符）：")
        print(_dump(body, 1200))
        if not rows:
            continue
        for field in COST_METRIC_CANDIDATES:
            total = 0.0
            hit = False
            for row in rows:
                value = _num(row.get(field))
                if value is not None:
                    hit = True
                    total += value
            if hit and total > 0:
                out.update(
                    {
                        "available": True,
                        "cost": round(total, 2),
                        "costField": field,
                        "reason": "",
                    }
                )
                break
        if out["available"]:
            break
    if out["available"]:
        print(
            "\n  替代路径结论：可用（{} 的 {} 合计 {}）".format(
                out["topic"], out["costField"], out["cost"]
            )
        )
    else:
        print(
            "\n  替代路径结论：未拿到非 0 消耗"
            "（code={} message={}，rows={}；不据此推断字段错误）".format(
                out["code"], out["message"] or "无", out["rows"]
            )
        )
    return out


def _print_extras_probe(
    advertiser_id: str, room_id: str, token: str, detail: dict | None = None
) -> dict:
    """只读探针：room/user 的 dimension 形状 + product_list 带/不带 fields。

    运行机实测：人群 CITY:ENTER 报 code=40000 error unmarshaling parameter "dimension"；
    已下播场次 product_list 返回 0 行。这里把两种参数形状和原始 code 全打出来，
    用平台返回判断是参数问题还是「仅直播中」限制。
    """
    detail = detail or {}
    print(f"\n--- 场次画像参数探针 room_id={room_id} ---")
    print(
        "  平台状态：{}  开播={}  结束={}".format(
            detail.get("status") or "-", detail.get("start") or "-", detail.get("end") or "-"
        )
    )
    audience = live_audience_service.probe_audience_shapes(
        advertiser_id, room_id, token, "CITY", "ENTER"
    )
    for item in audience:
        print(
            "  [room/user] {shape}: {param}={value} → {accepted} code={code} rows={rows} "
            "request_id={rid} message={message}".format(
                shape=item["shape"],
                param=item["param"],
                value=item["value"],
                accepted="接受" if item["accepted"] else "拒绝",
                code=item["code"],
                rows=item.get("rows", 0),
                rid=item.get("requestId") or "-",
                message=(item.get("message") or "")[:200],
            )
        )
    accepted_shape = next((item["shape"] for item in audience if item["accepted"]), "")
    print(f"  被接受的 dimension 形状：{accepted_shape or '无（全部被拒，见上）'}")

    products = live_audience_service.probe_product_list(advertiser_id, room_id, token)
    for item in products:
        print(
            "  [product_list] {variant}: {accepted} code={code} count={count} "
            "request_id={rid} data_keys={keys} page_info={page} message={message}".format(
                variant=item["variant"],
                accepted="接受" if item["accepted"] else "拒绝",
                code=item["code"],
                count=item["count"],
                rid=item.get("requestId") or "-",
                keys=",".join(item.get("dataKeys") or []) or "-",
                page=item.get("pageInfo") or "-",
                message=(item.get("message") or "")[:200],
            )
        )
        if item.get("sample"):
            print(f"    sample={item['sample']}")
    print("  判断：dimension 被接受形状以本段为准；product_list 的 fields 必填已实测。")

    board_start = detail.get("start") or f"{date.today()} 00:00:00"
    board_end = detail.get("end") or f"{date.today()} 23:59:59"
    board = live_audience_service.probe_room_board(
        advertiser_id, room_id, token, board_start, board_end
    )
    for item in board:
        print(
            "  [room/data] {case}/{topic} order_by={shape}: {accepted} code={code} "
            "count={count} request_id={rid} data_keys={keys} message={message}".format(
                case=item["case"],
                topic=item["dataTopic"],
                shape=item["orderByShape"],
                accepted="接受" if item["accepted"] else "拒绝",
                code=item["code"],
                count=item["count"],
                rid=item.get("requestId") or "-",
                keys=",".join(item.get("dataKeys") or []) or "-",
                message=(item.get("message") or "")[:200],
            )
        )
        if item.get("sample"):
            print(f"    sample={item['sample']}")
    print("  大屏判断：order_by 三种形状里被接受的那个即固定形状；ROOM_PRODUCT_LIST 不传 room_id。")
    return {
        "roomId": room_id,
        "status": detail.get("status") or "",
        "start": detail.get("start") or "",
        "end": detail.get("end") or "",
        "audience": audience,
        "audienceAcceptedShape": accepted_shape,
        "products": products,
        "roomBoard": board,
    }


def _probe_account(
    db, account: dict, day: date, token: str, with_b: bool, extras_room_id: str = ""
) -> dict:
    """单个账户的探测结果（只读）。"""
    advertiser_id = account["advertiserId"]
    name = account["name"]
    result = {
        "advertiserId": advertiser_id,
        "name": name,
        "livingCount": 0,
        "deliveryOkCount": 0,
        "historySupported": None,
        "historyProbes": [],
        # today_live.stat_cost 是标准推广口径，全域账户可能为 0，只做参考，不作为本场消耗
        "hasStatCost": False,
        "rawCost": "",
        "costDiv100000": "",
        "bRooms": 0,
        "bNoRows": 0,
        "bZeroCost": 0,
        "bNonzero": 0,
        "bCost": "",
        "bDetails": [],
        "uniConfig": {},
        "uniRoomProbe": {},
        "bDataPeriod": {},
        "reportLiveEmpty": False,
        "roomReport": {},
        "platformStart": "",
        "localStart": "",
        "diffMinutes": None,
        "todayMetricAvailable": False,
        "todayMetricCost": "",
        "todayMetricField": "",
    }
    print(f"\n==================== 账户 {advertiser_id} {name} ====================")
    if not token:
        print(
            "[缺 token] 未获取到千川 access_token：请在 backend\\.env 配置 "
            "QC_ACCESS_TOKEN（或完成千川 OAuth 授权写入 credentials 表）后重试。"
        )
        # 缺 token 也把本地口径打出来，方便先对本地估算时间
        _print_local(db, advertiser_id, day, result)
        return result

    # 1) 授权抖音号（只读）
    source = QianchuanSource(db, access_token=token)
    awemes = source.fetch_aweme_authorized(advertiser_id)
    aweme_ids = [
        str(item.get("awemeId") or "")
        for item in ((awemes.get("data") or {}).get("awemes") or [])
        if item.get("awemeId")
    ]
    print(
        f"授权抖音号：status={awemes.get('status')} message={awemes.get('message') or ''} "
        f"ids={aweme_ids}"
    )
    if not aweme_ids:
        print("无授权抖音号，today_live / report/live 无法按 aweme_id 调用")

    # 2) today_live/room/get 三种过滤
    today_live = _print_today_live(advertiser_id, aweme_ids, day, token) if aweme_ids else {
        "rows": [],
        "livingIds": [],
        "deliveryOkIds": [],
        "dup": [],
    }
    result["livingCount"] = len(today_live["livingIds"])
    result["deliveryOkCount"] = len(today_live["deliveryOkIds"])
    if today_live["dup"]:
        print(f"\n注意：以下 room_id 同时命中多个过滤条件：{today_live['dup']}")

    # 3) today_live/room/detail/get 逐场
    details = _print_details(advertiser_id, today_live["rows"], token) if today_live["rows"] else {}

    # 4) report/live/get 今日日聚合
    report_live = _print_report_live(advertiser_id, aweme_ids, day, token) if aweme_ids else {}

    # 5) 单位对比（today_live stat_cost vs 本地）
    _print_unit_compare(db, advertiser_id, day, today_live["rows"], report_live)

    # 6) date_time 历史回溯实测（T-1 / T-7 / T-30 / T-180）
    history = (
        _print_history_backfill(advertiser_id, aweme_ids, token)
        if aweme_ids
        else {"supported": None, "probes": []}
    )
    result["historySupported"] = history["supported"]

    # 7) B 排查：今天 / T-1 / T-7 的 room_id 逐个调用并分类
    b_targets = []
    for row in today_live["rows"]:
        room_id = str(row.get("room_id") or "")
        if not room_id:
            continue
        detail = details.get(room_id) or {}
        b_targets.append(
            {
                "room_id": room_id,
                "day": day,
                "status": detail.get("status") or row.get("room_status"),
                # 今天在播场次用 detail 的实际开播
                "start_time": detail.get("start") or str(row.get("start_time") or ""),
                "end_time": detail.get("end") or str(row.get("end_time") or ""),
                "start_basis": "platform_detail" if detail.get("start") else "today_live_list",
            }
        )
    for offset in (1, 7):
        for row in (history.get("rowsByOffset") or {}).get(offset) or []:
            room_id = str(row.get("room_id") or "")
            if not room_id:
                continue
            b_targets.append(
                {
                    "room_id": room_id,
                    "day": date.fromisoformat(str(row.get("_probe_day"))),
                    "status": str(row.get("room_status") or ""),
                    "start_time": str(row.get("start_time") or ""),
                    "end_time": str(row.get("end_time") or ""),
                    "start_basis": "today_live_list",
                }
            )
    deduped_targets: dict[tuple[str, str], dict] = {}
    for item in b_targets:
        deduped_targets[(item["room_id"], str(item["day"]))] = item
    b_targets = list(deduped_targets.values())
    uni_config = _print_uni_promotion_config(advertiser_id, token) if with_b else {}
    b_stats = (
        _print_b_metrics(db, advertiser_id, b_targets, token)
        if b_targets and with_b
        else {
            "ok": 0,
            "noRows": 0,
            "zeroCost": 0,
            "nonzero": 0,
            "cost": "",
            "details": [],
        }
    )
    result["bRooms"] = b_stats["ok"]
    result["bNoRows"] = b_stats.get("noRows") or 0
    result["bZeroCost"] = b_stats.get("zeroCost") or 0
    result["bNonzero"] = b_stats["nonzero"]
    result["bCost"] = b_stats["cost"]
    result["bDetails"] = b_stats.get("details") or []
    result["uniConfig"] = uni_config
    result["reportLiveEmpty"] = bool(report_live.get("empty"))
    # 固定对照场次：data_period 三档 + uni_promotion room 维度替代路径
    target = _resolve_probe_target(db, advertiser_id, b_targets) if with_b else None
    result["bDataPeriod"] = (
        _print_b_data_period_variants(db, advertiser_id, target, token) if with_b else {}
    )
    # T-1 / T-7 场次也各跑一次 data_period 三档：回答「换个分区值，历史场次是否有值」。
    # 最多 4 场，避免探针对平台形成批量请求；与固定对照场次重复的跳过。
    period_matrix = []
    if with_b:
        fixed_key = (
            str((target or {}).get("room_id") or ""),
            str((target or {}).get("day") or ""),
        )
        used: set[tuple[str, str]] = set()
        for item in b_targets:
            item_day = item.get("day")
            if item_day not in (day - timedelta(days=1), day - timedelta(days=7)):
                continue
            key = (str(item.get("room_id") or ""), str(item_day))
            if key == fixed_key or key in used or not key[0]:
                continue
            used.add(key)
            period_matrix.append(_print_b_data_period_variants(db, advertiser_id, item, token))
            if len(period_matrix) >= 4:
                break
    result["bPeriodMatrix"] = period_matrix
    result["uniRoomProbe"] = (
        _print_uni_room_dimension_probe(advertiser_id, token, uni_config, target)
        if with_b
        else {}
    )
    result["bDimensionAlternatives"] = (
        _print_b_dimension_alternatives(db, advertiser_id, target, token)
        if with_b
        else {}
    )
    result["historyProbes"] = history.get("probes") or []

    # 8) 汇总取数：today_live.stat_cost 只做参考（标准口径，全域账户可能为 0）
    living_rows = [
        row
        for row in today_live["rows"]
        if str(row.get("room_status") or "").upper() == "LIVING" and row.get("room_id")
    ]
    target_row = living_rows[0] if living_rows else (today_live["rows"][0] if today_live["rows"] else None)
    if target_row is not None:
        cost = _num(target_row.get("stat_cost"))
        if cost is not None:
            result["hasStatCost"] = cost > 0
            result["rawCost"] = target_row.get("stat_cost")
            result["costDiv100000"] = round(cost / 100000, 6)
        room_id = str(target_row.get("room_id") or "")
        detail = details.get(room_id) or {}
        result["platformStart"] = detail.get("start") or str(target_row.get("start_time") or "")
        # 今日本场消耗/GMV/ROI：config/data 参数修正后是否可用
        room_report = _print_today_room_report(advertiser_id, room_id, token, day)
        result["todayMetricAvailable"] = bool(room_report["available"])
        result["todayMetricCost"] = room_report["cost"]
        result["todayMetricField"] = room_report["field"]
        result["roomReport"] = room_report

    # 8.1) 场次画像参数探针：dimension 形状 + product_list 带/不带 fields
    extras_room = (extras_room_id or "").strip()
    if not extras_room:
        extras_room = str(
            (target_row or {}).get("room_id")
            or (today_live["rows"][0].get("room_id") if today_live["rows"] else "")
            or ""
        )
    if extras_room and token:
        result["extrasProbe"] = _print_extras_probe(
            advertiser_id, extras_room, token, details.get(extras_room) or {}
        )
    else:
        result["extrasProbe"] = {}

    # 9) 本地口径对比
    _print_local(db, advertiser_id, day, result)
    return result


def _print_local(db, advertiser_id: str, day: date, result: dict) -> None:
    """打印本地场次 + 最后一条 DELIVERY_OK，并回填平台/本地开播差（缺 token 时也打印）。"""
    print(f"\n--- 本地 dim_live_room_session（stat_date={day}） ---")
    local_rows = _local_sessions(db, advertiser_id, day)
    if db is None:
        print("本地库不存在（SQLite 文件缺失），跳过对比")
    elif not local_rows:
        print("无本地场次记录")
    for row in local_rows:
        print(
            "  room_id={} start={} end={} status={} start_basis={}".format(
                row.room_id,
                svc.bj_text(row.room_start_at),
                svc.bj_text(row.room_end_at),
                row.room_status,
                row.start_basis,
            )
        )
    event = _last_delivery_ok(db, advertiser_id)
    print("\n--- 本地 live_plan_status_events 最后一条 DELIVERY_OK ---")
    if event is None:
        print("无 DELIVERY_OK 记录")
    else:
        result["localStart"] = svc.to_bj(event.observed_at).strftime("%Y-%m-%d %H:%M:%S")
        print(
            "  observed_at={} plan_id={} plan_name={} prev_status={} "
            "status={} plan_modify_time={}".format(
                result["localStart"],
                event.plan_id,
                event.plan_name,
                event.prev_status,
                event.status,
                event.plan_modify_time,
            )
        )
    if result["platformStart"] and result["localStart"]:
        platform_dt = _parse_bj(result["platformStart"])
        local_dt = _parse_bj(result["localStart"])
        if platform_dt and local_dt:
            result["diffMinutes"] = round(
                (platform_dt - local_dt).total_seconds() / 60, 1
            )


def _print_summary(results: list[dict]) -> None:
    print("\n==================== 汇总 ====================")
    header = (
        f"{'账户':<20} {'LIVING':>6} {'DELIVERY_OK':>11} {'历史回溯':>8} "
        f"{'B场次':>5} {'B无行':>5} {'B零':>4} {'B非0':>5} {'B消耗(元)':>11} "
        f"{'平台实际开播':<20} {'本地估算开播':<20} {'差值分钟':>8} {'大屏指标':>8}"
    )
    print(header)
    print("-" * len(header))
    for item in results:
        history = item.get("historySupported")
        print(
            "{:<20} {:>6} {:>11} {:>8} {:>5} {:>5} {:>4} {:>5} {:>11} "
            "{:<20} {:<20} {:>8} {:>8}".format(
                item["advertiserId"],
                item["livingCount"],
                item["deliveryOkCount"],
                "-" if history is None else ("支持" if history else "否"),
                item.get("bRooms") or 0,
                item.get("bNoRows") or 0,
                item.get("bZeroCost") or 0,
                item.get("bNonzero") or 0,
                str(item.get("bCost") or "-"),
                item["platformStart"] or "-",
                item["localStart"] or "-",
                "-" if item["diffMinutes"] is None else item["diffMinutes"],
                "可用" if item.get("todayMetricAvailable") else "未拿到",
            )
        )
    print(
        "\n说明：本场消耗/GMV/ROI 以 B（uni_promotion/dimension_data/room/get，单位元）为准；"
        "today_live 的 stat_cost 是标准推广口径，全域账户可能为 0，只做参考、不作为本场消耗结论。"
        "历史回溯：date_time 传 T-1/T-7/T-30/T-180 有场次=支持，全 0=历史只能保留本地观测。"
        "平台实际开播取 today_live/room/detail 的 start_time；本地估算开播取最后一条 DELIVERY_OK。"
    )
    print("本脚本只读：不写库、不建表、不触发同步、不改配置。")


def _print_conclusion(results: list[dict]) -> None:
    """结尾结论：历史回溯 / B / 大屏接口三项，每项带行数、code、字段值依据。"""
    print("\n==================== 结论（按证据，不按 0 推断） ====================")
    for item in results:
        print(f"\n账户 {item['advertiserId']} {item.get('name') or ''}")
        probes = item.get("historyProbes") or []
        if not probes:
            history_text = "未探测（无 token / 无授权抖音号）"
        else:
            detail = "，".join(
                "T-{}={} 场".format(probe["offset"], probe["rooms"]) for probe in probes
            )
            history_text = (
                "支持（依据：{}，存在场次即说明 date_time 可回溯）".format(detail)
                if item.get("historySupported")
                else "不支持（依据：{}，全部 0 行）".format(detail)
            )
        print("1) 历史回溯：{}".format(history_text))

        details = item.get("bDetails") or []
        if not details:
            b_text = "未调用（--no-b 或没有可用 room_id）"
        else:
            nonzero = [row for row in details if row["classification"] == "nonzero"]
            zero = [row for row in details if row["classification"] == "zero_cost"]
            empty = [row for row in details if row["classification"] == "no_rows"]
            counts = "共 {} 场：nonzero={} / zero_cost={} / no_rows={}".format(
                len(details), len(nonzero), len(zero), len(empty)
            )
            if nonzero:
                first = nonzero[0]
                b_text = (
                    "可用（依据：room_id={} {}~{} 返回 stat_cost_for_roi2={} 元、"
                    "GMV={}、ROI={}；{}）".format(
                        first["roomId"],
                        first["start"],
                        first["end"],
                        first["cost"],
                        first["gmv"],
                        first["roi"],
                        counts,
                    )
                )
            elif zero:
                b_text = (
                    "有行但消耗合计 0（依据：{}；这只是返回值为 0，不能据此断定字段名错误，"
                    "需对照 uni_promotion config 声明的 metrics）".format(counts)
                )
            else:
                b_text = "无可用行（依据：{}，接口明细见上）".format(counts)
        # data_period 三档：同一历史场次各跑一次，回答「是不是分区值导致全 0」
        periods = (item.get("bDataPeriod") or {}).get("results") or []
        if periods:
            local_cost = (item.get("bDataPeriod") or {}).get("localCost")
            b_text += "；data_period 三档（room_id={}，本地估算 {}{}）：{}".format(
                (item.get("bDataPeriod") or {}).get("roomId") or "-",
                local_cost if local_cost is not None else "-",
                " 元" if local_cost is not None else "",
                "，".join(
                    "{}={}，{} 行，消耗 {}".format(
                        row["dataPeriod"],
                        "接受" if row["accepted"] else "拒绝(code={})".format(row["code"]),
                        row["rows"],
                        "{} 元".format(row["cost"]) if row["cost"] is not None else "-",
                    )
                    for row in periods
                ),
            )
        print("2) B 场次指标：{}".format(b_text))
        matrix = item.get("bPeriodMatrix") or []
        if matrix:
            summary_parts = []
            for row in matrix:
                results = row.get("results") or []
                summary_parts.append(
                    "room_id={}：{}".format(
                        row.get("roomId") or "-",
                        "，".join(
                            "{}={}/{}行/消耗{}".format(
                                period["dataPeriod"],
                                "接受" if period["accepted"] else "拒绝({})".format(period["code"]),
                                period["rows"],
                                period["cost"] if period["cost"] is not None else "-",
                            )
                            for period in results
                        ),
                    )
                )
            print("   T-1/T-7 data_period 三档：{}".format("；".join(summary_parts)))

        report = item.get("roomReport") or {}
        topics = report.get("topics") or []
        if not topics:
            metric_text = "未调用（无可用 room_id）"
        else:
            parts = []
            for topic in topics:
                shape = topic.get("orderByShape") or "未试成"
                if topic["positive"]:
                    parts.append(
                        "{}: order_by={} code={} 行数={} 命中 {}={}".format(
                            topic["topic"],
                            shape,
                            topic["code"],
                            topic["rows"],
                            topic["positiveField"],
                            topic["positiveValue"],
                        )
                    )
                else:
                    parts.append(
                        "{}: order_by={} code={} 行数={} 无 >0 指标（message={}）".format(
                            topic["topic"],
                            shape,
                            topic["code"],
                            topic["rows"],
                            topic["message"] or "空",
                        )
                    )
            metric_text = "{}（依据：{}）".format(
                "可用" if report.get("available") else "未拿到可用指标",
                "；".join(parts),
            )
        print("3) today_live room 大屏指标：{}".format(metric_text))

        config = item.get("uniConfig") or {}
        if config:
            topics_text = "；".join(
                "{}（dimensions={}，{} 个 metrics，unit={}）".format(
                    topic["topic"],
                    "/".join(dim["field"] for dim in topic.get("dimensions") or [])
                    or "未声明",
                    len(topic["metrics"]),
                    "/".join(
                        sorted({m["unit"] for m in topic["metrics"] if m.get("unit")})
                    )
                    or "未声明",
                )
                for topic in config.get("topics") or []
            ) or "未解析到 topic 声明（见上方输出）"
            room_topics = config.get("roomTopics") or []
            print(
                "4) uni_promotion config：code={} message={}；{}；含 room_id 维度的 topic：{}".format(
                    config.get("code"),
                    config.get("message") or "",
                    topics_text,
                    "、".join(room_topics) if room_topics else "无",
                )
            )

            probe = item.get("uniRoomProbe") or {}
            if probe.get("available"):
                room_text = "可用（依据：{} 按 room_id 拉数，{} 合计 {} 元，{} 行）".format(
                    probe.get("topic"), probe.get("costField"), probe.get("cost"), probe.get("rows")
                )
            elif probe:
                room_text = "未拿到非 0 消耗（依据：{}；code={} message={}；rows={}；允许维度={}）".format(
                    probe.get("topic") or "无",
                    probe.get("code"),
                    probe.get("message") or probe.get("reason") or "无",
                    probe.get("rows"),
                    "/".join(probe.get("allowedDimensions") or []) or "未声明",
                )
            else:
                room_text = "未调用（--no-b 或无对照场次）"
            print("5) uni_promotion room 维度替代路径：{}".format(room_text))

        print(
            "6) report/live/get（fields=[stat_cost]）：{}".format(
                "data={} → 该接口今日无返回"
                if item.get("reportLiveEmpty")
                else "有返回（见上方 stat_cost）"
            )
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="直播场次开放接口只读探针")
    parser.add_argument(
        "--advertiser-id",
        default="",
        help="千川投放账户 ID；不传则遍历 advertisers 表里所有账户",
    )
    parser.add_argument(
        "--with-b",
        dest="with_b",
        action="store_true",
        default=True,
        help="调用 B（uni_promotion/dimension_data/room/get）取本场指标，默认开启",
    )
    parser.add_argument(
        "--no-b",
        dest="with_b",
        action="store_false",
        help="不调用 B，只看场次发现与本地口径",
    )
    parser.add_argument(
        "--extras-room-id",
        default="",
        help="指定要探测场次画像的 room_id（人群 dimension 形状 + product_list 带/不带 fields）；"
        "不传则用今日第一场",
    )
    args = parser.parse_args()

    day: date = svc.bj_now().date()
    db = _open_db()
    try:
        accounts: list[dict] = []
        if args.advertiser_id:
            target = args.advertiser_id.strip()
            row = (
                db.scalars(
                    select(Advertiser).where(Advertiser.advertiser_id == target)
                ).first()
                if db is not None
                else None
            )
            accounts.append({"advertiserId": target, "name": (row.name if row else "")})
        elif db is None:
            print(
                "[无本地库] 未找到本地数据库文件，且未传 --advertiser-id。\n"
                "请用 探测直播场次.bat --advertiser-id <千川ID> 指定账户。"
            )
            return 1
        else:
            rows = db.scalars(select(Advertiser).order_by(Advertiser.advertiser_id)).all()
            accounts = [{"advertiserId": r.advertiser_id, "name": r.name} for r in rows]
            if not accounts:
                print(
                    "[无账户] advertisers 表为空。请用 "
                    "探测直播场次.bat --advertiser-id <千川ID> 指定账户。"
                )
                return 1

        try:
            token = resolve_access_token(db)
        except Exception:  # noqa: BLE001 - 本地库缺失时退化为只读环境变量 token
            token = settings.qc_access_token
        print(
            f"探测日期（北京）：{day}  账户数={len(accounts)}  "
            f"token={'已获取' if token else '缺失'}"
        )
        print(
            "口径：today_live=room/get（LIVING / DELIVERY_OK / 不过滤 各一次）+ room/detail/get "
            "+ date_time 历史回溯 T-1/T-7/T-30/T-180；B=dimension_data/room/get（单位元，默认开启）"
            "并对固定历史场次跑 data_period 三档；uni_promotion config/data 核对 room 维度；"
            "report/live/get=今日日聚合（最小字段 stat_cost）；均只读。"
        )
        results = []
        for account in accounts:
            try:
                results.append(
                    _probe_account(
                        db, account, day, token, args.with_b, args.extras_room_id
                    )
                )
            except Exception as exc:  # noqa: BLE001 - 单账户异常不影响其它账户
                print(f"[异常] 账户 {account['advertiserId']} 探测失败：{exc}")
                results.append(
                    {
                        "advertiserId": account["advertiserId"],
                        "name": account.get("name") or "",
                        "livingCount": 0,
                        "deliveryOkCount": 0,
                        "historySupported": None,
                        "historyProbes": [],
                        "hasStatCost": False,
                        "rawCost": "",
                        "costDiv100000": "",
                        "bRooms": 0,
                        "bNoRows": 0,
                        "bZeroCost": 0,
                        "bNonzero": 0,
                        "bCost": "",
                        "bDetails": [],
                        "uniConfig": {},
                        "roomReport": {},
                        "platformStart": "",
                        "localStart": "",
                        "diffMinutes": None,
                        "todayMetricAvailable": False,
                    }
                )
        _print_summary(results)
        _print_conclusion(results)
    finally:
        if db is not None:
            db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
