"""直播主计划本体编辑：日预算 / ROI 目标。

平台能力（官方文档 + 实测口径）：
- 预算：`uni_promotion/ad/budget/update`，`budget` 单位元、float、最多两位小数；
- ROI：`uni_promotion/ad/roi2_goal/update`，`roi2_goal` float、最多两位小数。

文档未声明最小值、步进或单调方向，因此本地只校验「最多两位小数」，
其余交给平台，平台返回的 code / error_message 原样透出，不自行拍范围。
"""
from __future__ import annotations

import time
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.rbac import User
from app.schemas import LivePlanUpdateRequest
from app.services.audit_service import write_audit
from app.services.scope_service import get_visible_advertiser_ids

FIELD_BUDGET = "budget"
FIELD_ROI = "roi_goal"
FIELD_LABELS = {FIELD_BUDGET: "直播计划日预算", FIELD_ROI: "直播计划ROI目标"}

# 约束直接来自官方文档字段说明，供前端展示；不在本地新增数字限制
EDIT_CONSTRAINTS = {
    FIELD_BUDGET: {
        "decimals": 2,
        "unit": "元",
        "hint": (
            "官方接口只声明「单位元、最多两位小数」。实测平台返回：单次修改幅度不能低于 100.00 元，"
            "取值范围 300.00~999999999.99；本地不拦截，最终以平台实时校验为准并原样展示报错。"
        ),
    },
    FIELD_ROI: {
        "decimals": 2,
        "unit": "",
        "hint": (
            "官方接口只声明「最多两位小数」。实测 0.01 可提交，平台未返回明确下限；"
            "本地不拦截，最终以平台实时校验为准并原样展示报错。"
        ),
    },
}


class LivePlanEditError(Exception):
    """可直接展示给用户的校验/平台错误。"""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        platform_code: int | None = None,
        platform_message: str = "",
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.platform_code = platform_code
        self.platform_message = platform_message

    def to_detail(self) -> dict:
        return {
            "message": self.message,
            "platformCode": self.platform_code,
            "platformMessage": self.platform_message,
        }


def _ensure_visible(db: Session, user: User, advertiser_id: str) -> None:
    if advertiser_id not in get_visible_advertiser_ids(db, user):
        raise LivePlanEditError("无权操作该账户", 403)


def _pick_delivery_plan(plans: list[dict]) -> dict:
    """与批量页计划头一致：优先投放中，其次第一条。"""
    if not plans:
        return {}
    return next((item for item in plans if item.get("status") == "DELIVERY_OK"), plans[0])


# 计划列表接口限流很紧（40100）。页面计划头与本服务共用这份 45s 缓存，
# 一次「修改」通常可复用页面刚拉到的数据，只发一次 update 请求。
_PLANS_CACHE: dict[str, dict] = {}
_PLANS_TTL = 45


def load_plans(db: Session, advertiser_id: str, refresh: bool = False) -> tuple[list[dict], float]:
    """拉取直播计划列表；命中 45s 缓存则零上游请求。"""
    key = str(advertiser_id)
    cached = _PLANS_CACHE.get(key)
    if not refresh and cached and time.time() - cached["ts"] <= _PLANS_TTL:
        return cached["plans"], cached["ts"]

    source = get_metrics_source(db)
    result: dict = {}
    for attempt in range(3):
        result = source.fetch_live_plans(advertiser_id)
        if result.get("code") != 40100:
            break
        time.sleep(3.2 * (attempt + 1))
    if result.get("status") == SourceStatus.EMPTY:
        _PLANS_CACHE[key] = {"ts": time.time(), "plans": []}
        return [], _PLANS_CACHE[key]["ts"]
    if result.get("status") != SourceStatus.OK:
        raise LivePlanEditError(
            result.get("message") or "直播计划拉取失败", 502, result.get("code")
        )
    plans = (result.get("data") or {}).get("plans") or []
    _PLANS_CACHE[key] = {"ts": time.time(), "plans": plans}
    return plans, _PLANS_CACHE[key]["ts"]


def _normalize_value(field: str, value: float) -> float:
    label = FIELD_LABELS[field]
    try:
        decimal = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise LivePlanEditError(f"{label}不是有效数值") from exc
    if not decimal.is_finite():
        raise LivePlanEditError(f"{label}不是有效数值")
    # 官方仅允许两位小数；超过直接拒绝，避免静默四舍五入掩盖输入
    if decimal.as_tuple().exponent < -2:
        raise LivePlanEditError(f"{label}最多支持两位小数（平台接口约束）")
    return float(decimal)


def get_edit_options(db: Session, user: User, advertiser_id: str) -> dict:
    _ensure_visible(db, user, advertiser_id)
    plan = _pick_delivery_plan(load_plans(db, advertiser_id)[0])
    if not plan:
        raise LivePlanEditError("当前账户没有直播全域计划", 404)
    return {
        "planId": plan.get("planId") or "",
        "budget": plan.get("budget"),
        "roiGoal": plan.get("roiGoal"),
        "status": plan.get("status") or "",
        "statusLabel": plan.get("statusLabel") or "",
        "inDelivery": plan.get("status") == "DELIVERY_OK",
        "constraints": {
            FIELD_BUDGET: EDIT_CONSTRAINTS[FIELD_BUDGET],
            FIELD_ROI: EDIT_CONSTRAINTS[FIELD_ROI],
        },
    }


def update_plan(db: Session, user: User, req: LivePlanUpdateRequest, ip: str = "") -> dict:
    _ensure_visible(db, user, req.advertiserId)
    if not req.confirmed:
        raise LivePlanEditError("该操作会直接修改线上直播计划，请二次确认后再提交")

    field = req.field
    if field not in FIELD_LABELS:
        raise LivePlanEditError(f"不支持的字段：{field}")
    # 先做本地可判定的校验，避免无意义的平台请求（也避开列表接口限流）
    value = _normalize_value(field, req.value)

    plans = load_plans(db, req.advertiserId)[0]
    plan = next((item for item in plans if str(item.get("planId")) == str(req.planId)), None)
    if plan is None:
        raise LivePlanEditError("计划 ID 与账户当前直播计划不一致，请刷新后重试", 404)

    before = plan.get("budget") if field == FIELD_BUDGET else plan.get("roiGoal")
    if before is not None and abs(float(before) - value) < 0.005:
        raise LivePlanEditError(f"{FIELD_LABELS[field]}与当前值相同，无需提交")

    source = get_metrics_source(db)
    if field == FIELD_BUDGET:
        result = source.update_plan_budget(req.advertiserId, req.planId, value)
    else:
        result = source.update_plan_roi2_goal(req.advertiserId, req.planId, value)

    if result.get("status") != SourceStatus.OK:
        message = result.get("message") or "平台未返回错误信息"
        write_audit(
            db,
            user,
            action="live_plan.update",
            resource_type="live_plan",
            resource_id=str(req.planId),
            detail={
                "advertiserId": req.advertiserId,
                "planId": req.planId,
                "field": field,
                "before": before,
                "requested": value,
                "after": None,
                # 改动字段的 old/new 结构，与商品计划编辑审计保持同一形状
                "changes": {field: {"before": before, "after": None}},
                "platform": {
                    "errorCode": result.get("code"),
                    "errorMessage": message,
                },
            },
            result="failed",
            ip=ip,
        )
        code = result.get("code")
        raise LivePlanEditError(
            message,
            502,
            platform_code=code if isinstance(code, int) and code != 0 else None,
            platform_message=str(message),
        )

    # 平台 update 成功即生效；不回读列表（列表接口限流紧），直接把缓存中的该计划
    # 改成提交值，后续页面/编辑复用，45s 后自然过期再拉平台真实值。
    cached = _PLANS_CACHE.get(str(req.advertiserId))
    if cached:
        for item in cached["plans"]:
            if str(item.get("planId")) == str(req.planId):
                item[FIELD_BUDGET if field == FIELD_BUDGET else "roiGoal"] = value
                break
        cached["ts"] = time.time()
    after = value

    write_audit(
        db,
        user,
        action="live_plan.update",
        resource_type="live_plan",
        resource_id=str(req.planId),
        detail={
            "advertiserId": req.advertiserId,
            "planId": req.planId,
            "field": field,
            "before": before,
            "requested": value,
            "after": after,
            "changes": {field: {"before": before, "after": after}},
            "requestId": result.get("requestId", ""),
        },
        result="success",
        ip=ip,
    )
    return {
        "advertiserId": req.advertiserId,
        "planId": req.planId,
        "field": field,
        "before": before,
        "after": after,
        "requestId": result.get("requestId", ""),
    }
