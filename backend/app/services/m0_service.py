"""M0 口径契约与四要素绑定服务。

只做四件事：
1. 维护 15 个在用字段/指标的口径登记（metric_registry）；
2. 从真实状态事件切场次，从真实 5 分钟快照差分生成 dim_session_hour；
3. 从真实快照增量落点生成 bridge_material_session；
4. 按「素材ID / 计划ID / 场次ID / SKU版本」四要素校验绑定率，缺什么就报什么。

没有数据来源的字段一律 NULL + pending_reason，不写 0，不猜。
"""
from __future__ import annotations

import threading
import time
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.advertising import Advertiser
from app.models.live import LiveCostSnapshot, LivePlanStatusEvent
from app.models.live_analysis import DimLiveRoomSession, FactLiveSessionProduct
from app.models.m0 import (
    BridgeMaterialSession,
    DimSessionHour,
    DimSkuVersion,
    FactAttribution,
    MetricRegistry,
)

BEIJING_OFFSET = timedelta(hours=8)
DATE_FMT = "%Y-%m-%d"
LIVE_STATUS = "DELIVERY_OK"
SESSION_TOLERANCE_SECONDS = 120
# 报告窗口：以素材快照最后一天为终点，往前取 7 个自然日
REPORT_WINDOW_DAYS = 7
BINDING_ALERT = 0.95
BINDING_STOP = 0.80

SNAPSHOT_VALUE_KEYS = (
    "cost",
    "gmv",
    "settle_amount",
    "settle_order_count",
    "pay_order_count",
    "refund_amount",
)

# 千川素材维度里会出现占位 ID，如 "-"（实测 1,729 行快照），它不是可绑定素材，
# 不能算进「在投素材」分母，也不能当素材 ID 绑定成功。
MATERIAL_ID_PLACEHOLDERS = ("-", "0", "null", "None", "LIVE_SCREEN")

REGISTRY_REQUIRED_FIELDS = (
    "numerator",
    "denominator",
    "stat_window",
    "update_time",
    "data_source",
    "granularity",
    "version",
    "owner",
)

# 15 个在用字段/指标的口径契约。缺数就是 pending，绝不写 0 冒充。
M0_FIELD_INVENTORY: list[dict[str, str]] = [
    {
        "key": "cost",
        "name": "消耗",
        "definition": "指定窗口内广告消耗金额（元）",
        "numerator": "消耗金额",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "近实时，5 分钟快照",
        "data_source": "live_cost_snapshots.cost",
        "granularity": "素材-5分钟 / 场次-小时",
        "comparability": "同账户、同商品、同素材族、同投放目标",
        "status": "ready",
        "evidence": "真实库 337,184 行快照，按 captured_at 差分",
        "gap": "",
    },
    {
        "key": "show_count",
        "name": "曝光量",
        "definition": "素材/直播间被展示次数",
        "numerator": "展示次数",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "T+1 08:00",
        "data_source": "千川素材报表（未落库）",
        "granularity": "素材-日",
        "comparability": "同商品、同素材族、同投放目标",
        "status": "pending",
        "evidence": "metric_points.show_count 全为 0，快照表无该字段",
        "gap": "曝光量尚未回传/落库，CTR、GPM 因此无法计算",
    },
    {
        "key": "click_count",
        "name": "点击量",
        "definition": "素材被点击次数",
        "numerator": "点击次数",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "T+1 08:00",
        "data_source": "千川素材报表（未落库）",
        "granularity": "素材-日",
        "comparability": "同商品、同素材族、同投放目标",
        "status": "pending",
        "evidence": "metric_points.click_count 全为 0，快照表无该字段",
        "gap": "点击量缺失，前端分配层无法做素材级漏斗",
    },
    {
        "key": "ctr",
        "name": "点击率 CTR",
        "definition": "点击量 ÷ 曝光量",
        "numerator": "点击量",
        "denominator": "曝光量",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "T+1 08:00",
        "data_source": "千川素材报表（未落库）",
        "granularity": "素材-日",
        "comparability": "同商品、同素材族、同投放目标",
        "status": "pending",
        "evidence": "分子分母均缺失",
        "gap": "依赖曝光量与点击量，当前不可计算",
    },
    {
        "key": "enter_room_count",
        "name": "进房次数",
        "definition": "素材曝光后进入直播间的人次",
        "numerator": "进房人次",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "T+1 08:00",
        "data_source": "千川/罗盘（未落库）",
        "granularity": "素材-日",
        "comparability": "同商品、同素材族、同投放目标",
        "status": "pending",
        "evidence": "库内无进房字段",
        "gap": "缺进房数据，闸门 G1 与质量承压判定标「待核」",
    },
    {
        "key": "enter_room_cost",
        "name": "进房成本",
        "definition": "消耗 ÷ 进房次数",
        "numerator": "消耗",
        "denominator": "进房次数",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "T+1 08:00",
        "data_source": "千川/罗盘（未落库）",
        "granularity": "素材-日",
        "comparability": "同商品、同素材族、同投放目标",
        "status": "pending",
        "evidence": "分母缺失",
        "gap": "依赖进房次数，当前不可计算",
    },
    {
        "key": "order_count",
        "name": "订单数",
        "definition": "支付订单数（pay_order_count）",
        "numerator": "订单数",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "近实时，5 分钟快照",
        "data_source": "live_cost_snapshots.pay_order_count",
        "granularity": "素材-5分钟 / 场次-小时",
        "comparability": "同账户、同商品、同投放目标",
        "status": "ready",
        "evidence": "快照差分得到，库内合计 494,685 单（累计口径）",
        "gap": "",
    },
    {
        "key": "gmv",
        "name": "整体成交金额",
        "definition": "含券整体成交金额（GMV）",
        "numerator": "整体成交金额",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "近实时，5 分钟快照",
        "data_source": "live_cost_snapshots.gmv",
        "granularity": "素材-5分钟 / 场次-小时",
        "comparability": "同账户、同商品、同投放目标",
        "status": "ready",
        "evidence": "快照差分得到",
        "gap": "",
    },
    {
        "key": "roi",
        "name": "综合营销 ROI",
        "definition": "净成交金额 ÷ 消耗",
        "numerator": "净成交金额 settle_amount",
        "denominator": "消耗 cost",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "近实时，5 分钟快照",
        "data_source": "live_cost_snapshots.settle_amount / cost",
        "granularity": "素材-日 / 场次",
        "comparability": "同账户、同商品、同投放目标",
        "status": "ready",
        "evidence": "净成交/消耗派生；与后台「整体支付ROI」不是同一口径",
        "gap": "不含达人佣金/团长服务费，报表页需显示口径说明",
    },
    {
        "key": "order_cost",
        "name": "订单成本",
        "definition": "消耗 ÷ 支付订单数",
        "numerator": "消耗 cost",
        "denominator": "支付订单数 pay_order_count",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "近实时，5 分钟快照",
        "data_source": "live_cost_snapshots.cost / pay_order_count",
        "granularity": "素材-日 / 场次",
        "comparability": "同账户、同商品、同投放目标",
        "status": "ready",
        "evidence": "由消耗与订单数派生",
        "gap": "",
    },
    {
        "key": "video_completion",
        "name": "视频完播（2s/3s/5s/10s）",
        "definition": "素材播放 2/3/5/10 秒及完播率",
        "numerator": "各时点播放数",
        "denominator": "播放数",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "T+1 08:00",
        "data_source": "千川 report/uni_promotion/data/get 素材主题 → fact_material_daily（2026-12-14 接入）",
        "granularity": "素材-日",
        "comparability": "同商品、同素材族",
        "status": "ready",
        "evidence": "video_play_duration_2s/3s/5s/10s_rate_for_roi2、video_play_finish_rate_for_roi2_v2、video_avg_watch_duration_for_roi2",
        "gap": "历史日期需回填（已回填开间 12-07~12-13）；其余店铺按需回填",
    },
    {
        "key": "live_duration",
        "name": "直播时长",
        "definition": "本场从开播到当前/下播的时长",
        "numerator": "结束时间 − 开播时间",
        "denominator": "—",
        "stat_window": "本场（可跨天）",
        "update_time": "60 秒状态探测",
        "data_source": "live_plan_status_events",
        "granularity": "场次",
        "comparability": "同账户、同主播班次",
        "status": "ready",
        "evidence": "状态事件切场，精度 ±1 分钟；跨天整段累计",
        "gap": "首次基线场次起点未知，标「推断对齐」",
    },
    {
        "key": "pv_uv",
        "name": "观看 PV / UV",
        "definition": "直播间观看人次 / 观看人数",
        "numerator": "观看人次或人数",
        "denominator": "—",
        "stat_window": "场次-小时",
        "update_time": "T+1 10:00",
        "data_source": "罗盘/直播后台（未接入）",
        "granularity": "场次-小时",
        "comparability": "同账户、同时段",
        "status": "pending",
        "evidence": "库内无 PV/UV 字段",
        "gap": "GPM = GMV ÷ PV × 1000 的 PV 不可得，承接端桥无法闭合",
    },
    {
        "key": "aov_cvr_gpm",
        "name": "客单价 / 转化率 / GPM",
        "definition": "客单价 = GMV ÷ 订单；转化率 = 订单 ÷ UV；GPM = GMV ÷ PV × 1000",
        "numerator": "GMV / 订单 / UV / PV",
        "denominator": "订单 / UV / PV",
        "stat_window": "场次-小时 / 场次-SKU",
        "update_time": "T+1 10:00",
        "data_source": "罗盘/直播后台（未接入）",
        "granularity": "场次-小时 / 场次-SKU",
        "comparability": "同账户、同商品、同时段",
        "status": "pending",
        "evidence": "UV/PV 缺失，且无 SKU 维度，三项均不可计算",
        "gap": "承接端三拆（客单价/转化率/人均观看）全部标「待数」",
    },
    {
        "key": "refund_net",
        "name": "退款 / 净成交",
        "definition": "1 小时结算口径的退款金额与净成交金额",
        "numerator": "退款金额 / 净成交金额",
        "denominator": "—",
        "stat_window": "北京自然日 00:00–24:00",
        "update_time": "近实时，5 分钟快照",
        "data_source": "live_cost_snapshots.refund_amount / settle_amount",
        "granularity": "素材-5分钟 / 场次-小时",
        "comparability": "同账户、同商品、同投放目标",
        "status": "ready",
        "evidence": "快照差分得到；退款为 1 小时结算口径",
        "gap": "非订单级退款，无法做净 ROI 的订单追踪",
    },
]

FIELD_LABELS = {item["key"]: item["name"] for item in M0_FIELD_INVENTORY}

# 四要素绑定规则：来源、绑定方式、绑不上怎么办（与方案 1.3 一致）
BINDING_RULES: list[dict[str, str]] = [
    {
        "element": "素材ID",
        "source": "千川素材库 / 素材报表",
        "method": "material_id 非空且不是占位符（- / 0 / LIVE_SCREEN）",
        "fallback": "占位或为空 → 标「待核」，排除出绑定率分母，不进归因",
    },
    {
        "element": "计划ID",
        "source": "千川计划 / 场次计划",
        "method": "素材所属账户的唯一「直播全域」计划；或场次状态事件里的 plan_id",
        "fallback": "无计划 → 标「待核」，不进归因",
    },
    {
        "element": "场次ID",
        "source": "直播后台开播/下播状态变更",
        "method": "素材 5 分钟快照增量落点落在场次 [开播, 下播] 窗口内；日首快照仅在唯一重叠场次时推断",
        "fallback": "置信度 <0.8 → 标「推断对齐」；多场次重叠 → 「混合口径」，禁止单素材归因",
    },
    {
        "element": "SKU版本",
        "source": "商品后台 + 变更日志",
        "method": "场次主推 SKU × 生效时间匹配 dim_sku_version",
        "fallback": "版本未知 → 标「待核」，禁止承接结论",
    },
]


@dataclass
class SessionWindow:
    advertiser_id: str
    plan_id: str
    session_id: str
    start_at: datetime
    end_at: datetime | None
    start_basis: str
    end_basis: str
    end_status: str = ""
    gap_detected: bool = False
    event_count: int = 0

    @property
    def start_confidence(self) -> float:
        if self.start_basis == "status_change":
            return 1.0
        if self.start_basis == "baseline_observation":
            return 0.5
        return 0.4

    @property
    def end_confidence(self) -> float:
        return 1.0 if self.end_at is not None else 0.9

    @property
    def confidence(self) -> float:
        value = min(self.start_confidence, self.end_confidence)
        if self.gap_detected:
            value = min(value, 0.4)
        return round(value, 2)


@dataclass
class BindingItem:
    advertiser_id: str
    material_id: str
    cost: float
    elements: dict[str, bool] = field(default_factory=dict)
    sessions: int = 0
    min_confidence: float = 0.0
    max_confidence: float = 0.0

    @property
    def missing(self) -> list[str]:
        return [key for key, ok in self.elements.items() if not ok]

    @property
    def bound_all(self) -> bool:
        return all(self.elements.values())


def _bj(value: datetime) -> datetime:
    return value + BEIJING_OFFSET


def _bj_day_start_utc(day: date) -> datetime:
    return datetime(day.year, day.month, day.day) - BEIJING_OFFSET


def _rate(numerator: int | float, denominator: int | float) -> float:
    if not denominator:
        return 0.0
    return round(float(numerator) / float(denominator), 4)


# ---------------------------------------------------------------------------
# 口径登记
# ---------------------------------------------------------------------------


def seed_metric_registry(db: Session, *, owner: str = "数据组（待指定）") -> int:
    """把 15 个在用字段的口径写入/更新到 metric_registry（按 key+version 幂等）。"""
    version = "v1.0"
    existing = {
        (item.metric_key, item.version): item
        for item in db.scalars(select(MetricRegistry)).all()
    }
    count = 0
    for item in M0_FIELD_INVENTORY:
        row = existing.get((item["key"], version))
        if row is None:
            row = MetricRegistry(metric_key=item["key"], version=version)
            db.add(row)
        row.metric_name = item["name"]
        row.business_def = item["definition"]
        row.numerator = item["numerator"]
        row.denominator = item["denominator"]
        row.stat_window = item["stat_window"]
        row.update_time = item["update_time"]
        row.data_source = item["data_source"]
        row.granularity = item["granularity"]
        row.comparability = item["comparability"]
        row.owner = owner
        row.status = item["status"]
        row.note = item["gap"] or item["evidence"]
        row.updated_by = "m0_seed"
        count += 1
    db.commit()
    return count


def registry_report(db: Session) -> dict[str, Any]:
    rows = list(db.scalars(select(MetricRegistry)).all())
    order = {item["key"]: index for index, item in enumerate(M0_FIELD_INVENTORY)}
    rows.sort(key=lambda row: order.get(row.metric_key, len(order)))
    complete = 0
    grey = 0
    ready = 0
    pending = 0
    details = []
    for row in rows:
        missing = [key for key in REGISTRY_REQUIRED_FIELDS if not getattr(row, key)]
        if missing:
            grey += 1
        else:
            complete += 1
        if row.status == "ready":
            ready += 1
        else:
            pending += 1
        details.append(
            {
                "metricKey": row.metric_key,
                "metricName": row.metric_name,
                "businessDef": row.business_def,
                "numerator": row.numerator,
                "denominator": row.denominator,
                "statWindow": row.stat_window,
                "updateTime": row.update_time,
                "dataSource": row.data_source,
                "granularity": row.granularity,
                "comparability": row.comparability,
                "version": row.version,
                "owner": row.owner,
                "status": row.status,
                "note": row.note,
                "missingFields": missing,
            }
        )
    return {
        "total": len(rows),
        "complete": complete,
        "grey": grey,
        "ready": ready,
        "pending": pending,
        "completenessRate": _rate(complete, len(rows)),
        "details": details,
    }


def field_inventory() -> list[dict[str, Any]]:
    return [
        {
            "field": item["name"],
            "key": item["key"],
            "available": item["status"] == "ready",
            "status": item["status"],
            "source": item["data_source"],
            "granularity": item["granularity"],
            "evidence": item["evidence"],
            "gap": item["gap"],
        }
        for item in M0_FIELD_INVENTORY
    ]


# ---------------------------------------------------------------------------
# 场次切分
# ---------------------------------------------------------------------------


def build_session_windows(
    db: Session,
    *,
    advertiser_ids: list[str] | None = None,
    until: datetime | None = None,
) -> list[SessionWindow]:
    """用状态事件切场：非投放态 → DELIVERY_OK 为开播，DELIVERY_OK → 任意非投放态为下播。"""
    until = until or utcnow()
    stmt = select(LivePlanStatusEvent).order_by(
        LivePlanStatusEvent.advertiser_id,
        LivePlanStatusEvent.observed_at,
        LivePlanStatusEvent.id,
    )
    if advertiser_ids:
        stmt = stmt.where(LivePlanStatusEvent.advertiser_id.in_(advertiser_ids))
    events = list(db.scalars(stmt).all())
    grouped: dict[str, list[LivePlanStatusEvent]] = {}
    for event in events:
        grouped.setdefault(event.advertiser_id, []).append(event)

    sessions: list[SessionWindow] = []
    for advertiser_id, items in grouped.items():
        current: SessionWindow | None = None
        for event in items:
            if event.status == LIVE_STATUS:
                if current is None:
                    if event.is_baseline:
                        basis = "baseline_observation"
                    elif event.prev_status and event.prev_status != LIVE_STATUS:
                        basis = "status_change"
                    else:
                        basis = "status_change" if event.prev_status else "baseline_observation"
                    current = SessionWindow(
                        advertiser_id=advertiser_id,
                        plan_id=str(event.plan_id or ""),
                        session_id="",
                        start_at=event.observed_at,
                        end_at=None,
                        start_basis=basis,
                        end_basis="open",
                        event_count=1,
                    )
                else:
                    current.event_count += 1
                    if int(event.observation_gap_seconds or 0) > 180:
                        current.gap_detected = True
            else:
                if current is not None:
                    current.end_at = event.observed_at
                    current.end_basis = "status_change"
                    current.end_status = event.status
                    current.event_count += 1
                    sessions.append(current)
                    current = None
        if current is not None:
            current.end_at = None
            current.end_basis = "open"
            current.event_count += 1
            sessions.append(current)

    for session in sessions:
        stamp = session.start_at.strftime("%Y%m%d%H%M%S")
        session.session_id = f"{session.advertiser_id}-{session.plan_id or 'noplan'}-{stamp}"
    sessions.sort(key=lambda item: (item.advertiser_id, item.start_at))
    return sessions


def _find_session(
    sessions: list[SessionWindow], moment: datetime
) -> tuple[SessionWindow | None, bool]:
    """返回命中的场次与是否为边界容差命中。"""
    if not sessions:
        return None, False
    starts = [item.start_at for item in sessions]
    index = bisect_right(starts, moment) - 1
    candidates = []
    if index >= 0:
        candidates.append(sessions[index])
    if index + 1 < len(sessions):
        candidates.append(sessions[index + 1])
    for session in candidates:
        end = session.end_at or datetime.max
        if session.start_at <= moment <= end:
            return session, False
    tolerance = timedelta(seconds=SESSION_TOLERANCE_SECONDS)
    for session in candidates:
        if moment < session.start_at and session.start_at - moment <= tolerance:
            return session, True
        end = session.end_at
        if end is not None and moment > end and moment - end <= tolerance:
            return session, True
    return None, False


# ---------------------------------------------------------------------------
# 真实快照差分
# ---------------------------------------------------------------------------


def _snapshot_rows(
    db: Session, *, scope: str, since: datetime, until: datetime, material_scope: bool
):
    columns = [
        LiveCostSnapshot.advertiser_id,
        LiveCostSnapshot.dimension_id,
        LiveCostSnapshot.stat_date,
        LiveCostSnapshot.captured_at,
        LiveCostSnapshot.id,
    ]
    columns += [getattr(LiveCostSnapshot, key) for key in SNAPSHOT_VALUE_KEYS]
    stmt = select(*columns).where(
        LiveCostSnapshot.scope == scope,
        LiveCostSnapshot.captured_at >= since,
        LiveCostSnapshot.captured_at <= until,
    )
    if material_scope:
        stmt = stmt.where(
            LiveCostSnapshot.source_key == "live_video",
            LiveCostSnapshot.dimension_id != "",
            LiveCostSnapshot.dimension_id.notin_(MATERIAL_ID_PLACEHOLDERS),
        )
    stmt = stmt.order_by(
        LiveCostSnapshot.advertiser_id,
        LiveCostSnapshot.dimension_id,
        LiveCostSnapshot.captured_at,
        LiveCostSnapshot.id,
    )
    return db.execute(stmt).all()


def _account_hourly(db: Session, advertiser_id: str, since: datetime, until: datetime):
    """账户级日累计快照差分 → 北京小时桶。"""
    rows = _snapshot_rows(
        db, scope="account", since=since, until=until, material_scope=False
    )
    rows = [row for row in rows if row.advertiser_id == advertiser_id]
    previous_by_date: dict[date, Any] = {}
    buckets: dict[tuple[date, int], dict[str, Any]] = {}
    for row in rows:
        previous = previous_by_date.get(row.stat_date)
        previous_by_date[row.stat_date] = row
        if previous is None:
            # 每个自然日第一张快照没有前值，跳过（不把日累计当小时增量）
            continue
        seconds = (row.captured_at - previous.captured_at).total_seconds()
        if seconds <= 0:
            continue
        deltas = {
            key: max(float(getattr(row, key) or 0) - float(getattr(previous, key) or 0), 0.0)
            for key in SNAPSHOT_VALUE_KEYS
        }
        if not any(value > 0 for value in deltas.values()):
            continue
        local = _bj(row.captured_at)
        bucket = buckets.setdefault(
            (local.date(), local.hour),
            {
                **{key: 0.0 for key in SNAPSHOT_VALUE_KEYS},
                "snapshot_count": 0,
                "coverage_minutes": 0.0,
                "freshness_at": None,
            },
        )
        for key, value in deltas.items():
            bucket[key] += value
        bucket["snapshot_count"] += 1
        bucket["coverage_minutes"] = min(60.0, bucket["coverage_minutes"] + seconds / 60.0)
        if bucket["freshness_at"] is None or row.captured_at > bucket["freshness_at"]:
            bucket["freshness_at"] = row.captured_at
    return buckets


def rebuild_dim_session_hour(
    db: Session,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    advertiser_ids: list[str] | None = None,
) -> dict[str, Any]:
    """重建场次-小时表：事实字段来自快照差分，承接字段保持 NULL。"""
    until = until or utcnow()
    sessions = build_session_windows(db, advertiser_ids=advertiser_ids, until=until)
    if since is None:
        since = min((item.start_at for item in sessions), default=until)
    anchor_rows = db.execute(
        select(
            Advertiser.advertiser_id,
            Advertiser.delivery_anchor_name,
            Advertiser.name,
        )
    ).all()
    anchors = {
        row.advertiser_id: row.delivery_anchor_name or row.name for row in anchor_rows
    }
    hourly_cache: dict[str, dict[tuple[date, int], dict[str, Any]]] = {}
    entries: list[tuple[SessionWindow, datetime, float]] = []
    for session in sessions:
        if session.end_at is not None and session.end_at < since:
            continue
        if session.start_at > until:
            continue
        if session.advertiser_id not in hourly_cache:
            hourly_cache[session.advertiser_id] = _account_hourly(
                db, session.advertiser_id, since, until
            )
        local_start = _bj(session.start_at)
        local_end = _bj(session.end_at or min(until, utcnow()))
        cursor = local_start.replace(minute=0, second=0, microsecond=0)
        while cursor < local_end:
            hour_start = cursor
            hour_end = cursor + timedelta(hours=1)
            overlap = (
                min(local_end, hour_end) - max(local_start, hour_start)
            ).total_seconds() / 60
            if overlap <= 0:
                break
            entries.append((session, hour_start, round(overlap, 1)))
            cursor = hour_end

    # 同一账户同一小时可能被两个场次同时覆盖（状态抖动/短场），
    # 账户级小时增量只能记一次：按两场在该小时的重叠分钟比例分摊，避免重复计消耗。
    hour_totals: dict[tuple[str, date, int], float] = {}
    for session, hour_start, overlap in entries:
        key = (session.advertiser_id, hour_start.date(), hour_start.hour)
        hour_totals[key] = hour_totals.get(key, 0.0) + overlap

    rows: list[DimSessionHour] = []
    for session, hour_start, overlap in entries:
        key = (session.advertiser_id, hour_start.date(), hour_start.hour)
        total_overlap = hour_totals.get(key) or overlap or 1.0
        share = min(overlap / total_overlap, 1.0)
        bucket = hourly_cache[session.advertiser_id].get(
            (hour_start.date(), hour_start.hour)
        )
        pending: list[str] = [
            "承接字段无来源：PV/UV/人均观看/客单价/转化率/GPM/流量来源",
            "场次主推SKU未落库",
        ]
        if bucket is None:
            pending.append("本小时无账户级 5 分钟快照，消耗/成交不可用")
        if hour_start.hour == 0:
            pending.append("跨日首个快照无前值，00 点桶按 0 起算（可能低估）")
        if session.start_basis != "status_change" and hour_start == _bj(
            session.start_at
        ).replace(minute=0, second=0, microsecond=0):
            pending.append("场次起点为基线观测，开播前时段未计入")
        if share < 0.999:
            pending.append(
                f"同小时另有场次，账户增量按重叠分钟分摊（本场 {overlap:.0f}/{total_overlap:.0f} 分钟）"
            )
        confidence = 0.9 if bucket else 0.2
        if session.start_basis != "status_change":
            confidence *= 0.7
        if share < 0.5:
            confidence *= 0.8
        values = {
            name: round(float((bucket or {}).get(name, 0.0)) * share, 2)
            for name in SNAPSHOT_VALUE_KEYS
        }
        rows.append(
            DimSessionHour(
                session_id=session.session_id,
                advertiser_id=session.advertiser_id,
                plan_id=session.plan_id,
                stat_date=hour_start.date(),
                stat_hour=hour_start.hour,
                hour_start_at=hour_start - BEIJING_OFFSET,
                anchor_name=anchors.get(session.advertiser_id, ""),
                main_sku=None,
                live_minutes=round(overlap, 1),
                cost=values["cost"],
                gmv=values["gmv"],
                settle_amount=values["settle_amount"],
                settle_order_count=values["settle_order_count"],
                pay_order_count=values["pay_order_count"],
                refund_amount=values["refund_amount"],
                pv=None,
                uv=None,
                avg_watch_count=None,
                aov=None,
                cvr=None,
                gpm=None,
                traffic_source_split=None,
                snapshot_count=int(round(float((bucket or {}).get("snapshot_count", 0)) * share)),
                coverage_minutes=round(
                    float((bucket or {}).get("coverage_minutes", 0.0)) * share, 1
                ),
                data_source="live_cost_snapshots(account) + live_plan_status_events",
                freshness_at=(bucket or {}).get("freshness_at"),
                confidence=round(confidence, 2),
                pending_reason="；".join(pending),
            )
        )

    session_ids = {item.session_id for item in sessions}
    if session_ids:
        db.execute(
            delete(DimSessionHour).where(DimSessionHour.session_id.in_(session_ids))
        )
        db.commit()
    db.add_all(rows)
    db.commit()
    return {
        "sessions": len(sessions),
        "sessionHours": len(rows),
        "firstSessionAt": sessions[0].start_at.isoformat(timespec="seconds")
        if sessions
        else None,
        "lastSessionAt": sessions[-1].start_at.isoformat(timespec="seconds")
        if sessions
        else None,
    }


def _material_increments(
    db: Session, *, since: datetime, until: datetime
) -> list[tuple[str, str, datetime, float, float, float, float, bool]]:
    """素材快照增量事件。

    第 8 个字段 inferred=True 表示「当日首张快照」：它含 00:00 → 首次采集的累计值，
    跨了几个场次无法拆分，因此只作为「是否在场次内投放过」的绑定信号，
    金额一律记 0，不进入消耗/成交归因。
    """
    rows = _snapshot_rows(db, scope="material", since=since, until=until, material_scope=True)
    grouped: dict[tuple[str, str], list[Any]] = {}
    for row in rows:
        grouped.setdefault((row.advertiser_id, row.dimension_id), []).append(row)
    events: list[tuple[str, str, datetime, float, float, float, float, bool]] = []
    for (advertiser_id, material_id), items in grouped.items():
        previous_by_date: dict[date, Any] = {}
        for row in items:
            previous = previous_by_date.get(row.stat_date)
            previous_by_date[row.stat_date] = row
            if previous is None:
                has_value = any(float(getattr(row, key) or 0) > 0 for key in SNAPSHOT_VALUE_KEYS)
                if has_value:
                    events.append(
                        (advertiser_id, material_id, row.captured_at, 0.0, 0.0, 0.0, 0.0, True)
                    )
                continue
            cost = max(float(row.cost or 0) - float(previous.cost or 0), 0.0)
            gmv = max(float(row.gmv or 0) - float(previous.gmv or 0), 0.0)
            pay_orders = max(
                float(row.pay_order_count or 0) - float(previous.pay_order_count or 0), 0.0
            )
            settle_orders = max(
                float(row.settle_order_count or 0) - float(previous.settle_order_count or 0),
                0.0,
            )
            if not any(value > 0 for value in (cost, gmv, pay_orders, settle_orders)):
                continue
            events.append(
                (
                    advertiser_id,
                    material_id,
                    row.captured_at,
                    cost,
                    gmv,
                    pay_orders,
                    settle_orders,
                    False,
                )
            )
    events.sort(key=lambda item: item[2])
    return events


def rebuild_bridge_material_session(
    db: Session,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    advertiser_ids: list[str] | None = None,
) -> dict[str, Any]:
    """用真实快照增量落点生成素材-场次绑定。"""
    until = until or utcnow()
    sessions = build_session_windows(db, advertiser_ids=advertiser_ids, until=until)
    if since is None:
        since = min((item.start_at for item in sessions), default=until)
    sessions_by_adv: dict[str, list[SessionWindow]] = {}
    for session in sessions:
        sessions_by_adv.setdefault(session.advertiser_id, []).append(session)

    aggregates: dict[tuple[str, str, str], dict[str, Any]] = {}
    unmatched = 0
    inferred_bound = 0
    for (
        advertiser_id,
        material_id,
        moment,
        cost,
        gmv,
        orders,
        settle_orders,
        inferred,
    ) in _material_increments(db, since=since, until=until):
        tolerance = False
        if inferred:
            # 当日首张快照：金额不可拆，只在「且仅有一个场次与 00:00→首采 重叠」时绑定
            day = _bj(moment).date()
            day_start = _bj_day_start_utc(day)
            candidates = [
                item
                for item in sessions_by_adv.get(advertiser_id, [])
                if item.start_at <= moment
                and (item.end_at or until) >= day_start
                and item.start_at < moment
            ]
            if len(candidates) != 1:
                unmatched += 1
                continue
            session = candidates[0]
            inferred_bound += 1
        else:
            session, tolerance = _find_session(
                sessions_by_adv.get(advertiser_id, []), moment
            )
            if session is None:
                unmatched += 1
                continue
        key = (advertiser_id, material_id, session.session_id)
        item = aggregates.setdefault(
            key,
            {
                "session": session,
                "cost": 0.0,
                "gmv": 0.0,
                "orders": 0.0,
                "settle_orders": 0.0,
                "snapshot_count": 0,
                "tolerance": False,
                "has_direct": False,
                "first": moment,
                "last": moment,
            },
        )
        item["cost"] += cost
        item["gmv"] += gmv
        item["orders"] += orders
        item["settle_orders"] += settle_orders
        item["snapshot_count"] += 1
        item["tolerance"] = item["tolerance"] or tolerance
        item["has_direct"] = item["has_direct"] or not inferred
        item["first"] = min(item["first"], moment)
        item["last"] = max(item["last"], moment)

    rows: list[BridgeMaterialSession] = []
    for (advertiser_id, material_id, session_id), item in aggregates.items():
        session: SessionWindow = item["session"]
        inferred_only = not item["has_direct"]
        confidence = 0.9 if session.start_basis == "status_change" else 0.6
        if item["tolerance"]:
            confidence *= 0.85
        if session.gap_detected:
            confidence *= 0.7
        if inferred_only:
            confidence = min(confidence, 0.5)
        method = "snapshot_increment_time_window"
        if item["tolerance"]:
            method += "_tolerance"
        if inferred_only:
            method = "day_first_snapshot_inferred"
        rows.append(
            BridgeMaterialSession(
                advertiser_id=advertiser_id,
                material_id=material_id,
                plan_id=session.plan_id,
                session_id=session_id,
                session_start_at=session.start_at,
                session_end_at=session.end_at,
                first_seen_at=item["first"],
                last_seen_at=item["last"],
                align_method=method,
                confidence=round(confidence, 2),
                cost=round(item["cost"], 2),
                gmv=round(item["gmv"], 2),
                order_count=round(item["orders"], 2),
                snapshot_count=item["snapshot_count"],
                evidence=(
                    f"首末快照={item['first'].isoformat(timespec='minutes')}~"
                    f"{item['last'].isoformat(timespec='minutes')}；"
                    f"增量快照数={item['snapshot_count']}；"
                    f"场次起点依据={session.start_basis}"
                    + ("；仅日首快照绑定，金额不参与归因" if inferred_only else "")
                ),
            )
        )

    db.execute(
        delete(BridgeMaterialSession).where(BridgeMaterialSession.session_start_at >= since)
    )
    db.commit()
    db.add_all(rows)
    db.commit()
    return {
        "bridgeRows": len(rows),
        "materials": len({(row.advertiser_id, row.material_id) for row in rows}),
        "unmatchedIncrements": unmatched,
        "inferredBound": inferred_bound,
        "since": since.isoformat(timespec="seconds"),
        "until": until.isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 绑定率校验
# ---------------------------------------------------------------------------


def _sku_binding_available(db: Session) -> tuple[bool, str]:
    total = db.scalar(select(func.count(DimSkuVersion.id))) or 0
    if total == 0:
        return False, "dim_sku_version 行数为 0：无商品版本/价格/券/赠品时间线"
    session_sku = db.scalar(
        select(func.count(DimSessionHour.id)).where(DimSessionHour.main_sku.is_not(None))
    ) or 0
    if session_sku == 0:
        return False, "dim_session_hour.main_sku 全空：场次主推 SKU 未落库"
    return True, ""


def _binding_window(db: Session) -> tuple[date, date] | None:
    row = db.execute(
        select(
            func.min(LiveCostSnapshot.stat_date),
            func.max(LiveCostSnapshot.stat_date),
        ).where(
            LiveCostSnapshot.scope == "material",
            LiveCostSnapshot.source_key == "live_video",
            LiveCostSnapshot.dimension_id != "",
        )
    ).first()
    if row is None or row[0] is None or row[1] is None:
        return None
    start, end = row[0], row[1]
    if (end - start).days + 1 > REPORT_WINDOW_DAYS:
        start = end - timedelta(days=REPORT_WINDOW_DAYS - 1)
    return start, end


def _in_play_materials(db: Session, start: date, end: date) -> dict[tuple[str, str], float]:
    rows = db.execute(
        select(
            LiveCostSnapshot.advertiser_id,
            LiveCostSnapshot.dimension_id,
            LiveCostSnapshot.stat_date,
            func.max(LiveCostSnapshot.cost),
        )
        .where(
            LiveCostSnapshot.scope == "material",
            LiveCostSnapshot.source_key == "live_video",
            LiveCostSnapshot.dimension_id != "",
            LiveCostSnapshot.dimension_id.notin_(MATERIAL_ID_PLACEHOLDERS),
            LiveCostSnapshot.stat_date >= start,
            LiveCostSnapshot.stat_date <= end,
        )
        .group_by(
            LiveCostSnapshot.advertiser_id,
            LiveCostSnapshot.dimension_id,
            LiveCostSnapshot.stat_date,
        )
    ).all()
    totals: dict[tuple[str, str], float] = {}
    for advertiser_id, material_id, _stat_date, cost in rows:
        key = (advertiser_id, material_id)
        totals[key] = totals.get(key, 0.0) + float(cost or 0)
    return {key: value for key, value in totals.items() if value > 0}


def _bridge_summary(db: Session, start: date) -> dict[tuple[str, str], dict[str, Any]]:
    rows = db.execute(
        select(
            BridgeMaterialSession.advertiser_id,
            BridgeMaterialSession.material_id,
            BridgeMaterialSession.plan_id,
            BridgeMaterialSession.session_id,
            BridgeMaterialSession.session_start_at,
            BridgeMaterialSession.confidence,
            BridgeMaterialSession.cost,
        ).where(BridgeMaterialSession.session_start_at >= _bj_day_start_utc(start))
    ).all()
    summary: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (row.advertiser_id, row.material_id)
        item = summary.setdefault(
            key,
            {
                "sessions": set(),
                "planIds": set(),
                "confidence": [],
                "cost": 0.0,
                "rows": [],
            },
        )
        item["sessions"].add(row.session_id)
        if row.plan_id:
            item["planIds"].add(row.plan_id)
        item["confidence"].append(float(row.confidence or 0))
        item["cost"] += float(row.cost or 0)
        item["rows"].append(row)
    return summary


def _account_plan_map(db: Session) -> dict[str, str]:
    rows = db.execute(
        select(Advertiser.advertiser_id, Advertiser.delivery_plan_id)
    ).all()
    return {
        row.advertiser_id: row.delivery_plan_id
        for row in rows
        if row.delivery_plan_id
    }


def _mixed_scope(db: Session, start: date, limit: int = 20) -> dict[str, Any]:
    rows = db.execute(
        select(
            BridgeMaterialSession.advertiser_id,
            BridgeMaterialSession.material_id,
            BridgeMaterialSession.session_id,
            BridgeMaterialSession.session_start_at,
            BridgeMaterialSession.cost,
            BridgeMaterialSession.gmv,
        ).where(BridgeMaterialSession.session_start_at >= _bj_day_start_utc(start))
    ).all()
    grouped: dict[tuple[str, str, date], dict[str, Any]] = {}
    for row in rows:
        day = _bj(row.session_start_at).date()
        key = (row.advertiser_id, row.material_id, day)
        item = grouped.setdefault(
            key, {"sessions": set(), "cost": 0.0, "gmv": 0.0}
        )
        item["sessions"].add(row.session_id)
        item["cost"] += float(row.cost or 0)
        item["gmv"] += float(row.gmv or 0)
    mixed = [
        {
            "advertiserId": key[0],
            "materialId": key[1],
            "date": key[2].isoformat(),
            "sessionCount": len(value["sessions"]),
            "sessions": sorted(value["sessions"]),
            "cost": round(value["cost"], 2),
            "gmv": round(value["gmv"], 2),
        }
        for key, value in grouped.items()
        if len(value["sessions"]) >= 2
    ]
    mixed.sort(key=lambda item: item["cost"], reverse=True)
    return {
        "count": len(mixed),
        "rate": _rate(len(mixed), len(grouped)),
        "top": mixed[:limit],
    }


def _freshness(db: Session) -> dict[str, Any]:
    latest = db.scalar(
        select(func.max(LiveCostSnapshot.captured_at)).where(
            LiveCostSnapshot.scope == "material"
        )
    )
    now = utcnow()
    lag_minutes = None
    if latest is not None:
        lag_minutes = round((now - latest).total_seconds() / 60, 1)
    return {
        "latestSnapshotAt": latest.isoformat(timespec="seconds") if latest else None,
        "nowUtc": now.isoformat(timespec="seconds"),
        "lagMinutes": lag_minutes,
        "materialDailyReport": "未落库：当前用 5 分钟快照替代素材-日报",
        "sessionHourTable": "由状态事件 + 账户快照差分生成，T+0 实时",
        "changeLog": "已有快照/状态事件，但预算/出价/改价等变更日志未统一采集",
    }


def _product_coverage(db: Session, start: date, end: date) -> dict[str, Any]:
    """商品维度覆盖（单列，不并入四要素绑定率）。

    口径：`today_live/room/product_list/get` 没有 date_time，只有当日场次能拿到商品，
    历史场次一律 unavailable。所以这里把「今日覆盖」与「窗口覆盖」分开给：
    窗口覆盖率天然被历史场次拉低，不能当成商品缺失的劣化指标；
    四要素绑定率仍按严格全命中计算，商品不计入其分子分母。
    """
    today = (utcnow() + timedelta(hours=8)).date()
    sessions_total = db.scalar(
        select(func.count())
        .select_from(DimLiveRoomSession)
        .where(DimLiveRoomSession.stat_date.between(start, end))
    ) or 0
    today_total = db.scalar(
        select(func.count())
        .select_from(DimLiveRoomSession)
        .where(DimLiveRoomSession.stat_date == today)
    ) or 0
    with_products = db.scalar(
        select(func.count(func.distinct(FactLiveSessionProduct.room_id)))
        .where(FactLiveSessionProduct.stat_date.between(start, end))
    ) or 0
    today_with_products = db.scalar(
        select(func.count(func.distinct(FactLiveSessionProduct.room_id)))
        .where(FactLiveSessionProduct.stat_date == today)
    ) or 0
    product_rows = db.scalar(
        select(func.count())
        .select_from(FactLiveSessionProduct)
        .where(FactLiveSessionProduct.stat_date.between(start, end))
    ) or 0
    # 历史场次被显式标记成 unavailable 的数量（证明不是「没拉到」而是「本来拿不到」）
    unavailable = db.scalar(
        select(func.count())
        .select_from(DimLiveRoomSession)
        .where(
            DimLiveRoomSession.stat_date.between(start, end),
            DimLiveRoomSession.products_status == "unavailable",
        )
    ) or 0
    return {
        "available": bool(product_rows),
        "scope": "today_only",
        "unit": "unknown",
        "sessions": sessions_total,
        "sessionsWithProducts": with_products,
        "coverageRate": _rate(with_products, sessions_total),
        "todaySessions": today_total,
        "todaySessionsWithProducts": today_with_products,
        "todayCoverageRate": _rate(today_with_products, today_total),
        "unavailableSessions": unavailable,
        "productRows": product_rows,
        "excludedFromBindingRate": True,
        "note": (
            "商品维度单列统计：product_list 无 date_time，只有当日场次可得；"
            "历史场次标 unavailable，不按 0 计，也不进入四要素绑定率的分子分母。"
        ),
    }


def compute_binding_report(db: Session) -> dict[str, Any]:
    """按真实库计算四要素绑定率、缺口与抽样明细。"""
    generated_at = utcnow()
    registry = registry_report(db)
    window = _binding_window(db)
    if window is None:
        # 空库（未落任何素材级快照）也要返回完整结构：
        # /m0/status 直接读 binding / mixedScope / tableStats 等键，缺一个就 500。
        empty_mixed = {"count": 0, "rate": 0.0, "top": []}
        today = (utcnow() + timedelta(hours=8)).date()
        element_names = {
            "materialId": "素材ID",
            "planId": "计划ID",
            "sessionId": "场次ID",
            "skuVersion": "SKU版本",
        }
        return {
            "generatedAt": generated_at.isoformat(timespec="seconds"),
            "window": None,
            "readiness": {
                "state": "未就绪",
                "label": "口径未就绪",
                "bindingRate": 0.0,
                "thresholds": {"alert": BINDING_ALERT, "stop": BINDING_STOP},
                "message": "库内没有素材级快照，无法校验四要素绑定率",
            },
            "binding": {
                "denominator": 0,
                "allFour": 0,
                "rate": 0.0,
                "threeOfFour": {
                    "bound": 0,
                    "rate": 0.0,
                    "note": "仅素材ID+计划ID+场次ID，不含 SKU 版本；用于区分「SKU缺口」与「场次对齐缺口」",
                },
                "elements": {
                    key: {"name": name, "bound": 0, "rate": 0.0}
                    for key, name in element_names.items()
                },
                "sessionConfidence": {
                    "bound": 0,
                    "highConfidence": 0,
                    "inferred": 0,
                    "highConfidenceRate": 0.0,
                    "note": "高置信=桥表 max(confidence) ≥0.8；推断对齐的场次绑定不能单独支撑强归因",
                },
                "byAdvertiser": [],
                "samples": [],
            },
            "mixedScope": empty_mixed,
            # 商品维度单独一列：即使四要素无法计算，也如实给出当日商品覆盖
            "productCoverage": _product_coverage(db, today, today),
            "materialIdPlaceholders": _placeholder_material_stats(db),
            "bindingRules": BINDING_RULES,
            "gaps": [
                {
                    "code": "snapshot",
                    "item": "素材级快照",
                    "impact": "库内没有素材级快照，四要素绑定率无法计算",
                    "detail": "先完成一轮 live_cost_snapshots（scope=material）采集后再看绑定率",
                }
            ],
            "freshness": _freshness(db),
            "registry": registry,
            "fieldInventory": field_inventory(),
            "tableStats": _table_stats(db),
            "acceptance": _acceptance(registry, 0.0, empty_mixed, 0, 0),
        }
    start, end = window
    materials = _in_play_materials(db, start, end)
    bridge = _bridge_summary(db, start)
    plans = _account_plan_map(db)
    sku_ok, sku_reason = _sku_binding_available(db)

    records: list[BindingItem] = []
    for (advertiser_id, material_id), cost in materials.items():
        summary = bridge.get((advertiser_id, material_id))
        sessions = summary["sessions"] if summary else set()
        confidences = summary["confidence"] if summary else []
        plan_ok = bool(plans.get(advertiser_id)) or bool(
            summary and summary["planIds"]
        )
        elements = {
            "materialId": bool(material_id),
            "planId": plan_ok,
            "sessionId": bool(sessions),
            "skuVersion": bool(sku_ok and sessions),
        }
        records.append(
            BindingItem(
                advertiser_id=advertiser_id,
                material_id=material_id,
                cost=round(cost, 2),
                elements=elements,
                sessions=len(sessions),
                min_confidence=round(min(confidences), 2) if confidences else 0.0,
                max_confidence=round(max(confidences), 2) if confidences else 0.0,
            )
        )

    denominator = len(records)
    element_keys = ["materialId", "planId", "sessionId", "skuVersion"]
    element_names = {
        "materialId": "素材ID",
        "planId": "计划ID",
        "sessionId": "场次ID",
        "skuVersion": "SKU版本",
    }
    element_counts = {
        key: sum(1 for item in records if item.elements[key]) for key in element_keys
    }
    all_four = sum(1 for item in records if item.bound_all)
    session_bound = [item for item in records if item.elements["sessionId"]]
    high_conf_session = [item for item in session_bound if item.max_confidence >= 0.8]
    three_without_sku = sum(
        1
        for item in records
        if item.elements["materialId"] and item.elements["planId"] and item.elements["sessionId"]
    )
    binding_rate = _rate(all_four, denominator)

    by_advertiser = []
    for advertiser_id in sorted({item.advertiser_id for item in records}):
        subset = [item for item in records if item.advertiser_id == advertiser_id]
        by_advertiser.append(
            {
                "advertiserId": advertiser_id,
                "materials": len(subset),
                "allFour": sum(1 for item in subset if item.bound_all),
                "rate": _rate(
                    sum(1 for item in subset if item.bound_all), len(subset)
                ),
                "elements": {
                    key: sum(1 for item in subset if item.elements[key])
                    for key in element_keys
                },
                "cost": round(sum(item.cost for item in subset), 2),
            }
        )

    samples = []
    for item in sorted(records, key=lambda row: row.cost, reverse=True)[:30]:
        samples.append(
            {
                "advertiserId": item.advertiser_id,
                "materialId": item.material_id,
                "cost": item.cost,
                "elements": item.elements,
                "missing": [element_names[key] for key in item.missing],
                "sessions": item.sessions,
                "confidence": [item.min_confidence, item.max_confidence],
            }
        )

    mixed = _mixed_scope(db, start)
    gaps = _gap_list(db, sku_reason, mixed, records)
    if binding_rate >= BINDING_ALERT:
        state, label = "就绪", "口径就绪"
    elif binding_rate >= BINDING_STOP:
        state, label = "部分待核", "部分待核"
    else:
        state, label = "未就绪", "口径未就绪"

    table_stats = _table_stats(db)
    acceptance = _acceptance(registry, binding_rate, mixed, all_four, denominator)

    return {
        "generatedAt": generated_at.isoformat(timespec="seconds"),
        "window": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": (end - start).days + 1,
        },
        "readiness": {
            "state": state,
            "label": label,
            "bindingRate": binding_rate,
            "thresholds": {"alert": BINDING_ALERT, "stop": BINDING_STOP},
            "message": (
                f"四要素绑定率 {binding_rate:.2%}（{all_four}/{denominator}），"
                f"{'低于 95%，所有归因卡必须降级为观察' if binding_rate < BINDING_ALERT else '达到上线门槛'}"
            ),
        },
        "binding": {
            "denominator": denominator,
            "allFour": all_four,
            "rate": binding_rate,
            "threeOfFour": {
                "bound": three_without_sku,
                "rate": _rate(three_without_sku, denominator),
                "note": "仅素材ID+计划ID+场次ID，不含 SKU 版本；用于区分「SKU缺口」与「场次对齐缺口」",
            },
            "elements": {
                key: {
                    "name": element_names[key],
                    "bound": element_counts[key],
                    "rate": _rate(element_counts[key], denominator),
                }
                for key in element_keys
            },
            "sessionConfidence": {
                "bound": len(session_bound),
                "highConfidence": len(high_conf_session),
                "inferred": len(session_bound) - len(high_conf_session),
                "highConfidenceRate": _rate(len(high_conf_session), denominator),
                "note": "高置信=桥表 max(confidence) ≥0.8；推断对齐的场次绑定不能单独支撑强归因",
            },
            "byAdvertiser": by_advertiser,
            "samples": samples,
        },
        "mixedScope": mixed,
        # 商品覆盖单列：不并入四要素绑定率（历史场次商品维度本来就不可得）
        "productCoverage": _product_coverage(db, start, end),
        "materialIdPlaceholders": _placeholder_material_stats(db),
        "bindingRules": BINDING_RULES,
        "gaps": gaps,
        "freshness": _freshness(db),
        "registry": registry,
        "fieldInventory": field_inventory(),
        "tableStats": table_stats,
        "acceptance": acceptance,
    }


def _placeholder_material_stats(db: Session) -> dict[str, Any]:
    rows = db.execute(
        select(
            LiveCostSnapshot.advertiser_id,
            LiveCostSnapshot.dimension_id,
            func.count(),
        )
        .where(
            LiveCostSnapshot.scope == "material",
            LiveCostSnapshot.source_key == "live_video",
            LiveCostSnapshot.dimension_id.in_(MATERIAL_ID_PLACEHOLDERS),
        )
        .group_by(LiveCostSnapshot.advertiser_id, LiveCostSnapshot.dimension_id)
    ).all()
    return {
        "snapshotRows": sum(int(row[2] or 0) for row in rows),
        "advertisers": len({row[0] for row in rows}),
        "ids": sorted({row[1] for row in rows}),
    }


def _gap_list(
    db: Session,
    sku_reason: str,
    mixed: dict[str, Any],
    records: list[BindingItem],
) -> list[dict[str, str]]:
    gaps: list[dict[str, str]] = []
    placeholder = _placeholder_material_stats(db)
    if placeholder["snapshotRows"]:
        gaps.append(
            {
                "code": "materialId",
                "item": "素材ID 占位符",
                "impact": f"{placeholder['snapshotRows']} 行快照的素材ID为 {placeholder['ids']}，已排除在绑定率分母外",
                "detail": "占位素材无法建立素材-场次桥，需确认是否直播间画面或未分配 ID 的投放位",
            }
        )
    if sku_reason:
        gaps.append({"code": "N4", "item": "SKU 版本/价格/券/赠品时间线", "impact": "SKU版本要素绑定率为 0", "detail": sku_reason})
    session_missing = sum(1 for item in records if not item.elements["sessionId"])
    if session_missing:
        gaps.append(
            {
                "code": "session",
                "item": "素材-场次时间对齐",
                "impact": f"{session_missing} 条在投素材无场次绑定",
                "detail": "素材报表无计划维度，只能靠 5 分钟快照落点 + 状态事件时间窗推断",
            }
        )
    gaps.append(
        {
            "code": "plan",
            "item": "计划维度缺失",
            "impact": "计划ID 只能按账户唯一直播全域计划绑定",
            "detail": "uni_promotion/data/get 的素材维度不返回 plan_id；当前每账户仅 1 个直播计划，故按账户计划绑定",
        }
    )
    gaps.append(
        {
            "code": "flow",
            "item": "前端分配层字段缺失",
            "impact": "曝光/点击/进房/完播不可得",
            "detail": "库内 show_count/click_count/convert_count 全为 0，快照无这些字段",
        }
    )
    gaps.append(
        {
            "code": "carry",
            "item": "承接端字段缺失",
            "impact": "PV/UV/客单价/转化率/GPM 全部为 NULL",
            "detail": "罗盘/直播后台的场次-小时数据尚未接入",
        }
    )
    if mixed["count"]:
        gaps.append(
            {
                "code": "mixed",
                "item": "混合口径",
                "impact": f"{mixed['count']} 条素材-日跨多个场次",
                "detail": "同一素材同日跨场次无法拆分，禁止单素材归因，只能聚合到可比组",
            }
        )
    gaps.append(
        {
            "code": "N5",
            "item": "订单级退款缺失",
            "impact": "净ROI只能按1小时结算口径近似",
            "detail": "退款为汇总口径，不能追溯到订单",
        }
    )
    gaps.append(
        {
            "code": "freshness",
            "item": "变更日志未统一采集",
            "impact": "归因强度最高只能到 J1",
            "detail": "预算/出价/改价/主播换班等变更分散在批量任务与人工操作，未形成统一变更日志",
        }
    )
    return gaps


def _table_stats(db: Session) -> dict[str, Any]:
    def count(table) -> int:
        return int(db.scalar(select(func.count()).select_from(table)) or 0)

    session_hour_with_pv = int(
        db.scalar(
            select(func.count(DimSessionHour.id)).where(DimSessionHour.pv.is_not(None))
        )
        or 0
    )
    return {
        "metric_registry": count(MetricRegistry),
        "dim_session_hour": count(DimSessionHour),
        "dim_session_hour_with_pv": session_hour_with_pv,
        "dim_sku_version": count(DimSkuVersion),
        "bridge_material_session": count(BridgeMaterialSession),
        "fact_attribution": count(FactAttribution),
    }


def _acceptance(
    registry: dict[str, Any],
    binding_rate: float,
    mixed: dict[str, Any],
    all_four: int,
    denominator: int,
) -> list[dict[str, Any]]:
    return [
        {
            "rule": "R0.1",
            "name": "登记完整性",
            "target": "在用指标登记率 100%，分子/分母/窗口/更新时点/来源/版本/负责人齐全",
            "actual": f"{registry['complete']}/{registry['total']} 完整（{registry['completenessRate']:.2%}）",
            "passed": registry["complete"] == registry["total"],
        },
        {
            "rule": "R0.2",
            "name": "四要素绑定率",
            "target": "≥95% 才允许归因；<80% 应停止归因先修主数据",
            "actual": f"{all_four}/{denominator} = {binding_rate:.2%}",
            "passed": binding_rate >= BINDING_ALERT,
        },
        {
            "rule": "R0.3",
            "name": "混合口径检测",
            "target": "同素材同日跨场次必须标「混合口径」且禁止归因",
            "actual": f"检出 {mixed['count']} 条素材-日跨 ≥2 个场次",
            "passed": True,
        },
        {
            "rule": "R0.4",
            "name": "口径版本化",
            "target": "口径变更生成新版本，历史不回溯覆盖",
            "actual": "metric_registry 按 (metric_key, version) 唯一，当前 v1.0",
            "passed": True,
        },
        {
            "rule": "R0.5",
            "name": "新鲜度",
            "target": "素材日报 T+1 08:00、场次小时表 T+1 10:00、变更日志 ≤5 分钟",
            "actual": "场次小时表 T+0；素材日报未落库；变更日志未统一采集",
            "passed": False,
        },
    ]


# ---------------------------------------------------------------------------
# 一站式重建
# ---------------------------------------------------------------------------


def rebuild_all(
    db: Session,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    advertiser_ids: list[str] | None = None,
) -> dict[str, Any]:
    seeded = seed_metric_registry(db)
    hour_stats = rebuild_dim_session_hour(
        db, since=since, until=until, advertiser_ids=advertiser_ids
    )
    bridge_stats = rebuild_bridge_material_session(
        db, since=since, until=until, advertiser_ids=advertiser_ids
    )
    report = compute_binding_report(db)
    # 重建后状态缓存必须失效，否则横幅还是旧结果
    clear_status_cache()
    return {
        "registrySeeded": seeded,
        "sessionHour": hour_stats,
        "bridge": bridge_stats,
        "report": report,
    }


# ---------------------------------------------------------------------------
# 口径状态横幅（/m0/status）：缓存 + 超时降级
# ---------------------------------------------------------------------------

# 全量报告要扫素材快照 / 桥表 / 商品事实表，672MB 级 SQLite 上可能超过前端 30 秒超时。
# 这里做三件事：TTL 缓存、单飞后台刷新、超过预算先返回「统计中 + 商品覆盖等轻量部分」。
STATUS_CACHE_TTL_SECONDS = 60.0
STATUS_BUDGET_SECONDS = 6.0

_STATUS_LOCK = threading.Lock()
_STATUS: dict[str, Any] = {
    "payload": None,
    "at": 0.0,
    "inflight": False,
    "error": "",
}


def clear_status_cache() -> None:
    """清空状态缓存（重建 / 测试用）。"""
    with _STATUS_LOCK:
        _STATUS.update(payload=None, at=0.0, error="")


def _default_status_compute() -> dict[str, Any]:
    """后台刷新必须用独立会话：请求会话在响应返回后会被关闭。"""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        return compute_binding_report(db)
    finally:
        db.close()


def _start_status_compute(compute) -> None:
    with _STATUS_LOCK:
        if _STATUS["inflight"]:
            return
        _STATUS["inflight"] = True

    def runner() -> None:
        try:
            payload = compute()
            with _STATUS_LOCK:
                _STATUS.update(payload=payload, at=time.monotonic(), error="")
        except Exception as exc:  # noqa: BLE001 - 后台失败只记录，不影响接口返回
            with _STATUS_LOCK:
                _STATUS["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            with _STATUS_LOCK:
                _STATUS["inflight"] = False

    threading.Thread(target=runner, name="m0-status-compute", daemon=True).start()


def _degraded_status_payload(db: Session, reason: str) -> dict[str, Any]:
    """统计超时/失败时的降级响应：只给轻量且已确认的部分，绑定率明确标 null。

    绝不把绑定率写成 0：null 表示「还没算完」，前端显示「—」而不是「0%」。
    """
    today = (utcnow() + BEIJING_OFFSET).date()
    registry = registry_report(db)
    element_names = {
        "materialId": "素材ID",
        "planId": "计划ID",
        "sessionId": "场次ID",
        "skuVersion": "SKU版本",
    }
    return {
        "generatedAt": utcnow().isoformat(timespec="seconds"),
        "window": None,
        "degraded": True,
        "degradedReason": reason,
        "readiness": {
            "state": "统计中",
            "label": "口径统计中",
            "bindingRate": None,
            "thresholds": {"alert": BINDING_ALERT, "stop": BINDING_STOP},
            "message": (
                f"四要素绑定率统计超过 {int(STATUS_BUDGET_SECONDS)} 秒，后台继续计算；"
                f"商品覆盖/口径登记/表行数已返回，绑定率稍后刷新再看。原因：{reason}"
            ),
        },
        "binding": {
            "denominator": None,
            "allFour": None,
            "rate": None,
            "threeOfFour": {"bound": None, "rate": None, "note": "统计未完成"},
            "elements": {
                key: {"name": name, "bound": None, "rate": None}
                for key, name in element_names.items()
            },
            "sessionConfidence": {
                "bound": None,
                "highConfidence": None,
                "inferred": None,
                "highConfidenceRate": None,
                "note": "统计未完成",
            },
            "byAdvertiser": [],
            "samples": [],
        },
        "mixedScope": {"count": None, "rate": None, "top": []},
        "productCoverage": _product_coverage(db, today, today),
        "materialIdPlaceholders": _placeholder_material_stats(db),
        "bindingRules": BINDING_RULES,
        "gaps": [
            {
                "code": "timeout",
                "item": "四要素绑定率统计超时",
                "impact": "本次只返回轻量摘要，绑定率显示「—」，不代表 0",
                "detail": reason,
            }
        ],
        "freshness": _freshness(db),
        "registry": registry,
        "fieldInventory": field_inventory(),
        "tableStats": _table_stats(db),
        "acceptance": _acceptance(registry, 0.0, {"count": 0}, 0, 0),
        "cache": {"hit": False, "ageSeconds": 0.0},
    }


def status_payload(
    db: Session,
    *,
    budget_seconds: float = STATUS_BUDGET_SECONDS,
    background: bool | None = None,
    compute=None,
) -> dict[str, Any]:
    """`/m0/status` 专用：优先读缓存，未命中则限时等待后台计算，超时降级。

    - 内存库（测试 / 嵌入式）没有跨连接共享，必须同步算，不能起后台会话；
    - 文件库走后台线程 + 限时等待，任何情况下都不会把请求拖到 30 秒；
    - 有旧缓存时超时返回旧结果并标 `degraded=true`，不会整块变「不可用」。
    """
    url = getattr(db.get_bind(), "url", None)
    in_memory = (
        url is not None
        and url.get_backend_name() == "sqlite"
        and (not url.database or url.database == ":memory:")
    )
    if background is None:
        background = not in_memory
    if not background:
        payload = compute() if compute is not None else compute_binding_report(db)
        with _STATUS_LOCK:
            _STATUS.update(payload=payload, at=time.monotonic(), error="")
        return {**payload, "degraded": False, "cache": {"hit": False, "ageSeconds": 0.0}}

    with _STATUS_LOCK:
        cached = _STATUS["payload"]
        cached_at = float(_STATUS["at"] or 0.0)
        error = str(_STATUS["error"] or "")
    now = time.monotonic()
    if cached is not None and cached_at and now - cached_at < STATUS_CACHE_TTL_SECONDS:
        return {
            **cached,
            "degraded": False,
            "cache": {"hit": True, "ageSeconds": round(now - cached_at, 1)},
        }

    _start_status_compute(compute or _default_status_compute)
    deadline = now + max(float(budget_seconds), 0.0)
    while time.monotonic() < deadline:
        with _STATUS_LOCK:
            latest = _STATUS["payload"]
            latest_at = float(_STATUS["at"] or 0.0)
            error = str(_STATUS["error"] or "")
        if latest is not None and latest_at > cached_at:
            return {
                **latest,
                "degraded": False,
                "cache": {
                    "hit": False,
                    "ageSeconds": round(time.monotonic() - latest_at, 1),
                },
            }
        if error:
            break
        time.sleep(0.02)

    with _STATUS_LOCK:
        cached = _STATUS["payload"]
        cached_at = float(_STATUS["at"] or 0.0)
        error = str(_STATUS["error"] or "")
    if cached is not None:
        return {
            **cached,
            "degraded": True,
            "degradedReason": "统计超时，展示上次结果（后台继续刷新）",
            "cache": {"hit": True, "ageSeconds": round(time.monotonic() - cached_at, 1)},
        }
    return _degraded_status_payload(
        db, error or f"统计超过 {budget_seconds:g} 秒，后台继续计算"
    )


__all__ = [
    "M0_FIELD_INVENTORY",
    "BINDING_ALERT",
    "BINDING_STOP",
    "seed_metric_registry",
    "registry_report",
    "field_inventory",
    "build_session_windows",
    "rebuild_dim_session_hour",
    "rebuild_bridge_material_session",
    "compute_binding_report",
    "rebuild_all",
    "status_payload",
    "clear_status_cache",
]
