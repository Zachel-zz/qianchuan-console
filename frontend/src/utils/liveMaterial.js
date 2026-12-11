// 直播大屏素材排行的展示口径：卡片内表格与批量页素材榜抽屉共用，避免两处各写一份

export const isNumericId = (value) => /^\d+$/.test(String(value || ''))

// 来源列只有 48px：用短标签，完整口径放 title
export const materialSourceShort = (kind) =>
  kind === 'live_screen' ? '画面' : kind === 'live_video' ? '视频' : '—'

// 未加入全域投放的素材：全域也会自动测并消耗，但不可调控，必须显式标注
export const materialLockLabel = (material) =>
  material.adjustable === false && material.inPlan === false ? '未加入投放' : ''

export const materialLockReason = (material) => {
  if (material.inPlan === false) {
    return '未加入全域投放：该素材全域会自动测并产生消耗，但不能追投；需先在千川「我的视频」里手动加入全域投放'
  }
  if (material.adjustable === false) {
    return `已加入投放但当前不可调控（${material.materialStatusLabel || '不可投'}）`
  }
  if (material.adjustable === null || material.adjustable === undefined) {
    return '投放状态未知：素材池尚未采集到该素材，暂不确认能否调控'
  }
  return ''
}

// 素材名被列宽截断时，悬停要看得到完整名称；有锁定原因的再补一句原因
export const materialTitle = (material) => {
  const reason = materialLockReason(material)
  return reason ? `${material.name}｜${reason}` : material.name
}

// 「N 条」的实际定义：本场直播视频素材去重行 + 直播间画面 1 行，不含商品素材；
// 只统计报表里出现过（有消耗）的素材行，已抓取但本场零消耗的素材不算在内
export const materialCountSentence = (room) => {
  if (room?.materialCount === null || room?.materialCount === undefined) return '本场暂无素材数据'
  return `本场有过消耗的直播视频素材 ${room.materialCountVideo} 个 + 直播间画面 1 行（共 ${room.materialCount} 条${
    room.materialCountUnknown ? `，其中 ${room.materialCountUnknown} 条为未知素材` : ''
  }）；已抓取但本场零消耗的素材不计入。`
}

export const materialCountTip = (room) => {
  const windowStart = room?.sessionWindowStart ? room.sessionWindowStart.slice(11, 16) : '开播所在整点'
  return [
    `「共 ${room?.materialCount ?? 0} 条」= 本场（${windowStart} → 现在）在直播视频素材（OVERALL_ROI_LIVE_MATERIAL_VIDEO）与直播间画面（OVERALL_ROI_LIVE_MATERIAL_LIVE）两个 data_topic 的小时桶里出现过的素材去重行数。`,
    `构成：直播视频素材 ${room?.materialCountVideo ?? 0} 行 + 直播间画面 ${room?.materialCountScreen ?? 0} 行` +
      (room?.materialCountUnknown
        ? `；其中 material_id 为「-」的未知素材 ${room.materialCountUnknown} 行（已含在视频素材行里）`
        : '') +
      '；同一 material_id 跨小时桶只算 1 行。',
    '不含商品素材（OVERALL_ROI_PRODUCT_MATERIAL）。报告里引用条数时必须按这个定义，否则对不上。',
    '只统计本场有过消耗（报表里出现过）的素材行：已抓取但本场零消耗的素材不会计入这里，它们只体现在「新增素材数」——新增素材 = 全域抓取到的全部素材（含未加入投放），与这里的口径不同。',
  ].join('\n')
}
