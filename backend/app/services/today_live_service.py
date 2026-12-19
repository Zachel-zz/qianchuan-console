"""今日直播场次（today_live）读取与接入。

依据（官方文档，2026-12 核对；云端没有真实 token，返回结构以用户实测为准）：
- GET /open_api/v1.0/qianchuan/today_live/room/get/
  · 参数：advertiser_id、aweme_id（必填）、date_time=YYYY-MM-DD、
    room_status=ALL|LIVING|FINISH、ad_status=ALL|DELIVERY_OK|NO_DELIVERY、
    fields[]、page、page_size<=100；
  · 返回 data.room_list[]，其中 start_time 是「直播间创建时间」，不是实际开播时间；
  · 用户实测：今天 stat_cost / GMV / ROI 全为 0 或字段缺失，不能当可用值，也不能用 0 冒充。
- GET /open_api/v1.0/qianchuan/today_live/room/detail/get/
  · 参数 advertiser_id + room_id；data.start_time 是「实际开播时间」；
  · 用户实测：5 个账户 4 个 LIVING、1 个 FINISH，实际开播与本地最后一条 DELIVERY_OK
    相差 0.1~0.2 分钟。
- GET /open_api/v1.0/qianchuan/report/today_live/room/config/get/
  GET /open_api/v1.0/qianchuan/report/today_live/room/data/get/（data_topic 必填）
  · 用于今日本场消耗 / GMV / ROI；参数组合与金额单位官方没有给出可核对样例，
    本模块只做「尝试读取」：拿到 >0 的值才 available=true 并标注 unit=unknown，
    否则明确返回不可用，绝不用 0 冒充。

接入边界：
- 今日场次写入 dim_live_room_session（source=today_live，start_basis=platform_detail），
  不改历史 A 场次窗口，也不改小时桶归因逻辑；
- 直播盯盘本场起点优先取 detail 的 start_time，本地 DELIVERY_OK 只做兜底；
- 今日指标只放进程内缓存供页面读取可用性，不写事实表（单位未确认，避免污染历史口径）。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

from sqlalchemy import case, select

from app.core.clock import utcnow
from app.datasource.auth import resolve_access_token
from app.datasource.base import SourceStatus, error_code, is_permission_denied
from app.datasource.qianchuan import QianchuanSource
from app.db.session import run_write
from app.models.live import LivePlanStatusEvent
from app.models.live_analysis import DimLiveRoomSession
from app.services import material_board_service

logger = logging.getLogger(__name__)

LIST_PATH = "/open_api/v1.0/qianchuan/today_live/room/get/"
DETAIL_PATH = "/open_api/v1.0/qianchuan/today_live/room/detail/get/"
REPORT_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/config/get/"
REPORT_DATA_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/data/get/"

# 官方应答字段清单；金额单位未标注，只原样透出，不做换算
LIST_FIELDS = [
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
SESSION_STATUSES = ("LIVING", "FINISH")
PAGE_SIZE = 100
MAX_PAGES = 5

# 今日指标字段候选：today_live 与 report/today_live 两套命名都试，命中的字段名随结果返回
METRIC_COST_FIELDS = ("stat_cost", "stat_cost_for_roi2", "cost")
METRIC_GMV_FIELDS = ("luban_live_pay_order_gmv", "total_pay_order_gmv_for_roi2", "pay_order_gmv", "gmv")
METRIC_ROI_FIELDS = (
    "ad_live_prepay_and_pay_order_gmv_roi",
    "total_prepay_and_pay_order_roi2",
    "pay_order_roi",
    "roi",
)
METRIC_ORDER_FIELDS = ("luban_live_pay_order_count", "total_pay_order_count_for_roi2", "pay_order_count")
DEFAULT_TOPICS = ("ROOM_FLOW_PERFORMANCE", "ROOM_TRADE_PERFORMANCE")
METRIC_CACHE_TTL_SECONDS = 35 * 60
RAW_LIMIT = 4000

_METRIC_CACHE: dict[str, dict] = {}
_METRIC_LOCK = threading.Lock()


def bj_now() -> datetime:
    return utcnow() + timedelta(hours=8)


def bj_today() -> date:
    return bj_now().date()


def to_utc(local: datetime) -> datetime:
    return local - timedelta(hours=8)


def _parse_bj_time(text) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _num(value) -> float | None:
    if isinstance(value, dict):
        value = value.get("ValueStr") if value.get("ValueStr") not in (None, "") else value.get("Value")
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _request(path: str, params: dict, token: str, retries: int = 2) -> tuple[dict | None, str]:
    return material_board_service._get(path, params, token, retries=retries, ttl=0)


def _error_payload(message: str) -> dict:
    """统一把平台错误码/原文带出，调用方据此区分 permission_denied / error。"""
    denied = is_permission_denied(message)
    return {
        "status": SourceStatus.PERMISSION_DENIED if denied else SourceStatus.ERROR,
        "platformCode": error_code(message) if denied else None,
        "platformMessage": message,
        "errors": [message],
    }


# ---------------------------------------------------------------------------
# 平台读取
# ---------------------------------------------------------------------------


def fetch_today_rooms(
    advertiser_id: str,
    aweme_id: str,
    day: date,
    token: str,
    *,
    room_status: str = "ALL",
    ad_status: str = "ALL",
) -> dict:
    """today_live/room/get：按抖音号取今日场次（默认不过滤，LIVING + FINISH 都拿）。"""
    rows: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        params = {
            "advertiser_id": advertiser_id,
            "aweme_id": aweme_id,
            "date_time": day.isoformat(),
            "fields": json.dumps(LIST_FIELDS),
            "page": page,
            "page_size": PAGE_SIZE,
        }
        if room_status and room_status != "ALL":
            params["room_status"] = room_status
        if ad_status and ad_status != "ALL":
            params["ad_status"] = ad_status
        body, error = _request(LIST_PATH, params, token)
        if body is None:
            payload = _error_payload(error or "today_live/room/get 调用失败")
            payload.update({"rows": []})
            return payload
        data = body.get("data") or {}
        batch = data.get("room_list") or data.get("list") or []
        batch = [item for item in batch if isinstance(item, dict)]
        rows.extend(batch)
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if len(batch) < PAGE_SIZE or page >= total_page:
            break
    return {
        "status": SourceStatus.OK if rows else SourceStatus.EMPTY,
        "rows": rows,
        "errors": [],
        "platformCode": 0,
        "platformMessage": "",
    }


def fetch_room_detail(advertiser_id: str, room_id: str, token: str) -> dict:
    """today_live/room/detail/get：实际开播 / 结束 / 状态。"""
    params = {"advertiser_id": advertiser_id, "room_id": room_id}
    body, error = _request(DETAIL_PATH, params, token)
    if body is None:
        payload = _error_payload(error or "today_live/room/detail/get 调用失败")
        payload.update({"data": {}})
        return payload
    data = body.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    if not data:
        return {
            "status": SourceStatus.EMPTY,
            "data": {},
            "errors": ["场次详情返回空（room_id 无数据）"],
            "platformCode": 0,
            "platformMessage": "",
        }
    return {
        "status": SourceStatus.OK,
        "data": data,
        "errors": [],
        "platformCode": 0,
        "platformMessage": "",
    }


def _last_delivery_ok_event(db, advertiser_id: str) -> LivePlanStatusEvent | None:
    return db.scalars(
        select(LivePlanStatusEvent)
        .where(
            LivePlanStatusEvent.advertiser_id == advertiser_id,
            LivePlanStatusEvent.status == "DELIVERY_OK",
            LivePlanStatusEvent.is_baseline.is_(False),
        )
        .order_by(LivePlanStatusEvent.observed_at.desc(), LivePlanStatusEvent.id.desc())
    ).first()


def _apply_sessions(db, advertiser_id: str, items: list[dict], day: date) -> tuple[int, int]:
    """今日场次 upsert：同一 room + 同一天 + 开播时间相差 <=30 分钟视为同一场。"""
    created = 0
    updated = 0

    def _apply() -> None:
        nonlocal created, updated
        created = 0
        updated = 0
        rows = db.scalars(
            select(DimLiveRoomSession).where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.stat_date == day,
            )
        ).all()
        by_room: dict[str, list[DimLiveRoomSession]] = {}
        for row in rows:
            by_room.setdefault(row.room_id, []).append(row)
        for item in items:
            same = by_room.get(item["room_id"]) or []
            row = None
            for candidate in same:
                if (
                    abs((candidate.room_start_at - item["room_start_at"]).total_seconds())
                    <= 1800
                ):
                    row = candidate
                    break
            if row is None:
                row = DimLiveRoomSession(
                    advertiser_id=advertiser_id,
                    room_id=item["room_id"],
                    room_start_at=item["room_start_at"],
                    stat_date=day,
                )
                db.add(row)
                same.append(row)
                by_room[item["room_id"]] = same
                created += 1
            else:
                updated += 1
            row.aweme_id = item["aweme_id"] or row.aweme_id
            row.room_title = item["room_title"] or row.room_title
            row.room_cover = item["room_cover"] or row.room_cover
            row.room_start_at = item["room_start_at"]
            row.room_end_at = item["room_end_at"]
            row.room_status = item["room_status"]
            row.stat_date = day
            row.start_basis = item["start_basis"]
            row.start_time_raw = item["start_time_raw"]
            row.end_time_raw = item["end_time_raw"]
            row.source = "today_live"
            row.fetched_at = utcnow()

    if not run_write(db, _apply, label="今日直播场次落库"):
        return 0, 0
    return created, updated


def sync_today_sessions(
    db, advertiser_id: str, day: date | None = None, *, token: str = ""
) -> dict:
    """today_live：拉今日 LIVING / FINISH 场次并用 detail 的实际开播时间落维表。

    返回的 platformStarts 里带「平台实际开播 - 本地最后一条 DELIVERY_OK」的秒数，
    由调度器写日志；直播盯盘请求时还会用同一份 dim 数据复算并返回该字段。
    """
    day = day or bj_today()
    token = token or resolve_access_token(db)
    base = {
        "advertiserId": advertiser_id,
        "day": day.isoformat(),
        "rooms": 0,
        "created": 0,
        "updated": 0,
        "platformStarts": [],
        "errors": [],
        "status": SourceStatus.EMPTY,
        "platformCode": 0,
        "platformMessage": "",
    }
    if not token:
        return {
            **base,
            "status": SourceStatus.ERROR,
            "errors": ["缺少千川 access_token"],
        }
    source = QianchuanSource(db, access_token=token)
    awemes = source.fetch_aweme_authorized(advertiser_id)
    if awemes.get("status") != SourceStatus.OK:
        payload = _error_payload(str(awemes.get("message") or "授权抖音号拉取失败"))
        return {**base, **payload}
    aweme_ids = [
        str(item.get("awemeId") or "")
        for item in ((awemes.get("data") or {}).get("awemes") or [])
        if item.get("awemeId")
    ]
    if not aweme_ids:
        return {
            **base,
            "errors": ["账户下无授权抖音号，today_live 无法调用"],
        }

    # 多个抖音号可能返回同一 room_id：按 room_id 去重，并记住对应的 aweme_id
    rooms: dict[str, dict] = {}
    errors: list[str] = []
    for aweme_id in aweme_ids:
        fetched = fetch_today_rooms(advertiser_id, aweme_id, day, token)
        if fetched.get("status") == SourceStatus.PERMISSION_DENIED:
            return {
                **base,
                **{
                    "status": SourceStatus.PERMISSION_DENIED,
                    "platformCode": fetched.get("platformCode"),
                    "platformMessage": fetched.get("platformMessage") or "",
                    "errors": list(fetched.get("errors") or []),
                },
            }
        errors.extend(fetched.get("errors") or [])
        for row in fetched.get("rows") or []:
            room_id = str(row.get("room_id") or "").strip()
            status = str(row.get("room_status") or "").upper()
            if not room_id or status not in SESSION_STATUSES:
                continue
            row["_aweme_id"] = aweme_id
            rooms[room_id] = row
    if not rooms:
        # 今日没有 LIVING / FINISH 场次是正常空结果，不写进 errors（避免被记成同步失败）
        return {**base, "errors": errors}

    last_event = _last_delivery_ok_event(db, advertiser_id)
    items: list[dict] = []
    platform_starts: list[dict] = []
    for room_id, row in rooms.items():
        detail = fetch_room_detail(advertiser_id, room_id, token)
        data = detail.get("data") or {}
        detail_start_text = str(data.get("start_time") or "").strip()
        list_start_text = str(row.get("start_time") or "").strip()
        start_local = _parse_bj_time(detail_start_text) or _parse_bj_time(list_start_text)
        if start_local is None:
            errors.append(f"room {room_id} 没有可解析的开播时间，已跳过")
            continue
        # detail 的 start_time 才是实际开播；列表 start_time 是直播间创建时间，仅作兜底
        basis = "platform_detail" if _parse_bj_time(detail_start_text) else "today_live_list"
        end_text = str(data.get("end_time") or row.get("end_time") or "").strip()
        end_local = _parse_bj_time(end_text)
        if end_local is not None and end_local < start_local:
            end_local = None
        status = str(data.get("room_status") or row.get("room_status") or "").upper()
        diff_seconds = None
        if last_event is not None:
            diff_seconds = int((to_utc(start_local) - last_event.observed_at).total_seconds())
        platform_starts.append(
            {
                "roomId": room_id,
                "startAt": start_local.strftime("%Y-%m-%d %H:%M:%S"),
                "basis": basis,
                "status": status,
                "endAt": end_local.strftime("%Y-%m-%d %H:%M:%S") if end_local else "",
                "detailDiffSeconds": diff_seconds,
            }
        )
        if diff_seconds is not None:
            logger.info(
                "今日场次开播对齐 advertiser_id=%s room_id=%s 平台实际开播=%s "
                "本地最后一条 DELIVERY_OK=%s 差=%s 秒",
                advertiser_id,
                room_id,
                start_local.strftime("%Y-%m-%d %H:%M:%S"),
                (last_event.observed_at + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
                diff_seconds,
            )
        items.append(
            {
                "room_id": room_id,
                "aweme_id": str(row.get("_aweme_id") or ""),
                "room_title": str(data.get("room_title") or row.get("room_title") or ""),
                "room_cover": str(data.get("room_cover") or row.get("room_cover") or ""),
                "room_start_at": to_utc(start_local),
                "room_end_at": to_utc(end_local) if end_local else None,
                "room_status": status,
                "start_basis": basis,
                "start_time_raw": (detail_start_text or list_start_text)[:32],
                "end_time_raw": end_text[:32],
            }
        )
    created, updated = _apply_sessions(db, advertiser_id, items, day)
    return {
        **base,
        "rooms": len(items),
        "created": created,
        "updated": updated,
        "platformStarts": platform_starts,
        "errors": errors,
        "status": SourceStatus.OK if items else SourceStatus.EMPTY,
    }


def platform_session_row(db, advertiser_id: str, day: date | None = None) -> DimLiveRoomSession | None:
    """今日平台场次（LIVING 优先，其次最新一场 FINISH），供盯盘起点与今日指标使用。"""
    day = day or bj_today()
    return db.scalars(
        select(DimLiveRoomSession)
        .where(
            DimLiveRoomSession.advertiser_id == advertiser_id,
            DimLiveRoomSession.stat_date == day,
            DimLiveRoomSession.source == "today_live",
            DimLiveRoomSession.room_status.in_(SESSION_STATUSES),
        )
        .order_by(
            case((DimLiveRoomSession.room_status == "LIVING", 0), else_=1),
            DimLiveRoomSession.room_start_at.desc(),
        )
    ).first()


# ---------------------------------------------------------------------------
# 今日本场消耗 / GMV / ROI：只尝试读取，拿不到明确不可用
# ---------------------------------------------------------------------------


def _metric_rows(data) -> list[dict]:
    if not isinstance(data, dict):
        return []
    rows = data.get("rows") or data.get("list")
    if isinstance(rows, list):
        return [item for item in rows if isinstance(item, dict)]
    # 汇总型返回：指标直接铺在 data 上
    if any(key in data for key in METRIC_COST_FIELDS + METRIC_GMV_FIELDS + METRIC_ROI_FIELDS):
        return [data]
    return []


def _pick(rows: list[dict], fields: tuple[str, ...]) -> tuple[float | None, str]:
    """按候选字段名取第一个 >0 的数值；0 视为「平台没给可用值」，不当真实数据。"""
    for field in fields:
        total = 0.0
        hit = False
        for row in rows:
            value = _num(row.get(field))
            if value is not None:
                hit = True
                total += value
        if hit and total > 0:
            return total, field
    return None, ""


def _collect_metrics(rows: list[dict]) -> dict:
    cost, cost_field = _pick(rows, METRIC_COST_FIELDS)
    gmv, gmv_field = _pick(rows, METRIC_GMV_FIELDS)
    roi, roi_field = _pick(rows, METRIC_ROI_FIELDS)
    orders, orders_field = _pick(rows, METRIC_ORDER_FIELDS)
    roi_source = "platform" if roi is not None else ""
    if roi is None and cost and gmv:
        roi = round(gmv / cost, 4)
        roi_source = "computed"
    return {
        "cost": round(cost, 2) if cost is not None else None,
        "gmv": round(gmv, 2) if gmv is not None else None,
        "roi": round(roi, 4) if roi is not None else None,
        "payOrderCount": orders,
        "costField": cost_field,
        "gmvField": gmv_field,
        "roiField": roi_field,
        "payOrderField": orders_field,
        "roiSource": roi_source,
    }


def _config_topics(config_body: dict | None) -> list[str]:
    """从 config 返回里找可用 data_topic；找不到就用候选清单。"""
    if not isinstance(config_body, dict):
        return list(DEFAULT_TOPICS)
    data = config_body.get("data")
    source = data if isinstance(data, dict) else config_body
    topics: list[str] = []
    value = source.get("data_topic_list") or source.get("data_topics") or source.get("topics")
    if isinstance(value, list):
        topics.extend(str(item) for item in value if item)
    elif isinstance(value, str) and value:
        topics.append(value)
    single = source.get("data_topic")
    if isinstance(single, str) and single:
        topics.append(single)
    for item in topics:
        if item.upper() in ("ROOM_FLOW_PERFORMANCE", "ROOM_TRADE_PERFORMANCE"):
            return [item]
    return topics[:1] or list(DEFAULT_TOPICS)


def fetch_today_room_metrics(advertiser_id: str, room_id: str, token: str) -> dict:
    """尝试 report/today_live/room/{config,data}/get 取今日本场指标。

    任何一步失败或字段全 0，都返回 available=False + 平台原文；不写 0、不猜单位。
    """
    attempts: list[dict] = []
    config_body, config_error = _request(
        REPORT_CONFIG_PATH, {"advertiser_id": advertiser_id, "room_id": room_id}, token, retries=1
    )
    attempts.append(
        {
            "path": REPORT_CONFIG_PATH,
            "status": "ok" if config_body is not None else "error",
            "message": config_error or "",
        }
    )
    topics = _config_topics(config_body)
    last_error = config_error or ""
    last_code = error_code(config_error) if config_error else None
    for topic in topics:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "data_topic": topic,
        }
        body, error = _request(REPORT_DATA_PATH, params, token, retries=1)
        attempts.append(
            {
                "path": REPORT_DATA_PATH,
                "topic": topic,
                "status": "ok" if body is not None else "error",
                "message": error or "",
            }
        )
        if body is None:
            last_error = error or last_error
            last_code = (error_code(error) if error else None) or last_code
            continue
        rows = _metric_rows(body.get("data") or {})
        values = _collect_metrics(rows)
        if values["cost"] is not None or values["gmv"] is not None or values["roi"] is not None:
            return {
                "available": True,
                "roomId": room_id,
                "source": REPORT_DATA_PATH,
                "dataTopic": topic,
                # today_live 系接口官方没有标注金额单位，这里只给原值
                "unit": "unknown",
                "values": values,
                "reason": "",
                "platformCode": 0,
                "platformMessage": "",
                "attempts": attempts,
                "raw": json.dumps(body, ensure_ascii=False, default=str)[:RAW_LIMIT],
                "fetchedAt": utcnow().isoformat(timespec="seconds"),
            }
    return {
        "available": False,
        "roomId": room_id,
        "source": "",
        "dataTopic": topics[0] if topics else "",
        "unit": "unknown",
        "values": {
            "cost": None,
            "gmv": None,
            "roi": None,
            "payOrderCount": None,
        },
        "reason": (
            "今日场次级接口（report/today_live/room/data/get）未返回可用的消耗/GMV/ROI"
            "（字段缺失或全为 0），不做 0 冒充；页面按本地小时快照估算并标注"
        ),
        "platformCode": last_code,
        "platformMessage": last_error,
        "attempts": attempts,
        "raw": json.dumps(config_body, ensure_ascii=False, default=str)[:RAW_LIMIT]
        if config_body is not None
        else "",
        "fetchedAt": utcnow().isoformat(timespec="seconds"),
    }


def record_metric_result(advertiser_id: str, payload: dict) -> None:
    with _METRIC_LOCK:
        _METRIC_CACHE[advertiser_id] = {"at": time.time(), "value": payload}


def metric_status(advertiser_id: str) -> dict:
    """页面读取用：今日平台指标最近一次尝试结果（进程内缓存，不落库）。"""
    with _METRIC_LOCK:
        entry = _METRIC_CACHE.get(advertiser_id)
    if entry is None:
        return {
            "available": False,
            "reason": "尚未尝试今日场次指标接口（调度每 30 分钟一次）",
            "source": "",
            "unit": "unknown",
            "values": {"cost": None, "gmv": None, "roi": None, "payOrderCount": None},
            "fetchedAt": "",
        }
    if time.time() - float(entry["at"]) > METRIC_CACHE_TTL_SECONDS:
        payload = dict(entry["value"])
        payload["available"] = False
        payload["reason"] = "今日场次指标结果已过期（超过 35 分钟未刷新）"
        return payload
    return dict(entry["value"])


def sync_today_metrics(
    db, advertiser_id: str, day: date | None = None, *, token: str = ""
) -> dict:
    """取今日在播/已结束场次的平台指标；拿不到明确不可用，缓存供页面展示。"""
    day = day or bj_today()
    row = platform_session_row(db, advertiser_id, day)
    if row is None:
        payload = {
            "available": False,
            "roomId": "",
            "source": "",
            "unit": "unknown",
            "values": {"cost": None, "gmv": None, "roi": None, "payOrderCount": None},
            "reason": "今日暂无 today_live 场次，未尝试今日指标接口",
            "platformCode": None,
            "platformMessage": "",
            "fetchedAt": utcnow().isoformat(timespec="seconds"),
        }
        record_metric_result(advertiser_id, payload)
        return payload
    token = token or resolve_access_token(db)
    if not token:
        payload = {
            "available": False,
            "roomId": row.room_id,
            "source": "",
            "unit": "unknown",
            "values": {"cost": None, "gmv": None, "roi": None, "payOrderCount": None},
            "reason": "缺少千川 access_token，今日场次指标不可用",
            "platformCode": None,
            "platformMessage": "",
            "fetchedAt": utcnow().isoformat(timespec="seconds"),
        }
        record_metric_result(advertiser_id, payload)
        return payload
    payload = fetch_today_room_metrics(advertiser_id, row.room_id, token)
    record_metric_result(advertiser_id, payload)
    logger.info(
        "今日场次指标 advertiser_id=%s room_id=%s available=%s values=%s message=%s",
        advertiser_id,
        row.room_id,
        payload.get("available"),
        payload.get("values"),
        payload.get("platformMessage") or payload.get("reason"),
    )
    return payload


__all__ = [
    "LIST_PATH",
    "DETAIL_PATH",
    "REPORT_CONFIG_PATH",
    "REPORT_DATA_PATH",
    "LIST_FIELDS",
    "bj_today",
    "fetch_today_rooms",
    "fetch_room_detail",
    "fetch_today_room_metrics",
    "sync_today_sessions",
    "sync_today_metrics",
    "platform_session_row",
    "metric_status",
    "record_metric_result",
]
