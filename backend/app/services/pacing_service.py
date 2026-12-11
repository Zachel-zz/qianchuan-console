"""「消耗偏慢」基线：账户自身近 N 天同一时段日均消耗。

口径（用户确认）：
1. 窗口 = 今天已完整过去的小时数（如 20:47 → 00:00~20:00，共 20 小时）；
   今日实际消耗 = 今日小时报在窗口内累加。
2. 基线 = 近 7 天（不含今天）同一窗口的日均消耗；有效样本不足 3 天不判定。
3. 盘中折算：今日小时报若只结算到更早的小时，窗口截断到该小时，
   历史基线同步按同一窗口计算后再比较（不看未结算时段）。
4. 只有 DELIVERY_OK 的账户参与计算；不在投放时段不报警。
5. 阈值与窗口天数全部来自 settings（backend/.env 可改），不写死在代码里。

历史小时数据变化慢，按 TTL 缓存在进程内；今日小时数据随轮询节拍刷新，
结果落库到 advertisers.pace_*，首页告警直接读取，不额外增加请求耗时。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import Advertiser

logger = logging.getLogger(__name__)

# 进程内历史小时数据缓存：{(advertiser_id): {"fetchedAt", "status", "message", "data"}}
_history_cache: dict[str, dict] = {}


def _history_series(source, advertiser_id: str, today: date) -> dict:
    """近 N 天（不含今天）小时消耗，成功结果按 TTL 缓存；失败结果不缓存，下轮重试。"""
    cached = _history_cache.get(advertiser_id)
    ttl = settings.underpace_history_ttl_seconds
    if cached and (datetime.now() - cached["fetchedAt"]).total_seconds() < ttl:
        return cached

    days = settings.underpace_history_days
    result = source.fetch_hourly_cost(
        advertiser_id, today - timedelta(days=days), today - timedelta(days=1)
    )
    entry = {
        "fetchedAt": datetime.now(),
        "status": result.get("status"),
        "message": result.get("message", ""),
        "data": result.get("data") or {},
    }
    if entry["status"] == SourceStatus.OK:
        _history_cache[advertiser_id] = entry
    return entry


def _compute_pace(source, advertiser_id: str, now_local: datetime) -> dict | None:
    """计算某账户今日窗口消耗、历史同窗口日均与样本天数。

    返回 None 表示「今天还没有完整小时窗口 / 今日小时数据未就绪」，
    调用方应清空旧值，避免次日凌晨沿用昨天的窗口做判断；
    接口异常才抛 ValueError，由调用方保留上次成功值。
    """
    today = now_local.date()
    completed_hours = now_local.hour  # 已完整过去的小时数
    if completed_hours <= 0:
        return None

    today_result = source.fetch_hourly_cost(advertiser_id, today, today)
    if today_result.get("status") != SourceStatus.OK:
        raise ValueError(today_result.get("message") or "今日小时数据不可用")

    today_hours = {
        hour
        for (stat_date, hour) in today_result["data"]
        if stat_date == today
    }
    if not today_hours:
        return None

    # 盘中折算：窗口截断到「已有结算数据」的小时，历史基线用同一窗口
    covered_hours = min(completed_hours, max(today_hours) + 1)
    if covered_hours <= 0:
        return None
    window = covered_hours
    today_cost = round(
        sum(
            cost
            for (stat_date, hour), cost in today_result["data"].items()
            if stat_date == today and hour < window
        ),
        2,
    )

    history = _history_series(source, advertiser_id, today)
    if history["status"] != SourceStatus.OK:
        raise ValueError(history.get("message") or "历史小时数据不可用")

    per_day: dict[date, float] = {}
    for (stat_date, hour), cost in history["data"].items():
        if stat_date >= today or hour >= window:
            continue
        per_day[stat_date] = per_day.get(stat_date, 0.0) + cost

    sample_days = len(per_day)
    baseline = round(sum(per_day.values()) / sample_days, 2) if sample_days else None
    return {
        "todayCost": today_cost,
        "baseline": baseline,
        "sampleDays": sample_days,
        "windowHours": window,
    }


def refresh_pace_baselines(
    db,
    advertiser_ids: list[str] | None = None,
    max_age_seconds: int | None = None,
    force: bool = False,
    source=None,
    now_local: datetime | None = None,
) -> dict:
    """按 TTL 刷新在投账户的节奏基线；失败只写 pace_error，保留上次成功值。"""
    query = select(Advertiser).where(Advertiser.delivery_status == "DELIVERY_OK")
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = list(db.scalars(query.order_by(Advertiser.id)).all())
    if not accounts:
        return {"refreshed": 0, "skipped": 0, "failed": 0}

    source = source or get_metrics_source(db)
    if not hasattr(source, "fetch_hourly_cost"):
        # mock 源没有小时报表能力，保持原有状态
        return {"refreshed": 0, "skipped": len(accounts), "failed": 0}

    now = utcnow()
    ttl = settings.underpace_refresh_seconds if max_age_seconds is None else max_age_seconds
    pending = [
        account
        for account in accounts
        if force
        or account.pace_synced_at is None
        or (now - account.pace_synced_at).total_seconds() >= ttl
    ]
    if not pending:
        return {"refreshed": 0, "skipped": len(accounts), "failed": 0}

    local_now = now_local or datetime.now()
    refreshed = 0
    failed = 0
    for account in pending:
        try:
            data = _compute_pace(source, account.advertiser_id, local_now)
        except Exception as exc:  # 单账户失败不影响其它账户
            account.pace_error = f"节奏基线不可用: {exc}"[:255]
            account.pace_synced_at = utcnow()
            failed += 1
            continue
        if data is None:
            # 今日还没有可比较的窗口：清空旧值，避免凌晨沿用前一天的基线
            account.pace_today_cost = None
            account.pace_baseline_cost = None
            account.pace_sample_days = 0
            account.pace_window_hours = 0
            account.pace_error = "今日小时数据尚未就绪"
            account.pace_synced_at = utcnow()
            failed += 1
            continue
        account.pace_today_cost = data["todayCost"]
        account.pace_baseline_cost = data["baseline"]
        account.pace_sample_days = data["sampleDays"]
        account.pace_window_hours = data["windowHours"]
        account.pace_error = ""
        account.pace_synced_at = utcnow()
        refreshed += 1
    db.commit()
    return {"refreshed": refreshed, "skipped": len(accounts) - len(pending), "failed": failed}


__all__ = ["refresh_pace_baselines"]
