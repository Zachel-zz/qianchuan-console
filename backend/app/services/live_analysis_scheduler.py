"""直播分析场次同步调度（进程内 daemon 线程，单 worker 运行）。

节拍：
- 每天 00:30 跑 A（昨天 + 今天场次发现）、00:40 跑 B（昨天 + 今天场次指标）；
- 白天每 30 分钟刷新一次今日：A 查今日窗口，B 刷今日已结束和在播的全部场次
  （不再只刷 LIVING，也不按 stat_date < today 过滤把今天排除）；
- 首次启动（场次表为空）回补最近 30 天，回补区间含今天。

今天的数据口径：用户已确认千川后台今天有数据，因此同步不按「T+1 只拉昨天」处理。
A（report/live_room/analysis/get）实测对未授权应用返回 40002 无权限，此时今日场次
改由 today_live/room/get（LIVING + FINISH）补充，并用 detail 的实际开播时间落库；
SyncRun 状态记为 permission_denied，既不当普通失败也不当空数据。
今日场次消耗/GMV/ROI 的 report/today_live 接口只做尝试读取，字段缺失或全 0 时明确不可用
（写入进程内缓存，不写 0、不落金额事实表），页面按本地小时快照估算并标注。

失败隔离：逐账户串行，单账户异常只记录原因并继续下一个账户；每条失败都写
sync_runs（source=qianchuan，granularity=room），供页面/运维查。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta

from sqlalchemy import func, select

from app.core.clock import utcnow
from app.datasource import limiter
from app.datasource.auth import resolve_access_token
from app.datasource.base import SourceStatus
from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.models.live_analysis import DimLiveRoomSession
from app.models.metrics import SyncRun
from app.services import live_analysis_service, today_live_service

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
SESSION_SYNC_TIME = (0, 30)
METRIC_SYNC_TIME = (0, 40)
LIVING_REFRESH_SECONDS = 30 * 60
BACKFILL_DAYS = 30

_lock = threading.Lock()
_started = False
_state: dict = {
    "startedAt": None,
    "runs": 0,
    "errors": 0,
    "lastError": "",
    "lastErrorAt": None,
    "lastSessionSyncDate": None,
    "lastMetricSyncDate": None,
    "lastLivingAt": None,
    "lastResult": None,
    "backfilled": False,
}


def _accounts(db) -> list[str]:
    return list(
        db.scalars(
            select(Advertiser.advertiser_id)
            .where(Advertiser.status == "active")
            .order_by(Advertiser.id)
        ).all()
    )


def _record_run(db, advertiser_id: str, stat_date: date, status: str, rows: int, message: str) -> None:
    try:
        db.add(
            SyncRun(
                source="qianchuan",
                granularity="room",
                stat_date=stat_date,
                advertiser_id=advertiser_id,
                status=status[:24],
                row_count=rows,
                message=str(message or "")[:255],
                finished_at=utcnow(),
            )
        )
        db.commit()
    except Exception:  # 运行记录失败不能影响同步主链路
        db.rollback()
        logger.debug("直播分析运行记录写入失败 advertiser_id=%s", advertiser_id, exc_info=True)


def _run_phase(db, advertiser_ids: list[str], start_date: date, end_date: date, phase: str) -> dict:
    """逐账户执行一个阶段；单账户失败不影响其它账户。

    「今天」是明确要求覆盖的范围：回补、每日 00:30/00:40、30 分钟刷新都包含今天。
    A（report/live_room/analysis/get）无权限时今日场次改由 today_live/room/get 补充，
    并把 SyncRun 状态记成 permission_denied（不是 error、也不是空数据）。
    """
    result = {"phase": phase, "accounts": 0, "ok": 0, "errors": [], "permissionDenied": 0}
    token = resolve_access_token(db)
    today = live_analysis_service.bj_now().date()
    for advertiser_id in advertiser_ids:
        result["accounts"] += 1
        try:
            sessions = None
            if phase in ("sessions", "today"):
                sessions = live_analysis_service.sync_sessions(
                    db, advertiser_id, start_date, end_date, token=token
                )
            today_sessions = None
            if phase in ("sessions", "today") and end_date >= today:
                # 今天有数据（用户已确认）：today_live 取 LIVING + FINISH，detail 给实际开播
                today_sessions = today_live_service.sync_today_sessions(
                    db, advertiser_id, end_date, token=token
                )
            if phase == "sessions":
                payload = dict(sessions or {})
                payload["sessions"] = int((sessions or {}).get("sessions") or 0) + int(
                    (today_sessions or {}).get("rooms") or 0
                )
                payload["todaySessions"] = int((today_sessions or {}).get("rooms") or 0)
                if today_sessions:
                    payload["errors"] = list(payload.get("errors") or []) + list(
                        today_sessions.get("errors") or []
                    )
                rows = int(payload.get("sessions") or 0)
            elif phase == "metrics":
                payload = live_analysis_service.sync_metrics(
                    db, advertiser_id, start_date, end_date, token=token
                )
                rows = int(payload.get("ok") or 0)
            else:  # today：A + today_live 场次，再刷今日已结束/在播场次的 B 指标
                metrics = live_analysis_service.sync_metrics(
                    db, advertiser_id, start_date, end_date, token=token
                )
                payload = {
                    "status": (sessions or {}).get("status") or "",
                    "platformCode": (sessions or {}).get("platformCode"),
                    "platformMessage": (sessions or {}).get("platformMessage") or "",
                    "sessions": (sessions or {}).get("sessions") or 0,
                    "todaySessions": (today_sessions or {}).get("rooms") or 0,
                    "errors": list((sessions or {}).get("errors") or [])
                    + list((today_sessions or {}).get("errors") or [])
                    + list(metrics.get("errors") or []),
                }
                rows = int(metrics.get("ok") or 0)
                if today_sessions is not None:
                    # 今日指标：字段缺失或全 0 时明确不可用，不写 0（页面用本地小时快照估算）
                    today_live_service.sync_today_metrics(
                        db, advertiser_id, end_date, token=token
                    )
                if not payload["sessions"] and not payload["todaySessions"]:
                    logger.warning(
                        "直播分析今日未发现场次（advertiser_id=%s range=%s~%s）："
                        "A 与 today_live 都为空/无权限，今日场次发现降级",
                        advertiser_id,
                        start_date,
                        end_date,
                    )
        except Exception as exc:  # noqa: BLE001 - 单账户异常必须隔离
            logger.exception("直播分析同步失败 advertiser_id=%s phase=%s", advertiser_id, phase)
            payload = {"errors": [f"同步异常：{exc}"]}
            rows = 0
        errors = list(payload.get("errors") or [])
        if payload.get("status") == SourceStatus.PERMISSION_DENIED:
            result["permissionDenied"] += 1
            message = str(payload.get("platformMessage") or "；".join(errors))
            if payload.get("todaySessions"):
                message = (
                    f"{message}；今日场次已由 today_live/room/get 补充 "
                    f"{payload['todaySessions']} 场"
                )
            result["errors"].append(f"{advertiser_id}: {message}")
            _record_run(db, advertiser_id, end_date, SourceStatus.PERMISSION_DENIED, rows, message)
        elif errors:
            result["errors"].extend(f"{advertiser_id}: {item}" for item in errors)
            _record_run(db, advertiser_id, end_date, "error", rows, "；".join(errors))
        else:
            result["ok"] += 1
            _record_run(db, advertiser_id, end_date, "ok", rows, "")
    result["errors"] = result["errors"][:20]
    return result


def _needs_backfill(db) -> bool:
    return not db.scalar(select(func.count()).select_from(DimLiveRoomSession))


def _tick() -> None:
    now = live_analysis_service.bj_now()
    today = now.date()
    yesterday = today - timedelta(days=1)
    with SessionLocal() as db:
        accounts = _accounts(db)
        if not accounts:
            return
        if not _state["backfilled"]:
            start = today - timedelta(days=BACKFILL_DAYS)
            if _needs_backfill(db):
                session_result = _run_phase(db, accounts, start, today, "sessions")
                metric_result = _run_phase(db, accounts, start, today, "metrics")
                logger.info(
                    "直播分析首次回补完成 sessionsErrors=%s metricErrors=%s",
                    len(session_result["errors"]),
                    len(metric_result["errors"]),
                )
            _state["backfilled"] = True
        clock = (now.hour, now.minute)
        if clock >= SESSION_SYNC_TIME and _state["lastSessionSyncDate"] != today:
            # 每日调度覆盖「昨天 + 今天」：昨天做最终修正，今天已开播/已结束的场次也要落
            result = _run_phase(db, accounts, yesterday, today, "sessions")
            _state["lastSessionSyncDate"] = today
            _state["lastResult"] = result
            logger.info(
                "直播分析昨日+今日场次同步 accounts=%s ok=%s errors=%s",
                result["accounts"],
                result["ok"],
                len(result["errors"]),
            )
        if clock >= METRIC_SYNC_TIME and _state["lastMetricSyncDate"] != today:
            result = _run_phase(db, accounts, yesterday, today, "metrics")
            _state["lastMetricSyncDate"] = today
            _state["lastResult"] = result
            logger.info(
                "直播分析昨日+今日场次指标 accounts=%s ok=%s errors=%s",
                result["accounts"],
                result["ok"],
                len(result["errors"]),
            )
        last_living = _state["lastLivingAt"]
        if last_living is None or (now - last_living).total_seconds() >= LIVING_REFRESH_SECONDS:
            result = _run_phase(db, accounts, today, today, "today")
            _state["lastLivingAt"] = now
            _state["lastResult"] = result
            if result["errors"]:
                logger.info("直播分析今日刷新 errors=%s", len(result["errors"]))
        _state["runs"] += 1


def _loop() -> None:
    limiter.mark_background()
    while True:
        try:
            _tick()
        except Exception as exc:  # noqa: BLE001 - 调度线程不能因单轮异常退出
            _state["errors"] += 1
            _state["lastError"] = str(exc)
            _state["lastErrorAt"] = utcnow().isoformat(timespec="seconds")
            logger.exception("直播分析调度轮次异常")
        time.sleep(TICK_SECONDS)


def start() -> dict:
    global _started
    with _lock:
        if _started:
            return {"started": True, "alreadyStarted": True}
        _started = True
        _state["startedAt"] = utcnow().isoformat(timespec="seconds")
    threading.Thread(target=_loop, name="live-analysis-sync", daemon=True).start()
    return {"started": True}


def status() -> dict:
    return dict(_state)
