// 全站指标口径展示文案（与后端 app/core/metric_fields.py 保持同步）
// 24h 接口开放后：后端设置 QC_NET_SETTLE_ROI_WINDOW=24h，这里把窗口改成 '24h'，
// 两处一起切换，避免标签与取数字段不一致。
export const OVERALL_COST_LABEL = '综合成本'

export const NET_SETTLE_ROI_WINDOW = '1h'
export const NET_SETTLE_ROI_LABEL = `${NET_SETTLE_ROI_WINDOW}净成交综合ROI`

// 整体支付 ROI（平台 pay_roi / 支付ROI）：只能作为参考值展示，
// 乘方（OVERALL_ROI_*）的出价目标是净成交 ROI，这个字段不是出价目标。
export const PAY_ROI_LABEL = '整体支付 ROI（参考）'
export const PAY_ROI_HINT = '非乘方出价目标：乘方按净成交 ROI 出价，整体支付 ROI 仅作参考，不能当出价目标用。'
