"""直播分析场次同步调度（进程内 daemon 线程，单 worker 运行）。

节拍：
- 每天 00:30 跑场次（昨天 + 今天，today_live/room/get + detail）、00:40 跑 B
  （昨天 + 今天场次指标，uni_promotion/dimension_data/room/get）；
- 白天每 30 分钟刷新一次今日：today_live 场次 + 今日/昨日 B 指标
  （不再只刷 LIVING，也不按 stat_date < today 过滤把今天排除）；
- 首次启动（场次表为空）回补最近 30 天，回补区间含今天；历史能力先探测
  date_time T-1/T-7/T-30/T-180，不支持就记 local_only（本地观测，无法回补）。

已停用 v3 report/live_room/analysis/get：官方核实它属巨量引擎（labels/7）接口，
权限点「数据报表-电商直播数据」、接入能力「巨量PC」，千川应用没有该权限点，
40002 是跨平台权限，不是路径/版本/账户问题。场次发现统一走 today_live/room/get。

今天的数据口径：用户已确认千川后台今天有数据，因此同步不按「T+1 只拉昨天」处理。
B 返回非 0 才作为本场消耗/GMV/ROI；today_live 的 stat_cost 是标准推广口径，
全域账户可能为 0，不作为本场消耗结论。report/today_live 的今日指标只做尝试读取，
字段缺失或全 0 时明确不可用（进程内缓存，不写 0、不落金额事实表）。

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
from app.services import live_analysis_service, live_audience_service, today_live_service

logger = logging.getLogger(__name__)

TICK_SECONDS = 60
SESSION_SYNC_TIME = (0, 30)
METRIC_SYNC_TIME = (0, 40)
LIVING_REFRESH_SECONDS = 30 * 60
# 直播中商品/人群快照：product_list / room/user 只在场中可采，5 分钟抓一次
LIVING_EXTRAS_SECONDS = 5 * 60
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
    "lastLivingExtrasAt": None,
    "lastExtrasResult": None,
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

    场次发现已停用 v3 report/live_room/analysis/get（巨量引擎接口，千川应用无权限），
    统一走 today_live/room/get + room/detail/get：
    - 今天：始终同步（回补/每日/30 分钟刷新都包含今天）；
    - 历史：先探测 date_time 能否回溯，能就按天补，不能就记 local_only（本地观测，无法回补）；
    - 指标：B 用 today_live 的 room_id，今日与昨日都跑，返回非 0 才算本场消耗。
    """
    result = {
        "phase": phase,
        "accounts": 0,
        "ok": 0,
        "localOnly": 0,
        "errors": [],
        "notes": [],
    }
    token = resolve_access_token(db)
    today = live_analysis_service.bj_now().date()
    for advertiser_id in advertiser_ids:
        result["accounts"] += 1
        try:
            if phase == "sessions":
                today_sessions = None
                if end_date >= today:
                    today_sessions = today_live_service.sync_today_sessions(
                        db, advertiser_id, today, token=token
                    )
                history = None
                if start_date < today:
                    history = today_live_service.sync_history_sessions(
                        db, advertiser_id, start_date, min(end_date, today), token=token
                    )
                today_rooms = int((today_sessions or {}).get("rooms") or 0)
                history_rooms = int((history or {}).get("rooms") or 0)
                payload = {
                    "sessions": today_rooms + history_rooms,
                    "todaySessions": today_rooms,
                    "historyRooms": history_rooms,
                    "historySupported": (history or {}).get("historySupported"),
                    "message": (history or {}).get("message") or "",
                    "errors": list((today_sessions or {}).get("errors") or [])
                    + list((history or {}).get("errors") or []),
                }
                if payload["sessions"]:
                    payload["status"] = SourceStatus.OK
                elif history is not None and history.get("status") == "local_only":
                    payload["status"] = "local_only"
                elif payload["errors"]:
                    payload["status"] = SourceStatus.ERROR
                else:
                    payload["status"] = SourceStatus.EMPTY
                rows = int(payload["sessions"])
            elif phase == "metrics":
                payload = live_analysis_service.sync_metrics(
                    db, advertiser_id, start_date, end_date, token=token
                )
                payload["status"] = (
                    SourceStatus.ERROR if payload.get("errors") else SourceStatus.OK
                )
                payload["message"] = (
                    f"B 指标 {int(payload.get('ok') or 0)}/{int(payload.get('rooms') or 0)} 场有值，"
                    f"非 0 消耗 {int(payload.get('nonzeroCost') or 0)} 场，"
                    f"有行但全 0（zero_cost）{int(payload.get('zeroCost') or 0)} 场"
                )
                rows = int(payload.get("ok") or 0)
            else:  # today：today_live 场次 + 今日/昨日 B 指标 + 今日场次指标尝试
                today_sessions = today_live_service.sync_today_sessions(
                    db, advertiser_id, today, token=token
                )
                metrics = live_analysis_service.sync_metrics(
                    db, advertiser_id, start_date, end_date, token=token
                )
                payload = {
                    "status": SourceStatus.OK
                    if (today_sessions.get("rooms") or metrics.get("ok"))
                    else SourceStatus.EMPTY,
                    "todaySessions": int(today_sessions.get("rooms") or 0),
                    "metricsRooms": int(metrics.get("rooms") or 0),
                    "nonzeroCost": int(metrics.get("nonzeroCost") or 0),
                    "errors": list(today_sessions.get("errors") or [])
                    + list(metrics.get("errors") or []),
                }
                rows = int(metrics.get("ok") or 0)
                # 今日指标：字段缺失或全 0 时明确不可用，不写 0（页面用本地小时快照估算）
                today_live_service.sync_today_metrics(db, advertiser_id, today, token=token)
                # 场次商品 / 直播间人群：只对当日场次（两个接口都无日期参数），
                # 单账户串行 + 轻量间隔，不并发打平台；失败只记录原因，不写 0。
                try:
                    sessions = list(
                        db.scalars(
                            select(DimLiveRoomSession).where(
                                DimLiveRoomSession.advertiser_id == advertiser_id,
                                DimLiveRoomSession.stat_date == today,
                            )
                        ).all()
                    )
                    extras = live_audience_service.sync_extras_for_sessions(
                        db, sessions, token=token
                    )
                    payload["extrasSessions"] = int(extras.get("done") or 0)
                except Exception as exc:  # noqa: BLE001 - 画像补齐失败不影响场次/指标
                    logger.exception("场次商品/人群同步失败 advertiser_id=%s", advertiser_id)
                    payload["errors"].append(f"场次画像异常：{exc}")
                if not payload["todaySessions"]:
                    logger.warning(
                        "直播分析今日未发现场次（advertiser_id=%s range=%s~%s）："
                        "today_live 返回为空，等待下一轮或平台补数",
                        advertiser_id,
                        start_date,
                        end_date,
                    )
                logger.info(
                    "直播分析今日刷新 advertiser_id=%s 场次=%s B指标场次=%s 非0消耗=%s",
                    advertiser_id,
                    payload["todaySessions"],
                    payload["metricsRooms"],
                    payload["nonzeroCost"],
                )
        except Exception as exc:  # noqa: BLE001 - 单账户异常必须隔离
            logger.exception("直播分析同步失败 advertiser_id=%s phase=%s", advertiser_id, phase)
            payload = {"errors": [f"同步异常：{exc}"]}
            rows = 0
        errors = list(payload.get("errors") or [])
        status = payload.get("status")
        # 部分失败（有场次但某些接口报错）也要把平台原文留在 SyncRun 里，不能只记 ok
        if status == SourceStatus.OK and errors:
            base_message = str(payload.get("message") or "")
            payload["message"] = "；".join(
                item for item in [base_message, *errors[:2]] if item
            )
        if status in ("local_only", SourceStatus.PERMISSION_DENIED):
            # v3 跨平台权限已停用：记 local_only，不写 40002 红字；本地已抓场次照常展示
            result["localOnly"] += 1
            message = payload.get("message") or today_live_service.LOCAL_ONLY_MESSAGE
            result["notes"].append(f"{advertiser_id}: {message}")
            _record_run(db, advertiser_id, end_date, "local_only", rows, message)
        elif errors:
            result["errors"].extend(f"{advertiser_id}: {item}" for item in errors)
            # 平台 code / request_id 放最前面，避免 255 截断把关键信息切掉
            code, request_id = live_analysis_service._parse_run_message(errors[0])
            prefix = (f"code={code} " if code else "") + (
                f"request_id={request_id} " if request_id else ""
            )
            _record_run(db, advertiser_id, end_date, "error", rows, prefix + "；".join(errors))
        else:
            result["ok"] += 1
            _record_run(db, advertiser_id, end_date, "ok", rows, str(payload.get("message") or ""))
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
            # 30 分钟刷新覆盖今日场次 + 今日/昨日 B 指标，确认全域账户能否返回非 0
            result = _run_phase(db, accounts, yesterday, today, "today")
            _state["lastLivingAt"] = now
            _state["lastResult"] = result
            if result["errors"]:
                logger.info("直播分析今日刷新 errors=%s", len(result["errors"]))
        last_extras = _state["lastLivingExtrasAt"]
        if last_extras is None or (now - last_extras).total_seconds() >= LIVING_EXTRAS_SECONDS:
            _state["lastLivingExtrasAt"] = now
            try:
                extras = live_audience_service.capture_living_extras(db)
                _state["lastExtrasResult"] = extras
                if extras.get("sessions"):
                    logger.info(
                        "直播中商品/人群快照 sessions=%s", extras.get("sessions")
                    )
            except Exception:  # noqa: BLE001 - 快照失败不能拖垮调度线程
                logger.exception("直播中商品/人群快照异常")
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
