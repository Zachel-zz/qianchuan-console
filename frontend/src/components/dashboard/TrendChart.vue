<template>
  <div class="trend">
    <div class="trend__toolbar">
      <div class="trend__tabs">
        <button
          v-for="item in metricTabs"
          :key="item.value"
          type="button"
          class="trend__tab"
          :class="{
            'trend__tab--active': metric === item.value,
            'trend__tab--disabled': item.disabled,
          }"
          :title="item.disabled ? '全域接口成交字段名待确认' : ''"
          @click="selectMetric(item)"
        >
          {{ item.label }}
        </button>
      </div>
      <span class="trend__hint">{{ scopeLabel }}</span>
    </div>
    <ChartBox :option="option" :height="height" :loading="loading" />
  </div>
</template>

<script setup>
import { computed } from 'vue'

import ChartBox from '@/components/common/ChartBox.vue'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatRoi, hourLabel, shortDate } from '@/utils/format'

const props = defineProps({
  points: { type: Array, default: () => [] },
  accounts: { type: Array, default: () => [] },
  buckets: { type: Array, default: () => [] },
  granularity: { type: String, default: 'day' },
  metric: { type: String, default: 'cost' },
  scopeId: { type: String, default: 'all' },
  loading: { type: Boolean, default: false },
  height: { type: String, default: '320px' },
})
const emit = defineEmits(['update:metric'])

// 成交 / ROI 已接入 uni_promotion/data/get，可正常切换
const metricTabs = [
  { value: 'cost', label: '综合成本', disabled: false },
  { value: 'revenue', label: '成交', disabled: false },
  { value: 'roi', label: NET_SETTLE_ROI_LABEL, disabled: false },
]

// 图表配色：与纸面同一套低饱和色，主色打头；红色不出现在正常数据系列里
const palette = ['#17415e', '#12795a', '#a26200', '#4e5960', '#7c5a7a', '#2f6f8f']

const selectMetric = (item) => {
  if (item.disabled) return
  emit('update:metric', item.value)
}

const buckets = computed(() => props.buckets || [])

const byAccount = computed(() => {
  const map = new Map()
  props.points.forEach((point) => {
    if (!map.has(point.advertiserId)) map.set(point.advertiserId, new Map())
    map.get(point.advertiserId).set(point.bucket, point)
  })
  return map
})

const scopeLabel = computed(() => {
  const suffix = props.granularity === 'day' ? '按日' : '按小时'
  if (props.scopeId === 'all') return `全部账户叠加对比 · ${suffix}`
  const account = props.accounts.find((item) => item.advertiserId === props.scopeId)
  return account ? `${account.name} · ${suffix}` : `单账户视角 · ${suffix}`
})

const series = computed(() => {
  const visibleAccounts =
    props.scopeId === 'all'
      ? props.accounts
      : props.accounts.filter((item) => item.advertiserId === props.scopeId)

  const list = visibleAccounts.map((account, index) => {
    const pointMap = byAccount.value.get(account.advertiserId) || new Map()
    return {
      name: account.name,
      type: 'line',
      smooth: true,
      symbol: 'none',
      lineStyle: { width: 2.2, color: palette[index % palette.length] },
      itemStyle: { color: palette[index % palette.length] },
      data: buckets.value.map((bucket) => pointMap.get(bucket)?.[props.metric] ?? null),
    }
  })

  if (props.scopeId === 'all' && visibleAccounts.length > 1) {
    list.push({
      name: '汇总',
      type: 'line',
      smooth: true,
      symbol: 'none',
      lineStyle: { width: 1.8, type: 'dashed', color: '#8a949a' },
      itemStyle: { color: '#8a949a' },
      data: buckets.value.map((bucket) => aggregateBucket(bucket, visibleAccounts)),
    })
  }
  return list
})

// 汇总线按口径聚合；ROI 必须用 净成交合计 / 消耗合计，不能把各账户 ROI 相加
const aggregateBucket = (bucket, visibleAccounts) => {
  let cost = 0
  let revenue = 0
  let settle = 0
  let settleReady = true
  let costHit = false
  let revenueHit = false
  visibleAccounts.forEach((account) => {
    const point = (byAccount.value.get(account.advertiserId) || new Map()).get(bucket)
    if (!point) return
    cost += Number(point.cost || 0)
    costHit = true
    if (point.revenue !== null && point.revenue !== undefined) {
      revenue += Number(point.revenue)
      revenueHit = true
    }
    if (point.settleAmount !== null && point.settleAmount !== undefined) {
      settle += Number(point.settleAmount)
    } else {
      settleReady = false
    }
  })
  if (props.metric === 'roi') {
    return settleReady && cost > 0 ? settle / cost : null
  }
  if (props.metric === 'revenue') return revenueHit ? revenue : null
  return costHit ? cost : null
}

const xLabels = computed(() =>
  buckets.value.map((bucket) =>
    props.granularity === 'day' ? shortDate(bucket) : hourLabel(Number(bucket)),
  ),
)

const option = computed(() => ({
  color: palette,
  tooltip: {
    trigger: 'axis',
    valueFormatter: (value) => {
      if (value === null || value === undefined) return '—'
      if (props.metric === 'roi') return formatRoi(value)
      return `¥${formatMoney(value)}`
    },
  },
  legend: {
    bottom: 0,
    icon: 'roundRect',
    itemWidth: 10,
    itemHeight: 4,
    textStyle: { color: '#465159', fontSize: 11 },
  },
  grid: { left: 8, right: 16, top: 20, bottom: 40, containLabel: true },
  xAxis: {
    type: 'category',
    boundaryGap: false,
    data: xLabels.value,
    axisLine: { lineStyle: { color: '#dfe4e6' } },
    axisTick: { show: false },
    axisLabel: {
      color: '#6b757c',
      fontSize: 11,
      interval: props.granularity === 'day' ? 0 : 2,
    },
  },
  yAxis: {
    type: 'value',
    splitLine: { lineStyle: { color: '#eef1f2' } },
    axisLabel: {
      color: '#6b757c',
      fontSize: 11,
      formatter: (value) => (value >= 1000 ? `${value / 1000}k` : value),
    },
  },
  series: series.value,
}))
</script>

<style scoped>
.trend__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.trend__tabs {
  display: inline-flex;
  background: var(--qc-inset);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  padding: 2px;
  gap: 2px;
}

.trend__tab {
  border: 1px solid transparent;
  background: transparent;
  font-size: 12px;
  color: var(--qc-ink-2);
  padding: 4px 14px;
  border-radius: var(--qc-radius-sm);
  cursor: pointer;
}

.trend__tab--active {
  background: var(--qc-card);
  color: var(--qc-ink);
  border: 1px solid var(--qc-line-strong);
  font-weight: 600;
}

.trend__tab--disabled {
  color: #c0c6d0;
  cursor: not-allowed;
}

.trend__hint {
  font-size: 11px;
  color: var(--qc-ink-3);
}
</style>
