"""批量操作：预览 → 二次确认 → 执行 → 审计 → 回滚 / 中止。

保护策略（全部在服务端强制执行，前端只负责展示）：
- 单次条数上限 MAX_BATCH_SIZE
- 单账户每小时调用上限 ACCOUNT_HOURLY_CALL_LIMIT
- 同一条计划冷却时间 PLAN_COOLDOWN_SECONDS
- 失败可回滚、支持整批中止
"""
import json
import random
import string
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.db.session import SessionLocal
from app.executor.qianchuan import get_plan_executor
from app.services import product_control_service
from app.models.advertising import AdPlan, Advertiser
from app.models.metrics import ApiCallQuota
from app.models.ops import BatchJob, BatchJobItem
from app.models.rbac import User
from app.services.audit_service import write_audit
from app.services.task_name import is_duplicate_name_error

ACTION_FIELDS = {"budget": "budget", "bid": "bid", "status": "status", "roi_goal": "roi_goal"}
ACTION_LABELS = {
    "budget": "改预算",
    "bid": "改出价",
    "status": "开关计划",
    "roi_goal": "改ROI目标",
    "boost": "调控任务",
}
STATUS_VALUES = {"enable", "disable"}


class BatchError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _window_start(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def get_quota_used(db: Session, advertiser_id: str) -> int:
    row = db.scalars(
        select(ApiCallQuota).where(
            ApiCallQuota.advertiser_id == advertiser_id,
            ApiCallQuota.window_start == _window_start(datetime.now()),
        )
    ).first()
    return row.call_count if row else 0


def reserve_quota(db: Session, advertiser_id: str, count: int) -> int:
    window = _window_start(datetime.now())
    row = db.scalars(
        select(ApiCallQuota).where(
            ApiCallQuota.advertiser_id == advertiser_id, ApiCallQuota.window_start == window
        )
    ).first()
    if row is None:
        row = ApiCallQuota(advertiser_id=advertiser_id, window_start=window, call_count=count)
        db.add(row)
    else:
        row.call_count += count
    db.commit()
    return row.call_count


def _normalize_value(action: str, value) -> tuple[bool, object, str]:
    if action == "budget":
        try:
            numeric = round(float(value), 2)
        except (TypeError, ValueError):
            return False, value, "预算必须是数字"
        if numeric < 100 or numeric > 1_000_000:
            return False, value, "预算需在 100 ~ 1,000,000 之间"
        return True, numeric, ""
    if action == "bid":
        try:
            numeric = round(float(value), 2)
        except (TypeError, ValueError):
            return False, value, "出价必须是数字"
        if numeric < 0.1 or numeric > 1000:
            return False, value, "出价需在 0.1 ~ 1000 之间"
        return True, numeric, ""
    if action == "roi_goal":
        try:
            numeric = round(float(value), 2)
        except (TypeError, ValueError):
            return False, value, "ROI目标必须是数字"
        if numeric < 0.01 or numeric > 100:
            return False, value, "ROI目标需在 0.01 ~ 100 之间"
        return True, numeric, ""
    if action == "status":
        text = str(value)
        if text not in STATUS_VALUES:
            return False, value, "状态只能是 enable / disable"
        return True, text, ""
    return False, value, "不支持的批量操作类型"


def _format(value) -> str:
    return f"{value:.2f}" if isinstance(value, float) else str(value)


def build_preview(db: Session, advertiser_id: str, plan_ids: list[str], action: str, value) -> dict:
    if action not in ACTION_FIELDS:
        raise BatchError("不支持的批量操作类型")
    if not plan_ids:
        raise BatchError("请至少选择一条计划")
    unique_ids = list(dict.fromkeys(plan_ids))
    if len(unique_ids) > settings.max_batch_size:
        raise BatchError(f"单次最多 {settings.max_batch_size} 条，请分批操作")

    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
    ).first()
    if account is None:
        raise BatchError("账户不存在", 404)
    if account.auth_status != "authorized":
        raise BatchError("该账户无权限，不能执行批量操作", 403)

    value_ok, normalized, value_error = _normalize_value(action, value)
    plans = db.scalars(
        select(AdPlan).where(AdPlan.advertiser_id == advertiser_id, AdPlan.plan_id.in_(unique_ids))
    ).all()
    plan_map = {plan.plan_id: plan for plan in plans}
    field = ACTION_FIELDS[action]
    missing_ids = [plan_id for plan_id in unique_ids if plan_id not in plan_map]
    # 写操作前强刷平台最新商品计划，不复用 60s 读缓存；刷新失败直接阻断，
    # 避免拿本地旧预算/旧状态做变更预览。
    live_product_plans: dict[str, dict] = {}
    live_refresh_error = ""
    if missing_ids or any(plan.promotion_scope == "product" for plan in plans):
        try:
            result = get_metrics_source(db).fetch_product_plans(
                advertiser_id, refresh=True
            )
            if result.get("status") == SourceStatus.OK:
                live_product_plans = {
                    str(item.get("planId")): item
                    for item in (result.get("data") or {}).get("plans") or []
                }
            else:
                live_refresh_error = str(result.get("message") or "平台计划列表取数失败")
        except Exception as exc:  # noqa: BLE001 - 刷新失败必须阻断，不能静默用旧值
            live_refresh_error = f"平台计划列表取数失败：{exc}"

    # 平台商品计划不在本地 ad_plans 时补一行缓存，否则预览/执行无法挂到计划主键
    if not live_refresh_error and missing_ids:
        for plan_id in missing_ids:
            source = product_control_service.plan_source(db, advertiser_id, plan_id)
            live = live_product_plans.get(plan_id)
            if source in product_control_service.SELF_SOURCES or source == (
                product_control_service.FULL_SHOP_SOURCE
            ) or live:
                product_control_service.ensure_plan_cache(
                    db, advertiser_id, plan_id, live, source
                )
        plans = db.scalars(
            select(AdPlan).where(
                AdPlan.advertiser_id == advertiser_id, AdPlan.plan_id.in_(unique_ids)
            )
        ).all()
        plan_map = {plan.plan_id: plan for plan in plans}

    now = datetime.now()
    used = get_quota_used(db, advertiser_id)
    remaining = max(settings.account_hourly_call_limit - used, 0)
    valid_so_far = 0

    items = []
    for plan_id in unique_ids:
        plan = plan_map.get(plan_id)
        if plan is None:
            source = product_control_service.plan_source(db, advertiser_id, plan_id)
            if source == product_control_service.FULL_SHOP_SOURCE:
                reason = "全店托管计划仅支持只读查看，不提供调控入口"
            elif source not in product_control_service.SELF_SOURCES:
                reason = "无法确认该计划属于商品自选，暂不允许调控"
            else:
                reason = "计划不存在或不属于该账户"
            items.append(
                {
                    "planPk": 0,
                    "planId": plan_id,
                    "planName": "(计划不存在)",
                    "field": field,
                    "oldValue": "",
                    "newValue": _format(normalized),
                    "status": "blocked",
                    "reason": reason,
                }
            )
            continue
        old_value = getattr(plan, field)
        refresh_reason = ""
        plan_source = ""
        if plan.promotion_scope == "product":
            plan_source = product_control_service.plan_source(
                db, advertiser_id, plan.plan_id
            )
            if plan_source == product_control_service.FULL_SHOP_SOURCE:
                refresh_reason = "全店托管计划仅支持只读查看，不提供调控入口"
            elif plan_source not in product_control_service.SELF_SOURCES:
                refresh_reason = "无法确认该计划属于商品自选，暂不允许调控"
            elif live_refresh_error:
                refresh_reason = live_refresh_error
            else:
                live = live_product_plans.get(plan.plan_id)
                if live is None:
                    refresh_reason = "平台当前商品计划列表中未找到该计划，可能已删除或未在投"
                elif field == "budget":
                    old_value = live.get("budget")
                elif field == "roi_goal":
                    old_value = live.get("roiGoal")
                elif field == "status":
                    old_value = "enable" if live.get("inDelivery") else "disable"
        item = {
            "planPk": plan.id,
            "planId": plan.plan_id,
            "planName": plan.name,
            "field": field,
            "oldValue": _format(old_value),
            "newValue": _format(normalized),
            "status": "valid",
            "reason": "",
        }
        if refresh_reason:
            item.update(status="blocked", reason=refresh_reason)
        elif not value_ok:
            item.update(status="blocked", reason=value_error)
        elif plan.promotion_scope == "product":
            source = product_control_service.plan_source(
                db, advertiser_id, plan.plan_id
            )
            if source == product_control_service.FULL_SHOP_SOURCE:
                item.update(
                    status="blocked",
                    reason="全店托管计划仅支持只读查看，不提供调控入口",
                )
            elif source not in product_control_service.SELF_SOURCES:
                item.update(
                    status="blocked",
                    reason="无法确认该计划属于商品自选，暂不允许调控",
                )
            elif old_value == normalized:
                item.update(status="skipped", reason="原值与新值相同，无需改动")
            elif plan.updated_at and now - plan.updated_at < timedelta(
                seconds=settings.plan_cooldown_seconds
            ):
                wait = settings.plan_cooldown_seconds - int((now - plan.updated_at).total_seconds())
                item.update(status="blocked", reason=f"计划冷却中，还需等待 {max(wait, 1)} 秒")
            elif valid_so_far >= remaining:
                item.update(status="blocked", reason="超出单账户每小时调用上限")
            else:
                already = db.scalars(
                    select(BatchJobItem.id).join(BatchJob).where(
                        BatchJob.advertiser_id == advertiser_id,
                        BatchJobItem.plan_pk == plan.id,
                        BatchJobItem.status == "pending",
                    )
                ).first()
                if already:
                    item.update(status="blocked", reason="该计划有尚未完成的批次，请先确认结果")
                else:
                    valid_so_far += 1
        elif old_value == normalized:
            item.update(status="skipped", reason="原值与新值相同，无需改动")
        elif plan.updated_at and now - plan.updated_at < timedelta(
            seconds=settings.plan_cooldown_seconds
        ):
            wait = settings.plan_cooldown_seconds - int((now - plan.updated_at).total_seconds())
            item.update(status="blocked", reason=f"计划冷却中，还需等待 {max(wait, 1)} 秒")
        elif valid_so_far >= remaining:
            item.update(status="blocked", reason="超出单账户每小时调用上限")
        else:
            already = db.scalars(
                select(BatchJobItem.id).join(BatchJob).where(
                    BatchJob.advertiser_id == advertiser_id,
                    BatchJobItem.plan_pk == plan.id,
                    BatchJobItem.status == "pending",
                )
            ).first()
            if already:
                item.update(status="blocked", reason="该计划有尚未完成的批次，请先确认结果")
            else:
                valid_so_far += 1
        items.append(item)

    return {
        "advertiserId": advertiser_id,
        "advertiserName": account.name,
        "actionType": action,
        "actionLabel": ACTION_LABELS[action],
        "value": _format(normalized),
        "planCount": len(unique_ids),
        "validCount": sum(1 for item in items if item["status"] == "valid"),
        "blockedCount": sum(1 for item in items if item["status"] == "blocked"),
        "skippedCount": sum(1 for item in items if item["status"] == "skipped"),
        "items": items,
        "limits": {
            "maxBatchSize": settings.max_batch_size,
            "cooldownSeconds": settings.plan_cooldown_seconds,
            "hourlyLimit": settings.account_hourly_call_limit,
            "hourlyUsed": used,
            "hourlyRemaining": remaining,
        },
        "executor": settings.executor,
    }


def _job_no() -> str:
    suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"BJ{datetime.now().strftime('%Y%m%d%H%M%S')}{suffix}"


def create_job(
    db: Session,
    user: User,
    advertiser_id: str,
    plan_ids: list[str],
    action: str,
    value,
    auto_rollback: bool,
    ip: str = "",
) -> BatchJob:
    preview = build_preview(db, advertiser_id, plan_ids, action, value)
    if preview["validCount"] == 0:
        raise BatchError("没有可执行的计划，请查看预览中的阻断原因")

    job = BatchJob(
        job_no=_job_no(),
        operator_id=user.id,
        operator_name=user.name,
        advertiser_id=advertiser_id,
        action_type=action,
        action_value=preview["value"],
        status="pending",
        total=preview["planCount"],
        auto_rollback=auto_rollback,
    )
    db.add(job)
    db.flush()
    for item in preview["items"]:
        db.add(
            BatchJobItem(
                job_id=job.id,
                plan_pk=item["planPk"],
                plan_id=item["planId"],
                plan_name=item["planName"],
                field=item["field"],
                old_value=item["oldValue"],
                new_value=item["newValue"],
                status="pending" if item["status"] == "valid" else "skipped",
                message=item["reason"],
            )
        )
    job.skipped_count = preview["blockedCount"] + preview["skippedCount"]
    reserve_quota(db, advertiser_id, preview["validCount"])
    db.commit()

    write_audit(
        db,
        user,
        action="batch.execute",
        resource_type="batch_job",
        resource_id=job.job_no,
        detail={
            "advertiserId": advertiser_id,
            "actionType": action,
            "value": preview["value"],
            "planIds": plan_ids,
            "validCount": preview["validCount"],
            "blockedCount": preview["blockedCount"],
            "autoRollback": auto_rollback,
        },
        ip=ip,
    )
    return job


_UNKNOWN_OUTCOME_HINTS = (
    "网络异常",
    "超时",
    "timed out",
    "timeout",
    "429",
    "限流",
    "remote end closed",
)


def _outcome_unknown(message: str) -> bool:
    """写接口超时/断连时平台可能已经建单，不能直接当失败处理。"""
    text = (message or "").lower()
    return any(hint.lower() in text for hint in _UNKNOWN_OUTCOME_HINTS)


def _resolve_created_task(source, advertiser_id: str, plan_id: str, params: dict) -> str:
    """create 接口成功时不返回任务 ID，回查调控任务列表按名称+预算找到刚创建的任务。"""
    name = params.get("name") or ""
    budget = params.get("budget")
    for goal in ("LIVE_PROM_GOODS", "VIDEO_PROM_GOODS"):
        try:
            result = source.fetch_control_tasks(advertiser_id, plan_id, goal)
        except Exception:  # noqa: BLE001 - 回查失败不影响已创建结果
            continue
        if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
            continue
        for task in (result.get("data") or {}).get("items") or []:
            if not task.get("active") or name != (task.get("name") or ""):
                continue
            if budget is None or task.get("budget") is None:
                continue
            if abs(float(task["budget"]) - float(budget)) > 0.01:
                continue
            return str(task.get("taskId") or "")
    return ""


def run_job(job_id: int) -> None:
    """后台执行：逐条调用执行器，随时响应中止标记。"""
    db = SessionLocal()
    try:
        job = db.get(BatchJob, job_id)
        if job is None:
            return
        job.status = "running"
        db.commit()

        executor = get_plan_executor()
        succeeded: list[BatchJobItem] = []
        failed = 0

        for item in job.items:
            db.refresh(job)
            if job.abort_requested:
                if item.status == "pending":
                    item.status = "aborted"
                    item.message = "整批已中止"
                    db.commit()
                continue
            if item.status != "pending":
                continue

            if item.field == "boost":
                # 真实开关打开后走千川 control_task/create；单条失败不中断整批
                started = time.monotonic()
                params: dict = {}
                if settings.boost_real_execute:
                    try:
                        params = json.loads(item.params_json or "{}")
                        source = get_metrics_source(db)
                        result = source.create_control_task(params)
                    except Exception as exc:  # noqa: BLE001 - 逐条回传原因
                        result = {"status": "error", "message": str(exc)}
                    item.duration_ms = int((time.monotonic() - started) * 1000)
                    if result.get("status") == SourceStatus.OK:
                        item.status = "success"
                        item.result_id = str((result.get("data") or {}).get("taskId") or "")
                        if not item.result_id:
                            # create 应答 data 为空，按名称+预算回查列表拿真实任务 ID
                            item.result_id = _resolve_created_task(
                                source, str(job.advertiser_id), item.plan_id, params
                            )
                        item.message = (
                            f"已创建调控任务 {item.result_id}"
                            if item.result_id
                            else "已创建调控任务（接口未返回任务ID，请在调控任务列表回查）"
                        )
                        # 新建任务后立即失效「调控中任务」5 分钟缓存，
                        # 否则切回切片/点刷新仍会拿到建任务前的旧快照。
                        # 延迟 import 避免 services 包内循环依赖。
                        from app.services import live_board_service

                        live_board_service.invalidate_task_cache(str(job.advertiser_id))
                        succeeded.append(item)
                    else:
                        message = str(result.get("message") or "千川写接口返回失败")
                        # 适配层已把业务拒绝归一化成「平台拒绝，原因待确认」，
                        # 幂等判定（同名/结果未知）必须看平台原文，否则会漏判
                        raw_message = str(result.get("platformMessage") or message)
                        duplicate = is_duplicate_name_error(result.get("code"), raw_message)
                        resolved = ""
                        if _outcome_unknown(raw_message) or duplicate:
                            # 超时/网络异常或同名冲突时平台可能已建单：按任务名回查确认，
                            # 避免「已创建却报失败」，用户重试再建出第二条任务
                            for _ in range(2):
                                resolved = _resolve_created_task(
                                    source, str(job.advertiser_id), item.plan_id, params
                                )
                                if resolved:
                                    break
                                time.sleep(1)
                        if duplicate and not resolved:
                            # 同名说明平台已有该任务（多为上一次提交已成功、仅应答丢失）。
                            # 保留原名作为幂等键，不回滚改名重试，避免再建出第二条任务。
                            message = f"{message}；同名任务已存在，请稍后在调控任务列表核对，勿重复提交"
                        if resolved:
                            item.status = "success"
                            item.result_id = resolved
                            item.message = (
                                f"已创建调控任务 {resolved}（提交应答异常，按任务名回查确认）"
                            )
                            from app.services import live_board_service

                            live_board_service.invalidate_task_cache(str(job.advertiser_id))
                            succeeded.append(item)
                        else:
                            item.status = "failed"
                            item.message = message[:255]
                            failed += 1
                elif settings.executor == "mock":
                    item.status = "success"
                    item.message = "已创建调控任务（模拟执行，未调用千川写接口）"
                    item.duration_ms = int((time.monotonic() - started) * 1000)
                    succeeded.append(item)
                else:
                    item.status = "failed"
                    item.message = "真实执行开关未开启（BOOST_REAL_EXECUTE=false）"
                    failed += 1
                item.executed_at = utcnow()
                db.commit()
                continue

            plan = db.get(AdPlan, item.plan_pk)
            if plan is None:
                item.status = "failed"
                item.message = "计划已不存在"
                failed += 1
                db.commit()
                continue

            value = item.new_value
            if item.field in ("budget", "bid", "roi_goal"):
                value = float(value)

            try:
                result = executor.apply(db, plan, item.field, value)
            except Exception as exc:  # 执行器异常不终止整批
                item.status = "failed"
                item.message = str(exc)[:255]
                item.executed_at = utcnow()
                failed += 1
                db.commit()
                continue

            if result.success:
                item.status = "success"
                item.old_value = result.old_value
                item.executed_at = utcnow()
                succeeded.append(item)
            else:
                item.status = "failed"
                item.message = result.message[:255]
                item.executed_at = utcnow()
                failed += 1
            db.commit()

        job = db.get(BatchJob, job_id)
        job.success_count = sum(1 for item in job.items if item.status == "success")
        job.failed_count = sum(1 for item in job.items if item.status == "failed")
        job.skipped_count = sum(
            1 for item in job.items if item.status in ("skipped", "aborted")
        )

        if job.abort_requested:
            job.status = "aborted"
        elif failed and job.auto_rollback and succeeded:
            _rollback_items(db, job, succeeded)
            job.status = "rolled_back"
        elif failed:
            job.status = "partial"
        else:
            job.status = "success"
        job.finished_at = utcnow()
        db.commit()
    finally:
        db.close()


def _rollback_items(db: Session, job: BatchJob, items: list[BatchJobItem]) -> int:
    executor = get_plan_executor()
    count = 0
    for item in items:
        if item.field == "boost":
            if settings.boost_real_execute and item.result_id:
                try:
                    source = get_metrics_source(db)
                    result = source.update_control_tasks_status(
                        str(job.advertiser_id), [item.result_id], "DISABLE"
                    )
                except Exception as exc:  # noqa: BLE001
                    result = {"status": "error", "message": str(exc)}
                if result.get("status") == SourceStatus.OK:
                    item.status = "rolled_back"
                    item.message = f"已结束调控任务 {item.result_id}"
                    count += 1
                else:
                    item.message = f"回滚失败: {result.get('message') or '未知错误'}"[:255]
            else:
                item.status = "rolled_back"
                item.message = "已撤回调控任务（模拟）"
                count += 1
            db.commit()
            continue
        plan = db.get(AdPlan, item.plan_pk)
        if plan is None:
            continue
        try:
            executor.revert(db, plan, item.field, item.old_value)
            item.status = "rolled_back"
            item.message = "已回滚到原值"
            count += 1
        except Exception as exc:
            item.message = f"回滚失败: {exc}"[:255]
        db.commit()
    job.rollback_count = count
    return count


def request_abort(db: Session, job_no: str, user: User, ip: str = "") -> BatchJob:
    job = db.scalars(select(BatchJob).where(BatchJob.job_no == job_no)).first()
    if job is None:
        raise BatchError("批次不存在", 404)
    if job.status not in ("pending", "running"):
        raise BatchError("该批次已结束，无法中止")
    job.abort_requested = True
    db.commit()
    write_audit(
        db,
        user,
        action="batch.abort",
        resource_type="batch_job",
        resource_id=job.job_no,
        detail={"jobNo": job.job_no},
        ip=ip,
    )
    return job


def rollback_job(db: Session, job_no: str, user: User, ip: str = "") -> BatchJob:
    job = db.scalars(select(BatchJob).where(BatchJob.job_no == job_no)).first()
    if job is None:
        raise BatchError("批次不存在", 404)
    if job.status not in ("success", "partial"):
        raise BatchError("仅成功/部分成功的批次可以回滚")
    targets = [item for item in job.items if item.status == "success"]
    if not targets:
        raise BatchError("没有需要回滚的记录")
    count = _rollback_items(db, job, targets)
    job.status = "rolled_back"
    job.finished_at = utcnow()
    reserve_quota(db, job.advertiser_id, count)
    db.commit()
    write_audit(
        db,
        user,
        action="batch.rollback",
        resource_type="batch_job",
        resource_id=job.job_no,
        detail={"jobNo": job.job_no, "rollbackCount": count},
        ip=ip,
    )
    return job


def serialize_job(job: BatchJob, with_items: bool = True) -> dict:
    payload = {
        "jobNo": job.job_no,
        "operatorName": job.operator_name,
        "advertiserId": job.advertiser_id,
        "actionType": job.action_type,
        "actionLabel": ACTION_LABELS.get(job.action_type, job.action_type),
        "actionValue": job.action_value,
        "status": job.status,
        "total": job.total,
        "successCount": job.success_count,
        "failedCount": job.failed_count,
        "skippedCount": job.skipped_count,
        "rollbackCount": job.rollback_count,
        "abortRequested": job.abort_requested,
        "autoRollback": job.auto_rollback,
        "createdAt": job.created_at.isoformat() if job.created_at else None,
        "finishedAt": job.finished_at.isoformat() if job.finished_at else None,
    }
    if with_items:
        payload["items"] = [
            {
                "planPk": item.plan_pk,
                "planId": item.plan_id,
                "planName": item.plan_name,
                "field": item.field,
                "oldValue": item.old_value,
                "newValue": item.new_value,
                "status": item.status,
                "message": item.message,
                "apiPath": item.api_path,
                "paramsJson": item.params_json,
                "resultId": item.result_id,
                "durationMs": item.duration_ms,
                "executedAt": item.executed_at.isoformat() if item.executed_at else None,
            }
            for item in job.items
        ]
    return payload


def get_job(db: Session, job_no: str) -> BatchJob | None:
    return db.scalars(select(BatchJob).where(BatchJob.job_no == job_no)).first()


def list_jobs(db: Session, advertiser_ids: list[str], page: int = 1, page_size: int = 20) -> dict:
    total = db.scalar(
        select(func.count(BatchJob.id)).where(BatchJob.advertiser_id.in_(advertiser_ids))
    )
    jobs = db.scalars(
        select(BatchJob)
        .where(BatchJob.advertiser_id.in_(advertiser_ids))
        .order_by(BatchJob.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": int(total or 0),
        "page": page,
        "pageSize": page_size,
        "items": [serialize_job(job, with_items=False) for job in jobs],
    }
