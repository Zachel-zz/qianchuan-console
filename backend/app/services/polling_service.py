"""在播账户轮询策略。

规则（用户拍板）：
1. 只对 status == DELIVERY_OK 的账户拉报表；未开播/其他状态不拉报表。
2. 账户状态本身低频检查（5 分钟），用于发现新开播。
3. 常规节奏 5 分钟一轮，按在播账户数均分（3 家在播约 100 秒一个）。
4. 手动刷新进入 1 分钟高密度模式，立即拉取全部在播账户（不等错峰），避免多账户数据新旧混杂。
5. 40100 限流按 30s → 60s → 120s 指数退避，最多 3 次，写日志与 delivery_error。

状态保存在进程内即可：本服务单 worker 运行，页面关闭后自然停止拉取。
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import Advertiser
from app.services import pacing_service, sync_service

logger = logging.getLogger(__name__)

NORMAL_CYCLE_SECONDS = 300
MANUAL_CYCLE_SECONDS = 60
MANUAL_SPACING_SECONDS = 12
STATUS_CHECK_SECONDS = 300
BACKOFF_SECONDS = (30, 60, 120)
MAX_BACKOFF_ATTEMPTS = 3

_lock = threading.Lock()
_state: dict = {
    "mode": "normal",
    "manual_until": None,
    "cycle_started_at": None,
    "next_cycle_at": None,
    "due_at": {},
    "last_report_at": {},
    "live_ids": [],
    "last_status_at": None,
    "spacing_seconds": None,
    "backoff": {},
    "last_pulled": None,
}


def _live_accounts(db, advertiser_ids: list[str] | None) -> list[Advertiser]:
    query = select(Advertiser).where(Advertiser.delivery_status == "DELIVERY_OK")
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    return list(db.scalars(query.order_by(Advertiser.id)).all())


def _cycle_seconds(mode: str) -> int:
    return MANUAL_CYCLE_SECONDS if mode == "manual" else NORMAL_CYCLE_SECONDS


def _schedule(accounts: list[Advertiser], mode: str, start: datetime) -> None:
    cycle = _cycle_seconds(mode)
    if accounts:
        spacing = cycle / len(accounts)
        if mode == "manual":
            # 手动模式必须错峰，账户少时也不会挤在同一秒
            spacing = max(MANUAL_SPACING_SECONDS, spacing)
    else:
        spacing = float(cycle)
    _state["due_at"] = {
        account.advertiser_id: start + timedelta(seconds=index * spacing)
        for index, account in enumerate(accounts)
    }
    _state["cycle_started_at"] = start
    _state["next_cycle_at"] = start + timedelta(seconds=cycle)
    _state["spacing_seconds"] = round(spacing, 1)


def _is_rate_limited(message: str) -> bool:
    return "40100" in message or "频率超限" in message or "限流" in message


def _pull_report(db, account: Advertiser, now: datetime) -> dict:
    """按策略拉一个在播账户的当日报表；40100 时进入指数退避。"""
    source = get_metrics_source(db)
    result = sync_service.sync_account(db, account, date.today(), source)
    message = result.get("message") or ""
    aid = account.advertiser_id

    if result.get("status") == SourceStatus.ERROR and _is_rate_limited(message):
        previous = _state["backoff"].get(aid, {}).get("attempt", 0)
        attempt = previous + 1
        if attempt <= MAX_BACKOFF_ATTEMPTS:
            wait = BACKOFF_SECONDS[attempt - 1]
            _state["backoff"][aid] = {
                "until": now + timedelta(seconds=wait),
                "attempt": attempt,
                "reason": message,
            }
            account.delivery_error = f"报表拉取限流，退避 {wait}s（第 {attempt}/3 次）：{message}"[:255]
            logger.warning("账户 %s 报表拉取触发 40100，退避 %ss（第 %s 次）", aid, wait, attempt)
        else:
            wait = NORMAL_CYCLE_SECONDS
            _state["backoff"][aid] = {
                "until": now + timedelta(seconds=wait),
                "attempt": attempt,
                "reason": message,
            }
            account.delivery_error = f"报表拉取连续 3 次限流，暂停到下一轮：{message}"[:255]
            logger.error("账户 %s 连续 3 次 40100，暂停到下一轮", aid)
        db.commit()
        return {**result, "backoffSeconds": wait, "attempt": attempt}

    _state["backoff"].pop(aid, None)
    _state["last_report_at"][aid] = now
    if (account.delivery_error or "").startswith("报表拉取"):
        account.delivery_error = ""
        db.commit()
    return result


def tick(db, advertiser_ids: list[str] | None = None, manual: bool = False) -> dict:
    """执行一次轮询调度：状态检查 + 最多拉一个到期的在播账户报表。"""
    with _lock:
        now = utcnow()
        if manual:
            _state["mode"] = "manual"
            _state["manual_until"] = now + timedelta(seconds=MANUAL_CYCLE_SECONDS)
            _state["due_at"] = {}
            _state["next_cycle_at"] = None
        elif (
            _state["mode"] == "manual"
            and _state["manual_until"] is not None
            and now >= _state["manual_until"]
        ):
            _state["mode"] = "normal"
            _state["manual_until"] = None
            _state["due_at"] = {}
            _state["next_cycle_at"] = None

        mode = _state["mode"]

        # 1) 账户状态低频检查：常规 5 分钟一次，手动刷新立即检查
        status_result = None
        balance_result = None
        pace_result = None
        status_due = (
            manual
            or _state["last_status_at"] is None
            or (now - _state["last_status_at"]).total_seconds() >= STATUS_CHECK_SECONDS
        )
        if status_due:
            status_result = sync_service.refresh_delivery_status(
                db,
                advertiser_ids,
                max_age_seconds=0 if manual else STATUS_CHECK_SECONDS,
                force=manual,
            )
            # 余额按账户直播状态分档（在播 5 分钟 / 未播 1 小时），闸门在 refresh_balances 内
            balance_result = sync_service.refresh_balances(db, advertiser_ids, force=manual)
            # 消耗节奏基线依赖最新投放状态（只算 DELIVERY_OK），放在状态刷新之后
            pace_result = pacing_service.refresh_pace_baselines(
                db,
                advertiser_ids,
                max_age_seconds=0 if manual else STATUS_CHECK_SECONDS,
                force=manual,
            )
            _state["last_status_at"] = now

        # 2) 只保留在播账户的排期
        live = _live_accounts(db, advertiser_ids)
        live_ids = {account.advertiser_id for account in live}
        _state["live_ids"] = sorted(live_ids)
        _state["due_at"] = {
            aid: due for aid, due in _state["due_at"].items() if aid in live_ids
        }

        pulled_list: list[dict] = []
        if not live:
            _state["due_at"] = {}
            _state["next_cycle_at"] = None
        else:
            if not _state["due_at"]:
                start = now
                if _state["next_cycle_at"] and _state["next_cycle_at"] > now:
                    start = _state["next_cycle_at"]
                _schedule(live, mode, start)

            # 手动刷新跳过错峰：把所有在播账户的到期时间直接置为当前时刻，
            # 这样一次 tick 就能拉完全部账户，前端刷新后不会出现新旧数据混杂
            if manual:
                _state["due_at"] = {
                    account.advertiser_id: now for account in live
                }

            for account in live:
                due = _state["due_at"].get(account.advertiser_id)
                if due is None or due > now:
                    continue
                backoff = _state["backoff"].get(account.advertiser_id)
                if backoff and backoff["until"] > now:
                    continue
                pulled_list.append(_pull_report(db, account, now))
                _state["due_at"].pop(account.advertiser_id, None)
                # 常规节奏按错峰一次只拉一个；手动刷新必须一次拉完所有在播账户，
                # 否则前端刷新后仍会看到多账户数据新旧混杂。
                if not manual:
                    break

        pulled = pulled_list[-1] if pulled_list else None
        if pulled:
            _state["last_pulled"] = {
                "advertiserId": pulled.get("advertiserId"),
                "status": pulled.get("status"),
                "rows": pulled.get("rows", 0),
                "message": pulled.get("message", ""),
                "at": now.isoformat(),
            }

        return {
            "polling": snapshot(),
            "pulled": pulled,
            "pulledCount": len(pulled_list),
            "pulledAccounts": [
                {
                    "advertiserId": item.get("advertiserId"),
                    "status": item.get("status"),
                    "rows": item.get("rows", 0),
                    "message": item.get("message", ""),
                }
                for item in pulled_list
            ],
            "statusRefreshed": status_result,
            "balanceRefreshed": balance_result,
            "paceRefreshed": pace_result,
        }


def snapshot() -> dict:
    """给前端的轮询状态：上次同步时间、下次刷新时间、模式与退避。"""
    now = utcnow()
    live_ids = list(_state["live_ids"])
    per_account = {
        aid: _state["last_report_at"].get(aid) for aid in live_ids
    }
    synced = [value for value in per_account.values() if value is not None]
    last_report = max(synced, default=None)
    # 「数据截至」必须按最旧的那个账户算：只要有一家在播账户还没拉成功，
    # 全量口径就是没同步完，不能拿最新账户的时间冒充整体时间。
    oldest_report = min(synced, default=None)
    live_count = len(live_ids)
    synced_count = len(synced)
    future_due = [due for due in _state["due_at"].values() if due > now]
    next_refresh = min(future_due) if future_due else _state["next_cycle_at"]
    return {
        "mode": _state["mode"],
        "lastSyncedAt": last_report.isoformat() if last_report else None,
        "oldestSyncedAt": oldest_report.isoformat() if oldest_report else None,
        "liveCount": live_count,
        "syncedCount": synced_count,
        "syncComplete": live_count > 0 and synced_count == live_count,
        "accountSyncedAt": {
            aid: value.isoformat() if value else None for aid, value in per_account.items()
        },
        "nextRefreshAt": next_refresh.isoformat() if next_refresh else None,
        "statusCheckedAt": _state["last_status_at"].isoformat()
        if _state["last_status_at"]
        else None,
        "spacingSeconds": _state["spacing_seconds"],
        "manualUntil": _state["manual_until"].isoformat()
        if _state["manual_until"]
        else None,
        "nextDueAt": {
            aid: due.isoformat() for aid, due in _state["due_at"].items()
        },
        "backoff": {
            aid: {
                "until": item["until"].isoformat(),
                "attempt": item["attempt"],
                "reason": item["reason"][:120],
            }
            for aid, item in _state["backoff"].items()
        },
        "lastPulled": _state["last_pulled"],
    }


__all__ = ["tick", "snapshot", "NORMAL_CYCLE_SECONDS", "MANUAL_SPACING_SECONDS"]
