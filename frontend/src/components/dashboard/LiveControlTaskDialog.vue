<template>
  <el-dialog
    v-model="listVisible"
    width="min(1560px, 96vw)"
    append-to-body
    destroy-on-close
  >
    <template #header>
      <div class="lb-task__header">
        <span class="lb-task__title">{{ title }}</span>
        <el-button
          v-if="showBatchLink"
          type="primary"
          size="small"
          :disabled="!advertiserId"
          @click="emit('batch-link')"
        >
          批量调控
        </el-button>
      </div>
    </template>
    <ControlTaskInlineTable
      v-if="listVisible && advertiserId"
      :advertiser-id="advertiserId"
      @changed="emit('changed', $event)"
    />
  </el-dialog>
</template>

<script setup>
import { computed } from 'vue'

import ControlTaskInlineTable from '@/components/batch/ControlTaskInlineTable.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  advertiserId: { type: String, default: '' },
  roomName: { type: String, default: '' },
  // 直播大屏里提供「批量调控」跳转；批量页自己就是批量页，不再重复展示
  showBatchLink: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'batch-link', 'changed'])

const listVisible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const title = computed(
  () => `在投调控任务${props.roomName ? ` · ${props.roomName}` : ''}`,
)
</script>

<style scoped>
.lb-task__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-right: 24px;
}

.lb-task__title {
  font-size: 15px;
  font-weight: 600;
  color: var(--qc-ink-1, #1f2329);
}
</style>
