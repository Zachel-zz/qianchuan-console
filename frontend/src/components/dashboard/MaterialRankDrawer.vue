<template>
  <el-drawer
    :model-value="modelValue"
    :title="account ? `${account.name} · 素材盯盘` : '素材盯盘'"
    size="82%"
    @update:model-value="emit('update:modelValue', $event)"
    @open="handleOpen"
    @close="stopTimer"
  >
    <div v-if="account" class="rank">
      <div class="rank__bar">
        <div class="rank__head">
          <span class="rank__time">
            数据截至
            <b class="mono">{{ payload?.dataAsOf || '—' }}</b>
            <template v-if="scope === 'session'">
              · 本场直播 <b class="mono">{{ payload?.hourLabel || '—' }}</b>
              （推定 {{ payload?.sessionHours || 0 }} 个消耗小时）
            </template>
            <template v-else>· 当前小时桶（未结算）</template>
          </span>
          <span class="muted rank__hour">
            共 <b class="num">{{ payload?.totalMaterials ?? 0 }}</b> 个素材
            <template v-if="payload?.unknownMaterials">
              · 未知素材 <b class="num">{{ payload.unknownMaterials }}</b>
            </template>
          </span>
          <span class="muted rank__note">每 5 分钟自动刷新</span>
        </div>
        <div class="rank__actions">
          <el-radio-group v-model="scope" size="small" @change="handleScopeChange">
            <el-radio-button value="session">本场直播（推定）</el-radio-button>
            <el-radio-button value="current">当前小时</el-radio-button>
          </el-radio-group>
          <el-radio-group v-model="sort" size="small" @change="handleSortChange">
            <el-radio-button value="cost">按综合成本</el-radio-button>
            <el-radio-button value="roi">按{{ NET_SETTLE_ROI_LABEL }}</el-radio-button>
            <el-radio-button value="settle">按净成交金额</el-radio-button>
          </el-radio-group>
          <el-button size="small" :loading="loading" @click="load">刷新</el-button>
        </div>
      </div>

      <el-alert
        v-if="!payload?.enabled && payload?.reason"
        :title="payload.reason"
        type="info"
        :closable="false"
        show-icon
      />
      <el-alert
        v-else-if="errorMsg"
        :title="errorMsg"
        type="error"
        :closable="false"
        show-icon
      />
      <el-alert
        v-if="scope === 'session' && payload?.sessionNote"
        :title="payload.sessionNote"
        type="warning"
        :closable="false"
        show-icon
      />

      <el-table
        v-loading="loading"
        :data="rows"
        size="small"
        :max-height="560"
        :row-class-name="rowClassName"
        :empty-text="scope === 'session' ? '本场直播暂无可聚合的素材消耗' : '当前小时桶还没有素材数据'"
      >
        <el-table-column label="素材" min-width="290">
          <template #default="{ row }">
            <div class="material">
              <RoomAvatar
                v-if="row.materialId === 'LIVE_SCREEN'"
                :src="account.deliveryAnchorAvatar"
                :name="account.deliveryAnchorName || account.name"
              />
              <MaterialCover
                v-else
                :advertiser-id="account.advertiserId"
                :material-id="String(row.materialId)"
                :size="48"
              />
              <div class="material__info">
                <span
                  class="material__name"
                  :class="{ 'material__name--unknown': row.unknownMaterial }"
                  :title="row.unknownMaterial ? '平台返回 material_id 为 -，无法归属到具体素材' : row.displayName"
                >
                  {{ row.displayName || row.materialId }}
                </span>
                <span class="material__meta mono">
                  <el-tag v-if="row.kindLabel" size="small" effect="plain" round class="material__kind">
                    {{ row.kindLabel }}
                  </el-tag>
                  {{ row.materialId }}
                  <template v-if="row.duration"> · {{ row.duration }}s</template>
                </span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="投放状态" width="96">
          <template #default="{ row }">
            <el-tag
              v-if="row.statusLabel"
              :type="row.materialStatus === 'DELIVERY_OK' ? 'success' : 'info'"
              size="small"
              effect="light"
              round
            >
              {{ row.statusLabel }}
            </el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="追投状态" width="104">
          <template #default="{ row }">
            <el-tooltip :content="boostTip(row)" placement="top">
              <el-tag :type="boostTagType(row.boostState)" size="small" effect="light" round>
                {{ boostLabel(row.boostState) }}
              </el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="综合成本" width="104" align="right">
          <template #default="{ row }">
            <span class="num">¥{{ formatMoney(row.cost) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="整体成交" width="112" align="right">
          <template #default="{ row }">
            <span class="num">¥{{ formatMoney(row.gmv) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="1 小时净成交" width="126" align="right">
          <template #default="{ row }">
            <span class="num">¥{{ formatMoney(row.settleAmount) }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="NET_SETTLE_ROI_LABEL" width="124" align="right">
          <template #default="{ row }">
            <span class="num" :class="{ muted: !row.roi }">{{ formatRoi(row.roi) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="净成交单" width="92" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.settleOrderCount }}</span>
          </template>
        </el-table-column>
        <el-table-column label="整体成交单" width="100" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.payOrderCount }}</span>
          </template>
        </el-table-column>
        <el-table-column label="1h 退款率" width="100" align="right">
          <template #default="{ row }">
            <el-tooltip
              :content="`1h 口径：1h 退款额 ¥${formatMoney(row.refundAmount)} ÷ 整体成交金额 ¥${formatMoney(row.gmv)}（自算，非官方退款率字段）· 1h 退款 ${row.refundOrderCount || 0} 单`"
              placement="top"
            >
              <span class="num" :class="{ muted: !row.refundRate }">{{ formatPercentValue(row.refundRate) }}</span>
            </el-tooltip>
          </template>
        </el-table-column>
      </el-table>

      <p class="rank__tip">
        净成交为「1 小时净成交」口径；1h 退款率 = 1h 退款额 ÷ 整体成交金额（自算，官方退款率字段恒为 0）。
        追投状态来自计划调控任务（近 7 天 + 全部调控中），按素材 id 匹配：调控中 / 未追投 / 调控结束；
        商品图片素材不可追投，未纳入本表。素材名/封面来自千川素材接口，取不到的显示素材 ID。
      </p>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, onUnmounted, ref } from 'vue'

import { fetchMaterialMeta, fetchMaterialRank } from '@/api/modules/ops'
import { fetchControlTasks } from '@/api/modules/batch'
import MaterialCover from '@/components/common/MaterialCover.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatPercentValue, formatRoi } from '@/utils/format'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  account: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const REFRESH_MS = 5 * 60 * 1000
const SESSION_ACTIVE = 'active'
const SESSION_ENDED = 'ended'
const SESSION_NONE = 'none'

const scope = ref('session')
const sort = ref('cost')
const loading = ref(false)
const errorMsg = ref('')
const payload = ref(null)
const metaMap = ref({})
const tasks = ref([])
const taskLoaded = ref(false)
const taskError = ref('')
let refreshTimer = null

// 任务投放结束时间 = 创建时间 + 时长；接口时间与本机同为本地时间
const ENDED_STATUS = ['FROZEN', 'OFFLINE_TIME', 'FINISHED', 'END']
const taskEndTime = (task) => {
  if (!task.createTime || !task.durationHours) return null
  const start = new Date(String(task.createTime).replace(' ', 'T')).getTime()
  if (Number.isNaN(start)) return null
  return start + Number(task.durationHours) * 3600 * 1000
}

const isTaskEnded = (task) => {
  if (ENDED_STATUS.includes(task.status)) return true
  const end = taskEndTime(task)
  return end !== null && end <= Date.now()
}

// 复用批量页「追投中」口径：active=true 即调控中；否则看是否已过投放结束时间
const taskStateMap = computed(() => {
  const map = {}
  tasks.value.forEach((task) => {
    const ended = isTaskEnded(task)
    ;(task.materialIds || []).forEach((id) => {
      const key = String(id)
      if (task.active) {
        map[key] = SESSION_ACTIVE
      } else if (ended) {
        if (map[key] !== SESSION_ACTIVE) map[key] = SESSION_ENDED
      } else if (!map[key]) {
        map[key] = SESSION_NONE
      }
    })
  })
  return map
})

const rows = computed(() =>
  (payload.value?.rows || []).map((row) => {
    const meta = metaMap.value[row.materialId] || {}
    const isScreen = row.materialId === 'LIVE_SCREEN'
    return {
      ...row,
      displayName: row.unknownMaterial ? '未知素材' : row.name || meta.title || '',
      coverUrl: meta.coverUrl || '',
      duration: meta.duration || null,
      materialStatus: meta.materialStatus || '',
      statusLabel: meta.materialStatusLabel || '',
      boostState: isScreen ? 'screen' : taskStateMap.value[row.materialId] || SESSION_NONE,
    }
  }),
)

const boostLabel = (state) => {
  if (state === SESSION_ACTIVE) return '调控中'
  if (state === SESSION_ENDED) return '调控结束'
  if (state === 'screen') return '—'
  return '未追投'
}

const boostTagType = (state) => {
  if (state === SESSION_ACTIVE) return 'success'
  if (state === SESSION_ENDED) return 'warning'
  return 'info'
}

const boostTip = (row) => {
  if (row.boostState === 'screen') return '直播间画面不按素材 id 关联追投任务'
  if (!props.account?.deliveryPlanId) return '未取到直播计划 id，无法匹配调控任务，按未追投展示'
  if (taskError.value) return `调控任务拉取失败（${taskError.value}），按未追投展示`
  if (!taskLoaded.value) return '调控任务加载中'
  if (row.boostState === SESSION_ACTIVE) return '该素材存在调控中的追投任务'
  if (row.boostState === SESSION_ENDED) return '该素材的追投任务已过投放结束时间'
  return '近 7 天该素材没有调控任务，可按需追加或控制消耗'
}

const rowClassName = ({ row }) => (row.unknownMaterial ? 'row--unknown' : '')

const load = async () => {
  if (!props.account?.advertiserId) return
  loading.value = true
  errorMsg.value = ''
  try {
    const data = await fetchMaterialRank({
      advertiserId: props.account.advertiserId,
      sort: sort.value,
      limit: 50,
      scope: scope.value,
    })
    payload.value = data
    if (data?.error) errorMsg.value = data.error
  } catch (error) {
    errorMsg.value = error?.message || '素材数据拉取失败'
  } finally {
    loading.value = false
  }
}

const loadMeta = async () => {
  const ids = (payload.value?.rows || [])
    .map((row) => row.materialId)
    .filter((id) => id && id !== '-' && id !== 'LIVE_SCREEN')
  if (!ids.length) return
  try {
    const data = await fetchMaterialMeta({
      advertiserId: props.account.advertiserId,
      materialIds: ids.join(','),
    })
    metaMap.value = data?.items || {}
  } catch (error) {
    // 元数据失败不影响榜单主体，封面与投放状态留空
    metaMap.value = {}
  }
}

// 追投状态复用 /batch/control-tasks + BoostDialog 的 active 判断，不另起一套
const loadTasks = async () => {
  tasks.value = []
  taskLoaded.value = false
  taskError.value = ''
  const planId = props.account?.deliveryPlanId
  if (!props.account?.advertiserId || !planId) return
  try {
    const data = await fetchControlTasks({
      advertiserId: props.account.advertiserId,
      planId,
      marketingGoal: 'LIVE_PROM_GOODS',
    })
    tasks.value = data?.items || []
    taskLoaded.value = true
  } catch (error) {
    taskError.value = error?.message || '调控任务拉取失败'
  }
}

const handleSortChange = () => {
  load()
}

const handleScopeChange = () => {
  payload.value = null
  load().then(loadMeta)
}

const handleOpen = async () => {
  metaMap.value = {}
  payload.value = null
  tasks.value = []
  stopTimer()
  await Promise.all([load(), loadTasks()])
  loadMeta()
  refreshTimer = setInterval(load, REFRESH_MS)
}

const stopTimer = () => {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
}

onUnmounted(stopTimer)
</script>

<style scoped>
.rank {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rank__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.rank__head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.rank__time {
  font-weight: 600;
}

.rank__hour,
.rank__note {
  font-size: 12px;
}

.rank__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.material {
  display: flex;
  align-items: center;
  gap: 10px;
}

.material__cover {
  width: 48px;
  height: 48px;
  border-radius: 6px;
  flex: none;
  overflow: hidden;
  background: #f4f5f7;
}

.material__cover--empty {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  color: var(--qc-ink-3);
}

.material__info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.material__name {
  font-size: 13px;
  line-height: 1.3;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.material__name--unknown {
  color: var(--qc-ink-3);
  font-style: italic;
}

.material__meta {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.material__kind {
  margin-right: 4px;
  padding: 0 6px;
  height: 18px;
  font-size: 10px;
  vertical-align: middle;
}

.rank__tip {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

:deep(.row--unknown) {
  opacity: 0.6;
  background: #fbfbfc;
}
</style>
