// 数值格式化：统一「保留两位小数 + 直接截断」
// 注意：禁止使用 toFixed 的四舍五入行为展示数值，toFixed 仅用于抹掉浮点误差尾部后按位截取。
const toNumber = (value) => {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

// 按位截断（不四舍五入），返回 { sign, intPart, decPart }，null 表示无有效数值
const truncateParts = (value, digits) => {
  const number = toNumber(value)
  if (number === null) return null
  const sign = number < 0 ? '-' : ''
  const abs = Math.abs(number)
  // 先保留更多小数位抹掉浮点误差尾部（如 0.30000000000000004），再按位截断
  let text = abs >= 1e15 ? abs.toString() : abs.toFixed(Math.min(digits + 6, 20))
  if (text.includes('e') || text.includes('E')) text = abs.toFixed(digits)
  const [intPart, rawDec = ''] = text.split('.')
  const decPart = digits > 0 ? rawDec.padEnd(digits, '0').slice(0, digits) : ''
  return { sign, intPart, decPart }
}

const groupThousands = (intPart) => intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',')

const joinParts = ({ sign, intPart, decPart }) => {
  // 截断后为 0 时去掉负号，避免出现「-0.00」
  const negative = sign === '-' && !(intPart === '0' && (!decPart || /^0+$/.test(decPart)))
  return `${negative ? '-' : ''}${groupThousands(intPart)}${decPart ? `.${decPart}` : ''}`
}

// 金额：默认 2 位小数，截断不四舍五入；无有效值显示「—」
export const formatMoney = (value, digits = 2) => {
  const parts = truncateParts(value, digits)
  return parts ? joinParts(parts) : '—'
}

// 兼容旧调用：空值显示「—」
export const formatMoneyOrDash = (value, digits = 2) => formatMoney(value, digits)

// 可选金额：空值显示「—」，有值加 ¥ 前缀，避免出现「¥—」
export const formatMoneyOptional = (value, digits = 2) => {
  const number = toNumber(value)
  return number === null ? '—' : `¥${formatMoney(number, digits)}`
}

// ROI（汇总结算口径）：1 位小数，四舍五入；0 / 空 / 非数值一律显示「—」
// 口径统一为 1h 净成交金额 ÷ 综合成本，与千川后台一致（如 67.5957 → 67.6）
export const formatRoi = (value) => {
  const number = toNumber(value)
  if (number === null || number === 0) return '—'
  const rounded = Math.round(number * 10) / 10
  return joinParts(truncateParts(rounded, 1))
}

export const formatRoiOrDash = (value) => formatRoi(value)

// 接口未返回的指标：显示「—」并标注不可用，绝不能显示成 0
export const UNAVAILABLE_LABEL = '接口未返回，不可用'

// 比率：入参为小数（如 0.1234 → 12.34%），2 位截断；0 / 空显示「—」
export const formatPercent = (value, digits = 2) => {
  const number = toNumber(value)
  if (number === null || number === 0) return '—'
  return `${joinParts(truncateParts(number * 100, digits))}%`
}

// 比率：入参已是百分数（如 12.3456 → 12.34%），2 位截断；0 / 空显示「—」
export const formatPercentValue = (value, digits = 2) => {
  const number = toNumber(value)
  if (number === null || number === 0) return '—'
  return `${joinParts(truncateParts(number, digits))}%`
}

// 计数：整数展示，无有效值显示「—」
export const formatNumber = (value) => {
  const parts = truncateParts(value, 0)
  return parts ? joinParts(parts) : '—'
}

export const hourLabel = (hour) => `${String(hour).padStart(2, '0')}:00`

export const shortDate = (value) => (value ? String(value).slice(5, 10) : '-')

// 后端同步时间为 UTC，展示时转本地时区，避免把 UTC 直接当本地时间读
export const formatUtcDateTime = (value) => {
  if (!value) return '—'
  const text = String(value)
  const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(text) ? text : `${text}Z`
  const date = new Date(normalized)
  if (Number.isNaN(date.getTime())) return text
  return date.toLocaleString('zh-CN', {
    hour12: false,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

export const maskAccountId = (id) =>
  id && id.length > 8 ? `${id.slice(0, 4)}****${id.slice(-4)}` : id || '-'
