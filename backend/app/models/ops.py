"""批量操作作业、作业明细、审计日志。"""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utcnow
from app.db.base import Base


class BatchJob(Base):
    __tablename__ = "batch_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_no: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    # 前端提交幂等键：同一次「提交」重试复用它，后端直接回原有批次，不会再建第二条任务
    request_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    operator_id: Mapped[int] = mapped_column(Integer, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), default="")
    advertiser_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    action_type: Mapped[str] = mapped_column(String(16), nullable=False)  # budget|bid|status
    action_value: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    # pending|running|success|partial|failed|aborted|rolled_back
    total: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    rollback_count: Mapped[int] = mapped_column(Integer, default=0)
    abort_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_rollback: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    items: Mapped[list["BatchJobItem"]] = relationship(
        back_populates="job", lazy="selectin", cascade="all, delete-orphan"
    )


class BatchJobItem(Base):
    __tablename__ = "batch_job_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("batch_jobs.id", ondelete="CASCADE"), index=True)
    plan_pk: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    plan_name: Mapped[str] = mapped_column(String(160), default="")
    field: Mapped[str] = mapped_column(String(16), default="")
    old_value: Mapped[str] = mapped_column(String(64), default="")
    new_value: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    # pending|success|failed|skipped|aborted|rolled_back
    message: Mapped[str] = mapped_column(String(255), default="")
    # 真实调控任务执行信息：调用的接口、完整参数、返回任务ID、耗时
    api_path: Mapped[str] = mapped_column(String(160), default="")
    params_json: Mapped[str] = mapped_column(Text, default="")
    result_id: Mapped[str] = mapped_column(String(32), default="")
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    job: Mapped[BatchJob] = relationship(back_populates="items")


class AuditLog(Base):
    """不可变更的操作审计：谁、何时、对哪些对象、原值、新值、执行结果。"""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(64), default="", index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), default="")
    resource_id: Mapped[str] = mapped_column(String(64), default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    result: Mapped[str] = mapped_column(String(16), default="success")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class FactAction(Base):
    """动作台账（P1-8）：把「建议 → 采纳/驳回 → 完成 → 效果回填」落成一条可追踪记录。

    五要素（R3.4）在创建时全部必填，缺一不可：
    target_object（对象）/ action_type（动作类型）/ owner_name（责任人）/
    due_at（截止时间）/ stop_condition（停止条件）。

    状态机：pending（待处理）→ completed（完成）→ 效果标签；pending → rejected（已驳回）。
    驳回与完成是终态操作，只有创建人本人或管理员可执行（权限模型待产品确认）。
    """

    __tablename__ = "fact_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 台账可读编号，例如 ACT-20261219-0001，前端展示与审计引用都用它
    action_no: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    advertiser_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    # ---- 五要素 ----
    target_object: Mapped[str] = mapped_column(String(200), default="")
    action_type: Mapped[str] = mapped_column(String(32), default="")
    owner_name: Mapped[str] = mapped_column(String(64), default="")
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stop_condition: Mapped[str] = mapped_column(String(500), default="")
    # 建议级别 L1~L4，默认 L3（决策级）
    level: Mapped[str] = mapped_column(String(8), default="L3")
    # 来源结论（M2 归因结论 ID / 生命周期卡 ID），可为空
    source_conclusion_id: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    # pending | rejected | completed
    result: Mapped[str] = mapped_column(String(500), default="")
    reject_reason: Mapped[str] = mapped_column(String(32), default="")
    reject_note: Mapped[str] = mapped_column(String(200), default="")
    rejected_by: Mapped[str] = mapped_column(String(64), default="")
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 效果回填：完成满 24h 才能打标签（退款类 72h 待产品确认，本期只挡 24h）
    effect_label: Mapped[str] = mapped_column(String(16), default="")
    effect_note: Mapped[str] = mapped_column(String(200), default="")
    effect_due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    effect_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by_name: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    completed_by: Mapped[str] = mapped_column(String(64), default="")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ControlTaskMaterialSnapshot(Base):
    """调控任务素材清单快照：用于判定素材是否已被移出任务。

    平台 control_task/list 只返回任务当前挂的素材，素材本身没有「在任务内/已移除」
    状态字段，只能在每次拉取时把清单落库，和历史快照比对。
    """

    __tablename__ = "control_task_material_snapshots"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "plan_id", "task_id", name="uq_task_material_snapshot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    task_id: Mapped[str] = mapped_column(String(32), nullable=False)
    material_ids: Mapped[str] = mapped_column(Text, default="[]")
    task_status: Mapped[str] = mapped_column(String(24), default="")
    seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    # 后台对账快照：与平台 control_task/list 逐字段比对（状态/预算/时长/起止/素材）
    task_name: Mapped[str] = mapped_column(String(200), default="")
    scene: Mapped[str] = mapped_column(String(32), default="")
    budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    create_time: Mapped[str] = mapped_column(String(32), default="")
    start_time: Mapped[str] = mapped_column(String(32), default="")
    end_time: Mapped[str] = mapped_column(String(32), default="")
    # 当前素材清单（与 material_ids 的累计并集分开）：用于识别素材增减且只告警一次
    current_material_ids: Mapped[str] = mapped_column(Text, default="[]")
    # 未确认的外部变更摘要：页面轻量标记，本地操作/人工确认后清空
    pending_change: Mapped[str] = mapped_column(Text, default="")
    pending_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_source: Mapped[str] = mapped_column(String(16), default="")
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 可恢复任务池：只有本系统手动暂停才置 paused，恢复/删除后置相应状态并移出列表。
    # 纯读本地，不再为列表逐条回源；动作时再实时校验平台状态。
    pool_state: Mapped[str] = mapped_column(String(16), default="", index=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    paused_by: Mapped[str] = mapped_column(String(64), default="")
    # 暂停时的计划画面素材 ID，用于本地判定是否画面追投，避免列表回源
    screen_material_id: Mapped[str] = mapped_column(String(32), default="")
    # 暂停时的任务参数快照（恢复前无需回源即可展示）
    smart_bid_type: Mapped[str] = mapped_column(String(24), default="")
    bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    roi2_goal: Mapped[float | None] = mapped_column(Float, nullable=True)
