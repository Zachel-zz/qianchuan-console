<script setup>
import { computed } from 'vue'
import { Refresh } from '@element-plus/icons-vue'

import { useDataRefresh } from '@/composables/useDataRefresh'

const props = defineProps({
  advertiserIds: { type: String, default: 'all' },
  startDate: { type: String, default: '' },
  endDate: { type: String, default: '' },
  domains: { type: Array, default: () => [] },
  label: { type: String, default: '刷新' },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['done'])

const {
  task,
  running,
  cancelling,
  resultVisible,
  isRunning,
  totalDays,
  doneDays,
  progressText,
  lastSyncText,
  statusText,
  statusTagType,
  start,
  cancel,
} = useDataRefresh({ domains: props.domains, onDone: () => emit('done') })

const rangeText = computed(() =>
  props.startDate && props.endDate ? `${props.startDate}~${props.endDate}` : '所选区间',
)
const domainText = computed(() => {
  const labels = { product: '商品', material: '素材', plan: '计划', account: '账户' }
  return (props.domains || []).map((item) => labels[item] || item).join(' / ') || '—'
})

const formatDiff = (value, digits = 2) => {
  const number = Number(value || 0)
  if (Math.abs(number) < 0.005) return digits ? '0.00' : '0'
  return `${number > 0 ? '+' : ''}${number.toFixed(digits)}`
}

const handleRefresh = () =>
  start({
    advertiserIds: props.advertiserIds,
    startDate: props.startDate,
    endDate: props.endDate,
  })
</script>

<template>
  <el-button
    :icon="Refresh"
    :loading="running"
    :disabled="disabled || isRunning"
    @click="handleRefresh"
  >
    {{ running ? `同步中 ${rangeText}` : label }}
  </el-button>

  <Teleport to="body">
    <div v-if="isRunning" class="refresh-progress">
      <div class="refresh-progress__head">
        <span class="refresh-progress__title">正在同步 {{ rangeText }}</span>
        <el-button
          v-if="!cancelling"
          size="small"
          type="danger"
          plain
          @click="cancel"
        >
          停止刷新
        </el-button>
        <el-button v-else size="small" loading>停止中…</el-button>
      </div>
      <div class="refresh-progress__desc">{{ progressText }}</div>
      <div class="refresh-progress__meta">
        数据域：{{ domainText }}；已完成 {{ doneDays }}/{{ totalDays }} 天
      </div>
    </div>

    <el-dialog v-model="resultVisible" title="刷新结果" width="860px">
      <template v-if="task">
        <p class="refresh-result__line">
          请求区间：{{ task.requestedRange?.startDate }} ~ {{ task.requestedRange?.endDate }}；
          实际回源 {{ totalDays }} 天（{{ (task.dates || []).join('、') }}）；数据域：{{ domainText }}
        </p>
        <p v-if="task.notice" class="refresh-result__notice">{{ task.notice }}</p>
        <p class="refresh-result__line">
          状态：{{ statusText(task.status) }}；成功
          {{ task.summary?.successAccounts || 0 }} 个账户，部分成功
          {{ task.summary?.partialAccounts || 0 }} 个，失败
          {{ task.summary?.failedAccounts || 0 }} 个；共拉取
          {{ task.summary?.rows || 0 }} 行；耗时 {{ task.durationSeconds ?? '—' }} 秒
        </p>
        <p class="refresh-result__line">
          最后同步时间（北京时间）：{{ lastSyncText || '—' }}
        </p>

        <template v-if="task.baselineDiff">
          <p class="refresh-result__notice">
            本次重刷与后台导出基准的差额（差额 = 接口 − 后台导出，正数表示接口比后台高）：
            <span v-if="!(task.baselineDiff.dates || []).length">无差额。</span>
            <span v-else>仅统计 11~50 天档；0~10 天以刷新后的接口值为准。</span>
          </p>
          <el-table
            v-if="(task.baselineDiff.dates || []).length"
            :data="task.baselineDiff.dates"
            size="small"
            max-height="220"
            style="margin-bottom: 10px"
          >
            <el-table-column prop="date" label="日期" width="110" />
            <el-table-column label="接口−后台 整体成交" width="170">
              <template #default="{ row }">{{ formatDiff(row.diff?.gmv) }}</template>
            </el-table-column>
            <el-table-column label="接口−后台 1h净成交" width="170">
              <template #default="{ row }">{{ formatDiff(row.diff?.settle_amount) }}</template>
            </el-table-column>
            <el-table-column label="接口−后台 净成交单" width="150">
              <template #default="{ row }">{{ formatDiff(row.diff?.settle_order_count, 0) }}</template>
            </el-table-column>
            <el-table-column label="接口−后台 综合成本" width="160">
              <template #default="{ row }">{{ formatDiff(row.diff?.cost) }}</template>
            </el-table-column>
          </el-table>
        </template>

        <el-table :data="task.accounts || []" size="small" max-height="240">
          <el-table-column prop="advertiserId" label="账户 ID" width="150" />
          <el-table-column prop="name" label="账户" min-width="150" />
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="statusTagType(row.status)" size="small">
                {{ statusText(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="rows" label="拉取行数" width="100" />
          <el-table-column label="失败原因" min-width="220">
            <template #default="{ row }">
              {{ (row.errors || []).join('；') || '—' }}
            </template>
          </el-table-column>
        </el-table>

        <el-collapse class="refresh-result__details">
          <el-collapse-item :title="`逐日 / 数据域明细（${(task.details || []).length} 条）`">
            <el-table :data="task.details || []" size="small" max-height="260">
              <el-table-column prop="statDate" label="日期" width="110" />
              <el-table-column prop="scopeLabel" label="数据域" width="140" />
              <el-table-column prop="advertiserId" label="账户 ID" width="150" />
              <el-table-column label="状态" width="90">
                <template #default="{ row }">
                  <el-tag :type="statusTagType(row.status)" size="small">
                    {{ statusText(row.status) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="rows" label="行数" width="80" />
              <el-table-column label="原因" min-width="200">
                <template #default="{ row }">
                  {{ (row.errors || []).join('；') || '—' }}
                </template>
              </el-table-column>
            </el-table>
          </el-collapse-item>
        </el-collapse>
      </template>
    </el-dialog>
  </Teleport>
</template>

<style scoped>
.refresh-progress {
  position: fixed;
  top: 72px;
  right: 24px;
  z-index: 3000;
  width: 360px;
  padding: 12px 14px;
  background: #fff;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.12);
}

.refresh-progress__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.refresh-progress__title {
  font-weight: 600;
  color: #303133;
}

.refresh-progress__desc {
  margin-top: 8px;
  font-size: 13px;
  color: #606266;
  line-height: 1.5;
}

.refresh-progress__meta {
  margin-top: 4px;
  font-size: 12px;
  color: #909399;
}

.refresh-result__line {
  margin: 0 0 8px;
  font-size: 13px;
  color: #606266;
  line-height: 1.6;
}

.refresh-result__notice {
  margin: 0 0 8px;
  padding: 6px 10px;
  font-size: 12px;
  color: #b88230;
  background: #fdf6ec;
  border-radius: 4px;
}

.refresh-result__details {
  margin-top: 10px;
}
</style>
