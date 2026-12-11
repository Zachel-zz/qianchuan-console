"""M0 口径契约与四要素绑定：指标登记 + 场次/商品版本/素材-场次/归因沉淀。

设计约束（对应《第一批落地实施方案》M0）：
1. 指标口径一指标一行，分子/分母/窗口/更新时点/来源/口径版本/负责人缺一即置灰；
2. 场次-小时表只落「能取到的事实字段」，PV/UV/客单价/转化率/GPM 等没有来源的列
   保持 NULL，禁止用 0 冒充；
3. 素材-场次桥只记录由真实快照时间窗推导出的绑定，并显式带对齐方式与置信度；
4. 归因表 M0 只建结构，不写结论（M2 才产生）。
"""
from datetime import date, datetime

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.db.base import Base


class MetricRegistry(Base):
    """指标口径登记表：一指标一行，口径变更生成新版本、不回溯覆盖历史。"""

    __tablename__ = "metric_registry"
    __table_args__ = (
        UniqueConstraint("metric_key", "version", name="uq_metric_registry_version"),
        Index("ix_metric_registry_key", "metric_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    metric_key: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    business_def: Mapped[str] = mapped_column(String(500), default="")
    numerator: Mapped[str] = mapped_column(String(200), default="")
    denominator: Mapped[str] = mapped_column(String(200), default="")
    stat_window: Mapped[str] = mapped_column(String(80), default="")
    update_time: Mapped[str] = mapped_column(String(40), default="")
    data_source: Mapped[str] = mapped_column(String(120), default="")
    granularity: Mapped[str] = mapped_column(String(40), default="")
    comparability: Mapped[str] = mapped_column(String(200), default="")
    version: Mapped[str] = mapped_column(String(16), default="v1.0")
    owner: Mapped[str] = mapped_column(String(64), default="")
    # ready=字段齐全且已取到数；pending=口径已登记但缺数据；grey=登记不完整，禁止归因
    status: Mapped[str] = mapped_column(String(12), default="pending")
    note: Mapped[str] = mapped_column(String(500), default="")
    effective_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class DimSessionHour(Base):
    """场次-小时承接维表。

    事实来源：live_plan_status_events 切场次（开播/下播精确到 ±1 分钟），
    live_cost_snapshots(scope=account) 的 5 分钟日累计差分得到小时增量。
    没有来源的承接字段（PV/UV/人均观看/客单价/转化率/GPM/流量来源）一律 NULL。
    """

    __tablename__ = "dim_session_hour"
    __table_args__ = (
        UniqueConstraint("session_id", "stat_date", "stat_hour", name="uq_session_hour"),
        Index("ix_session_hour_adv_date", "advertiser_id", "stat_date"),
        Index("ix_session_hour_session", "session_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(96), nullable=False)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plan_id: Mapped[str] = mapped_column(String(64), default="")
    # 北京日期与小时：业务按自然日/整点复盘，库里其余时间字段仍是 UTC
    stat_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    stat_hour: Mapped[int] = mapped_column(Integer, default=0)
    hour_start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    anchor_name: Mapped[str] = mapped_column(String(128), default="")
    # 场次主推 SKU：当前无商品后台来源，保持 NULL
    main_sku: Mapped[str | None] = mapped_column(String(64), nullable=True)

    live_minutes: Mapped[float] = mapped_column(Float, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Float, default=0)
    settle_amount: Mapped[float] = mapped_column(Float, default=0)
    settle_order_count: Mapped[float] = mapped_column(Float, default=0)
    pay_order_count: Mapped[float] = mapped_column(Float, default=0)
    refund_amount: Mapped[float] = mapped_column(Float, default=0)

    # 下面 7 列为承接端字段：当前没有数据源，统一 NULL，禁止写 0
    pv: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uv: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_watch_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    aov: Mapped[float | None] = mapped_column(Float, nullable=True)
    cvr: Mapped[float | None] = mapped_column(Float, nullable=True)
    gpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    traffic_source_split: Mapped[str | None] = mapped_column(Text, nullable=True)

    snapshot_count: Mapped[int] = mapped_column(Integer, default=0)
    coverage_minutes: Mapped[float] = mapped_column(Float, default=0)
    data_source: Mapped[str] = mapped_column(String(80), default="live_cost_snapshots")
    freshness_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0)
    pending_reason: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class DimSkuVersion(Base):
    """商品/SKU 版本时间线：价格、券、赠品、到手量、库存的生效区间。

    当前千川/罗盘数据里没有任何 SKU 字段，本表 M0 只建结构，行数为 0；
    绑定率校验会因此把「SKU 版本」要素判为未绑定，这是真实缺口而不是程序错误。
    """

    __tablename__ = "dim_sku_version"
    __table_args__ = (
        UniqueConstraint("sku_id", "version", name="uq_sku_version"),
        Index("ix_sku_version_effective", "sku_id", "effective_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(32), default="v1")
    effective_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expire_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    coupon: Mapped[str] = mapped_column(String(200), default="")
    gift: Mapped[str] = mapped_column(String(200), default="")
    # 到手量：买赠后的实际到手件数/规格
    net_qty: Mapped[str] = mapped_column(String(120), default="")
    stock: Mapped[int | None] = mapped_column(Integer, nullable=True)
    change_no: Mapped[str] = mapped_column(String(64), default="")
    source: Mapped[str] = mapped_column(String(40), default="manual")
    evidence: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BridgeMaterialSession(Base):
    """素材-场次连接桥。

    对齐方式：snapshot_increment_time_window —— 素材 5 分钟快照增量落点位于场次窗口内；
    置信度 <0.8 的绑定在报表/看板标「推断对齐」，不进入强归因。
    计划 ID 取场次所属直播计划（实测每个账户仅一个直播全域计划）。
    """

    __tablename__ = "bridge_material_session"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "material_id", "session_id", name="uq_bridge_material_session"),
        Index("ix_bridge_material", "advertiser_id", "material_id"),
        Index("ix_bridge_session", "session_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(64), default="")
    session_id: Mapped[str] = mapped_column(String(96), nullable=False)
    session_start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    session_end_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    align_method: Mapped[str] = mapped_column(String(48), default="snapshot_increment_time_window")
    confidence: Mapped[float] = mapped_column(Float, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Float, default=0)
    order_count: Mapped[float] = mapped_column(Float, default=0)
    snapshot_count: Mapped[int] = mapped_column(Integer, default=0)
    evidence: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactAttribution(Base):
    """归因沉淀表：M0 只建结构，M2 才写归因结论。"""

    __tablename__ = "fact_attribution"
    __table_args__ = (
        UniqueConstraint("attribution_id", name="uq_fact_attribution"),
        Index("ix_fact_attr_object", "object_type", "object_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attribution_id: Mapped[str] = mapped_column(String(64), nullable=False)
    object_type: Mapped[str] = mapped_column(String(24), nullable=False)  # material|session|sku
    object_id: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[str] = mapped_column(String(96), default="")
    stat_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # flow=流量端；carry=承接端
    level: Mapped[str] = mapped_column(String(16), default="flow")
    contribution_item: Mapped[str] = mapped_column(String(48), default="")
    contribution_value: Mapped[float] = mapped_column(Float, default=0)
    delta_value: Mapped[float] = mapped_column(Float, default=0)
    evidence_id: Mapped[str] = mapped_column(String(96), default="")
    comparability: Mapped[str] = mapped_column(String(24), default="")
    j_level: Mapped[str] = mapped_column(String(8), default="J0")
    pending_verification: Mapped[str] = mapped_column(String(500), default="")
    owner: Mapped[str] = mapped_column(String(64), default="")
    rule_version: Mapped[str] = mapped_column(String(16), default="v1.0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
