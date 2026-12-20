<template>
  <span class="lmc" :data-metrics-status="status">
    <!-- 平台没给可用指标：一律「—」+ tooltip，绝不回落成 0 -->
    <el-tooltip v-if="unavailable" :content="tip" placement="top" :show-after="120">
      <span class="lmc__na num" tabindex="0">—</span>
    </el-tooltip>
    <!-- 平台明确返回 0：数值照常展示，可标「待核验」，不能当真实消耗 -->
    <el-tooltip
      v-else-if="pending && badgeVisible"
      :content="ZERO_COST_NOTE"
      placement="top"
      :show-after="120"
    >
      <span class="lmc__pending-wrap">
        <span class="num">{{ valueText }}</span>
        <em class="lmc__pending">待核验</em>
      </span>
    </el-tooltip>
    <span v-else class="num">{{ valueText }}</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'

import { formatMoney, formatNumber, formatRoi } from '@/utils/format'

const METRICS_UNAVAILABLE = '平台未返回可用指标'
const ZERO_COST_NOTE = '平台返回 0，待核验'

const props = defineProps({
  // 场次行：后端新增 metricsStatus（nonzero / zero_cost / no_rows / error）
  row: { type: Object, default: () => ({}) },
  // 取哪个场次指标字段
  field: { type: String, required: true },
  // money=金额（带 ¥）/ roi=投产比 / number=整数
  format: {
    type: String,
    default: 'money',
    validator: (value) => ['money', 'roi', 'number'].includes(value),
  },
  // zero_cost 时是否在数值旁标「待核验」；只标在消耗列，避免整行都是标签
  showBadge: { type: Boolean, default: false },
})

// 兼容后端字段尚未上线：没有 metricsStatus 时按旧版 hasMetrics 判断
const status = computed(() => {
  const raw = props.row?.metricsStatus ?? props.row?.metrics?.status ?? ''
  return String(raw || '').toLowerCase()
})

const rawValue = computed(() => props.row?.[props.field])

const numericValue = computed(() => {
  const raw = rawValue.value
  if (raw === null || raw === undefined || raw === '') return null
  const number = Number(raw)
  return Number.isFinite(number) ? number : null
})

// 平台明确没有可用指标（含错误）：不给数值，也不给 0
const platformUnavailable = computed(
  () => status.value === 'no_rows' || status.value === 'error',
)

const zeroCost = computed(() => status.value === 'zero_cost')

const unavailable = computed(() => {
  if (numericValue.value === null) return true
  if (platformUnavailable.value) return true
  if (!status.value && props.row?.hasMetrics === false) return true
  // ROI 为 0 不是有效投产比；平台返回 0 时只给「待核验」说明
  if (props.format === 'roi' && numericValue.value === 0) return true
  return false
})

const pending = computed(() => !unavailable.value && zeroCost.value)

const badgeVisible = computed(() => props.showBadge && !platformUnavailable.value)

const valueText = computed(() => {
  const number = numericValue.value
  if (number === null) return '—'
  if (props.format === 'roi') return formatRoi(number)
  if (props.format === 'number') return formatNumber(number)
  return `¥${formatMoney(number)}`
})

const tip = computed(() => {
  if (zeroCost.value) return ZERO_COST_NOTE
  const detail = String(
    props.row?.metricsMessage || props.row?.metricsError || props.row?.metricsNote || '',
  ).trim()
  return detail && !detail.startsWith(METRICS_UNAVAILABLE)
    ? `${METRICS_UNAVAILABLE}：${detail}`
    : METRICS_UNAVAILABLE
})
</script>

<style scoped>
.lmc {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-variant-numeric: tabular-nums;
}

.lmc__na {
  color: var(--qc-ink-3);
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

.lmc__pending-wrap {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: help;
}

.lmc__pending {
  padding: 0 3px;
  border-radius: 3px;
  background: var(--qc-warning-soft);
  color: var(--qc-warning);
  font-size: 10px;
  font-style: normal;
  font-weight: 600;
  line-height: 14px;
  white-space: nowrap;
}
</style>
