"""品牌管理：品牌主数据、品牌下账号、矩阵号绑定账号、矩阵号绑定主播。

边界（设计稿 v1.1）：
- 品牌是共用基础信息的主实体，四段画像挂在品牌上，账号共享不重复存；
- 千川账号只存 advertiser_id 指针，名称/授权状态实时读 advertisers，不复制预算/余额/ROI；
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

ACCOUNT_TYPES = ("doudian", "qianchuan", "matrix")
ACCOUNT_STATUSES = ("active", "disabled", "archived")
BRAND_STATUSES = ("active", "archived")
PROFILE_STATUSES = ("empty", "draft", "confirmed")
PROFILE_KEYS = ("audience", "positioning", "tone", "target_customer")
MATRIX_ROLES = ("primary_shop", "primary_qc", "member")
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


class DimBrandAccount(Base):
    """品牌下的账号：doudian（抖店）/ qianchuan（千川）/ matrix（矩阵号/抖音号）。

    external_id 是全局唯一键（account_type + external_id），三个专用列是与现有表的 join 键，
    只允许服务层一处写入，保证「类型 ↔ 专用列」一致。
    """

    __tablename__ = "dim_brand_account"
    __table_args__ = (
        UniqueConstraint("account_type", "external_id", name="uq_brand_account_external"),
        Index("ix_brand_account_brand", "brand_id", "account_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 归档品牌不级联删账号
    brand_id: Mapped[int] = mapped_column(
        ForeignKey("dim_brand.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    account_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # 抖店=shop_id、千川=advertiser_id、矩阵号=aweme_id
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), default="")
    shop_id: Mapped[str] = mapped_column(String(64), default="")
    advertiser_id: Mapped[str | None] = mapped_column(
        ForeignKey("advertisers.advertiser_id"), nullable=True, index=True
    )
    aweme_id: Mapped[str] = mapped_column(String(32), default="")
    # active / disabled / archived（解绑不物理删除）
    status: Mapped[str] = mapped_column(String(16), default="active")
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class BridgeBrandMatrixAccount(Base):
    """矩阵号 ↔ 抖店/千川账号（多对多）。矩阵号不挂矩阵号；千川账号只能属一个矩阵号。"""

    __tablename__ = "bridge_brand_matrix_account"
    __table_args__ = (
        UniqueConstraint("matrix_account_id", "account_id", name="uq_brand_matrix_member"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    matrix_account_id: Mapped[int] = mapped_column(
        ForeignKey("dim_brand_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[int] = mapped_column(
        ForeignKey("dim_brand_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # primary_shop / primary_qc / member
    role: Mapped[str] = mapped_column(String(16), default="member")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BridgeBrandMatrixHost(Base):
    """矩阵号 ↔ 主播（多对多）：主播主数据仍是 live_host，一行即一条在岗关系。"""

    __tablename__ = "bridge_brand_matrix_host"
    __table_args__ = (
        UniqueConstraint("matrix_account_id", "host_id", name="uq_brand_matrix_host"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    matrix_account_id: Mapped[int] = mapped_column(
        ForeignKey("dim_brand_account.id", ondelete="CASCADE"), nullable=False, index=True
    )
    host_id: Mapped[str] = mapped_column(
        ForeignKey("live_host.host_id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # 主主播：同一矩阵号仅一人为真（服务层保证）
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    # active / ended（离岗保留历史，重新上岗改回 active，不新增行）
    status: Mapped[str] = mapped_column(String(16), default="active")
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
