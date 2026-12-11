<template>
  <el-dialog
    :model-value="modelValue"
    title="变更预览 · 需二次确认"
    width="860px"
    :close-on-click-modal="false"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <template v-if="preview">
      <div class="preview__summary">
        <div>
          <p class="preview__account">{{ preview.advertiserName }}</p>
          <p class="preview__action">
            {{ preview.actionLabel }}
            <b>{{ actionSymbol }}{{ preview.value }}</b>
            · 共 {{ preview.planCount }} 条计划
          </p>
        </div>
        <div class="preview__counts">
          <span class="preview__count preview__count--ok">{{ preview.validCount }} 可执行</span>
          <span class="preview__count preview__count--block">{{ preview.blockedCount }} 阻断</span>
          <span class="preview__count">{{ preview.skippedCount }} 跳过</span>
        </div>
      </div>

      <div class="preview__limits">
        <span>单次上限 {{ preview.limits.maxBatchSize }} 条</span>
        <span>单账户每小时 {{ preview.limits.hourlyLimit }} 次（已用 {{ preview.limits.hourlyUsed }}）</span>
        <span>计划冷却 {{ preview.limits.cooldownSeconds }}s</span>
        <span>执行器：{{ preview.executor === 'mock' ? '模拟（不调千川写接口）' : '千川真实接口' }}</span>
      </div>

      <el-table :data="preview.items" size="small" max-height="380">
        <el-table-column label="计划" min-width="200">
          <template #default="{ row }">
            <div class="preview__plan">
              <span>{{ row.planName }}</span>
              <span class="mono muted">{{ row.planId }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="变更项" width="84">
          <template #default="{ row }">{{ fieldLabel(row.field) }}</template>
        </el-table-column>
        <el-table-column label="原值 → 新值" min-width="170">
          <template #default="{ row }">
            <span class="num preview__old">{{ row.oldValue || '—' }}</span>
            <el-icon class="preview__arrow"><Right /></el-icon>
            <span class="num preview__new">{{ row.newValue }}</span>
          </template>
        </el-table-column>
        <el-table-column label="校验" width="92">
          <template #default="{ row }">
            <el-tag :type="ITEM_STATUS[row.status]?.type || 'info'" size="small" effect="light">
              {{ ITEM_STATUS[row.status]?.label || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="170">
          <template #default="{ row }">
            <span class="preview__reason">{{ row.reason || '校验通过' }}</span>
          </template>
        </el-table-column>
      </el-table>

      <el-checkbox v-model="autoRollback" class="preview__rollback">
        失败时自动回滚本批次已生效的计划
      </el-checkbox>
    </template>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button
        type="primary"
        :disabled="!preview || preview.validCount === 0"
        :loading="loading"
        @click="emit('confirm', { autoRollback })"
      >
        确认执行 {{ preview?.validCount || 0 }} 条
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'

import { ITEM_STATUS } from '@/constants'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  preview: { type: Object, default: null },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'confirm'])

const autoRollback = ref(false)
const actionSymbol = computed(() => (props.preview?.actionType === 'status' ? '' : '¥'))
const fieldLabel = (field) => ({ budget: '日预算', bid: '出价', status: '状态' }[field] || field)
</script>

<style scoped>
.preview__summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.preview__account {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.preview__action {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--qc-ink-2);
}

.preview__action b {
  color: var(--qc-primary);
}

.preview__counts {
  display: flex;
  gap: 6px;
  font-size: 12px;
}

.preview__count {
  padding: 3px 10px;
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  color: var(--qc-ink-2);
}

.preview__count--ok {
  background: var(--qc-success-soft);
  color: var(--qc-success);
}

.preview__count--block {
  background: var(--qc-danger-soft);
  color: var(--qc-danger);
}

.preview__limits {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
  background: #f9fafb;
  border: 1px dashed var(--qc-line);
  border-radius: 8px;
  padding: 8px 12px;
  margin-bottom: 10px;
}

.preview__plan {
  display: flex;
  flex-direction: column;
  line-height: 1.4;
}

.preview__old {
  color: var(--qc-ink-3);
  text-decoration: line-through;
}

.preview__new {
  color: var(--qc-primary);
  font-weight: 600;
}

.preview__arrow {
  margin: 0 6px;
  color: var(--qc-ink-3);
  font-size: 12px;
  vertical-align: middle;
}

.preview__reason {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.preview__rollback {
  margin-top: 12px;
}
</style>
