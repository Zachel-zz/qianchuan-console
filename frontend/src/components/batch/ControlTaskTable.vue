<template>
  <div class="control-tasks">
    <div class="control-tasks__head">
      <span class="muted">
        近 7 天调控任务
        <b>{{ total }}</b> 条
        <template v-if="activeCount">· 追投中 <b class="is-active">{{ activeCount }}</b> 条</template>
      </span>
      <el-button link type="primary" :loading="loading" @click="load">刷新</el-button>
    </div>

    <el-alert
      v-if="disabledReason"
      type="info"
      :closable="false"
      show-icon
      :title="disabledReason"
    />

    <el-table v-else :data="items" v-loading="loading" size="small" max-height="260">
      <el-table-column label="任务" min-width="200">
        <template #default="{ row }">
          <div class="control-tasks__name">
            <span>{{ row.name || '—' }}</span>
            <span class="mono muted">{{ row.taskId }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="类型" width="86">
        <template #default="{ row }">
          <span class="tag-soft">{{ row.sceneLabel }}</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="128">
        <template #default="{ row }">
          <StatusLight :tone="toneOf(row.statusType)" :label="row.statusLabel || row.status" />
        </template>
      </el-table-column>
      <el-table-column label="关联素材" min-width="150">
        <template #default="{ row }">
          <el-tooltip
            v-if="row.materialIds?.length"
            :content="row.materialIds.join('、')"
            placement="top"
          >
            <span class="mono control-tasks__materials">
              {{ row.materialIds.slice(0, 2).join('、') }}
              <span v-if="row.materialCount > 2"> +{{ row.materialCount - 2 }}</span>
            </span>
          </el-tooltip>
          <span v-else class="muted">计划级（无素材）</span>
        </template>
      </el-table-column>
      <el-table-column label="预算" width="90" align="right">
        <template #default="{ row }">
          <span class="num">{{ formatMoneyOrDash(row.budget) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="时长" width="80" align="right">
        <template #default="{ row }">
          <span class="num">{{ row.durationHours ? `${row.durationHours} 小时` : '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="创建时间" width="150">
        <template #default="{ row }">
          <span class="mono muted">{{ row.createTime || '—' }}</span>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'

import { fetchControlTasks } from '@/api/modules/batch'
import StatusLight from '@/components/common/StatusLight.vue'
import { formatMoneyOrDash } from '@/utils/format'

// 状态灯沿用后端语义 type，口径与批量表、直播卡一致
const TONE_BY_TYPE = { success: 'ok', warning: 'warn', danger: 'crit', info: 'off' }
const toneOf = (type) => TONE_BY_TYPE[type] || 'off'

const props = defineProps({
  advertiserId: { type: String, required: true },
  planId: { type: String, default: '' },
  // LIVE_PROM_GOODS / VIDEO_PROM_GOODS
  marketingGoal: { type: String, default: 'LIVE_PROM_GOODS' },
  // MATERIAL_ADD_BUDGET / SMART_BOOST，留空查两类
  scene: { type: String, default: '' },
})
const emit = defineEmits(['loaded'])

const items = ref([])
const total = ref(0)
const activeCount = ref(0)
const loading = ref(false)
const disabledReason = ref('')

const load = async () => {
  if (!props.advertiserId || !props.planId) {
    items.value = []
    total.value = 0
    activeCount.value = 0
    disabledReason.value = ''
    emit('loaded', { items: [], activeCount: 0 })
    return
  }
  loading.value = true
  try {
    const data = await fetchControlTasks({
      advertiserId: props.advertiserId,
      planId: props.planId,
      marketingGoal: props.marketingGoal,
      scene: props.scene,
    })
    if (data.enabled === false) {
      disabledReason.value = data.reason || '当前数据源不支持调控任务'
      items.value = []
      total.value = 0
      activeCount.value = 0
      emit('loaded', { items: [], activeCount: 0 })
      return
    }
    disabledReason.value = ''
    items.value = data.items || []
    total.value = data.total || 0
    activeCount.value = data.activeCount || 0
    emit('loaded', { items: items.value, activeCount: activeCount.value })
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.advertiserId, props.planId, props.marketingGoal, props.scene],
  load,
  { immediate: true },
)

defineExpose({ reload: load, items, activeCount })
</script>

<style scoped>
.control-tasks__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: 12px;
}

.control-tasks__head b {
  color: var(--qc-primary);
}

.control-tasks__head b.is-active {
  color: var(--qc-success);
}

.control-tasks__name {
  display: flex;
  flex-direction: column;
  gap: 1px;
  line-height: 1.4;
}

.control-tasks__materials {
  font-size: 11.5px;
}
</style>
