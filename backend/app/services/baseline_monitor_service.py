"""后台导出基准的差额动态监控与第 50 天冻结。

口径（用户明确要求）：
- 0~10 天（含当天）：以接口为准，每 6 小时刷新，不做差额告警（由
  product_catalog_service 的 REFRESH_TIERS 负责）；
- 11~50 天：以后台导出基准为准，每天固定比对一次「接口最新值 vs 导出基准」，
  与上一次比对结果比较，出现新增差额 / 差额变大 / 方向反转时在商品库页面提醒；
- 50 天以前：固定导出、不自动回源；第 50 天每天单独确认，连续 N 次一致才冻结，
  冻结后不再比对，直接读导出。

本模块只读本地库（fact_product_baseline / fact_plan_product_daily），
不发起千川接口请求，因此不会增加 40100 限流风险。
"""
from __future__ import annotations

import json
import logging
import threading
import time

from app.datasource import limiter
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.catalog import (
    BaselineDiffAlert,
    BaselineDiffSnapshot,
    BaselineFreezeState,
    FactPlanProductDaily,
    FactProductBaseline,
)
from app.services.baseline_service import METRIC_FIELDS

logger = logging.getLogger(__name__)

# 0~10 天接口优先；11~50 天导出优先并每日比对；第 50 天为冻结候选日。
FRESH_DAYS = 10
DYNAMIC_DAYS = 50
FREEZE_DAY_OFFSET = DYNAMIC_DAYS

# 判定差额是否存在的容差（与 baseline_service 的 0.005 保持一致）
TOLERANCE = 0.005
# 参与告警比较的指标：金额、订单、成本
DIFF_FIELDS = ("gmv", "settle_amount", "order_count", "settle_order_count", "cost")

_BEIJING = timezone(timedelta(hours=8))

_started = False
_start_lock = threading.Lock()
_run_lock = threading.Lock()
_last_daily_run: date | None = None
_last_freeze_run: date | None = None


def _beijing_now() -> datetime:
    return datetime.now(_BEIJING).replace(tzinfo=None)


def _beijing_today() -> date:
    return _beijing_now().date()


def _zeros() -> dict[str, float]:
    return {field: 0.0 for field in METRIC_FIELDS}


def _add(target: dict, source) -> None:
    for field in METRIC_FIELDS:
        target[field] += float(getattr(source, field, 0) or 0)


def _slim(metrics: dict) -> dict:
    return {field: round(float(metrics.get(field) or 0), 2) for field in METRIC_FIELDS}


def _diff(backend: dict, interface: dict) -> dict:
    """差额 = 接口 − 后台导出；正数表示接口比后台高。"""
    return {
        field: round(float(interface.get(field) or 0) - float(backend.get(field) or 0), 2)
        for field in METRIC_FIELDS
    }


def _has_diff(metrics: dict) -> bool:
    return any(abs(float(metrics.get(field) or 0)) > TOLERANCE for field in DIFF_FIELDS)


def _all_advertisers(db, advertiser_ids: list[str] | None = None) -> list[str]:
    if advertiser_ids:
        return [str(item) for item in advertiser_ids if str(item)]
    rows = db.execute(select(FactProductBaseline.advertiser_id).distinct()).all()
    return sorted({str(row[0]) for row in rows if row[0]})


def _baseline_rows(db, advertiser_id: str, day: date, level: str):
    return db.scalars(
        select(FactProductBaseline).where(
            FactProductBaseline.advertiser_id == advertiser_id,
            FactProductBaseline.stat_date == day,
            FactProductBaseline.source_level == level,
        )
    ).all()


def _source_set(db, advertiser_id: str, day: date) -> set[str]:
    rows = db.execute(
        select(FactProductBaseline.source)
        .where(
            FactProductBaseline.advertiser_id == advertiser_id,
            FactProductBaseline.stat_date == day,
        )
        .distinct()
    ).all()
    return {str(row[0] or "chengfang") for row in rows}


def _baseline_agg(rows, key_field: str, name_field: str) -> dict[str, dict]:
    """按商品/计划聚合基准行；返回 {key: {name, metrics}}。"""
    agg: dict[str, dict] = {}
    for row in rows:
        key = str(getattr(row, key_field) or "")
        if not key:
            continue
        item = agg.setdefault(
            key,
            {"key": key, "name": str(getattr(row, name_field) or ""), "metrics": _zeros()},
        )
        if not item["name"] and getattr(row, name_field):
            item["name"] = str(getattr(row, name_field))
        _add(item["metrics"], row)
    return agg


def _interface_agg(db, advertiser_id: str, day: date, key_field: str) -> dict[str, dict]:
    sums = [
        func.coalesce(func.sum(getattr(FactPlanProductDaily, field)), 0.0).label(field)
        for field in METRIC_FIELDS
    ]
    column = getattr(FactPlanProductDaily, key_field)
    name_column = func.max(FactPlanProductDaily.plan_name).label("plan_name")
    rows = db.execute(
        select(column, name_column, *sums)
        .where(
            FactPlanProductDaily.advertiser_id == advertiser_id,
            FactPlanProductDaily.stat_date == day,
        )
        .group_by(column)
    ).all()
    agg: dict[str, dict] = {}
    for row in rows:
        key = str(row[0] or "")
        if not key:
            continue
        agg[key] = {
            "key": key,
            "name": str(row[1] or ""),
            "metrics": {field: float(getattr(row, field) or 0) for field in METRIC_FIELDS},
        }
    return agg


def compare_day(db, advertiser_id: str, day: date, trigger: str = "daily") -> dict:
    """比对某账户某天「后台导出基准 vs 接口」，返回汇总与行级明细。

    商品级基准优先；没有商品级基准时回落计划级。没有基准时返回 hasBaseline=False。
    """
    adv = str(advertiser_id)
    interface_count = int(
        db.scalar(
            select(func.count())
            .select_from(FactPlanProductDaily)
            .where(
                FactPlanProductDaily.advertiser_id == adv,
                FactPlanProductDaily.stat_date == day,
            )
        )
        or 0
    )
    product_rows = _baseline_rows(db, adv, day, "product")
    plan_rows = _baseline_rows(db, adv, day, "plan")
    if product_rows:
        level, key_field, name_field = "product", "product_id", "product_name"
        baseline = _baseline_agg(product_rows, key_field, name_field)
    elif plan_rows:
        level, key_field, name_field = "plan", "plan_id", "plan_name"
        baseline = _baseline_agg(plan_rows, key_field, name_field)
    else:
        return {
            "advertiserId": adv,
            "date": day.isoformat(),
            "trigger": trigger,
            "hasBaseline": False,
            "hasInterface": interface_count > 0,
            "level": "",
            "backend": _slim(_zeros()),
            "interface": _slim(_zeros()),
            "diff": _slim(_zeros()),
            "hasDiff": False,
            "rows": [],
        }

    interface = _interface_agg(db, adv, day, key_field)
    backend_total = _zeros()
    for item in baseline.values():
        for field in METRIC_FIELDS:
            backend_total[field] += item["metrics"][field]
    interface_total = _zeros()
    for item in interface.values():
        for field in METRIC_FIELDS:
            interface_total[field] += item["metrics"][field]
    diff = _diff(backend_total, interface_total)

    rows: list[dict] = []
    for key in sorted(set(baseline) | set(interface)):
        backend_row = (baseline.get(key) or {}).get("metrics") or _zeros()
        interface_row = (interface.get(key) or {}).get("metrics") or _zeros()
        row_diff = _diff(backend_row, interface_row)
        if not _has_diff(row_diff):
            continue
        name = (baseline.get(key) or {}).get("name") or (interface.get(key) or {}).get("name") or ""
        rows.append(
            {
                "key": key,
                "keyType": "product" if key_field == "product_id" else "plan",
                "name": name,
                "backend": _slim(backend_row),
                "interface": _slim(interface_row),
                "diff": row_diff,
            }
        )

    return {
        "advertiserId": adv,
        "date": day.isoformat(),
        "trigger": trigger,
        "hasBaseline": True,
        "hasInterface": interface_count > 0,
        "level": level,
        "backend": _slim(backend_total),
        "interface": _slim(interface_total),
        "diff": diff,
        "hasDiff": _has_diff(diff),
        "rows": rows,
    }


def _snapshot_today(db, advertiser_id: str, day: date, today: date):
    snapshots = db.scalars(
        select(BaselineDiffSnapshot)
        .where(
            BaselineDiffSnapshot.advertiser_id == advertiser_id,
            BaselineDiffSnapshot.stat_date == day,
        )
        .order_by(BaselineDiffSnapshot.run_at.desc())
    ).all()
    for item in snapshots:
        if item.run_at.date() == today:
            return item
    return None


def _previous_snapshot(db, advertiser_id: str, day: date, before: datetime):
    return db.scalars(
        select(BaselineDiffSnapshot)
        .where(
            BaselineDiffSnapshot.advertiser_id == advertiser_id,
            BaselineDiffSnapshot.stat_date == day,
            BaselineDiffSnapshot.run_at < before,
        )
        .order_by(BaselineDiffSnapshot.run_at.desc())
    ).first()


def _alert_kind(prev_diff: dict, curr_diff: dict) -> str | None:
    prev_nonzero = _has_diff(prev_diff or {})
    curr_nonzero = _has_diff(curr_diff or {})
    if not curr_nonzero:
        return None
    flipped = any(
        abs(float((prev_diff or {}).get(field) or 0)) > TOLERANCE
        and abs(float((curr_diff or {}).get(field) or 0)) > TOLERANCE
        and (float(prev_diff.get(field)) > 0) != (float(curr_diff.get(field)) > 0)
        for field in DIFF_FIELDS
    )
    if flipped:
        return "flip"
    if not prev_nonzero:
        return "new"
    grown = any(
        abs(float((curr_diff or {}).get(field) or 0))
        > abs(float((prev_diff or {}).get(field) or 0)) + TOLERANCE
        for field in DIFF_FIELDS
    )
    return "grow" if grown else None


def _changed_rows(prev_rows: list[dict], curr_rows: list[dict]) -> list[dict]:
    prev_map = {(item.get("keyType"), item.get("key")): item for item in prev_rows or []}
    changed: list[dict] = []
    for item in curr_rows or []:
        key = (item.get("keyType"), item.get("key"))
        previous = prev_map.get(key)
        curr_diff = item.get("diff") or {}
        prev_diff = (previous or {}).get("diff") or {}
        if previous is None and _has_diff(curr_diff):
            changed.append(item)
            continue
        if previous is None:
            continue
        if not _has_diff(prev_diff) and _has_diff(curr_diff):
            changed.append(item)
            continue
        grew = any(
            abs(float(curr_diff.get(field) or 0))
            > abs(float(prev_diff.get(field) or 0)) + TOLERANCE
            for field in DIFF_FIELDS
        )
        flipped = any(
            abs(float(prev_diff.get(field) or 0)) > TOLERANCE
            and abs(float(curr_diff.get(field) or 0)) > TOLERANCE
            and (float(prev_diff.get(field)) > 0) != (float(curr_diff.get(field)) > 0)
            for field in DIFF_FIELDS
        )
        if grew or flipped:
            changed.append(item)
    return changed


def _signed(value: float, digits: int = 2) -> str:
    number = float(value or 0)
    if abs(number) < TOLERANCE:
        return "0"
    return f"{number:+.{digits}f}"


def _alert_message(advertiser_id: str, day: date, kind: str, diff: dict) -> str:
    kind_text = {"new": "新出现差额", "grow": "差额变大", "flip": "差额方向反转"}.get(kind, "差额变化")
    order_diff = int(round(float(diff.get("settle_order_count") or 0)))
    return (
        f"{day.isoformat()} 账户 {advertiser_id} {kind_text}："
        f"整体成交 {_signed(diff.get('gmv'))}、"
        f"1h净成交 {_signed(diff.get('settle_amount'))}、"
        f"净成交单 {order_diff:+d}、"
        f"综合成本 {_signed(diff.get('cost'))}（接口 − 后台导出）"
    )


def _store_snapshot(db, result: dict, *, detect_alert: bool = True) -> tuple[BaselineDiffSnapshot, BaselineDiffAlert | None]:
    run_at = _beijing_now()
    previous = _previous_snapshot(db, result["advertiserId"], date.fromisoformat(result["date"]), run_at)
    snapshot = BaselineDiffSnapshot(
        advertiser_id=result["advertiserId"],
        stat_date=date.fromisoformat(result["date"]),
        run_at=run_at,
        level=result.get("level") or "",
        trigger=result.get("trigger") or "daily",
        has_diff=bool(result.get("hasDiff")),
        backend_json=json.dumps(result.get("backend") or {}, ensure_ascii=False),
        interface_json=json.dumps(result.get("interface") or {}, ensure_ascii=False),
        diff_json=json.dumps(result.get("diff") or {}, ensure_ascii=False),
        detail_json=json.dumps(result.get("rows") or [], ensure_ascii=False),
    )
    db.add(snapshot)
    db.flush()

    alert = None
    if detect_alert and previous is not None:
        prev_diff = json.loads(previous.diff_json or "{}")
        kind = _alert_kind(prev_diff, result.get("diff") or {})
        if kind:
            prev_rows = json.loads(previous.detail_json or "[]")
            alert = BaselineDiffAlert(
                advertiser_id=result["advertiserId"],
                stat_date=date.fromisoformat(result["date"]),
                kind=kind,
                prev_diff_json=previous.diff_json or "{}",
                curr_diff_json=json.dumps(result.get("diff") or {}, ensure_ascii=False),
                prev_backend_json=previous.backend_json or "{}",
                curr_backend_json=json.dumps(result.get("backend") or {}, ensure_ascii=False),
                prev_interface_json=previous.interface_json or "{}",
                curr_interface_json=json.dumps(result.get("interface") or {}, ensure_ascii=False),
                detail_json=json.dumps(
                    _changed_rows(prev_rows, result.get("rows") or []), ensure_ascii=False
                ),
                message=_alert_message(
                    result["advertiserId"],
                    date.fromisoformat(result["date"]),
                    kind,
                    result.get("diff") or {},
                ),
            )
            db.add(alert)
    db.commit()
    return snapshot, alert


def run_daily_compare(
    db,
    today: date | None = None,
    advertiser_ids: list[str] | None = None,
) -> dict:
    """11~50 天档每日比对；同一天同一账户只比对一次，首次只建档不告警。"""
    today = today or _beijing_today()
    summary = {
        "checked": 0,
        "snapshots": 0,
        "alerts": 0,
        "noBaseline": 0,
        "noInterface": 0,
        "skippedQuanyu": 0,
        "skippedFrozen": 0,
        "skippedDone": 0,
        "dates": [],
    }
    with _run_lock:
        for advertiser_id in _all_advertisers(db, advertiser_ids):
            for offset in range(FRESH_DAYS + 1, DYNAMIC_DAYS + 1):
                day = today - timedelta(days=offset)
                sources = _source_set(db, advertiser_id, day)
                if sources and sources <= {"quanyu"}:
                    summary["skippedQuanyu"] += 1
                    continue
                frozen = db.scalars(
                    select(BaselineFreezeState).where(
                        BaselineFreezeState.advertiser_id == advertiser_id,
                        BaselineFreezeState.stat_date == day,
                        BaselineFreezeState.status == "frozen",
                    )
                ).first()
                if frozen is not None:
                    summary["skippedFrozen"] += 1
                    continue
                if _snapshot_today(db, advertiser_id, day, today) is not None:
                    summary["skippedDone"] += 1
                    continue
                result = compare_day(db, advertiser_id, day, "daily")
                summary["checked"] += 1
                if not result["hasBaseline"]:
                    summary["noBaseline"] += 1
                    continue
                if not result.get("hasInterface"):
                    # 接口无该日快照（早于入库起点），不能用基准全额当差额
                    summary["noInterface"] += 1
                    continue
                _snapshot, alert = _store_snapshot(db, result, detect_alert=True)
                summary["snapshots"] += 1
                if alert is not None:
                    summary["alerts"] += 1
                    summary["dates"].append(day.isoformat())
    return summary


def run_freeze_check(
    db,
    today: date | None = None,
    advertiser_ids: list[str] | None = None,
) -> dict:
    """第 50 天确认：当天比对一致则累计，连续 N 次一致后冻结。

    如果当天已由每日比对写入快照，直接复用，避免重复比对与重复告警。
    """
    today = today or _beijing_today()
    candidate = today - timedelta(days=FREEZE_DAY_OFFSET)
    verify_days = max(1, int(settings.baseline_monitor_freeze_verify_days))
    auto_skip_days = max(1, int(settings.baseline_monitor_auto_skip_days))
    summary = {"candidate": candidate.isoformat(), "checked": 0, "verified": 0, "frozen": 0, "diff": 0, "alerts": 0}
    with _run_lock:
        for advertiser_id in _all_advertisers(db, advertiser_ids):
            sources = _source_set(db, advertiser_id, candidate)
            if sources and sources <= {"quanyu"}:
                continue
            state = db.scalars(
                select(BaselineFreezeState).where(
                    BaselineFreezeState.advertiser_id == advertiser_id,
                    BaselineFreezeState.stat_date == candidate,
                )
            ).first()
            if state is None:
                state = BaselineFreezeState(
                    advertiser_id=advertiser_id, stat_date=candidate, status="verifying", verified_days=0
                )
                db.add(state)
                db.flush()
            if state.status == "frozen":
                continue
            if state.last_checked_at is not None and state.last_checked_at.date() == today:
                continue
            snapshot = _snapshot_today(db, advertiser_id, candidate, today)
            if snapshot is not None:
                result = {
                    "advertiserId": advertiser_id,
                    "date": candidate.isoformat(),
                    "level": snapshot.level,
                    "backend": json.loads(snapshot.backend_json or "{}"),
                    "interface": json.loads(snapshot.interface_json or "{}"),
                    "diff": json.loads(snapshot.diff_json or "{}"),
                    "hasDiff": bool(snapshot.has_diff),
                    "rows": json.loads(snapshot.detail_json or "[]"),
                    "trigger": "freeze",
                }
            else:
                result = compare_day(db, advertiser_id, candidate, "freeze")
                if not result["hasBaseline"]:
                    state.note = "该日没有后台导出基准，无法确认"
                    db.commit()
                    continue
                if not result.get("hasInterface"):
                    state.note = "该日没有接口快照（早于入库起点），无法确认"
                    db.commit()
                    continue
                _snapshot, alert = _store_snapshot(db, result, detect_alert=True)
                if alert is not None:
                    summary["alerts"] += 1
            summary["checked"] += 1
            state.last_checked_at = _beijing_now()
            state.last_diff_json = json.dumps(result.get("diff") or {}, ensure_ascii=False)
            if result.get("hasDiff"):
                state.status = "verifying"
                state.verified_days = 0
                state.note = "比对存在差额，重新计数"
                summary["diff"] += 1
            else:
                state.verified_days = int(state.verified_days or 0) + 1
                if state.verified_days >= verify_days:
                    state.status = "frozen"
                    state.frozen_at = _beijing_now()
                    state.note = (
                        f"连续 {state.verified_days} 天与接口一致，已冻结；"
                        f"冻结满 {auto_skip_days} 天后直接读导出、不再比对"
                    )
                    summary["frozen"] += 1
                else:
                    state.status = "verified"
                    state.note = f"本次一致，连续 {state.verified_days}/{verify_days} 天"
                    summary["verified"] += 1
            db.commit()
    return summary


def _run_due() -> None:
    """定时入口：每日 04:30 比对 11~50 天档，05:00 做第 50 天冻结确认。"""
    global _last_daily_run, _last_freeze_run
    if not getattr(settings, "baseline_monitor_compare_enabled", True):
        # 观察期结束后可关闭比对，直接读导出
        return
    now = _beijing_now()
    today = now.date()
    minutes = now.hour * 60 + now.minute
    compare_at = int(settings.baseline_monitor_daily_compare_hour) * 60 + int(
        settings.baseline_monitor_daily_compare_minute
    )
    freeze_at = int(settings.baseline_monitor_freeze_hour) * 60 + int(
        settings.baseline_monitor_freeze_minute
    )
    if minutes >= compare_at and _last_daily_run != today:
        with SessionLocal() as db:
            summary = run_daily_compare(db, today)
        _last_daily_run = today
        logger.info(
            "基准差额每日比对完成：比对 %s 天，快照 %s，告警 %s，无基准 %s，全域跳过 %s，冻结跳过 %s",
            summary["checked"],
            summary["snapshots"],
            summary["alerts"],
            summary["noBaseline"],
            summary["skippedQuanyu"],
            summary["skippedFrozen"],
        )
    if minutes >= freeze_at and _last_freeze_run != today:
        with SessionLocal() as db:
            summary = run_freeze_check(db, today)
        _last_freeze_run = today
        logger.info(
            "第 50 天冻结确认完成：候选 %s，确认 %s，一致 %s，冻结 %s，仍存差额 %s，告警 %s",
            summary["candidate"],
            summary["checked"],
            summary["verified"],
            summary["frozen"],
            summary["diff"],
            summary["alerts"],
        )


def _loop() -> None:
    # 基准监控属于后台链路：走后台通道，不与前台抢配额
    limiter.mark_background()
    interval = max(300, int(settings.baseline_monitor_interval_seconds))
    while True:
        try:
            _run_due()
        except Exception:  # 定时线程不能因单轮失败退出
            logger.exception("基准差额监控定时任务失败")
        time.sleep(interval)


def start() -> dict:
    global _started
    if not getattr(settings, "baseline_monitor_enabled", True):
        return {"started": False, "reason": "BASELINE_MONITOR_ENABLED=false"}
    with _start_lock:
        if _started:
            return {"started": False, "reason": "already running"}
        threading.Thread(target=_loop, name="baseline-monitor", daemon=True).start()
        _started = True
    return {"started": True}
