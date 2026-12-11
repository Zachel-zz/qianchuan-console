"""全站指标口径集中配置（转乘方后统一）。

- 消耗：综合成本（含达人佣金）= stat_cost_for_overall_roi2；
- 净成交 ROI：净成交综合ROI = total_prepay_and_pay_settle_overall_roi2_{1h|24h}。

24h 接口开放后，只需把环境变量 QC_NET_SETTLE_ROI_WINDOW 改成 24h，
取数字段与展示标签会一起切换；业务代码里不要再散落硬编码字段名。
"""
import os

OVERALL_COST_FIELD = "stat_cost_for_overall_roi2"
OVERALL_COST_LABEL = "综合成本（含达人佣金）"

_NET_ROI_WINDOWS = ("1h", "24h")
NET_SETTLE_ROI_WINDOW = (os.getenv("QC_NET_SETTLE_ROI_WINDOW") or "1h").strip().lower()
if NET_SETTLE_ROI_WINDOW not in _NET_ROI_WINDOWS:
    NET_SETTLE_ROI_WINDOW = "1h"
NET_SETTLE_ROI_FIELD = (
    f"total_prepay_and_pay_settle_overall_roi2_{NET_SETTLE_ROI_WINDOW}"
)
NET_SETTLE_ROI_LABEL = f"{NET_SETTLE_ROI_WINDOW}净成交综合ROI"
