"""今日/历史直播场次（today_live）读取与接入。

官方核实（2026-12）：report/live_room/analysis/get 是巨量引擎（labels/7）接口，
权限点「数据报表-电商直播数据」、接入能力「巨量PC」；本应用是千川应用/千川PC 版，
千川权限点表里没有它，因此 40002 是跨平台权限，不是路径/版本/账户问题。
**场次发现已切到 today_live/room/get**，v3 live_room/analysis 不再调用。

依据（官方文档，2026-12 核对；云端没有真实 token，返回结构以用户实测为准）：
- GET /open_api/v1.0/qianchuan/today_live/room/get/
  · 参数：advertiser_id、aweme_id（必填）、date_time=YYYY-MM-DD、
    room_status=ALL|LIVING|FINISH、ad_status=ALL|DELIVERY_OK|NO_DELIVERY、
    fields[]、page、page_size<=100；
  · 返回 data.room_list[]，其中 start_time 是「直播间创建时间」，不是实际开播时间；
  · date_time 能否回溯历史未实测：能返回就用于历史列表，不能就保留本地
    dim_live_room_session / live_plan_status_events 已抓到的场次，标「本地观测，无法回补」；
  · stat_cost 属标准推广口径，全域账户可能为 0，不作为本场消耗结论。
- GET /open_api/v1.0/qianchuan/today_live/room/detail/get/
  · 参数 advertiser_id + room_id；data.start_time 是「实际开播时间」；
  · 用户实测：5 个账户 4 个 LIVING、1 个 FINISH，实际开播与本地最后一条 DELIVERY_OK
    相差 0.1~0.2 分钟。
- 场次指标改用 uni_promotion/dimension_data/room/get（见 live_analysis_service）：
  room_id 是顶层参数，start_time=开播时间、end_time=下播/now；不传 data_period；
  metrics/unit 以 config/get 声明为准，全 0 按契约 §9.5.4 五步记录。
- GET /open_api/v1.0/qianchuan/report/today_live/room/config/get/
  GET /open_api/v1.0/qianchuan/report/today_live/room/data/get/
  · 按 SDK 精确参数调用：config 只传 advertiser_id + data_topics（两个枚举）；
    data 传 data_topic / dimensions(string[]) / metrics(string[]) / filters(object[]，空传 []) /
    start_time / end_time / order_by(object[]，空传 [])；本接口没有 data_period，也没有顶层 room_id；
  · 指标只取 config/get 声明内、且按消耗/GMV/ROI 语义命中的字段；声明里没有就不发，不猜字段；
  · 单位按声明换算；`ROOM_PRODUCT_LIST` 声明里有 room_id 但 data/get 传 room_id 会被拒，禁止传；
  · 拿到 >0 的值才 available=true，否则明确返回不可用，不用 0 冒充。

接入边界：
- 今日场次写入 dim_live_room_session（source=today_live，start_basis=platform_detail），
  不改历史 A 场次窗口，也不改小时桶归因逻辑；
- 直播盯盘本场起点优先取 detail 的 start_time，本地 DELIVERY_OK 只做兜底；
- 今日指标只放进程内缓存供页面读取可用性，不写事实表（单位未确认，避免污染历史口径）。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import case, select

from app.core.clock import utcnow
from app.core import singleflight
from app.core.config import settings
from app.datasource.auth import resolve_access_token
from app.datasource.base import SourceStatus, error_code, is_permission_denied
from app.datasource.qianchuan import QianchuanSource
from app.db.session import run_write
from app.models.advertising import Advertiser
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

# 今日直播大屏只允许这两个 data_topic 枚举（SDK 原文）
REPORT_TOPICS = ("ROOM_FLOW_PERFORMANCE", "ROOM_PRODUCT_LIST")
# 运行机实测 config/get 返回的是 board_* 别名，不是 SDK 枚举名：
# board_traffic_source / board_product_list；声明查找必须归一化，
# 但 data/get 仍按 SDK 枚举发 ROOM_*（不拿平台别名猜请求参数）。
REPORT_TOPIC_ALIASES = {
    "board_traffic_source": "ROOM_FLOW_PERFORMANCE",
    "board_product_list": "ROOM_PRODUCT_LIST",
}
# 消耗 / GMV / ROI / 订单 的语义候选：只作为「声明里挑哪个字段」的优先级，
# 未出现在 config/get metrics[].field 里的候选一律不发（不猜字段）。
REPORT_METRIC_CANDIDATES = {
    "cost": (
        "stat_cost",
        "stat_cost_for_roi2",
        "total_live_cost_flow_ecom",
        "live_cost_per_product",
        "cost",
    ),
    "gmv": (
        "total_live_pay_order_gmv_flow_ecom",
        "luban_live_pay_order_gmv",
        "total_pay_order_gmv_for_roi2",
        "pay_order_gmv",
    ),
    "roi": (
        "ad_live_prepay_and_pay_order_gmv_roi",
        "total_prepay_and_pay_order_roi2",
        "live_pay_order_roi_per_product",
        "pay_order_roi",
    ),
    "orders": (
        "total_live_pay_order_count_flow_ecom",
        "luban_live_pay_order_count",
        "total_pay_order_count_for_roi2",
        "pay_order_count",
    ),
}
# config/get metrics[].unit 枚举（官方）：0 无单位 / 1 千分之一分 / 2 分 / 3 元 / 4 个 / 10 百分比
# SDK 示例也可能给中文单位，这里同时兼容。
_AMOUNT_UNIT_SCALES = {
    "1": 0.00001,
    "千分之一分": 0.00001,
    "2": 0.01,
    "分": 0.01,
    "3": 1.0,
    "元": 1.0,
}
_RATIO_UNIT_SCALES = {"10": 0.01, "百分比": 0.01}


def unit_scale(role: str, unit) -> float:
    """按声明单位把原值换算成「元 / 倍 / 个」；未声明或未知单位按原值返回。"""
    text = str(unit if unit is not None else "").strip()
    if role in ("roi", "settle_roi"):
        return _RATIO_UNIT_SCALES.get(text, 1.0)
    if role in ("cost", "gmv", "settle_amount", "refund_amount"):
        return _AMOUNT_UNIT_SCALES.get(text, 1.0)
    return 1.0
METRIC_CACHE_TTL_SECONDS = 35 * 60
RAW_LIMIT = 4000

# 平台错误原文形如 "code=40000 xxx request_id=abcd"，解析出来单独返回给前端
PLATFORM_CODE_PATTERN = re.compile(r"code=(\d{3,6})")
REQUEST_ID_PATTERN = re.compile(r"request_id=([A-Za-z0-9_\-]+)")


def _request_id(message: str) -> str:
    found = REQUEST_ID_PATTERN.search(str(message or ""))
    return found.group(1) if found else ""


def _body_request_id(body: dict | None) -> str:
    """成功响应也取 request_id；平台有时只回 log_id。"""
    if not isinstance(body, dict):
        return ""
    for key in ("request_id", "log_id"):
        value = str(body.get(key) or "").strip()
        if value:
            return value
    data = body.get("data")
    if isinstance(data, dict):
        for key in ("request_id", "log_id"):
            value = str(data.get(key) or "").strip()
            if value:
                return value
    return ""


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


def first_avatar_url(value) -> str:
    """today_live 的 aweme_avatar 是 URL 数组（也可能是字符串/字典），取第一个可用地址。

    抖音头像直链带签名与过期时间，只作为缓存原值；页面统一读后端代理地址。
    """
    if isinstance(value, dict):
        value = value.get("url_list") or value.get("urls") or value.get("url") or ""
    if isinstance(value, (list, tuple)):
        for item in value:
            text = first_avatar_url(item)
            if text:
                return text
        return ""
    text = str(value or "").strip()
    return text if text.startswith("http") else ""


def _request(path: str, params: dict, token: str, retries: int = 2) -> tuple[dict | None, str]:
    return material_board_service._get(path, params, token, retries=retries, ttl=0)


def _error_payload(message: str) -> dict:
    """统一把平台错误码/原文/request_id 带出，调用方据此区分 permission_denied / error。"""
    denied = is_permission_denied(message)
    text = str(message or "")
    match = PLATFORM_CODE_PATTERN.search(text)
    return {
        "status": SourceStatus.PERMISSION_DENIED if denied else SourceStatus.ERROR,
        "platformCode": int(match.group(1)) if match else None,
        "platformMessage": text,
        "requestId": _request_id(text),
        "errors": [text],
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


def _close_absent_sessions(
    db, advertiser_id: str, day: date, seen_room_ids: set[str], *, min_age_hours: int = 2
) -> int:
    """消失即收尾：今日仍在 LIVING、但平台本次列表已不再返回的场次标 FINISH。

    today_live/room/get 默认返回 LIVING + FINISH，正常下播会带 FINISH 行并被
    `_apply_sessions` 更新；这里兜底平台「整场消失」的情况，否则 DB 会永久停在
    LIVING，直播大屏会一直拉旧场。只收尾开播超过 min_age_hours 的场次，
    避免平台偶发空列表把刚开播的场次误关。不伪造 end_time，只改状态并留原因。
    """
    cutoff = utcnow() - timedelta(hours=min_age_hours)
    closed = 0

    def _apply() -> None:
        nonlocal closed
        closed = 0
        rows = db.scalars(
            select(DimLiveRoomSession).where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.stat_date == day,
                DimLiveRoomSession.room_status == "LIVING",
            )
        ).all()
        for row in rows:
            if row.room_id in seen_room_ids:
                continue
            if row.room_start_at is not None and row.room_start_at > cutoff:
                continue
            row.room_status = "FINISH"
            row.end_time_raw = row.end_time_raw or "platform_absent"
            row.fetched_at = utcnow()
            closed += 1
            logger.info(
                "场次消失收尾 advertiser_id=%s room_id=%s 开播=%s（列表已不再返回，标 FINISH）",
                advertiser_id,
                row.room_id,
                row.room_start_at,
            )

    if run_write(db, _apply, label="场次消失收尾"):
        return closed
    return 0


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
            if item.get("aweme_avatar"):
                row.aweme_avatar = item["aweme_avatar"]
                row.aweme_avatar_at = utcnow()
            if item.get("aweme_name"):
                row.aweme_name = item["aweme_name"]
            row.room_start_at = item["room_start_at"]
            row.room_end_at = item["room_end_at"]
            row.room_status = item["room_status"]
            row.stat_date = day
            row.start_basis = item["start_basis"]
            row.start_time_raw = item["start_time_raw"]
            row.end_time_raw = item["end_time_raw"]
            row.source = "today_live"
            row.fetched_at = utcnow()
        # 账户级头像：账户下拉框要用「该账户对应抖音号」的头像。
        # 一个账户可授权多个抖音号，这里只留第一份可用头像并记下 aweme_id，
        # 供 /live-analysis/aweme-avatar 只按 advertiserId 也能代理。
        candidate = next((item for item in items if item.get("aweme_avatar")), None)
        if candidate is not None:
            account = db.scalars(
                select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
            ).first()
            if account is not None:
                account.aweme_avatar = candidate["aweme_avatar"]
                account.aweme_name = candidate.get("aweme_name") or account.aweme_name or ""
                account.aweme_id = candidate.get("aweme_id") or account.aweme_id or ""
                account.aweme_avatar_at = utcnow()

    if not run_write(db, _apply, label="今日直播场次落库"):
        return 0, 0
    return created, updated


LOCAL_ONLY_MESSAGE = (
    "当前应用为千川应用：v3 report/live_room/analysis/get 属巨量引擎接口（权限点"
    "「数据报表-电商直播数据」，接入能力「巨量PC」），千川应用无该权限，已停用。"
    "today_live/room/get 的 date_time 回溯未返回历史场次，历史列表仅保留本地已观测到的"
    "场次（本地观测，无法回补）。"
)
HISTORY_PROBES = (1, 7, 30, 180)
HISTORY_MAX_DAYS = 31
HISTORY_CACHE_SECONDS = 6 * 60 * 60

_HISTORY_CACHE: dict[str, dict] = {}


def _base(advertiser_id: str, day: date) -> dict:
    return {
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


def _aweme_ids(db, advertiser_id: str, token: str) -> tuple[list[str], dict | None]:
    source = QianchuanSource(db, access_token=token)
    awemes = source.fetch_aweme_authorized(advertiser_id)
    if awemes.get("status") != SourceStatus.OK:
        return [], _error_payload(str(awemes.get("message") or "授权抖音号拉取失败"))
    ids = [
        str(item.get("awemeId") or "")
        for item in ((awemes.get("data") or {}).get("awemes") or [])
        if item.get("awemeId")
    ]
    if not ids:
        return [], {
            "status": SourceStatus.EMPTY,
            "platformCode": 0,
            "platformMessage": "",
            "errors": ["账户下无授权抖音号，today_live 无法调用"],
        }
    return ids, None


def _sync_day(
    db, advertiser_id: str, day: date, token: str, aweme_ids: list[str]
) -> dict:
    """单日 today_live 场次：列表拿 room_id，detail 拿实际开播，再幂等落维表。"""
    base = _base(advertiser_id, day)
    # 多个抖音号可能返回同一 room_id：按 room_id 去重，并记住对应的 aweme_id
    rooms: dict[str, dict] = {}
    errors: list[str] = []
    platform_error: dict = {}
    for aweme_id in aweme_ids:
        fetched = fetch_today_rooms(advertiser_id, aweme_id, day, token)
        if fetched.get("status") == SourceStatus.PERMISSION_DENIED:
            return {
                **base,
                "status": SourceStatus.PERMISSION_DENIED,
                "platformCode": fetched.get("platformCode"),
                "platformMessage": fetched.get("platformMessage") or "",
                "requestId": fetched.get("requestId") or "",
                "errors": list(fetched.get("errors") or []),
            }
        if fetched.get("status") == SourceStatus.ERROR and not platform_error:
            # 保留平台 code / message / request_id：前端红条要能看到具体原因
            platform_error = {
                "platformCode": fetched.get("platformCode"),
                "platformMessage": fetched.get("platformMessage") or "",
                "requestId": fetched.get("requestId") or "",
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
        # 当天没有 LIVING / FINISH 场次是正常空结果，不写进 errors（避免被记成同步失败）
        closed = _close_absent_sessions(db, advertiser_id, day, set())
        return {**base, "errors": errors, "closed": closed, **platform_error}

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
                "场次开播对齐 advertiser_id=%s room_id=%s 平台实际开播=%s "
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
                # 抖音头像：list / detail 都可能返回，取第一个 URL；只缓存原值，
                # 页面读 /live-analysis/aweme-avatar 代理地址（签名直链会过期）
                "aweme_avatar": first_avatar_url(
                    data.get("aweme_avatar") or row.get("aweme_avatar")
                ),
                "aweme_name": str(
                    data.get("aweme_name") or data.get("aweme_nickname")
                    or row.get("aweme_name") or row.get("aweme_nickname") or ""
                )[:128],
                "room_start_at": to_utc(start_local),
                "room_end_at": to_utc(end_local) if end_local else None,
                "room_status": status,
                "start_basis": basis,
                "start_time_raw": (detail_start_text or list_start_text)[:32],
                "end_time_raw": end_text[:32],
            }
        )
    created, updated = _apply_sessions(db, advertiser_id, items, day)
    closed = _close_absent_sessions(db, advertiser_id, day, set(rooms))
    return {
        **base,
        "rooms": len(items),
        "created": created,
        "updated": updated,
        "closed": closed,
        "platformStarts": platform_starts,
        "errors": errors,
        "status": SourceStatus.OK if items else SourceStatus.EMPTY,
        **platform_error,
    }


def sync_today_sessions(
    db, advertiser_id: str, day: date | None = None, *, token: str = ""
) -> dict:
    """today_live：拉指定日期（默认今天）的 LIVING / FINISH 场次并落维表。

    返回的 platformStarts 里带「平台实际开播 - 本地最后一条 DELIVERY_OK」的秒数。
    """
    day = day or bj_today()
    token = token or resolve_access_token(db)
    base = _base(advertiser_id, day)
    if not token:
        return {**base, "status": SourceStatus.ERROR, "errors": ["缺少千川 access_token"]}
    aweme_ids, error = _aweme_ids(db, advertiser_id, token)
    if error is not None:
        return {**base, **error}
    return _sync_day(db, advertiser_id, day, token, aweme_ids)


def probe_history_capability(
    advertiser_id: str, token: str, aweme_ids: list[str], probes: tuple[int, ...] = HISTORY_PROBES
) -> dict:
    """实测 today_live 的 date_time 能否回溯：T-1 / T-7 / T-30 / T-180。"""
    today = bj_today()
    results: list[dict] = []
    supported = False
    for offset in probes:
        day = today - timedelta(days=offset)
        count = 0
        sample: dict = {}
        errors: list[str] = []
        for aweme_id in aweme_ids:
            fetched = fetch_today_rooms(advertiser_id, aweme_id, day, token)
            rows = fetched.get("rows") or []
            count += len(rows)
            if rows and not sample:
                sample = rows[0]
            errors.extend(fetched.get("errors") or [])
            if fetched.get("status") == SourceStatus.PERMISSION_DENIED:
                break
        if count:
            supported = True
        results.append(
            {
                "offsetDays": offset,
                "date": day.isoformat(),
                "rows": count,
                "sampleRoom": {
                    "roomId": str(sample.get("room_id") or ""),
                    "status": str(sample.get("room_status") or ""),
                    "startTime": str(sample.get("start_time") or ""),
                }
                if sample
                else {},
                "errors": errors[:2],
            }
        )
    return {"supported": supported, "probes": results, "probedAt": utcnow().isoformat(timespec="seconds")}


def _history_supported(
    advertiser_id: str, token: str, aweme_ids: list[str]
) -> dict:
    cached = _HISTORY_CACHE.get(advertiser_id)
    now = time.time()
    if cached and now - float(cached.get("at") or 0) < HISTORY_CACHE_SECONDS:
        return cached["value"]
    value = probe_history_capability(advertiser_id, token, aweme_ids)
    _HISTORY_CACHE[advertiser_id] = {"at": now, "value": value}
    logger.info(
        "today_live 历史回溯能力 advertiser_id=%s supported=%s probes=%s",
        advertiser_id,
        value["supported"],
        [(item["offsetDays"], item["rows"]) for item in value["probes"]],
    )
    return value


def sync_history_sessions(
    db,
    advertiser_id: str,
    start_date: date,
    end_date: date,
    *,
    token: str = "",
) -> dict:
    """历史场次：today_live 能回溯就按天补；不能就明确 local_only，不报 40002。

    先探测 T-1/T-7/T-30/T-180，任意一天有场次才认为支持历史；支持时只补
    [start_date, end_date) 内最近 31 天，避免一次性打满上游接口。
    """
    today = bj_today()
    end = min(end_date, today)
    base = _base(advertiser_id, end)
    base.update({"days": 0, "historySupported": None, "probes": [], "message": ""})
    if start_date >= end:
        return {**base, "status": SourceStatus.EMPTY, "message": "区间内无需回溯历史"}
    token = token or resolve_access_token(db)
    if not token:
        return {**base, "status": SourceStatus.ERROR, "errors": ["缺少千川 access_token"]}
    aweme_ids, error = _aweme_ids(db, advertiser_id, token)
    if error is not None:
        return {**base, **error}
    support = _history_supported(advertiser_id, token, aweme_ids)
    probes = support.get("probes") or []
    if not support.get("supported"):
        return {
            **base,
            "status": "local_only",
            "historySupported": False,
            "probes": probes,
            "message": LOCAL_ONLY_MESSAGE,
        }
    start = max(start_date, end - timedelta(days=HISTORY_MAX_DAYS))
    days: list[date] = []
    cursor = start
    while cursor < end:
        days.append(cursor)
        cursor += timedelta(days=1)
    total_rooms = created_total = updated_total = 0
    errors: list[str] = []
    platform_error: dict = {}
    platform_starts: list[dict] = []
    for day in days:
        result = _sync_day(db, advertiser_id, day, token, aweme_ids)
        total_rooms += int(result.get("rooms") or 0)
        created_total += int(result.get("created") or 0)
        updated_total += int(result.get("updated") or 0)
        errors.extend(result.get("errors") or [])
        platform_starts.extend(result.get("platformStarts") or [])
        if result.get("platformMessage") and not platform_error:
            platform_error = {
                "platformCode": result.get("platformCode"),
                "platformMessage": result.get("platformMessage") or "",
                "requestId": result.get("requestId") or "",
            }
    return {
        **base,
        "rooms": total_rooms,
        "created": created_total,
        "updated": updated_total,
        "days": len(days),
        "historySupported": True,
        "probes": probes,
        "platformStarts": platform_starts,
        "errors": errors,
        "status": SourceStatus.OK if total_rooms else SourceStatus.EMPTY,
        "message": f"today_live 支持历史回溯，已补 {len(days)} 天",
        **platform_error,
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
# 抖音头像：库里只存签名直链原值，页面读后端代理（直链会过期）
# ---------------------------------------------------------------------------

# 抖音头像直链带签名与过期时间（约 1 小时级），不能给前端长期缓存；
# 这里用 10 分钟短缓存 + 回源 today_live 刷新，代理地址本身稳定不变。
AVATAR_TTL_SECONDS = 10 * 60
_AVATAR_CACHE: dict[tuple[str, str], dict] = {}
_AVATAR_LOCK = threading.Lock()


def avatar_proxy_path(advertiser_id: str, aweme_id: str = "") -> str:
    """前端 <img src> 用的稳定地址（相对 api_prefix；签名刷新由代理负责）。"""
    query = urlencode({"advertiserId": advertiser_id, "awemeId": aweme_id or ""})
    return f"{settings.api_prefix}/live-analysis/aweme-avatar?{query}"


def _avatar_from_db(db, advertiser_id: str, aweme_id: str) -> dict:
    """库里最近一次同步到的头像原值（场次表优先，账户表兜底）。"""
    query = select(DimLiveRoomSession).where(
        DimLiveRoomSession.advertiser_id == advertiser_id,
        DimLiveRoomSession.aweme_avatar != "",
    )
    if aweme_id:
        query = query.where(DimLiveRoomSession.aweme_id == aweme_id)
    row = db.scalars(
        query.order_by(
            DimLiveRoomSession.aweme_avatar_at.desc(), DimLiveRoomSession.id.desc()
        )
    ).first()
    if row is not None:
        return {
            "url": row.aweme_avatar,
            "awemeId": row.aweme_id or "",
            "awemeName": row.aweme_name or "",
            "roomTitle": row.room_title or "",
            "at": row.aweme_avatar_at,
        }
    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
    ).first()
    if account is not None and account.aweme_avatar:
        return {
            "url": account.aweme_avatar,
            "awemeId": account.aweme_id or "",
            "awemeName": account.aweme_name or "",
            "roomTitle": "",
            "at": account.aweme_avatar_at,
        }
    return {}


def _fetch_avatar_now(db, advertiser_id: str, aweme_id: str) -> dict:
    """回源 today_live/room/get 取最新头像；失败返回空，不抛异常影响图片请求。"""
    token = resolve_access_token(db)
    if not token or not aweme_id:
        return {}
    fetched = fetch_today_rooms(advertiser_id, aweme_id, bj_today(), token)
    rows = [item for item in (fetched.get("rows") or []) if isinstance(item, dict)]
    if not rows:
        return {}
    # 在播场次优先，其次按开播时间最新的
    rows.sort(
        key=lambda item: (
            0 if str(item.get("room_status") or "").upper() == "LIVING" else 1,
            str(item.get("start_time") or ""),
        )
    )
    for item in rows:
        url = first_avatar_url(item.get("aweme_avatar"))
        if not url:
            continue
        return {
            "url": url,
            "awemeId": aweme_id,
            "awemeName": str(item.get("aweme_name") or item.get("aweme_nickname") or "")[:128],
            "roomTitle": str(item.get("room_title") or ""),
            "at": utcnow(),
        }
    return {}


def resolve_aweme_avatar(db, advertiser_id: str, aweme_id: str = "") -> dict:
    """稳定头像解析：内存短缓存 → 库内原值 → 回源刷新。

    返回 url 为空表示暂无可用头像（前端展示占位图，不裂图）。
    只对库里存在的账户回源，避免任意 advertiserId 触发上游请求。
    """
    advertiser_id = str(advertiser_id or "").strip()
    aweme_id = str(aweme_id or "").strip()
    if not advertiser_id:
        return {"url": "", "reason": "缺少 advertiserId"}
    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
    ).first()
    if aweme_id and account is not None and aweme_id != (account.aweme_id or ""):
        # 只接受该账户真实同步过的抖音号，避免匿名请求拿任意 awemeId 触发上游
        matched = db.scalars(
            select(DimLiveRoomSession.id)
            .where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.aweme_id == aweme_id,
            )
            .limit(1)
        ).first()
        if not matched:
            aweme_id = ""
    key = (advertiser_id, aweme_id)
    now = time.time()
    with _AVATAR_LOCK:
        cached = _AVATAR_CACHE.get(key)
    if cached and now - float(cached["at"]) < AVATAR_TTL_SECONDS:
        return {**cached["value"], "source": "cache"}

    known = account is not None
    value = _avatar_from_db(db, advertiser_id, aweme_id) if known else {}
    fresh = bool(
        value.get("at")
        and (utcnow() - value["at"]).total_seconds() < AVATAR_TTL_SECONDS
    )
    if not fresh and known:
        refreshed = _fetch_avatar_now(db, advertiser_id, aweme_id or (value.get("awemeId") or ""))
        if refreshed:
            value = {**value, **refreshed}
            fresh = True
    if not value.get("url"):
        return {"url": "", "awemeId": aweme_id, "reason": "暂无抖音头像（未同步到 aweme_avatar）"}
    result = {
        "url": value["url"],
        "awemeId": value.get("awemeId") or aweme_id,
        "awemeName": value.get("awemeName") or "",
        "roomTitle": value.get("roomTitle") or "",
        "source": "today_live" if fresh else "db",
        "stale": not fresh,
        "fetchedAt": value["at"].isoformat(timespec="seconds") if value.get("at") else "",
        "expiresInSeconds": int(
            max(AVATAR_TTL_SECONDS - (time.time() - float(cached["at"])), 0)
        ) if cached else AVATAR_TTL_SECONDS,
    }
    with _AVATAR_LOCK:
        _AVATAR_CACHE[key] = {"at": time.time(), "value": result}
    return result


# ---------------------------------------------------------------------------
# 今日本场消耗 / GMV / ROI：只尝试读取，拿不到明确不可用
# ---------------------------------------------------------------------------


def _decl_items(value) -> list[dict]:
    """config/get 的 dimensions/metrics 声明归一化：字符串与对象数组都认。"""
    items: list[dict] = []
    for item in value or []:
        if isinstance(item, str):
            field = item.strip()
            items.append({"field": field, "name": "", "unit": "", "sortable": False})
        elif isinstance(item, dict):
            field = str(item.get("field") or item.get("name") or "").strip()
            if not field:
                continue
            items.append(
                {
                    "field": field,
                    "name": str(item.get("name") or ""),
                    "unit": str(item.get("unit") if item.get("unit") is not None else ""),
                    "sortable": bool(item.get("sortable")),
                }
            )
    return items


def fetch_room_report_config(advertiser_id: str, token: str) -> dict:
    """report/today_live/room/config/get：按 SDK 只传 advertiser_id + data_topics。

    `data_topics` 只有两个合法枚举：ROOM_FLOW_PERFORMANCE / ROOM_PRODUCT_LIST。
    该接口没有 room_id 参数；声明是 data/get 唯一合法的维度/指标来源。
    """
    params = {
        "advertiser_id": advertiser_id,
        "data_topics": json.dumps(list(REPORT_TOPICS)),
    }
    body, error = _request(REPORT_CONFIG_PATH, params, token, retries=1)
    if body is None:
        text = error or "room/config 调用失败"
        code = error_code(text)
        return {
            "status": _error_payload(text)["status"],
            "message": text,
            "topics": {},
            "params": params,
            "raw": "",
            "platformCode": code,
            "requestId": _request_id(text),
            # 40100 是限流：必须记录并走退避，不能当参数错误
            "rateLimited": code == 40100 or "40100" in text,
        }
    data = body.get("data") or {}
    blocks = (
        data.get("custom_config_datas")
        or data.get("data_topics")
        or data.get("config_datas")
        or []
    )
    topics: dict[str, dict] = {}
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        platform_topic = str(block.get("data_topic") or "").strip()
        if not platform_topic:
            continue
        topic = REPORT_TOPIC_ALIASES.get(platform_topic, platform_topic)
        if topic in topics:
            continue
        topics[topic] = {
            "platformTopic": platform_topic,
            "dimensions": _decl_items(block.get("dimensions")),
            "metrics": _decl_items(block.get("metrics")),
        }
    return {
        "status": SourceStatus.OK if topics else SourceStatus.EMPTY,
        "message": "" if topics else "room/config 返回缺少 custom_config_datas 声明",
        "topics": topics,
        "params": params,
        # 探针必须能看到声明原文（哪怕很长），不能静默截断后当成完整响应
        "raw": json.dumps(body, ensure_ascii=False, default=str),
        "platformCode": int(body.get("code") or 0),
        "requestId": _body_request_id(body),
        "rateLimited": False,
    }


def _pick_report_metrics(declaration: dict) -> dict:
    """在 config 声明内按语义挑字段；返回 role -> {field, unit, scale}。"""
    declared = {item["field"]: item for item in declaration.get("metrics") or []}
    selected: dict[str, dict] = {}
    for role, candidates in REPORT_METRIC_CANDIDATES.items():
        for candidate in candidates:
            if candidate not in declared:
                continue
            unit = declared[candidate].get("unit") or ""
            selected[role] = {
                "field": candidate,
                "unit": str(unit),
                "scale": unit_scale(role, unit),
            }
            break
    return selected


def _flatten_metric_row(row: dict) -> dict:
    """data/get 行是 dimensions{}/metrics{} 嵌套；拍平成字段名 → 值。"""
    flat: dict = {}
    for key in ("dimensions", "metrics"):
        block = row.get(key)
        if isinstance(block, dict):
            flat.update(block)
    flat.update({key: value for key, value in row.items() if key not in ("dimensions", "metrics")})
    return flat


def _order_by_param_error(error: str) -> bool:
    text = str(error or "")
    return any(token in text for token in ("40000", "400153")) and (
        "order_by" in text or "排序" in text
    )


def fetch_today_room_metrics(advertiser_id: str, room_id: str, token: str) -> dict:
    """report/today_live/room/{config,data}/get 取今日本场指标（SDK 精确参数）。

    参数约束：
    - config：advertiser_id + data_topics(两个枚举)，无 room_id；
    - data：data_topic / dimensions(string[]) / metrics(string[]) / filters(object[]，空传 []) /
      start_time / end_time / order_by(object[]，空传 []) / page=1 / page_size=100；
      该接口没有 data_period，也没有顶层 room_id，`ROOM_PRODUCT_LIST` 禁止传 room_id；
    - dimensions/metrics 只来自 config 声明；消耗/GMV/ROI 任一未声明就不发请求、不用 0 补。

    任何一步失败或字段全 0，都返回 available=False + 平台原文；不写 0、不猜字段。
    """
    attempts: list[dict] = []
    config = fetch_room_report_config(advertiser_id, token)
    attempts.append(
        {
            "path": REPORT_CONFIG_PATH,
            "status": "ok" if config["status"] == SourceStatus.OK else "error",
            "message": config.get("message") or "",
            "params": config.get("params") or {},
        }
    )
    flow = (config.get("topics") or {}).get("ROOM_FLOW_PERFORMANCE") or {}
    roles = _pick_report_metrics(flow)
    missing = [role for role in ("cost", "gmv", "roi") if role not in roles]
    if config["status"] != SourceStatus.OK or not flow:
        reason = (
            config.get("message")
            or "room/config 未声明 ROOM_FLOW_PERFORMANCE，未发 data/get"
        ) + "；未发 data/get，不做 0 冒充"
        return {
            "available": False,
            "roomId": room_id,
            "source": "",
            "dataTopic": "ROOM_FLOW_PERFORMANCE",
            "unit": "unknown",
            "values": {"cost": None, "gmv": None, "roi": None, "payOrderCount": None},
            "reason": reason,
            "platformCode": error_code(config.get("message") or ""),
            "platformMessage": config.get("message") or "",
            "attempts": attempts,
            "raw": config.get("raw") or "",
            "fetchedAt": utcnow().isoformat(timespec="seconds"),
        }
    if missing:
        reason = (
            "room/config 的 ROOM_FLOW_PERFORMANCE 声明里缺少消耗/GMV/ROI 字段（缺：{}）；"
            "按「声明里没有就不发」不请求 data/get，也不用 0 补".format("、".join(missing))
        )
        return {
            "available": False,
            "roomId": room_id,
            "source": "",
            "dataTopic": "ROOM_FLOW_PERFORMANCE",
            "unit": "unknown",
            "values": {"cost": None, "gmv": None, "roi": None, "payOrderCount": None},
            "reason": reason,
            "platformCode": 0,
            "platformMessage": "",
            "attempts": attempts,
            "raw": config.get("raw") or "",
            "fetchedAt": utcnow().isoformat(timespec="seconds"),
        }

    declared_dims = [item["field"] for item in flow.get("dimensions") or []]
    # ROOM_FLOW_PERFORMANCE 声明里有 room_id 时优先按 room_id 取，再在本地挑本场；
    # ROOM_PRODUCT_LIST 禁止传 room_id，这里只查 flow 主题，不涉及该主题。
    dimensions = ["room_id"] if "room_id" in declared_dims else declared_dims[:1]
    metrics = [roles[role]["field"] for role in ("cost", "gmv", "roi", "orders") if role in roles]
    now = bj_now()
    start_text = now.replace(hour=0, minute=0, second=0, microsecond=0).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    params = {
        "advertiser_id": advertiser_id,
        "data_topic": "ROOM_FLOW_PERFORMANCE",
        "dimensions": json.dumps(dimensions),
        "metrics": json.dumps(metrics),
        "filters": json.dumps([]),
        "start_time": start_text,
        "end_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "order_by": json.dumps([{"field": metrics[0], "type": 2}]),
        "page": 1,
        "page_size": 100,
    }
    body, error = _request(REPORT_DATA_PATH, params, token, retries=1)
    order_by_shape = "sdk_object"
    if body is None and _order_by_param_error(error):
        # 唯一降级：order_by 必填但允许空数组；记录失败原因，不再试字符串/省略等形状
        fallback = dict(params)
        fallback["order_by"] = json.dumps([])
        attempts.append(
            {
                "path": REPORT_DATA_PATH,
                "topic": "ROOM_FLOW_PERFORMANCE",
                "status": "order_by_rejected",
                "message": error or "",
                "params": params,
            }
        )
        body, error = _request(REPORT_DATA_PATH, fallback, token, retries=1)
        params = fallback
        order_by_shape = "empty_array"
    attempts.append(
        {
            "path": REPORT_DATA_PATH,
            "topic": "ROOM_FLOW_PERFORMANCE",
            "status": "ok" if body is not None else "error",
            "message": error or "",
            "params": params,
            "orderByShape": order_by_shape,
        }
    )
    if body is None:
        message = error or "room/data 调用失败"
        return {
            "available": False,
            "roomId": room_id,
            "source": "",
            "dataTopic": "ROOM_FLOW_PERFORMANCE",
            "unit": "declared",
            "values": {"cost": None, "gmv": None, "roi": None, "payOrderCount": None},
            "reason": f"今日场次级接口 room/data 失败：{message}；不做 0 冒充",
            "platformCode": error_code(message),
            "platformMessage": message,
            "attempts": attempts,
            "raw": "",
            "fetchedAt": utcnow().isoformat(timespec="seconds"),
        }

    data = body.get("data") or {}
    rows = [item for item in (data.get("rows") or data.get("list") or []) if isinstance(item, dict)]
    flat_rows = [_flatten_metric_row(item) for item in rows]
    if "room_id" in dimensions:
        flat_rows = [
            item for item in flat_rows if str(item.get("room_id") or "") == str(room_id)
        ]
    totals = {role: 0.0 for role in roles}
    hits = {role: False for role in roles}
    for item in flat_rows:
        for role, meta in roles.items():
            value = _num(item.get(meta["field"]))
            if value is None:
                continue
            hits[role] = True
            totals[role] += value * meta["scale"]
    cost = totals["cost"] if hits["cost"] else None
    gmv = totals["gmv"] if hits["gmv"] else None
    roi = totals["roi"] if hits["roi"] else None
    orders = totals.get("orders") if hits.get("orders") else None
    roi_source = "platform" if roi is not None else ""
    if roi is None and cost and gmv:
        roi = gmv / cost
        roi_source = "computed"
    values = {
        "cost": round(cost, 2) if cost is not None else None,
        "gmv": round(gmv, 2) if gmv is not None else None,
        "roi": round(roi, 4) if roi is not None else None,
        "payOrderCount": orders,
        "costField": roles.get("cost", {}).get("field", ""),
        "gmvField": roles.get("gmv", {}).get("field", ""),
        "roiField": roles.get("roi", {}).get("field", ""),
        "payOrderField": roles.get("orders", {}).get("field", ""),
        "roiSource": roi_source,
    }
    available = any(values[key] is not None and values[key] > 0 for key in ("cost", "gmv", "roi"))
    return {
        "available": available,
        "roomId": room_id,
        "source": REPORT_DATA_PATH,
        "dataTopic": "ROOM_FLOW_PERFORMANCE",
        "unit": "declared",
        "units": {role: meta["unit"] for role, meta in roles.items()},
        "values": values if available else {
            "cost": None,
            "gmv": None,
            "roi": None,
            "payOrderCount": None,
        },
        "reason": "" if available else (
            "room/data 有 {} 行但未取到非 0 消耗/GMV/ROI（按声明字段 {}）；"
            "不做 0 冒充，页面按本地小时快照估算并标注".format(
                len(flat_rows), "/".join(metrics)
            )
        ),
        "platformCode": 0,
        "platformMessage": "",
        "attempts": attempts,
        "raw": json.dumps(body, ensure_ascii=False, default=str)[:RAW_LIMIT],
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


# ---------------------------------------------------------------------------
# 在播账户轻量列表（大屏改为按账户独立刷新后的「谁在播」入口）
# ---------------------------------------------------------------------------

ACCOUNTS_CACHE_TTL_SECONDS = 30
# 平台失败时，上次成功「在播」结果最多沿用的时长；超过就不再当在播（避免旧场常驻）
BOARD_STALE_MAX_SECONDS = 15 * 60
# 手动刷新（refresh=true）最短间隔：与整屏一致，避免前端连点把上游打满
BOARD_ACCOUNTS_MANUAL_MIN_SECONDS = 10

# 只有「今天谁在播、几点开播」这类轻量信息，不建卡片、不拉素材
_ACCOUNTS_CACHE: dict[str, dict] = {}
# 每个账户最近一次成功结果：平台失败时用它兜底，不清空列表
_ACCOUNTS_LAST_OK: dict[str, dict] = {}
_ACCOUNTS_LOCK = threading.Lock()


def _account_errors(advertiser_id: str, stage: str, message: str) -> dict:
    """平台错误原文：前端红条要能显示 code / message / request_id。"""
    text = str(message or "")
    match = PLATFORM_CODE_PATTERN.search(text)
    return {
        "advertiserId": advertiser_id,
        "stage": stage,
        "code": int(match.group(1)) if match else None,
        "message": text,
        "requestId": _request_id(text),
        "degraded": False,
    }


def _account_aweme_ids(account: Advertiser, db, token: str) -> tuple[list[str], dict | None]:
    """优先用账户上已落库的抖音号；没有才回源授权列表（轻量接口少打一次上游）。"""
    if account.aweme_id:
        return [str(account.aweme_id)], None
    return _aweme_ids(db, account.advertiser_id, token)


def _collect_account_live(account: Advertiser, day: date, token: str, db) -> tuple[dict | None, list[dict]]:
    """单账户：today_live/room/get 找 LIVING 场次，detail/get 取实际开播/结束。

    返回 (在播账户项 or None, 错误列表)；同一账户多个 LIVING 场次取开播最早的那场。

    在播判定不只信 `room_status=LIVING`：平台可能返回陈旧的 LIVING 行，
    必须用 detail 的 `end_time` 与当前北京时间交叉校验；`end_time` 已过、
    detail 状态为 FINISH、开播时间在未来（>5 分钟）都排除。每个候选都写
    `直播大屏在播判定` 日志（account/room/status/start/end/是否计入/原因）。
    """
    advertiser_id = account.advertiser_id
    now_local = bj_now()
    aweme_ids, aweme_error = _account_aweme_ids(account, db, token)
    if aweme_error:
        return None, [
            _account_errors(
                advertiser_id,
                "aweme",
                aweme_error.get("platformMessage") or "授权抖音号拉取失败",
            )
        ]
    errors: list[dict] = []
    best: dict | None = None
    best_local: datetime | None = None
    for aweme_id in aweme_ids:
        fetched = fetch_today_rooms(advertiser_id, aweme_id, day, token)
        if fetched.get("status") in (SourceStatus.ERROR, SourceStatus.PERMISSION_DENIED):
            errors.append(
                _account_errors(
                    advertiser_id,
                    "room_list",
                    fetched.get("platformMessage")
                    or "；".join(fetched.get("errors") or [])
                    or "today_live/room/get 调用失败",
                )
            )
            continue
        for row in fetched.get("rows") or []:
            room_id = str(row.get("room_id") or "").strip()
            platform_status = str(row.get("room_status") or "").upper()
            list_start = str(row.get("start_time") or "").strip()
            list_end = str(row.get("end_time") or "").strip()
            reason = ""
            detail_data: dict = {}
            detail_start_text = ""
            end_text = list_end
            if not room_id:
                reason = "room_id 为空"
            elif platform_status != "LIVING":
                reason = f"平台状态 {platform_status or '-'} 非 LIVING"
            else:
                detail = fetch_room_detail(advertiser_id, room_id, token)
                detail_data = detail.get("data") or {}
                if detail.get("status") == SourceStatus.ERROR:
                    # 详情失败不丢场次：退回列表 start_time（是创建时间，非实际开播），并标明
                    errors.append(
                        _account_errors(
                            advertiser_id,
                            "room_detail",
                            detail.get("platformMessage") or "today_live/room/detail/get 调用失败",
                        )
                    )
                detail_status = str(detail_data.get("room_status") or "").upper()
                detail_start_text = str(detail_data.get("start_time") or "").strip()
                end_text = str(detail_data.get("end_time") or list_end or "").strip()
                if detail_status == "FINISH":
                    reason = "detail 状态 FINISH"
                elif platform_status != "LIVING":
                    reason = f"平台状态 {platform_status or '-'} 非 LIVING"
            start_local = _parse_bj_time(detail_start_text) or _parse_bj_time(list_start)
            end_local = _parse_bj_time(end_text)
            if end_local is not None and start_local is not None and end_local < start_local:
                end_local = None
            if not reason:
                if end_local is not None and end_local <= now_local:
                    reason = f"end_time {end_local:%H:%M} 已过当前 {now_local:%H:%M}"
                elif start_local is not None and start_local > now_local + timedelta(minutes=5):
                    reason = f"开播时间 {start_local:%H:%M} 在未来"
                elif start_local is None:
                    reason = "缺少可解析的开播时间"
            counted = not reason
            logger.info(
                "直播大屏在播判定 advertiser_id=%s room_id=%s platform_status=%s "
                "start=%s end=%s counted=%s reason=%s",
                advertiser_id,
                room_id or "-",
                platform_status or "-",
                start_local.strftime("%Y-%m-%d %H:%M:%S") if start_local else "-",
                end_local.strftime("%Y-%m-%d %H:%M:%S") if end_local else "-",
                counted,
                reason or "在播",
            )
            if not counted:
                continue
            basis = "platform_detail" if _parse_bj_time(detail_start_text) else "today_live_list"
            candidate = {
                "advertiserId": advertiser_id,
                "advertiserName": account.name or "",
                "awemeId": aweme_id,
                "awemeName": account.aweme_name or "",
                "awemeAvatar": avatar_proxy_path(advertiser_id, aweme_id)
                if (account.aweme_avatar or aweme_id)
                else "",
                "roomId": room_id,
                "startAt": start_local.strftime("%Y-%m-%d %H:%M:%S"),
                "endAt": end_local.strftime("%Y-%m-%d %H:%M:%S") if end_local else None,
                "startAtBasis": basis,
                "status": "LIVING",
                "platformRoomStatus": platform_status,
                "observedAt": now_local.strftime("%Y-%m-%d %H:%M:%S"),
                "degraded": False,
            }
            if best is None or (
                start_local is not None and (best_local is None or start_local < best_local)
            ):
                best, best_local = candidate, start_local
    return best, errors


def _stale_account_still_live(item: dict, now_local: datetime) -> bool:
    """平台失败时，上次成功结果还能不能当「在播」用（保守，不让旧 LIVING 复活）。

    - endAt 已过 → 不能；
    - 缓存超过 15 分钟 → 不能（无法证明还在播）；
    - 开播超过 24 小时 → 不能（跨天旧场）。
    """
    if str(item.get("status") or "").upper() != "LIVING":
        return False
    end_text = str(item.get("endAt") or "").strip()
    end_local = _parse_bj_time(end_text) if end_text else None
    if end_local is not None and end_local <= now_local:
        return False
    cached_at = str(item.get("cachedAt") or "").strip()
    if cached_at:
        try:
            age = (utcnow() - datetime.fromisoformat(cached_at)).total_seconds()
        except ValueError:
            return False
        if age > BOARD_STALE_MAX_SECONDS:
            return False
    start_local = _parse_bj_time(str(item.get("startAt") or ""))
    if start_local is not None and (now_local - start_local).total_seconds() > 24 * 3600:
        return False
    return True


def _accounts_response(
    value: dict, *, cache_hit: bool, age: float, throttle_reason: str = ""
) -> dict:
    now = utcnow()
    wait_seconds = (
        max(BOARD_ACCOUNTS_MANUAL_MIN_SECONDS - age, 0)
        if throttle_reason
        else max(ACCOUNTS_CACHE_TTL_SECONDS - age, 0)
    )
    payload = {
        "accounts": value.get("accounts") or [],
        "errors": value.get("errors") or [],
        "refreshedAt": value.get("refreshedAt")
        or now.isoformat(timespec="seconds"),
        "serverTime": now.isoformat(timespec="seconds"),
        "nextRefreshAt": (now + timedelta(seconds=wait_seconds)).isoformat(timespec="seconds"),
        "stale": bool(value.get("stale")),
        "cacheHit": cache_hit,
        "cacheAgeSeconds": int(age),
        "cacheTtlSeconds": ACCOUNTS_CACHE_TTL_SECONDS,
        "manualRefreshMinIntervalSeconds": BOARD_ACCOUNTS_MANUAL_MIN_SECONDS,
    }
    if throttle_reason:
        payload["refreshThrottled"] = True
        payload["refreshThrottledReason"] = throttle_reason
    return payload


def live_board_accounts(db, advertiser_ids: list[str], refresh: bool = False) -> dict:
    """大屏「在播账户」轻量列表：只查 today_live/room/get + room/detail/get。

    - 30 秒缓存（按账户范围），refresh=true 10 秒内重复只回缓存；
    - 平台失败时保留该账户上次成功结果并标 stale=true，不清空列表；
    - 不建卡片、不拉素材，前端拿到列表后按 startAt 顺序逐个请求单账户卡片。
    """
    ids = [str(item) for item in (advertiser_ids or []) if str(item)]
    if not ids:
        return _accounts_response(
            {
                "accounts": [],
                "errors": [],
                "refreshedAt": utcnow().isoformat(timespec="seconds"),
                "stale": False,
            },
            cache_hit=False,
            age=0,
        )
    key = ",".join(sorted(ids))
    now = time.time()
    with _ACCOUNTS_LOCK:
        cached = _ACCOUNTS_CACHE.get(key)
    if cached is not None:
        age = now - float(cached["at"])
        if refresh and age < BOARD_ACCOUNTS_MANUAL_MIN_SECONDS:
            return _accounts_response(
                cached["value"],
                cache_hit=True,
                age=age,
                throttle_reason=(
                    f"手动刷新最短间隔 {BOARD_ACCOUNTS_MANUAL_MIN_SECONDS} 秒，"
                    f"本轮缓存 {int(age)} 秒前刚生成"
                ),
            )
        if not refresh and age < ACCOUNTS_CACHE_TTL_SECONDS:
            return _accounts_response(cached["value"], cache_hit=True, age=age)

    # 同一账户范围并发只跑一次：等锁的请求拿到锁后直接复用刚写好的缓存
    with singleflight.lock_for(f"live-board-accounts|{key}"):
        with _ACCOUNTS_LOCK:
            cached = _ACCOUNTS_CACHE.get(key)
        if cached is not None:
            age = time.time() - float(cached["at"])
            if age < (
                BOARD_ACCOUNTS_MANUAL_MIN_SECONDS if refresh else ACCOUNTS_CACHE_TTL_SECONDS
            ):
                return _accounts_response(cached["value"], cache_hit=True, age=age)

        items, errors = _collect_live_accounts(db, ids)
        live_ids = {item["advertiserId"] for item in items}
        errored = {row["advertiserId"] for row in errors}
        merged = list(items)
        now_local = bj_now()
        for advertiser_id in ids:
            if advertiser_id in live_ids or advertiser_id not in errored:
                continue
            last = _ACCOUNTS_LAST_OK.get(advertiser_id)
            if last and _stale_account_still_live(last, now_local):
                # 平台失败：保留上次成功结果，标 degraded，绝不清空列表
                merged.append({**last, "degraded": True})
            elif last:
                # 上次成功已结束/过期：不能拿旧 LIVING 继续当在播，直接丢弃
                _ACCOUNTS_LAST_OK.pop(advertiser_id, None)
        merged.sort(key=lambda item: (item.get("startAt") or "9999", item["advertiserId"]))
        for item in items:
            _ACCOUNTS_LAST_OK[item["advertiserId"]] = {**item, "cachedAt": utcnow().isoformat(timespec="seconds")}
        value = {
            "accounts": merged,
            "errors": errors,
            "refreshedAt": utcnow().isoformat(timespec="seconds"),
            "stale": bool(errors),
        }
        with _ACCOUNTS_LOCK:
            _ACCOUNTS_CACHE[key] = {"at": time.time(), "value": value}
        return _accounts_response(value, cache_hit=False, age=0)


def _collect_live_accounts(db, ids: list[str]) -> tuple[list[dict], list[dict]]:
    day = bj_today()
    try:
        token = resolve_access_token(db)
    except Exception as exc:  # noqa: BLE001 - 没凭证也要把原因返回给前端
        logger.warning("在播账户列表取 token 失败：%s", exc)
        token = ""
    if not token:
        return [], [
            _account_errors(item, "auth", "缺少千川 access_token，无法查询在播账户")
            for item in ids
        ]
    items: list[dict] = []
    errors: list[dict] = []
    for advertiser_id in ids:
        account = db.scalars(
            select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
        ).first()
        if account is None:
            errors.append(
                _account_errors(advertiser_id, "account", "本地没有该账户记录（尚未同步账户）")
            )
            continue
        item, account_errors = _collect_account_live(account, day, token, db)
        errors.extend(account_errors)
        if item is not None:
            items.append(item)
    return items, errors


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
    "probe_history_capability",
    "sync_today_sessions",
    "sync_history_sessions",
    "sync_today_metrics",
    "platform_session_row",
    "metric_status",
    "record_metric_result",
    "live_board_accounts",
    "ACCOUNTS_CACHE_TTL_SECONDS",
    "BOARD_ACCOUNTS_MANUAL_MIN_SECONDS",
    "avatar_proxy_path",
    "resolve_aweme_avatar",
    "first_avatar_url",
    "LOCAL_ONLY_MESSAGE",
]
