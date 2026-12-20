"""直播分析：场次同步（A 发现 + B 指标）与查询（场次列表 / 场次下钻）。

【已停用并删除】A：GET /open_api/v3.0/report/live_room/analysis/get/
官方核实（2026-12）：该接口属巨量引擎（labels/7），权限点「数据报表-电商直播数据」、
接入能力「巨量PC」；本应用是千川应用，千川权限点表无此项，40002 是跨平台权限，
不是路径/版本/账户问题。旧 A 的 fetch/normalize/落库代码已删除，
场次发现统一走 today_live/room/get（见 today_live_service）。

- 场次指标 B：GET /open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/
  · room_id 是顶层请求参数；start_time=开播时间、end_time=下播/now（在播）；
  · **不传 data_period**（SDK 未声明该接口有该参数），也不做「带参数失败再重试」；
  · metrics 先读 report/uni_promotion/config/get 的 metrics[].field/unit，按消耗/GMV/ROI
    语义选字段；字段不在声明里就不发，单位按声明换算（contract v1.3 §9.5.6）；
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
import time
from datetime import date, datetime, time as dt_time, timedelta

from sqlalchemy import and_, func, or_, select

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource.auth import resolve_access_token
from app.datasource.base import (
    SourceStatus,
    error_code,
    is_permission_denied,
)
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

ROOM_METRICS_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/"
ROOM_CONFIG_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/config/get/"

# B 的 metrics 不再硬编码：先读 report/uni_promotion/config/get 的 metrics[].field/unit，
# 按「消耗 / GMV / ROI / 订单 / 净成交 / 退款」语义选字段。候选只表示优先级，
# 未出现在声明里的字段一律不发（不猜字段）。topic 取直播相关的三个，声明合并后按序命中。
ROOM_METRIC_TOPICS = (
    "OVERALL_ROI_LIVE_AWEME",
    "OVERALL_ROI_LIVE_MATERIAL_VIDEO",
    "OVERALL_ROI_LIVE_MATERIAL_LIVE",
)
ROOM_METRIC_ROLES = {
    "cost": (
        "stat_cost_for_roi2",
        "stat_cost_for_overall_roi2",
        "stat_cost",
        "total_live_cost_flow_ecom",
    ),
    "gmv": (
        "total_pay_order_gmv_for_roi2",
        "total_pay_order_gmv_include_coupon_for_roi2",
        "total_live_pay_order_gmv_flow_ecom",
    ),
    "pay_order_count": ("total_pay_order_count_for_roi2",),
    "roi": ("total_prepay_and_pay_order_roi2",),
    "settle_amount": ("total_order_settle_amount_for_roi2_1h",),
    "settle_order_count": ("total_order_settle_count_for_roi2_1h",),
    "settle_roi": ("total_prepay_and_pay_settle_roi2_1h",),
    "refund_amount": ("total_refund_order_gmv_for_roi2_1h_all",),
    "refund_order_count": ("total_refund_order_count_for_roi2_1h",),
}
# B 的三项核心：任一不在 config 声明内就不发请求、不写 0
ROOM_CORE_ROLES = ("cost", "gmv", "roi")
# 单 topic 对照：只发 OVERALL_ROI_LIVE_AWEME 自己声明的三个字段。
# 这不是猜字段：运行机 config/get 已声明 stat_cost / total_pay_order_gmv_for_roi2 /
# total_prepay_and_pay_order_roi2；探针会再次校验声明，缺一个就不发。
AWEME_CONTROL_TOPIC = "OVERALL_ROI_LIVE_AWEME"
AWEME_CONTROL_FIELDS = {
    "cost": "stat_cost",
    "gmv": "total_pay_order_gmv_for_roi2",
    "roi": "total_prepay_and_pay_order_roi2",
}
_METRIC_PLAN_TTL_SECONDS = 3600
_METRIC_PLAN_CACHE: dict[str, tuple[float, dict]] = {}

MAX_SPAN_DAYS = 62  # 官方：最大时间范围 62 天
BACKFILL_DAYS = 30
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

# 直播计划小时归因：场次级指标不可得时的主来源（用户 2026-12-20 新口径）。
# 接口与字段均为已有实测声明，不新造：
# - 路径：report/uni_promotion/data/get（与素材/画面小时桶同一个 DATA_PATH）；
# - topic：OVERALL_ROI_LIVE_AWEME（直播全域-抖音号，直播计划侧；不含商品计划）；
# - dimensions：仅 range_stat_time_hour（整点桶），不带 material_id，天然是「本小时全部直播计划合计」；
# - metrics：stat_cost / total_pay_order_gmv_for_roi2 / total_pay_order_count_for_roi2 /
#   total_prepay_and_pay_order_roi2（与 AWEME_CONTROL_FIELDS 同一组已声明的字段）；
# - data_period：沿用 settings.report_data_period（默认 OVER_ALL_DATA）。
# 该主题声明里没有 ad_id 维度，取回来就是账号级「直播计划」小时合计，
# 因此不存在「同一笔消耗按多个计划重复相加」的问题；同一小时出现多行只计一次。
LIVE_PLAN_TOPIC = AWEME_CONTROL_TOPIC
LIVE_PLAN_HOUR_DIMENSION = "range_stat_time_hour"
# 金额字段按官方实测单位为「元」（与 §4.1.1 一致），不做分/千分之一分换算
LIVE_PLAN_HOUR_FIELDS = {
    "cost": "stat_cost",
    "gmv": "total_pay_order_gmv_for_roi2",
    "pay_order_count": "total_pay_order_count_for_roi2",
    "roi": "total_prepay_and_pay_order_roi2",
}
LIVE_PLAN_SOURCE = "live_plan_hour"
LIVE_PLAN_SOURCE_LABEL = "直播计划小时归因"
LOCAL_ESTIMATE_SOURCE = "hour_bucket_sum"
LOCAL_ESTIMATE_LABEL = "本地小时快照估算"


# ---------------------------------------------------------------------------
# 时间口径：库内 UTC，业务按北京日切
# ---------------------------------------------------------------------------


def bj_now() -> datetime:
    """当前北京时间（naive，仅用于业务日切与展示，不落库）。"""
    return utcnow() + timedelta(hours=8)


def bj_day(day: date) -> datetime:
    return datetime.combine(day, dt_time.min)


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
# A：场次发现（已停用 v3）
# ---------------------------------------------------------------------------
# 旧 A 的 fetch/normalize/apply 代码已删除：v3 report/live_room/analysis/get 是
# 巨量引擎接口，千川应用无权限（40002）。场次发现统一走 today_live_service。


# ---------------------------------------------------------------------------
# B：场次指标
# ---------------------------------------------------------------------------


def _metric_rows(data: dict, fields: list[str] | tuple[str, ...] = ()) -> list[dict]:
    if not isinstance(data, dict):
        return []
    rows = data.get("list")
    if rows is None:
        rows = data.get("rows")
    if isinstance(rows, list):
        return [item for item in rows if isinstance(item, dict)]
    # 兜底：个别返回把指标直接放在 data 上
    if fields and any(key in data for key in fields):
        return [data]
    return []


def _config_block_metrics(raw: dict, topic: str) -> dict:
    """从 config/get 返回里取该 topic 的 metrics 声明（field -> unit）。"""
    blocks = raw.get("custom_config_datas") or raw.get("data_topics") or []
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue
        if str(block.get("data_topic") or "") != topic:
            continue
        metrics: dict[str, str] = {}
        for item in block.get("metrics") or []:
            if isinstance(item, str):
                metrics[item] = ""
            elif isinstance(item, dict) and item.get("field"):
                metrics[str(item["field"])] = str(
                    item.get("unit") if item.get("unit") is not None else ""
                )
        return metrics
    return {}


def room_metric_plan(advertiser_id: str, token: str, *, force: bool = False) -> dict:
    """读取 uni_promotion config/get 声明，按语义选 B 的 metrics（带 1 小时缓存）。

    返回：
    - selected: role -> {field, unit, scale, topic}
    - missing:  role -> 候选字段（声明里一个都没命中）
    - declared: field -> {unit, topic}
    - topics:   每个 topic 的声明字段数/状态
    """
    now = time.time()
    cached = _METRIC_PLAN_CACHE.get(advertiser_id)
    if not force and cached and now - cached[0] < _METRIC_PLAN_TTL_SECONDS:
        return cached[1]
    declared: dict[str, dict] = {}
    declarations: dict[str, dict] = {}
    topics: dict[str, dict] = {}
    errors: list[str] = []
    for topic in ROOM_METRIC_TOPICS:
        params = {"advertiser_id": advertiser_id, "data_topics": json.dumps([topic])}
        body, error = material_board_service._get(
            ROOM_CONFIG_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            topics[topic] = {"status": "error", "message": error or "", "fields": 0}
            errors.append(f"{topic}: {error or 'config/get 调用失败'}")
            continue
        metrics = _config_block_metrics(body.get("data") or {}, topic)
        declarations[topic] = dict(metrics)
        topics[topic] = {
            "status": "ok" if metrics else "empty",
            "message": "",
            "fields": len(metrics),
        }
        for field, unit in metrics.items():
            declared.setdefault(field, {"unit": unit, "topic": topic})
    selected: dict[str, dict] = {}
    missing: dict[str, tuple[str, ...]] = {}
    for role, candidates in ROOM_METRIC_ROLES.items():
        hit = next((field for field in candidates if field in declared), "")
        if hit:
            unit = declared[hit]["unit"]
            selected[role] = {
                "field": hit,
                "unit": unit,
                "scale": today_live_service.unit_scale(role, unit),
                "topic": declared[hit]["topic"],
            }
        else:
            missing[role] = candidates
    plan = {
        "status": SourceStatus.OK if declared else SourceStatus.ERROR,
        "message": "" if declared else ("；".join(errors) or "config 声明为空"),
        "selected": selected,
        "missing": missing,
        "declared": declared,
        "declarations": declarations,
        "topics": topics,
    }
    # 成功缓存 1 小时；失败只缓存 60 秒，避免逐场同步把 config/get 打成重试风暴
    _METRIC_PLAN_CACHE[advertiser_id] = (
        now if declared else now - _METRIC_PLAN_TTL_SECONDS + 60,
        plan,
    )
    return plan


def aweme_control_plan(plan: dict) -> dict:
    """单 topic 对照计划：只认 OVERALL_ROI_LIVE_AWEME 自己的声明。

    跨 topic 混选可能把 VIDEO 的 stat_cost_for_roi2 带进场次级请求；
    该对照固定用 AWEME 的 stat_cost / total_pay_order_gmv_for_roi2 /
    total_prepay_and_pay_order_roi2，且必须先在 AWEME 声明里全部命中，缺一个就不发。
    """
    declared = (plan.get("declarations") or {}).get(AWEME_CONTROL_TOPIC) or {}
    selected: dict[str, dict] = {}
    missing: dict[str, list[str]] = {}
    for role, field in AWEME_CONTROL_FIELDS.items():
        if field not in declared:
            missing[role] = [field]
            continue
        unit = declared[field]
        selected[role] = {
            "field": field,
            "unit": unit,
            "scale": today_live_service.unit_scale(role, unit),
            "topic": AWEME_CONTROL_TOPIC,
        }
    ready = not missing
    return {
        "status": SourceStatus.OK if ready else SourceStatus.EMPTY,
        "message": (
            ""
            if ready
            else "AWEME 单 topic 声明缺少：{}；按「声明里没有就不发」未发对照请求".format(
                "、".join(f"{role}={fields}" for role, fields in missing.items())
            )
        ),
        "topic": AWEME_CONTROL_TOPIC,
        "selected": selected,
        "missing": missing,
        "declared": declared,
        "topics": plan.get("topics") or {},
    }


def _zero_diagnosis(
    plan: dict,
    fields: list[str],
    start_local: datetime,
    end_local: datetime,
    rows: int,
    status: str,
) -> dict:
    """契约 §9.5.4 五步归因留痕；不写「维度不支持」。"""
    return {
        "step1Declaration": {
            "topics": plan.get("topics") or {},
            "selected": {
                role: {"field": meta["field"], "unit": meta["unit"], "topic": meta["topic"]}
                for role, meta in (plan.get("selected") or {}).items()
            },
            "missing": {role: list(items) for role, items in (plan.get("missing") or {}).items()},
        },
        "step2Request": {"dataPeriod": "未传（SDK 未声明）", "metrics": fields},
        "step3Window": {
            "start": start_local.strftime("%Y-%m-%d %H:%M:%S"),
            "end": end_local.strftime("%Y-%m-%d %H:%M:%S"),
            "basis": "today_live/room/detail 实际开播/下播（北京时间）",
        },
        "step4Rows": {"rows": rows, "status": status},
        "step5CrossCheck": (
            "未自动执行：需同窗口 report/uni_promotion/data/get 的 range_stat_time_hour "
            "整桶汇总与单场值交叉验证"
        ),
        "conclusion": (
            "已按契约 §9.5.4 完成 1~3 步仍未取到非 0：可能是该场在该分区无乘方消耗，"
            "或指标口径不匹配；需第 5 步小时桶交叉验证，不得写成「维度不支持」"
        ),
    }


def _metric_error_payload(
    message: str,
    plan: dict,
    params: dict,
    start_local: datetime | None = None,
    end_local: datetime | None = None,
    fields: list[str] | None = None,
) -> dict:
    denied = is_permission_denied(message)
    diagnosis = _zero_diagnosis(
        plan,
        fields or [],
        start_local or datetime.min,
        end_local or datetime.min,
        0,
        "error",
    )
    return {
        "status": SourceStatus.PERMISSION_DENIED if denied else SourceStatus.ERROR,
        "message": message,
        "rows": [],
        "requestParams": params,
        "platformCode": error_code(message),
        "platformMessage": message,
        "requestId": _request_id(message),
        "diagnosis": diagnosis,
    }


def fetch_room_metrics(
    advertiser_id: str,
    room_id: str,
    start_local: datetime,
    end_local: datetime,
    token: str,
    *,
    metric_plan: dict | None = None,
) -> dict:
    """B：取一场直播的乘方口径指标（dimension 不传 = 区间汇总）。

    参数按 SDK：
    - `room_id` 是顶层请求参数（不是维度）；
    - 不传 `data_period`（SDK 参数表未声明该参数），也不再做「带参数失败再重试」；
    - `metrics` 先读 `report/uni_promotion/config/get` 的 metrics[].field/unit，
      按消耗/GMV/ROI 语义选字段；字段不在声明里就不发，单位按声明换算。

    全 0 时按契约 §9.5.4 五步记录原因（声明 → 不带 data_period → 窗口 → 行数/零值 → 交叉验证），
    不写「维度不支持」，也不用 0 当真实值。
    """
    plan = metric_plan or room_metric_plan(advertiser_id, token)
    base_params = {
        "advertiser_id": advertiser_id,
        "room_id": room_id,
        "start_time": start_local.strftime("%Y-%m-%d %H:%M:%S"),
        "end_time": end_local.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if plan.get("status") != SourceStatus.OK:
        message = f"无法读取 report/uni_promotion/config/get 声明：{plan.get('message') or '未知原因'}"
        payload = _metric_error_payload(
            message, plan, base_params, start_local, end_local
        )
        payload["status"] = SourceStatus.EMPTY
        return payload
    missing = [role for role in ROOM_CORE_ROLES if role not in (plan.get("selected") or {})]
    if missing:
        message = (
            "config 声明里缺少消耗/GMV/ROI 核心字段（缺：{}）；按「声明里没有就不发」"
            "未请求 B，也不用 0 补".format("、".join(missing))
        )
        diagnosis = _zero_diagnosis(plan, [], start_local, end_local, 0, "empty")
        return {
            "status": SourceStatus.EMPTY,
            "message": message,
            "rows": [],
            "requestParams": base_params,
            "diagnosis": diagnosis,
        }
    selected = plan["selected"]
    fields = [
        selected[role]["field"]
        for role in ROOM_METRIC_ROLES
        if role in selected
    ]
    params = dict(base_params)
    params.update(
        {
            "metrics": json.dumps(fields),
            "order_field": selected["cost"]["field"],
            "order_type": "DESC",
            "page": 1,
            "page_size": 10,
        }
    )
    body, error = material_board_service._get(ROOM_METRICS_PATH, params, token, retries=2, ttl=0)
    if body is None:
        message = error or "场次指标接口失败"
        payload = _metric_error_payload(
            message, plan, params, start_local, end_local, fields
        )
        payload["diagnosis"]["step2Request"]["requestError"] = message
        return payload
    rows = _metric_rows(body.get("data") or {}, fields)
    if not rows:
        diagnosis = _zero_diagnosis(plan, fields, start_local, end_local, 0, "empty")
        return {
            "status": SourceStatus.EMPTY,
            "message": "场次指标返回 0 行（empty），不是 0 消耗；原因见 diagnosis 五步",
            "rows": [],
            "requestParams": params,
            "diagnosis": diagnosis,
        }
    totals: dict[str, float] = {}
    hits: dict[str, bool] = {}
    for role, meta in selected.items():
        total = 0.0
        hit = False
        for item in rows:
            value = _num(item.get(meta["field"]))
            if value is None:
                continue
            hit = True
            total += value * meta["scale"]
        totals[role] = round(total, 4)
        hits[role] = hit
    missing_in_response = [role for role in ROOM_CORE_ROLES if not hits.get(role)]
    if missing_in_response:
        # 声明的字段在返回行里缺失：不用 0 补，按 empty 记录，保留原始行供核对
        diagnosis = _zero_diagnosis(
            plan, fields, start_local, end_local, len(rows), "missing_fields"
        )
        diagnosis["step4Rows"]["missingFields"] = [
            selected[role]["field"] for role in missing_in_response
        ]
        available = {
            role: totals[role] for role in selected if hits.get(role)
        }
        return {
            "status": SourceStatus.EMPTY,
            "message": (
                "场次级返回 {} 行但缺少声明中的核心字段：{}；不用 0 补，保留原文供核对".format(
                    len(rows), "、".join(selected[role]["field"] for role in missing_in_response)
                )
            ),
            "rows": rows,
            "totals": available,
            "roles": {
                role: meta["field"] for role, meta in selected.items() if hits.get(role)
            },
            "units": {
                role: meta["unit"] for role, meta in selected.items() if hits.get(role)
            },
            "requestParams": params,
            # 成功响应的行也要能对账：缺字段不代表没有 code/request_id
            "platformCode": int(body.get("code") or 0),
            "platformMessage": str(body.get("message") or ""),
            "requestId": _body_request_id(body),
            "missingFields": [
                selected[role]["field"] for role in missing_in_response
            ],
            "diagnosis": diagnosis,
        }
    stat_datetime = str((rows[0].get("stat_datetime") if rows else "") or "")
    zero = not (
        (totals.get("cost") or 0) > 0
        or (totals.get("gmv") or 0) > 0
        or (totals.get("pay_order_count") or 0) > 0
    )
    diagnosis = _zero_diagnosis(
        plan, fields, start_local, end_local, len(rows), "zero_cost" if zero else "nonzero"
    )
    return {
        "status": SourceStatus.OK,
        "message": (
            "zero_cost：有行但消耗/GMV/订单全为 0；已按契约 §9.5.4 完成声明/参数/窗口核对，"
            "需小时桶交叉验证，不得写成「维度不支持」"
            if zero
            else ""
        ),
        "rows": rows,
        "totals": totals,
        "roles": {role: meta["field"] for role, meta in selected.items()},
        "units": {role: meta["unit"] for role, meta in selected.items()},
        "requestParams": params,
        # 成功响应也要能对账：code/message/request_id 原样带出
        "platformCode": int(body.get("code") or 0),
        "platformMessage": str(body.get("message") or ""),
        "requestId": _body_request_id(body),
        # 官方：dimension 为空时 stat_datetime 返回 room_id，不能当时间解析
        "stat_datetime": stat_datetime,
        "roi_from_platform": bool(hits.get("roi")),
        "diagnosis": diagnosis,
        "zero_cost": zero,
    }


# ---------------------------------------------------------------------------
# B 替代路径探针：uni_promotion config 的 topic 声明里没有 room_id 维度
# ---------------------------------------------------------------------------

UNI_DATA_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/data/get/"


def _alt_totals(rows: list[dict], metrics: list[str]) -> dict:
    totals: dict[str, float] = {}
    for key in metrics:
        total = 0.0
        for row in rows:
            value = _num((row.get("metrics") or {}).get(key)) or _num(row.get(key))
            if value is not None:
                total += value
        totals[key] = round(total, 2)
    return totals


def probe_room_metric_dimensions(
    advertiser_id: str,
    room_id: str,
    room_title: str,
    aweme_id: str,
    start_local: datetime,
    end_local: datetime,
    token: str,
    metrics: list[str] | None = None,
) -> list[dict]:
    """只读探针：用 config 声明里真实存在的维度重试 B，判断场次级指标能否取到。

    契约 v1.3 §9.5.3：`data/get` 没有 room_id 维度不等于「uni_promotion 不能按 room_id」，
    场次级走 `dimension_data/room/get` 的顶层 room_id；这里只是 data/get 的替代路径对照：
    - room_name + 过滤该场直播间名（最接近场次级，依赖名字唯一）；
    - anchor_show_id + 时间窗（账号级，不是场次级，需明确标注）；
    - stat_time_day（日级对照）；
    - range_stat_time_hour（小时对照，可按场次窗口求和）。
    metrics 必须由调用方传入 config 声明里真实存在的字段；为空则不发请求，不猜字段。
    任何一档拿到非 0 才说明该路径可用；全 0/报错都按原文返回。
    """
    metrics = [field for field in (metrics or []) if field]
    if not metrics:
        return [
            {
                "strategy": "skipped",
                "skipped": "config 声明里没有可用于替代路径的指标，未发请求（不猜字段）",
            }
        ]
    start_text = start_local.strftime("%Y-%m-%d %H:%M:%S")
    end_text = end_local.strftime("%Y-%m-%d %H:%M:%S")
    room_name = str(room_title or "")
    topics = {
        "room_name": ("OVERALL_ROI_LIVE_AWEME", ["room_name", "stat_time_day"]),
        "anchor_show_id": ("OVERALL_ROI_LIVE_AWEME", ["anchor_show_id"]),
        "stat_time_day": ("OVERALL_ROI_LIVE_AWEME", ["stat_time_day"]),
        "range_stat_time_hour": ("OVERALL_ROI_LIVE_AWEME", ["range_stat_time_hour"]),
    }
    filters_for = {
        "room_name": (
            [{"field": "room_name", "operator": 7, "values": [room_name]}]
            if room_name
            else []
        ),
        "anchor_show_id": (
            [{"field": "anchor_show_id", "operator": 7, "values": [aweme_id]}]
            if aweme_id
            else []
        ),
        "stat_time_day": [],
        "range_stat_time_hour": [],
    }
    notes = {
        "room_name": "场次级候选：维度 room_name + 过滤本场直播间名；名字重复会串场",
        "anchor_show_id": "账号级：不是场次级，只能做账号窗口对照，不能直接写场次指标",
        "stat_time_day": "日级对照：当天全账号，不是场次级",
        "range_stat_time_hour": "小时对照：按场次窗口求和，跨小时边界会有偏差",
    }
    results: list[dict] = []
    for strategy, (topic, dimensions) in topics.items():
        strategy_metrics = list(metrics)
        params = {
            "advertiser_id": advertiser_id,
            "data_topic": topic,
            "data_period": settings.report_data_period,
            "dimensions": json.dumps(dimensions),
            "metrics": json.dumps(strategy_metrics),
            "filters": json.dumps(filters_for[strategy] or []),
            "start_time": start_text,
            "end_time": end_text,
            "order_by": json.dumps([{"type": 2, "field": strategy_metrics[0]}]),
            "page": 1,
            "page_size": 20,
        }
        body, error = material_board_service._get(
            UNI_DATA_PATH, params, token, retries=1, ttl=0
        )
        if body is None and "metric" in str(error or "").lower() and len(strategy_metrics) > 1:
            # 指标名不被该 topic 支持时退化为只查声明里的第一个字段（不新造字段）
            strategy_metrics = strategy_metrics[:1]
            params["metrics"] = json.dumps(strategy_metrics)
            params["order_by"] = json.dumps([{"type": 2, "field": strategy_metrics[0]}])
            body, error = material_board_service._get(
                UNI_DATA_PATH, params, token, retries=1, ttl=0
            )
        if body is None:
            results.append(
                {
                    "strategy": strategy,
                    "dimensions": dimensions,
                    "filters": filters_for[strategy],
                    "params": params,
                    "status": "error",
                    "code": error_code(error),
                    "message": str(error or "")[:400],
                    "requestId": _request_id(str(error or "")),
                    "rows": 0,
                    "totals": {},
                    "note": notes[strategy],
                }
            )
            continue
        data = body.get("data") or {}
        rows = [item for item in (data.get("rows") or []) if isinstance(item, dict)]
        totals = _alt_totals(rows, strategy_metrics)
        nonzero = any(value > 0 for value in totals.values())
        results.append(
            {
                "strategy": strategy,
                "dimensions": dimensions,
                "filters": filters_for[strategy],
                "params": params,
                "status": "nonzero" if nonzero else "zero",
                "code": int(body.get("code") or 0),
                "message": str(body.get("message") or ""),
                "requestId": _request_id(str(body.get("request_id") or "")),
                "rows": len(rows),
                "totals": totals,
                "sample": json.dumps(rows[0], ensure_ascii=False)[:500] if rows else "",
                "note": notes[strategy],
            }
        )
    return results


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


def _body_request_id(body: dict | None) -> str:
    """成功响应也取 request_id：平台有时放顶层，有时只给 log_id。"""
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
        "平台返回了场次指标行但消耗/GMV/订单全为 0；已按契约 §9.5.4 核对 config 声明、"
        "不带 data_period、窗口对齐，仍为 0，需同窗口小时桶交叉验证；"
        "不作为本场真实 0，页面显示「—」，不得写成「维度不支持」"
    ),
    "no_rows": "没有可用的场次指标行（尚未同步或接口返回 0 行）",
    "error": "场次指标接口报错或无权限，详见平台原文",
}


def _fact_values(payload: dict) -> dict:
    """按 config 声明实际命中的 role 取数；未声明的字段不写，避免用 0 冒充。"""
    totals = payload.get("totals") or {}
    roles = payload.get("roles") or {}
    values: dict[str, float] = {}
    cost = float(totals.get("cost") or 0.0)
    gmv = float(totals.get("gmv") or 0.0)
    values["cost"] = round(cost, 2)
    values["gmv"] = round(gmv, 2)
    if payload.get("roi_from_platform"):
        values["roi"] = round(float(totals.get("roi") or 0.0), 4)
        values["roi_source"] = "platform"
    else:
        values["roi"] = round(gmv / cost if cost else 0.0, 4)
        values["roi_source"] = "computed"
    optional = {
        "settle_amount": 2,
        "settle_order_count": 0,
        "settle_roi": 4,
        "refund_amount": 2,
        "refund_order_count": 0,
        "pay_order_count": 0,
    }
    for role, digits in optional.items():
        if role not in roles:
            continue
        value = float(totals.get(role) or 0.0)
        values[role] = round(value, digits) if digits else value
    values["stat_datetime_raw"] = str(payload.get("stat_datetime") or "")[:64]
    return values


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
                        "zero_cost：有行但消耗/GMV/订单全 0；已按契约 §9.5.4 核对声明/参数/窗口，"
                        "需小时桶交叉验证，不作为真实 0"[:255]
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
                    "roles": payload.get("roles") or {},
                    "units": payload.get("units") or {},
                    # §9.5.4 五步归因留痕：全 0 时能看出声明/参数/窗口/行数依据
                    "diagnosis": payload.get("diagnosis") or {},
                },
                ensure_ascii=False,
                default=str,
            )
        else:
            values = {}
            raw = json.dumps(
                {
                    "error": payload.get("message"),
                    "diagnosis": payload.get("diagnosis") or {},
                },
                ensure_ascii=False,
                default=str,
            )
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


def live_plan_hour_attribution(db, session: DimLiveRoomSession, token: str) -> dict:
    """直播计划小时报表 → 按现有整点桶规则归因到本场（用户 2026-12-20 新口径）。

    口径（不得改动）：
    - 归因小时桶 = 开播所在小时 → 下播所在小时闭区间（`session_hour_keys`），
      下播整点按上一小时、跨零点带出次日 0 点桶；
    - 同一小时被同账户多场覆盖时，按该小时内直播分钟占比拆分（`_hour_shares`）；
    - 维度只有 `range_stat_time_hour`，返回的是该小时全部直播计划合计，
      不再按计划累加，因此不会把同一笔消耗跨计划重复计；
      同一小时出现重复行只计一次（分页/重试重复不放大）。

    金额/订单缺失一律给 None（前端「—」），不用 0 补；消耗为 0 也不算可用，
    交给本地小时快照回退（estimate=true）。
    """
    hours = session_hour_keys(session)
    result = {
        "available": False,
        "source": LIVE_PLAN_SOURCE,
        "sourceLabel": LIVE_PLAN_SOURCE_LABEL,
        # 直播计划小时归因来自平台报表行，不是「凭本地快照估算」，所以 estimated=False
        "estimated": False,
        "cost": None,
        "gmv": None,
        "roi": None,
        "payOrderCount": None,
        "hourBuckets": len(hours),
        "rows": 0,
        "errors": [],
        "request": {
            "path": material_board_service.DATA_PATH,
            "topic": LIVE_PLAN_TOPIC,
            "dimensions": [LIVE_PLAN_HOUR_DIMENSION],
            "metrics": list(LIVE_PLAN_HOUR_FIELDS.values()),
            "dataPeriod": settings.report_data_period,
            "orderBy": [{"type": 2, "field": LIVE_PLAN_HOUR_FIELDS["cost"]}],
        },
    }
    if not hours:
        result["reason"] = "场次时长为 0，没有可归因的小时桶"
        return result
    if not token:
        result["reason"] = "缺少 access_token，未请求直播计划小时报表"
        return result
    shares = _hour_shares(db, session, hours)
    hour_set = set(hours)
    days = sorted({hour.date() for hour in hours})
    totals = {role: 0.0 for role in LIVE_PLAN_HOUR_FIELDS}
    hits = {role: False for role in LIVE_PLAN_HOUR_FIELDS}
    seen_hours: set[datetime] = set()
    errors: list[str] = []
    for day in days:
        rows, error = _fetch_live_plan_hour_rows(db, session.advertiser_id, day, token)
        if error:
            errors.append(f"{day.isoformat()}：{error}")
        for item in rows:
            hour = _row_hour_on_day(item, day)
            if hour is None or hour not in hour_set or hour in seen_hours:
                continue
            share = shares.get(hour, 1.0)
            if share <= 0:
                continue
            seen_hours.add(hour)
            metrics = item.get("metrics") or {}
            for role, field in LIVE_PLAN_HOUR_FIELDS.items():
                if role == "roi":
                    # 平台 ROI 是比率，逐小时相加没有意义，最后按 GMV ÷ 消耗算
                    continue
                # 字段缺失就是 None（_num 会把 None 变成 0，必须先判空，避免用 0 补）
                raw = material_board_service._gv(metrics.get(field))
                if raw is None or raw == "":
                    continue
                value = material_board_service._num(raw)
                if value is None:
                    continue
                totals[role] += value * share
                hits[role] = True
    result["rows"] = len(seen_hours)
    result["errors"] = errors[:3]
    if not hits["cost"]:
        result["reason"] = "直播计划小时报表没有可用消耗行（0 行或缺 {}）{}".format(
            LIVE_PLAN_HOUR_FIELDS["cost"],
            "：" + "；".join(errors[:2]) if errors else "",
        )
        return result
    cost = round(totals["cost"], 2)
    if cost <= 0:
        result["reason"] = "直播计划小时报表有行但消耗为 0（zero_cost），不用 0 回填"
        return result
    gmv = round(totals["gmv"], 2) if hits["gmv"] else None
    result.update(
        available=True,
        cost=cost,
        gmv=gmv,
        payOrderCount=(
            round(totals["pay_order_count"], 2) if hits["pay_order_count"] else None
        ),
        roi=round(gmv / cost, 2) if gmv is not None and gmv > 0 else None,
        roiSource="computed",
        note=(
            "直播计划小时归因：data/get + OVERALL_ROI_LIVE_AWEME + range_stat_time_hour，"
            f"按场次[开播小时, 下播小时]闭区间整桶求和（{len(hours)} 个桶，"
            "重叠小时按直播分钟占比拆分，跨零点含次日 0 点桶）；"
            "是直播计划口径，不是平台场次级原值；ROI 由 GMV ÷ 消耗计算。"
        ),
    )
    return result


def session_metrics_fallback(db, session: DimLiveRoomSession, token: str) -> dict:
    """场次指标回填：直播计划小时归因优先，失败/为空才退回本地小时快照（estimate=true）。"""
    try:
        plan = live_plan_hour_attribution(db, session, token)
    except Exception as exc:  # noqa: BLE001 - 回填失败不能影响场次列表/详情
        logger.warning(
            "直播计划小时归因失败 advertiser_id=%s room_id=%s：%s",
            session.advertiser_id,
            session.room_id,
            exc,
        )
        plan = {
            "available": False,
            "source": LIVE_PLAN_SOURCE,
            "sourceLabel": LIVE_PLAN_SOURCE_LABEL,
            "estimated": False,
            "reason": f"直播计划小时归因失败：{str(exc)[:120]}",
            "errors": [],
        }
    if plan.get("available"):
        return plan
    local = _estimate_session_cost(db, session, token)
    local["source"] = LOCAL_ESTIMATE_SOURCE
    local["sourceLabel"] = LOCAL_ESTIMATE_LABEL
    local["estimated"] = True
    local["gmv"] = None
    local["roi"] = None
    local["payOrderCount"] = None
    local["planHourReason"] = plan.get("reason") or ""
    local["planHourErrors"] = plan.get("errors") or []
    return local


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


def _fetch_live_plan_hour_rows(db, advertiser_id: str, day: date, token: str) -> tuple[list[dict], str]:
    """单日「直播计划」小时桶行（OVERALL_ROI_LIVE_AWEME + range_stat_time_hour）。

    只算直播计划：topic 属直播全域侧，不含商品计划；维度只有小时，
    返回的是该小时全部直播计划合计，不需要再按计划相加。
    """
    if not token:
        return [], "缺少千川 access_token"
    return _fetch_report_rows(
        db,
        advertiser_id,
        day,
        token,
        topic=LIVE_PLAN_TOPIC,
        dimensions=[LIVE_PLAN_HOUR_DIMENSION],
        metric_fields=list(LIVE_PLAN_HOUR_FIELDS.values()),
        filters=[],
        order_field=LIVE_PLAN_HOUR_FIELDS["cost"],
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
    order_field: str | None = None,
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
                # order_by 必填（不传报 40000）；排序字段必须在本主题 metrics 内，
                # 否则报「排序字段未在指标或维度中传入」，所以允许调用方指定。
                "order_by": json.dumps(
                    [{"type": 2, "field": order_field or material_board_service.SORT_FIELDS["cost"]}]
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


def _metrics_payload(fact: FactLiveRoomSessionMetrics | None, overlay: dict | None = None) -> dict:
    """场次指标 DTO：只有可用值才给数值，其余一律 null（前端展示「—」）。

    用户实测 B 对今日 room_id 返回 1 行但消耗/GMV/ROI 全 0，这种 zero_cost
    不能当成本场真实 0；原始 0 值保留在 platformRaw 里作为证据。

    overlay：B 不可用时的直播计划小时归因（source=live_plan_hour）。
    此时 metricsStatus 标成 live_plan_hour，并在 metricsMessage / sourceLabel
    里写明「不是平台场次级原值」，platformRaw 仍保留 B 的原值供核对。
    """
    state = metrics_state(fact)
    if state != "nonzero" and overlay and overlay.get("source") == LIVE_PLAN_SOURCE:
        if overlay.get("available"):
            return {
                "available": True,
                "metricsStatus": LIVE_PLAN_SOURCE,
                "metricsMessage": overlay.get("note") or "",
                "cost": overlay.get("cost"),
                "gmv": overlay.get("gmv"),
                "roi": overlay.get("roi"),
                # 直播计划小时报表没有净成交/退款字段：缺失就是 null，不补 0
                "settleAmount": None,
                "settleOrderCount": None,
                "settleRoi": None,
                "payOrderCount": overlay.get("payOrderCount"),
                "refundAmount": None,
                "refundOrderCount": None,
                "roiSource": overlay.get("roiSource") or "computed",
                "adCostRaw": fact.ad_cost_raw if fact is not None else None,
                "adCostUnit": fact.ad_cost_unit if fact is not None else LIVE_ROOM_COST_UNIT,
                # B 原值（可能全 0 / 无行）只作证据，不参与展示
                "platformRaw": {
                    "cost": fact.cost,
                    "gmv": fact.gmv,
                    "roi": fact.roi,
                    "payOrderCount": fact.pay_order_count,
                }
                if fact is not None
                else None,
                # 报表行 + 归因规则，不是凭本地快照估算
                "estimate": False,
                "estimateSource": LIVE_PLAN_SOURCE,
                "source": LIVE_PLAN_SOURCE,
                "sourceLabel": LIVE_PLAN_SOURCE_LABEL,
                # B 自身的状态仍保留，便于核对「为什么用了直播计划小时归因」
                "platformMetricsStatus": state,
                "pullStatus": fact.pull_status if fact is not None else "missing",
                "pullError": fact.pull_error if fact is not None else "",
                "statDatetimeRaw": fact.stat_datetime_raw if fact is not None else "",
                "fetchedAt": utc_iso(fact.fetched_at) if fact is not None else "",
            }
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

# 历史 SyncRun 里 v3 40002 的识别标记：更新前的调度写过 error + 平台原文，
# 这里统一归一成 local_only，避免用户以为现在还在调巨量引擎接口。
V3_LEGACY_MARKERS = ("live_room/analysis",)
LEGACY_V3_MESSAGE = (
    "历史 v3 直播场次接口已停用（跨平台无权限）；"
    "场次发现已切 today_live/room/get，历史场次仅保留本地观测"
)


def is_legacy_v3_error(status: str, message: str) -> bool:
    """历史记录是否是旧 v3 接口的 40002（不是当前链路在调用）。"""
    if status == SourceStatus.PERMISSION_DENIED:
        return True
    text = str(message or "")
    return any(marker in text for marker in V3_LEGACY_MARKERS)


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
            raw_message = str(run.message or "")
            # 历史 permission_denied / v3 40002 都是旧链路：统一映射成本地观测，不再报红
            if is_legacy_v3_error(raw_status, raw_message):
                status = "local_only"
                message = LEGACY_V3_MESSAGE
            else:
                status = raw_status
                message = raw_message
                if status == "local_only" and any(
                    marker in raw_message for marker in V3_LEGACY_MARKERS
                ):
                    # 已标 local_only 但 message 还留着 v3 原文：同样替换，避免 40002 出现在横幅
                    message = LEGACY_V3_MESSAGE
            checked_at = utc_iso(run.finished_at)
            rows = int(run.row_count or 0)
        # 平台 code / request_id：不吞掉错误原文，前端红条要能显示具体原因
        platform_code, request_id = _parse_run_message(message)
        if status == "local_only":
            # local_only 不是当前平台错误，带 40002 会让人误以为现在还在调 v3
            platform_code, request_id = None, ""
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
        item["metricsSource"] = "platform" if ok else ""
        if not ok:
            # 平台场次级指标不可用：先按「直播计划小时报表 + 现有整点桶规则」归因（用户新口径），
            # 报表失败/为空才退回本地小时快照估算，并保留 estimate=true，不静默填 0
            fallback = session_metrics_fallback(db, session, token)
            item["estimate"] = fallback
            if fallback.get("source") == LIVE_PLAN_SOURCE and fallback.get("available"):
                item.update(
                    {
                        "cost": fallback.get("cost"),
                        "gmv": fallback.get("gmv"),
                        "roi": fallback.get("roi"),
                        "payOrderCount": fallback.get("payOrderCount"),
                        # 值可用（非平台场次级），页面可显示数值；来源单独标明，不当平台原值
                        "hasMetrics": True,
                        "metricsStatus": LIVE_PLAN_SOURCE,
                        "metricsMessage": fallback.get("note") or "",
                        "metricsSource": LIVE_PLAN_SOURCE,
                        "metricsSourceLabel": LIVE_PLAN_SOURCE_LABEL,
                    }
                )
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
    fallback: dict | None = None,
) -> list[str]:
    notes = [
        "场次指标优先级：B（dimension_data/room）有非 0 → 直接用平台场次原值；"
        "否则用「直播计划小时报表 + 现有整点桶规则」归因（source=live_plan_hour）；"
        "报表失败/为空才回退本地小时快照估算（estimate=true）。"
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
            "不用 0 回填；按直播计划小时归因或本地小时快照估算。"
        )
    elif fact.pull_status != "ok":
        notes.append(f"本场指标拉取状态 {fact.pull_status}：{fact.pull_error or '无错误信息'}")
    if session_cost_source == LIVE_PLAN_SOURCE:
        notes.append(
            "场次消耗/GMV/订单取「直播计划小时报表」（report/uni_promotion/data/get，"
            "OVERALL_ROI_LIVE_AWEME + range_stat_time_hour）按现有整点桶规则归因，"
            "source=live_plan_hour：属直播计划口径，不是平台场次级原值；ROI 由 GMV ÷ 消耗计算。"
        )
    elif session_cost_source == LOCAL_ESTIMATE_SOURCE and fallback and fallback.get(
        "planHourReason"
    ):
        notes.append(
            "直播计划小时报表不可用，已回退本地小时快照估算（estimate=true）："
            f"{fallback['planHourReason']}"
        )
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
    token = resolve_access_token(db)
    # B（平台场次级）不可用时先算直播计划小时归因；失败/为空才由 fallback 退回本地快照
    fact_state = metrics_state(fact)
    fallback = (
        session_metrics_fallback(db, session, token) if fact_state != "nonzero" else None
    )
    metrics = _metrics_payload(fact, fallback)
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
    if platform_cost is not None:
        session_cost = platform_cost
        session_cost_source = "platform"
    elif fallback and fallback.get("available") and fallback.get("source") == LIVE_PLAN_SOURCE:
        session_cost = fallback["cost"]
        session_cost_source = LIVE_PLAN_SOURCE
    elif fallback and fallback.get("available") and fallback.get("cost") is not None:
        session_cost = fallback["cost"]
        session_cost_source = LOCAL_ESTIMATE_SOURCE
    else:
        session_cost = attributed
        session_cost_source = LOCAL_ESTIMATE_SOURCE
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
        "sessionCostSourceLabel": {
            "platform": "平台场次级原值",
            LIVE_PLAN_SOURCE: LIVE_PLAN_SOURCE_LABEL,
            LOCAL_ESTIMATE_SOURCE: LOCAL_ESTIMATE_LABEL,
        }.get(session_cost_source, session_cost_source),
        # 只有回退本地小时快照时才是「估算」；直播计划小时归因是平台报表行 + 归因规则
        "sessionCostIsEstimate": session_cost_source == LOCAL_ESTIMATE_SOURCE,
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
            fallback,
        ),
    }
