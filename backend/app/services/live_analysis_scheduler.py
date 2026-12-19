"""直播分析场次同步调度（进程内 daemon 线程，单 worker 运行）。

节拍（用户口径）：
- 每天 00:30 跑 A（昨日场次发现）；00:40 跑 B（昨日场次指标）——分两步是因为 A 是
  T+1 产出、B 是乘方口径，A 先落场次、B 才能按 room_id 逐场取；
- 白天每 30 分钟刷新一次「今日 LIVING 场次」：先调 A 查今日窗口，再只对 status=LIVING
  的场次刷 B。注意 A 官方口径是 T+1，今日能否返回 LIVING 场次未实测（推断，无接口
  字段支撑）：若 A 今日返回为空，这里只记日志不报错，今日场次要等次日 00:30；
- 首次启动（场次表为空）回补最近 30 天。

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
from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.models.live_analysis import DimLiveRoomSession
from app.models.metrics import SyncRun
from app.services import live_analysis_service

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
    """逐账户执行一个阶段；单账户失败不影响其它账户。"""
    result = {"phase": phase, "accounts": 0, "ok": 0, "errors": []}
    token = resolve_access_token(db)
    for advertiser_id in advertiser_ids:
        result["accounts"] += 1
        try:
            if phase == "sessions":
                payload = live_analysis_service.sync_sessions(
                    db, advertiser_id, start_date, end_date, token=token
                )
                rows = int(payload.get("sessions") or 0)
            elif phase == "metrics":
                payload = live_analysis_service.sync_metrics(
                    db, advertiser_id, start_date, end_date, token=token
                )
                rows = int(payload.get("ok") or 0)
            else:  # living：今日场次发现 + 只刷在播场次指标
                sessions = live_analysis_service.sync_sessions(
                    db, advertiser_id, start_date, end_date, token=token
                )
                payload = live_analysis_service.sync_metrics(
                    db, advertiser_id, start_date, end_date, only_living=True, token=token
                )
                payload["errors"] = list(sessions.get("errors") or []) + list(
                    payload.get("errors") or []
                )
                payload["sessions"] = sessions.get("sessions") or 0
                rows = int(payload.get("ok") or 0)
        except Exception as exc:  # noqa: BLE001 - 单账户异常必须隔离
            logger.exception("直播分析同步失败 advertiser_id=%s phase=%s", advertiser_id, phase)
            payload = {"errors": [f"同步异常：{exc}"]}
            rows = 0
        errors = list(payload.get("errors") or [])
        if errors:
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
                session_result = _run_phase(db, accounts, start, yesterday, "sessions")
                metric_result = _run_phase(db, accounts, start, yesterday, "metrics")
                logger.info(
                    "直播分析首次回补完成 sessionsErrors=%s metricErrors=%s",
                    len(session_result["errors"]),
                    len(metric_result["errors"]),
                )
            _state["backfilled"] = True
        clock = (now.hour, now.minute)
        if clock >= SESSION_SYNC_TIME and _state["lastSessionSyncDate"] != today:
            result = _run_phase(db, accounts, yesterday, yesterday, "sessions")
            _state["lastSessionSyncDate"] = today
            _state["lastResult"] = result
            logger.info(
                "直播分析昨日场次同步 accounts=%s ok=%s errors=%s",
                result["accounts"],
                result["ok"],
                len(result["errors"]),
            )
        if clock >= METRIC_SYNC_TIME and _state["lastMetricSyncDate"] != today:
            result = _run_phase(db, accounts, yesterday, yesterday, "metrics")
            _state["lastMetricSyncDate"] = today
            _state["lastResult"] = result
            logger.info(
                "直播分析昨日场次指标 accounts=%s ok=%s errors=%s",
                result["accounts"],
                result["ok"],
                len(result["errors"]),
            )
        last_living = _state["lastLivingAt"]
        if last_living is None or (now - last_living).total_seconds() >= LIVING_REFRESH_SECONDS:
            result = _run_phase(db, accounts, today, today, "living")
            _state["lastLivingAt"] = now
            _state["lastResult"] = result
            if result["errors"]:
                logger.info("直播分析今日在播刷新 errors=%s", len(result["errors"]))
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
