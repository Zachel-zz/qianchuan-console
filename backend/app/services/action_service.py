"""动作台账（P1-8）最小闭环：创建 → 采纳/驳回 → 完成 → 效果回填。

口径依据：
- docs/千川产品优化步骤清单_P0-P3_v1.0.html P1-8：五要素完整率 100%、驳回必填原因、
  完成 24h 后自动效果标签；
- docs/千川自动化产品规划与现状评估.html 5.4 ③：每条动作必须有「对象、动作、责任人、
  截止时间、停止条件」五要素，缺一不可创建；驳回必须选原因码；
  完成 24h（退款类 72h）后打「有效 / 无效 / 无法判断」标签。

实现约束：
- 每次状态变更只写一条 AuditLog（同一事务提交，不额外写批次/事件，避免审计重复）；
- 状态机只走 pending → completed / pending → rejected，终态不可再改；
- 关闭权限先按「创建人本人 + 管理员」实现，产品权限模型未定（见 TODO）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.permissions import DataScope
from app.models.ops import FactAction
from app.models.rbac import User
from app.services.audit_service import write_audit

STATUS_PENDING = "pending"
STATUS_REJECTED = "rejected"
STATUS_COMPLETED = "completed"

STATUS_LABELS = {
    STATUS_PENDING: "待处理",
    STATUS_REJECTED: "已驳回",
    STATUS_COMPLETED: "已完成",
}

# 五要素：字段名（camelCase，与接口一致）→ 中文名
FIVE_ELEMENTS = (
    ("targetObject", "对象"),
    ("actionType", "动作类型"),
    ("ownerName", "责任人"),
    ("dueAt", "截止时间"),
    ("stopCondition", "停止条件"),
)

# 驳回原因码：两份文档的取值合并（实施方案 R3.6 与产品规划 5.4 ③ 用词略有差异）
REJECT_REASONS = {
    "data_wrong": "数据不对",
    "action_too_aggressive": "动作太激进",
    "action_infeasible": "动作不可行",
    "timing_wrong": "时机不对",
    "manual_done": "已人工处理",
}

# 效果标签：与 business-analysis-design.md 5.4 的 effective/ineffective/inconclusive 对齐
EFFECT_LABELS = {
    "effective": "有效",
    "ineffective": "无效",
    "inconclusive": "无法判断",
}

# 完成到可回填效果的最小间隔；退款类 72h 待产品确认，本期先按 24h 拦截
EFFECT_DELAY_HOURS = 24


class ActionError(ValueError):
    """业务校验失败：接口层转 400/403/409。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    """统一时间入口，便于测试替换。"""
    return utcnow()


def _clean(value) -> str:
    return str(value or "").strip()


def _iso(value: datetime | None) -> str:
    return value.replace(tzinfo=None).isoformat(timespec="seconds") if value else ""


def _is_admin(user: User) -> bool:
    return getattr(getattr(user, "role", None), "code", "") == "admin"


def _can_close(user: User, action: FactAction) -> bool:
    """关闭（驳回/完成）权限：创建人本人或管理员。

    TODO(权限模型待确认): 产品侧尚未确认是否引入「责任人本人可关闭」「主管可代关闭」，
    确认前保持最小权限，避免误开放。
    """
    return action.created_by == user.id or _is_admin(user)


def _next_action_no(db: Session, now: datetime) -> str:
    prefix = f"ACT-{now:%Y%m%d}-"
    used = db.scalar(
        select(func.count())
        .select_from(FactAction)
        .where(FactAction.action_no.like(f"{prefix}%"))
    ) or 0
    return f"{prefix}{int(used) + 1:04d}"


def serialize(action: FactAction, user: User | None = None) -> dict:
    """台账条目接口载荷（字段名与前端「动作台账」tab 约定一致）。"""
    now = _now()
    return {
        "id": action.id,
        "actionNo": action.action_no,
        "advertiserId": action.advertiser_id,
        "targetObject": action.target_object,
        "actionType": action.action_type,
        "ownerName": action.owner_name,
        "dueAt": _iso(action.due_at),
        "stopCondition": action.stop_condition,
        "level": action.level,
        "sourceConclusionId": action.source_conclusion_id,
        "status": action.status,
        "statusLabel": STATUS_LABELS.get(action.status, action.status),
        "overdue": bool(
            action.status == STATUS_PENDING and action.due_at and action.due_at < now
        ),
        "result": action.result,
        "rejectReason": action.reject_reason,
        "rejectReasonLabel": REJECT_REASONS.get(action.reject_reason, action.reject_reason),
        "rejectNote": action.reject_note,
        "rejectedBy": action.rejected_by,
        "rejectedAt": _iso(action.rejected_at),
        "effectLabel": action.effect_label,
        "effectLabelText": EFFECT_LABELS.get(action.effect_label, action.effect_label),
        "effectNote": action.effect_note,
        "effectDueAt": _iso(action.effect_due_at),
        "effectAt": _iso(action.effect_at),
        "createdBy": action.created_by,
        "createdByName": action.created_by_name,
        "createdAt": _iso(action.created_at),
        "completedBy": action.completed_by,
        "completedAt": _iso(action.completed_at),
        # 前端据此决定是否展示「驳回/完成」按钮（服务端仍会再校验一次）
        "canClose": _can_close(user, action) if user is not None else False,
    }


def create_action(db: Session, user: User, payload, ip: str = "") -> FactAction:
    """新建动作：五要素缺一不可（验收：五要素完整率 100%）。"""
    target_object = _clean(getattr(payload, "targetObject", ""))
    action_type = _clean(getattr(payload, "actionType", ""))
    owner_name = _clean(getattr(payload, "ownerName", ""))
    due_at = getattr(payload, "dueAt", None)
    stop_condition = _clean(getattr(payload, "stopCondition", ""))

    missing: list[str] = []
    if not target_object:
        missing.append("对象")
    if not action_type:
        missing.append("动作类型")
    if not owner_name:
        missing.append("责任人")
    if due_at is None:
        missing.append("截止时间")
    if not stop_condition:
        missing.append("停止条件")
    if missing:
        raise ActionError(f"动作台账五要素不完整，缺少：{'、'.join(missing)}")

    level = _clean(getattr(payload, "level", "")) or "L3"
    if level not in ("L1", "L2", "L3", "L4"):
        raise ActionError("级别只支持 L1/L2/L3/L4")

    now = _now()
    action = FactAction(
        action_no=_next_action_no(db, now),
        advertiser_id=_clean(getattr(payload, "advertiserId", "")),
        target_object=target_object[:200],
        action_type=action_type[:32],
        owner_name=owner_name[:64],
        due_at=due_at,
        stop_condition=stop_condition[:500],
        level=level,
        source_conclusion_id=_clean(getattr(payload, "sourceConclusionId", ""))[:64],
        status=STATUS_PENDING,
        created_by=user.id,
        created_by_name=user.name or user.username,
        created_at=now,
    )
    db.add(action)
    db.flush()
    write_audit(
        db,
        user,
        "action_ledger:create",
        "fact_action",
        action.action_no,
        {
            "targetObject": action.target_object,
            "actionType": action.action_type,
            "ownerName": action.owner_name,
            "dueAt": _iso(action.due_at),
            "stopCondition": action.stop_condition,
            "level": action.level,
            "advertiserId": action.advertiser_id,
        },
        ip=ip,
        commit=False,
    )
    db.commit()
    db.refresh(action)
    return action


def _get(db: Session, action_id: int) -> FactAction:
    action = db.get(FactAction, action_id)
    if action is None:
        raise ActionError("动作不存在", 404)
    return action


def _assert_closable(user: User, action: FactAction) -> None:
    if not _can_close(user, action):
        raise ActionError("只有创建人或管理员可以关闭该动作", 403)


def _assert_pending(action: FactAction) -> None:
    if action.status != STATUS_PENDING:
        raise ActionError(
            f"动作当前状态为「{STATUS_LABELS.get(action.status, action.status)}」，不能再操作",
            409,
        )


def reject_action(
    db: Session, user: User, action_id: int, reason: str = "", note: str = "", ip: str = ""
) -> FactAction:
    """驳回：必须选原因码（验收：驳回必填原因）。"""
    action = _get(db, action_id)
    _assert_closable(user, action)
    _assert_pending(action)

    reason_code = _clean(reason)
    if not reason_code:
        raise ActionError("驳回必须选择原因（数据不对/动作太激进/动作不可行/时机不对/已人工处理）")
    # 允许前端直接传中文原因，归一化成原因码
    if reason_code not in REJECT_REASONS:
        reverse = {label: code for code, label in REJECT_REASONS.items()}
        reason_code = reverse.get(reason_code, "")
    if not reason_code:
        raise ActionError(
            f"驳回原因不支持：{reason}（可选：{'/'.join(REJECT_REASONS.values())}）"
        )

    now = _now()
    action.status = STATUS_REJECTED
    action.reject_reason = reason_code
    action.reject_note = _clean(note)[:200]
    action.rejected_by = user.name or user.username
    action.rejected_at = now
    write_audit(
        db,
        user,
        "action_ledger:reject",
        "fact_action",
        action.action_no,
        {"reason": reason_code, "reasonLabel": REJECT_REASONS[reason_code], "note": action.reject_note},
        ip=ip,
        commit=False,
    )
    db.commit()
    db.refresh(action)
    return action


def complete_action(
    db: Session, user: User, action_id: int, result: str = "", ip: str = ""
) -> FactAction:
    """完成：写完成人与完成时间，并预约 24h 后的效果回填窗口。"""
    action = _get(db, action_id)
    _assert_closable(user, action)
    _assert_pending(action)

    now = _now()
    action.status = STATUS_COMPLETED
    action.result = _clean(result)[:500] or "已完成"
    action.completed_by = user.name or user.username
    action.completed_at = now
    action.effect_due_at = now + timedelta(hours=EFFECT_DELAY_HOURS)
    write_audit(
        db,
        user,
        "action_ledger:complete",
        "fact_action",
        action.action_no,
        {"result": action.result, "effectDueAt": _iso(action.effect_due_at)},
        ip=ip,
        commit=False,
    )
    db.commit()
    db.refresh(action)
    return action


def fill_effect(
    db: Session, user: User, action_id: int, label: str = "", note: str = "", ip: str = ""
) -> FactAction:
    """效果回填：完成满 24h 才允许打标签（退款类 72h 待产品确认）。"""
    action = _get(db, action_id)
    if action.status != STATUS_COMPLETED:
        raise ActionError(
            f"动作当前状态为「{STATUS_LABELS.get(action.status, action.status)}」，只有已完成动作才能回填效果",
            409,
        )
    now = _now()
    if action.completed_at is None:
        raise ActionError("动作缺少完成时间，无法判定效果观察窗口", 409)
    ready_at = action.completed_at + timedelta(hours=EFFECT_DELAY_HOURS)
    if now < ready_at:
        raise ActionError(
            f"效果观察窗口未满 {EFFECT_DELAY_HOURS} 小时，最早可回填时间 {_iso(ready_at)}",
            409,
        )

    label_code = _clean(label)
    if label_code not in EFFECT_LABELS:
        reverse = {text: code for code, text in EFFECT_LABELS.items()}
        label_code = reverse.get(label_code, "")
    if not label_code:
        raise ActionError(f"效果标签只支持：{'/'.join(EFFECT_LABELS.values())}")

    action.effect_label = label_code
    action.effect_note = _clean(note)[:200]
    action.effect_at = now
    write_audit(
        db,
        user,
        "action_ledger:effect",
        "fact_action",
        action.action_no,
        {"effectLabel": label_code, "effectNote": action.effect_note},
        ip=ip,
        commit=False,
    )
    db.commit()
    db.refresh(action)
    return action


def list_actions(
    db: Session,
    user: User,
    status: str = "",
    advertiser_id: str = "",
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    """动作台账列表：批量调控页「动作台账」tab 的数据接口。"""
    status = _clean(status)
    if status and status not in STATUS_LABELS:
        raise ActionError(f"状态只支持：{'/'.join(STATUS_LABELS)}")

    conditions = []
    if status:
        conditions.append(FactAction.status == status)
    if advertiser_id:
        conditions.append(FactAction.advertiser_id == advertiser_id)
    keyword = _clean(keyword)
    if keyword:
        like = f"%{keyword}%"
        conditions.append(
            or_(
                FactAction.target_object.like(like),
                FactAction.action_type.like(like),
                FactAction.owner_name.like(like),
                FactAction.action_no.like(like),
            )
        )

    query = select(FactAction)
    if user.data_scope != DataScope.ALL:
        from app.services.scope_service import get_visible_advertiser_ids

        visible = get_visible_advertiser_ids(db, user)
        # 未绑定账户的动作（如承接类话术任务）不按账户过滤掉
        conditions.append(
            or_(FactAction.advertiser_id.in_(visible or [""]), FactAction.advertiser_id == "")
        )
    if conditions:
        query = query.where(*conditions)

    total = db.scalar(
        select(func.count()).select_from(query.order_by(None).subquery())
    ) or 0
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 200)
    rows = db.scalars(
        query.order_by(FactAction.created_at.desc(), FactAction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    counts = {key: 0 for key in STATUS_LABELS}
    for value, amount in db.execute(
        select(FactAction.status, func.count()).group_by(FactAction.status)
    ).all():
        if value in counts:
            counts[value] = int(amount)

    return {
        "total": int(total),
        "page": page,
        "pageSize": page_size,
        "counts": counts,
        "items": [serialize(item, user) for item in rows],
        # 选项字典随列表下发，前端不硬编码枚举
        "statusOptions": [
            {"value": key, "label": label} for key, label in STATUS_LABELS.items()
        ],
        "rejectReasons": [
            {"value": key, "label": label} for key, label in REJECT_REASONS.items()
        ],
        "effectLabels": [
            {"value": key, "label": label} for key, label in EFFECT_LABELS.items()
        ],
        "effectDelayHours": EFFECT_DELAY_HOURS,
    }
