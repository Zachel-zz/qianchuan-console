"""直播全域「一键调速」：一键起量 / 一键控量。

平台能力与限制（2026-11-23 实测，详见 n_state_probe / k_boost_* 探针）：
- 起量：`control_task/create` 传 scene=SMART_BOOST，探索目标只接受
  「直播间购买」`AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY`；状态可回读
  （`control_task/list` scene=SMART_BOOST，task_status=PROCESSING 即调控中）。
- 控量：`control_task/smart_control/create` 只有预算一个入参，时长由平台固定
  0.5 小时；暂停用 `smart_control/status/update` opt_type=DISABLE。
- **控量没有可用的只读接口**：`smart_control/list|get|detail` 实测全部 404，
  `control_task/list` 传 scene=SMART_CONTROL 直接报 40000。因此客户在千川后台
  发起的控量本系统读不到，只能记录 / 感知「本系统发起」的控量。
- **暂停不依赖本地记录**：`smart_control/status/update` 只需 advertiser_id + ad_id，
  平台没有「只有自己发起的控量才能暂停」的限制，所以暂停一律直连平台，
  本地记录只作为按钮状态与倒计时的辅助。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.datasource.qianchuan import SMART_BOOST_EXTERNAL_ACTION
from app.models.live import LiveSpeedControl
from app.models.rbac import User
from app.schemas import (
    LiveSpeedBoostRequest,
    LiveSpeedControlRequest,
    LiveSpeedStopRequest,
)
from app.services import live_plan_edit_service
from app.services.audit_service import write_audit
from app.services.scope_service import get_visible_advertiser_ids
from app.services.task_name import build_task_name

KIND_BOOST = "boost"
KIND_CONTROL = "control"
KIND_LABELS = {KIND_BOOST: "一键起量", KIND_CONTROL: "一键控量"}

# 一键起量：预算 100~计划日预算（平台允许 100）；时长 0.5~24 小时、0.5 步进
BOOST_MIN_BUDGET = 100.0
BOOST_MIN_DURATION = 0.5
BOOST_MAX_DURATION = 24.0
BOOST_DURATION_STEP = 0.5
# 一键控量：时长锁死 0.5 小时，平台不接收 duration
CONTROL_DURATION_HOURS = 0.5
# 控量状态说明（前端直接展示，避免两处口径不一致）
CONTROL_BUDGET_HINT = "控量时间内全域主计划最多可消耗的预算"
PLATFORM_READ_NOTE = (
    "平台未提供一键控量的状态查询接口（control_task/smart_control/list|get 均 404，"
    "control_task/list 传 SMART_CONTROL 报 40000）：本系统只能记录并展示自己发起的控量；"
    "客户在千川后台发起的控量这里读不到状态，但可以直接暂停——暂停接口只需要账户与计划 ID，"
    "平台不限控量发起方。"
)
# 平台侧的幂等拒绝：计划当前确实没有可暂停的控量任务
NO_PAUSABLE_CONTROL_HINT = "可暂停的控量"


class LiveSpeedError(Exception):
    """可直接展示给用户的校验 / 平台错误。"""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        platform_code: int | None = None,
        platform_message: str = "",
        control_marked: bool = False,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.platform_code = platform_code
        self.platform_message = platform_message
        self.control_marked = control_marked

    def to_detail(self) -> dict:
        return {
            "message": self.message,
            "platformCode": self.platform_code,
            "platformMessage": self.platform_message,
            "controlMarked": self.control_marked,
        }


def _ensure_visible(db: Session, user: User, advertiser_id: str) -> None:
    if advertiser_id not in get_visible_advertiser_ids(db, user):
        raise LiveSpeedError("无权操作该账户", 403)


def _amount(value: float, label: str) -> float:
    try:
        decimal = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise LiveSpeedError(f"{label}不是有效数值") from exc
    if not decimal.is_finite() or decimal <= 0:
        raise LiveSpeedError(f"{label}必须为大于 0 的数值")
    if decimal.as_tuple().exponent < -2:
        raise LiveSpeedError(f"{label}最多支持两位小数")
    return float(decimal)


def _resolve_plan(db: Session, advertiser_id: str, plan_id: str) -> dict:
    plans, _ = live_plan_edit_service.load_plans(db, advertiser_id)
    if not plans:
        raise LiveSpeedError("当前账户没有直播全域计划", 404)
    if not plan_id:
        return next((item for item in plans if item.get("status") == "DELIVERY_OK"), plans[0])
    plan = next((item for item in plans if str(item.get("planId")) == str(plan_id)), None)
    if plan is None:
        raise LiveSpeedError("计划 ID 与账户当前直播计划不一致，请刷新后重试", 404)
    return plan


def _platform_boost(db: Session, advertiser_id: str, plan_id: str) -> dict | None:
    """平台侧调控中的一键起量任务（唯一可读状态）。"""
    source = get_metrics_source(db)
    result = source.fetch_control_tasks(
        advertiser_id, plan_id, "LIVE_PROM_GOODS", "SMART_BOOST", include_inactive=False
    )
    if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
        raise LiveSpeedError(
            result.get("message") or "一键起量状态查询失败",
            502,
            platform_code=result.get("code"),
        )
    items = (result.get("data") or {}).get("items") or []
    return next((item for item in items if item.get("active")), None)


def _local_row(db: Session, advertiser_id: str, plan_id: str, kind: str) -> LiveSpeedControl | None:
    """本系统发起的、仍在进行中的起量 / 控量记录；超时的控量自动置为 expired。"""
    stmt = (
        select(LiveSpeedControl)
        .where(
            LiveSpeedControl.advertiser_id == str(advertiser_id),
            LiveSpeedControl.plan_id == str(plan_id),
            LiveSpeedControl.kind == kind,
            LiveSpeedControl.status == "running",
        )
        .order_by(LiveSpeedControl.id.desc())
    )
    row = db.execute(stmt).scalars().first()
    if row is None:
        return None
    if row.expires_at and row.expires_at <= utcnow():
        row.status = "expired"
        db.commit()
        return None
    return row


def _running_boost(db: Session, advertiser_id: str, plan_id: str) -> dict | None:
    task = _platform_boost(db, advertiser_id, plan_id)
    if task:
        return {
            "running": True,
            "taskId": task.get("taskId") or "",
            "name": task.get("name") or "",
            "status": task.get("status") or "",
            "statusLabel": task.get("statusLabel") or "",
            "budget": task.get("budget"),
            "durationHours": task.get("durationHours"),
            "createTime": task.get("createTime") or "",
            "source": "platform",
        }
    # 平台任务列表有 1~2 秒传播延迟：刚由本系统发起的起量用本地记录兜底 2 分钟，
    # 避免「刚建完却还能再点一次」；超过窗口仍查不到则视为已结束。
    row = _local_row(db, advertiser_id, plan_id, KIND_BOOST)
    if row is not None:
        age = (utcnow() - row.started_at).total_seconds()
        if age <= 120:
            return {
                "running": True,
                "taskId": row.task_id,
                "name": "",
                "status": "PROCESSING",
                "statusLabel": "调控中（本地记账，平台列表延迟）",
                "budget": row.budget,
                "durationHours": row.duration_hours,
                "createTime": _iso(row.started_at),
                "source": "local",
            }
        row.status = "stopped"
        db.commit()
    return {"running": False, "source": "platform"}


def _running_control(db: Session, advertiser_id: str, plan_id: str) -> dict | None:
    row = _local_row(db, advertiser_id, plan_id, KIND_CONTROL)
    if row is None:
        return {"running": False, "source": "local"}
    remaining = 0
    if row.expires_at:
        remaining = max(int((row.expires_at - utcnow()).total_seconds()), 0)
    return {
        "running": True,
        "recordId": row.id,
        "budget": row.budget,
        "durationHours": row.duration_hours,
        "startedAt": _iso(row.started_at),
        "expiresAt": _iso(row.expires_at),
        "remainingSeconds": remaining,
        "source": "local",
    }


def _iso(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else ""


def _mark_control(
    db: Session,
    user: User,
    advertiser_id: str,
    plan_id: str,
    plan_name: str = "",
    budget: float = 0.0,
    source: str = "manual",
) -> LiveSpeedControl:
    """本地标记「正在控量」，起 0.5 小时倒计时（平台无控量查询接口）。"""
    now = utcnow()
    row = LiveSpeedControl(
        advertiser_id=str(advertiser_id),
        plan_id=str(plan_id),
        plan_name=plan_name,
        kind=KIND_CONTROL,
        status="running",
        budget=budget,
        duration_hours=CONTROL_DURATION_HOURS,
        external_action="",
        task_id="",
        source=source,
        created_by=user.username,
        started_at=now,
        expires_at=now + timedelta(hours=CONTROL_DURATION_HOURS),
        created_at=now,
    )
    db.add(row)
    db.commit()
    return row


def get_state(db: Session, user: User, advertiser_id: str, plan_id: str = "") -> dict:
    _ensure_visible(db, user, advertiser_id)
    plan = _resolve_plan(db, advertiser_id, plan_id)
    resolved_plan_id = str(plan.get("planId") or plan_id)
    boost = _running_boost(db, advertiser_id, resolved_plan_id)
    control = _running_control(db, advertiser_id, resolved_plan_id)
    return {
        "advertiserId": str(advertiser_id),
        "planId": resolved_plan_id,
        "planName": plan.get("name") or "",
        "planBudget": plan.get("budget"),
        "planStatus": plan.get("status") or "",
        "boost": boost,
        "control": control,
        "platformReadable": {"boost": True, "control": False},
        "note": PLATFORM_READ_NOTE,
        "controlBudgetHint": CONTROL_BUDGET_HINT,
    }


def create_boost(db: Session, user: User, req: LiveSpeedBoostRequest, ip: str = "") -> dict:
    _ensure_visible(db, user, req.advertiserId)
    if not req.confirmed:
        raise LiveSpeedError("该操作会在线上计划直接创建一键起量任务，请二次确认后再提交")

    plan = _resolve_plan(db, req.advertiserId, req.planId)
    plan_id = str(plan.get("planId") or req.planId)
    plan_budget = plan.get("budget")
    budget = _amount(req.budget, "起量预算")
    if budget < BOOST_MIN_BUDGET:
        raise LiveSpeedError(
            f"起量预算不能低于 {BOOST_MIN_BUDGET:g} 元（平台允许 100 元起）"
        )
    if plan_budget is not None and float(plan_budget) > 0 and budget >= float(plan_budget):
        raise LiveSpeedError(
            f"一键起量预算须低于直播计划日预算（当前计划日预算 ¥{float(plan_budget):g}）"
        )

    duration = round(float(req.duration), 1)
    if duration < BOOST_MIN_DURATION or duration > BOOST_MAX_DURATION:
        raise LiveSpeedError(
            f"起量时长须在 {BOOST_MIN_DURATION:g}~{BOOST_MAX_DURATION:g} 小时之间"
            f"（当前 {duration:g} 小时）"
        )
    if abs(duration / BOOST_DURATION_STEP - round(duration / BOOST_DURATION_STEP)) > 1e-6:
        raise LiveSpeedError(
            f"起量时长须按 {BOOST_DURATION_STEP:g} 小时步进（当前 {duration:g} 小时）"
        )

    control = _local_row(db, req.advertiserId, plan_id, KIND_CONTROL)
    if control is not None:
        raise LiveSpeedError(
            "系统检测到该计划正在一键控量"
            f"（预算 ¥{control.budget:g}，预计 {_iso(control.expires_at)} 结束），"
            "起量与控量互斥，请先暂停控量再起量。",
            409,
        )
    running = _running_boost(db, req.advertiserId, plan_id)
    if running.get("running"):
        raise LiveSpeedError(
            "系统检测到该计划已有一键起量任务在调控中"
            f"（任务 {running.get('taskId')}，平台状态 {running.get('status')}），不能重复发起。",
            409,
        )

    source = get_metrics_source(db)
    # 平台要求任务名账户内唯一：默认名（预算+时长）会被历史任务占用，
    # 所有起量任务统一追加唯一后缀，重复发起 / 重试也不会报 40000。
    name = build_task_name(req.name or f"一键起量-{budget:g}元-{duration:g}h")
    result = source.create_smart_boost(req.advertiserId, plan_id, name, budget, duration)
    if result.get("status") != SourceStatus.OK:
        code = result.get("code")
        message = result.get("message") or "平台未返回错误信息"
        _write_platform_audit(db, user, req.advertiserId, plan_id, KIND_BOOST, budget, duration, code, message, ip, ok=False)
        raise LiveSpeedError(
            f"一键起量创建失败：{message}",
            502,
            platform_code=code if isinstance(code, int) and code != 0 else None,
            platform_message=str(message),
        )

    task_id = str((result.get("data") or {}).get("taskId") or "")
    now = utcnow()
    row = LiveSpeedControl(
        advertiser_id=str(req.advertiserId),
        plan_id=plan_id,
        plan_name=plan.get("name") or "",
        kind=KIND_BOOST,
        status="running",
        budget=budget,
        duration_hours=duration,
        external_action=SMART_BOOST_EXTERNAL_ACTION,
        task_id=task_id,
        source="local",
        created_by=user.username,
        started_at=now,
        expires_at=now + timedelta(hours=duration),
        created_at=now,
    )
    db.add(row)
    db.commit()
    # 起量任务会出现在「调控中任务」里，清掉 5 分钟任务快照缓存，保证刷新即可看到
    from app.services import live_board_service

    live_board_service.invalidate_task_cache(str(req.advertiserId))
    _write_platform_audit(
        db, user, req.advertiserId, plan_id, KIND_BOOST, budget, duration, 0, "创建成功",
        ip, ok=True, task_id=task_id, request_id=result.get("requestId", ""),
    )
    return {
        "ok": True,
        "advertiserId": str(req.advertiserId),
        "planId": plan_id,
        "kind": KIND_BOOST,
        "taskId": task_id,
        "budget": budget,
        "durationHours": duration,
        "externalAction": SMART_BOOST_EXTERNAL_ACTION,
        "platformCode": 0,
        "platformMessage": "",
        "requestId": result.get("requestId", ""),
        "raw": result.get("data") or {},
    }


def running_boost(db: Session, advertiser_id: str, plan_id: str = "") -> dict:
    """供飞书指令判断「已有起量任务在跑」：平台任务优先，本地记录兜底。"""
    plan = _resolve_plan(db, advertiser_id, plan_id)
    resolved_plan_id = str(plan.get("planId") or plan_id)
    return _running_boost(db, advertiser_id, resolved_plan_id)


def update_boost(
    db: Session,
    user: User,
    req: LiveSpeedBoostRequest,
    ip: str = "",
    running: dict | None = None,
) -> dict:
    """编辑进行中的一键起量任务：只改预算 / 时长，和网站「提交已有任务序列」一致。

    平台接口：control_task/budget/update、control_task/duration/update；
    时长按任务总时长覆盖，不是在当前剩余时间里叠加。
    """
    _ensure_visible(db, user, req.advertiserId)
    if not req.confirmed:
        raise LiveSpeedError("该操作会直接修改线上起量任务，请二次确认后再提交")

    plan = _resolve_plan(db, req.advertiserId, req.planId)
    plan_id = str(plan.get("planId") or req.planId)
    running = running or _running_boost(db, req.advertiserId, plan_id)
    if not running.get("running") or not running.get("taskId"):
        raise LiveSpeedError("该计划当前没有进行中的一键起量任务", 404)
    task_id = str(running["taskId"])
    old_budget = float(running.get("budget") or 0)
    old_duration = float(running.get("durationHours") or 0)

    plan_budget = plan.get("budget")
    budget = _amount(req.budget, "起量预算")
    if budget < BOOST_MIN_BUDGET:
        raise LiveSpeedError(f"起量预算不能低于 {BOOST_MIN_BUDGET:g} 元（平台允许 100 元起）")
    if plan_budget is not None and float(plan_budget) > 0 and budget >= float(plan_budget):
        raise LiveSpeedError(
            f"一键起量预算须低于直播计划日预算（当前计划日预算 ¥{float(plan_budget):g}）"
        )

    duration = round(float(req.duration), 1)
    if duration < BOOST_MIN_DURATION or duration > BOOST_MAX_DURATION:
        raise LiveSpeedError(
            f"起量时长须在 {BOOST_MIN_DURATION:g}~{BOOST_MAX_DURATION:g} 小时之间"
            f"（当前 {duration:g} 小时）"
        )
    if abs(duration / BOOST_DURATION_STEP - round(duration / BOOST_DURATION_STEP)) > 1e-6:
        raise LiveSpeedError(
            f"起量时长须按 {BOOST_DURATION_STEP:g} 小时步进（当前 {duration:g} 小时）"
        )

    source = get_metrics_source(db)
    updated: list[str] = []
    failed: list[str] = []
    if abs(budget - old_budget) > 1e-6:
        result = source.update_control_task_budget(
            req.advertiserId, [{"task_id": int(task_id), "budget": budget}]
        )
        if result.get("status") == SourceStatus.OK:
            updated.append("budget")
        else:
            failed.append(f"预算：{result.get('message') or '平台未返回错误信息'}")
    if abs(duration - old_duration) > 1e-6:
        result = source.update_control_task_duration(
            req.advertiserId, [{"task_id": int(task_id), "duration": duration}]
        )
        if result.get("status") == SourceStatus.OK:
            updated.append("duration")
        else:
            failed.append(f"时长：{result.get('message') or '平台未返回错误信息'}")

    if failed:
        _write_platform_audit(
            db, user, req.advertiserId, plan_id, KIND_BOOST, budget, duration, None,
            "；".join(failed), ip, ok=False, action="update", task_id=task_id,
        )
        raise LiveSpeedError(
            f"更新一键起量任务失败：{'；'.join(failed)}", 502, platform_message="；".join(failed)
        )

    now = utcnow()
    rows = db.execute(
        select(LiveSpeedControl).where(
            LiveSpeedControl.advertiser_id == str(req.advertiserId),
            LiveSpeedControl.plan_id == plan_id,
            LiveSpeedControl.kind == KIND_BOOST,
            LiveSpeedControl.status == "running",
        )
    ).scalars().all()
    for row in rows:
        row.budget = budget
        row.duration_hours = duration
        if row.started_at:
            row.expires_at = row.started_at + timedelta(hours=duration)
    db.commit()
    _write_platform_audit(
        db, user, req.advertiserId, plan_id, KIND_BOOST, budget, duration, 0,
        f"更新成功：预算 {old_budget:g}→{budget:g}，时长 {old_duration:g}→{duration:g}h",
        ip, ok=True, action="update", task_id=task_id,
    )
    return {
        "ok": True,
        "updated": bool(updated),
        "advertiserId": str(req.advertiserId),
        "planId": plan_id,
        "kind": KIND_BOOST,
        "taskId": task_id,
        "budget": budget,
        "durationHours": duration,
        "previousBudget": old_budget,
        "previousDurationHours": old_duration,
        "changed": updated,
        "platformCode": 0,
        "platformMessage": "",
    }


def create_control(db: Session, user: User, req: LiveSpeedControlRequest, ip: str = "") -> dict:
    _ensure_visible(db, user, req.advertiserId)
    if not req.confirmed:
        raise LiveSpeedError("该操作会直接在线上计划创建一键控量任务，请二次确认后再提交")

    plan = _resolve_plan(db, req.advertiserId, req.planId)
    plan_id = str(plan.get("planId") or req.planId)
    plan_budget = plan.get("budget")
    budget = _amount(req.budget, "控量预算")
    if plan_budget is not None and float(plan_budget) > 0 and budget > float(plan_budget):
        raise LiveSpeedError(
            f"{CONTROL_BUDGET_HINT}，不能高于直播计划日预算（当前计划日预算 ¥{float(plan_budget):g}）"
        )

    running = _running_boost(db, req.advertiserId, plan_id)
    if running.get("running"):
        raise LiveSpeedError(
            "系统检测到该计划正在一键起量"
            f"（任务 {running.get('taskId')}，平台状态 {running.get('status')}），"
            "起量与控量互斥，请先结束后再控量。",
            409,
        )
    if _local_row(db, req.advertiserId, plan_id, KIND_CONTROL) is not None:
        raise LiveSpeedError(
            "系统检测到该计划已有一键控量在进行中，不能重复发起。",
            409,
        )

    source = get_metrics_source(db)
    result = source.create_smart_control(req.advertiserId, plan_id, budget)
    if result.get("status") != SourceStatus.OK:
        code = result.get("code")
        message = str(result.get("message") or "平台未返回错误信息")
        _write_platform_audit(
            db, user, req.advertiserId, plan_id, KIND_CONTROL, budget,
            CONTROL_DURATION_HOURS, code, message, ip, ok=False,
        )
        # 被动探测：平台明确回「已有进行中的一键调速任务」时，说明后台已在控量，
        # 本地起 0.5 小时倒计时并把按钮切成「暂停」。仅识别控量语义，起量文案不标记。
        if (
            code == 40000
            and "一键调速" in message
            and _local_row(db, req.advertiserId, plan_id, KIND_CONTROL) is None
        ):
            _mark_control(
                db, user, req.advertiserId, plan_id,
                plan_name=plan.get("name") or "", budget=budget, source="detected",
            )
            raise LiveSpeedError(
                "平台提示该计划已有进行中的一键调速任务，已标记为「正在一键控量」并开始 0.5 小时倒计时。"
                f"平台原文：{message}（code={code}）",
                409,
                platform_code=code,
                platform_message=message,
                control_marked=True,
            )
        raise LiveSpeedError(
            f"一键控量创建失败：{message}",
            502,
            platform_code=code if isinstance(code, int) and code != 0 else None,
            platform_message=message,
        )

    task_id = str((result.get("data") or {}).get("taskId") or (result.get("data") or {}).get("id") or "")
    now = utcnow()
    row = LiveSpeedControl(
        advertiser_id=str(req.advertiserId),
        plan_id=plan_id,
        plan_name=plan.get("name") or "",
        kind=KIND_CONTROL,
        status="running",
        budget=budget,
        duration_hours=CONTROL_DURATION_HOURS,
        external_action="",
        task_id=task_id,
        source="local",
        created_by=user.username,
        started_at=now,
        expires_at=now + timedelta(hours=CONTROL_DURATION_HOURS),
        created_at=now,
    )
    db.add(row)
    db.commit()
    _write_platform_audit(
        db, user, req.advertiserId, plan_id, KIND_CONTROL, budget,
        CONTROL_DURATION_HOURS, 0, "创建成功", ip, ok=True,
        task_id=task_id, request_id=result.get("requestId", ""),
    )
    return {
        "ok": True,
        "advertiserId": str(req.advertiserId),
        "planId": plan_id,
        "kind": KIND_CONTROL,
        "recordId": row.id,
        "taskId": task_id,
        "budget": budget,
        "durationHours": CONTROL_DURATION_HOURS,
        "expiresAt": _iso(row.expires_at),
        "platformCode": 0,
        "platformMessage": "",
        "requestId": result.get("requestId", ""),
        "raw": result.get("data") or {},
    }


def end_boost(db: Session, user: User, req: LiveSpeedStopRequest, ip: str = "") -> dict:
    """结束该计划进行中的一键起量任务（平台 control_task/status/update DISABLE）。"""
    _ensure_visible(db, user, req.advertiserId)
    plan = _resolve_plan(db, req.advertiserId, req.planId)
    plan_id = str(plan.get("planId") or req.planId)
    boost = _running_boost(db, req.advertiserId, plan_id)
    if not boost.get("running") or not boost.get("taskId"):
        raise LiveSpeedError("该计划当前没有进行中的一键起量任务", 404)
    task_id = str(boost["taskId"])

    source = get_metrics_source(db)
    result = source.update_control_tasks_status(req.advertiserId, [task_id], "DISABLE")
    if result.get("status") != SourceStatus.OK:
        code = result.get("code")
        message = str(result.get("message") or "平台未返回错误信息")
        _write_platform_audit(
            db, user, req.advertiserId, plan_id, KIND_BOOST, boost.get("budget") or 0,
            boost.get("durationHours") or 0, code, message, ip, ok=False,
            action="stop", task_id=task_id,
        )
        raise LiveSpeedError(
            f"结束一键起量失败：{message}",
            502,
            platform_code=code if isinstance(code, int) and code != 0 else None,
            platform_message=message,
        )

    now = utcnow()
    rows = db.execute(
        select(LiveSpeedControl).where(
            LiveSpeedControl.advertiser_id == str(req.advertiserId),
            LiveSpeedControl.plan_id == plan_id,
            LiveSpeedControl.kind == KIND_BOOST,
            LiveSpeedControl.status == "running",
        )
    ).scalars().all()
    for row in rows:
        row.status = "stopped"
        row.stopped_at = now
    db.commit()
    # 结束后任务应从「调控中任务」消失，同样清缓存
    from app.services import live_board_service

    live_board_service.invalidate_task_cache(str(req.advertiserId))
    _write_platform_audit(
        db, user, req.advertiserId, plan_id, KIND_BOOST, boost.get("budget") or 0,
        boost.get("durationHours") or 0, 0, "结束成功", ip, ok=True,
        action="stop", task_id=task_id, request_id=result.get("requestId", ""),
    )
    return {
        "ok": True,
        "advertiserId": str(req.advertiserId),
        "planId": plan_id,
        "kind": KIND_BOOST,
        "taskId": task_id,
        "platformCode": 0,
        "platformMessage": "",
        "requestId": result.get("requestId", ""),
        "raw": result.get("data") or {},
    }


def mark_control(db: Session, user: User, req: LiveSpeedControlRequest, ip: str = "") -> dict:
    """手动标记「正在控量」：处理千川后台已发起、本系统没探测到的控量。"""
    _ensure_visible(db, user, req.advertiserId)
    plan = _resolve_plan(db, req.advertiserId, req.planId)
    plan_id = str(plan.get("planId") or req.planId)
    boost = _running_boost(db, req.advertiserId, plan_id)
    if boost.get("running"):
        raise LiveSpeedError(
            "系统检测到该计划正在一键起量，起量与控量互斥，不能标记为控量", 409,
        )
    existing = _local_row(db, req.advertiserId, plan_id, KIND_CONTROL)
    if existing is not None:
        return {
            "ok": True,
            "advertiserId": str(req.advertiserId),
            "planId": plan_id,
            "kind": KIND_CONTROL,
            "recordId": existing.id,
            "alreadyMarked": True,
        }
    row = _mark_control(
        db, user, req.advertiserId, plan_id,
        plan_name=plan.get("name") or "",
        budget=_amount(req.budget, "控量预算") if req.budget else 0.0,
        source="manual",
    )
    _write_platform_audit(
        db, user, req.advertiserId, plan_id, KIND_CONTROL, row.budget,
        CONTROL_DURATION_HOURS, 0, "手动标记正在控量（仅本地记账）", ip, ok=True,
        action="mark",
    )
    return {
        "ok": True,
        "advertiserId": str(req.advertiserId),
        "planId": plan_id,
        "kind": KIND_CONTROL,
        "recordId": row.id,
        "budget": row.budget,
        "durationHours": CONTROL_DURATION_HOURS,
        "expiresAt": _iso(row.expires_at),
        "source": "manual",
    }


def stop_control(db: Session, user: User, req: LiveSpeedStopRequest, ip: str = "") -> dict:
    """暂停该计划的一键控量（平台 smart_control/status/update DISABLE）。

    平台暂停只认 advertiser_id + ad_id，不要求控量任务号，也不限制控量发起方；
    本地记录只用于按钮状态与倒计时，不作为调用平台的前置条件，因此本地没有记录
    （客户在千川后台发起、或本地记录已超时）时依然直接请求平台暂停。
    """
    _ensure_visible(db, user, req.advertiserId)
    plan = _resolve_plan(db, req.advertiserId, req.planId)
    plan_id = str(plan.get("planId") or req.planId)
    row = _local_row(db, req.advertiserId, plan_id, KIND_CONTROL)
    record_id = row.id if row is not None else None

    source = get_metrics_source(db)
    result = source.update_smart_control_status(req.advertiserId, plan_id, "DISABLE")
    if result.get("status") != SourceStatus.OK:
        code = result.get("code")
        message = str(result.get("message") or "平台未返回错误信息")
        no_task = NO_PAUSABLE_CONTROL_HINT in message
        if row is not None:
            row.platform_code = code if isinstance(code, int) else None
            row.platform_message = message[:500]
            if no_task:
                row.status = "stopped"
                row.stopped_at = utcnow()
        db.commit()
        _write_platform_audit(
            db, user, req.advertiserId, plan_id, KIND_CONTROL,
            row.budget if row is not None else 0.0,
            row.duration_hours if row is not None else CONTROL_DURATION_HOURS,
            code, message, ip, ok=False, action="stop",
        )
        if no_task:
            # 平台明确回「没有可暂停的控量」：本来就没在控量，清本地标记并把平台原文回传
            return {
                "ok": True,
                "advertiserId": str(req.advertiserId),
                "planId": plan_id,
                "kind": KIND_CONTROL,
                "recordId": record_id,
                "clearedOnly": True,
                "platformCode": code if isinstance(code, int) and code != 0 else None,
                "platformMessage": message,
            }
        raise LiveSpeedError(
            f"暂停一键控量失败：{message}",
            502,
            platform_code=code if isinstance(code, int) and code != 0 else None,
            platform_message=message,
        )

    if row is not None:
        row.status = "stopped"
        row.stopped_at = utcnow()
        db.commit()
    _write_platform_audit(
        db, user, req.advertiserId, plan_id, KIND_CONTROL,
        row.budget if row is not None else 0.0,
        row.duration_hours if row is not None else CONTROL_DURATION_HOURS,
        0, "暂停成功", ip, ok=True, action="stop",
        request_id=result.get("requestId", ""),
    )
    return {
        "ok": True,
        "advertiserId": str(req.advertiserId),
        "planId": plan_id,
        "kind": KIND_CONTROL,
        "recordId": record_id,
        "platformCode": 0,
        "platformMessage": "",
        "requestId": result.get("requestId", ""),
        "raw": result.get("data") or {},
    }


def _write_platform_audit(
    db: Session,
    user: User,
    advertiser_id: str,
    plan_id: str,
    kind: str,
    budget: float,
    duration: float,
    code,
    message: str,
    ip: str,
    ok: bool,
    action: str = "create",
    task_id: str = "",
    request_id: str = "",
) -> None:
    write_audit(
        db,
        user,
        action=f"live_speed.{action}.{kind}",
        resource_type="live_plan",
        resource_id=str(plan_id),
        detail={
            "advertiserId": str(advertiser_id),
            "planId": str(plan_id),
            "kind": kind,
            "budget": budget,
            "durationHours": duration,
            "taskId": task_id,
            "platformCode": code,
            "platformMessage": message,
            "requestId": request_id,
        },
        result="success" if ok else "failed",
        ip=ip,
    )
