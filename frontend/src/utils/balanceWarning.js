// 店铺千川余额预警：余额 ≤ 阈值即触发；未配置阈值的店铺不提醒。
// 余额沿用账户列表同一数据源（/advertisers → Advertiser.balance），
// 这里只做判定，不额外发请求。
export const BALANCE_THRESHOLDS = {
  '1721805372122123': 15000, // 开间KEIGAN旗舰店
  '1750433182156815': 15000, // 开间KEIGAN服饰旗舰店
  '1772821825448963': 5000, // 上海桉牧诗实业发展有限公司
  '1800998531129353': 5000, // 独束女装
}

export const balanceThresholdOf = (row) => {
  const threshold = BALANCE_THRESHOLDS[String(row?.advertiserId || '')]
  return Number.isFinite(threshold) ? threshold : null
}

/** 命中时返回 { balance, threshold }，否则 null；余额取不到不参与判断 */
export const balanceWarningOf = (row) => {
  const threshold = balanceThresholdOf(row)
  if (threshold === null) return null
  const balance = Number(row?.balance)
  if (!Number.isFinite(balance)) return null
  return balance <= threshold ? { balance, threshold } : null
}

/**
 * 从账户列表筛出所有触发店铺，按余额从低到高排列（最紧急在前）。
 * 展示名优先用抖音号昵称（deliveryAnchorName），取不到时回退千川账户名。
 */
export const balanceWarningSummaryOf = (rows = []) => {
  const names = rows
    .filter((row) => balanceWarningOf(row))
    .map((row) => ({
      nickname: (row.deliveryAnchorName || '').trim(),
      accountName: row.name || '',
      balance: Number(row.balance),
    }))
    .sort((a, b) => a.balance - b.balance)
    .map((item) => item.nickname || item.accountName || '当前店铺')
  if (!names.length) return null
  // 文案统一合并成一行：按抖音号昵称顿号分隔，末尾统一接提示
  return { text: `${names.join('、')}余额紧张，注意提前充值` }
}
