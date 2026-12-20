"""录屏 / 内容 / 画像底座：录屏导入、AI 拆解片段、主播台账、人群画像版本。

设计边界（本轮只做底座）：
- 只存文件**路径**与元数据，不存二进制、不转码、不调 ASR/视觉模型；
- 三种来源统一进 `live_recording.source`：plugin_brandbai / manual / obs；
- 文件匹配不到场次时 `match_status=unmatched`，等人工绑定 room_id；
- 拆解结果按 `analysis_version` 幂等替换，模型升级不覆盖旧版本；
- 画像同 scope 允许多版本，读取默认取最新（按 created_at）。

时间口径沿用仓库约定：库内时间列存无时区 UTC；`stat_date` 为北京开播日。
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

RECORDING_SOURCES = ("plugin_brandbai", "plugin_brandbai_live", "manual", "obs")
RECORDING_STATUSES = ("imported", "analyzing", "analyzed", "failed")
MATCH_STATUSES = ("matched", "unmatched")
ASSET_TYPES = ("video", "comments", "online_count", "product_zip")
SEGMENT_TYPES = ("host", "product", "interaction", "other")
PERSONA_SCOPES = ("account", "product", "material", "room")
PERSONA_SOURCES = ("ai_inferred", "official", "plugin")


class LiveRecording(Base):
    """一场直播的录屏主记录（一场可有多个来源/多份文件）。"""

    __tablename__ = "live_recording"
    __table_args__ = (
        UniqueConstraint("room_id", "advertiser_id", "checksum", name="uq_live_recording_file"),
        Index("ix_live_recording_room", "advertiser_id", "room_id"),
        Index("ix_live_recording_imported", "imported_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    room_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    stat_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # plugin_brandbai / manual / obs
    source: Mapped[str] = mapped_column(String(24), default="manual")
    file_path: Mapped[str] = mapped_column(String(1000), default="")
    file_name: Mapped[str] = mapped_column(String(255), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    recorded_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    recorded_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # imported / analyzing / analyzed / failed
    status: Mapped[str] = mapped_column(String(16), default="imported")
    # matched / unmatched：文件名或 manifest 给不出场次时进 unmatched，等人工绑定
    match_status: Mapped[str] = mapped_column(String(16), default="unmatched")
    match_note: Mapped[str] = mapped_column(String(400), default="")
    # 插件文件名解析出的主体（抖音号/商品ID），仅作线索，不当 room_id 用
    subject_id: Mapped[str] = mapped_column(String(64), default="")
    subject_kind: Mapped[str] = mapped_column(String(24), default="")
    checksum: Mapped[str] = mapped_column(String(64), default="")
    manifest_json: Mapped[str] = mapped_column(Text, default="{}")
    analysis_version: Mapped[str] = mapped_column(String(64), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class LiveRecordingAsset(Base):
    """录屏附属产物：视频本体 / 评论 / 在线人数曲线 / 商品资料 ZIP。"""

    __tablename__ = "live_recording_asset"
    __table_args__ = (
        UniqueConstraint("recording_id", "file_path", name="uq_live_recording_asset"),
        Index("ix_live_recording_asset_type", "recording_id", "asset_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recording_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    asset_type: Mapped[str] = mapped_column(String(24), default="video")
    file_path: Mapped[str] = mapped_column(String(1000), default="")
    file_name: Mapped[str] = mapped_column(String(255), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    meta_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveRecordingSegment(Base):
    """外部 AI 拆解的片段（按 recording + analysis_version 幂等替换）。

    `host_id` / `product_id` 只做引用字符串，不建外键：拆解结果可能先于台账落库。
    """

    __tablename__ = "live_recording_segment"
    __table_args__ = (
        UniqueConstraint(
            "recording_id",
            "analysis_version",
            "start_sec",
            "end_sec",
            "segment_type",
            name="uq_live_recording_segment",
        ),
        Index("ix_live_recording_segment_rec", "recording_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recording_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    start_sec: Mapped[float] = mapped_column(Float, default=0.0)
    end_sec: Mapped[float] = mapped_column(Float, default=0.0)
    host_id: Mapped[str] = mapped_column(String(64), default="")
    segment_type: Mapped[str] = mapped_column(String(16), default="other")
    product_id: Mapped[str] = mapped_column(String(64), default="")
    transcript: Mapped[str] = mapped_column(Text, default="")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    analysis_version: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveHost(Base):
    """主播台账：host_id 为主键字符串，可挂多个别名与账户范围。"""

    __tablename__ = "live_host"
    __table_args__ = (Index("ix_live_host_enabled", "enabled"),)

    host_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    # 逗号分隔别名，用于录屏/拆解文本匹配
    aliases: Mapped[str] = mapped_column(String(400), default="")
    # 逗号分隔 advertiser_id；空 = 不限制
    advertiser_ids: Mapped[str] = mapped_column(String(400), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 主播信息库可选字段：头像/简介/标签/状态（active|inactive），不参与录屏匹配
    avatar_url: Mapped[str] = mapped_column(String(512), default="")
    bio: Mapped[str] = mapped_column(String(400), default="")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(16), default="active")
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class LiveHostSchedule(Base):
    """主播排班：某账户某天某时段由谁上播（manual 录入或平台推断）。"""

    __tablename__ = "live_host_schedule"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "start_at", "host_id", name="uq_live_host_schedule"
        ),
        Index("ix_live_host_schedule_day", "advertiser_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    host_id: Mapped[str] = mapped_column(String(64), default="")
    # manual / inferred
    source: Mapped[str] = mapped_column(String(16), default="manual")
    note: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class DimPersonaProfile(Base):
    """人群画像版本表：同 scope+scope_id 允许多版本，读取默认取最新。

    画像只存结论与输入摘要，不存原始明细；`dimensions_json` 结构见
    docs/live-recording-foundation.md。
    """

    __tablename__ = "dim_persona_profile"
    __table_args__ = (
        Index("ix_dim_persona_scope", "scope", "scope_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # ai_inferred / official / plugin
    source: Mapped[str] = mapped_column(String(16), default="ai_inferred")
    dimensions_json: Mapped[str] = mapped_column(Text, default="{}")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")
    model_version: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


CATALOG_SOURCE = "plugin_brandbai_catalog"


class LiveProductCatalogSnapshot(Base):
    """直播间商品目录快照（BrandBAI「商品目录」独立流，不是录屏资产）。

    真实样例（2026-12-20）：`商品编号目录.json`（schema
    `brandbai.live-product-catalog.v1`）+ `导出信息.json`（material_type=catalog）
    + `下载清单.json` + `图片/缩略图NNN.webp`。包内只有抖音 `web_rid`、
    没有千川 room_id，因此默认按「账户 + 采集时间」存，不强挂场次。
    """

    __tablename__ = "live_product_catalog_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "web_rid", "package_name", name="uq_live_catalog_snapshot"
        ),
        Index("ix_live_catalog_adv_collected", "advertiser_id", "collected_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    room_id: Mapped[str] = mapped_column(String(32), default="")
    web_rid: Mapped[str] = mapped_column(String(32), default="", index=True)
    shop_name: Mapped[str] = mapped_column(String(128), default="")
    package_name: Mapped[str] = mapped_column(String(255), default="")
    version: Mapped[str] = mapped_column(String(255), default="")
    source: Mapped[str] = mapped_column(String(32), default=CATALOG_SOURCE)
    file_path: Mapped[str] = mapped_column(String(1000), default="")
    collected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    exported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    asset_count: Mapped[int] = mapped_column(Integer, default=0)
    # complete=false 表示平台列表被截断（真实样例 stop_reason=item_limit，100 条上限）
    complete: Mapped[bool] = mapped_column(Boolean, default=False)
    stop_reason: Mapped[str] = mapped_column(String(64), default="")
    identity_policy: Mapped[str] = mapped_column(String(64), default="")
    coverage_json: Mapped[str] = mapped_column(Text, default="{}")
    note: Mapped[str] = mapped_column(String(400), default="")
    checksum: Mapped[str] = mapped_column(String(64), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveProductCatalogItem(Base):
    """商品目录条目：原值保存，不猜单位。

    真实样例字段（`商品编号目录.json.rows[]`）：`list_position`、`product_title`、
    `display_price`（"大促价¥2949起¥2999" 这类文本）、`thumbnail`、`product_url`、
    `explaining`、`observed_at_epoch_ms`、`entry_type`、`action_label`、
    `product_id`（本快照多为 null）、`product_ref`（`douyin:observation:<uuid>`）。
    **本快照没有规格/库存/评价字段**，相关列保留为空，不补猜。
    """

    __tablename__ = "live_product_catalog_item"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "row_key", name="uq_live_catalog_item"),
        Index("ix_live_catalog_item_snapshot", "snapshot_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    row_key: Mapped[str] = mapped_column(String(128), default="")
    list_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    product_id: Mapped[str] = mapped_column(String(64), default="")
    product_ref: Mapped[str] = mapped_column(String(128), default="")
    product_title: Mapped[str] = mapped_column(String(512), default="")
    # 原值文本，如「大促价¥2949起¥2999」；不做数值解析、不猜币种/单位
    display_price: Mapped[str] = mapped_column(String(128), default="")
    product_url: Mapped[str] = mapped_column(String(1000), default="")
    thumbnail_url: Mapped[str] = mapped_column(String(1000), default="")
    thumbnail_file: Mapped[str] = mapped_column(String(400), default="")
    explaining: Mapped[bool] = mapped_column(Boolean, default=False)
    action_label: Mapped[str] = mapped_column(String(64), default="")
    entry_type: Mapped[str] = mapped_column(String(32), default="")
    identity_status: Mapped[str] = mapped_column(String(32), default="")
    observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    spec_json: Mapped[str] = mapped_column(Text, default="{}")
    stock_text: Mapped[str] = mapped_column(String(64), default="")
    review_json: Mapped[str] = mapped_column(Text, default="{}")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
