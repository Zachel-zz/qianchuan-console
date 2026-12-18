"""自动停投：与自动追投并列的另一套能力域，按「规则条目」组织而不是写死 if。

当前启用第一条规则 SESSION_LOW_ROI（低 ROI 自动停投）：
- 判定节奏：本场超过起判时长后立刻判第一次，之后每 30 分钟判一次，同一节点只执行一次；
- 命中条件：本场净 ROI ≤ 直播目标 ROI × roiRatio（默认 0.65）；
- 动作按任务是否已产生成交分流：
    无成交 → 结束（DISABLE，不可恢复）
    有成交 → 暂停（PAUSE，可恢复，后续 ENABLE 可再拉起）
- 一条任务停/暂停失败单独记，不整体当成功；
- 本场已处理过的任务在后续节点不重复处理；
- 候选：调控任务池内除控本追投（SMART_BID_CUSTOM）外的全部任务。

新增停投规则 = 在 STOP_RULES 加一条规则定义（含 schema + handler），表结构不用改。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import Advertiser
from app.models.live import LiveAutoStopRun
from app.services import auto_boost_service as ab
from app.services import boost_config_service, live_status_service, material_add_service
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)

RULE_KEY = boost_config_service.STOP_SESSION_LOW_ROI
# 平台一次最多改 10 个调控任务状态
BATCH_SIZE = 10
# 判定节奏固定 30 分钟一个节点（从「超过起判时长」那一刻起算）
JUDGE_INTERVAL_MINUTES = 30
# 动作 → 平台 opt_type：DISABLE=结束（不可恢复），PAUSE=暂停（可用 ENABLE 恢复）
ACTION_OPT_TYPE = {"stop": "DISABLE", "pause": "PAUSE"}
_STATE: dict = {"lastAt": None, "lastResult": None}


def get_config(db: Session, advertiser_id: str = "") -> dict:
    """取某账户的停投规则（账户优先，回落全局/默认）。"""
    return boost_config_service.effective(db, advertiser_id, RULE_KEY)["settings"]


def rows_to_dict(row: LiveAutoStopRun) -> dict:
    def _loads(text: str):
        try:
            value = json.loads(text or "[]")
            return value
        except ValueError:
            return []

    return {
        "id": row.id,
        "advertiserId": row.advertiser_id,
        "scenario": row.scenario,
        "rule": row.rule,
        "planId": row.plan_id,
        "sessionStartAt": row.session_start_at,
        "hourIndex": row.hour_index,
        "sessionHours": row.session_hours,
        "sessionCost": row.session_cost,
        "sessionSettle": row.session_settle,
        "sessionRoi": row.session_roi,
        "targetRoi": row.target_roi,
        "roiRatio": row.roi_ratio,
        "thresholdRoi": row.threshold_roi,
        "status": row.status,
        "reasonCode": row.reason_code,
        "reason": row.reason,
        "taskTotal": row.task_total,
        "stoppedTasks": _loads(row.stopped_tasks),
        "pausedTasks": _loads(row.paused_tasks),
        "taskResults": _loads(row.task_results),
        "realExecute": bool(row.real_execute),
        "createdAt": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
    }


def runs(
    db: Session,
    limit: int | None = None,
    advertiser_id: str | None = None,
    rule: str | None = None,
    status: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """停投流水分页查询：start/end 为库内 UTC naive 的 [start, end) 区间。

    返回 {items, total, page, pageSize}；limit 仅作兼容参数，传了就按它截断。
    """
    conditions = []
    if advertiser_id:
        conditions.append(LiveAutoStopRun.advertiser_id == str(advertiser_id))
    if rule:
        conditions.append(LiveAutoStopRun.rule == rule)
    if status:
        conditions.append(LiveAutoStopRun.status == status)
    if start is not None:
        conditions.append(LiveAutoStopRun.created_at >= start)
    if end is not None:
        conditions.append(LiveAutoStopRun.created_at < end)
    total = int(db.scalar(select(func.count(LiveAutoStopRun.id)).where(*conditions)) or 0)
    size = max(1, min(int(page_size), 200))
    if limit is not None:
        size = min(size, max(1, min(int(limit), 200)))
    rows = db.scalars(
        select(LiveAutoStopRun)
        .where(*conditions)
        .order_by(LiveAutoStopRun.id.desc())
        .offset((max(1, int(page)) - 1) * size)
        .limit(size)
    ).all()
    return {
        "items": [rows_to_dict(row) for row in rows],
        "total": total,
        "page": max(1, int(page)),
        "pageSize": size,
    }


def _claim(
    db: Session, advertiser_id: str, plan_id: str, session_start_at: str, node_index: int
) -> LiveAutoStopRun | None:
    """抢占某个判定节点；唯一键冲突说明该节点已执行过。

    hour_index 列存的是节点序号（第 1 次=刚过起判时长，之后每 30 分钟 +1）。
    """
    run = LiveAutoStopRun(
        advertiser_id=advertiser_id,
        scenario=RULE_KEY,
        rule=RULE_KEY,
        plan_id=plan_id,
        session_start_at=session_start_at,
        hour_index=node_index,
        status="running",
        real_execute=ab._real_execute(),
    )
    db.add(run)
    try:
        db.commit()
        db.refresh(run)
        return run
    except Exception:
        db.rollback()
        existing = db.scalars(
            select(LiveAutoStopRun).where(
                LiveAutoStopRun.advertiser_id == advertiser_id,
                LiveAutoStopRun.plan_id == plan_id,
                LiveAutoStopRun.session_start_at == session_start_at,
                LiveAutoStopRun.rule == RULE_KEY,
                LiveAutoStopRun.hour_index == node_index,
            )
        ).first()
        if existing is not None:
            return None
        raise


def _finish(db: Session, run: LiveAutoStopRun, **fields) -> None:
    for key, value in fields.items():
        setattr(run, key, value)
    db.commit()


def _handled_task_ids(db: Session, advertiser_id: str, plan_id: str, session_start_at: str) -> set[str]:
    """本场已处理过的任务（前面几个判定节点停/暂停过的），后续节点不重复处理。"""
    rows = db.scalars(
        select(LiveAutoStopRun).where(
            LiveAutoStopRun.advertiser_id == advertiser_id,
            LiveAutoStopRun.plan_id == plan_id,
            LiveAutoStopRun.session_start_at == session_start_at,
            LiveAutoStopRun.rule == RULE_KEY,
        )
    ).all()
    handled: set[str] = set()
    for row in rows:
        for key in ("stopped_tasks", "paused_tasks"):
            try:
                items = json.loads(getattr(row, key) or "[]")
            except ValueError:
                items = []
            for item in items:
                if isinstance(item, dict) and item.get("taskId"):
                    handled.add(str(item["taskId"]))
    return handled


def _is_control_cost_task(task: dict) -> bool:
    """控本追投：素材追投场景且 smart_bid_type=SMART_BID_CUSTOM（控成本 / 控ROI）。

    只按平台字段判定，不看任务名。smart_bid_type 缺失时才用 bid / roi2_goal 兜底。
    """
    if task.get("scene") != "MATERIAL_ADD_BUDGET":
        return False
    smart_bid_type = task.get("smartBidType")
    if smart_bid_type:
        return smart_bid_type == "SMART_BID_CUSTOM"
    return task.get("bid") is not None or task.get("roi2Goal") is not None


def _task_has_roi(metrics: dict) -> tuple[bool, dict]:
    """任务是否已产生 ROI（成交）。有净成交或成交订单就算，没有则视为未产生。"""
    settle_count = float(metrics.get("total_order_settle_count_for_roi2_1h_assist") or 0)
    pay_count = float(metrics.get("total_pay_order_count_for_roi2_assist") or 0)
    roi = metrics.get("total_prepay_and_pay_settle_roi2_1h_assist")
    cost = float(metrics.get("stat_cost_for_roi2_assist") or 0)
    return (settle_count > 0 or pay_count > 0), {
        "roi": float(roi) if roi is not None else None,
        "cost": round(cost, 2),
        "settleCount": int(settle_count),
        "payOrderCount": int(pay_count),
    }


def _apply_actions(
    db: Session, source, advertiser_id: str, actions: dict[str, str], task_map: dict[str, dict]
) -> tuple[list[dict], list[dict], list[dict]]:
    """按 stop/pause 分组，10 条一批调用平台接口，逐任务记结果。"""
    results: list[dict] = []
    stopped: list[dict] = []
    paused: list[dict] = []
    for action, opt_type in ACTION_OPT_TYPE.items():
        task_ids = [task_id for task_id, act in actions.items() if act == action]
        for start in range(0, len(task_ids), BATCH_SIZE):
            batch = task_ids[start : start + BATCH_SIZE]
            if not ab._real_execute():
                for task_id in batch:
                    results.append(
                        {
                            "taskId": task_id,
                            "action": action,
                            "optType": opt_type,
                            "ok": False,
                            "message": "真实执行开关关闭（沙盘未调用平台接口）",
                            **_task_evidence(task_map.get(task_id) or {}),
                        }
                    )
                continue
            response = source.update_control_tasks_status(advertiser_id, batch, opt_type)
            ok_batch = response.get("status") == SourceStatus.OK
            data = response.get("data") or {}
            failed_ids = {
                str(item)
                for item in (
                    data.get("fail_task_ids")
                    or data.get("failTaskIds")
                    or data.get("failure_task_ids")
                    or []
                )
            }
            message = "" if ok_batch else str(response.get("message") or "平台返回失败")
            for task_id in batch:
                ok = ok_batch and task_id not in failed_ids
                item = {
                    "taskId": task_id,
                    "action": action,
                    "optType": opt_type,
                    "ok": ok,
                    "message": message if not ok else "",
                    **_task_evidence(task_map.get(task_id) or {}),
                }
                results.append(item)
                if ok:
                    (stopped if action == "stop" else paused).append(
                        {"taskId": task_id, "name": item.get("name") or ""}
                    )
    return results, stopped, paused


def _task_evidence(task: dict) -> dict:
    metrics = task.get("metrics") or {}
    has_roi, detail = _task_has_roi(metrics)
    return {"name": task.get("taskName") or "", "hasRoi": has_roi, **detail}


def _run_target(
    db: Session, target: dict, token: str, source, cfg: dict, summary: dict
) -> dict:
    advertiser_id = str(target.get("advertiserId") or "")
    plan_id = str(target.get("planId") or "")
    out = {
        "advertiserId": advertiser_id,
        "planId": plan_id,
        "rule": RULE_KEY,
        "decision": "skip",
        "reasonCode": "",
        "reason": "",
    }
    session = live_status_service.resolve_session(db, advertiser_id)
    if not session.get("isLive") or not session.get("startAt"):
        out.update(reasonCode="AUTO_STOP_NOT_LIVE", reason="本场未开播，不判定")
        summary["skipped"] += 1
        return out

    minutes = ab._session_minutes(session)
    if minutes is None:
        out.update(reasonCode="AUTO_STOP_SESSION_UNKNOWN", reason="本场起点无法确定，跳过")
        summary["skipped"] += 1
        return out
    hours = round(minutes / 60, 2)
    out["sessionHours"] = hours
    min_hours = float(cfg.get("minSessionHours") or 1)
    if hours < min_hours:
        out.update(
            reasonCode="AUTO_STOP_UNDER_MIN_HOURS",
            reason=f"本场已播 {hours:.2f} 小时，未到起判时长 {min_hours:g} 小时",
        )
        summary["skipped"] += 1
        return out
    # 过了起判时长立刻判第一次（节点 1），之后每满 30 分钟一个节点，节点序号做幂等键
    node_index = int((minutes - min_hours * 60) // JUDGE_INTERVAL_MINUTES) + 1
    out["hourIndex"] = node_index

    run = _claim(db, advertiser_id, plan_id, session["startAt"], node_index)
    if run is None:
        out.update(
            reasonCode="AUTO_STOP_NODE_DONE",
            reason=f"本场第 {node_index} 个判定节点（起判后每 {JUDGE_INTERVAL_MINUTES} 分钟一个）已判定过，不重复执行",
        )
        summary["skipped"] += 1
        return out

    # 目标 ROI：计划级优先，回退账户直播目标；都没有就明确报错，不拿 0 兜底
    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
    ).first()
    target_roi, target_source = (
        ab._roi_target(db, account, plan_id) if account is not None else (None, "")
    )
    if not target_roi:
        out.update(
            reasonCode="AUTO_STOP_NO_TARGET_ROI",
            reason="直播目标 ROI 未配置（计划与账户均为空），无法判定停投",
        )
        summary["skipped"] += 1
        _finish(
            db,
            run,
            status="skipped",
            reason_code="AUTO_STOP_NO_TARGET_ROI",
            reason=out["reason"],
            session_hours=hours,
            roi_ratio=float(cfg.get("roiRatio") or 0.65),
        )
        return out

    session_roi, error = ab._session_roi(advertiser_id, token, session)
    if error:
        out.update(reasonCode="AUTO_STOP_ROI_UNAVAILABLE", reason=error)
        summary["skipped"] += 1
        _finish(
            db,
            run,
            status="skipped",
            reason_code="AUTO_STOP_ROI_UNAVAILABLE",
            reason=error,
            session_hours=hours,
            target_roi=target_roi,
            roi_ratio=float(cfg.get("roiRatio") or 0.65),
        )
        return out

    ratio = float(cfg.get("roiRatio") or 0.65)
    threshold = float(target_roi) * ratio
    roi = session_roi.get("roi")
    formula = (
        f"本场净 ROI {roi} vs 目标 ROI {target_roi:g} × {ratio:g} = {threshold:.4f}"
        f"（目标来源 {target_source}）"
    )
    base = {
        "session_hours": hours,
        "session_cost": session_roi.get("cost"),
        "session_settle": session_roi.get("settleAmount"),
        "session_roi": roi,
        "target_roi": float(target_roi),
        "roi_ratio": ratio,
        "threshold_roi": threshold,
    }

    if roi is None or float(roi) > threshold:
        out.update(
            decision="skip",
            reasonCode="AUTO_STOP_NOT_HIT",
            reason=f"未命中停投阈值：{formula}",
        )
        summary["skipped"] += 1
        _finish(
            db, run, status="not_hit", reason_code="AUTO_STOP_NOT_HIT", reason=out["reason"], **base
        )
        return out

    # 命中：取在投调控任务，按是否已产生成交分流
    tasks_result = source.fetch_control_tasks_with_metrics(
        advertiser_id, plan_id, "LIVE_PROM_GOODS"
    )
    tasks = (tasks_result.get("data") or {}).get("items") or []
    handled = _handled_task_ids(db, advertiser_id, plan_id, session["startAt"])
    task_map = {str(item.get("taskId")): item for item in tasks if item.get("taskId")}
    pending: dict[str, dict] = {}
    excluded_control_cost = 0
    for task_id, item in task_map.items():
        if task_id in handled:
            continue
        # 池内只排除控本追投，其余任务（投放量追投、一键起量）照常参与判定
        if _is_control_cost_task(item):
            excluded_control_cost += 1
            continue
        pending[task_id] = item
    actions: dict[str, str] = {}
    for task_id, item in pending.items():
        has_roi, _ = _task_has_roi(item.get("metrics") or {})
        actions[task_id] = "pause" if has_roi else "stop"

    # 停投前二次确认：拉 ROI/任务期间本场可能已下播或换场，此时不得用上一场数据执行
    latest = live_status_service.resolve_session(db, advertiser_id)
    if (
        not latest.get("isLive")
        or not latest.get("startAt")
        or latest.get("startAt") != session.get("startAt")
    ):
        out.update(
            decision="skip",
            reasonCode="AUTO_STOP_SESSION_ENDED",
            reason="判定过程中本场已下播或切换场次，放弃本次停投",
        )
        summary["skipped"] += 1
        _finish(
            db,
            run,
            status="skipped",
            reason_code="AUTO_STOP_SESSION_ENDED",
            reason=out["reason"],
            **base,
        )
        return out

    results, stopped, paused = _apply_actions(db, source, advertiser_id, actions, task_map)
    failed = [item for item in results if not item.get("ok")]
    ok_count = len(results) - len(failed)
    excluded_note = (
        f"，排除控本追投 {excluded_control_cost} 个" if excluded_control_cost else ""
    )
    reason = (
        f"命中停投阈值（{formula}）：在投任务 {len(task_map)} 个，"
        f"本次处理 {len(actions)} 个（结束 {len([a for a in actions.values() if a == 'stop'])} / "
        f"暂停 {len([a for a in actions.values() if a == 'pause'])}），"
        f"成功 {ok_count}，失败 {len(failed)}"
        + (f"，跳过本场已处理 {len(handled)} 个" if handled else "")
        + excluded_note
    )
    out.update(
        decision="done" if ok_count or not actions else "failed",
        reasonCode=(
            "AUTO_STOP_DONE"
            if not failed and actions
            else (
                "AUTO_STOP_NO_TASKS"
                if not failed and excluded_control_cost and not actions
                else (
                    "AUTO_STOP_ALL_HANDLED"
                    if not failed and task_map and not actions
                    else ("AUTO_STOP_NO_ACTIVE_TASK" if not failed else "AUTO_STOP_PARTIAL_FAILED")
                )
            )
        ),
        reason=reason,
        stoppedTasks=stopped,
        pausedTasks=paused,
        taskResults=results,
    )
    _finish(
        db,
        run,
        status="triggered" if ok_count or not actions else "failed",
        reason_code=out["reasonCode"],
        reason=reason,
        task_total=len(task_map),
        stopped_tasks=json.dumps(stopped, ensure_ascii=False),
        paused_tasks=json.dumps(paused, ensure_ascii=False),
        task_results=json.dumps(results, ensure_ascii=False),
        **base,
    )
    if failed:
        logger.warning(
            "自动停投：账户 %s 计划 %s 有 %s 个任务状态更新失败（明细见 live_auto_stop_runs id=%s）",
            advertiser_id, plan_id, len(failed), run.id,
        )
    summary["triggered"] += 1
    summary["stopped"] += len(stopped)
    summary["paused"] += len(paused)
    return out


def cycle(db: Session) -> dict:
    summary = {
        "enabled": True,
        "realExecute": ab._real_execute(),
        "targets": [],
        "triggered": 0,
        "stopped": 0,
        "paused": 0,
        "skipped": 0,
        "errors": [],
    }
    token = mbs._access_token(db)
    if not token:
        summary["errors"].append("缺少千川 access_token")
        _STATE.update(lastAt=utcnow().isoformat(timespec="seconds"), lastResult=summary)
        return summary
    source = get_metrics_source(db)
    targets = material_add_service.resolve_targets(db)
    for target in targets:
        advertiser_id = str(target.get("advertiserId") or "")
        cfg = get_config(db, advertiser_id)
        if not cfg.get("enabled", True):
            summary["targets"].append(
                {
                    "advertiserId": advertiser_id,
                    "planId": str(target.get("planId") or ""),
                    "decision": "skip",
                    "reasonCode": "SCENARIO_DISABLED",
                    "reason": "该账户停投场景已关闭",
                }
            )
            summary["skipped"] += 1
            continue
        try:
            summary["targets"].append(_run_target(db, target, token, source, cfg, summary))
        except Exception as exc:  # 单计划异常不影响其它计划
            db.rollback()
            logger.exception("自动停投异常：%s", advertiser_id)
            summary["errors"].append(f"{advertiser_id}: {exc}")
    _STATE.update(lastAt=utcnow().isoformat(timespec="seconds"), lastResult=summary)
    logger.info(
        "自动停投：在播计划 %s 个 / 命中 %s / 结束任务 %s / 暂停任务 %s / 跳过 %s",
        len(targets),
        summary["triggered"],
        summary["stopped"],
        summary["paused"],
        summary["skipped"],
    )
    return summary


def state() -> dict:
    return dict(_STATE)


__all__ = ["cycle", "get_config", "runs", "state"]
