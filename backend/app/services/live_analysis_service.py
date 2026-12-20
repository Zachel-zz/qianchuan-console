"""直播分析：场次同步（A 发现 + B 指标）与查询（场次列表 / 场次下钻）。

【已停用】A：GET /open_api/v3.0/report/live_room/analysis/get/
官方核实（2026-12）：该接口属巨量引擎（labels/7），权限点「数据报表-电商直播数据」、
接入能力「巨量PC」；本应用是千川应用，千川权限点表无此项，40002 是跨平台权限，
不是路径/版本/账户问题。所以调度与探针都不再调用 A，场次发现统一走
today_live/room/get（见 today_live_service）。下方 A 相关代码只保留给历史数据核对，
新链路不得再调用。

- 场次指标 B：GET /open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/
  · room_id 来自 today_live/room/get，start_time=开播时间、end_time=now（在播）；
  · metrics 取 stat_cost_for_roi2 / total_pay_order_gmv_for_roi2 /
    total_prepay_and_pay_order_roi2，单位元；
  · 今日与昨日都跑，返回非 0 才作为本场消耗/GMV/ROI（不再用 today_live.stat_cost，
    那是标准推广口径，全域账户可能为 0）。
- 素材下钻：素材主题只有 range_stat_time_hour + material_id，没有 room 维度。
  归场规则（用户最终口径）：归因小时桶 = 开播所在小时 → 下播所在小时（闭区间）逐个整点桶
  整桶求和，跨零点把次日 0 点桶算进来；不做分钟比例拆分、不做下一场切割、不做 15 分钟封顶。
  同一小时桶被同账户两场同时覆盖时，按各场在该小时的分钟占比拆分，保证同一桶不重复计入。
  AIGC / AI成片当前没有接口字段，用 max(场次总消耗 − 直播画面 − 视频素材, 0) 作为
  「AIGC+AI成片」差额估算；素材合计高于场次总消耗时给 overflowCost，不缩放、不摊回。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, func, or_, select

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource.auth import resolve_access_token
from app.datasource.base import (
    PERMISSION_DENIED_CODE,
    SourceStatus,
    error_code,
    is_permission_denied,
)
from app.datasource.qianchuan import QianchuanSource
from app.db.session import run_write
from app.models.advertising import Advertiser
from app.models.live import LiveMaterialPoolItem
from app.models.live_analysis import DimLiveRoomSession, FactLiveRoomSessionMetrics
from app.models.metrics import SyncRun
from app.services import (
    live_audience_service,
    live_recording_service,
    material_board_service,
    today_live_service,
)

logger = logging.getLogger(__name__)

LIVE_ROOM_ANALYSIS_PATH = "/open_api/v3.0/report/live_room/analysis/get/"
ROOM_METRICS_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/"

# A 的请求字段：消耗 + 少量互动指标；全部取自官方应答字段清单，不传未知字段
LIVE_ROOM_FIELDS = [
    "std_ad_cost_amount_td",
    "std_ad_show_cnt_td",
    "std_ad_click_cnt_td",
    "all_live_watch_ucnt_td",
    "all_live_enter_room_urate_td",
    "all_avg_live_watch_duration_seconds_td",
]
# B 的请求指标：消耗 / GMV / 支付ROI / 订单 / 净成交 / 退款。
# 字段名来自官方应答字段清单，单位：金额=元、ROI=倍。
# 待核对（2026-12，运行机实测 B 返回 1 行但前 3 项全 0）：room 维度到底该用哪个
# 消耗/GMV/ROI 字段，必须以 report/uni_promotion/config/get 的 data_topic 声明
# （metrics 名称 + unit + query_limit）为准；`backend/scripts/probe_live_analysis.py`
# 已能打印该声明，拿到原文后在这里补「接口字段名 + 单位 + 声明原文」，再决定是否替换。
ROOM_METRIC_FIELDS = [
    "stat_cost_for_roi2",
    "total_pay_order_gmv_for_roi2",
    "total_pay_order_count_for_roi2",
    "total_prepay_and_pay_order_roi2",
    "total_order_settle_amount_for_roi2_1h",
    "total_order_settle_count_for_roi2_1h",
    "total_prepay_and_pay_settle_roi2_1h",
    "total_refund_order_gmv_for_roi2_1h_all",
    "total_refund_order_count_for_roi2_1h",
]

MAX_SPAN_DAYS = 62  # 官方：最大时间范围 62 天
AWEME_ID_LIMIT = 10  # 官方：aweme_ids 最多 10 个
ROOM_ID_LIMIT = 100  # 官方：room_ids 最多 100 个
ROOM_PAGE_SIZE = 100  # 官方：page_size 最大 100
ROOM_MAX_PAGES = 20
BACKFILL_DAYS = 30
MISMATCH_TOLERANCE = timedelta(minutes=10)
STATUS_EVENT_MATCH_WINDOW = timedelta(hours=3)
DRILLDOWN_MIN_MINUTES = 10
MATERIAL_PAGE_SIZE = 200
MATERIAL_MAX_PAGES = 20

# A 的消耗单位：官方文档字段描述只有「消耗」，没有任何单位说明。
# 因此保留原值 + 单位标记，禁止按「元」或「分」解释；拿到真实返回后改这一个常量即可。
LIVE_ROOM_COST_UNIT = "unknown"

STATUS_LABELS = {
    "END": "已结束",
    "LIVING": "直播中",
    "PAUSE": "暂停",
    "PREPARING": "准备中",
}
STATUS_FINISHED = ("END", "PAUSE")

MATERIAL_SPEC = material_board_service.MATERIAL_SOURCES[0]  # live_video：hour + material_id + 素材名


# ---------------------------------------------------------------------------
# 时间口径：库内 UTC，业务按北京日切
# ---------------------------------------------------------------------------


def bj_now() -> datetime:
    """当前北京时间（naive，仅用于业务日切与展示，不落库）。"""
    return utcnow() + timedelta(hours=8)


def bj_day(day: date) -> datetime:
    return datetime.combine(day, time.min)


def to_utc(local: datetime) -> datetime:
    return local - timedelta(hours=8)


def to_bj(utc_value: datetime) -> datetime:
    return utc_value + timedelta(hours=8)


def bj_text(utc_value: datetime | None) -> str:
    return to_bj(utc_value).strftime("%Y-%m-%d %H:%M:%S") if utc_value else ""


def utc_iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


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


def _clamp_days(start_date: date, end_date: date) -> tuple[date, date]:
    """把查询区间收敛到 62 天（超出时保留最近的 end_date 侧）。"""
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    if (end_date - start_date).days + 1 > MAX_SPAN_DAYS:
        start_date = end_date - timedelta(days=MAX_SPAN_DAYS - 1)
    return start_date, end_date


# ---------------------------------------------------------------------------
# A：场次发现
# ---------------------------------------------------------------------------


def _session_rows(data: dict) -> list[dict]:
    if not isinstance(data, dict):
        return []
    rows = data.get("list")
    if rows is None:
        rows = data.get("rows")
    return [item for item in (rows or []) if isinstance(item, dict)]


def fetch_room_sessions(
    advertiser_id: str,
    aweme_ids: list[str],
    start_date: date,
    end_date: date,
    token: str,
) -> dict:
    """按抖音号批量发现场次（逐账户调用；aweme_ids 按 10 个一组切分）。"""
    sessions: list[dict] = []
    errors: list[str] = []
    ids = [str(item) for item in aweme_ids if str(item)]
    for offset in range(0, len(ids), AWEME_ID_LIMIT):
        chunk = ids[offset : offset + AWEME_ID_LIMIT]
        for page in range(1, ROOM_MAX_PAGES + 1):
            params = {
                "advertiser_id": advertiser_id,
                "start_time": f"{start_date.isoformat()} 00:00:00",
                "end_time": f"{end_date.isoformat()} 23:59:59",
                "fields": json.dumps(LIVE_ROOM_FIELDS),
                "filtering": json.dumps({"aweme_ids": chunk}),
                "order_field": "std_ad_cost_amount_td",
                "order_type": "DESC",
                "page": page,
                "page_size": ROOM_PAGE_SIZE,
            }
            body, error = material_board_service._get(
                LIVE_ROOM_ANALYSIS_PATH, params, token, retries=2, ttl=0
            )
            if body is None:
                message = error or "未知错误"
                if is_permission_denied(message):
                    # 用户实测：5 个账户全部返回
                    # code=40002 advertiser does no grant you ... permission。
                    # 这不是「今天没有场次」，必须原样保留平台原文并单独标记，
                    # 页面提示「缺少直播场次报表权限」；B 依赖 A 的 room_id，也随之中断。
                    logger.warning(
                        "直播场次报表无权限 advertiser_id=%s aweme=%s：%s",
                        advertiser_id,
                        chunk[0],
                        message,
                    )
                    return {
                        "status": SourceStatus.PERMISSION_DENIED,
                        "sessions": [],
                        "errors": [message],
                        "platformCode": error_code(message) or PERMISSION_DENIED_CODE,
                        "platformMessage": message,
                    }
                errors.append(f"场次接口失败（aweme={chunk[0]}）：{message}")
                break
            rows = _session_rows(body.get("data") or {})
            for item in rows:
                item["_aweme_id"] = chunk[0] if len(chunk) == 1 else ""
                sessions.append(item)
            if len(rows) < ROOM_PAGE_SIZE:
                break
            if page == ROOM_MAX_PAGES:
                errors.append(f"场次翻页达到上限 {ROOM_MAX_PAGES} 页，结果可能不完整")
    if errors and not sessions:
        return {
            "status": SourceStatus.ERROR,
            "sessions": [],
            "errors": errors,
            "platformMessage": errors[0] if errors else "",
        }
    return {
        "status": SourceStatus.OK if sessions else SourceStatus.EMPTY,
        "sessions": sessions,
        "errors": errors,
    }


def _normalize_session(item: dict, fallback_day: date) -> dict | None:
    """A 原始行 → 入库字段（时间转 UTC，stat_date 取北京开播日）。"""
    room_id = str(item.get("room_id") or "").strip()
    if not room_id:
        return None
    start_local = _parse_bj_time(item.get("room_create_time"))
    end_local = _parse_bj_time(item.get("room_finish_time"))
    basis = "platform"
    if start_local is None:
        # 接口没给开播时间时按查询日 00:00 兜底，并显式标记，不能当成平台原值
        start_local = bj_day(fallback_day)
        basis = "fallback_day"
    start_utc = to_utc(start_local)
    end_utc = to_utc(end_local) if end_local else None
    if end_utc is not None and end_utc < start_utc:
        end_utc = None
    fields = item.get("fields") or {}
    return {
        "room_id": room_id,
        "aweme_id": str(item.get("_aweme_id") or ""),
        "anchor_nick": str(item.get("anchor_nick") or "")[:128],
        "room_title": str(item.get("room_title") or "")[:255],
        "room_cover": str(item.get("room_cover") or "")[:500],
        "room_start_at": start_utc,
        "room_end_at": end_utc,
        "room_status": str(item.get("room_status") or "")[:16],
        "stat_date": start_local.date(),
        "start_basis": basis,
        "start_time_raw": str(item.get("room_create_time") or "")[:32],
        "end_time_raw": str(item.get("room_finish_time") or "")[:32],
        "ad_cost_raw": _num(fields.get("std_ad_cost_amount_td")),
    }


def _status_windows(db, advertiser_id: str) -> list[tuple[datetime, datetime | None, str]]:
    """本地计划状态事件切出的场次起点，只用于与 A 的开播时间交叉校准。"""
    from app.services.m0_service import build_session_windows

    try:
        windows = build_session_windows(db, advertiser_ids=[advertiser_id])
    except Exception:  # 交叉校准失败不能挡住场次同步
        logger.debug("构建状态事件场次失败 advertiser_id=%s", advertiser_id, exc_info=True)
        return []
    return [(item.start_at, item.end_at, item.end_status) for item in windows]


def _match_status_event(
    windows: list[tuple[datetime, datetime | None, str]], start_utc: datetime
) -> tuple[datetime | None, str, str, bool]:
    """返回（本地状态事件时间, 事件结束态, 不一致原因, 是否不一致）。"""
    candidates = [
        item
        for item in windows
        if abs((item[0] - start_utc).total_seconds()) <= STATUS_EVENT_MATCH_WINDOW.total_seconds()
    ]
    if not candidates:
        return None, "", "本地无同账户状态事件可比对", False
    event = min(candidates, key=lambda item: abs((item[0] - start_utc).total_seconds()))
    diff = abs((event[0] - start_utc).total_seconds())
    if diff > MISMATCH_TOLERANCE.total_seconds():
        return (
            event[0],
            event[2],
            f"与本地状态事件相差 {int(diff // 60)} 分钟（>10 分钟）",
            True,
        )
    return event[0], event[2], "", False


def _apply_sessions(db, advertiser_id: str, items: list[dict], windows) -> tuple[int, int]:
    created = 0
    updated = 0

    def _apply() -> None:
        nonlocal created, updated
        created = 0
        updated = 0
        rows = db.scalars(
            select(DimLiveRoomSession).where(
                DimLiveRoomSession.advertiser_id == advertiser_id
            )
        ).all()
        existing = {(row.room_id, row.room_start_at): row for row in rows}
        by_room_date = {(row.room_id, row.stat_date): row for row in rows}
        for item in items:
            event_at, event_status, reason, mismatch = _match_status_event(
                windows, item["room_start_at"]
            )
            row = existing.get((item["room_id"], item["room_start_at"]))
            if row is not None:
                updated += 1
            else:
                # 平台把开播时间修正了几分钟时沿用原行，避免同一场次出现两行
                # （两行会共用一条事实记录，列表里同一场消耗被重复展示）。
                # 间隔 >30 分钟视为同一直播间的另一场，照常新建。
                same_day = by_room_date.get((item["room_id"], item["stat_date"]))
                if same_day is not None and abs(
                    (same_day.room_start_at - item["room_start_at"]).total_seconds()
                ) <= 1800:
                    row = same_day
                    row.room_start_at = item["room_start_at"]
                    existing[(item["room_id"], item["room_start_at"])] = row
                    updated += 1
                else:
                    row = DimLiveRoomSession(
                        advertiser_id=advertiser_id,
                        room_id=item["room_id"],
                        room_start_at=item["room_start_at"],
                        stat_date=item["stat_date"],
                    )
                    db.add(row)
                    by_room_date[(item["room_id"], item["stat_date"])] = row
                    created += 1
            row.aweme_id = item["aweme_id"] or row.aweme_id
            row.anchor_nick = item["anchor_nick"]
            row.room_title = item["room_title"]
            row.room_cover = item["room_cover"]
            row.room_end_at = item["room_end_at"]
            row.room_status = item["room_status"]
            row.stat_date = item["stat_date"]
            row.start_basis = item["start_basis"]
            row.start_time_raw = item["start_time_raw"]
            row.end_time_raw = item["end_time_raw"]
            row.source = "live_room_analysis"
            row.window_mismatch = mismatch
            row.status_event_at = event_at
            row.status_event_status = event_status
            row.mismatch_reason = reason
            row.fetched_at = utcnow()

    if not run_write(db, _apply, label="直播分析场次落库"):
        return 0, 0
    return created, updated


def _apply_session_costs(db, advertiser_id: str, items: list[dict]) -> None:
    """A 的消耗原值先落事实表占位行（pull_status=pending），等 B 指标补齐。"""

    def _apply() -> None:
        for item in items:
            if item["ad_cost_raw"] is None:
                continue
            row = db.scalars(
                select(FactLiveRoomSessionMetrics).where(
                    FactLiveRoomSessionMetrics.advertiser_id == advertiser_id,
                    FactLiveRoomSessionMetrics.room_id == item["room_id"],
                    FactLiveRoomSessionMetrics.stat_date == item["stat_date"],
                )
            ).first()
            if row is None:
                row = FactLiveRoomSessionMetrics(
                    advertiser_id=advertiser_id,
                    room_id=item["room_id"],
                    stat_date=item["stat_date"],
                    pull_status="pending",
                )
                db.add(row)
            row.ad_cost_raw = item["ad_cost_raw"]
            row.ad_cost_unit = LIVE_ROOM_COST_UNIT

    run_write(db, _apply, label="直播分析场次消耗占位")


def sync_sessions(
    db, advertiser_id: str, start_date: date, end_date: date, *, token: str = ""
) -> dict:
    """A：场次发现 + 维表 upsert（幂等，按 账户+room_id+开播时间 唯一）。"""
    token = token or resolve_access_token(db)
    if not token:
        return {
            "advertiserId": advertiser_id,
            "sessions": 0,
            "created": 0,
            "updated": 0,
            "errors": ["缺少千川 access_token"],
            "status": SourceStatus.ERROR,
        }
    start_date, end_date = _clamp_days(start_date, end_date)
    source = QianchuanSource(db, access_token=token)
    awemes = source.fetch_aweme_authorized(advertiser_id)
    if awemes.get("status") != SourceStatus.OK:
        message = str(awemes.get("message") or "接口不可用")
        denied = is_permission_denied(message)
        return {
            "advertiserId": advertiser_id,
            "sessions": 0,
            "created": 0,
            "updated": 0,
            "errors": [f"授权抖音号拉取失败：{message}"],
            "status": SourceStatus.PERMISSION_DENIED if denied else SourceStatus.ERROR,
            "platformCode": error_code(message) if denied else None,
            "platformMessage": message if denied else "",
        }
    aweme_ids = [item["awemeId"] for item in (awemes.get("data") or {}).get("awemes") or []]
    if not aweme_ids:
        return {
            "advertiserId": advertiser_id,
            "sessions": 0,
            "created": 0,
            "updated": 0,
            "errors": ["账户下无授权抖音号，无法发现直播间"],
            "status": SourceStatus.EMPTY,
        }

    fetched = fetch_room_sessions(advertiser_id, aweme_ids, start_date, end_date, token)
    items = []
    for item in fetched.get("sessions") or []:
        normalized = _normalize_session(item, end_date)
        if normalized is not None:
            items.append(normalized)
    windows = _status_windows(db, advertiser_id) if items else []
    created, updated = _apply_sessions(db, advertiser_id, items, windows)
    _apply_session_costs(db, advertiser_id, items)
    return {
        "advertiserId": advertiser_id,
        "sessions": len(items),
        "created": created,
        "updated": updated,
        "errors": list(fetched.get("errors") or []),
        "status": fetched.get("status") or SourceStatus.EMPTY,
        "platformCode": fetched.get("platformCode"),
        "platformMessage": fetched.get("platformMessage") or "",
    }


# ---------------------------------------------------------------------------
# B：场次指标
# ---------------------------------------------------------------------------


def _metric_rows(data: dict) -> list[dict]:
    if not isinstance(data, dict):
        return []
    rows = data.get("list")
    if rows is None:
        rows = data.get("rows")
    if isinstance(rows, list):
        return [item for item in rows if isinstance(item, dict)]
    # 兜底：个别返回把指标直接放在 data 上
    if any(key in data for key in ROOM_METRIC_FIELDS):
        return [data]
    return []


def fetch_room_metrics(
    advertiser_id: str,
    room_id: str,
    start_local: datetime,
    end_local: datetime,
    token: str,
) -> dict:
    """B：取一场直播的乘方口径指标（dimension 不传 = 区间汇总）。

    字段口径核对（待运行机 config 声明回传后补原文）：
    - metrics 只用官方应答字段名 stat_cost_for_roi2 / total_pay_order_gmv_for_roi2 /
      total_prepay_and_pay_order_roi2，单位元；
    - `report/uni_promotion/config/get` 的 data_topic 声明里 room 维度可用的 metrics
      尚未在运行机回传原文，因此这里**不凭猜改字段名**；若声明里 room 维度另有
      消耗字段，应以声明原文为准替换 ROOM_METRIC_FIELDS 并在这里补链接/原文；
    - 实测（用户 2026-12）：B 对今日 room_id 返回 1 行但上述三项全 0，
      所以调用方不得把 0 当真实值（见 _metrics_state 的 zero_cost 分支）。

    data_period：显式传 settings.report_data_period（默认 OVER_ALL_DATA，整体累计而非
    分时切片）。素材/商品报表一直用该参数（见 _fetch_report_rows），room 维度是否必需
    尚未实测；若平台按参数错误拒绝（400153/参数错误），这里去掉该参数重试一次，
    避免新参数把 B 整条链路打断。
    """
    params = {
        "advertiser_id": advertiser_id,
        "room_id": room_id,
        "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
        "end_time": end_local.strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": json.dumps(ROOM_METRIC_FIELDS),
        "data_period": settings.report_data_period,
        "order_field": "stat_cost_for_roi2",
        "order_type": "DESC",
        "page": 1,
        "page_size": 10,
    }
    body, error = material_board_service._get(ROOM_METRICS_PATH, params, token, retries=2, ttl=0)
    if body is None and _looks_like_param_error(error):
        retry_params = {key: value for key, value in params.items() if key != "data_period"}
        body, error = material_board_service._get(
            ROOM_METRICS_PATH, retry_params, token, retries=1, ttl=0
        )
        if body is not None:
            params = retry_params
            logger.info(
                "B 不接受 data_period，已去掉重试成功 room_id=%s；响应=%s",
                room_id,
                _params_brief(params),
            )
    if body is None:
        message = error or "场次指标接口失败"
        denied = is_permission_denied(message)
        return {
            "status": SourceStatus.PERMISSION_DENIED if denied else SourceStatus.ERROR,
            "message": message,
            "rows": [],
            "requestParams": params,
            "platformCode": error_code(message),
            "platformMessage": message,
            "requestId": _request_id(message),
        }
    rows = _metric_rows(body.get("data") or {})
    if not rows:
        return {
            "status": SourceStatus.EMPTY,
            "message": "场次指标返回空（room_id 无乘方数据）",
            "rows": [],
            "requestParams": params,
        }
    total = {key: 0.0 for key in ROOM_METRIC_FIELDS}
    for item in rows:
        for key in ROOM_METRIC_FIELDS:
            value = _num(item.get(key))
            if value is not None:
                total[key] += value
    stat_datetime = str((rows[0].get("stat_datetime") if rows else "") or "")
    return {
        "status": SourceStatus.OK,
        "message": "",
        "rows": rows,
        "totals": total,
        "requestParams": params,
        # 官方：dimension 为空时 stat_datetime 返回 room_id，不能当时间解析
        "stat_datetime": stat_datetime,
        "roi_from_platform": len(rows) == 1
        and _num(rows[0].get("total_prepay_and_pay_order_roi2")) is not None,
    }


def _looks_like_param_error(message: str) -> bool:
    """平台把参数校验失败返回成 400153 / 参数错误时，允许去掉新参数重试一次。"""
    text = str(message or "")
    return any(token in text for token in ("400153", "参数", "parameter", "param"))


def _params_brief(params: dict) -> str:
    """请求参数留痕（metrics 是长数组，截断；便于对账是哪组字段）。"""
    brief = dict(params)
    if "metrics" in brief:
        brief["metrics"] = str(brief["metrics"])[:120]
    return json.dumps(brief, ensure_ascii=False)


REQUEST_ID_PATTERN = re.compile(r"request_id=([A-Za-z0-9_\-]+)")


def _request_id(message: str) -> str:
    """从平台错误原文里取 request_id（material_board_service 已带上）。"""
    found = REQUEST_ID_PATTERN.search(str(message or ""))
    return found.group(1) if found else ""


def metrics_state(fact: FactLiveRoomSessionMetrics | None) -> str:
    """场次指标状态：nonzero / zero_cost / no_rows / error。

    - nonzero：B 返回了非 0 消耗或 GMV，可作为本场指标；
    - zero_cost：B 有行但三项指标全 0（用户实测），**不是**真实 0 消耗，
      页面必须展示「—」并提示字段口径待确认；
    - no_rows：没有事实行（还没同步）或 B 返回 0 行；
    - error：接口报错 / 无权限 / 异常原文。
    """
    if fact is None:
        return "no_rows"
    if fact.pull_status in ("permission_denied", "error"):
        return "error"
    if fact.pull_status != "ok":
        return "no_rows"
    if (fact.cost or 0) > 0 or (fact.gmv or 0) > 0 or (fact.pay_order_count or 0) > 0:
        return "nonzero"
    return "zero_cost"


METRICS_STATE_MESSAGES = {
    "nonzero": "",
    "zero_cost": (
        "平台返回了场次指标行但消耗/GMV/ROI 全为 0，疑为字段口径不匹配；"
        "不作为本场真实 0，页面显示「—」"
    ),
    "no_rows": "没有可用的场次指标行（尚未同步或接口返回 0 行）",
    "error": "场次指标接口报错或无权限，详见平台原文",
}


def _fact_values(payload: dict) -> dict:
    totals = payload.get("totals") or {}
    cost = totals.get("stat_cost_for_roi2", 0.0)
    gmv = totals.get("total_pay_order_gmv_for_roi2", 0.0)
    roi = totals.get("total_prepay_and_pay_order_roi2", 0.0)
    roi_source = "platform" if payload.get("roi_from_platform") else "computed"
    if roi_source == "computed":
        roi = gmv / cost if cost else 0.0
    return {
        "cost": round(cost, 2),
        "gmv": round(gmv, 2),
        "roi": round(roi, 4),
        "settle_amount": round(totals.get("total_order_settle_amount_for_roi2_1h", 0.0), 2),
        "settle_order_count": totals.get("total_order_settle_count_for_roi2_1h", 0.0),
        "settle_roi": round(totals.get("total_prepay_and_pay_settle_roi2_1h", 0.0), 4),
        "refund_amount": round(totals.get("total_refund_order_gmv_for_roi2_1h_all", 0.0), 2),
        "refund_order_count": totals.get("total_refund_order_count_for_roi2_1h", 0.0),
        "pay_order_count": totals.get("total_pay_order_count_for_roi2", 0.0),
        "roi_source": roi_source,
        "stat_datetime_raw": str(payload.get("stat_datetime") or "")[:64],
    }


def _metric_window(row: DimLiveRoomSession) -> tuple[datetime, datetime] | None:
    """B 的查询窗口：直接用场次起止（北京时间）。

    已结束场次（END/FINISH/PAUSE）必须用平台 end_time：用 now 会把开播之后的
    下一场也圈进来，指标偏大。平台没给 end_time 时返回 None，由调用方跳过并留痕，
    不用 now 冒充。
    """
    start_local = to_bj(row.room_start_at)
    if row.room_end_at is not None:
        return start_local, to_bj(row.room_end_at)
    if (row.room_status or "").upper() in ("END", "FINISH", "PAUSE"):
        return None
    return start_local, bj_now()


def _apply_metrics(db, advertiser_id: str, updates: list[dict]) -> None:
    def _apply() -> None:
        for item in updates:
            row = db.scalars(
                select(FactLiveRoomSessionMetrics).where(
                    FactLiveRoomSessionMetrics.advertiser_id == advertiser_id,
                    FactLiveRoomSessionMetrics.room_id == item["room_id"],
                    FactLiveRoomSessionMetrics.stat_date == item["stat_date"],
                )
            ).first()
            if row is None:
                row = FactLiveRoomSessionMetrics(
                    advertiser_id=advertiser_id,
                    room_id=item["room_id"],
                    stat_date=item["stat_date"],
                )
                db.add(row)
            if item["status"] == SourceStatus.OK:
                values = item.get("values") or {}
                all_zero = not (
                    (values.get("cost") or 0) > 0
                    or (values.get("gmv") or 0) > 0
                    or (values.get("pay_order_count") or 0) > 0
                )
                if all_zero and (row.cost or 0) > 0:
                    # 本次全 0 但历史有非 0：保留上次非 0 值，只记录本次 zero_cost。
                    # 用户实测 B 对今日 room 会「1 行但三项全 0」，不能让它把已有数据擦成 0。
                    row.pull_status = "ok"
                    row.pull_error = "zero_cost：本次平台返回全 0，已保留上次非 0 值"[:255]
                else:
                    for key, value in values.items():
                        setattr(row, key, value)
                    row.pull_status = "ok"
                    row.pull_error = (
                        "zero_cost：平台返回行但消耗/GMV/订单全 0，不作为真实 0"[:255]
                        if all_zero
                        else ""
                    )
            else:
                # 40002 是「没有该接口权限」，与「当天无数据」必须区分，页面要提示申请权限
                if item["status"] == SourceStatus.PERMISSION_DENIED:
                    row.pull_status = "permission_denied"
                elif item["status"] == SourceStatus.ERROR:
                    row.pull_status = "error"
                else:
                    row.pull_status = "empty"
                row.pull_error = str(item["message"] or "")[:255]
            row.metric_source = "uni_promotion_room"
            row.raw_json = item["raw_json"]
            row.fetched_at = utcnow()

    run_write(db, _apply, label="直播分析场次指标落库")


def _session_query(db, advertiser_id: str, start_date: date, end_date: date, only_living: bool):
    query = select(DimLiveRoomSession).where(
        DimLiveRoomSession.advertiser_id == advertiser_id
    )
    if only_living:
        # 只刷在播场次：不限开播日，跨零点仍在播的场次也要能刷到
        query = query.where(
            DimLiveRoomSession.room_status == "LIVING",
            DimLiveRoomSession.room_start_at >= to_utc(bj_day(start_date)) - timedelta(days=2),
        )
    else:
        # 区间内所有场次（今天包含已结束和在播），另外带上区间之前开播、现在仍在播的场次
        query = query.where(
            or_(
                DimLiveRoomSession.stat_date.between(start_date, end_date),
                and_(
                    DimLiveRoomSession.room_status == "LIVING",
                    DimLiveRoomSession.room_start_at
                    >= to_utc(bj_day(start_date)) - timedelta(days=2),
                ),
            )
        )
    return db.scalars(query.order_by(DimLiveRoomSession.room_start_at)).all()


def sync_metrics(
    db,
    advertiser_id: str,
    start_date: date,
    end_date: date,
    *,
    only_living: bool = False,
    token: str = "",
) -> dict:
    """B：逐场取指标并 upsert（幂等，按 账户+room_id+开播日 唯一）。

    区间包含今天时，今天已结束和在播的场次都会取；另外带上区间前开播、现在仍在播的场次。
    """
    token = token or resolve_access_token(db)
    if not token:
        return {"advertiserId": advertiser_id, "rooms": 0, "ok": 0, "errors": ["缺少千川 access_token"]}
    rooms = _session_query(db, advertiser_id, start_date, end_date, only_living)
    updates: list[dict] = []
    errors: list[str] = []
    ok = 0
    nonzero_cost = 0
    zero_cost = 0
    request_ids: list[str] = []
    for row in rooms:
        window = _metric_window(row)
        if window is None:
            # 已结束场次缺平台 end_time：宁可不查，也不用 now 把后续场次算进来
            payload = {
                "status": SourceStatus.ERROR,
                "message": (
                    "已结束场次缺少平台下播时间（end_time），未查询 B："
                    "用 now 当窗口终点会把后续场次消耗算进本场"
                ),
                "rows": [],
                "platformMessage": "",
                "requestId": "",
            }
            logger.warning(
                "场次指标跳过 advertiser_id=%s room_id=%s：FINISH 但无 end_time",
                advertiser_id,
                row.room_id,
            )
        else:
            start_local, end_local = window
            payload = fetch_room_metrics(
                advertiser_id, row.room_id, start_local, end_local, token
            )
        if payload.get("requestId"):
            request_ids.append(str(payload["requestId"]))
        if payload["status"] == SourceStatus.OK:
            values = _fact_values(payload)
            ok += 1
            if (values.get("cost") or 0) > 0:
                nonzero_cost += 1
            elif not any(
                (values.get(key) or 0) > 0
                for key in ("cost", "gmv", "pay_order_count")
            ):
                # 有行但全 0：用户实测口径下不能当真实 0，单独计数
                zero_cost += 1
            raw = json.dumps(
                {
                    "rows": payload["rows"],
                    "requestWindow": [f"{start_local}", f"{end_local}"],
                    # 请求参数留痕：字段名/单位有争议时能直接核对
                    "requestParams": payload.get("requestParams") or {},
                },
                ensure_ascii=False,
                default=str,
            )
        else:
            values = {}
            raw = json.dumps({"error": payload.get("message")}, ensure_ascii=False)
            errors.append(f"room {row.room_id}：{payload.get('message') or '指标拉取失败'}")
            logger.warning(
                "直播分析场次指标失败 advertiser_id=%s room_id=%s status=%s message=%s",
                advertiser_id,
                row.room_id,
                payload["status"],
                payload.get("message"),
            )
        updates.append(
            {
                "room_id": row.room_id,
                "stat_date": row.stat_date,
                "status": payload["status"],
                "message": payload.get("message"),
                "values": values,
                "raw_json": raw,
            }
        )
    if updates:
        _apply_metrics(db, advertiser_id, updates)
    return {
        "advertiserId": advertiser_id,
        "rooms": len(rooms),
        "ok": ok,
        # 本场消耗是否真的返回非 0：全域账户若 B 也全 0，需要在日志/报告里明确，不能当有数据
        "nonzeroCost": nonzero_cost,
        # 有行但全 0（zero_cost）：与「没有数据」分开，页面显示「—」而不是 0
        "zeroCost": zero_cost,
        "requestIds": request_ids[:5],
        "errors": errors,
    }


def sync_advertiser(
    db, advertiser_id: str, start_date: date, end_date: date, *, only_living: bool = False
) -> dict:
    """单账户一次完整同步：先 A 落场次，再 B 落指标。失败只影响本账户。"""
    token = resolve_access_token(db)
    sessions = sync_sessions(db, advertiser_id, start_date, end_date, token=token)
    metrics = sync_metrics(
        db, advertiser_id, start_date, end_date, only_living=only_living, token=token
    )
    return {
        "advertiserId": advertiser_id,
        "sessions": sessions,
        "metrics": metrics,
        "errors": list(sessions.get("errors") or []) + list(metrics.get("errors") or []),
    }


# ---------------------------------------------------------------------------
# 素材归场：开播小时 → 下播小时逐桶整桶求和（跨零点含次日 0 点）
# ---------------------------------------------------------------------------


def _row_hour_on_day(item: dict, day: date) -> datetime | None:
    """小时桶 → 北京时间整点；优先带日期的 stat_time_hour，否则用本次请求日兜底。"""
    dims = item.get("dimensions") or {}
    stat = dims.get("stat_time_hour")
    text = ""
    if isinstance(stat, dict):
        text = str(stat.get("ValueStr") or "").strip()
    elif stat not in (None, ""):
        text = str(stat).strip()
    if text:
        try:
            return datetime.strptime(text, "%Y-%m-%d %H:%M")
        except ValueError:
            return None
    return material_board_service._hour_start(
        dims.get("range_stat_time_hour"), bj_day(day)
    )


def _fetch_material_rows(db, advertiser_id: str, day: date, token: str) -> tuple[list[dict], str]:
    """单日直播视频素材的小时桶行（range_stat_time_hour + material_id）。"""
    if not token:
        return [], "缺少千川 access_token"
    return _fetch_report_rows(
        db,
        advertiser_id,
        day,
        token,
        topic=MATERIAL_SPEC["topic"],
        dimensions=MATERIAL_SPEC["dimensions"],
        metric_fields=list(MATERIAL_SPEC["metrics"].values()),
        filters=[
            {
                "field": "roi2_material_type_v3",
                "operator": 7,
                "values": [MATERIAL_SPEC["materialType"]],
            }
        ],
    )


def _hour_floor(value: datetime) -> datetime:
    return value.replace(minute=0, second=0, microsecond=0)


def _session_end_local(session: DimLiveRoomSession) -> datetime:
    """场次下播时间（北京时间）；在播场次取当前时刻。"""
    return to_bj(session.room_end_at) if session.room_end_at else bj_now()


def session_hour_keys(session: DimLiveRoomSession) -> list[datetime]:
    """归因小时桶：开播所在小时 → 下播所在小时闭区间，按北京时间升序。

    下播时间正好落在整点（如 08:00:00）时按上一小时计：08:00 属于「已经播完」的
    07:00~08:00 桶，避免把没有任何直播分钟的下一个小时桶也算进来。
    跨零点时循环自然带出次日 0 点桶。
    """
    start_local = to_bj(session.room_start_at)
    end_local = _session_end_local(session)
    if end_local < start_local:
        end_local = start_local
    if end_local > start_local:
        end_local = end_local - timedelta(seconds=1)
    cursor = _hour_floor(start_local)
    last = _hour_floor(end_local)
    keys: list[datetime] = []
    while cursor <= last:
        keys.append(cursor)
        cursor += timedelta(hours=1)
    return keys


def _hour_minutes(hour_start: datetime, start_local: datetime, end_local: datetime) -> float:
    """场次在该小时桶内的直播分钟数（0~60）。"""
    begin = max(hour_start, start_local)
    finish = min(hour_start + timedelta(hours=1), end_local)
    return max((finish - begin).total_seconds() / 60, 0.0)


def _hour_shares(
    db, session: DimLiveRoomSession, hours: list[datetime]
) -> dict[datetime, float]:
    """同一小时桶被同账户多场覆盖时按直播分钟占比拆分；正常不重叠时为 1（整桶）。

    只考虑开播日前后各一天的场次：跨零点场次的次日 0 点桶可能同时被
    「前一天开播、凌晨仍在播」的另一场覆盖。
    """
    start_local = to_bj(session.room_start_at)
    end_local = _session_end_local(session)
    rows = db.scalars(
        select(DimLiveRoomSession).where(
            DimLiveRoomSession.advertiser_id == session.advertiser_id,
            DimLiveRoomSession.stat_date.between(
                session.stat_date - timedelta(days=1), session.stat_date + timedelta(days=1)
            ),
        )
    ).all()
    totals = {hour: 0.0 for hour in hours}
    for row in rows:
        row_start = to_bj(row.room_start_at)
        row_end = _session_end_local(row)
        if row_end < row_start:
            row_end = row_start
        for hour in hours:
            if row_start < hour + timedelta(hours=1) and row_end > hour:
                totals[hour] += _hour_minutes(hour, row_start, row_end)
    shares: dict[datetime, float] = {}
    for hour in hours:
        total = totals[hour]
        own = _hour_minutes(hour, start_local, end_local)
        if total <= 0:
            shares[hour] = 1.0
        elif own <= 0:
            shares[hour] = 0.0
        else:
            shares[hour] = min(own / total, 1.0)
    return shares


def _fetch_screen_rows(db, advertiser_id: str, day: date, token: str) -> tuple[list[dict], str]:
    """单日「直播间画面」小时桶行（只有 hour 维度，一条小时桶一行）。"""
    if not token:
        return [], "缺少千川 access_token"
    fields = material_board_service.source_metric_fields("live_screen")
    return _fetch_report_rows(
        db,
        advertiser_id,
        day,
        token,
        topic=material_board_service.SCREEN_TOPIC,
        dimensions=["range_stat_time_hour"],
        metric_fields=[fields["cost"]],
        filters=[],
    )


def _fetch_report_rows(
    db,
    advertiser_id: str,
    day: date,
    token: str,
    *,
    topic: str,
    dimensions: list[str],
    metric_fields: list[str],
    filters: list[dict],
) -> tuple[list[dict], str]:
    rows: list[dict] = []
    for page in range(1, MATERIAL_MAX_PAGES + 1):
        body, error = material_board_service._get(
            material_board_service.DATA_PATH,
            {
                "advertiser_id": advertiser_id,
                "data_topic": topic,
                "data_period": settings.report_data_period,
                "dimensions": json.dumps(dimensions),
                "metrics": json.dumps(list(dict.fromkeys(metric_fields))),
                "filters": json.dumps(filters),
                "order_by": json.dumps(
                    [{"type": 2, "field": material_board_service.SORT_FIELDS["cost"]}]
                ),
                "start_time": f"{day.isoformat()} 00:00:00",
                "end_time": f"{day.isoformat()} 23:59:59",
                "page": page,
                "page_size": MATERIAL_PAGE_SIZE,
            },
            token,
            retries=2,
            ttl=60,
        )
        if body is None:
            return rows, error or "小时桶拉取失败"
        data = body.get("data") or {}
        batch = data.get("rows") or []
        rows.extend(item for item in batch if isinstance(item, dict))
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if page >= total_page or len(batch) < MATERIAL_PAGE_SIZE:
            break
    return material_board_service._dedupe_rows(rows), ""


def _collect_hour_buckets(
    db,
    advertiser_id: str,
    hours: list[datetime],
    shares: dict[datetime, float],
    token: str,
) -> dict:
    """把素材/画面小时桶按整桶（或重叠小时的分钟占比）累加到各素材。

    返回 {materials, videoTotal, screenTotal, screenHours, errors}。
    素材合计严格等于各素材行 costEstimate 之和（先按行四舍五入再求和）。
    """
    hour_set = set(hours)
    days = sorted({hour.date() for hour in hours})
    video: dict[str, dict] = {}
    screen_total = 0.0
    screen_hours: set[datetime] = set()
    errors: list[str] = []
    for day in days:
        rows, error = _fetch_material_rows(db, advertiser_id, day, token)
        if error:
            errors.append(f"{day.isoformat()} 视频素材：{error}")
        for item in rows:
            hour = _row_hour_on_day(item, day)
            if hour is None or hour not in hour_set:
                continue
            dims = item.get("dimensions") or {}
            material_id = str(material_board_service._gv(dims.get("material_id")) or "").strip()
            if material_id in ("", "-", "None"):
                continue
            cost = material_board_service._num(
                material_board_service._gv(
                    (item.get("metrics") or {}).get(MATERIAL_SPEC["metrics"]["cost"])
                )
            )
            if cost <= 0:
                continue
            entry = video.setdefault(
                material_id,
                {
                    "materialId": material_id,
                    "name": str(
                        material_board_service._gv(dims.get("roi2_material_video_name")) or ""
                    ).strip(),
                    "cost": 0.0,
                    "hourKeys": set(),
                },
            )
            entry["cost"] += cost * shares.get(hour, 1.0)
            entry["hourKeys"].add(hour)

        screen_rows, screen_error = _fetch_screen_rows(db, advertiser_id, day, token)
        if screen_error:
            errors.append(f"{day.isoformat()} 直播间画面：{screen_error}")
        screen_cost_field = material_board_service.source_metric_fields("live_screen")["cost"]
        for item in screen_rows:
            hour = _row_hour_on_day(item, day)
            if hour is None or hour not in hour_set:
                continue
            cost = material_board_service._num(
                material_board_service._gv((item.get("metrics") or {}).get(screen_cost_field))
            )
            if cost <= 0:
                continue
            screen_total += cost * shares.get(hour, 1.0)
            screen_hours.add(hour)
    return {
        "video": video,
        "screenTotal": screen_total,
        "screenHours": screen_hours,
        "errors": errors,
    }


def _material_meta(db, advertiser_id: str, material_ids: list[str]) -> dict[str, dict]:
    if not material_ids:
        return {}
    rows = db.execute(
        select(
            LiveMaterialPoolItem.material_id,
            LiveMaterialPoolItem.title,
            LiveMaterialPoolItem.cover_url,
        ).where(
            LiveMaterialPoolItem.advertiser_id == advertiser_id,
            LiveMaterialPoolItem.material_id.in_(material_ids),
        )
    ).all()
    return {
        str(row.material_id): {"title": row.title or "", "coverUrl": row.cover_url or ""}
        for row in rows
    }


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------


def _duration_minutes(row: DimLiveRoomSession) -> float:
    end = row.room_end_at or utcnow()
    return round(max((end - row.room_start_at).total_seconds() / 60, 0), 1)


def _metrics_payload(fact: FactLiveRoomSessionMetrics | None) -> dict:
    """场次指标 DTO：只有 nonzero 才给数值，其余一律 null（前端展示「—」）。

    用户实测 B 对今日 room_id 返回 1 行但消耗/GMV/ROI 全 0，这种 zero_cost
    不能当成本场真实 0；原始 0 值保留在 platformRaw 里作为证据。
    """
    state = metrics_state(fact)
    ok = state == "nonzero"
    return {
        "available": ok,
        "metricsStatus": state,
        "metricsMessage": (
            (fact.pull_error if fact is not None and fact.pull_error else "")
            or METRICS_STATE_MESSAGES.get(state, "")
        ),
        "cost": fact.cost if ok and fact is not None else None,
        "gmv": fact.gmv if ok and fact is not None else None,
        "roi": fact.roi if ok and fact is not None else None,
        "settleAmount": fact.settle_amount if ok and fact is not None else None,
        "settleOrderCount": fact.settle_order_count if ok and fact is not None else None,
        "settleRoi": fact.settle_roi if ok and fact is not None else None,
        "payOrderCount": fact.pay_order_count if ok and fact is not None else None,
        "refundAmount": fact.refund_amount if ok and fact is not None else None,
        "refundOrderCount": fact.refund_order_count if ok and fact is not None else None,
        "roiSource": fact.roi_source if fact is not None else "",
        "adCostRaw": fact.ad_cost_raw if fact is not None else None,
        "adCostUnit": fact.ad_cost_unit if fact is not None else LIVE_ROOM_COST_UNIT,
        # 平台原值（含全 0）：只作证据，页面不直接展示为真实指标
        "platformRaw": {
            "cost": fact.cost,
            "gmv": fact.gmv,
            "roi": fact.roi,
            "payOrderCount": fact.pay_order_count,
        }
        if fact is not None
        else None,
        "estimate": state != "nonzero",
        "estimateSource": "" if state == "nonzero" else "hour_bucket_sum",
        "pullStatus": fact.pull_status if fact is not None else "missing",
        "pullError": fact.pull_error if fact is not None else "",
        "statDatetimeRaw": fact.stat_datetime_raw if fact is not None else "",
        "fetchedAt": utc_iso(fact.fetched_at) if fact is not None else "",
    }


def _latest_sync_runs(
    db, advertiser_ids: list[str], start_date: date | None = None, end_date: date | None = None
) -> dict[str, SyncRun]:
    """每个账户最近一条直播场次同步记录（source=qianchuan / granularity=room）。"""
    if not advertiser_ids:
        return {}
    query = select(SyncRun).where(
        SyncRun.source == "qianchuan",
        SyncRun.granularity == "room",
        SyncRun.advertiser_id.in_(advertiser_ids),
    )
    if start_date is not None and end_date is not None:
        query = query.where(SyncRun.stat_date.between(start_date, end_date))
    latest: dict[str, SyncRun] = {}
    for row in db.scalars(query.order_by(SyncRun.id.desc())).all():
        if row.advertiser_id not in latest:
            latest[row.advertiser_id] = row
    return latest


SWITCH_HINT = (
    "当前应用为千川应用，v3 report/live_room/analysis/get 属巨量引擎接口"
    "（权限点「数据报表-电商直播数据」、接入能力「巨量PC」），千川权限点表无此项，已停用。"
    "场次发现已切换 today_live/room/get；历史场次仅保留本地已观测记录（本地观测，无法回补）。"
)


PLATFORM_CODE_PATTERN = re.compile(r"code=(\d{3,6})")


def _parse_run_message(message: str) -> tuple[int | None, str]:
    """从 SyncRun.message 里还原平台 code / request_id，便于前端显示具体原因。

    平台原文由 material_board_service._get 透出（code=xxx message request_id=xxx），
    调度写 SyncRun 时没有结构化字段，这里解析回来；解析不到就返回原始 message。
    """
    text = str(message or "")
    code_match = PLATFORM_CODE_PATTERN.search(text)
    return (int(code_match.group(1)) if code_match else None), _request_id(text)


def session_data_status(
    db,
    advertiser_ids: list[str],
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict:
    """场次数据状态：已切 today_live，不再把 v3 的 40002 当红色错误展示。

    官方核实 v3 report/live_room/analysis/get 属巨量引擎接口，千川应用没有该权限点，
    因此历史记录里的 permission_denied 统一映射为 local_only（本地观测，无法回补），
    前端用 hint 展示「已切换 today_live」即可，不显示 40002 红字。
    """
    latest = _latest_sync_runs(db, advertiser_ids, start_date, end_date)
    # 历史区间内没有同步记录时回退到该账户最近一次同步：这样停用 v3 后的 local_only
    # 状态在历史列表空态也能展示，而不是显示「尚无同步记录」
    missing = [advertiser_id for advertiser_id in advertiser_ids if advertiser_id not in latest]
    if missing:
        latest.update(_latest_sync_runs(db, missing))
    accounts: list[dict] = []
    statuses: list[str] = []
    local_only = False
    for advertiser_id in advertiser_ids:
        run = latest.get(advertiser_id)
        if run is None:
            status = "unknown"
            message = "尚无场次同步记录"
            checked_at = ""
            rows = 0
        else:
            raw_status = str(run.status or "unknown")
            # 历史 permission_denied 是 v3 跨平台权限，已停用：映射成本地观测，不再报红
            if raw_status == SourceStatus.PERMISSION_DENIED:
                status = "local_only"
                message = "v3 直播场次接口已停用，历史场次仅保留本地观测记录"
            else:
                status = raw_status
                message = str(run.message or "")
            checked_at = utc_iso(run.finished_at)
            rows = int(run.row_count or 0)
        # 平台 code / request_id：不吞掉错误原文，前端红条要能显示具体原因
        platform_code, request_id = _parse_run_message(message)
        if status == "local_only":
            local_only = True
        accounts.append(
            {
                "advertiserId": advertiser_id,
                "status": status,
                "message": message,
                "platformCode": platform_code,
                "platformMessage": message if status == SourceStatus.ERROR else "",
                "requestId": request_id,
                "checkedAt": checked_at,
                "rowCount": rows,
            }
        )
        statuses.append(status)
    if not accounts:
        overall = "unknown"
    elif all(status == SourceStatus.OK for status in statuses):
        overall = SourceStatus.OK
    elif "error" in statuses:
        overall = SourceStatus.ERROR
    elif all(status in ("local_only", SourceStatus.EMPTY) for status in statuses):
        overall = "local_only"
    elif local_only:
        overall = "partial"
    else:
        overall = "unknown"
    notes: list[str] = []
    if local_only:
        notes.append(SWITCH_HINT)
    # 顶层把平台 code / message / request_id 一并带出：前端红条不再只剩通用文案
    error_account = next(
        (
            item
            for item in accounts
            if item["status"] == SourceStatus.ERROR and item.get("message")
        ),
        None,
    )
    coded_account = next((item for item in accounts if item.get("platformCode")), None)
    if local_only:
        top_message = SWITCH_HINT
    elif error_account is not None:
        top_message = error_account["message"]
    else:
        top_message = ""
    return {
        "status": overall,
        # 场次发现来源：today_live 已接管；local_only 时历史只能看本地
        "discovery": "local_only" if local_only else "today_live",
        "localOnly": local_only,
        "message": top_message,
        "hint": SWITCH_HINT if local_only else "",
        "platformCode": (coded_account or {}).get("platformCode"),
        "platformMessage": (error_account or {}).get("message", ""),
        "requestId": (coded_account or error_account or {}).get("requestId", ""),
        "checkedAt": accounts[0]["checkedAt"] if accounts else "",
        "accounts": accounts,
        "notes": notes,
    }


def _estimate_session_cost(db, session: DimLiveRoomSession, token: str) -> dict:
    """本地小时快照估算本场消耗：B 不可用时给它，不让页面静默显示 0。

    口径与场次详情一致：开播小时 → 下播小时整桶求和（不改归因口径）。
    """
    hours = session_hour_keys(session)
    if not hours:
        return {
            "available": False,
            "cost": None,
            "source": "hour_bucket_sum",
            "estimated": True,
            "reason": "场次时长为 0，无法按小时桶估算",
        }
    if not token:
        return {
            "available": False,
            "cost": None,
            "source": "hour_bucket_sum",
            "estimated": True,
            "reason": "缺少 access_token，未做本地小时快照估算",
        }
    try:
        shares = _hour_shares(db, session, hours)
        collected = _collect_hour_buckets(db, session.advertiser_id, hours, shares, token)
    except Exception as exc:  # noqa: BLE001 - 估算失败不能影响场次列表
        logger.warning(
            "场次消耗估算失败 advertiser_id=%s room_id=%s：%s",
            session.advertiser_id,
            session.room_id,
            exc,
        )
        return {
            "available": False,
            "cost": None,
            "source": "hour_bucket_sum",
            "estimated": True,
            "reason": f"本地小时快照估算失败：{str(exc)[:120]}",
        }
    cost = round(
        sum(item["cost"] for item in collected["video"].values()) + collected["screenTotal"], 2
    )
    return {
        "available": True,
        "cost": cost,
        "source": "hour_bucket_sum",
        "estimated": True,
        "hourBuckets": len(hours),
        "errors": (collected.get("errors") or [])[:3],
        "note": "本地小时快照估算，不是平台场次原值；平台指标可用后以平台值为准",
    }


def list_sessions(
    db,
    advertiser_ids: list[str],
    start_date: date,
    end_date: date,
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """场次列表：默认按开播时间倒序，分页默认 10。"""
    if not advertiser_ids:
        return {"total": 0, "page": page, "pageSize": page_size, "items": []}
    base = (
        select(DimLiveRoomSession, FactLiveRoomSessionMetrics, Advertiser.name)
        .outerjoin(
            FactLiveRoomSessionMetrics,
            (FactLiveRoomSessionMetrics.advertiser_id == DimLiveRoomSession.advertiser_id)
            & (FactLiveRoomSessionMetrics.room_id == DimLiveRoomSession.room_id)
            & (FactLiveRoomSessionMetrics.stat_date == DimLiveRoomSession.stat_date),
        )
        .outerjoin(Advertiser, Advertiser.advertiser_id == DimLiveRoomSession.advertiser_id)
        .where(
            DimLiveRoomSession.advertiser_id.in_(advertiser_ids),
            DimLiveRoomSession.stat_date.between(start_date, end_date),
        )
    )
    total = db.scalar(
        select(func.count())
        .select_from(DimLiveRoomSession)
        .where(
            DimLiveRoomSession.advertiser_id.in_(advertiser_ids),
            DimLiveRoomSession.stat_date.between(start_date, end_date),
        )
    ) or 0
    rows = db.execute(
        base.order_by(DimLiveRoomSession.room_start_at.desc(), DimLiveRoomSession.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = []
    token = resolve_access_token(db) if rows else ""
    # 列表的商品数 / 人群可用性只读库，一次批量查询，不为列表额外打平台接口
    extras_map = live_audience_service.session_extras_status(db, [row[0] for row in rows])
    for session, fact, advertiser_name in rows:
        # 只有 nonzero 才给数值：zero_cost / no_rows / error 一律 null，页面显示「—」
        state = metrics_state(fact)
        ok = state == "nonzero"
        item = {
            "advertiserId": session.advertiser_id,
            "advertiserName": advertiser_name or "",
            "roomId": session.room_id,
            "roomTitle": session.room_title,
            "anchorNick": session.anchor_nick,
            "roomCover": session.room_cover,
            "awemeId": session.aweme_id,
            "awemeName": session.aweme_name or "",
            # 抖音头像：稳定代理地址（直链带签名会过期，由后端 10 分钟短缓存刷新）
            "awemeAvatar": today_live_service.avatar_proxy_path(
                session.advertiser_id, session.aweme_id or ""
            )
            if (session.aweme_avatar or session.aweme_id)
            else "",
            "startAt": bj_text(session.room_start_at),
            "endAt": bj_text(session.room_end_at),
            "startAtUtc": utc_iso(session.room_start_at),
            "endAtUtc": utc_iso(session.room_end_at),
            "statDate": session.stat_date.isoformat(),
            "durationMinutes": _duration_minutes(session),
            "status": session.room_status,
            "statusLabel": STATUS_LABELS.get(session.room_status, session.room_status or "未知"),
            "hasMetrics": ok,
            "metricsStatus": state,
            "metricsMessage": (fact.pull_error if fact is not None and fact.pull_error else "")
            or METRICS_STATE_MESSAGES.get(state, ""),
            "cost": fact.cost if ok and fact is not None else None,
            "gmv": fact.gmv if ok and fact is not None else None,
            "roi": fact.roi if ok and fact is not None else None,
            "settleAmount": fact.settle_amount if ok and fact is not None else None,
            "payOrderCount": fact.pay_order_count if ok and fact is not None else None,
            "windowMismatch": bool(session.window_mismatch),
        }
        # 商品维度：历史场次 unavailable（product_list 无 date_time），不能当 0 个商品
        extra = extras_map.get(
            f"{session.advertiser_id}|{session.room_id}|{session.stat_date}"
        ) or {}
        item["productCount"] = extra.get("productCount", 0)
        item["productsStatus"] = extra.get("productsStatus", "not_pulled")
        item["productsAvailable"] = bool(extra.get("productsAvailable"))
        item["audienceAvailable"] = bool(extra.get("audienceAvailable"))
        item["audienceStatus"] = extra.get("audienceStatus", "not_pulled")
        if not ok:
            # 平台指标不可用：单独给本地小时快照估算，并明确 estimate=true，不静默填 0
            item["estimate"] = _estimate_session_cost(db, session, token)
        items.append(item)
    data_status = session_data_status(db, advertiser_ids, start_date, end_date)
    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "dateRange": {"startDate": start_date.isoformat(), "endDate": end_date.isoformat()},
        "dataStatus": data_status,
        "notes": list(data_status.get("notes") or []),
        "items": items,
    }


def _notes(
    session: DimLiveRoomSession,
    fact,
    duration: float,
    hours: list[datetime],
    session_cost_source: str,
    attributed: float,
    overflow: float,
    residual: float,
    errors: list[str],
) -> list[str]:
    notes = [
        "场次消耗 / GMV / ROI 取乘方口径（dimension_data/room）平台原值；"
        "live_room/analysis 的消耗为抖音号维度且官方未标单位，只落 adCostRaw 供核对。",
        "素材归因按「开播所在小时 → 下播所在小时」闭区间小时桶整桶求和"
        f"（本场 {len(hours)} 个桶）；跨零点把次日 0 点桶算进来，不做分钟比例拆分、"
        "不做下一场切割、不做 15 分钟封顶。",
        "同一小时桶被同账户两场同时覆盖时，按各场在该小时的分钟占比拆分该小时，"
        "保证同一桶不重复计入；正常不重叠时就是整桶相加。",
        "AIGC / AI成片当前没有接口字段：residual = max(场次总消耗 − 直播画面 − 视频素材, 0)，"
        "在 typeBreakdown 里归到「AIGC+AI成片」，不影响视频素材归因。",
        "素材层是估算（报表只有小时桶，素材主题没有 room 维度），不是平台场次原值；"
        f"场次总消耗来源 sessionCostSource={session_cost_source}。",
    ]
    if overflow > 0:
        notes.append(
            f"素材归因合计高于场次总消耗 {round(overflow, 2)} 元，差额记 overflowCost："
            "整桶求和与平台场次起止口径天然存在差，不做缩放、不摊回。"
        )
    if residual > 0:
        notes.append(
            f"差额估算 residual={round(residual, 2)}：归因小时桶合计少于场次总消耗的部分，"
            "归到「AIGC+AI成片」。"
        )
    if session.room_status == "LIVING":
        notes.append("本场仍在直播：归因小时桶到当前时刻所在小时为止。")
    if duration < DRILLDOWN_MIN_MINUTES:
        notes.append(
            f"场次时长 {duration} 分钟 < {DRILLDOWN_MIN_MINUTES} 分钟，整桶求和误差过大，不下钻。"
        )
    if session.start_basis != "platform":
        notes.append("A 未返回开播时间，已按查询日 00:00（北京）兜底，startBasis=fallback_day。")
    if session.window_mismatch:
        notes.append(session.mismatch_reason or "场次时间与本地状态事件不一致，已保留双值。")
    if fact is None:
        notes.append("本场尚未拉取到场次指标（B 未成功或还没到同步时间）。")
    elif metrics_state(fact) == "zero_cost":
        notes.append(
            "平台返回了场次指标行但消耗/GMV/ROI 全为 0（zero_cost）：不作为本场真实 0，"
            "指标显示「—」；场次消耗按本地小时快照估算并标 estimate=true。"
        )
    elif fact.pull_status != "ok":
        notes.append(f"本场指标拉取状态 {fact.pull_status}：{fact.pull_error or '无错误信息'}")
    notes.extend(errors)
    return notes


def session_detail(
    db,
    advertiser_id: str,
    room_id: str,
    stat_date: date | None = None,
    start_at: str | None = None,
) -> dict | None:
    """场次详情：平台指标原值 + 素材小时桶整桶归因 + 四类分项/差额/溢出 + 说明。

    同一 room_id 可能跨天（甚至同日）多场，只按 room_id 取最新一场会点错行：
    - stat_date：北京日切日期（列表行的 statDate），过滤掉其它天的同名 room_id；
    - start_at：北京开播时间文本（列表行的 startAt），同日多场时精确定位；
    - 两者都不传时保持原行为：取该 room_id 最新一场。
    start_at 格式非法时抛 ValueError，由接口层转 400，不静默退回最新一场。
    """
    query = select(DimLiveRoomSession).where(
        DimLiveRoomSession.advertiser_id == advertiser_id,
        DimLiveRoomSession.room_id == room_id,
    )
    if stat_date is not None:
        query = query.where(DimLiveRoomSession.stat_date == stat_date)
    if start_at:
        parsed = _parse_bj_time(start_at)
        if parsed is None:
            raise ValueError("startAt 格式应为 'YYYY-MM-DD HH:MM:SS'（北京时间）")
        query = query.where(DimLiveRoomSession.room_start_at == to_utc(parsed))
    session = db.scalars(
        query.order_by(DimLiveRoomSession.room_start_at.desc(), DimLiveRoomSession.id.desc())
    ).first()
    if session is None:
        return None
    fact = db.scalars(
        select(FactLiveRoomSessionMetrics).where(
            FactLiveRoomSessionMetrics.advertiser_id == advertiser_id,
            FactLiveRoomSessionMetrics.room_id == room_id,
            FactLiveRoomSessionMetrics.stat_date == session.stat_date,
        )
    ).first()
    duration = _duration_minutes(session)
    metrics = _metrics_payload(fact)
    metrics_ok = metrics["metricsStatus"] == "nonzero"
    platform_cost = (
        float(fact.cost)
        if fact is not None and metrics_ok and (fact.cost or 0) > 0
        else None
    )
    hours = session_hour_keys(session)
    drilldown = duration >= DRILLDOWN_MIN_MINUTES and bool(hours)
    materials: list[dict] = []
    attributed = 0.0
    video_total = 0.0
    screen_total = 0.0
    errors: list[str] = []
    if drilldown:
        token = resolve_access_token(db)
        shares = _hour_shares(db, session, hours)
        collected = _collect_hour_buckets(db, advertiser_id, hours, shares, token)
        errors = collected["errors"]
        meta = _material_meta(db, advertiser_id, list(collected["video"].keys()))
        for item in collected["video"].values():
            info = meta.get(item["materialId"]) or {}
            materials.append(
                {
                    "materialId": item["materialId"],
                    "title": info.get("title") or item["name"] or "",
                    "coverUrl": info.get("coverUrl") or "",
                    "coverPath": (
                        f"{settings.api_prefix}/dashboard/materials/cover"
                        f"?advertiserId={advertiser_id}&materialId={item['materialId']}"
                    ),
                    "type": "video",
                    "costEstimate": round(item["cost"], 2),
                    "costShare": 0.0,
                    "bucketCount": len(item["hourKeys"]),
                    "hourKeys": [key.strftime("%Y-%m-%d %H:%M") for key in sorted(item["hourKeys"])],
                    "estimated": True,
                }
            )
        screen_cost = round(collected["screenTotal"], 2)
        screen_hours = sorted(collected["screenHours"])
        if screen_cost > 0:
            materials.append(
                {
                    "materialId": "LIVE_SCREEN",
                    "title": "直播间画面",
                    "coverUrl": "",
                    "coverPath": "",
                    "type": "live_screen",
                    "costEstimate": screen_cost,
                    "costShare": 0.0,
                    "bucketCount": len(screen_hours),
                    "hourKeys": [key.strftime("%Y-%m-%d %H:%M") for key in screen_hours],
                    "estimated": True,
                }
            )
        materials.sort(key=lambda row: (-row["costEstimate"], row["materialId"]))
        video_total = round(
            sum(row["costEstimate"] for row in materials if row["type"] == "video"), 2
        )
        screen_total = screen_cost
        attributed = round(sum(row["costEstimate"] for row in materials), 2)
        for row in materials:
            row["costShare"] = round(row["costEstimate"] / attributed, 4) if attributed else 0.0
    session_cost = platform_cost if platform_cost is not None else attributed
    session_cost_source = "platform" if platform_cost is not None else "hour_bucket_sum"
    known_total = round(video_total + screen_total, 2)
    residual = round(max(session_cost - known_total, 0.0), 2)
    overflow = round(max(attributed - session_cost, 0.0), 2)
    # 场次商品 / 直播间人群：只有当日场次能拉（两个接口都无日期参数）。
    # 详情页按需补齐（同场次 single-flight + 5 分钟 TTL），历史场次只标 unavailable。
    try:
        live_audience_service.ensure_session_extras(db, session)
    except Exception:  # noqa: BLE001 - 画像补齐失败不能影响详情主体
        db.rollback()
        logger.exception("场次画像按需补齐失败 room_id=%s", room_id)
    products = live_audience_service.products_payload(db, session)
    audience = live_audience_service.audience_payload(db, session)
    # 详情页头部需要账户名：列表有、详情缺，前端只能拿 advertiserId 顶替
    advertiser_name = (
        db.scalar(select(Advertiser.name).where(Advertiser.advertiser_id == advertiser_id)) or ""
    )
    return {
        "advertiserId": advertiser_id,
        "advertiserName": advertiser_name,
        "roomId": session.room_id,
        "roomTitle": session.room_title,
        "anchorNick": session.anchor_nick,
        "roomCover": session.room_cover,
        "awemeId": session.aweme_id,
        "awemeName": session.aweme_name or "",
        # 抖音头像走稳定代理地址（签名直链会过期，前端不要长期缓存原 URL）
        "awemeAvatar": today_live_service.avatar_proxy_path(
            advertiser_id, session.aweme_id or ""
        )
        if (session.aweme_avatar or session.aweme_id)
        else "",
        "startAt": bj_text(session.room_start_at),
        "endAt": bj_text(session.room_end_at),
        "startAtUtc": utc_iso(session.room_start_at),
        "endAtUtc": utc_iso(session.room_end_at),
        "statDate": session.stat_date.isoformat(),
        "durationMinutes": duration,
        "status": session.room_status,
        "statusLabel": STATUS_LABELS.get(session.room_status, session.room_status or "未知"),
        # 场次同步数据状态：40002 无权限时前端展示「缺少直播场次报表权限」，不当空数据
        "dataStatus": session_data_status(
            db, [advertiser_id], session.stat_date, session.stat_date
        ),
        "windowMismatch": bool(session.window_mismatch),
        "window": {
            "startAt": bj_text(session.room_start_at),
            "endAt": bj_text(session.room_end_at),
            "startBasis": session.start_basis,
            "startTimeRaw": session.start_time_raw,
            "endTimeRaw": session.end_time_raw,
            "statusEventAt": bj_text(session.status_event_at),
            "statusEventStatus": session.status_event_status,
            "mismatchReason": session.mismatch_reason,
        },
        "hourBuckets": [hour.strftime("%Y-%m-%d %H:%M") for hour in hours],
        "bucketCount": len(hours),
        "metrics": metrics,
        "metricsStatus": metrics["metricsStatus"],
        "sessionCost": session_cost,
        "sessionCostSource": session_cost_source,
        # 平台指标不可用（zero_cost / no_rows / error）时，sessionCost 是本地小时桶估算
        "sessionCostIsEstimate": session_cost_source != "platform",
        "materials": materials,
        "materialCostSum": attributed,
        "attributedCost": attributed,
        "typeBreakdown": {
            "liveScreen": screen_total,
            "videoMaterial": video_total,
            "aigc": 0.0,
            "aiVideo": 0.0,
            "residual": residual,
            "residualAssignedTo": "AIGC+AI成片",
        },
        "overflowCost": overflow,
        # 场次 × 商品（当日场次可得；历史 unavailable，不用 0 补）
        "products": products["items"],
        "productsStatus": products["status"],
        "productsAvailable": products["available"],
        "productsUnavailable": products["unavailable"],
        "productsMessage": products["message"],
        # 平台 code / request_id（与前端 productsPlatformCode / productsRequestId 对齐）
        "productsPlatformCode": products.get("platformCode"),
        "productsRequestId": products.get("requestId", ""),
        "productsFetchedAt": products["fetchedAt"],
        "productUnit": products["unit"],
        "productCount": products["count"],
        # 直播间人群（CITY/GENDER/AGE × ENTER/PAY，最新快照）
        "audience": audience,
        # 录屏轻量字段：只查条数/最近导入/拆解状态，不读视频、不返路径
        **live_recording_service.recording_summary(db, advertiser_id, room_id),
        "audienceAvailable": audience["available"],
        "audienceStatus": audience["status"],
        "drilldownAvailable": drilldown,
        "drilldownReason": ""
        if drilldown
        else f"场次时长 {duration} 分钟 < {DRILLDOWN_MIN_MINUTES} 分钟",
        "notes": _notes(
            session,
            fact,
            duration,
            hours,
            session_cost_source,
            attributed,
            overflow,
            residual,
            errors,
        ),
    }
