"""指标数据源抽象：一个接口，两种实现（MockSource / QianchuanSource）。

上层只消费 SourceResult.status，禁止自己判断千川返回码：
- ok                正常拿到数据
- empty             有权限、但该时间窗口无数据（code=0，list 为空）
- zero_cost         接口返回成功但消耗全是 0，通常是报表口径不匹配（标准推广 vs 全域推广）
- permission_denied 无账户权限（千川 code=40002）
- error             网络/限流/服务异常

全局推广报表（uni_promotion）没有小时维度与分页参数，适配器用 supports_hourly 声明能力，
上层据此决定请求哪种粒度，不得假设所有数据源都支持小时。
"""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date


class SourceStatus:
    OK = "ok"
    EMPTY = "empty"
    ZERO_COST = "zero_cost"
    PERMISSION_DENIED = "permission_denied"
    ERROR = "error"


# 千川「账户没有该接口权限」的标准返回码：实测直播场次报表
# report/live_room/analysis/get 对未授权应用返回
# code=40002 advertiser does no grant you /report/live_room/analysis/get/ permission。
# 这类结果不是「今天没场次」，必须单独识别成 permission_denied，页面要提示申请权限。
PERMISSION_DENIED_CODE = 40002
PERMISSION_DENIED_KEYWORDS = ("does no grant you", "no grant you", "permission denied")
_CODE_PATTERN = re.compile(r"code=(-?\d+)")


def error_code(message) -> int | None:
    """从「code=40002 ...」这类错误文本里取出平台返回码。"""
    match = _CODE_PATTERN.search(str(message or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def is_permission_denied(message) -> bool:
    """是否为「无该接口权限」：40002 或平台英文原文 does no grant you ... permission。"""
    text = str(message or "").strip()
    if not text:
        return False
    if error_code(text) == PERMISSION_DENIED_CODE:
        return True
    lowered = text.lower()
    if str(PERMISSION_DENIED_CODE) in lowered and "code=" in lowered:
        return True
    return any(keyword in lowered for keyword in PERMISSION_DENIED_KEYWORDS)


def permission_hint(feature: str = "直播场次报表") -> str:
    """前端直接展示的权限提示：明确缺哪个接口权限、去哪儿申请。"""
    return (
        f"缺少{feature}权限：千川返回 40002（advertiser does no grant you ... permission），"
        "需在千川开放平台为该应用申请对应报表接口权限后重试"
    )


@dataclass
class MetricRow:
    dimension_type: str  # account | plan | creative
    dimension_id: str = ""
    name: str = ""
    promotion_scope: str = "live"  # live=直播全域 | product=商品全域
    stat_hour: int = 0
    cost: float = 0
    # 整体成交金额（含券）。接口未返回时为 None，禁止用 0 冒充
    revenue: float | None = None
    order_count: int = 0
    # 净成交口径（1 小时结算）
    settle_amount: float | None = None
    settle_order_count: int = 0
    refund_amount: float | None = None
    refund_order_count: int = 0
    # 1 小时退款率，百分数：24.98 表示 24.98%
    refund_rate: float | None = None
    # 用户实际支付净成交金额
    real_settle_amount: float | None = None
    # 综合营销ROI（净成交 / 消耗），倍数：97.68 表示 97.68 倍
    roi: float | None = None
    # 整体支付ROI（整体成交 / 消耗）
    pay_roi: float | None = None
    click_count: int = 0
    show_count: int = 0
    convert_count: int = 0
    extra: dict = field(default_factory=dict)


@dataclass
class SourceResult:
    status: str
    rows: list[MetricRow] = field(default_factory=list)
    code: int | None = None
    message: str = ""

    @property
    def has_data(self) -> bool:
        return self.status == SourceStatus.OK and len(self.rows) > 0


class MetricsSource(ABC):
    """统一数据源接口。

    约定：rows 中的 cost/revenue 等为「广告归因口径」，source=qianchuan。
    """

    name: str = "base"
    # 指标落库的 source 字段表示数据平台，而不是适配器名；Mock 模拟的是千川口径
    platform: str = "qianchuan"
    # 全域推广报表没有 time_granularity 参数，真实源只能到「天」
    supports_hourly: bool = True
    report_name: str = "mock"

    @abstractmethod
    def list_advertisers(self) -> list[dict]:
        """返回 [{advertiser_id, name, auth_status}]，用于账户注册表校准。"""

    @abstractmethod
    def fetch_metrics(
        self,
        advertiser_id: str,
        stat_date: date,
        granularity: str = "hour",
        dimension: str = "account",
    ) -> SourceResult:
        """拉取指定账户/日期/粒度/维度的指标。实现方必须处理分页与重试。"""

    def fetch_delivery_status(self, advertiser_id: str) -> dict:
        """当前投放状态（uni_promotion/list 的官方 status 原文）。

        返回 {"status": SourceStatus.*, "data": {...}, "message": str}。
        只表达「投放状态」，不推断是否正在直播；不支持的数据源返回 EMPTY。
        """
        return {"status": SourceStatus.EMPTY, "message": "数据源不支持投放状态"}
