"""品牌管理：品牌、抖音号、千川账号↔抖音号、抖音号↔主播。

结构（v2 简化口径）：
- 品牌只挂「抖音号」（aweme_id + aweme_name + avatar），抖音号是账号层，也是主播挂载点；
- 千川账号不再手工建档，由 `aweme/authorized/get` 同步出的「千川账号 ↔ 抖音号」关系派生，
  品牌详情只读展示每个抖音号下关联的千川账号；
- 主播主数据仍在 live_host，本模块只加绑定桥表，不改 host_id 语义与 live_host 字段；
- 只新增 4 张表，不改任何现有表结构。
"""
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.db.base import Base

BRAND_STATUSES = ("active", "archived")
PROFILE_STATUSES = ("empty", "draft", "confirmed")
PROFILE_KEYS = ("audience", "positioning", "tone", "target_customer")
HOST_BINDING_STATUSES = ("active", "ended")


class DimBrand(Base):
    """品牌：共用基础信息与四段画像的主实体。"""

    __tablename__ = "dim_brand"
    __table_args__ = (
        UniqueConstraint("code", name="uq_dim_brand_code"),
        UniqueConstraint("name", name="uq_dim_brand_name"),
        Index("ix_dim_brand_status", "status"),
        Index("ix_dim_brand_sort", "sort_order", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # seed 幂等键：keigan / nans / dushu / flowersays
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    subtitle: Mapped[str] = mapped_column(String(160), default="")
    # 与 advertisers.industry 词表对齐：女装 / 男装 / 其他服装配饰
    category: Mapped[str] = mapped_column(String(32), default="")
    # null 表示未提供，不用空串冒充
    logo_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_url: Mapped[str] = mapped_column(String(512), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # active / archived（归档=软删，默认列表不出现）
    status: Mapped[str] = mapped_column(String(16), default="active")
    # 画像四段：{audience, positioning, tone, target_customer}，每段 {title, content}
    profile_json: Mapped[str] = mapped_column(Text, default="{}")
    # empty（未导入）/ draft（已导入待确认）/ confirmed（业务已确认）
    profile_status: Mapped[str] = mapped_column(String(16), default="empty")
    # 画像最近变更时间，同时作为乐观锁 token
    profile_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class DimAwemeAccount(Base):
    """抖音号（开播/内容载体），品牌归属可为空（已识别但未绑定品牌）。"""

    __tablename__ = "dim_aweme_account"
    __table_args__ = (
        UniqueConstraint("aweme_id", name="uq_dim_aweme_account"),
        Index("ix_dim_aweme_brand", "brand_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 抖音号的 aweme_id（与 dim_live_room_session.aweme_id、advertisers.aweme_id 对齐）
    aweme_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # 未绑定品牌时为 null，等页面人工绑定
    brand_id: Mapped[int | None] = mapped_column(
        ForeignKey("dim_brand.id", ondelete="SET NULL"), nullable=True
    )
    aweme_name: Mapped[str] = mapped_column(String(128), default="")
    # 头像直链可能过期，只存最近一次同步值
    avatar: Mapped[str] = mapped_column(String(512), default="")
    # 最近一次从数据源识别到的时间（不是业务变更时间）
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class BridgeAdvertiserAweme(Base):
    """千川账号 ↔ 抖音号（多对多，由授权抖音号接口同步，来源可追溯）。"""

    __tablename__ = "bridge_advertiser_aweme"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "aweme_id", name="uq_advertiser_aweme"),
        Index("ix_bridge_adv_aweme_aweme", "aweme_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(
        ForeignKey("advertisers.advertiser_id"), nullable=False, index=True
    )
    aweme_id: Mapped[str] = mapped_column(
        ForeignKey("dim_aweme_account.aweme_id", ondelete="CASCADE"), nullable=False, index=True
    )
    # aweme_authorized_get（授权抖音号接口）/ advertiser_fallback（advertisers.aweme_id 兜底）
    source: Mapped[str] = mapped_column(String(32), default="")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class BridgeAwemeHost(Base):
    """抖音号 ↔ 主播（多对多）：主播主数据仍是 live_host，一行即一条在岗关系。"""

    __tablename__ = "bridge_aweme_host"
    __table_args__ = (
        UniqueConstraint("aweme_id", "host_id", name="uq_aweme_host"),
        Index("ix_bridge_aweme_host_host", "host_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    aweme_id: Mapped[str] = mapped_column(
        ForeignKey("dim_aweme_account.aweme_id", ondelete="CASCADE"), nullable=False, index=True
    )
    host_id: Mapped[str] = mapped_column(
        ForeignKey("live_host.host_id", ondelete="RESTRICT"), nullable=False
    )
    # 主主播：同一抖音号仅一人为真（服务层保证）
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    # active / ended（离岗保留历史，重新上岗改回 active，不新增行）
    status: Mapped[str] = mapped_column(String(16), default="active")
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
