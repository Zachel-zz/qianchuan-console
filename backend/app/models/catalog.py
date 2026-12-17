"""商品维度库 + 计划-商品-素材归属 + 素材日消耗拆分。

口径（用户明确规则，不做推断）：
- 推商品计划（VIDEO_PROM_GOODS）下素材产生的消耗和成交 = 直投成交（点击小黄车）；
- 推直播计划（LIVE_PROM_GOODS）下素材产生的消耗和成交 = 推直播；
- 没有绑定商品（没有挂车）的素材一律归入推直播。

数据来源（均已用真实账号验证）：
- 商品库：uni_promotion/product/get（需 aweme_id，主）+ product/available/get（店铺商品，补充）；
- 计划商品：uni_promotion/ad/product/get（fields 只接受指标字段，商品信息随行返回）；
- 计划素材：uni_promotion/ad/material/get（返回 product_id_list / product_info / aweme_id_list）；
- 素材消耗：report/uni_promotion/data/get，两个 data_topic 分开取：
  OVERALL_ROI_LIVE_MATERIAL_VIDEO（推直播）/ OVERALL_ROI_PRODUCT_MATERIAL（推商品）。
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


class DimProduct(Base):
    """按千川账号维护的商品维度库（增量 upsert，下架不删除，只更新时间）。"""

    __tablename__ = "dim_products"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "product_id", name="uq_dim_product"),
        Index("ix_dim_product_adv", "advertiser_id"),
        Index("ix_dim_product_category", "advertiser_id", "category_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # 商品接口不返回抖店 shop_id；优先用 advertisers.shop_id，缺失时留空
    shop_id: Mapped[str] = mapped_column(String(64), default="")
    # 店铺展示名：有 shop 映射用映射名，否则回落账户主体名（页面标注「账户主体」）
    shop_name: Mapped[str] = mapped_column(String(128), default="")
    product_id: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), default="")
    image_url: Mapped[str] = mapped_column(String(512), default="")
    category_name: Mapped[str] = mapped_column(String(128), default="")
    # 来源集合：uni_promotion / available / material_binding，逗号分隔
    sources: Mapped[str] = mapped_column(String(96), default="")
    stock_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sell_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 首次上架时间：product/available/get 的 sale_time（"YYYY-MM-DD HH:mm:ss"）
    sale_time: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 商品标签/推荐理由：uni_promotion/product/get 的 recommend_reasons，
    # 如「跑量优选」「搜索趋势品」「猜喜入池」「店铺新品」等，逗号分隔
    tags: Mapped[str] = mapped_column(String(256), default="")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class BridgePlanProduct(Base):
    """计划-商品关系（当前态，重复同步只更新 last_seen_at / 商品名图）。"""

    __tablename__ = "bridge_plan_product"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "plan_id", "product_id", name="uq_bridge_plan_product"),
        Index("ix_bridge_plan_product_plan", "advertiser_id", "plan_id"),
        Index("ix_bridge_plan_product_product", "advertiser_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(8), default="product")  # product|live
    product_id: Mapped[str] = mapped_column(String(32), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), default="")
    product_image: Mapped[str] = mapped_column(String(512), default="")
    audit_status: Mapped[str] = mapped_column(String(24), default="")
    is_del: Mapped[bool] = mapped_column(Boolean, default=False)
    # ad_product_get / material_binding
    source: Mapped[str] = mapped_column(String(24), default="ad_product_get")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class BridgePlanMaterial(Base):
    """计划-素材-商品归属（当前态）。

    material_source：AWEME_VIDEO=抖音号原生视频；AD=本地上传千川素材库；
    material_select_type：CUSTOM=自选；AUTO=自动优选（智选）。
    product_ids 为空表示素材没有挂车，消耗一律归入推直播。
    """

    __tablename__ = "bridge_plan_material"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "plan_id", "material_id", name="uq_bridge_plan_material"),
        Index("ix_bridge_plan_material_plan", "advertiser_id", "plan_id"),
        Index("ix_bridge_plan_material_mid", "advertiser_id", "material_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(8), default="product")  # product|live
    # 计划名：uni_promotion/list 返回的 ad_name；全店托管计划接口不返回名称，留空
    plan_name: Mapped[str] = mapped_column(String(200), default="")
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    material_source: Mapped[str] = mapped_column(String(16), default="UNKNOWN")  # AD|AWEME_VIDEO
    material_select_type: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    material_status: Mapped[str] = mapped_column(String(24), default="")
    audit_status: Mapped[str] = mapped_column(String(24), default="")
    cover_url: Mapped[str] = mapped_column(String(512), default="")
    duration: Mapped[int] = mapped_column(Integer, default=0)
    aweme_item_id: Mapped[str] = mapped_column(String(64), default="")
    aweme_ids: Mapped[str] = mapped_column(String(255), default="")
    # 逗号分隔的商品 ID；为空 = 没有挂车
    product_ids: Mapped[str] = mapped_column(String(512), default="")
    # [{product_id, product_name, product_image}] 原样 JSON，便于追溯
    product_info_json: Mapped[str] = mapped_column(Text, default="[]")
    stats_cost: Mapped[float] = mapped_column(Float, default=0)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactMaterialDaily(Base):
    """素材日消耗拆分（每日快照）。

    同一素材可以有两行：plan_type=product（推商品=直接成交）与 live（推直播）。
    推商品 topic 本身就是「商品计划在投」的证据；只有关系表明确记录「无挂车」
    （product_ids 为空）时才改判推直播。关系表未覆盖到的素材不臆测为无挂车。
    """

    __tablename__ = "fact_material_daily"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "material_id", "plan_type",
            name="uq_fact_material_daily",
        ),
        Index("ix_fact_material_daily_date", "advertiser_id", "stat_date"),
        Index("ix_fact_material_daily_mid", "advertiser_id", "material_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    plan_type: Mapped[str] = mapped_column(String(8), nullable=False)  # product|live
    # product 且已绑定商品 = 直接成交（点击小黄车）
    is_direct_deal: Mapped[bool] = mapped_column(Boolean, default=False)
    has_product: Mapped[bool] = mapped_column(Boolean, default=False)
    cost: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Float, default=0)
    order_count: Mapped[float] = mapped_column(Float, default=0)
    settle_amount: Mapped[float] = mapped_column(Float, default=0)
    settle_order_count: Mapped[float] = mapped_column(Float, default=0)
    refund_amount: Mapped[float] = mapped_column(Float, default=0)
    refund_order_count: Mapped[float] = mapped_column(Float, default=0)
    roi: Mapped[float] = mapped_column(Float, default=0)
    pay_roi: Mapped[float] = mapped_column(Float, default=0)
    source_topic: Mapped[str] = mapped_column(String(48), default="")
    # 千川素材播放/点击指标（2026-12-14 接入，来源 uni_promotion/data/get 素材主题）。
    # 老数据没有这些字段，保持 NULL → 前端显示「—」，不能当 0。
    # 比率类单位为百分数（29.38 = 29.38%）；avg_watch_sec 单位秒。
    show_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)
    click_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)
    ctr: Mapped[float | None] = mapped_column(Float, nullable=True)
    play_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)
    play_2s_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    play_3s_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    play_5s_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    play_10s_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_watch_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    play_finish_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    like_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)
    comment_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)
    follow_cnt: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 千川官方素材标签（首发/优质/低效/搬运/低质，多个用「、」拼接）与视频类型（自选/智能优选）
    material_advice: Mapped[str] = mapped_column(String(32), default="")
    material_video_type: Mapped[str] = mapped_column(String(16), default="")
    # 千川素材创建时间：替代「周内首次消耗」推断新素材的依据
    material_create_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactPlanProductDaily(Base):
    """计划-商品维度的日投放快照（全部素材类型）。

    来源：uni_promotion/ad/product/get 的 stats_info。该口径按计划下商品返回
    整体消耗/成交，包含视频与非视频素材；实测逐商品消耗之和等于计划整体报表。
    用于商品库收起行的「计划下整体商品消耗」，与视频素材事实表分开存储。
    """

    __tablename__ = "fact_plan_product_daily"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "plan_id", "product_id",
            name="uq_fact_plan_product_daily",
        ),
        Index("ix_fact_plan_product_daily_date", "advertiser_id", "stat_date"),
        Index("ix_fact_plan_product_daily_pid", "advertiser_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # 计划名：自选商品计划取 uni_promotion/list 的 ad_name；全店托管计划留空
    plan_name: Mapped[str] = mapped_column(String(200), default="")
    product_id: Mapped[str] = mapped_column(String(32), nullable=False)
    cost: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Float, default=0)
    order_count: Mapped[float] = mapped_column(Float, default=0)
    settle_amount: Mapped[float] = mapped_column(Float, default=0)
    settle_order_count: Mapped[float] = mapped_column(Float, default=0)
    refund_amount: Mapped[float] = mapped_column(Float, default=0)
    refund_order_count: Mapped[float] = mapped_column(Float, default=0)
    roi: Mapped[float] = mapped_column(Float, default=0)
    pay_roi: Mapped[float] = mapped_column(Float, default=0)
    source: Mapped[str] = mapped_column(String(32), default="ad_product_get")
    # 是否已排除（is_del=true 表示商品被移出全店托管在投列表）
    is_del: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class FactProductBaseline(Base):
    """千川后台导出的商品/计划日基准（后台页面口径）。

    商品级导出没有计划 ID，`plan_id` 留空；计划级导出没有商品 ID，`product_id` 留空。
    同一天同一账户若存在商品级基准，商品库以商品级为准；计划级只用于汇总核对。
    后台页面与开放接口存在稳定差额（见 .trae/rules/evidence.md），本表用于锁定
    「后台导出」口径，接口重刷不得覆盖基准值。
    """

    __tablename__ = "fact_product_baseline"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "plan_id", "product_id",
            name="uq_fact_product_baseline",
        ),
        Index("ix_fact_product_baseline_date", "advertiser_id", "stat_date"),
        Index("ix_fact_product_baseline_pid", "advertiser_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    plan_name: Mapped[str] = mapped_column(String(200), default="")
    product_id: Mapped[str] = mapped_column(String(32), default="")
    product_name: Mapped[str] = mapped_column(String(255), default="")
    cost: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Float, default=0)
    order_count: Mapped[float] = mapped_column(Float, default=0)
    settle_amount: Mapped[float] = mapped_column(Float, default=0)
    settle_order_count: Mapped[float] = mapped_column(Float, default=0)
    refund_amount: Mapped[float] = mapped_column(Float, default=0)
    refund_order_count: Mapped[float] = mapped_column(Float, default=0)
    # product=商品级导出（无计划ID）；plan=计划级导出（无商品ID）
    source_level: Mapped[str] = mapped_column(String(8), default="product")
    # chengfang=乘方推广导出；quanyu=全域推广导出（2026-06-10~07-09）
    source: Mapped[str] = mapped_column(String(16), default="chengfang")
    source_file: Mapped[str] = mapped_column(String(255), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class FactMaterialBaseline(Base):
    """千川后台「素材级」导出的日基准（素材库优先读本表）。

    素材导出只有素材 ID，没有计划 ID / 商品 ID；若后续导出带计划列则写入 plan_id。
    指标列全部可空：导出没有的指标留 NULL，不用其他列或 0 顶替。
    素材导出只有「整体消耗」，没有「综合成本」，因此 cost 取「整体消耗」，
    与 fact_product_baseline 对全域导出的处理保持一致。
    """

    __tablename__ = "fact_material_baseline"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "material_id", "plan_id",
            name="uq_fact_material_baseline",
        ),
        Index("ix_fact_material_baseline_date", "advertiser_id", "stat_date"),
        Index("ix_fact_material_baseline_mid", "advertiser_id", "material_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    material_created_at: Mapped[str] = mapped_column(String(32), default="")
    # 素材导出无「综合成本」列，cost 取「整体消耗」；其余指标缺列时留 NULL。
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    gmv: Mapped[float | None] = mapped_column(Float, nullable=True)
    order_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    settle_order_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    refund_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    refund_order_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 成交构成：整体成交 = 用户实际支付 + 智能优惠券 + 电商平台补贴（净成交同理）
    pay_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    pay_settle_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    coupon_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    coupon_settle_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    subsidy_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    subsidy_settle_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    presale_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="chengfang")
    source_file: Mapped[str] = mapped_column(String(255), default="")
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class CatalogNoDataDate(Base):
    """确认无投放的日期（零消耗），用于跳过「缺日」提示与自动回补。

    判定来源：
    - auto：该日同步 status=ok 且接口消耗合计为 0（有零值行也算）；
    - manual：用户确认导出无行、平台就是零投放。
    domain：plan_product（商品/计划口径）| material（素材口径）。
    """

    __tablename__ = "catalog_no_data_dates"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "domain", name="uq_catalog_no_data_date"
        ),
        Index("ix_catalog_no_data_date", "advertiser_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    domain: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="auto")  # auto|manual
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BaselineDiffSnapshot(Base):
    """每日「后台导出基准 vs 接口」比对快照（按账户 + 日期）。

    只读本地库、不发起接口请求；用于：
    - 11~50 天档每日比对，和上一次快照比较判断差额是否新增/变大/反转；
    - 第 50 天冻结确认，连续 N 次一致才冻结。
    """

    __tablename__ = "baseline_diff_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", "run_at", name="uq_baseline_diff_snapshot"
        ),
        Index("ix_baseline_diff_snapshot_date", "advertiser_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    run_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # product=商品级基准；plan=计划级基准；mixed=两者混合
    level: Mapped[str] = mapped_column(String(8), default="product")
    # daily=11~50 天每日比对；freeze=第 50 天确认；manual=手动触发
    trigger: Mapped[str] = mapped_column(String(12), default="daily")
    has_diff: Mapped[bool] = mapped_column(Boolean, default=False)
    # 汇总值与差额，字段与 FactProductBaseline 指标一致
    backend_json: Mapped[str] = mapped_column(Text, default="{}")
    interface_json: Mapped[str] = mapped_column(Text, default="{}")
    diff_json: Mapped[str] = mapped_column(Text, default="{}")
    # 行级明细：[{key, keyType, name, backend, interface, diff}]
    detail_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BaselineDiffAlert(Base):
    """差额变化提醒（仅商品库页面内展示，不推送飞书）。

    触发条件（与上一次比对结果比较）：
    - new：上次无差额（或首次出现差额），本次出现差额；
    - grow：同日已有差额，本次差额绝对值变大；
    - flip：差额方向反转（后台高 ↔ 后台低）。
    产品库页面按未读数量展示徽标，支持单条/全部已读。
    """

    __tablename__ = "baseline_diff_alert"
    __table_args__ = (
        Index("ix_baseline_diff_alert_date", "advertiser_id", "stat_date"),
        Index("ix_baseline_diff_alert_read", "read_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    # new|grow|flip
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    prev_diff_json: Mapped[str] = mapped_column(Text, default="{}")
    curr_diff_json: Mapped[str] = mapped_column(Text, default="{}")
    prev_backend_json: Mapped[str] = mapped_column(Text, default="{}")
    curr_backend_json: Mapped[str] = mapped_column(Text, default="{}")
    prev_interface_json: Mapped[str] = mapped_column(Text, default="{}")
    curr_interface_json: Mapped[str] = mapped_column(Text, default="{}")
    # 触发本次提醒的行级明细（定位到商品/计划）
    detail_json: Mapped[str] = mapped_column(Text, default="[]")
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class BaselineFreezeState(Base):
    """日期冻结状态：第 50 天每日确认，连续 N 次一致后冻结，冻结后直接读导出。

    status：
    - verifying：开始确认或确认中出现差额，等待重新计数；
    - verified：本次一致但连续次数未达 N；
    - frozen：连续 N 次一致，已冻结，不再自动比对/回源。
    """

    __tablename__ = "baseline_freeze_state"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "stat_date", name="uq_baseline_freeze_state"
        ),
        Index("ix_baseline_freeze_state_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="verifying")
    verified_days: Mapped[int] = mapped_column(Integer, default=0)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_diff_json: Mapped[str] = mapped_column(Text, default="{}")
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class ManualBackendOverall(Base):
    """人工录入的千川后台「整体成交金额」，按账户 + 起止日期精确匹配。

    开放接口只有毛成交（total_pay_order_gmv_include_coupon_for_roi2），
    后台整体成交还会剔除直播间支付后 ≤60 秒退款、支付同日异常关单、
    购物车凑单 ≤60 秒退款；这部分没有开放字段，只能对照后台页面录入。
    """

    __tablename__ = "manual_backend_overall"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "start_date", "end_date", name="uq_manual_backend_overall"
        ),
        Index("ix_manual_backend_overall_adv", "advertiser_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    overall_gmv: Mapped[float] = mapped_column(Float, nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class DiagnosisVideoInsight(Base):
    """素材原片拉片结论（多模态 LLM 产出，按诊断周缓存）。

    一条素材在同一诊断周只拉一次片：同 (advertiser_id, material_id, week_start)
    唯一；换周重拉（素材表现随时间变化，结论按周归档）。status：
    - pending：已入队，拉片进行中；
    - ok：insight_json 为结构化结论（卖点/人群/脚本结构/风险/可改点）；
    - failed：error 记录失败原因（无原片 / 模型未配置 / 接口异常），不重试冒充成功。
    """

    __tablename__ = "diagnosis_video_insight"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "material_id", "week_start", name="uq_diagnosis_video_insight"
        ),
        Index("ix_diagnosis_video_insight_week", "week_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    material_name: Mapped[str] = mapped_column(String(255), default="")
    section: Mapped[str] = mapped_column(String(8), default="")  # product|live
    status: Mapped[str] = mapped_column(String(12), default="pending")
    model: Mapped[str] = mapped_column(String(64), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    insight_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
