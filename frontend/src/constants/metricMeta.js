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

// 对外口径命名：OVERALL_ROI_* 官方中文名是「乘方」，SITE_PROMOTION_* 才是全域。
// 历史全域数据仅作为兼容分区展示，不再对外使用「直播全域 / 商品全域」。
export const PROMOTION_SCOPE_NAME = {
  live: '乘方直播间',
  product: '乘方商品',
  total: '乘方合计',
}

// 报表 data_period 分区：只按后端实际值展示，不把某个分区写死成默认口径（C-2 待定）。
export const REPORT_DATA_PERIOD_LABEL = {
  OVER_ALL_DATA: '乘方数据',
  UNI_DATA: '全域数据（历史）',
  ALL_DATA: '合并口径（乘方 + 全域，待核）',
}

export const reportDataPeriodLabel = (value) =>
  REPORT_DATA_PERIOD_LABEL[value] || (value ? `分区：${value}` : '当前分区未知')
