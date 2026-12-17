"""抖店（罗盘/店铺后台）导出的周汇总表。

来源：抖店后台「数据 → 商品 / 内容 / 直播」按周导出的 Excel（用户手动导出后导入）。
粒度：店铺 × 周期（导出的统计日期区间），不是日粒度。
键：advertiser_id + period_start + period_end + 业务主键；同一周期重复导入整段覆盖。
作用：补齐千川侧拿不到的「店铺口径」数据——商品曝光/点击/加购/成交/退款、
挂车短视频的观看/完播/引流直播间/绑定商品、直播间商品场次的曝光点击转化，
用来和千川素材（material_id ↔ 抖店 短视频ID = aweme_item_id）对齐。
空值一律 None，前端显示「—」，不冒充 0。
"""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.db.base import Base


class _DoudianBase:
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    shop_name: Mapped[str] = mapped_column(String(128), default="")
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    source_file: Mapped[str] = mapped_column(String(255), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class DoudianShopCarrierWeekly(_DoudianBase, Base):
    """店铺 × 类目 × 载体（直播/短视频/商品卡…）周汇总。"""

    __tablename__ = "doudian_shop_carrier_weekly"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "period_start", "period_end", "carrier", "cat1", "cat2", "cat3", "cat4",
            name="uq_dd_shop_carrier",
        ),
        Index("ix_dd_shop_carrier_adv", "advertiser_id"),
    )

    carrier: Mapped[str] = mapped_column(String(32), default="")          # 载体类型：直播 / 短视频 / 商品卡
    account_type: Mapped[str] = mapped_column(String(32), default="")     # 自营 / 合作
    cat1: Mapped[str] = mapped_column(String(64), default="")
    cat2: Mapped[str] = mapped_column(String(64), default="")
    cat3: Mapped[str] = mapped_column(String(64), default="")
    cat4: Mapped[str] = mapped_column(String(64), default="")
    gmv: Mapped[float | None] = mapped_column(Float, nullable=True)                   # 成交金额
    pay_amount: Mapped[float | None] = mapped_column(Float, nullable=True)           # 用户支付金额
    orders: Mapped[float | None] = mapped_column(Float, nullable=True)               # 成交订单数
    items: Mapped[float | None] = mapped_column(Float, nullable=True)                # 成交件数
    buyers: Mapped[float | None] = mapped_column(Float, nullable=True)               # 成交人数
    aov: Mapped[float | None] = mapped_column(Float, nullable=True)                  # 客单价
    net_gmv: Mapped[float | None] = mapped_column(Float, nullable=True)              # 净成交金额
    net_orders: Mapped[float | None] = mapped_column(Float, nullable=True)
    ad_gmv: Mapped[float | None] = mapped_column(Float, nullable=True)               # 投放贡献成交金额
    ad_share: Mapped[float | None] = mapped_column(Float, nullable=True)             # 投放贡献成交占比
    settle_amount: Mapped[float | None] = mapped_column(Float, nullable=True)        # 结算金额
    refund_amount: Mapped[float | None] = mapped_column(Float, nullable=True)        # 成交退款金额


class DoudianProductCarrierWeekly(_DoudianBase, Base):
    """商品 × 载体 周汇总：曝光/点击/加购/成交/退款（店铺口径）。"""

    __tablename__ = "doudian_product_carrier_weekly"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "period_start", "period_end", "product_id", "carrier", name="uq_dd_product_carrier"),
        Index("ix_dd_product_adv", "advertiser_id", "product_id"),
    )

    product_id: Mapped[str] = mapped_column(String(32), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), default="")
    carrier: Mapped[str] = mapped_column(String(32), default="")
    account_type: Mapped[str] = mapped_column(String(32), default="")
    cat1: Mapped[str] = mapped_column(String(64), default="")
    cat2: Mapped[str] = mapped_column(String(64), default="")
    cat3: Mapped[str] = mapped_column(String(64), default="")
    cat4: Mapped[str] = mapped_column(String(64), default="")
    pay_amount: Mapped[float | None] = mapped_column(Float, nullable=True)          # 用户支付金额
    orders: Mapped[float | None] = mapped_column(Float, nullable=True)
    items: Mapped[float | None] = mapped_column(Float, nullable=True)
    buyers: Mapped[float | None] = mapped_column(Float, nullable=True)
    new_buyers: Mapped[float | None] = mapped_column(Float, nullable=True)
    old_buyers: Mapped[float | None] = mapped_column(Float, nullable=True)
    gpm: Mapped[float | None] = mapped_column(Float, nullable=True)                 # 千次曝光支付
    show_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)            # 商品曝光次数
    click_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)           # 点击次数
    cart_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)            # 加购次数
    show_persons: Mapped[float | None] = mapped_column(Float, nullable=True)
    click_persons: Mapped[float | None] = mapped_column(Float, nullable=True)
    cart_persons: Mapped[float | None] = mapped_column(Float, nullable=True)
    ctr: Mapped[float | None] = mapped_column(Float, nullable=True)                 # 商品曝光点击率（%）原样
    click_cvr: Mapped[float | None] = mapped_column(Float, nullable=True)           # 点击成交转化率（%）原样
    refund_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    refund_orders: Mapped[float | None] = mapped_column(Float, nullable=True)


class DoudianLiveRoomProductWeekly(_DoudianBase, Base):
    """直播间 × 商品 场次：每场直播的真实开播/下播时间 + 该商品的曝光/点击/成交。"""

    __tablename__ = "doudian_live_room_product"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "room_id", "start_at", "product_id", name="uq_dd_room_product"),
        Index("ix_dd_room_adv", "advertiser_id"),
    )

    room_id: Mapped[str] = mapped_column(String(32), nullable=False)
    room_name: Mapped[str] = mapped_column(String(128), default="")
    product_id: Mapped[str] = mapped_column(String(32), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), default="")
    anchor_id: Mapped[str] = mapped_column(String(32), default="")
    anchor_name: Mapped[str] = mapped_column(String(64), default="")
    account_type: Mapped[str] = mapped_column(String(32), default="")
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    buyers: Mapped[float | None] = mapped_column(Float, nullable=True)
    orders: Mapped[float | None] = mapped_column(Float, nullable=True)
    items: Mapped[float | None] = mapped_column(Float, nullable=True)
    pay_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    show_persons: Mapped[float | None] = mapped_column(Float, nullable=True)        # 商品曝光人数
    click_persons: Mapped[float | None] = mapped_column(Float, nullable=True)       # 商品点击人数
    ctr: Mapped[float | None] = mapped_column(Float, nullable=True)                 # 曝光点击率(人数) %
    cvr: Mapped[float | None] = mapped_column(Float, nullable=True)                 # 点击成交转化率(人数) %


class _DoudianVideoBase(_DoudianBase):
    video_id: Mapped[str] = mapped_column(String(32), nullable=False)      # = 抖音 aweme_item_id
    title: Mapped[str] = mapped_column(String(512), default="")
    account_type: Mapped[str] = mapped_column(String(32), default="")     # 自营 / 合作
    anchor_id: Mapped[str] = mapped_column(String(32), default="")
    anchor_name: Mapped[str] = mapped_column(String(64), default="")
    publish_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_url: Mapped[str] = mapped_column(String(512), default="")
    views: Mapped[float | None] = mapped_column(Float, nullable=True)              # 观看次数
    live_entries: Mapped[float | None] = mapped_column(Float, nullable=True)       # 引流直播间次数
    live_entry_ctr: Mapped[float | None] = mapped_column(Float, nullable=True)     # 直播入口点击率 %
    avg_watch_sec: Mapped[float | None] = mapped_column(Float, nullable=True)      # 次均观看时长
    likes: Mapped[float | None] = mapped_column(Float, nullable=True)
    comments: Mapped[float | None] = mapped_column(Float, nullable=True)
    follows: Mapped[float | None] = mapped_column(Float, nullable=True)
    finish_rate: Mapped[float | None] = mapped_column(Float, nullable=True)        # 完播率(次数) %


class DoudianVideoCartWeekly(_DoudianVideoBase, Base):
    """挂车短视频：抖店口径的观看/完播/引流直播间 + 绑定商品 + 短视频支付。"""

    __tablename__ = "doudian_video_cart_weekly"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "period_start", "period_end", "video_id", name="uq_dd_video_cart"),
        Index("ix_dd_video_cart_adv", "advertiser_id", "video_id"),
    )

    product_id: Mapped[str] = mapped_column(String(32), default="")       # 绑定商品ID
    product_name: Mapped[str] = mapped_column(String(255), default="")
    product_clicks: Mapped[float | None] = mapped_column(Float, nullable=True)     # 商品点击次数
    pay_amount: Mapped[float | None] = mapped_column(Float, nullable=True)        # 短视频用户支付金额
    orders: Mapped[float | None] = mapped_column(Float, nullable=True)            # 成交订单数
    gpm: Mapped[float | None] = mapped_column(Float, nullable=True)               # 千次观看用户支付金额
    product_shows: Mapped[float | None] = mapped_column(Float, nullable=True)     # 商品曝光次数
    product_ctr: Mapped[float | None] = mapped_column(Float, nullable=True)       # 商品曝光点击率 %
    commission: Mapped[float | None] = mapped_column(Float, nullable=True)        # 预估佣金支出


class DoudianVideoNoCartWeekly(_DoudianVideoBase, Base):
    """非挂车短视频（多为合作达人视频）：只有内容侧数据，没有商品/支付。"""

    __tablename__ = "doudian_video_nocart_weekly"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "period_start", "period_end", "video_id", name="uq_dd_video_nocart"),
        Index("ix_dd_video_nocart_adv", "advertiser_id", "video_id"),
    )
