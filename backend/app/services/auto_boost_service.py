"""自动追投（沙盘优先）：每 5 分钟一轮，判断本场 ROI 后把新加的素材成批追投。

规则（用户 2026-11-15 确认）：
1. add 成功但追投失败——多数是素材没过广告审核——**不重试，只做提醒**；
2. 每 5 分钟一轮，不管检出几条，把它们一起选中，按「放量追投 / 预算 100 / 时长 4 小时」
   建**一个**追投任务；
3. 日常大前提：本场 1h 净成交 ROI ≥ 直播目标 ROI × 规则 roiRatio（默认 0.9），否则只 add 不追投；
   —— 不再按直播间/店铺名做关键词系数覆盖；不同店铺差异用「按账户保存规则」解决；
4. 任务预算消耗到 50% 仍无成交 → 自动停（control_task/status/update, opt_type=DISABLE）。

阈值与系数的取值来源：
- 「本场 1h 净成交 ROI」= 本场窗口账户级 `total_order_settle_amount_for_roi2_1h` /
  `stat_cost_for_overall_roi2`，与千川大屏「整场直播」同口径（同 live_snapshot_service）；
- 「直播目标 ROI」优先取 `ad_plans.roi_goal`（计划级 roi2_goal），取不到再取账户级
  `advertisers.delivery_plan_roi_goal`（直播主计划同一设置），两者都没有就**明确报错**，
  绝不放行；
- 开关 / 系数 / 追投方式 / 预算 / 时长 / 停投比例 / 每轮上限全部读
  `live_auto_boost_settings` 配置表（前端可读可改，改动落审计），代码里只有建行时的默认值；
- 「大场活动」按 `live_big_event_windows` 日期窗口判定，命中期间只 add 不追投。

安全边界：`auto_boost_real_execute` 与 `boost_real_execute` 必须同时为 true 才会真正
调用 control_task/create；默认两者都关，本服务只写判断记录（沙盘）。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.db.session import run_write
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import AdPlan, Advertiser
from app.models.live import (
    LiveAutoBoostEvent,
    LiveAutoBoostSettingAudit,
    LiveBigEventWindow,
    LiveMaterialAddRecord,
    LiveStockBoostRun,
)
from app.schemas import BoostPreviewRequest
from app.services import boost_config_service, boost_service, live_snapshot_service, live_status_service
from app.services import material_add_service
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)
TZ_CN = timezone(timedelta(hours=8))

BOOST_MODE_DEFAULT = "scale"
CONTROL_TYPE = "live_boost"
TARGET_TYPE = "video"
MARKETING_GOAL = "LIVE_PROM_GOODS"
TASK_ACTIVE = "PROCESSING"
# 同一素材真实建单失败（非成功）最多重试次数：确定性错误修好后仍可重试，
# 未过审等持续性错误不无限循环
MAX_BOOST_ATTEMPTS = 3
# 新素材自动追投任务统一前缀（不再用计划名/「全域计划」兜底）
NAME_PREFIX = "新素材自动追投计划-"
# 平台调控任务历史回查窗口（天）与缓存时长（秒）：只看近期，够覆盖今天已建的调控任务
CONTROL_HISTORY_DAYS = 3
CONTROLLED_TTL_SECONDS = 900
# 刚 add 进计划素材列表的素材：不可能进过调控任务，直接建单，不做历史回查
JUST_ADDED_MINUTES = 10
# 我们最近真实建单成功的素材视为「追投中」，避免平台历史还没刷新时重复建单；
# 超过该窗口后，是否已被调控只以平台调控任务历史为准，本地记录不再永久排除
BOOST_INFLIGHT_MINUTES = 30
# 优先级分层：P0（不足时长直接追投）优先；P0 未命中再进 P1（两条互斥 ROI 条件）
RULE_TIER_LABELS = {
    "P0": "P0（本场不足时长，直接追投）",
    "P1": "P1（ROI 条件追投）",
}
RULE_CONDITIONS = {
    "SESSION_UNDER_MIN_HOURS": "P0 · 本场不足最短时长",
    "ROI_ABOVE": "P1-条件一 · 本场 1h 净 ROI ≥ 目标 ROI × 系数",
    "ROI_BELOW": "P1-条件二 · 本场 1h 净 ROI < 目标 ROI × 系数",
}
_CONTROLLED_CACHE: dict[tuple[str, str], dict] = {}

# 运行期规则一律走 boost_config_service（按 账户+场景 存 JSON），这里不再有默认值常量
MODE_VALUES = {"scale", "cost"}

_REQUESTS = {"n": 0}
_STATE: dict = {"lastAt": None, "lastResult": None}


def _today_cn() -> date:
    return datetime.now(TZ_CN).date()


def _real_execute() -> bool:
    return bool(settings.auto_boost_real_execute and settings.boost_real_execute)


def get_settings(db: Session, advertiser_id: str = "") -> dict:
    """取 NEW_MATERIAL 场景的生效规则（账户优先，回落全局/出厂默认）。"""
    return boost_config_service.effective(db, advertiser_id, boost_config_service.NEW_MATERIAL)["settings"]


def update_settings(
    db: Session, payload: dict, operator: str, advertiser_id: str = ""
) -> dict:
    """改 NEW_MATERIAL 规则并落审计；非法值抛 ValueError。"""
    result = boost_config_service.update(
        db, advertiser_id, boost_config_service.NEW_MATERIAL, payload, operator
    )
    return {**result["settings"], "changed": result["changed"], "source": result["source"]}


def list_audits(
    db: Session, limit: int = 50, scenario: str | None = None, advertiser_id: str | None = None
) -> list[dict]:
    return boost_config_service.list_audits(db, limit, scenario, advertiser_id)


def activity_window(
    db: Session, advertiser_id: str, today: date | None = None
) -> LiveBigEventWindow | None:
    """命中大场活动日期窗口则返回该窗口（只按日期 + 可选账户，不做其它猜测）。"""
    day = today or _today_cn()
    return db.scalars(
        select(LiveBigEventWindow)
        .where(
            LiveBigEventWindow.enabled.is_(True),
            LiveBigEventWindow.start_date <= day,
            LiveBigEventWindow.end_date >= day,
            (LiveBigEventWindow.advertiser_id == "")
            | (LiveBigEventWindow.advertiser_id == advertiser_id),
        )
        .order_by(LiveBigEventWindow.start_date.asc())
    ).first()


def serialize_window(row: LiveBigEventWindow) -> dict:
    return {
        "id": row.id,
        "advertiserId": row.advertiser_id or "",
        "startDate": row.start_date.isoformat(),
        "endDate": row.end_date.isoformat(),
        "remark": row.remark or "",
        "enabled": bool(row.enabled),
        "createdAt": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
        "updatedAt": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
    }


def _roi_target(
    db: Session, account: Advertiser, plan_id: str
) -> tuple[float | None, str]:
    plan = db.scalars(
        select(AdPlan).where(
            AdPlan.advertiser_id == account.advertiser_id, AdPlan.plan_id == plan_id
        )
    ).first()
    if plan is not None and plan.roi_goal:
        return float(plan.roi_goal), "plan.roi_goal"
    if account.delivery_plan_roi_goal:
        return float(account.delivery_plan_roi_goal), "advertiser.delivery_plan_roi_goal"
    return None, ""


def _session_roi(advertiser_id: str, token: str, session: dict) -> tuple[dict, str]:
    raw_start = session.get("startAt") or ""
    if session.get("startBasis") != "status_change" or not raw_start:
        return {}, "本场起点无法确定（状态历史不足），按规则不追投"
    try:
        started = datetime.fromisoformat(raw_start)
    except ValueError:
        return {}, f"本场起点格式异常：{raw_start}"
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    start_local = started.astimezone(TZ_CN).replace(minute=0, second=0, microsecond=0)
    end_local = datetime.now(TZ_CN).replace(tzinfo=None)
    _REQUESTS["n"] += 1
    totals, error = live_snapshot_service.account_totals_since(
        advertiser_id, token, start_local, end_local
    )
    if error or not totals:
        return {}, f"本场汇总拉取失败：{error or '无数据'}"
    cost = float(totals.get("cost") or 0)
    settle = float(totals.get("settleAmount") or 0)
    if cost <= 0:
        return {
            "cost": cost,
            "settleAmount": settle,
            "roi": None,
            "startLocal": start_local.strftime("%Y-%m-%d %H:%M"),
        }, "本场消耗为 0，无法计算净 ROI，按规则不追投"
    return {
        "cost": cost,
        "settleAmount": settle,
        "roi": round(settle / cost, 4),
        "startLocal": start_local.strftime("%Y-%m-%d %H:%M"),
    }, ""


def _session_minutes(session: dict) -> float | None:
    """本场已播分钟数：用 live_status_service 的「首次观测 DELIVERY_OK」口径；取不到返回 None。"""
    raw_start = session.get("startAt") or ""
    if session.get("startBasis") != "status_change" or not raw_start:
        return None
    try:
        started = datetime.fromisoformat(raw_start)
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    minutes = (
        datetime.now(timezone.utc) - started.astimezone(timezone.utc)
    ).total_seconds() / 60
    return max(0.0, round(minutes, 1))


def _controlled_materials(
    db: Session, advertiser_id: str, plan_id: str
) -> tuple[dict[str, str], str]:
    """平台侧调控任务历史近 CONTROL_HISTORY_DAYS 天内出现过的素材 → 「任务名(taskId)」。

    以平台记录为准（含人工追投、历史自动追投、暂停/结束任务），不看本地流水；
    按计划维度查询，窗口只取近期，降低接口请求量。
    历史查不全时返回错误，调用方只跳过需要回查的素材，不当作「从未调控」直接追投。
    """
    key = (str(advertiser_id), str(plan_id))
    cached = _CONTROLLED_CACHE.get(key)
    if cached and time.time() - cached["at"] < CONTROLLED_TTL_SECONDS:
        return cached["map"], ""
    token = mbs._access_token(db)
    if not token:
        return {}, "缺少千川 access_token，无法回查调控任务历史"
    source = get_metrics_source(db)
    result = source.fetch_control_task_history(
        advertiser_id, plan_id, MARKETING_GOAL, days=CONTROL_HISTORY_DAYS
    )
    if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
        return {}, result.get("message") or "调控任务历史回查失败"
    mapping: dict[str, str] = {}
    for item in (result.get("data") or {}).get("items") or []:
        label = f"{item.get('name') or '未命名任务'}({item.get('taskId')})"
        for material_id in item.get("materialIds") or []:
            mapping.setdefault(str(material_id), label)
    _CONTROLLED_CACHE[key] = {"at": time.time(), "map": mapping}
    return mapping, ""


def _boost_events(db: Session, advertiser_id: str, plan_id: str) -> list[LiveAutoBoostEvent]:
    return list(
        db.scalars(
            select(LiveAutoBoostEvent)
            .where(
                LiveAutoBoostEvent.advertiser_id == advertiser_id,
                LiveAutoBoostEvent.plan_id == plan_id,
                LiveAutoBoostEvent.action == "boost",
                LiveAutoBoostEvent.scenario == boost_config_service.NEW_MATERIAL,
            )
            .order_by(LiveAutoBoostEvent.id.asc())
        ).all()
    )


def _handled_material_ids(
    db: Session, advertiser_id: str, plan_id: str
) -> tuple[set[str], set[str], dict[str, int]]:
    """返回 (追投中的素材, 沙盘已演练过的素材, 各素材真实建单失败次数)。

    「追投中」只算最近 BOOST_INFLIGHT_MINUTES 分钟内真实建单成功的素材，用于
    避免平台调控任务历史还没刷新时重复建单；窗口之外不再本地永久排除，素材是否
    已被调控以平台调控任务历史为准（状态变化过的唯一证据）。
    建单失败不记「已处理」，下一轮可重试，但同一素材最多重试 MAX_BOOST_ATTEMPTS 次。
    """
    inflight: set[str] = set()
    sandbox: set[str] = set()
    failed: dict[str, int] = {}
    cutoff = utcnow() - timedelta(minutes=BOOST_INFLIGHT_MINUTES)
    for event in _boost_events(db, advertiser_id, plan_id):
        try:
            ids = {str(item) for item in json.loads(event.material_ids or "[]")}
        except ValueError:
            continue
        if event.real_execute and event.decision == "boost_ok":
            if event.created_at and event.created_at >= cutoff:
                inflight |= ids
        elif event.real_execute and (
            event.decision == "boost_failed"
            or (event.decision == "blocked" and event.reason_code == "BOOST_NO_CALL")
        ):
            # 建单失败、或平台对这批素材根本没有可执行请求（预览为空）都计入重试次数，
            # 避免每轮空转；达到 MAX_BOOST_ATTEMPTS 后不再重试
            for material_id in ids:
                failed[material_id] = failed.get(material_id, 0) + 1
        elif event.decision == "boost_sandbox":
            sandbox |= ids
    return inflight, sandbox, failed


def _blocked_candidates(
    db: Session, advertiser_id: str, plan_id: str
) -> tuple[str, list[str], str]:
    """今日已 add 但本轮没有任何落点的素材：返回明确原因码，便于事后追查。

    这些素材被 _candidate_rows 过滤掉（追投中 / 建单失败达上限 / 沙盘已演练），
    本轮不会再产生 boost 事件，必须落一条 judge 流水说明原因，不能静默跳过。
    """
    rows = db.scalars(
        select(LiveMaterialAddRecord)
        .where(
            LiveMaterialAddRecord.advertiser_id == advertiser_id,
            LiveMaterialAddRecord.plan_id == plan_id,
            LiveMaterialAddRecord.ok.is_(True),
            LiveMaterialAddRecord.stat_date == _today_cn(),
        )
        .order_by(LiveMaterialAddRecord.added_at.asc())
    ).all()
    ids = [str(row.material_id) for row in rows if row.material_id]
    if not ids:
        return "", [], ""
    inflight, sandbox, failed = _handled_material_ids(db, advertiser_id, plan_id)
    hit = [m for m in ids if m in inflight]
    if hit:
        return (
            "MATERIAL_BOOST_IN_FLIGHT",
            hit,
            f"{len(hit)} 条素材已在追投任务中，等待平台执行结果",
        )
    hit = [m for m in ids if failed.get(m, 0) >= MAX_BOOST_ATTEMPTS]
    if hit:
        return (
            "MATERIAL_BOOST_FAILED_MAX",
            hit,
            f"{len(hit)} 条素材建单已连续失败 {MAX_BOOST_ATTEMPTS} 次，需人工处理",
        )
    hit = [m for m in ids if m in sandbox]
    if hit:
        return (
            "MATERIAL_SANDBOX_ONLY",
            hit,
            f"{len(hit)} 条素材仅在沙盘演练过，真实执行前不重复建单",
        )
    return "", [], ""


def _recent_boosted_ids(
    db: Session, advertiser_id: str, plan_id: str, hours: int = 24
) -> set[str]:
    """本地近 hours 小时真实建单成功过的素材（仅用于校验平台历史是否完整）。"""
    cutoff = utcnow() - timedelta(hours=hours)
    ids: set[str] = set()
    for event in _boost_events(db, advertiser_id, plan_id):
        if not (event.real_execute and event.decision == "boost_ok"):
            continue
        if not event.created_at or event.created_at < cutoff:
            continue
        try:
            ids |= {str(item) for item in json.loads(event.material_ids or "[]")}
        except ValueError:
            continue
    return ids


def _candidate_rows(
    db: Session, advertiser_id: str, plan_id: str
) -> list[LiveMaterialAddRecord]:
    """今日 add 成功、且还没被我们最近建单过的素材（带 added_at 判断是否刚入池）。"""
    rows = db.scalars(
        select(LiveMaterialAddRecord)
        .where(
            LiveMaterialAddRecord.advertiser_id == advertiser_id,
            LiveMaterialAddRecord.plan_id == plan_id,
            LiveMaterialAddRecord.ok.is_(True),
            LiveMaterialAddRecord.stat_date == _today_cn(),
        )
        .order_by(LiveMaterialAddRecord.added_at.asc())
    ).all()
    inflight, sandbox, failed = _handled_material_ids(db, advertiser_id, plan_id)
    skip = set(inflight)
    if not _real_execute():
        skip |= sandbox
    picked: list[LiveMaterialAddRecord] = []
    seen: set[str] = set()
    for row in rows:
        material_id = str(row.material_id or "").strip()
        if not material_id or material_id in skip or material_id in seen:
            continue
        if failed.get(material_id, 0) >= MAX_BOOST_ATTEMPTS:
            continue
        seen.add(material_id)
        picked.append(row)
    return picked


def _candidates(db: Session, advertiser_id: str, plan_id: str) -> list[str]:
    return [str(row.material_id) for row in _candidate_rows(db, advertiser_id, plan_id)]


def _split_controllable(
    material_ids: list[str], allowed: set[str]
) -> tuple[list[str], list[str]]:
    """逐条对照当轮可调控集合：返回 (可提交素材, 需剔除素材)，保持原顺序。"""
    kept: list[str] = []
    dropped: list[str] = []
    for material_id in material_ids:
        (kept if str(material_id) in allowed else dropped).append(str(material_id))
    return kept, dropped



def _last_event(
    db: Session, advertiser_id: str, plan_id: str, action: str, scenario: str = "NEW_MATERIAL"
) -> LiveAutoBoostEvent | None:
    return db.scalars(
        select(LiveAutoBoostEvent)
        .where(
            LiveAutoBoostEvent.advertiser_id == advertiser_id,
            LiveAutoBoostEvent.plan_id == plan_id,
            LiveAutoBoostEvent.action == action,
            LiveAutoBoostEvent.scenario == scenario,
        )
        .order_by(LiveAutoBoostEvent.id.desc())
    ).first()


def _save(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    *,
    action: str,
    decision: str,
    reason_code: str,
    reason: str,
    snapshot: dict | None = None,
    material_ids: list[str] | None = None,
    task_id: str = "",
    budget: float | None = None,
    duration_hours: float | None = None,
    cost: float | None = None,
    order_count: int | None = None,
    ok: bool = False,
    code: int | None = None,
    message: str = "",
    dedupe: bool = False,
    scenario: str = "NEW_MATERIAL",
    tier: str = "",
    condition: str = "",
) -> LiveAutoBoostEvent:
    """落库一条追投事件；dedupe=True 时与上一条同 action 结论相同则跳过。"""
    snapshot = snapshot or {}
    if dedupe:
        last = _last_event(db, advertiser_id, plan_id, action, scenario)
        if (
            last is not None
            and last.decision == decision
            and last.reason_code == reason_code
            and (last.rule_tier or "") == (tier or "")
            and (last.rule_condition or "") == (condition or "")
            and (last.material_ids or "[]") == json.dumps(material_ids or [], ensure_ascii=False)
            and (last.session_start_at or "") == str(snapshot.get("sessionStartAt") or "")
        ):
            return last
    row: LiveAutoBoostEvent | None = None

    def _apply() -> None:
        nonlocal row
        row = LiveAutoBoostEvent(
            advertiser_id=advertiser_id,
            scenario=scenario,
            plan_id=plan_id,
            stat_date=_today_cn(),
            session_start_at=str(snapshot.get("sessionStartAt") or ""),
            action=action,
            decision=decision,
            reason_code=reason_code,
            reason=(reason or "")[:500],
            rule_tier=tier or "",
            rule_condition=condition or "",
            session_roi=snapshot.get("roi"),
            target_roi=snapshot.get("targetRoi"),
            roi_ratio=snapshot.get("ratio"),
            threshold_roi=snapshot.get("threshold"),
            roi_source=snapshot.get("roiSource") or "",
            material_ids=json.dumps(material_ids or [], ensure_ascii=False),
            material_count=len(material_ids or []),
            task_id=task_id,
            budget=budget,
            duration_hours=duration_hours,
            cost=cost,
            order_count=order_count,
            real_execute=_real_execute(),
            ok=ok,
            code=code,
            message=(message or "")[:500],
            created_at=utcnow(),
        )
        db.add(row)

    if not run_write(db, _apply, label=f"自动追投流水 {action}/{decision}"):
        return None
    return row


def _stop_monitor(
    db: Session,
    account: Advertiser,
    plan_id: str,
    token: str,
    summary: dict,
    cfg: dict,
) -> None:
    """预算消耗到配置比例仍无成交 → 自动停；只管我们自己建的追投任务。"""

    def _stop_ratio(event: LiveAutoBoostEvent) -> float:
        """停投线跟着建单时命中的那一块走（三块可各配各的）。"""
        if event.rule_tier == "P0":
            block = cfg.get("p0") or {}
        elif event.rule_condition == "ROI_ABOVE":
            block = cfg.get("p1High") or {}
        elif event.rule_condition == "ROI_BELOW":
            block = cfg.get("p1Low") or {}
        else:
            block = {}
        return float(block.get("stopCostRatio") or cfg.get("stopCostRatio") or 0.5)

    events = _boost_events(db, account.advertiser_id, plan_id)
    stop_ratios = {
        event.task_id: _stop_ratio(event) for event in events if event.task_id
    }
    owned: dict[str, str] = {
        event.task_id: event.task_id for event in events if event.task_id and event.ok
    }
    # 存量素材筛选追投建的包同样纳入停投监控（预算 200 / 5h，消耗过半无成交就停）
    for stock_run in db.scalars(
        select(LiveStockBoostRun).where(
            LiveStockBoostRun.advertiser_id == account.advertiser_id,
            LiveStockBoostRun.plan_id == plan_id,
        )
    ).all():
        try:
            stock_packages = json.loads(stock_run.packages or "[]")
        except ValueError:
            continue
        for package in stock_packages:
            stock_task_id = str(package.get("taskId") or "")
            if stock_task_id and package.get("ok"):
                owned[stock_task_id] = stock_task_id
    # create 接口不回 task_id / 列表有延迟 → 这些事件没绑上任务，停投监控看不到它们
    unbound = [e for e in events if e.ok and not e.task_id and e.decision == "boost_ok"]
    if not owned and not unbound:
        return
    stopped = {
        event.task_id
        for event in db.scalars(
            select(LiveAutoBoostEvent).where(
                LiveAutoBoostEvent.advertiser_id == account.advertiser_id,
                LiveAutoBoostEvent.action == "stop",
            )
        ).all()
        if event.task_id
    }
    source = get_metrics_source(db)
    _REQUESTS["n"] += 1
    result = source.fetch_control_tasks_with_metrics(
        account.advertiser_id, plan_id, MARKETING_GOAL
    )
    if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
        summary["errors"].append(f"{account.advertiser_id}: 追投任务查询失败 {result.get('message')}")
        return
    items = (result.get("data") or {}).get("items") or []
    # 用同一次查询把没认领的任务补绑上，找回停投监控（真实花钱却停不掉是最大风险）
    for event in unbound:
        try:
            wanted = {str(value) for value in json.loads(event.material_ids or "[]")}
        except ValueError:
            continue
        best_id, best_score = "", 0
        for item in items:
            candidate = str(item.get("taskId") or "")
            if not candidate or candidate in owned:
                continue
            score = len(wanted & {str(value) for value in item.get("materialIds") or []})
            if score > best_score:
                best_id, best_score = candidate, score
        if best_id:
            owned[best_id] = best_id

            def _apply(event=event, best_id=best_id) -> None:
                event.task_id = best_id

            run_write(db, _apply, label=f"追投任务回填 task_id {account.advertiser_id}")
            logger.info("追投任务回填 task_id：事件 %s → %s", event.id, best_id)
    for task in items:
        task_id = str(task.get("taskId") or "")
        if task_id not in owned or task_id in stopped:
            continue
        metrics = task.get("metrics") or {}
        try:
            cost = float(metrics.get("stat_cost_for_roi2_assist") or 0)
            orders = int(metrics.get("total_pay_order_count_for_roi2_assist") or 0)
        except (TypeError, ValueError):
            continue
        budget = task.get("budget")
        try:
            budget_value = float(budget) if budget is not None else 0.0
        except (TypeError, ValueError):
            budget_value = 0.0
        stop_ratio = stop_ratios.get(task_id, 0.5)
        if budget_value <= 0 or cost < budget_value * stop_ratio or orders > 0:
            continue
        reason = (
            f"任务 {task_id} 预算 {budget_value:g} 元已消耗 {cost:.2f} 元"
            f"（≥{int(stop_ratio * 100)}%），成交 {orders} 单，触发自动停投"
        )
        if not _real_execute():
            _save(
                db,
                account.advertiser_id,
                plan_id,
                action="stop",
                decision="stop_sandbox",
                reason_code="STOP_SANDBOX",
                reason=reason,
                task_id=task_id,
                budget=budget_value,
                cost=cost,
                order_count=orders,
                message="沙盘模式：未调用 control_task/status/update",
            )
            summary["stopped"] += 1
            continue
        _REQUESTS["n"] += 1
        res = source.update_control_tasks_status(account.advertiser_id, [task_id], "DISABLE")
        ok = res.get("status") == SourceStatus.OK
        _save(
            db,
            account.advertiser_id,
            plan_id,
            action="stop",
            decision="stop_ok" if ok else "stop_failed",
            reason_code="STOP_OK" if ok else "STOP_FAILED",
            reason=reason,
            task_id=task_id,
            budget=budget_value,
            cost=cost,
            order_count=orders,
            ok=ok,
            code=res.get("code"),
            message=str(res.get("message") or ""),
        )
        summary["stopped" if ok else "stopFailed"] += 1


def _bind_created_task(
    source, advertiser_id: str, plan_id: str, material_ids: list[str]
) -> str:
    """create 接口不回 task_id：用调控任务列表把刚建的任务认回来。

    停投监控（消耗 50% 无成交自动停）完全依赖 task_id，认不回来就等于任务失控。
    平台可能只收下部分素材（实测 3 条只进 2 条），所以按「10 分钟内创建 + 素材有交集」
    取交集最大的新任务，不要求完全覆盖。
    """
    _REQUESTS["n"] += 1
    try:
        result = source.fetch_control_tasks_with_metrics(
            advertiser_id, plan_id, MARKETING_GOAL
        )
    except Exception:
        return ""
    wanted = {str(value) for value in material_ids}
    if not wanted:
        return ""
    cutoff = datetime.now(TZ_CN).replace(tzinfo=None) - timedelta(minutes=10)
    best_id, best_score = "", 0
    for item in (result.get("data") or {}).get("items") or []:
        raw_created = str(item.get("createTime") or "")
        try:
            created = datetime.strptime(raw_created, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if created < cutoff:
            continue
        score = len(wanted & {str(value) for value in item.get("materialIds") or []})
        if score > best_score:
            best_id, best_score = str(item.get("taskId") or ""), score
    return best_id


def _run_target(
    db: Session, target: dict, token: str, summary: dict, cfg: dict
) -> dict:
    advertiser_id = str(target["advertiserId"])
    plan_id = str(target["planId"])
    # 追投方式 / 预算 / 时长 / 停投线等参数不在这里取：先判优先级，
    # 命中 P0 / P1-条件一 / P1-条件二 后用对应那块的参数执行（见下方 tier_cfg）
    out = {
        "advertiserId": advertiser_id,
        "planId": plan_id,
        "sessionLive": False,
        "candidates": 0,
        "sessionRoi": None,
        "targetRoi": None,
        "ratio": None,
        "threshold": None,
        "roiSource": "",
        "decision": "",
        "reasonCode": "",
        "reason": "",
        "ruleTier": "",
        "ruleCondition": "",
    }
    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
    ).first()
    if account is None:
        out.update(decision="skip", reasonCode="ACCOUNT_MISSING", reason="账户不存在")
        return out
    window = activity_window(db, advertiser_id)
    if window is not None:
        reason = (
            f"大场活动期间（{window.start_date.isoformat()} ~ {window.end_date.isoformat()}"
            f"{'，' + window.remark if window.remark else ''}），只 add 不追投"
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="ACTIVITY_WINDOW",
            reason=reason,
            dedupe=True,
        )
        out.update(decision="skip", reasonCode="ACTIVITY_WINDOW", reason=reason)
        return out

    session = live_status_service.resolve_session(db, advertiser_id)
    out["sessionLive"] = bool(session.get("isLive"))
    snapshot = {"sessionStartAt": session.get("startAt") or ""}
    if not session.get("isLive"):
        # 未开播不写库，避免整天刷 judge 行
        out.update(decision="skip", reasonCode="NOT_LIVE", reason="当前未开播")
        return out

    # 优先级分层：P0 只有「时长门槛」一个条件，优先判定；P0 未命中才进 P1
    p0_cfg = cfg.get("p0") or {}
    p1_high_cfg = cfg.get("p1High") or {}
    p1_low_cfg = cfg.get("p1Low") or {}
    min_session_hours = float(p0_cfg.get("minSessionHours") or 2)
    session_minutes = _session_minutes(session)
    out["sessionMinutes"] = session_minutes
    p0_hit = (
        bool(p0_cfg.get("enabled", True))
        and session_minutes is not None
        and session_minutes < min_session_hours * 60
    )
    out["roiSkippedByDuration"] = p0_hit

    target_roi, roi_source = _roi_target(db, account, plan_id)
    ratio_high = float(p1_high_cfg.get("roiRatio") or 0.9)
    ratio_low = float(p1_low_cfg.get("roiRatio") or 0.9)
    rows = _candidate_rows(db, advertiser_id, plan_id)
    all_material_ids = [str(row.material_id) for row in rows]
    # 刚 add 进计划素材列表的素材不可能进过调控任务：直接建单，不做历史回查
    fresh_cutoff = utcnow() - timedelta(minutes=JUST_ADDED_MINUTES)
    fresh_ids = {
        str(row.material_id)
        for row in rows
        if row.added_at and row.added_at >= fresh_cutoff
    }
    older_ids = [m for m in all_material_ids if m not in fresh_ids]
    # 平台侧去重只看近期：只有出现在调控任务历史里（人工/历史自动都算）才排除，
    # 这代表素材状态被改过；因经营判断没追投的素材不在日志里，仍可追投
    controlled: dict[str, str] = {}
    history_error = ""
    if older_ids:
        controlled, history_error = _controlled_materials(db, advertiser_id, plan_id)
        if not history_error and not controlled:
            # 平台历史返回空但本地近 24h 确实建过单 → 回查不完整，不能当作「从未调控」
            clash = [m for m in older_ids if m in _recent_boosted_ids(db, advertiser_id, plan_id)]
            if clash:
                history_error = (
                    "调控任务历史返回空，但本地近 24 小时有建单记录，判定回查结果不完整"
                )
    unverified: list[str] = []
    if history_error:
        # 只跳过需要回查的这一批素材，其余（刚入池的）照常追投
        unverified = list(older_ids)
        reason = (
            f"调控任务历史回查失败，无法确认 {len(unverified)} 条素材是否已被调控，"
            f"本轮仅跳过这批素材：{history_error}"
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="BOOST_HISTORY_UNAVAILABLE",
            reason=reason,
            snapshot=snapshot,
            material_ids=unverified,
            dedupe=True,
        )
        out["unverified"] = unverified[:20]
        out["unverifiedDetail"] = reason
    pool = [m for m in all_material_ids if m not in set(unverified)]
    already_controlled = [m for m in pool if m in controlled]
    detail = ""
    if already_controlled:
        pool = [m for m in pool if m not in controlled]
        detail = "；".join(
            f"{material_id} 已在「{controlled[material_id]}」"
            for material_id in already_controlled[:5]
        )
        if len(already_controlled) > 5:
            detail += f" 等 {len(already_controlled)} 条"
        out["alreadyControlled"] = already_controlled[:20]
        out["alreadyControlledDetail"] = detail
    out["controlledSkipped"] = len(already_controlled)
    out["unverifiedSkipped"] = len(unverified)
    all_material_ids = pool
    out["candidates"] = len(all_material_ids)
    out["roiSource"] = roi_source
    if target_roi is not None:
        out["targetRoi"] = target_roi

    if not all_material_ids and already_controlled:
        reason = (
            f"今日新增素材 {len(already_controlled)} 条均已在调控任务中，不重复追投：{detail}"
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="MATERIAL_ALREADY_CONTROLLED",
            reason=reason,
            snapshot=snapshot,
            material_ids=already_controlled,
            dedupe=True,
        )
        out.update(decision="skip", reasonCode="MATERIAL_ALREADY_CONTROLLED", reason=reason)
        return out

    if not all_material_ids and unverified:
        reason = (
            f"调控任务历史回查失败，{len(unverified)} 条待追投素材本轮无法确认是否已被调控，"
            f"已跳过：{history_error}"
        )
        out.update(decision="skip", reasonCode="BOOST_HISTORY_UNAVAILABLE", reason=reason)
        return out

    if already_controlled:
        # 部分素材已在平台调控任务里：单独记一行，便于流水核对被跳过的素材
        skip_reason = (
            f"今日新增素材 {len(already_controlled)} 条已在调控任务中，跳过不重复追投：{detail}"
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="MATERIAL_ALREADY_CONTROLLED",
            reason=skip_reason,
            snapshot=snapshot,
            material_ids=already_controlled,
            dedupe=True,
        )


    # ---------------- 优先级判定：先 P0，P0 未命中再进 P1 的两条互斥条件 ----------------
    tier = ""
    condition = ""
    tier_cfg: dict = {}
    boost_reason_code = ""
    if p0_hit:
        # P0：本场不足最短时长，不做 ROI 判定，按 P0 自己的追投方式执行
        tier, condition, tier_cfg = "P0", "SESSION_UNDER_MIN_HOURS", p0_cfg
        basis = (
            f"命中 P0（第一优先级）：本场已播 {session_minutes:.0f} 分钟 < "
            f"{min_session_hours:g} 小时（P0 时长门槛可配），不做 ROI 判定，按 P0 的追投方式执行"
        )
        snapshot.update({"roiSource": f"p0_session_under_{min_session_hours:g}h"})
        if not all_material_ids:
            gap_code, gap_ids, gap_text = _blocked_candidates(db, advertiser_id, plan_id)
            if gap_code:
                reason = f"{basis}；本轮无落点：{gap_text}"
                reason_code = gap_code
            else:
                reason = f"{basis}；今日没有待追投的新素材"
                reason_code = "P0_NO_CANDIDATES"
            _save(
                db,
                advertiser_id,
                plan_id,
                action="judge",
                decision="skip",
                reason_code=reason_code,
                reason=reason,
                snapshot=snapshot,
                material_ids=gap_ids or None,
                dedupe=True,
                tier=tier,
                condition=condition,
            )
            out.update(
                decision="skip",
                reasonCode=reason_code,
                reason=reason,
                ruleTier=tier,
                ruleCondition=condition,
            )
            if gap_ids:
                out["gapMaterialIds"] = gap_ids[:20]
            return out
        boost_reason_code = "P0_BOOST"
    else:
        roi_info, roi_error = _session_roi(advertiser_id, token, session)
        if roi_info:
            out["sessionRoi"] = roi_info.get("roi")
        if roi_error:
            _save(
                db,
                advertiser_id,
                plan_id,
                action="judge",
                decision="skip",
                reason_code="ROI_UNAVAILABLE",
                reason=roi_error,
                snapshot={**snapshot, "targetRoi": target_roi, "roiHigh": ratio_high,
                          "roiLow": ratio_low, "roiSource": roi_source},
                dedupe=True,
                tier="P1",
                condition="ROI_UNAVAILABLE",
            )
            out.update(
                decision="skip",
                reasonCode="ROI_UNAVAILABLE",
                reason=roi_error,
                ruleTier="P1",
                ruleCondition="ROI_UNAVAILABLE",
            )
            return out
        if target_roi is None:
            reason = "计划目标 ROI 未配置（ad_plans.roi_goal 与账户直播目标均为空），P1 两条条件都无法判定，本轮不追投"
            _save(
                db,
                advertiser_id,
                plan_id,
                action="judge",
                decision="skip",
                reason_code="ROI_TARGET_MISSING",
                reason=reason,
                snapshot={**snapshot, "roiHigh": ratio_high, "roiLow": ratio_low,
                          "roiSource": "missing"},
                dedupe=True,
                tier="P1",
                condition="ROI_TARGET_MISSING",
            )
            out.update(
                decision="skip",
                reasonCode="ROI_TARGET_MISSING",
                reason=reason,
                ruleTier="P1",
                ruleCondition="ROI_TARGET_MISSING",
            )
            return out

        session_roi = float(roi_info.get("roi") or 0)
        threshold_high = target_roi * ratio_high
        threshold_low = target_roi * ratio_low
        snapshot.update(
            {"roi": session_roi, "targetRoi": target_roi, "roiHigh": ratio_high,
             "roiLow": ratio_low, "roiSource": roi_source,
             "threshold": round(threshold_high, 4),
             "thresholdHigh": round(threshold_high, 4),
             "thresholdLow": round(threshold_low, 4)}
        )
        out["sessionRoi"] = session_roi
        out["thresholdHigh"] = round(threshold_high, 4)
        out["thresholdLow"] = round(threshold_low, 4)
        basis = (
            f"本场 1h 净 ROI {session_roi:.2f}；P1-条件一阈值 {threshold_high:.2f}"
            f"（目标 {target_roi:g} × {ratio_high:g}），P1-条件二阈值 {threshold_low:.2f}"
            f"（目标 {target_roi:g} × {ratio_low:g}），本场消耗 {roi_info.get('cost', 0):.2f}"
            f" / 净成交 {roi_info.get('settleAmount', 0):.2f}"
        )
        if session_roi >= threshold_high:
            # 条件一：ROI ≥ 阈值；与条件二互斥，命中后不再判条件二
            tier, condition, tier_cfg = "P1", "ROI_ABOVE", p1_high_cfg
            out["ratio"], out["threshold"] = ratio_high, round(threshold_high, 4)
            if not p1_high_cfg.get("enabled", True):
                reason = f"命中 P1-条件一（ROI ≥ 阈值），但该块已停用，本轮不追投：{basis}"
                _save(
                    db,
                    advertiser_id,
                    plan_id,
                    action="judge",
                    decision="skip",
                    reason_code="P1_HIGH_DISABLED",
                    reason=reason,
                    snapshot=snapshot,
                    material_ids=all_material_ids,
                    dedupe=True,
                    tier=tier,
                    condition=condition,
                )
                out.update(
                    decision="skip",
                    reasonCode="P1_HIGH_DISABLED",
                    reason=reason,
                    ruleTier=tier,
                    ruleCondition=condition,
                )
                return out
            boost_reason_code = "P1_HIGH_BOOST"
        elif session_roi < threshold_low:
            # 条件二：ROI < 阈值；与条件一互斥
            tier, condition, tier_cfg = "P1", "ROI_BELOW", p1_low_cfg
            out["ratio"], out["threshold"] = ratio_low, round(threshold_low, 4)
            if not p1_low_cfg.get("enabled", True):
                reason = f"命中 P1-条件二（ROI < 阈值），但该块已停用，本轮不追投：{basis}"
                _save(
                    db,
                    advertiser_id,
                    plan_id,
                    action="judge",
                    decision="skip",
                    reason_code="P1_LOW_DISABLED",
                    reason=reason,
                    snapshot=snapshot,
                    material_ids=all_material_ids,
                    dedupe=True,
                    tier=tier,
                    condition=condition,
                )
                out.update(
                    decision="skip",
                    reasonCode="P1_LOW_DISABLED",
                    reason=reason,
                    ruleTier=tier,
                    ruleCondition=condition,
                )
                return out
            boost_reason_code = "P1_LOW_BOOST"
        else:
            # 两条系数配得不一样时会出现空档：两个条件都不满足，本轮不追投
            tier, condition = "P1", "ROI_NO_MATCH"
            reason = (
                f"P0 未命中，ROI 落在 P1 两条条件之间的空档（条件一 ≥ {threshold_high:.2f}、"
                f"条件二 < {threshold_low:.2f}），本轮不追投：{basis}；"
                f"今日待追投素材 {len(all_material_ids)} 条"
            )
            _save(
                db,
                advertiser_id,
                plan_id,
                action="judge",
                decision="skip",
                reason_code="ROI_NO_MATCH",
                reason=reason,
                snapshot=snapshot,
                material_ids=all_material_ids,
                dedupe=True,
                tier=tier,
                condition=condition,
            )
            out.update(
                decision="skip",
                reasonCode="ROI_NO_MATCH",
                reason=reason,
                ruleTier=tier,
                ruleCondition=condition,
            )
            return out

    # 命中块决定本轮追投方式与可调控项（三块互不影响）
    budget = float(tier_cfg.get("budget") or 100)
    duration_hours = float(tier_cfg.get("durationHours") or 4)
    boost_mode = str(tier_cfg.get("boostMode") or BOOST_MODE_DEFAULT)
    # 控成本优化目标二选一：净成交ROI目标优先，其次成交出价
    cost_roi_target = tier_cfg.get("costRoiTarget")
    cost_bid = tier_cfg.get("costBid")
    if boost_mode == "cost":
        run_mode = "roi" if cost_roi_target else "cost"
        target_value = cost_roi_target if cost_roi_target else cost_bid
    else:
        run_mode = "scale"
        target_value = None
    max_per_round = min(
        int(tier_cfg.get("maxMaterialsPerRound") or boost_service.MAX_MATERIALS),
        boost_service.MAX_MATERIALS,
    )
    material_ids = all_material_ids[:max_per_round]
    overflow = len(all_material_ids) - len(material_ids)
    if overflow > 0:
        basis += f"；本轮上限 {max_per_round} 条，另有 {overflow} 条留到下一轮"
    out["ruleTier"] = tier
    out["ruleCondition"] = condition
    out["boostMode"] = boost_mode
    out["budget"] = budget
    out["durationHours"] = duration_hours

    if not all_material_ids:
        gap_code, gap_ids, gap_text = _blocked_candidates(db, advertiser_id, plan_id)
        tier_lead = f"命中 {RULE_TIER_LABELS.get(tier, tier)}"
        if gap_code:
            reason = f"{tier_lead}；本轮无落点：{gap_text}"
            reason_code = gap_code
        else:
            reason = f"{tier_lead}，但今日没有待追投的新素材：{basis}"
            reason_code = "NO_CANDIDATES"
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code=reason_code,
            reason=reason,
            snapshot=snapshot,
            material_ids=gap_ids or None,
            dedupe=True,
            tier=tier,
            condition=condition,
        )
        out.update(
            decision="skip",
            reasonCode=reason_code,
            reason=reason,
            ruleTier=tier,
            ruleCondition=condition,
        )
        if gap_ids:
            out["gapMaterialIds"] = gap_ids[:20]
        return out
    plan_name = db.scalars(
        select(AdPlan.name).where(
            AdPlan.advertiser_id == advertiser_id, AdPlan.plan_id == plan_id
        )
    ).first() or ""
    lead = f"命中 {RULE_TIER_LABELS.get(tier, tier)}（{basis}）"

    # 提交前逐条校验：用「当轮新鲜」的可调控集合，而不是 5 分钟滞后的素材池。
    # 一条智选/跨业务域素材不能拖死整批：非法素材单独剔除并落流水，合法素材照常建单。
    # 被剔除的素材不累计失败次数，下一轮平台清单刷新后仍会重新参与（刚 add 的素材自愈）。
    fresh_allowed, fresh_error = mbs.live_plan_material_ids(db, advertiser_id, fresh=True)
    if fresh_error:
        reason = f"{lead}，但无法获取当轮可调控素材集合，本轮不提交：{fresh_error}"
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="BOOST_DOMAIN_UNAVAILABLE",
            reason=reason,
            snapshot=snapshot,
            material_ids=material_ids,
            dedupe=True,
            tier=tier,
            condition=condition,
        )
        out.update(
            decision="skip",
            reasonCode="BOOST_DOMAIN_UNAVAILABLE",
            reason=reason,
            ruleTier=tier,
            ruleCondition=condition,
        )
        return out
    kept, dropped = _split_controllable(material_ids, fresh_allowed)
    if dropped:
        drop_reason = (
            f"{lead}；{len(dropped)} 条素材不在当轮可调控集合，已单独剔除："
            + "、".join(dropped[:5])
            + (f" 等 {len(dropped)} 条" if len(dropped) > 5 else "")
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="MATERIAL_NOT_CONTROLLABLE",
            reason=drop_reason,
            snapshot=snapshot,
            material_ids=dropped,
            dedupe=True,
            tier=tier,
            condition=condition,
        )
        out["droppedMaterials"] = dropped[:20]
        out["droppedReason"] = "MATERIAL_NOT_CONTROLLABLE"
        summary["dropped"] += len(dropped)
        logger.info(
            "自动追投剔除不可调控素材 %s：%s", advertiser_id, dropped
        )
    if not kept:
        reason = (
            f"{lead}；本轮候选 {len(material_ids)} 条均不在当轮可调控集合"
            "（智选商品/跨业务域等素材不能追投），本轮不提交"
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="judge",
            decision="skip",
            reason_code="MATERIAL_NOT_CONTROLLABLE",
            reason=reason,
            snapshot=snapshot,
            material_ids=material_ids,
            dedupe=True,
            tier=tier,
            condition=condition,
        )
        out.update(
            decision="skip",
            reasonCode="MATERIAL_NOT_CONTROLLABLE",
            reason=reason,
            ruleTier=tier,
            ruleCondition=condition,
        )
        return out
    if len(kept) != len(material_ids):
        material_ids = kept
        out["candidates"] = len(material_ids)
    payload = BoostPreviewRequest(
        advertiserId=advertiser_id,
        materialIds=material_ids,
        mode=run_mode,
        budget=budget,
        duration=duration_hours,
        targetValue=target_value,
        controlType=CONTROL_TYPE,
        targetType=TARGET_TYPE,
        planId=plan_id,
        planName=plan_name or "",
        audience=tier_cfg.get("audience"),
        namePrefix=NAME_PREFIX,
    )
    try:
        preview = boost_service.build_preview(
            db, payload, allowed_material_ids=fresh_allowed
        )
    except Exception as exc:  # 校验接口抛错也要落库说明原因
        preview = {"blockers": [str(exc)], "calls": []}
    blockers = list(preview.get("blockers") or [])
    if blockers:
        reason = f"{lead}，但调控校验未通过：" + "；".join(blockers)
        _save(
            db,
            advertiser_id,
            plan_id,
            action="boost",
            decision="blocked",
            reason_code="BOOST_BLOCKED",
            reason=reason,
            snapshot=snapshot,
            material_ids=material_ids,
            budget=budget,
            duration_hours=duration_hours,
            message=reason,
            dedupe=True,
            tier=tier,
            condition=condition,
        )
        out.update(
            decision="blocked",
            reasonCode="BOOST_BLOCKED",
            reason=reason,
            ruleTier=tier,
            ruleCondition=condition,
        )
        summary["blocked"] += 1
        return out

    calls = preview.get("calls") or []
    mode_text = boost_service.MODE_LABELS.get(boost_mode, boost_mode)
    if not _real_execute():
        reason = (
            f"{lead}，{len(material_ids)} 条素材通过调控校验，"
            f"拟按 {mode_text} / 预算 {budget:g} / {duration_hours:g}h 建 1 个任务；"
            "沙盘模式未创建任务"
        )
        _save(
            db,
            advertiser_id,
            plan_id,
            action="boost",
            decision="boost_sandbox",
            reason_code=boost_reason_code or "BOOST_SANDBOX",
            reason=reason,
            snapshot=snapshot,
            material_ids=material_ids,
            budget=budget,
            duration_hours=duration_hours,
            message=(calls[0]["api"] if calls else ""),
            tier=tier,
            condition=condition,
        )
        out.update(
            decision="boost_sandbox",
            reasonCode=boost_reason_code or "BOOST_SANDBOX",
            reason=reason,
            ruleTier=tier,
            ruleCondition=condition,
        )
        summary["sandbox"] += 1
        return out

    if not calls:
        # 素材 add 成功后的首轮，平台侧状态/素材池尚未同步时常出现预览为空。
        # 同轮内做两次短重试（5s、10s），拿到有效请求就直接建单，避免白等 5 分钟。
        for delay in (5, 10):
            if not _real_execute():
                break
            time.sleep(delay)
            try:
                retry_preview = boost_service.build_preview(
                    db, payload, allowed_material_ids=fresh_allowed
                )
            except Exception:  # 重试失败保持原判定
                continue
            retry_calls = retry_preview.get("calls") or []
            if retry_calls:
                calls = retry_calls
                break

    if not calls:
        reason = f"{lead}，但没有可执行的调控请求（预览为空）"
        _save(
            db,
            advertiser_id,
            plan_id,
            action="boost",
            decision="blocked",
            reason_code="BOOST_NO_CALL",
            reason=reason,
            snapshot=snapshot,
            material_ids=material_ids,
            budget=budget,
            duration_hours=duration_hours,
            dedupe=True,
        )
        out.update(decision="blocked", reasonCode="BOOST_NO_CALL", reason=reason)
        summary["blocked"] += 1
        return out

    source = get_metrics_source(db)
    _REQUESTS["n"] += 1
    res = source.create_control_task(calls[0]["params"])
    ok = res.get("status") == SourceStatus.OK
    task_id = str((res.get("data") or {}).get("taskId") or "")
    if ok and not task_id:
        task_id = _bind_created_task(source, advertiser_id, plan_id, material_ids)
    reason = (
        f"{lead}，已创建{mode_text}任务 {task_id or '(无 task_id)'}，"
        f"{len(material_ids)} 条素材 / 预算 {budget:g} / {duration_hours:g}h"
        if ok
        else f"追投任务创建失败：{res.get('message')}（素材 {len(material_ids)} 条）"
    )
    _save(
        db,
        advertiser_id,
        plan_id,
        action="boost",
        decision="boost_ok" if ok else "boost_failed",
        reason_code=boost_reason_code or ("BOOST_OK" if ok else "BOOST_FAILED"),
        reason=reason,
        snapshot=snapshot,
        material_ids=material_ids,
        task_id=task_id,
        budget=budget,
        duration_hours=duration_hours,
        ok=ok,
        code=res.get("code"),
        message=str(res.get("message") or ""),
    )
    out.update(decision="boost_ok" if ok else "boost_failed",
               reasonCode="BOOST_OK" if ok else "BOOST_FAILED", reason=reason)
    summary["boosted" if ok else "boostFailed"] += 1
    if not ok:
        summary["reminders"].append(
            {"advertiserId": advertiser_id, "planId": plan_id,
             "materialIds": material_ids, "message": str(res.get("message") or "")}
        )
    return out


def cycle(db: Session, force: bool = False) -> dict:
    """跑一轮自动追投判断（+ 我们自己的任务停投监控）。"""
    _REQUESTS["n"] = 0
    summary = {
        "at": utcnow().isoformat(timespec="seconds"),
        "mode": "real" if _real_execute() else "sandbox",
        "targets": [],
        "candidates": 0,
        "boosted": 0,
        "boostFailed": 0,
        "blocked": 0,
        "sandbox": 0,
        "dropped": 0,
        "stopped": 0,
        "stopFailed": 0,
        "requests": 0,
        "errors": [],
        "reminders": [],
    }
    if not settings.auto_boost_enabled:
        summary["errors"].append("自动追投部署开关关闭（config.auto_boost_enabled=false）")
        return summary
    global_cfg = get_settings(db)
    summary["settings"] = global_cfg
    if not global_cfg["enabled"]:
        summary["errors"].append("自动追投全局开关关闭（NEW_MATERIAL.enabled=false）")
        return summary
    token = mbs._access_token(db)
    if not token:
        summary["errors"].append("缺少千川 access_token")
        return summary
    targets = material_add_service.resolve_targets(db)
    if not targets:
        summary["errors"].append("当前没有在播（DELIVERY_OK）账户，本轮跳过")
        return summary
    if _real_execute():
        logger.warning(
            "自动追投真实执行已开启：本轮会真实创建调控任务（默认预算 %s 元 / %s 小时 / 停投线 %s%%）",
            global_cfg.get("budget"),
            global_cfg.get("durationHours"),
            int(float(global_cfg.get("stopCostRatio") or 0.5) * 100),
        )
    for target in targets:
        advertiser_id = str(target.get("advertiserId"))
        # 规则按账户取：账户有专属配置用专属，没有回落全局/默认
        cfg = get_settings(db, advertiser_id)
        if not cfg.get("enabled", True):
            summary["targets"].append(
                {
                    "advertiserId": advertiser_id,
                    "planId": str(target.get("planId")),
                    "decision": "skip",
                    "reasonCode": "SCENARIO_DISABLED",
                    "reason": "该账户 NEW_MATERIAL 场景已关闭",
                }
            )
            continue
        try:
            result = _run_target(db, target, token, summary, cfg)
        except Exception as exc:
            db.rollback()
            logger.exception("自动追投判断失败：%s", target.get("advertiserId"))
            summary["errors"].append(f"{target.get('advertiserId')}: {exc}")
            result = {
                "advertiserId": str(target.get("advertiserId")),
                "planId": str(target.get("planId")),
                "decision": "error",
                "reasonCode": "EXCEPTION",
                "reason": str(exc)[:200],
            }
        summary["targets"].append(result)
        summary["candidates"] += int(result.get("candidates") or 0)
        try:
            account = db.scalars(
                select(Advertiser).where(
                    Advertiser.advertiser_id == str(target["advertiserId"])
                )
            ).first()
            if account is not None:
                _stop_monitor(db, account, str(target["planId"]), token, summary, cfg)
        except Exception as exc:
            db.rollback()
            logger.warning("停投监控失败：%s", exc)
            summary["errors"].append(f"停投监控失败：{exc}")
    summary["requests"] = _REQUESTS["n"]
    _STATE["lastAt"] = summary["at"]
    _STATE["lastResult"] = summary
    logger.info(
        "自动追投[%s]：候选 %s / 剔除不可调控 %s / 沙盘 %s / 成功 %s / 失败 %s / 阻断 %s / 停投 %s / 请求 %s",
        summary["mode"], summary["candidates"], summary["dropped"], summary["sandbox"],
        summary["boosted"], summary["boostFailed"], summary["blocked"], summary["stopped"],
        summary["requests"],
    )
    return summary


def state() -> dict:
    return {"mode": "real" if _real_execute() else "sandbox", **_STATE}


__all__ = ["cycle", "state"]
