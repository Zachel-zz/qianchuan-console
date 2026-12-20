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
6. report/uni_promotion/config/get：打印直播相关 topic 声明的 metrics 名称/单位/query_limit，
   用于核对 room 维度该用哪个消耗字段（不凭猜改字段名）；
7. report/live/get：今日直播日聚合（官方标注金额单位为「千分之一分」）；
8. report/today_live/room/config|data/get：config 用 data_topics（JSON 数组），
   data 用 data_topic 分别调 ROOM_FLOW_PERFORMANCE / ROOM_PRODUCT_LIST，
   补齐 dimensions / metrics / filters / start_time / end_time；
9. 本地 live_cost_snapshots / dim_live_room_session / 最后一条 DELIVERY_OK 并排比较；
10. 汇总表 + 结尾「结论」：历史回溯 / B / 大屏指标三项都带行数、code、字段值依据，
    不用 0 推断不可用。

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
from app.services import material_board_service  # noqa: E402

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
# 全域推广配置：用来核对 room 维度到底声明了哪些消耗字段
UNI_PROMOTION_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/config/get/"
# B 排查覆盖今天 / 昨天 / 7 天前
B_DIAG_DAYS = (0, 1, 7)
B_METRIC_FIELDS = (
    "stat_cost_for_roi2",
    "total_pay_order_gmv_for_roi2",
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
REPORT_LIVE_FIELDS = [
    "stat_cost",
    "luban_live_pay_order_gmv",
    "ad_live_prepay_and_pay_order_gmv_roi",
    "luban_live_pay_order_count",
    "live_order_settle_amount_14d",
    "ad_live_order_settle_roi_14d",
]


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


def _print_today_room_report(advertiser_id: str, room_id: str, token: str, day: date) -> dict:
    """report/today_live/room/{config,data}/get：今日本场指标可用性。

    按千川风格修正参数：config 用 data_topics（JSON 数组），data 用 data_topic（单个）
    并补 dimensions / metrics / filters / start_time / end_time；只调
    ROOM_FLOW_PERFORMANCE 与 ROOM_PRODUCT_LIST，不再用非法值 ROOM_TRADE_PERFORMANCE。
    """
    out = {
        "roomId": room_id,
        "available": False,
        "field": "",
        "cost": "",
        "message": "",
        "configCode": None,
        "configMessage": "",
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
        print("完整返回（前 4000 字符）：")
        print(_dump(config_body, 4000))
    for topic in TODAY_ROOM_TOPICS:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "data_topic": topic,
            "dimensions": json.dumps(TODAY_ROOM_DIMENSIONS),
            "metrics": json.dumps(TODAY_ROOM_METRICS),
            "filters": json.dumps(TODAY_ROOM_FILTERS),
            "start_time": start_text,
            "end_time": end_text,
            "page": 1,
            "page_size": 10,
        }
        print(f"\n--- report/today_live/room/data/get  data_topic={topic} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            TODAY_ROOM_DATA_PATH, params, token, retries=1, ttl=0
        )
        info = {
            "topic": topic,
            "code": None,
            "message": "",
            "rows": 0,
            "fields": [],
            "positive": False,
            "positiveField": "",
            "positiveValue": "",
        }
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            info["message"] = error or ""
            out["message"] = error or out["message"]
            out["topics"].append(info)
            continue
        info["code"] = body.get("code")
        info["message"] = str(body.get("message") or "")
        print(f"code={info['code']} message={info['message']}")
        data = body.get("data") or {}
        if isinstance(data, dict):
            rows = data.get("rows") or data.get("list")
            if not isinstance(rows, list):
                # 汇总型返回：指标直接铺在 data 上
                rows = [data] if data else []
        elif isinstance(data, list):
            rows = [item for item in data if isinstance(item, dict)]
        else:
            rows = []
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
    """report/live/get：今日直播日聚合（对照，官方标注金额单位为千分之一分）。"""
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
        print(f"\n--- report/live/get 今日直播日聚合  aweme_id={aweme_id} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(REPORT_LIVE_PATH, params, token, retries=1, ttl=0)
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            continue
        data = body.get("data") or {}
        print(f"code={body.get('code')} message={body.get('message')}")
        print(f"  stat_cost={_cost_candidates(data.get('stat_cost'))}")
        print(
            "  luban_live_pay_order_gmv={} | ad_live_prepay_and_pay_order_gmv_roi={} "
            "| luban_live_pay_order_count={}".format(
                _cost_candidates(data.get("luban_live_pay_order_gmv")),
                _raw(data.get("ad_live_prepay_and_pay_order_gmv_roi")),
                _raw(data.get("luban_live_pay_order_count")),
            )
        )
        print("原始返回（前 2000 字符）：")
        print(_dump(body))
        out = data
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


def _walk_live_topics(node):
    """递归提取 config 声明里的直播相关 topic 与 metrics。"""
    if isinstance(node, dict):
        topic = node.get("data_topic") or node.get("topic")
        if topic and any(key in str(topic).upper() for key in ("LIVE", "ROOM")):
            metrics = node.get("metrics") or node.get("metric_list") or node.get("fields") or []
            yield topic, metrics, node
        for value in node.values():
            yield from _walk_live_topics(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_live_topics(item)


def _print_uni_promotion_config(advertiser_id: str, token: str) -> dict:
    """report/uni_promotion/config/get：核对 room 维度声明的 metrics 名称/单位/query_limit。"""
    out = {"code": None, "message": "", "topics": []}
    params = {"advertiser_id": advertiser_id}
    print(f"\n--- report/uni_promotion/config/get  advertiser_id={advertiser_id} ---")
    print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
    body, error = material_board_service._get(
        UNI_PROMOTION_CONFIG_PATH, params, token, retries=1, ttl=0
    )
    if body is None:
        print(f"调用失败：{error or '未知错误'}")
        out["message"] = error or ""
        return out
    out["code"] = body.get("code")
    out["message"] = str(body.get("message") or "")
    print(f"code={out['code']} message={out['message']}")
    print("完整返回（前 4000 字符）：")
    print(_dump(body, 4000))
    seen: set[str] = set()
    for topic, metrics, node in _walk_live_topics(body.get("data") or body):
        if topic in seen:
            continue
        seen.add(topic)
        print(f"\n  直播相关 topic：{topic} query_limit={_raw(node.get('query_limit'))}")
        metric_items = []
        for metric in metrics if isinstance(metrics, list) else []:
            if isinstance(metric, dict):
                name = metric.get("field") or metric.get("name") or metric.get("metric")
                unit = metric.get("unit") or metric.get("unit_name") or ""
                query_limit = metric.get("query_limit") or node.get("query_limit")
            else:
                name, unit, query_limit = str(metric), "", node.get("query_limit")
            if not name:
                continue
            metric_items.append({"name": name, "unit": str(unit or ""), "queryLimit": query_limit})
            print(f"    metric={name} 单位={unit or '（未声明）'} query_limit={_raw(query_limit)}")
        out["topics"].append({"topic": topic, "metrics": metric_items})
    if not out["topics"]:
        print("  未在 config 里找到 LIVE/ROOM 相关 topic（看上面完整返回确认结构）")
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


def _probe_account(db, account: dict, day: date, token: str, with_b: bool) -> dict:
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
        print("2) B 场次指标：{}".format(b_text))

        report = item.get("roomReport") or {}
        topics = report.get("topics") or []
        if not topics:
            metric_text = "未调用（无可用 room_id）"
        else:
            parts = []
            for topic in topics:
                if topic["positive"]:
                    parts.append(
                        "{}: code={} 行数={} 命中 {}={}".format(
                            topic["topic"],
                            topic["code"],
                            topic["rows"],
                            topic["positiveField"],
                            topic["positiveValue"],
                        )
                    )
                else:
                    parts.append(
                        "{}: code={} 行数={} 无 >0 指标（message={}）".format(
                            topic["topic"],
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
                "{}（{} 个 metrics）".format(topic["topic"], len(topic["metrics"]))
                for topic in config.get("topics") or []
            ) or "未找到 LIVE/ROOM 相关 topic（见上方完整返回）"
            print(
                "4) uni_promotion config：code={} message={}；{}".format(
                    config.get("code"), config.get("message") or "", topics_text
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
            "+ date_time 历史回溯 T-1/T-7/T-30/T-180；B=dimension_data/room/get（单位元，默认开启）；"
            "report/live/get=今日日聚合；均只读。"
        )
        results = []
        for account in accounts:
            try:
                results.append(_probe_account(db, account, day, token, args.with_b))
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
