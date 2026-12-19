<template>
  <span
    class="qc-unavailable-host"
    data-testid="qc-unavailable"
    :data-state="unavailable ? 'unavailable' : 'available'"
    :data-kind="unavailable ? kind : ''"
    :data-format="format"
    :data-reason="unavailable ? reason : ''"
  >
    <span v-if="!unavailable" class="qc-value">
      <slot>{{ displayValue }}</slot>
    </span>
    <el-tooltip v-else :content="tip" placement="top" :show-after="120">
      <span class="qc-unavailable" data-testid="qc-unavailable-text" tabindex="0">
        {{ unavailableLabel }}
      </span>
    </el-tooltip>
  </span>
</template>

<script>
// 全站缺数统一文案：同一含义只允许这一种写法，避免「—」「暂无」「0」混用。
export const QC_UNAVAILABLE_TEXT = '— 不可用'

// 缺数原因分类：权限 / 空 / 零消耗 / 取数失败 / 无快照 / 待核。
export const QC_UNAVAILABLE_KIND = {
  permission: '无权限',
  empty: '无数据',
  zero: '零消耗',
  failure: '取数失败',
  snapshot: '无快照',
  pending: '待核',
}

export const QC_UNAVAILABLE_FALLBACK = {
  permission: '当前账号没有该字段的查看权限',
  empty: '接口正常返回，但所选范围内没有数据',
  zero: '接口返回的消耗为 0，无法据此计算该指标',
  failure: '接口调用失败，暂时取不到该字段',
  snapshot: '暂无可用快照，请稍后重试',
  pending: '口径尚未确认，暂不展示数值',
}

// 供页面级缺数提示复用，保证 tooltip 与组件内文案一致。
export const qcUnavailableTip = (kind = 'empty', reason = '') => {
  const label = QC_UNAVAILABLE_KIND[kind] || QC_UNAVAILABLE_KIND.empty
  const detail = reason || QC_UNAVAILABLE_FALLBACK[kind] || QC_UNAVAILABLE_FALLBACK.empty
  return detail.startsWith(label) ? detail : `${label}：${detail}`
}
</script>

<script setup>
import { computed } from 'vue'

import {
  formatMoney,
  formatNumber,
  formatPercentValue,
  formatRoi,
} from '@/utils/format'

const props = defineProps({
  // 后端原始值；null / undefined / 空串 / NaN 一律视为不可用
  value: { type: [Number, String], default: null },
  // 具体原因：优先用后端 missing / error 原文，前端不自己编
  reason: { type: String, default: '' },
  kind: { type: String, default: 'empty' },
  format: {
    type: String,
    default: 'text',
    validator: (value) =>
      ['text', 'money', 'number', 'roi', 'percentValue'].includes(value),
  },
  digits: { type: Number, default: 2 },
  prefix: { type: String, default: '' },
  suffix: { type: String, default: '' },
  // ROI / 比率等「0 不代表有值」的指标：0 按不可用处理
  zeroAsMissing: { type: Boolean, default: false },
  // 局部覆盖不可用文案：默认沿用全站统一文案，素材库等页面可传「-」
  unavailableText: { type: String, default: '' },
})

const unavailableLabel = computed(() => props.unavailableText || QC_UNAVAILABLE_TEXT)

const unavailable = computed(() => {
  const raw = props.value
  if (raw === null || raw === undefined || raw === '') return true
  const number = Number(raw)
  if (!Number.isFinite(number)) return true
  return props.zeroAsMissing && number === 0
})

const displayValue = computed(() => {
  const raw = props.value
  if (props.format === 'text') return String(raw ?? '')
  const number = Number(raw)
  const text =
    props.format === 'money'
      ? formatMoney(number, props.digits)
      : props.format === 'number'
        ? formatNumber(number)
        : props.format === 'roi'
          ? formatRoi(number)
          : formatPercentValue(number, props.digits)
  return `${props.prefix}${text}${props.suffix}`
})

const tip = computed(() => qcUnavailableTip(props.kind, props.reason))
</script>

<style scoped>
.qc-unavailable-host {
  display: inline;
}

.qc-value {
  font-variant-numeric: tabular-nums;
}

/* 缺数统一用低对比度灰字 + 虚线下划线，悬停给原因；任何页面都不允许显示成 0 */
.qc-unavailable {
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
  color: var(--qc-ink-3);
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}
</style>
