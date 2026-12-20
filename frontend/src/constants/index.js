export const PERMISSIONS = {
  DASHBOARD_VIEW: 'dashboard:view',
  ACCOUNT_VIEW: 'account:view',
  PLAN_VIEW: 'plan:view',
  CREATIVE_VIEW: 'creative:view',
  BATCH_PREVIEW: 'batch:preview',
  BATCH_EXECUTE: 'batch:execute',
  AUDIT_VIEW: 'audit:view',
  USER_MANAGE: 'user:manage',
  SYNC_RUN: 'sync:run',
  BRANDS_VIEW: 'brand:view',
  BRANDS_PROFILE_EDIT: 'brand:profile_edit',
  BRANDS_MANAGE: 'brand:manage',
}

// 品牌品类：与 advertisers.industry 词表一致，不新增行业枚举
export const BRAND_CATEGORY_OPTIONS = [
  { value: '女装', label: '女装' },
  { value: '男装', label: '男装' },
  { value: '其他服装配饰', label: '其他服装配饰' },
]

// 画像状态：empty 未导入 / draft 待业务确认 / confirmed 业务已确认
export const BRAND_PROFILE_STATUS = {
  empty: { label: '未导入', type: 'info' },
  draft: { label: '待确认', type: 'warning' },
  confirmed: { label: '已确认', type: 'success' },
}

// 账号类型：矩阵号是容器，抖店/千川账号挂在矩阵号下
export const BRAND_ACCOUNT_TYPE = {
  doudian: { label: '抖店账号', short: '抖店' },
  qianchuan: { label: '千川账号', short: '千川' },
  matrix: { label: '矩阵号', short: '矩阵号' },
}

export const ACTION_OPTIONS = [
  { value: 'budget', label: '修改日预算', unit: '元', placeholder: '请输入新预算（100 ~ 1000000）' },
  { value: 'bid', label: '修改出价', unit: '元', placeholder: '请输入新出价（0.1 ~ 1000）' },
  { value: 'roi_goal', label: '改ROI目标（一键控本）', unit: '', placeholder: '请输入目标ROI（0.01 ~ 100）' },
  { value: 'status', label: '开关计划', unit: '', placeholder: '请选择目标状态' },
]

// 素材标签：本地标注，千川开放平台无标签接口
export const CREATIVE_TAGS = ['爆款', '待优化', '已跑量']

export const BOOST_MODES = [
  { value: 'scale', label: '放量追投', desc: '放开成本限制，优先拿量' },
  { value: 'cost', label: '控成本追投', desc: '按目标成本拿量' },
  { value: 'roi', label: '控成本追投 · 净成交ROI', desc: '按目标净成交ROI拿量' },
]

export const JOB_STATUS = {
  pending: { label: '排队中', type: 'info' },
  running: { label: '执行中', type: 'warning' },
  success: { label: '全部成功', type: 'success' },
  partial: { label: '部分失败', type: 'danger' },
  failed: { label: '执行失败', type: 'danger' },
  aborted: { label: '已中止', type: 'info' },
  rolled_back: { label: '已回滚', type: 'info' },
}

export const ITEM_STATUS = {
  pending: { label: '待执行', type: 'info' },
  valid: { label: '可执行', type: 'success' },
  blocked: { label: '已阻断', type: 'danger' },
  skipped: { label: '跳过', type: 'info' },
  success: { label: '成功', type: 'success' },
  failed: { label: '失败', type: 'danger' },
  aborted: { label: '中止', type: 'info' },
  rolled_back: { label: '已回滚', type: 'warning' },
}

export const PLAN_STATUS = {
  enable: { label: '投放中', type: 'success' },
  disable: { label: '已暂停', type: 'info' },
}

export const AUDIT_STATUS = {
  approved: { label: '审核通过', type: 'success' },
  reviewing: { label: '审核中', type: 'warning' },
  rejected: { label: '审核拒绝', type: 'danger' },
}

export const PROMOTION_SCOPES = [
  { value: 'live', label: '直播全域', short: '直播' },
  { value: 'product', label: '商品全域', short: '商品' },
  { value: 'total', label: '合计', short: '合计' },
]

export const PROMOTION_SCOPE_LABEL = {
  live: '直播全域',
  product: '商品全域',
  total: '直播 + 商品',
}

// 统计周期：与后端 resolve_period / PERIOD_LABELS 的枚举值一一对应
// 「最近 N 天」不含今天（今天 13 日 → 最近 7 天为 6 日 ~ 12 日）；
// 「上周」按自然周（周一至周日），「本月 / 上月」按自然月，都不是滚动 30 天
export const PERIOD_OPTIONS = [
  { value: 'today', label: '今天' },
  { value: 'yesterday', label: '昨天' },
  { value: 'last3', label: '最近3天' },
  { value: 'last7', label: '最近7天' },
  { value: 'last15', label: '最近15天' },
  { value: 'last30', label: '最近30天' },
  { value: 'lastWeek', label: '上周' },
  { value: 'thisMonth', label: '本月' },
  { value: 'lastMonth', label: '上月' },
]

export const MAX_PERIOD_LOOKBACK_DAYS = 180

// 推商品报表只能回溯近 180 天（起始日不早于今天 − 180 天）
export const PRODUCT_REPORT_MAX_LOOKBACK_DAYS = 180

// 千川「推商品」报表接口单次最多 90 天跨度（含首尾最多 91 天），
// 依据实测可导出 2026-08-01~2026-10-30（91 个自然日）
export const PRODUCT_REPORT_MAX_DAYS = 90

export const DATA_STATE = {
  has_data: { label: '有数据', type: 'success' },
  no_data: { label: '无数据', type: 'info' },
  no_permission: { label: '无权限', type: 'danger' },
}

// 投放状态：千川 uni_promotion/list 的官方 status 枚举。
// 转乘方后每个千川账户有且只有一条直播计划，因此单计划的 status 可直接代表账户开播情况：
//   DELIVERY_OK → 直播中 / 投放中；LIVE_ROOM_OFF → 未开播。
// 其余状态（DISABLE、OFFLINE_BALANCE、OFFLINE_BUDGET 等）属于非开播原因，
// 只显示官方文案，绝不能标成「未开播」，避免把人工关计划和下播混为一谈。
export const DELIVERY_STATUS = {
  DELIVERY_OK: { label: '直播中 / 投放中', type: 'success' },
  DISABLE: { label: '已暂停', type: 'info' },
  LIVE_ROOM_OFF: { label: '未开播', type: 'warning' },
  OFFLINE_BALANCE: { label: '账户余额不足', type: 'danger' },
  OFFLINE_BUDGET: { label: '营销超出预算', type: 'danger' },
  NO_SCHEDULE: { label: '不在投放时段', type: 'info' },
  AUDIT: { label: '新建审核中', type: 'warning' },
  REAUDIT: { label: '修改审核中', type: 'warning' },
  OFFLINE_AUDIT: { label: '审核不通过', type: 'danger' },
  FROZEN: { label: '已终止', type: 'info' },
  TIME_NO_REACH: { label: '未到达投放时间', type: 'info' },
  TIME_DONE: { label: '已完成', type: 'info' },
  EXTERNAL_URL_DISABLE: { label: '落地页暂不可用', type: 'warning' },
  ROI2_DISABLE: { label: 'ROI2 关闭', type: 'info' },
  QUOTA_DISABLE: { label: '配额关闭', type: 'info' },
  SYSTEM_DISABLE: { label: '系统关闭', type: 'info' },
}

// 展示文案：两个开播语义状态用业务别名，其余一律官方文案，未知枚举原样展示
export const deliveryDisplay = (code, officialLabel) =>
  DELIVERY_STATUS[code] || { label: officialLabel || code || '—', type: 'info' }

export const ALERT_META = {
  no_permission: { label: '无授权', type: 'danger' },
  no_data: { label: '无投放数据', type: 'info' },
  zero_cost: { label: '口径疑似不匹配', type: 'warning' },
  overspend: { label: '消耗过快', type: 'danger' },
  underpace: { label: '消耗偏慢', type: 'warning' },
  roi_low: { label: 'ROI 偏低', type: 'danger' },
  budget_low: { label: '预算将尽', type: 'warning' },
  plan_rejected: { label: '计划拒审', type: 'danger' },
}

export const ROLE_LABEL = {
  admin: '管理员',
  buyer: '投手',
  operator: '运营',
  editor: '剪辑',
}
