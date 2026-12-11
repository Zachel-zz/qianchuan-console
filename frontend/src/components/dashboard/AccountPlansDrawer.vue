<template>
  <el-drawer
    :model-value="modelValue"
    :title="account?.name || '账户计划'"
    size="66%"
    @update:model-value="emit('update:modelValue', $event)"
    @open="handleOpen"
  >
    <div v-if="account" class="drawer">
      <div class="drawer__meta">
        <span class="mono muted">账户 ID {{ account.advertiserId }}</span>
        <div class="drawer__stats">
          <span>合计综合成本 <b class="num">¥{{ formatMoney(account.costTotal) }}</b></span>
          <span class="muted">
            直播 ¥{{ formatMoney(account.costLive) }} / 商品 ¥{{ formatMoney(account.costProduct) }}
          </span>
          <span>成交 <b class="num">{{ formatMoneyOrDash(account.revenue) }}</b></span>
          <span>{{ NET_SETTLE_ROI_LABEL }} <b class="num">{{ formatRoiOrDash(account.roi) }}</b></span>
          <span>在投 <b class="num">{{ account.activePlanCount }}</b></span>
        </div>
      </div>

      <div class="drawer__delivery">
        <div class="drawer__delivery-head">
          <span class="drawer__delivery-label">投放状态</span>
          <el-tag
            :type="deliveryMeta(account.deliveryStatus).type"
            effect="light"
            size="small"
            round
          >
            {{ deliveryText(account) }}
          </el-tag>
          <span v-if="account.deliveryStatus === 'DELIVERY_OK'" class="muted drawer__note">
            单计划投放中，按此判定为直播中
          </span>
          <span
            v-else-if="account.deliveryStatus === 'LIVE_ROOM_OFF'"
            class="drawer__off"
          >
            官方：关联直播间未开播
          </span>
          <span
            v-else-if="account.deliveryStatus"
            class="muted drawer__note"
          >
            非开播原因，仅显示官方状态，不判定开播
          </span>
        </div>
        <div class="drawer__evidence">
          <span>
            计划 <b>{{ account.deliveryPlanName || '—' }}</b>
            （<span class="mono">{{ account.deliveryPlanId || '—' }}</span>）
          </span>
          <span>ad_info.status <b class="mono">{{ account.deliveryStatus || '—' }}</b></span>
          <span>opt_status <b class="mono">{{ account.deliveryOptStatus || '—' }}</b></span>
          <span>预算 <b class="num">{{ formatMoneyOrDash(account.deliveryPlanBudget) }}</b></span>
          <span>ROI 目标 <b class="num">{{ formatRoiTarget(account.deliveryPlanRoiGoal) }}</b></span>
          <span>主播 <b>{{ account.deliveryAnchorName || '—' }}</b></span>
          <span>modify_time <b class="mono">{{ account.deliveryModifyTime || '—' }}</b></span>
          <span>同步于 <b class="mono">{{ formatUtcDateTime(account.deliverySyncedAt) }}</b></span>
        </div>
      </div>

      <PlanTable
        v-if="account.advertiserId"
        :advertiser-id="account.advertiserId"
        :max-height="560"
        @view="openDetail"
      />
    </div>

    <PlanDetailDialog v-model="detailVisible" :plan-pk="selectedPlanPk" />
  </el-drawer>
</template>

<script setup>
import { ref } from 'vue'

import PlanDetailDialog from '@/components/plans/PlanDetailDialog.vue'
import PlanTable from '@/components/plans/PlanTable.vue'
import { DELIVERY_STATUS } from '@/constants'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatMoneyOrDash, formatRoi, formatRoiOrDash, formatUtcDateTime } from '@/utils/format'

defineProps({
  modelValue: { type: Boolean, default: false },
  account: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const detailVisible = ref(false)
const selectedPlanPk = ref(0)

const deliveryMeta = (code) => DELIVERY_STATUS[code] || { label: code || '—', type: 'info' }
const deliveryText = (account) =>
  account.deliveryStatusDisplay || deliveryMeta(account.deliveryStatus).label || '—'
const formatRoiTarget = (value) => formatRoi(value)

const openDetail = (row) => {
  selectedPlanPk.value = row.planPk
  detailVisible.value = true
}

const handleOpen = () => {
  detailVisible.value = false
}
</script>

<style scoped>
.drawer__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.drawer__stats {
  display: flex;
  gap: 18px;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.drawer__stats b {
  color: var(--qc-ink);
  margin-left: 4px;
  font-size: 13px;
}

.drawer__delivery {
  padding: 10px 12px;
  margin-bottom: 14px;
  background: #fbfbfc;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.drawer__delivery-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.drawer__delivery-label {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.drawer__off {
  font-size: 11.5px;
  color: #b54708;
}

.drawer__note {
  font-size: 11.5px;
}

.drawer__evidence {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.drawer__evidence b {
  color: var(--qc-ink);
  font-weight: 500;
}
</style>
