"""直播盯盘调度：状态探测 60 秒、素材快照 300 秒，两条独立节拍。

为什么要拆开（用户要求）：开播/下播时间要求精确到分钟，不能因为素材 5 分钟采样
把开播时间也拖成 ±5 分钟；素材消耗本来只需要 5 分钟粒度，两条链路捆在一起会白烧配额。

- 状态线程：每分钟整点触发，对全部启用账户各调一次 uni_promotion/list（5 请求/分钟），
  只在 status 变化时写事件。
- 快照线程：每 5 分钟整点触发，只采在播账户（约 13 请求/分钟）。
线程都是 daemon：本服务单 worker 运行，进程退出即停。异常只记日志，不打断循环。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource import auth as qc_auth, limiter
from app.db.session import SessionLocal
from app.services import (
    auto_boost_service,
    live_snapshot_service,
    live_status_service,
    material_add_service,
    material_pool_service,
    stock_boost_service,
    auto_stop_service,
)

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_started = False
# 首轮快照完成信号：素材池日切基线必须等它，保证「先 capture 再跑基线」
_first_snapshot_done = threading.Event()
# 每轮快照落库后触发一次自动化线程（素材池 / 加素材 / 追投 / 停投）
_automation_pending = threading.Event()
# 触发原因与涉及账户：开播立即轮要强制刷新素材池，常规快照轮用 TTL 跳过重复采集
_automation_reasons: set[str] = set()
_automation_accounts: set[str] = set()
_automation_guard = threading.Lock()
AUTOMATION_REASON_SNAPSHOT = "snapshot"
AUTOMATION_REASON_LIVE_START = "live_start"
AUTOMATION_MIN_GAP_SECONDS = 30
# 基线线程：每轮只处理一个账户，账户之间留间隔，属于低优先级后台任务
BASELINE_BATCH_GAP_SECONDS = 20
BASELINE_IDLE_SECONDS = 300
BASELINE_FAIL_BACKOFF_SECONDS = 600
# 基线每个账户的重试冷却（失败/未到 00:05 时避免空转打接口）
_BASELINE_RETRY_AFTER: dict[str, float] = {}
_state: dict = {
    "startedAt": None,
    "statusRuns": 0,
    "statusErrors": 0,
    "lastStatusAt": None,
    "lastStatusResult": None,
    "snapshotRuns": 0,
    "snapshotErrors": 0,
    "lastSnapshotAt": None,
    "lastSnapshotResult": None,
    "lastPoolAt": None,
    "lastPoolResult": None,
    "lastDayBaseline": None,
    "baselineRuns": 0,
    "baselineErrors": 0,
    "lastBaselineAt": None,
    "lastBaselineResult": None,
    "dayBaseline": None,
    "snapshotLagSeconds": None,
    "snapshotStale": False,
    "lastSnapshotAlertAt": None,
    "lastAddAt": None,
    "lastAddResult": None,
    "lastAutoBoostAt": None,
    "lastAutoBoostResult": None,
    "lastAutomationAt": None,
    "lastAutomationTrigger": None,
}

# 自动化线程本轮结束后至少间隔多少秒才接受下一轮（开播立即轮不受限）
_last_automation_ts = {"at": 0.0}


def _request_automation(reason: str, advertiser_ids: list[str] | None = None) -> None:
    """登记一次自动化触发（快照轮 / 开播立即轮），由自动化线程串行执行。"""
    with _automation_guard:
        _automation_reasons.add(reason)
        if advertiser_ids:
            _automation_accounts.update(str(item) for item in advertiser_ids if item)
    _automation_pending.set()


def _status_cycle() -> None:
    db = SessionLocal()
    try:
        result = live_status_service.probe_accounts(db)
        _state["statusRuns"] += 1
        _state["lastStatusAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastStatusResult"] = result
        if result.get("changed"):
            logger.info("直播状态变更 %s 条：%s", result["changed"], result)
        opened = [str(item) for item in result.get("opened") or [] if item]
        if opened:
            # 开播立即一轮：不等下一个 5 分钟快照。自动化线程会强制刷新素材池后
            # 依次跑「自动加素材 → 自动追投」，与常规轮次串行，不会并发。
            logger.info("检测到开播 %s，立即触发一轮素材池/加素材/追投", opened)
            _request_automation(AUTOMATION_REASON_LIVE_START, opened)
    except Exception as exc:  # 单轮失败不影响下一轮
        _state["statusErrors"] += 1
        logger.warning("状态探测失败: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()
        # 顺带做快照滞后检查：状态线程独立于快照线程，卡住时也能发出告警
        _snapshot_health_check()


def _snapshot_cycle(force: bool = False) -> None:
    if not force and limiter.circuit_open():
        # 定时快照在熔断期跳过；手动强制刷新仍放行
        logger.warning("千川限流熔断中，跳过本轮素材快照")
        return
    db = SessionLocal()
    try:
        result = live_snapshot_service.capture(db, force=force)
        _state["snapshotRuns"] += 1
        _state["lastSnapshotAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastSnapshotResult"] = {
            "captured": result.get("captured"),
            "materialRows": result.get("materialRows"),
            "skipped": len(result.get("skipped") or []),
            "reason": result.get("reason"),
            "estimatedRequests": result.get("estimatedRequests"),
        }
        # 快照一旦落库就放行基线线程：日切基线单独低优先级跑，不再阻塞 300 秒节奏
        _first_snapshot_done.set()
        # 素材池 / 自动加素材 / 追投 / 停投整体挪到自动化线程：
        # 抖音主页翻页单轮要几分钟，留在快照线程里会把 300 秒节奏拖成 6-10 分钟。
        _request_automation(AUTOMATION_REASON_SNAPSHOT)
    except Exception as exc:
        _state["snapshotErrors"] += 1
        logger.warning("素材快照失败: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()


def _automation_cycle(
    force_pool: bool = False, advertiser_ids: list[str] | None = None
) -> None:
    """素材池 / 自动加素材 / 追投 / 停投：低优先级线程，失败不影响快照节奏。

    force_pool=True 用于开播立即轮：跳过 5 分钟 TTL，只刷新本轮开播的账户，
    保证「开播 → 采集 → 加素材 → 追投」在同一轮里看到的是最新素材。
    """
    db = SessionLocal()
    try:
        # 素材池（全域抓取到的全部素材，含未加入投放），5 分钟 TTL；
        # 抖音主页只抓增量，全量历史由独立的日切基线线程补。
        pool = material_pool_service.capture(
            db, advertiser_ids=advertiser_ids or None, force=force_pool
        )
        _state["lastPoolAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastPoolResult"] = {
            "accounts": pool.get("accounts"),
            "items": pool.get("items"),
            "skipped": pool.get("skipped"),
            "requests": pool.get("requests"),
            "errors": pool.get("errors")[:2],
        }
        # 自动加素材：主页第 1 页前 20 条里未入池（CUSTOM+DELIVERY_OK）的调 material/add。
        try:
            add = material_add_service.cycle(db)
        except Exception as exc:
            logger.warning("自动加素材失败: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            add = {"errors": [str(exc)[:200]], "added": 0, "requests": 0}
        _state["lastAddAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastAddResult"] = {
            "home": add.get("home"),
            "pending": add.get("pending"),
            "added": add.get("added"),
            "failed": add.get("failed"),
            "skipped": add.get("skipped"),
            "pagination": add.get("pagination"),
            "unknown": add.get("unknown"),
            "planPages": ((add.get("targets") or [{}])[0] or {}).get("planPages"),
            "baselines": ((add.get("targets") or [{}])[0] or {}).get("baselines"),
            "requests": add.get("requests"),
            "errors": (add.get("errors") or [])[:2],
        }
        # 自动追投：本场 ROI 达阈值才把这一批新素材一起追投；默认沙盘，不建任务。
        try:
            boost = auto_boost_service.cycle(db)
        except Exception as exc:
            logger.warning("自动追投判断失败: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            boost = {"errors": [str(exc)[:200]], "targets": []}
        _state["lastAutoBoostAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastAutoBoostResult"] = {
            "mode": boost.get("mode"),
            "candidates": boost.get("candidates"),
            "sandbox": boost.get("sandbox"),
            "boosted": boost.get("boosted"),
            "boostFailed": boost.get("boostFailed"),
            "blocked": boost.get("blocked"),
            "dropped": boost.get("dropped"),
            "stopped": boost.get("stopped"),
            "requests": boost.get("requests"),
            "settings": boost.get("settings"),
            "errors": (boost.get("errors") or [])[:2],
            "reminders": (boost.get("reminders") or [])[:5],
            "targets": [
                {
                    "advertiserId": item.get("advertiserId"),
                    "planId": item.get("planId"),
                    "sessionLive": item.get("sessionLive"),
                    "sessionRoi": item.get("sessionRoi"),
                    "targetRoi": item.get("targetRoi"),
                    "ratio": item.get("ratio"),
                    "threshold": item.get("threshold"),
                    "roiSource": item.get("roiSource"),
                    "candidates": item.get("candidates"),
                    "decision": item.get("decision"),
                    "reasonCode": item.get("reasonCode"),
                    "reason": item.get("reason"),
                    "ruleTier": item.get("ruleTier"),
                    "ruleCondition": item.get("ruleCondition"),
                }
                for item in (boost.get("targets") or [])
            ],
        }
        # 存量素材筛选追投：仅在本场开播后的第一轮判定一次（按本场幂等）
        try:
            stock = stock_boost_service.cycle(db)
        except Exception as exc:
            logger.warning("存量素材追投判断失败: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            stock = {"errors": [str(exc)[:200]], "targets": []}
        _state["lastStockBoostAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastStockBoostResult"] = {
            "enabled": stock.get("enabled"),
            "realExecute": stock.get("realExecute"),
            "boosted": stock.get("boosted"),
            "skipped": stock.get("skipped"),
            "candidates": stock.get("candidates"),
            "requests": stock.get("requests"),
            "errors": (stock.get("errors") or [])[:2],
            "targets": (stock.get("targets") or [])[:8],
        }
        # 自动停投：超过起判时长后每 30 分钟判一次，按判定节点幂等（同节点不重复执行动作）
        try:
            stop = auto_stop_service.cycle(db)
        except Exception as exc:
            logger.warning("自动停投判断失败: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            stop = {"errors": [str(exc)[:200]], "targets": []}
        _state["lastAutoStopAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastAutoStopResult"] = {
            "enabled": stop.get("enabled"),
            "realExecute": stop.get("realExecute"),
            "triggered": stop.get("triggered"),
            "stopped": stop.get("stopped"),
            "paused": stop.get("paused"),
            "skipped": stop.get("skipped"),
            "errors": (stop.get("errors") or [])[:2],
            "targets": (stop.get("targets") or [])[:8],
        }
    finally:
        db.close()


def _automation_loop() -> None:
    """自动化线程：等触发信号后执行一轮，轮间至少留 30 秒，不抢快照的节奏。

    开播立即轮（live_start）优先执行，并强制刷新素材池；常规快照轮如果距上一轮
    不足 AUTOMATION_MIN_GAP_SECONDS 就跳过，避免同一批素材在几十秒内重复采集/建单
    （5 分钟轮询本身仍然保留，下播后 resolve_targets 自然返回空）。
    """
    limiter.mark_background()
    while True:
        _automation_pending.wait()
        _automation_pending.clear()
        with _automation_guard:
            reasons = set(_automation_reasons)
            _automation_reasons.clear()
            accounts = sorted(_automation_accounts)
            _automation_accounts.clear()
        if not reasons:
            # 事件与原因之间的竞态：下一轮重新等信号，不执行空轮
            continue
        live_start = AUTOMATION_REASON_LIVE_START in reasons
        if not live_start and time.time() - _last_automation_ts["at"] < AUTOMATION_MIN_GAP_SECONDS:
            logger.info(
                "自动化轮次距上次不足 %s 秒，跳过本轮重复执行", AUTOMATION_MIN_GAP_SECONDS
            )
            continue
        try:
            _automation_cycle(force_pool=live_start, advertiser_ids=accounts or None)
        except Exception as exc:
            logger.warning("素材池/自动化线程失败: %s", exc)
        _last_automation_ts["at"] = time.time()
        _state["lastAutomationAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastAutomationTrigger"] = "live_start" if live_start else "snapshot"
        time.sleep(AUTOMATION_MIN_GAP_SECONDS)


def _baseline_cycle() -> dict:
    """日切基线：每轮只处理一个待建基线账户，失败退避，避免拖住 5 分钟快照。"""
    db = SessionLocal()
    try:
        progress = material_pool_service.baseline_progress(db)
        _state["dayBaseline"] = progress
        now = time.time()
        pending = [
            advertiser_id
            for advertiser_id in progress["pendingIds"]
            if _BASELINE_RETRY_AFTER.get(advertiser_id, 0) <= now
        ]
        if not pending:
            return progress
        target = pending[0]
        result = material_pool_service.ensure_day_baseline(db, advertiser_ids=[target])
        if result.get("skipped"):
            # 未到 00:05 / 缺 token：不算失败，整体退避 5 分钟再试
            _BASELINE_RETRY_AFTER[target] = now + BASELINE_IDLE_SECONDS
            _state["lastDayBaseline"] = {**result, "advertiserId": target}
            logger.info("日切基线暂不执行（%s），%s 秒后重试", result["skipped"], BASELINE_IDLE_SECONDS)
            return progress
        _state["baselineRuns"] += 1
        _state["lastBaselineAt"] = datetime.now().isoformat(timespec="seconds")
        _state["lastDayBaseline"] = {**result, "advertiserId": target}
        _state["lastBaselineResult"] = {
            "advertiserId": target,
            "accounts": result.get("accounts"),
            "failed": result.get("failed"),
            "skipped": result.get("skipped"),
            "requests": result.get("requests"),
        }
        if result.get("accounts"):
            logger.info(
                "日切基线完成 %s（本轮 1 个账户，剩余 %s）",
                target,
                max(len(pending) - 1, 0),
            )
        else:
            _state["baselineErrors"] += 1
            _BASELINE_RETRY_AFTER[target] = now + BASELINE_FAIL_BACKOFF_SECONDS
            logger.warning("日切基线未完成 %s：%s", target, result)
        _state["dayBaseline"] = material_pool_service.baseline_progress(db)
        return _state["dayBaseline"]
    finally:
        db.close()


def _baseline_loop() -> None:
    """低优先级日切基线线程：先等首轮快照，再逐账户补基线。"""
    limiter.mark_background()
    _first_snapshot_done.wait(timeout=180)
    while True:
        try:
            progress = _baseline_cycle()
        except Exception as exc:  # 单轮失败不影响下一轮
            _state["baselineErrors"] += 1
            logger.warning("日切基线线程失败: %s", exc)
            progress = {"pending": 0}
        # 还有待建基线就短间隔继续，全部完成则按 5 分钟空转检查（跨 00:05 自动生效）
        time.sleep(
            BASELINE_BATCH_GAP_SECONDS if progress.get("pending") else BASELINE_IDLE_SECONDS
        )


def _snapshot_health_check() -> None:
    """快照滞后监控：超过 2×interval 未成功落库就告警（挂在 60 秒状态线程上）。"""
    interval = max(int(settings.live_snapshot_seconds), 60)
    last = _state.get("lastSnapshotAt")
    lag = None
    if last:
        try:
            lag = int((datetime.now() - datetime.fromisoformat(last)).total_seconds())
        except ValueError:
            lag = None
    stale = lag is not None and lag > interval * 2
    _state["snapshotLagSeconds"] = lag
    _state["snapshotStale"] = stale
    if not stale:
        return
    now = time.time()
    last_alert = _state.get("lastSnapshotAlertAt")
    if last_alert and now - datetime.fromisoformat(last_alert).timestamp() < 600:
        return
    _state["lastSnapshotAlertAt"] = datetime.now().isoformat(timespec="seconds")
    logger.error(
        "快照线程疑似卡住：距上次成功快照 %s 秒（阈值 %s 秒，snapshotRuns=%s）",
        lag,
        interval * 2,
        _state.get("snapshotRuns"),
    )


def _sleep_to_boundary(interval_seconds: int) -> None:
    """对齐到下一个 interval 整点，避免线程漂移越跑越偏。"""
    now = time.time()
    time.sleep(max(interval_seconds - (now % interval_seconds), 0.5))


def _status_loop(interval_seconds: int) -> None:
    # 状态探测是后台链路：走后台通道，成批回源时给前台留配额
    limiter.mark_background()
    _status_cycle()
    while True:
        _sleep_to_boundary(interval_seconds)
        _status_cycle()


def _snapshot_loop(interval_seconds: int) -> None:
    """启动时只在数据过旧时补采，之后严格对齐整点采样。

    整点采样必须用 force=True：否则「开机补采」后紧跟着的整点会被去重逻辑跳过，
    两张快照间隔变成 5 分钟以上，5 分钟差分的窗口就不准了。
    """
    limiter.mark_background()
    db = SessionLocal()
    try:
        last = live_snapshot_service.latest_any_capture_at(db)
        stale = (
            last is None
            or (utcnow() - last).total_seconds() >= interval_seconds
        )
    finally:
        db.close()
    if stale:
        _snapshot_cycle(force=True)
    # 数据本来就新也算「首轮快照就绪」，基线线程可以开始补日切
    _first_snapshot_done.set()
    while True:
        _sleep_to_boundary(interval_seconds)
        _snapshot_cycle(force=True)


def _session_bridge_loop(interval_seconds: int = 1800, lookback_hours: int = 48) -> None:
    """定时重建「素材 → 直播场次」桥与场次小时表。

    以前只有手动接口，12-01 之后没再跑过，素材库「直播时间段」因此一直是空的。
    每轮只重建最近 lookback_hours 内的场次（先删后插，可重跑）；纯读本地快照，不打千川接口。
    """
    from datetime import timedelta

    from app.services import m0_service

    while True:
        db = SessionLocal()
        try:
            since = utcnow() - timedelta(hours=lookback_hours)
            stats = m0_service.rebuild_all(db, since=since)
            _state["bridgeRows"] = (stats.get("bridge") or {}).get("bridgeRows")
            _state["bridgeSessions"] = (stats.get("sessionHour") or {}).get("sessions")
            _state["lastBridgeAt"] = datetime.now().isoformat(timespec="seconds")
            _state["bridgeErrors"] = 0
            logger.info("场次桥重建完成：%s", stats.get("bridge"))
        except Exception as exc:  # 重建失败不影响快照/状态线程
            _state["bridgeErrors"] = int(_state.get("bridgeErrors") or 0) + 1
            logger.warning("场次桥重建失败：%s", exc)
        finally:
            db.close()
        time.sleep(interval_seconds)


def start() -> dict:
    """启动两条调度线程（幂等）。"""
    global _started
    with _lock:
        if _started:
            return {"started": False, "reason": "already running"}
        if not settings.live_monitor_enabled:
            return {"started": False, "reason": "LIVE_MONITOR_ENABLED=false"}
        status_interval = max(int(settings.live_status_probe_seconds), 30)
        snapshot_interval = max(int(settings.live_snapshot_seconds), 60)
        threading.Thread(
            target=_status_loop,
            args=(status_interval,),
            name="live-status-probe",
            daemon=True,
        ).start()
        threading.Thread(
            target=_snapshot_loop,
            args=(snapshot_interval,),
            name="live-snapshot",
            daemon=True,
        ).start()
        # 自动化线程：素材池 / 加素材 / 追投 / 停投，由快照落库后的 Event 触发
        threading.Thread(
            target=_automation_loop,
            name="live-pool-automation",
            daemon=True,
        ).start()
        # 基线线程排在快照线程之后启动，并等待首轮快照完成（Event），
        # 避免开机时 379 次全量翻页把 300 秒快照节奏堵死
        threading.Thread(
            target=_baseline_loop,
            name="live-pool-baseline",
            daemon=True,
        ).start()
        # 场次桥线程：每 30 分钟用本地快照重建最近 48 小时的「素材 → 场次」归属
        threading.Thread(
            target=_session_bridge_loop,
            name="live-session-bridge",
            daemon=True,
        ).start()
        _started = True
        _state["startedAt"] = datetime.now().isoformat(timespec="seconds")
        logger.info(
            "直播盯盘调度已启动：状态 %ss / 快照 %ss", status_interval, snapshot_interval
        )
        return {
            "started": True,
            "statusIntervalSeconds": status_interval,
            "snapshotIntervalSeconds": snapshot_interval,
        }


def snapshot() -> dict:
    """调度状态，便于排查「为什么没有 5 分钟数据」。"""
    db = SessionLocal()
    try:
        today_added = material_add_service.today_added(db)
    except Exception:  # 状态接口不能因为读库失败而 500
        today_added = None
    try:
        baseline_progress = material_pool_service.baseline_progress(db)
        _state["dayBaseline"] = baseline_progress
    except Exception:
        baseline_progress = _state.get("dayBaseline")
    finally:
        db.close()
    snapshot_interval = int(settings.live_snapshot_seconds)
    last_snapshot = _state.get("lastSnapshotAt")
    lag = None
    if last_snapshot:
        try:
            lag = int((datetime.now() - datetime.fromisoformat(last_snapshot)).total_seconds())
        except ValueError:
            lag = None
    return {
        "started": _started,
        "sessionBridge": {
            "lastBridgeAt": _state.get("lastBridgeAt"),
            "bridgeRows": _state.get("bridgeRows"),
            "sessions": _state.get("bridgeSessions"),
            "errors": _state.get("bridgeErrors") or 0,
        },
        "statusIntervalSeconds": settings.live_status_probe_seconds,
        "snapshotIntervalSeconds": settings.live_snapshot_seconds,
        "poolIntervalSeconds": material_pool_service.POOL_TTL_SECONDS,
        "todayAdded": today_added,
        "tokenState": qc_auth.token_status(),
        **_state,
        # 后写覆盖 _state 里的旧值：状态接口每次返回实时滞后与进度
        "snapshotLagSeconds": lag,
        "snapshotStale": lag is not None and lag > snapshot_interval * 2,
        "baselineProgress": baseline_progress,
    }


__all__ = ["start", "snapshot"]
