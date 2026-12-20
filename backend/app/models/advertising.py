"""广告账户、店铺映射、直播间、平台凭证、计划、素材。"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.db.base import Base


class Advertiser(Base):
    """千川投放账户。

    auth_status 表达授权维度：authorized / pending(无权限)。
    是否有数据由 last_sync_status + 当日指标决定，二者不可混用。
    """

    __tablename__ = "advertisers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    industry: Mapped[str] = mapped_column(String(32), default="")  # 女装/男装/其他服装配饰
    auth_status: Mapped[str] = mapped_column(String(16), default="authorized")  # authorized|pending
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|disabled
    daily_budget: Mapped[float] = mapped_column(Float, default=0)
    business_mode: Mapped[str] = mapped_column(String(32), default="live")  # live|product
    # 账户余额 / 综合ROI目标：来自不同千川接口（余额接口、计划 roi2_goal），取不到时为 None
    balance: Mapped[float | None] = mapped_column(Float, nullable=True)
    balance_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    balance_error: Mapped[str] = mapped_column(String(255), default="")
    # 消耗节奏基线（近 N 天同一时段日均消耗），供「消耗偏慢」告警使用
    pace_today_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    pace_baseline_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    pace_sample_days: Mapped[int] = mapped_column(Integer, default=0)
    pace_window_hours: Mapped[int] = mapped_column(Integer, default=0)
    pace_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pace_error: Mapped[str] = mapped_column(String(255), default="")
    roi_target: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 账户日预算为「不限」时接口返回 0，这里单独标记，避免把 0 当成 0 元
    budget_unlimited: Mapped[bool] = mapped_column(Boolean, default=False)
    # 抖店店铺维度预留：现在只填广告主侧，shop_id 可空
    shop_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 投放状态：uni_promotion/list 返回的官方 status 原文（如 LIVE_ROOM_OFF），
    # 不做「直播中 / 未直播」二态映射；仅 LIVE_ROOM_OFF 带「关联直播间未开播」语义。
    delivery_status: Mapped[str] = mapped_column(String(32), default="")
    delivery_opt_status: Mapped[str] = mapped_column(String(16), default="")
    delivery_plan_id: Mapped[str] = mapped_column(String(32), default="")
    delivery_plan_name: Mapped[str] = mapped_column(String(200), default="")
    delivery_plan_budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_plan_roi_goal: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_anchor_name: Mapped[str] = mapped_column(String(128), default="")
    # 直播间头像直链：uni_promotion/list room_info.anchor_avatar，随计划状态一起落库
    delivery_anchor_avatar: Mapped[str] = mapped_column(String(512), default="")
    # 计划修改时间按接口原样字符串保存，避免时区二次换算
    delivery_modify_time: Mapped[str] = mapped_column(String(32), default="")
    # 授权抖音号头像：today_live/room/get 的 aweme_avatar[0]（签名直链会过期），
    # 账户下拉框读后端代理地址；aweme_id 记录这份头像属于哪个抖音号。
    aweme_id: Mapped[str] = mapped_column(String(32), default="")
    aweme_name: Mapped[str] = mapped_column(String(128), default="")
    aweme_avatar: Mapped[str] = mapped_column(String(512), default="")
    aweme_avatar_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivery_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivery_error: Mapped[str] = mapped_column(String(255), default="")
    last_sync_status: Mapped[str] = mapped_column(String(24), default="unknown")
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sync_message: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ShopAdvertiserMap(Base):
    """店铺 - 千川账户 多对多映射（一个店铺可挂多个账户）。

    本期 shop_id 侧留空，仅建表与写入 advertiser 侧占位，不写抖店代码。
    """

    __tablename__ = "shop_advertiser_map"

    shop_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LiveRoom(Base):
    """自播直播间，本期只作为账号维度的占位与二期入口。"""

    __tablename__ = "live_rooms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    advertiser_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Credential(Base):
    """平台凭证：千川与抖店的域名/签名/授权粒度不同，token 不可复用，按 platform 隔离。"""

    __tablename__ = "credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    platform: Mapped[str] = mapped_column(String(16), nullable=False)  # qianchuan | doudian
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False)  # 账户/店铺/应用主体
    app_key_or_app_id: Mapped[str] = mapped_column(String(128), default="")
    access_token: Mapped[str] = mapped_column(Text, default="")
    refresh_token: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scope_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AdPlan(Base):
    __tablename__ = "ad_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="enable")  # enable|disable
    audit_status: Mapped[str] = mapped_column(String(16), default="approved")  # approved|reviewing|rejected
    bid: Mapped[float] = mapped_column(Float, default=0)
    budget: Mapped[float] = mapped_column(Float, default=0)
    delivery_mode: Mapped[str] = mapped_column(String(24), default="MANUAL")
    # 全域推广下计划归属直播全域/商品全域，用于三视图过滤
    promotion_scope: Mapped[str] = mapped_column(String(8), default="live")
    # 综合营销ROI目标（计划级 roi2_goal）；全域推广下 ROI 目标是计划/项目级设置，不是账户级
    roi_goal: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Creative(Base):
    __tablename__ = "creatives"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    creative_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    material_type: Mapped[str] = mapped_column(String(16), default="video")
    promotion_scope: Mapped[str] = mapped_column(String(8), default="live")
    # 本地素材标签（爆款/待优化/已跑量等），逗号分隔；千川开放平台无素材标签接口
    tags: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
