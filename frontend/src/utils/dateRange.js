// 日期口径的纯函数：与后端 resolve_period 保持同一套规则，
// 供所有盯盘台页面共享的日期范围选择器复用。

const pad = (num) => String(num).padStart(2, '0')

export const formatDate = (date) =>
  `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`

export const parseDate = (text) => {
  const [year, month, day] = String(text).split('-').map(Number)
  return new Date(year, month - 1, day)
}

export const todayOf = () => {
  const now = new Date()
  return new Date(now.getFullYear(), now.getMonth(), now.getDate())
}

export const addDays = (date, count) =>
  new Date(date.getFullYear(), date.getMonth(), date.getDate() + count)

export const addMonths = (date, count) => new Date(date.getFullYear(), date.getMonth() + count, 1)

export const startOfMonth = (date) => new Date(date.getFullYear(), date.getMonth(), 1)

export const orderRange = (left, right) => (left <= right ? [left, right] : [right, left])

// 口径 → 起止日期；「最近 N 天」不含今天，「上周」按自然周，「本月」到今天
export const resolvePresetRange = (value) => {
  const today = todayOf()
  if (value === 'today') return [formatDate(today), formatDate(today)]
  if (value === 'yesterday') {
    const day = addDays(today, -1)
    return [formatDate(day), formatDate(day)]
  }
  if (value === 'lastWeek') {
    const thisMonday = addDays(today, -((today.getDay() + 6) % 7))
    return [formatDate(addDays(thisMonday, -7)), formatDate(addDays(thisMonday, -1))]
  }
  if (value === 'thisMonth') {
    return [formatDate(new Date(today.getFullYear(), today.getMonth(), 1)), formatDate(today)]
  }
  if (value === 'lastMonth') {
    const finish = new Date(today.getFullYear(), today.getMonth(), 0)
    return [formatDate(new Date(finish.getFullYear(), finish.getMonth(), 1)), formatDate(finish)]
  }
  const days = Number(String(value).replace('last', '')) || 0
  if (!days) return null
  return [formatDate(addDays(today, -days)), formatDate(addDays(today, -1))]
}
