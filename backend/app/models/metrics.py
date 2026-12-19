"""指标事实表：统一存放账户/计划/素材三种维度、小时/天两种粒度。

关键口径字段：
- source: qianchuan / doudian，数据来源
- metric_scope: ad_attributed（广告归因口径）/ shop_total（全店口径）
- promotion_scope: live（直播全域）/ product（商品全域）
两类口径绝不允许混算；「合计」视图由 live + product 相加得到，不单独落库。
"""
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.db.base import Base


class MetricPoint(Base):
    __tablename__ = "metric_points"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id",
            "dimension_type",
            "dimension_id",
            "source",
            "metric_scope",
            "promotion_scope",
            "granularity",
            "stat_date",
            "stat_hour",
            name="uq_metric_point",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    dimension_type: Mapped[str] = mapped_column(String(16), nullable=False)  # account|plan|creative
    dimension_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="qianchuan", nullable=False)
    metric_scope: Mapped[str] = mapped_column(
        String(16), default="ad_attributed", nullable=False
    )
    # 全域推广报表口径：live=直播全域，product=商品全域
    promotion_scope: Mapped[str] = mapped_column(String(8), default="live", nullable=False)
    granularity: Mapped[str] = mapped_column(String(8), nullable=False)  # hour|day
    stat_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    stat_hour: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    cost: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    # 整体成交金额（含券）；接口未返回时保持 NULL，绝不用 0 冒充
    revenue: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False), nullable=True)
    order_count: Mapped[int] = mapped_column(Integer, default=0)
    click_count: Mapped[int] = mapped_column(Integer, default=0)
    show_count: Mapped[int] = mapped_column(Integer, default=0)
    convert_count: Mapped[int] = mapped_column(Integer, default=0)
    # 综合营销ROI（净成交 / 消耗），倍数：97.68 表示 97.68 倍
    roi: Mapped[float | None] = mapped_column(Numeric(10, 4, asdecimal=False), nullable=True)

    # ===== 净成交 / 退款口径（uni_promotion/data/get）=====
    settle_amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2, asdecimal=False), nullable=True
    )
    settle_order_count: Mapped[int] = mapped_column(Integer, default=0)
    refund_amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2, asdecimal=False), nullable=True
    )
    refund_order_count: Mapped[int] = mapped_column(Integer, default=0)
    # 1 小时退款率，百分数：24.98 表示 24.98%
    refund_rate: Mapped[float | None] = mapped_column(
        Numeric(8, 4, asdecimal=False), nullable=True
    )
    real_settle_amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2, asdecimal=False), nullable=True
    )
    # 整体支付ROI（整体成交 / 消耗），与 roi（综合营销ROI）区分
    pay_roi: Mapped[float | None] = mapped_column(
        Numeric(10, 4, asdecimal=False), nullable=True
    )

    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class FactReportPeriodDaily(Base):
    """全域报表分区日冷备（P1-4）：按 data_period 冻结历史分区数据。

    只写不读：本表不参与任何业务合计（首页、看板、素材榜都仍走 MetricPoint /
    实时接口的默认分区 OVER_ALL_DATA），仅用于「全域期间」历史数据的回溯与对账。

    P1-4 背景：切乘方后同一账户的历史全域数据（UNI_DATA）不会出现在默认分区，
    下线旧口径前必须先把历史按日冻结，否则事后无法回溯某一天的原始值。
    """

    __tablename__ = "fact_report_period_daily"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id",
            "stat_date",
            "promotion_scope",
            "data_period",
            name="uq_report_period_daily",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    # live=直播全域 / product=商品全域；合计由调用方相加，不单独落库
    promotion_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    # 报表分区：UNI_DATA（全域期间）/ OVER_ALL_DATA（乘方期间）/ ALL_DATA（合并）
    data_period: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    data_topic: Mapped[str] = mapped_column(String(40), default="")
    cost: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    revenue: Mapped[float | None] = mapped_column(
        Numeric(14, 2, asdecimal=False), nullable=True
    )
    order_count: Mapped[int] = mapped_column(Integer, default=0)
    settle_amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2, asdecimal=False), nullable=True
    )
    settle_order_count: Mapped[int] = mapped_column(Integer, default=0)
    refund_amount: Mapped[float | None] = mapped_column(
        Numeric(14, 2, asdecimal=False), nullable=True
    )
    refund_order_count: Mapped[int] = mapped_column(Integer, default=0)
    roi: Mapped[float | None] = mapped_column(Numeric(10, 4, asdecimal=False), nullable=True)
    # 原始归一化指标快照（_scope_metrics 输出），字段口径变化时可回溯
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    # sync=定时同步任务写入；manual=人工补录
    source: Mapped[str] = mapped_column(String(16), default="sync")
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ApiCallQuota(Base):
    """单账户按小时调用计数，用于批量操作调用上限保护。"""

    __tablename__ = "api_call_quota"
    __table_args__ = (UniqueConstraint("advertiser_id", "window_start", name="uq_quota_window"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    call_count: Mapped[int] = mapped_column(Integer, default=0)


class SyncRun(Base):
    """每轮拉数的执行记录，区分 ok / empty / permission_denied / error。"""

    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(16), default="qianchuan")
    granularity: Mapped[str] = mapped_column(String(8), default="hour")
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    advertiser_id: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(24), default="ok")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(String(255), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
