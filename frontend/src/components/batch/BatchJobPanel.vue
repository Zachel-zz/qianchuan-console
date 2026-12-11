<template>
  <section class="panel job">
    <div class="panel__head">
      <div class="job__title">
        <h2 class="panel__title">批次执行</h2>
        <span class="mono muted">{{ job.jobNo }}</span>
        <el-tag :type="statusMeta.type" size="small" effect="light">
          {{ statusMeta.label }}
        </el-tag>
      </div>
      <div class="job__actions">
        <el-button
          v-if="['pending', 'running'].includes(job.status)"
          size="small"
          :loading="loading"
          @click="emit('abort')"
        >
          中止整批
        </el-button>
        <el-button
          v-if="['success', 'partial'].includes(job.status)"
          size="small"
          type="warning"
          plain
          :loading="loading"
          @click="emit('rollback', job.jobNo)"
        >
          回滚本批
        </el-button>
      </div>
    </div>

    <div class="panel__body">
      <div class="job__meta">
        <span>操盘手 {{ job.operatorName }}</span>
        <span>{{ job.actionLabel }} → {{ job.actionValue }}</span>
        <span>共 {{ job.total }} 条</span>
        <span>成功 {{ job.successCount }}</span>
        <span>失败 {{ job.failedCount }}</span>
        <span>跳过/中止 {{ job.skippedCount }}</span>
      </div>
      <el-progress
        :percentage="progress"
        :status="job.status === 'partial' ? 'exception' : undefined"
        :stroke-width="8"
        class="job__progress"
      />

      <el-table :data="job.items" size="small" max-height="300">
        <el-table-column label="计划" min-width="180">
          <template #default="{ row }">
            <div class="job__plan">
              <span>{{ row.planName }}</span>
              <span class="mono muted">{{ row.planId }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="原值 → 新值" width="180">
          <template #default="{ row }">
            <span class="num muted">{{ row.oldValue }}</span>
            <el-icon class="job__arrow"><Right /></el-icon>
            <span class="num">{{ row.newValue }}</span>
          </template>
        </el-table-column>
        <el-table-column label="调控任务 ID" width="170">
          <template #default="{ row }">
            <span v-if="row.resultId" class="mono">{{ row.resultId }}</span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="结果" width="96">
          <template #default="{ row }">
            <el-tag :type="ITEM_STATUS[row.status]?.type || 'info'" size="small" effect="light">
              {{ ITEM_STATUS[row.status]?.label || row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="200">
          <template #default="{ row }">
            <span class="muted job__msg">{{ row.message || '—' }}</span>
            <el-popover v-if="row.paramsJson" placement="left" :width="460" trigger="click">
              <template #reference>
                <el-button link type="primary" size="small">请求参数</el-button>
              </template>
              <div class="mono job__params-head">{{ row.apiPath }}</div>
              <pre class="job__params">{{ prettyParams(row) }}</pre>
            </el-popover>
          </template>
        </el-table-column>
        <el-table-column label="执行时间" width="170">
          <template #default="{ row }">
            <span class="muted mono">{{ row.executedAt ? formatUtcDateTime(row.executedAt) : '—' }}</span>
            <span v-if="row.durationMs != null" class="muted job__duration">
              · {{ (row.durationMs / 1000).toFixed(1) }}s
            </span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'

import { ITEM_STATUS, JOB_STATUS } from '@/constants'
import { formatUtcDateTime } from '@/utils/format'

const props = defineProps({
  job: { type: Object, required: true },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['abort', 'rollback'])

const statusMeta = computed(() => JOB_STATUS[props.job.status] || JOB_STATUS.pending)
const progress = computed(() => {
  const finished = props.job.successCount + props.job.failedCount + props.job.skippedCount
  if (!props.job.total) return 0
  return Math.min(Math.round((finished / props.job.total) * 100), 100)
})

// 落库的 params_json 是提交给千川的完整请求体，格式化后展示便于回溯
const prettyParams = (row) => {
  try {
    return JSON.stringify(JSON.parse(row.paramsJson || '{}'), null, 2)
  } catch (error) {
    return row.paramsJson || ''
  }
}
</script>

<style scoped>
.job__title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.job__actions {
  display: flex;
  gap: 8px;
}

.job__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  font-size: 12px;
  color: var(--qc-ink-3);
  margin-bottom: 10px;
}

.job__progress {
  margin-bottom: 14px;
}

.job__plan {
  display: flex;
  flex-direction: column;
  line-height: 1.4;
}

.job__arrow {
  margin: 0 5px;
  font-size: 11px;
  color: var(--qc-ink-3);
  vertical-align: middle;
}

.job__msg {
  font-size: 12px;
}

.job__duration {
  font-size: 11px;
}

.job__params-head {
  font-size: 11px;
  color: var(--qc-ink-3);
  margin-bottom: 6px;
  word-break: break-all;
}

.job__params {
  margin: 0;
  max-height: 320px;
  overflow: auto;
  font-size: 11.5px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
