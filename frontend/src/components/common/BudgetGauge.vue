<template>
  <div class="gauge" :class="{ 'gauge--warn': level === 'warn', 'gauge--crit': level === 'crit' }">
    <span v-if="showLabel" class="gauge__label">{{ label }}</span>
    <div class="gauge__ticks" role="img" :aria-label="`${label}使用率 ${usageText}`">
      <i
        v-for="tick in TICKS"
        :key="tick"
        :class="{ 'is-on': tick <= filled, 'is-zone': tick > TICKS - ZONE }"
      ></i>
    </div>
    <b class="gauge__value num">
      {{ usageText }}<span v-if="budgetText && showBudget" class="gauge__budget"> · {{ budgetText }}</span>
    </b>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { formatMoney } from '@/utils/format'

const TICKS = 20
// 最后 10% 是撞线区，刻度先铺淡红底，扫一眼就知道离危险还有多远
const ZONE = 2

const props = defineProps({
  // 0~1+，超过 1 按满格画
  usage: { type: Number, default: 0 },
  budget: { type: [Number, String], default: null },
  label: { type: String, default: '日预算' },
  // 表格等窄列可只保留刻度与百分比
  showLabel: { type: Boolean, default: true },
  showBudget: { type: Boolean, default: true },
})

const filled = computed(() => Math.min(Math.max(Math.round(props.usage * TICKS), 0), TICKS))
// 80% 起提示、90% 起整条转红：颜色跟着「离撞线还有多远」走，而不是等最后一格
const level = computed(() => (props.usage >= 0.9 ? 'crit' : props.usage >= 0.8 ? 'warn' : 'ok'))
const usageText = computed(() => `${(props.usage * 100).toFixed(1)}%`)
const budgetText = computed(() => {
  const value = Number(props.budget)
  return Number.isFinite(value) && value > 0 ? `¥${formatMoney(value)}` : ''
})
</script>

<style scoped>
.gauge {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 10.5px;
  color: var(--qc-ink-3);
}

.gauge__label {
  flex: none;
  letter-spacing: 0.02em;
}

.gauge__ticks {
  display: flex;
  gap: 2px;
  flex: 1;
  max-width: 210px;
  min-width: 80px;
}

.gauge__ticks i {
  flex: 1;
  height: 7px;
  background: #e6eaec;
}

.gauge__ticks i.is-zone {
  background: rgba(179, 38, 30, 0.16);
}

.gauge__ticks i.is-on {
  background: var(--qc-success);
}

.gauge--warn .gauge__ticks i.is-on {
  background: var(--qc-warning);
}

.gauge--crit .gauge__ticks i.is-on {
  background: var(--qc-danger);
}

.gauge--crit .gauge__value {
  color: var(--qc-danger);
}

.gauge--warn .gauge__value {
  color: var(--qc-warning);
}

.gauge__ticks i.is-on.is-zone {
  background: var(--qc-danger);
}

.gauge__value {
  margin-left: auto;
  font-family: var(--qc-mono);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--qc-ink-2);
  white-space: nowrap;
}

.gauge__budget {
  color: var(--qc-ink-3);
  font-weight: 400;
}
</style>
