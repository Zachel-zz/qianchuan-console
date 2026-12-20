"""直播间盯盘 → 直播分析：场次维表 + 场次指标事实表。

口径来源（官方文档，2026-12 核对）：
1. 场次发现：GET /open_api/v3.0/report/live_room/analysis/get/
   返回 room_id / room_create_time / room_finish_time / room_status / room_title /
   room_cover，指标在 fields 对象里（std_ad_cost_amount_td 描述只有「消耗」，未标单位）。
   仅天级查询、最大 62 天、T+1 产出；filtering 必填（aweme_ids ≤10 或 room_ids ≤100）。
2. 场次指标：GET /open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/
   room_id 必填，返回 stat_cost_for_roi2（单位元）/ total_pay_order_gmv_for_roi2（元）/
   total_prepay_and_pay_order_roi2（整体支付ROI）/ 净成交 / 退款等；180 天。
   文档明确：dimension 为空时 stat_datetime 返回 room_id（不是时间），因此不能拿它推日期。

时间口径：库内时间列统一存无时区 UTC；stat_date 是北京开播日（跨零点场次归开播日）。
两张表都以平台原值为准：A 的消耗原值单独落 ad_cost_raw + ad_cost_unit，
不与 B 的 stat_cost_for_roi2 混用（A 是抖音号维度、含该抖音号下所有账户）。
"""
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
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


class DimLiveRoomSession(Base):
    """直播间场次维表：一场直播一行。

    - room_start_at / room_end_at：A 的 room_create_time / room_finish_time（北京）转 UTC；
      场次时间以 A 为准，不用计划状态事件覆盖。
    - status_event_at：本地 live_plan_status_events 里同账户最近的 DELIVERY_OK 观测时间（UTC），
      只用于交叉校准；与 A 相差 >10 分钟时 window_mismatch=True 并保留双值。
    - stat_date：北京开播日，跨零点场次归开播日（业务口径，见服务层说明）。
    """

    __tablename__ = "dim_live_room_session"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "room_id", "room_start_at", name="uq_live_room_session"
        ),
        Index("ix_live_room_session_adv_start", "advertiser_id", "room_start_at"),
        Index("ix_live_room_session_adv_date", "advertiser_id", "stat_date"),
        Index("ix_live_room_session_status", "advertiser_id", "room_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    room_id: Mapped[str] = mapped_column(String(32), nullable=False)
    aweme_id: Mapped[str] = mapped_column(String(32), default="")
    anchor_nick: Mapped[str] = mapped_column(String(128), default="")
    room_title: Mapped[str] = mapped_column(String(255), default="")
    room_cover: Mapped[str] = mapped_column(String(500), default="")
    # today_live 返回的抖音头像 / 抖音号昵称：aweme_avatar 是签名直链（会过期），
    # 只作缓存原值；页面统一读后端代理地址，不直接长期缓存该 URL。
    aweme_avatar: Mapped[str] = mapped_column(String(512), default="")
    aweme_name: Mapped[str] = mapped_column(String(128), default="")
    aweme_avatar_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    room_start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    room_end_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    room_status: Mapped[str] = mapped_column(String(16), default="")
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    # platform=开播时间来自 A；fallback_day=A 未返回开播时间，按查询日 00:00（北京）兜底
    start_basis: Mapped[str] = mapped_column(String(16), default="platform")
    source: Mapped[str] = mapped_column(String(40), default="live_room_analysis")
    # 接口原值（北京时间字符串），便于对账；不做二次换算
    start_time_raw: Mapped[str] = mapped_column(String(32), default="")
    end_time_raw: Mapped[str] = mapped_column(String(32), default="")
    window_mismatch: Mapped[bool] = mapped_column(Boolean, default=False)
    status_event_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status_event_status: Mapped[str] = mapped_column(String(32), default="")
    mismatch_reason: Mapped[str] = mapped_column(String(200), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # 场次商品 / 人群可用性（today_live 两个接口只对当日场次有效）：
    # 状态机 not_pulled / ok / empty / unavailable / error，绝不用空列表冒充「0 个商品」
    products_status: Mapped[str] = mapped_column(String(16), default="not_pulled")
    products_error: Mapped[str] = mapped_column(String(400), default="")
    # 实测结论（如历史场次试探一次是否仍能返回商品），与错误原因分开
    products_note: Mapped[str] = mapped_column(String(400), default="")
    products_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    audience_status: Mapped[str] = mapped_column(String(16), default="not_pulled")
    audience_error: Mapped[str] = mapped_column(String(400), default="")
    audience_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactLiveRoomSessionMetrics(Base):
    """场次指标事实表：B 接口一场一行（按 账户+场次+开播日 唯一，幂等 upsert）。

    cost/gmv/roi 等全部是 B 的乘方口径原值（单位元 / 倍），不做二次换算；
    ad_cost_raw 是 A 的 std_ad_cost_amount_td 原值，只用于与场次消耗交叉核对，
    因官方文档未标注该字段单位（且 A 是抖音号维度、含所有账户），不能直接相加或替代。
    """

    __tablename__ = "fact_live_room_session_metrics"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "room_id", "stat_date", name="uq_live_room_session_metrics"
        ),
        Index("ix_fact_live_room_metrics_adv_date", "advertiser_id", "stat_date"),
        Index("ix_fact_live_room_metrics_room", "advertiser_id", "room_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    room_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    cost: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Float, default=0)
    roi: Mapped[float] = mapped_column(Float, default=0)
    settle_amount: Mapped[float] = mapped_column(Float, default=0)
    settle_order_count: Mapped[float] = mapped_column(Float, default=0)
    settle_roi: Mapped[float] = mapped_column(Float, default=0)
    refund_amount: Mapped[float] = mapped_column(Float, default=0)
    refund_order_count: Mapped[float] = mapped_column(Float, default=0)
    pay_order_count: Mapped[float] = mapped_column(Float, default=0)
    # A 的消耗原值：单位未知，必须与单位字段一起读
    ad_cost_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    ad_cost_unit: Mapped[str] = mapped_column(String(16), default="unknown")
    metric_source: Mapped[str] = mapped_column(String(48), default="uni_promotion_room")
    # platform=B 直接返回 ROI；computed=平台未返回、用 GMV/消耗 兜底算出
    roi_source: Mapped[str] = mapped_column(String(16), default="platform")
    # B 原始 stat_datetime（dimension 为空时官方返回 room_id）
    stat_datetime_raw: Mapped[str] = mapped_column(String(64), default="")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    pull_status: Mapped[str] = mapped_column(String(16), default="ok")
    pull_error: Mapped[str] = mapped_column(String(255), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactLiveSessionProduct(Base):
    """场次 × 商品事实：today_live/room/product_list/get 一场一商品一行。

    口径（官方字段名，2026-12 核对；来源见 docs/implementation.md「场次商品与直播间人群」）：
    - productId 是 SPU，接口没有 SKU 字段；
    - 金额字段文档只标 float、未写单位 → 原值落库 + unit=unknown，禁止换算；
    - `luban_live_pay_order_gmv`（营销GMV）与 `live_pay_order_gmv_alias`（累积GMV）
      是两个口径，分开存，不能相加；
    - 接口无 date_time → 只有当日/在播场次拿得到；历史场次 products 一律 unavailable，
      不允许用 0 补。

    唯一键：(advertiser_id, room_id, stat_date, product_id)，重复拉取幂等 upsert。
    """

    __tablename__ = "fact_live_session_product"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id",
            "room_id",
            "stat_date",
            "product_id",
            name="uq_live_session_product",
        ),
        Index("ix_fact_live_product_adv_date", "advertiser_id", "stat_date"),
        Index("ix_fact_live_product_room", "advertiser_id", "room_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    room_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    product_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="")
    img_url: Mapped[str] = mapped_column(String(512), default="")
    # BEINGEXPLAIN / HASEXPLAIN / UNEXPLAIN（官方枚举原文）
    explain_status: Mapped[str] = mapped_column(String(32), default="")
    explain_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    # live_cost_per_product：商品消耗（单位未标注，unit=unknown）
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    # luban_live_pay_order_gmv：营销 GMV；alias 是全店累积 GMV，两列分开
    gmv: Mapped[float | None] = mapped_column(Float, nullable=True)
    gmv_alias: Mapped[float | None] = mapped_column(Float, nullable=True)
    pay_order_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    pay_order_count_alias: Mapped[float | None] = mapped_column(Float, nullable=True)
    # live_pay_order_roi_per_product：直接支付 ROI（比值，不是金额）
    roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    inventory: Mapped[float | None] = mapped_column(Float, nullable=True)
    refund_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_amount_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_count_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_rate_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_roi_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_cost_7d: Mapped[float | None] = mapped_column(Float, nullable=True)
    click_pay_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    gpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 上架时间：官方原值字符串（北京时间），不做二次换算
    bind_time: Mapped[str] = mapped_column(String(32), default="")
    unit: Mapped[str] = mapped_column(String(16), default="unknown")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    pull_status: Mapped[str] = mapped_column(String(16), default="ok")
    pull_error: Mapped[str] = mapped_column(String(400), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactLiveRoomAudience(Base):
    """直播间人群快照：today_live/room/user/get 一条分布一行（最新快照，可重复覆盖）。

    官方口径：dimension 只有 CITY / GENDER / AGE；action_event 只有 ENTER / PAY；
    flow_source 只有 ALL / PC；返回人数（value），不是占比 —— 占比由服务层按同一
    dimension+action_event 的合计现算，不落库，避免快照之间混算。
    """

    __tablename__ = "fact_live_room_audience"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id",
            "room_id",
            "stat_date",
            "dimension",
            "action_event",
            "value_label",
            name="uq_live_room_audience",
        ),
        Index("ix_fact_live_audience_adv_date", "advertiser_id", "stat_date"),
        Index("ix_fact_live_audience_room", "advertiser_id", "room_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    room_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    # CITY / GENDER / AGE
    dimension: Mapped[str] = mapped_column(String(16), nullable=False)
    # ENTER（进入直播间） / PAY（支付成功）
    action_event: Mapped[str] = mapped_column(String(16), nullable=False)
    flow_source: Mapped[str] = mapped_column(String(16), default="ALL")
    # 城市名 / 性别枚举 / 年龄段等官方原值
    value_label: Mapped[str] = mapped_column(String(64), nullable=False)
    value_count: Mapped[float] = mapped_column(Float, default=0)
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    pull_status: Mapped[str] = mapped_column(String(16), default="ok")
    pull_error: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
