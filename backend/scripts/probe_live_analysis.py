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
5. B uni_promotion/dimension_data/room/get（默认开启）：room_id 用 today_live、
   start_time=实际开播、end=now，metrics 取 stat_cost_for_roi2 /
   total_pay_order_gmv_for_roi2 / total_prepay_and_pay_order_roi2，单位元；
6. report/live/get：今日直播日聚合（官方标注金额单位为「千分之一分」）；
7. report/today_live/room/{config,data}/get：今日场次指标可用性（拿不到明确不可用）；
8. 本地 live_cost_snapshots / dim_live_room_session / 最后一条 DELIVERY_OK 并排比较；
9. 汇总表：账户 / LIVING / DELIVERY_OK / 历史回溯 / B 场次 / B 非 0 / B 消耗(元) /
   平台实际开播 / 本地估算开播 / 差值分钟 / 今日指标。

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
# 今日场次数据看板：用于今日本场消耗 / GMV / ROI（data_topic 必填）
TODAY_ROOM_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/config/get/"
TODAY_ROOM_DATA_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/data/get/"
TODAY_ROOM_TOPICS = ("ROOM_FLOW_PERFORMANCE", "ROOM_TRADE_PERFORMANCE")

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


def _print_today_room_report(advertiser_id: str, room_id: str, token: str) -> dict:
    """report/today_live/room/{config,data}/get：今日本场消耗/GMV/ROI 是否可用。

    只打印平台返回与候选字段，不下单位结论；全 0 / 字段缺失明确写「不可用」。
    """
    out = {"roomId": room_id, "available": False, "field": "", "cost": "", "message": ""}
    print(f"\n--- report/today_live/room/config/get  room_id={room_id} ---")
    config_body, config_error = material_board_service._get(
        TODAY_ROOM_CONFIG_PATH,
        {"advertiser_id": advertiser_id, "room_id": room_id},
        token,
        retries=1,
        ttl=0,
    )
    if config_body is None:
        print(f"调用失败：{config_error or '未知错误'}")
        out["message"] = config_error or ""
    else:
        print(f"code={config_body.get('code')} message={config_body.get('message')}")
        print("原始返回（前 2000 字符）：")
        print(_dump(config_body))
    topics = list(TODAY_ROOM_TOPICS)
    config_data = (config_body or {}).get("data") or {}
    if isinstance(config_data, dict):
        value = config_data.get("data_topic_list") or config_data.get("data_topics")
        if isinstance(value, list) and value:
            topics = [str(item) for item in value if item][:3]
    for topic in topics:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "data_topic": topic,
        }
        print(f"\n--- report/today_live/room/data/get  data_topic={topic} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            TODAY_ROOM_DATA_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            out["message"] = error or out["message"]
            continue
        print(f"code={body.get('code')} message={body.get('message')}")
        data = body.get("data") or {}
        if not isinstance(data, dict):
            data = {}
        rows = data.get("rows") or data.get("list")
        if not isinstance(rows, list):
            rows = [data] if data else []
        print(f"返回行数={len(rows)}")
        for row in rows[:3]:
            if not isinstance(row, dict):
                continue
            print(
                "  stat_cost={} | stat_cost_for_roi2={} | luban_live_pay_order_gmv={} "
                "| ad_live_prepay_and_pay_order_gmv_roi={}".format(
                    _cost_candidates(row.get("stat_cost")),
                    _cost_candidates(row.get("stat_cost_for_roi2")),
                    _raw(row.get("luban_live_pay_order_gmv")),
                    _raw(row.get("ad_live_prepay_and_pay_order_gmv_roi")),
                )
            )
            print("  实际返回字段：{}".format(", ".join(sorted(str(key) for key in row.keys()))))
            if not out["available"]:
                for field in ("stat_cost", "stat_cost_for_roi2"):
                    value = _num(row.get(field))
                    if value is not None and value > 0:
                        out.update({"available": True, "field": field, "cost": value})
                        break
        print("原始返回（前 2000 字符）：")
        print(_dump(body))
    print(
        "\n今日场次指标结论：{}".format(
            f"可用（字段 {out['field']}，原值 {out['cost']}，单位官方未标注）"
            if out["available"]
            else "不可用 / 全 0 —— 页面只能用本地小时快照估算并标注，不能用 0 冒充"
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
    out = {"supported": False, "probes": []}
    print("\n--- today_live/room/get date_time 历史回溯实测 ---")
    for offset in (1, 7, 30, 180):
        day = today - timedelta(days=offset)
        total = 0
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
            print("原始返回（前 2000 字符）：")
            print(_dump(body))
        if total:
            out["supported"] = True
        out["probes"].append({"offset": offset, "date": day.isoformat(), "rooms": total})
    print(
        "\n历史回溯结论：{}".format(
            "支持，可用于历史场次列表"
            if out["supported"]
            else "不支持：历史场次只保留本地观测（无法回补）"
        )
    )
    return out


def _print_b_metrics(advertiser_id: str, rooms: list[dict], token: str) -> dict:
    """B uni_promotion/dimension_data/room/get：场次指标（单位元，本场消耗以此为准）。

    room_id 来自 today_live；start_time=开播时间，end_time=now（在播）/下播时间。
    """
    out = {"rooms": len(rooms), "ok": 0, "nonzero": 0, "cost": "", "gmv": "", "roi": "", "roomId": ""}
    for item in rooms:
        room_id = str(item.get("room_id") or "").strip()
        if not room_id:
            continue
        start_local = _parse_bj(item.get("start_time")) or svc.bj_now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end_local = _parse_bj(item.get("end_time")) or svc.bj_now()
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": max(end_local, start_local).strftime("%Y-%m-%d %H:%M:%S"),
            "metrics": json.dumps(
                [
                    "stat_cost_for_roi2",
                    "total_pay_order_gmv_for_roi2",
                    "total_prepay_and_pay_order_roi2",
                ]
            ),
            "order_field": "stat_cost_for_roi2",
            "order_type": "DESC",
            "page": 1,
            "page_size": 10,
        }
        print(f"\n--- B dimension_data/room  room_id={room_id} ---")
        print(f"请求参数：{json.dumps(params, ensure_ascii=False)}")
        body, error = material_board_service._get(
            svc.ROOM_METRICS_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            print(f"调用失败：{error or '未知错误'}")
            continue
        print(f"code={body.get('code')} message={body.get('message')}")
        metric_rows = svc._metric_rows(body.get("data") or {})
        print(f"返回行数={len(metric_rows)}（单位：元）")
        cost = gmv = roi = None
        for row in metric_rows:
            cost = _num(row.get("stat_cost_for_roi2"))
            gmv = _num(row.get("total_pay_order_gmv_for_roi2"))
            roi = _num(row.get("total_prepay_and_pay_order_roi2"))
            print(
                "  stat_cost_for_roi2={} total_pay_order_gmv_for_roi2={} "
                "total_prepay_and_pay_order_roi2={}".format(
                    _raw(row.get("stat_cost_for_roi2")),
                    _raw(row.get("total_pay_order_gmv_for_roi2")),
                    _raw(row.get("total_prepay_and_pay_order_roi2")),
                )
            )
            print("  实际返回字段：{}".format(", ".join(sorted(str(key) for key in row.keys()))))
        if metric_rows:
            out["ok"] += 1
            if cost is not None and cost > 0 and not out["nonzero"]:
                out.update(
                    {
                        "nonzero": 1,
                        "cost": cost,
                        "gmv": gmv,
                        "roi": roi,
                        "roomId": room_id,
                    }
                )
        print("原始返回（前 2000 字符）：")
        print(_dump(body))
    if out["ok"]:
        print(
            "\nB 结论：{}".format(
                f"返回非 0 消耗 {out['cost']} 元（room_id={out['roomId']}），"
                "可直接作为本场消耗/GMV/ROI"
                if out["nonzero"]
                else "有行但 stat_cost_for_roi2 全 0/缺失，本场消耗仍不可用，不要用 0 冒充"
            )
        )
    else:
        print("\nB 结论：没有取到可用行（接口失败或 room_id 无数据）")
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
        # today_live.stat_cost 是标准推广口径，全域账户可能为 0，只做参考，不作为本场消耗
        "hasStatCost": False,
        "rawCost": "",
        "costDiv100000": "",
        "bRooms": 0,
        "bNonzero": 0,
        "bCost": "",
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

    # 7) B 指标（默认打印）：room_id 用 today_live，start_time 用 detail 实际开播、end=now
    b_targets = []
    for row in today_live["rows"]:
        room_id = str(row.get("room_id") or "")
        if not room_id:
            continue
        detail = details.get(room_id) or {}
        b_targets.append(
            {
                "room_id": room_id,
                "start_time": detail.get("start") or str(row.get("start_time") or ""),
                "end_time": detail.get("end") or str(row.get("end_time") or ""),
            }
        )
    b_stats = (
        _print_b_metrics(advertiser_id, b_targets, token)
        if b_targets and with_b
        else {"ok": 0, "nonzero": 0, "cost": ""}
    )
    result["bRooms"] = b_stats["ok"]
    result["bNonzero"] = b_stats["nonzero"]
    result["bCost"] = b_stats["cost"]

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
        # 今日本场消耗/GMV/ROI：report/today_live/room/{config,data}/get 是否可用
        room_report = _print_today_room_report(advertiser_id, room_id, token)
        result["todayMetricAvailable"] = bool(room_report["available"])
        result["todayMetricCost"] = room_report["cost"]
        result["todayMetricField"] = room_report["field"]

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
        f"{'B场次':>6} {'B非0':>5} {'B消耗(元)':>12} {'平台实际开播':<20} "
        f"{'本地估算开播':<20} {'差值分钟':>8} {'今日指标':>8}"
    )
    print(header)
    print("-" * len(header))
    for item in results:
        history = item.get("historySupported")
        print(
            "{:<20} {:>6} {:>11} {:>8} {:>6} {:>5} {:>12} {:<20} {:<20} {:>8} {:>8}".format(
                item["advertiserId"],
                item["livingCount"],
                item["deliveryOkCount"],
                "-" if history is None else ("支持" if history else "否"),
                item.get("bRooms") or 0,
                item.get("bNonzero") or 0,
                str(item.get("bCost") or "-"),
                item["platformStart"] or "-",
                item["localStart"] or "-",
                "-" if item["diffMinutes"] is None else item["diffMinutes"],
                "可用" if item.get("todayMetricAvailable") else "不可用",
            )
        )
    print(
        "\n说明：本场消耗/GMV/ROI 以 B（uni_promotion/dimension_data/room/get，单位元）为准；"
        "today_live 的 stat_cost 是标准推广口径，全域账户可能为 0，只做参考、不作为本场消耗结论。"
        "历史回溯：date_time 传 T-1/T-7/T-30/T-180 有场次=支持，全 0=历史只能保留本地观测。"
        "平台实际开播取 today_live/room/detail 的 start_time；本地估算开播取最后一条 DELIVERY_OK。"
    )
    print("本脚本只读：不写库、不建表、不触发同步、不改配置。")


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
                        "hasStatCost": False,
                        "rawCost": "",
                        "costDiv100000": "",
                        "bRooms": 0,
                        "bNonzero": 0,
                        "bCost": "",
                        "platformStart": "",
                        "localStart": "",
                        "diffMinutes": None,
                        "todayMetricAvailable": False,
                    }
                )
        _print_summary(results)
    finally:
        if db is not None:
            db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
