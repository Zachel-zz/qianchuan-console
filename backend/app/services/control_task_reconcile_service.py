"""调控任务后台对账：平台 control_task/list 与本地快照逐条比对。

设计约束：
- 与「调控中任务」前台缓存共用同一个 5 分钟节奏（300s），不另建一套缓存；
- 对账只读平台，不写平台；写操作仍由 control_task_edit_service 在前台执行；
- 差异写本地快照 + audit_logs（action=control_task.reconcile），并失效该账户任务/素材缓存；
- 撞限流时沿用 datasource.limiter 的冷却逻辑，不在这里硬刷。
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource import limiter
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.models.ops import AuditLog, ControlTaskMaterialSnapshot
from app.services import live_board_service, material_board_service

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL_SECONDS = 300
SNAPSHOT_RETAIN_DAYS = 14
MARKETING_GOAL = "LIVE_PROM_GOODS"
# 开播后延迟对账：等状态稳定，避免刚开播就抢上游；单场只触发一次
ON_LIVE_DELAY_SECONDS = 90

_lock = threading.Lock()
_started = False
_on_live_lock = threading.Lock()
_on_live_last: dict[str, str] = {}
_on_live_state: dict = {"lastAt": None, "lastAdvertiserId": "", "lastResult": {}}
_state: dict = {"lastRunAt": None, "lastResult": {}, "lastError": ""}


def _parse(value: str) -> datetime | None:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _end_time(create_time: str, duration_hours: float | None, long_term: bool) -> str:
    if long_term:
        return "长期有效"
    start = _parse(create_time)
    if start is None or not duration_hours:
        return ""
    return (start + timedelta(hours=float(duration_hours))).strftime("%Y-%m-%d %H:%M:%S")


def _view(raw: dict) -> dict:
    """把平台原始任务归一成对账字段；与前台展示字段保持同名。"""
    scene = str(raw.get("scene") or "")
    long_term = scene == "MATERIAL_ADD_BUDGET" and raw.get("smartBidType") == "SMART_BID_CUSTOM"
    create_time = str(raw.get("createTime") or "")
    duration = None if long_term else raw.get("durationHours")
    materials = sorted({str(item) for item in (raw.get("materialIds") or []) if str(item)})
    return {
        "status": str(raw.get("status") or ""),
        "budget": None if raw.get("budget") is None else round(float(raw.get("budget")), 2),
        "durationHours": None if duration is None else round(float(duration), 1),
        "startTime": create_time,
        "endTime": _end_time(create_time, duration, long_term),
        "materials": materials,
        "name": str(raw.get("name") or ""),
        "scene": scene,
        "createTime": create_time,
        "smartBidType": str(raw.get("smartBidType") or ""),
        "bid": raw.get("bid"),
        "roi2Goal": raw.get("roi2Goal"),
    }


def _row_view(row: ControlTaskMaterialSnapshot) -> dict:
    try:
        materials = sorted({str(item) for item in json.loads(row.current_material_ids or "[]")})
    except (TypeError, ValueError):
        materials = []
    return {
        "status": row.task_status or "",
        "budget": row.budget,
        "durationHours": row.duration_hours,
        "startTime": row.start_time or row.create_time or "",
        "endTime": row.end_time or "",
        "smartBidType": row.smart_bid_type or "",
        "bid": row.bid,
        "roi2Goal": row.roi2_goal,
        "materials": materials,
        "name": row.task_name or "",
        "scene": row.scene or "",
        "createTime": row.create_time or "",
    }


_STATUS_LABELS = {
    "PROCESSING": "调控中",
    "DISABLE": "已暂停",
    "FROZEN": "已结束",
    "DELETED": "已删除",
    "GONE": "已结束（平台列表消失）",
}

_FIELD_LABELS = {
    "status": "状态",
    "budget": "预算",
    "durationHours": "时长(小时)",
    "startTime": "开始时间",
    "endTime": "结束时间",
    "materials": "关联素材",
}


def _display(field: str, value) -> str:
    if value is None or value == "":
        return "—"
    if field == "status":
        return _STATUS_LABELS.get(str(value), str(value))
    if field == "materials":
        return f"{len(value)} 个"
    if field == "budget":
        return f"¥{value}"
    return str(value)


def _diff(old: dict, new: dict) -> list[dict]:
    changes: list[dict] = []
    for field in ("status", "budget", "durationHours", "startTime", "endTime", "materials"):
        before, after = old.get(field), new.get(field)
        if before == after:
            continue
        changes.append(
            {
                "field": field,
                "label": _FIELD_LABELS[field],
                "old": before,
                "new": after,
                "oldText": _display(field, before),
                "newText": _display(field, after),
            }
        )
    return changes


def _summary(changes: list[dict]) -> str:
    text = "；".join(
        f"{item['label']} {item['oldText']} → {item['newText']}" for item in changes
    )
    return f"外部变更：{text}"[:400]


def _audit(db: Session, advertiser_id: str, ad_id: str, task: dict, changes: list[dict], source: str) -> None:
    db.add(
        AuditLog(
            username="system" if source == "平台对账" else "local",
            action="control_task.reconcile",
            resource_type="control_task",
            resource_id=str(task.get("taskId") or ""),
            result="success",
            detail_json=json.dumps(
                {
                    "advertiserId": str(advertiser_id),
                    "adId": str(ad_id),
                    "taskId": str(task.get("taskId") or ""),
                    "taskName": task.get("name") or "",
                    "source": source,
                    "discoveredAt": utcnow().isoformat(timespec="seconds"),
                    "changes": changes,
                },
                ensure_ascii=False,
            ),
        )
    )


def _apply_row(row: ControlTaskMaterialSnapshot, view: dict, ad_id: str, pending: str = "") -> None:
    now = utcnow()
    row.plan_id = str(ad_id)
    row.task_name = view.get("name") or ""
    row.scene = view.get("scene") or ""
    row.budget = view.get("budget")
    row.duration_hours = view.get("durationHours")
    row.create_time = view.get("createTime") or ""
    row.start_time = view.get("startTime") or ""
    row.end_time = view.get("endTime") or ""
    row.smart_bid_type = view.get("smartBidType") or ""
    row.bid = view.get("bid")
    row.roi2_goal = view.get("roi2Goal")
    row.task_status = view.get("status") or ""
    row.current_material_ids = json.dumps(view.get("materials") or [], ensure_ascii=False)
    row.seen_at = now
    row.reconciled_at = now
    if pending:
        row.pending_change = pending
        row.pending_at = now


def record_local_change(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    before: dict,
    after: dict,
    source: str = "本地操作",
) -> list[dict]:
    """本地写操作成功后：更新快照、清外部变更标记、记一条变更日志。"""
    task_id = str(after.get("taskId") or before.get("taskId") or "")
    if not task_id:
        return []
    old_view = _view(before)
    new_view = _view(after)
    changes = _diff(old_view, new_view)
    row = db.scalars(
        select(ControlTaskMaterialSnapshot).where(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
            ControlTaskMaterialSnapshot.plan_id == str(ad_id),
            ControlTaskMaterialSnapshot.task_id == task_id,
        )
    ).first()
    if row is None:
        row = ControlTaskMaterialSnapshot(
            advertiser_id=str(advertiser_id),
            plan_id=str(ad_id),
            task_id=task_id,
            material_ids="[]",
        )
        db.add(row)
    _apply_row(row, new_view, ad_id)
    row.last_source = "local"
    row.pending_change = ""
    row.pending_at = None
    # 素材并集保留历史，供现有「素材已移除」判定继续使用
    try:
        seen = {str(item) for item in json.loads(row.material_ids or "[]")}
    except (TypeError, ValueError):
        seen = set()
    row.material_ids = json.dumps(sorted(seen | set(new_view["materials"])), ensure_ascii=False)
    if changes:
        _audit(db, advertiser_id, ad_id, {"taskId": task_id, "name": new_view["name"]}, changes, source)
    db.commit()
    return changes


def _close_pool_if_resumed(row: ControlTaskMaterialSnapshot, view: dict) -> None:
    """平台已恢复为调控中：从可恢复池移出，避免两处面板状态不一致。"""
    if row.pool_state == "paused" and view.get("status") == "PROCESSING":
        row.pool_state = "restored_elsewhere"
        row.pending_change = ""
        row.pending_at = None


def reconcile_account(db: Session, advertiser_id: str) -> dict:
    """对单个账户做一次全量比对（在投 + 近 7 天，含暂停/结束）。"""
    advertiser_id = str(advertiser_id)
    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
    ).first()
    plan_id = str(getattr(account, "delivery_plan_id", "") or "")
    if not account or not plan_id:
        return {"advertiserId": advertiser_id, "skipped": "缺少直播计划"}

    source = get_metrics_source(db)
    if not hasattr(source, "fetch_control_tasks"):
        return {"advertiserId": advertiser_id, "skipped": "数据源不支持"}

    result = source.fetch_control_tasks(
        advertiser_id,
        plan_id,
        MARKETING_GOAL,
        include_inactive=True,
        include_disabled=False,
    )
    status = result.get("status")
    if status not in (SourceStatus.OK, SourceStatus.EMPTY):
        return {"advertiserId": advertiser_id, "error": result.get("message") or "平台无响应"}

    live = {
        str(item.get("taskId")): item
        for item in (result.get("data") or {}).get("items") or []
        if item.get("taskId")
    }
    # 分页/场景失败时列表不完整，绝不能把缺失项误判成「任务消失」
    partial = bool((result.get("data") or {}).get("partial"))
    since = utcnow() - timedelta(days=SNAPSHOT_RETAIN_DAYS)
    rows = db.scalars(
        select(ControlTaskMaterialSnapshot).where(
            ControlTaskMaterialSnapshot.advertiser_id == advertiser_id,
            ControlTaskMaterialSnapshot.seen_at >= since,
        )
    ).all()
    existing = {str(row.task_id): row for row in rows}

    changed_tasks = 0
    change_logs: list[dict] = []
    for task_id, raw in live.items():
        new_view = _view(raw)
        row = existing.get(task_id)
        if row is None:
            row = ControlTaskMaterialSnapshot(
                advertiser_id=advertiser_id,
                plan_id=plan_id,
                task_id=task_id,
                material_ids="[]",
            )
            db.add(row)
            _apply_row(row, new_view, plan_id)
            row.last_source = "platform"
            _close_pool_if_resumed(row, new_view)
            continue
        old_view = _row_view(row)
        # 老快照只有素材/状态两列：last_source 为空、无 create_time，或 current_material_ids 尚未回填。
        # 这些行首次对账只补齐字段，不当作外部变更，避免把历史存量误报成「素材 0 → N」。
        legacy = (not (row.last_source or "") and not (row.create_time or "")) or (
            not (row.current_material_ids or "") and (row.material_ids or "[]") not in ("", "[]")
        )
        if legacy:
            _apply_row(row, new_view, plan_id)
            row.last_source = "platform"
            _close_pool_if_resumed(row, new_view)
            continue
        changes = _diff(old_view, new_view)
        # 已暂停/已结束任务的平台素材清单可能被裁剪，只以状态为准，避免误报「素材被移除」
        if new_view["status"] != "PROCESSING":
            changes = [item for item in changes if item["field"] != "materials"]
        _apply_row(row, new_view, plan_id, pending=_summary(changes) if changes else "")
        _close_pool_if_resumed(row, new_view)
        row.last_source = "platform"
        try:
            seen = {str(item) for item in json.loads(row.material_ids or "[]")}
        except (TypeError, ValueError):
            seen = set()
        row.material_ids = json.dumps(sorted(seen | set(new_view["materials"])), ensure_ascii=False)
        if changes:
            changed_tasks += 1
            _audit(db, advertiser_id, plan_id, raw, changes, "平台对账")
            change_logs.append({"taskId": task_id, "changes": changes})

    # 平台列表里消失：近 7 天创建或仍在调控中的任务，视为外部结束
    cutoff = utcnow() - timedelta(days=7)
    for task_id, row in (existing.items() if live and not partial else []):
        if task_id in live or row.task_status in ("GONE", "DELETED", "FROZEN"):
            continue
        created = _parse(row.create_time or "")
        if row.task_status != "PROCESSING" and (created is None or created < cutoff):
            continue
        view = _row_view(row)
        new_view = {**view, "status": "GONE"}
        changes = _diff(view, new_view)
        _apply_row(row, new_view, row.plan_id, pending="外部变更：任务已从平台调控列表消失，视为结束")
        row.last_source = "platform"
        changed_tasks += 1
        _audit(
            db,
            advertiser_id,
            row.plan_id,
            {"taskId": task_id, "name": row.task_name},
            changes,
            "平台对账",
        )
        change_logs.append({"taskId": task_id, "changes": changes})

    db.commit()
    if changed_tasks:
        live_board_service.invalidate_task_cache(advertiser_id)
        material_board_service.invalidate_day_cache(advertiser_id)
    return {
        "advertiserId": advertiser_id,
        "planId": plan_id,
        "tasks": len(live),
        "changed": changed_tasks,
        "changes": change_logs,
    }


def _run_on_live_reconcile(advertiser_id: str, session_key: str) -> None:
    db = SessionLocal()
    try:
        result = reconcile_account(db, advertiser_id)
        _on_live_state.update(
            {
                "lastAt": utcnow().isoformat(timespec="seconds"),
                "lastAdvertiserId": advertiser_id,
                "lastSessionKey": session_key,
                "lastResult": result,
            }
        )
        logger.info("开播触发对账：账户 %s 场次 %s 结果 %s", advertiser_id, session_key, result)
    except Exception as exc:  # noqa: BLE001
        logger.warning("开播触发对账失败：账户 %s %s（由 5 分钟周期对账兜底）", advertiser_id, exc)
        _on_live_state.update(
            {
                "lastAt": utcnow().isoformat(timespec="seconds"),
                "lastAdvertiserId": advertiser_id,
                "lastError": str(exc),
            }
        )
    finally:
        db.close()
        # 对账已更新快照；主动失效面板缓存，让两处下一次读取都拿新状态
        live_board_service.invalidate_task_cache(advertiser_id)
        material_board_service.invalidate_day_cache(advertiser_id)


def schedule_on_live_reconcile(advertiser_id: str, session_key: str) -> bool:
    """开播后延迟对账，同一场直播只排一次；返回是否新排入。"""
    advertiser_id = str(advertiser_id)
    session_key = str(session_key or "")
    with _on_live_lock:
        if _on_live_last.get(advertiser_id) == session_key:
            return False
        _on_live_last[advertiser_id] = session_key
    timer = threading.Timer(
        ON_LIVE_DELAY_SECONDS, _run_on_live_reconcile, args=(advertiser_id, session_key)
    )
    timer.daemon = True
    timer.start()
    return True


def _run_once() -> dict:
    db = SessionLocal()
    try:
        accounts = db.scalars(
            select(Advertiser).where(Advertiser.delivery_plan_id != "")
        ).all()
        results = [reconcile_account(db, account.advertiser_id) for account in accounts]
        summary = {
            "accounts": len(results),
            "changed": sum(int(item.get("changed") or 0) for item in results),
            "errors": [item for item in results if item.get("error")],
            "at": utcnow().isoformat(timespec="seconds"),
        }
        _state.update({"lastRunAt": summary["at"], "lastResult": summary, "lastError": ""})
        return summary
    finally:
        db.close()


def snapshot() -> dict:
    return {
        **_state,
        "intervalSeconds": RECONCILE_INTERVAL_SECONDS,
        "ttlSeconds": RECONCILE_INTERVAL_SECONDS,
        "onLiveDelaySeconds": ON_LIVE_DELAY_SECONDS,
        "onLive": _on_live_state,
    }


def _run_one(advertiser_id: str) -> dict:
    db = SessionLocal()
    try:
        return reconcile_account(db, advertiser_id)
    finally:
        db.close()


def _loop() -> None:
    # 对账是后台链路：走后台通道，避免与前台面板同时抢 control_task/list
    limiter.mark_background()
    interval = max(180, int(getattr(settings, "qc_control_task_reconcile_seconds", 300) or 300))
    time.sleep(30)
    while True:
        try:
            db = SessionLocal()
            try:
                accounts = [
                    row.advertiser_id
                    for row in db.scalars(
                        select(Advertiser).where(Advertiser.delivery_plan_id != "")
                    ).all()
                ]
            finally:
                db.close()
            # 轮询式对账：账户之间拉开间隔，避免同一秒连发 3 次触发 control_task 45s 冷却，
            # 一轮总耗时约等于缓存 TTL，既保证 5 分钟内覆盖全部账户，也不和前台写操作抢接口。
            gap = max(10, interval // max(len(accounts), 1))
            for advertiser_id in accounts:
                try:
                    with _lock:
                        result = _run_one(advertiser_id)
                    _state.update(
                        {
                            "lastRunAt": utcnow().isoformat(timespec="seconds"),
                            "lastResult": result,
                            "lastError": "",
                        }
                    )
                    logger.info("调控任务对账完成：%s", result)
                except Exception as exc:  # 单账户失败不阻塞其余账户
                    _state["lastError"] = str(exc)
                    logger.exception("调控任务对账失败：%s", advertiser_id)
                time.sleep(gap)
        except Exception as exc:
            _state["lastError"] = str(exc)
            logger.exception("调控任务对账调度失败")
            time.sleep(interval)


def start() -> dict:
    global _started
    if not getattr(settings, "qc_control_task_reconcile_enabled", True):
        return {"started": False, "reason": "QC_CONTROL_TASK_RECONCILE_ENABLED=false"}
    if _started:
        return {"started": False, "reason": "already running"}
    threading.Thread(target=_loop, name="control-task-reconcile", daemon=True).start()
    _started = True
    return {"started": True}
