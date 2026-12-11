// 日预算预警：当日消耗 ÷ 直播计划日预算 ≥ 90% 触发；预算不限（0/空）不参与判断。
// 直播盯盘与大屏接口、批量调控与账户列表都复用这一份判定，避免两处口径不一致。
export const BUDGET_WARNING_RATIO = 0.9

/** 返回使用率（0~1+），预算不限 / 预算为 0 / 消耗缺失时返回 null（不参与判断） */
export const budgetUsageOf = (row) => {
  if (!row || row.budgetUnlimited) return null
  const budget = Number(row.dailyBudget)
  if (!Number.isFinite(budget) || budget <= 0) return null
  const usage = Number(row.budgetUsage)
  if (Number.isFinite(usage) && usage >= 0) return usage
  const cost = Number(row.cost ?? row.dayCost)
  if (!Number.isFinite(cost) || cost < 0) return null
  return cost / budget
}

export const isBudgetWarning = (row) => {
  const usage = budgetUsageOf(row)
  return usage !== null && usage >= BUDGET_WARNING_RATIO
}

/** 统一文案：店名取实际店铺名；withUsage 时附当前使用率（批量调控侧使用） */
export const budgetWarningText = (name, usage, withUsage = false) => {
  const base = `${name || '当前店铺'}日消耗即将达上限，请立即调整日预算`
  if (!withUsage || usage === null || !Number.isFinite(usage)) return base
  return `${base}（当前使用率 ${(usage * 100).toFixed(1)}%）`
}
