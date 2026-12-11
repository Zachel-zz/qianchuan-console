<template>
  <section class="lss">
    <template v-if="visible">
      <div class="lss__head">
        <div class="lss__title-wrap">
          <span class="lss__title">本场直播数据</span>
          <span class="lss__session">
            开播 {{ room.liveStartAtBeijing || '—' }} · 已播 {{ durationText }}
          </span>
          <!-- 跨天提示保留：说明文字删除后，用标签继续提示本场含昨日 -->
          <el-tag
            v-if="room.sessionCrossDayNote"
            size="small"
            type="success"
            effect="plain"
            :title="room.sessionCrossDayNote"
          >
            本场跨天 · 已含昨日
          </el-tag>
        </div>
      </div>

      <div class="lss__grid">
        <div v-for="item in metrics" :key="item.key" class="lss__item">
          <span class="lss__label">{{ item.label }}</span>
          <span class="lss__value num" :class="{ 'is-na': item.na }">
            {{ item.text }}
            <span v-if="item.sub" class="lss__sub">{{ item.sub }}</span>
          </span>
        </div>

        <div class="lss__item lss__item--usage">
          <span class="lss__label">
            直播预算使用率
            <el-tooltip placement="top" :width="300">
              <template #content>
                固定按自然日口径：今日 00:00 → 现在 的账户日消耗 ÷ 直播计划日预算，
                不随本场（跨天）口径变化。平台没有该字段，这里是派生值。
              </template>
              <el-icon class="lss__info"><InfoFilled /></el-icon>
            </el-tooltip>
          </span>
          <div v-if="usageText" class="lss__usage">
            <BudgetGauge
              v-if="usageRatio !== null"
              :usage="usageRatio"
              :show-label="false"
              :show-budget="false"
            />
            <span v-else class="lss__value num">{{ usageText }}</span>
          </div>
          <span v-else class="lss__value num is-na">—</span>
        </div>
      </div>
    </template>

    <p v-else class="lss__empty">
      本场数据仅在计划正常投放且直播中展示（当前未在播）。
    </p>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'

import { formatMoney, formatNumber, formatPercent, formatPercentValue, formatRoi } from '@/utils/format'
import BudgetGauge from '@/components/common/BudgetGauge.vue'

const props = defineProps({
  // 直接来自 /dashboard/live-board 的 room，与直播盯盘大屏同一份数据
  room: { type: Object, default: () => ({}) },
  budget: { type: Number, default: null },
  budgetUnlimited: { type: Boolean, default: false },
  visible: { type: Boolean, default: false },
})

const hasNumber = (value) => typeof value === 'number' && Number.isFinite(value)

const money = (value) => (hasNumber(value) ? `¥${formatMoney(value)}` : '—')

// 只映射直播盯盘大屏实际展示的字段，缺失显示 —，不回退日累计
const metrics = computed(() => {
  const room = props.room || {}
  return [
    { key: 'sessionCost', label: '本场消耗', text: money(room.sessionCost), na: !hasNumber(room.sessionCost) },
    {
      key: 'sessionGmv',
      label: '整体成交金额',
      text: money(room.sessionGmv),
      sub: hasNumber(room.sessionPayOrderCount) ? `${formatNumber(room.sessionPayOrderCount)} 单` : '',
      na: !hasNumber(room.sessionGmv),
    },
    { key: 'sessionRoi', label: '净成交 ROI', text: formatRoi(room.sessionRoi), na: !hasNumber(room.sessionRoi) },
    {
      key: 'sessionRefundRate',
      label: '1 小时退款率',
      text: formatPercentValue(room.sessionRefundRate),
      na: !hasNumber(room.sessionRefundRate),
    },
    {
      key: 'sessionSettleAmount',
      label: '1 小时净成交金额',
      text: money(room.sessionSettleAmount),
      na: !hasNumber(room.sessionSettleAmount),
    },
    {
      key: 'sessionSettleOrderCount',
      label: '1 小时净成交单数',
      text: formatNumber(room.sessionSettleOrderCount),
      na: !hasNumber(room.sessionSettleOrderCount),
    },
    {
      key: 'sessionCompositeCost',
      label: '综合订单成本',
      text: money(room.sessionCompositeCost),
      na: !hasNumber(room.sessionCompositeCost),
    },
    { key: 'last5mCost', label: '近 5 分钟消耗', text: money(room.last5mCost), na: !hasNumber(room.last5mCost) },
  ]
})

const durationText = computed(() => {
  const seconds = Number(props.room?.liveDurationSeconds)
  if (!Number.isFinite(seconds) || seconds <= 0) return '—'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  return `${minutes} 分`
})

// 日预算使用率固定自然日口径：今日日消耗 ÷ 直播计划日预算，不随本场跨天口径变化
const usageRatio = computed(() => {
  if (props.budgetUnlimited) return null
  const room = props.room || {}
  if (room.budgetUsage !== null && room.budgetUsage !== undefined) {
    const fromRoom = Number(room.budgetUsage)
    if (Number.isFinite(fromRoom) && fromRoom >= 0) return fromRoom
  }
  const cost = room.dayCost === null || room.dayCost === undefined ? NaN : Number(room.dayCost)
  const budget = Number(props.budget)
  if (!Number.isFinite(cost) || !Number.isFinite(budget) || budget <= 0) return null
  return cost / budget
})

const usageText = computed(() =>
  props.budgetUnlimited ? '不限' : usageRatio.value === null ? '' : formatPercent(usageRatio.value),
)
</script>

<style scoped>
.lss {
  margin: 4px 0 12px;
  padding: 12px 14px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.lss__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  min-height: 20px;
}

.lss__title-wrap {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.lss__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--qc-ink-1);
}

.lss__session {
  font-size: 12px;
  color: var(--el-color-success);
}

.lss__grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px 18px;
}

.lss__item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.lss__label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.lss__info {
  font-size: 12px;
  cursor: help;
}

.lss__value {
  font-size: 16px;
  font-weight: 600;
  color: var(--qc-ink-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.lss__value.is-na {
  color: var(--qc-ink-3);
  font-weight: 400;
}

.lss__sub {
  margin-left: 6px;
  font-size: 12px;
  font-weight: 400;
  color: var(--qc-ink-3);
}

.lss__usage {
  display: flex;
  align-items: center;
  gap: 8px;
}

.lss__progress {
  flex: 1;
  min-width: 48px;
}

.lss__progress :deep(.el-progress) {
  width: 100%;
}

.lss__item--usage .lss__value {
  font-size: 14px;
}

.lss__empty {
  margin: 0;
  font-size: 12px;
  color: var(--qc-ink-3);
}

@media (max-width: 1200px) {
  .lss__grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .lss__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
