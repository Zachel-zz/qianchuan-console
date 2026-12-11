<template>
  <span v-if="plans.length === 1" class="plan-cell plan-cell--single">
    <el-tag size="small" :type="tagType(plans[0])" effect="plain">
      {{ typeLabel(plans[0]) }}
    </el-tag>
    <span class="plan-cell__name" :title="planName(plans[0])">{{ planName(plans[0]) }}</span>
    <span class="plan-cell__id mono">{{ plans[0].planId }}</span>
  </span>
  <span v-else-if="plans.length" class="plan-cell">
    <el-popover
      trigger="click"
      placement="top-start"
      :width="440"
      :show-arrow="false"
      popper-class="plan-popover"
    >
      <template #reference>
        <button type="button" class="plan-cell__trigger">{{ plans.length }} 个计划</button>
      </template>
      <div class="plan-popover__head">关联计划（{{ plans.length }}）</div>
      <ul class="plan-popover__list">
        <li v-for="plan in plans" :key="plan.planId" class="plan-popover__item">
          <span class="plan-popover__name" :title="planName(plan)">{{ planName(plan) }}</span>
          <el-tag size="small" :type="tagType(plan)" effect="plain">
            {{ typeLabel(plan) }}
          </el-tag>
          <span class="plan-popover__id mono">{{ plan.planId }}</span>
        </li>
      </ul>
    </el-popover>
  </span>
  <span v-else class="muted">{{ emptyText }}</span>
</template>

<script setup>
defineProps({
  plans: { type: Array, default: () => [] },
  emptyText: { type: String, default: '—' },
})

const typeLabel = (plan) =>
  plan.label || (plan.planType === 'live' ? '直播计划' : '商品自选计划')

const planName = (plan) => plan.planName || '未命名计划'

const tagType = (plan) => (plan.source === 'promshop_product_get' ? 'warning' : 'info')
</script>

<style scoped>
.plan-cell--single {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  max-width: 220px;
  font-size: 11.5px;
  vertical-align: middle;
}

.plan-cell__name {
  max-width: 110px;
  overflow: hidden;
  color: var(--qc-ink);
  white-space: nowrap;
  text-overflow: ellipsis;
}

.plan-cell__id {
  color: var(--qc-ink-3);
  font-size: 10.5px;
}

.plan-cell__trigger {
  padding: 0;
  font-size: 12px;
  color: var(--qc-primary, #2f6bff);
  background: none;
  border: none;
  cursor: pointer;
}

.plan-cell__trigger:hover {
  text-decoration: underline;
}

.plan-popover__head {
  margin-bottom: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--qc-ink);
}

.plan-popover__list {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 300px;
  overflow-y: auto;
}

.plan-popover__item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  border-top: 1px solid var(--qc-line);
  font-size: 11.5px;
}

.plan-popover__item:first-child {
  border-top: none;
}

.plan-popover__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--qc-ink);
}

.plan-popover__id {
  flex: none;
  color: var(--qc-ink-3);
}
</style>
