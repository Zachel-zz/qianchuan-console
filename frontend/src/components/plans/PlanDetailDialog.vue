<template>
  <el-dialog
    :model-value="modelValue"
    title="计划详情"
    width="820px"
    @update:model-value="emit('update:modelValue', $event)"
    @open="load"
  >
    <div v-loading="loading" class="detail">
      <template v-if="detail">
        <div class="detail__head">
          <div>
            <h3 class="detail__name">{{ detail.name }}</h3>
            <p class="detail__meta mono">计划 ID {{ detail.planId }} · {{ detail.advertiserId }}</p>
          </div>
          <div class="detail__tags">
            <el-tag :type="planTag(detail.status).type" effect="light">
              {{ planTag(detail.status).label }}
            </el-tag>
            <el-tag :type="auditTag(detail.auditStatus).type" effect="plain">
              {{ auditTag(detail.auditStatus).label }}
            </el-tag>
          </div>
        </div>

        <div class="detail__metrics">
          <div v-for="item in metrics" :key="item.label" class="detail__metric">
            <span class="detail__metric-label">
              <el-tooltip v-if="item.hint" :content="item.hint" placement="top" effect="dark">
                <span class="detail__metric-label-text">{{ item.label }}</span>
              </el-tooltip>
              <template v-else>{{ item.label }}</template>
            </span>
            <span class="detail__metric-value num">{{ item.value }}</span>
          </div>
        </div>

        <div class="detail__chart">
          <div class="flex-between">
            <h4 class="panel__title">今日分时趋势</h4>
            <span class="muted" style="font-size: 12px">分时仅展示消耗；成交 / ROI 为当日汇总</span>
          </div>
          <ChartBox :option="chartOption" height="240px" />
        </div>
      </template>
    </div>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'

import { fetchPlanDetail } from '@/api/modules/ops'
import ChartBox from '@/components/common/ChartBox.vue'
import { AUDIT_STATUS, PLAN_STATUS, PROMOTION_SCOPE_LABEL } from '@/constants'
import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatMoneyOrDash, formatRoiOrDash, hourLabel } from '@/utils/format'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  planPk: { type: Number, default: 0 },
})
const emit = defineEmits(['update:modelValue'])

const detail = ref(null)
const loading = ref(false)

const planTag = (value) => PLAN_STATUS[value] || { label: value, type: 'info' }
const auditTag = (value) => AUDIT_STATUS[value] || { label: value, type: 'info' }

const metrics = computed(() => {
  if (!detail.value) return []
  return [
    {
      label: '今日综合成本',
      hint: METRIC_HINTS.cost,
      value: `¥${formatMoney(detail.value.cost)}`,
    },
    {
      label: '投放口径',
      value: PROMOTION_SCOPE_LABEL[detail.value.promotionScope] || '直播全域',
    },
    { label: '今日成交', value: formatMoneyOrDash(detail.value.revenue) },
    { label: NET_SETTLE_ROI_LABEL, value: formatRoiOrDash(detail.value.roi) },
    { label: '成交单量', value: detail.value.orderCount || 0 },
    { label: '出价', value: `¥${formatMoney(detail.value.bid)}` },
    { label: '日预算', value: `¥${formatMoney(detail.value.budget)}` },
  ]
})

const chartOption = computed(() => {
  const trend = detail.value?.trend || []
  return {
    tooltip: { trigger: 'axis' },
    legend: { bottom: 0, icon: 'roundRect', itemWidth: 10, itemHeight: 4 },
    grid: { left: 8, right: 12, top: 16, bottom: 34, containLabel: true },
    xAxis: {
      type: 'category',
      data: trend.map((item) => hourLabel(item.hour)),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#dfe4e6' } },
      axisLabel: { color: '#6b757c', fontSize: 11, interval: 3 },
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: '#eef1f2' } },
      axisLabel: { color: '#6b757c', fontSize: 11 },
    },
    series: [
      {
        name: '消耗',
        type: 'bar',
        barWidth: 8,
        itemStyle: { color: '#c7d2fe', borderRadius: [3, 3, 0, 0] },
        data: trend.map((item) => item.cost),
      },
    ],
  }
})

const load = async () => {
  if (!props.planPk) return
  loading.value = true
  try {
    detail.value = await fetchPlanDetail(props.planPk)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.detail {
  min-height: 300px;
}

.detail__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.detail__name {
  margin: 0 0 4px;
  font-size: 17px;
}

.detail__meta {
  margin: 0;
  color: var(--qc-ink-3);
}

.detail__tags {
  display: flex;
  gap: 6px;
}

.detail__metrics {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 10px;
  margin: 18px 0;
}

.detail__metric {
  background: #f9fafb;
  border: 1px solid var(--qc-line);
  border-radius: 10px;
  padding: 10px 12px;
}

.detail__metric-label {
  font-size: 11px;
  color: var(--qc-ink-3);
  display: block;
  margin-bottom: 4px;
}

.detail__metric-label-text {
  border-bottom: 1px dashed var(--qc-ink-4);
  cursor: help;
}

.detail__metric-value {
  font-size: 16px;
  font-weight: 600;
}

.detail__chart {
  border-top: 1px solid var(--qc-line);
  padding-top: 14px;
}

@media (max-width: 800px) {
  .detail__metrics {
    grid-template-columns: repeat(3, 1fr);
  }
}
</style>
