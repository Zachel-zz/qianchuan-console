// 直播素材指标的统计周期：与后端 get_material_rank(period=...) 一一对应。
// 口径枚举统一走 constants/index.js 的 PERIOD_OPTIONS；本场作为额外口径由页面传入 DateRangePicker；
// custom 需同时传 startDate / endDate（YYYY-MM-DD）。
import { PERIOD_OPTIONS } from '@/constants'

// 后端直播素材报表只支持这些自然日口径，避免选择其它口径被后端兜底成本场
const MATERIAL_PERIOD_VALUES = ['today', 'yesterday', 'last3', 'last7', 'last30']

export const MATERIAL_PERIOD_PRESETS = PERIOD_OPTIONS.filter((item) =>
  MATERIAL_PERIOD_VALUES.includes(item.value),
)

export const DEFAULT_MATERIAL_PERIOD = 'today'
