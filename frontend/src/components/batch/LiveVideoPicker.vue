<template>
  <el-dialog
    :model-value="modelValue"
    title="添加视频"
    width="900px"
    append-to-body
    class="lv-picker"
    @update:model-value="emit('update:modelValue', $event)"
    @open="onOpen"
  >
    <div class="lv-picker__filters">
      <!-- 与「直播视频素材」表同一套维度：默认今日，放在搜索框前 -->
      <DateRangePicker
        :period="metricPeriod"
        :model-value="customRange"
        :presets="MATERIAL_PERIOD_PRESETS"
        :extra-presets="LIVE_PERIOD_EXTRAS"
        @change="onPeriodChange"
      />
      <el-input
        v-model="keyword"
        placeholder="输入视频名称/ID后回车搜索"
        clearable
        class="lv-picker__search"
        @keyup.enter="search"
      >
        <template #append>
          <el-button @click="search">搜索</el-button>
        </template>
      </el-input>
      <el-select
        v-model="tagId"
        placeholder="标签：请选择"
        clearable
        class="lv-picker__tag"
        @change="search"
      >
        <el-option v-for="tag in tagOptions" :key="tag.id" :label="tag.name" :value="String(tag.id)" />
      </el-select>
    </div>

    <div class="lv-picker__notice">
      与「直播视频素材」面板同一份全量可追投库：自提素材、全域在投、审核通过（审核未通过已排除）
    </div>

    <div v-loading="loading">
      <div class="lv-picker__total">共{{ total }}个视频</div>
      <el-table :data="rows" size="small" row-key="materialId" max-height="420">
        <el-table-column width="46">
          <template #default="{ row }">
            <el-checkbox :model-value="isPicked(row)" @change="togglePick(row)" />
          </template>
        </el-table-column>
        <el-table-column label="素材" min-width="240">
          <template #default="{ row }">
            <div class="lv-row">
              <MaterialCover
                v-if="!row.coverUrl"
                :advertiser-id="advertiserId"
                :material-id="row.materialId"
                :size="38"
                :radius="5"
              />
              <img v-else :src="row.coverUrl" class="lv-row__cover" alt="" />
              <div class="lv-row__text">
                <div class="lv-row__title">{{ row.title || '未命名素材' }}</div>
                <div class="lv-row__id">{{ row.materialId }}</div>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="素材追投" width="92">
          <template #default="{ row }">
            <span class="lv-state" :class="`lv-state--${stateOf(row).tone}`">
              {{ stateOf(row).label }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="消耗" width="96" align="right">
          <template #default="{ row }">
            <span class="num">¥{{ moneyOf(row).cost }}</span>
          </template>
        </el-table-column>
        <el-table-column label="1h 净成交" width="104" align="right">
          <template #default="{ row }">
            <span class="num">¥{{ moneyOf(row).settle }}</span>
          </template>
        </el-table-column>
        <el-table-column label="净 ROI" width="84" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyOf(row).roi }}</span>
          </template>
        </el-table-column>
        <el-table-column label="标签" width="140" align="center">
          <template #default="{ row }">
            <span v-if="row.tags?.length" class="lv-tags">
              <span v-for="tag in row.tags" :key="tag.id" class="lv-tag">{{ tag.name }}</span>
            </span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
      </el-table>

      <div class="lv-picker__footer">
        <span class="muted">已选 {{ picked.length }} / {{ max }}</span>
        <el-pagination
          v-model:current-page="page"
          :page-size="PAGE_SIZE"
          :total="total"
          layout="total, prev, pager, next"
          background
          @current-change="loadRows"
        />
      </div>
    </div>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" @click="confirm">确定</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { fetchControlTasks, fetchLiveLibrary, fetchMaterialTags } from '@/api/modules/batch'
import { fetchMaterialRank } from '@/api/modules/ops'
import MaterialCover from '@/components/common/MaterialCover.vue'
import DateRangePicker from '@/components/common/DateRangePicker.vue'
import { DEFAULT_MATERIAL_PERIOD, MATERIAL_PERIOD_PRESETS } from '@/constants/materialPeriod'
import { formatMoney, formatRoi } from '@/utils/format'

const PAGE_SIZE = 10

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  advertiserId: { type: String, required: true },
  // 用于回读「素材追投」状态；不传则该项显示未追投
  planId: { type: String, default: '' },
  // 当前已选素材，打开时回显并参与勾选
  selected: { type: Array, default: () => [] },
  max: { type: Number, default: 20 },
})
const emit = defineEmits(['update:modelValue', 'confirm'])

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const page = ref(1)
const keyword = ref('')
const tagId = ref('')
const picked = ref([])
const tagOptions = ref([])
// 与外围「直播视频素材」表同口径：同一套维度下拉（本场 / 今日 / 近三天），默认今日
const metricPeriod = ref(DEFAULT_MATERIAL_PERIOD)
const customRange = ref([])
const LIVE_PERIOD_EXTRAS = [{ value: 'session', label: '本场', displayText: '本场（开播至今）' }]
// 共享日期控件统一下发口径；custom 的起止落到 customRange
const onPeriodChange = ({ period, startDate, endDate }) => {
  if (period === 'custom') customRange.value = [startDate, endDate]
  metricPeriod.value = period
}
// 与外围「直播视频素材」表同口径：本场报表指标 + 调控任务状态
const metrics = ref({})
const taskIndex = ref({})
const pausedTaskIds = ref(new Set())
const removedMaterialIds = ref(new Set())

const toItem = (row) => ({
  materialId: String(row.materialId),
  title: row.title || '',
  coverUrl: row.coverUrl || '',
})

const isPicked = (row) =>
  picked.value.some((item) => String(item.materialId) === String(row.materialId))

const togglePick = (row) => {
  const id = String(row.materialId)
  if (isPicked(row)) {
    picked.value = picked.value.filter((item) => item.materialId !== id)
    return
  }
  if (picked.value.length >= props.max) {
    return ElMessage.warning(`单次最多 ${props.max} 个素材`)
  }
  const full = rows.value.find((item) => String(item.materialId) === id) || row
  picked.value = [...picked.value, toItem(full)]
}

const loadMetrics = async () => {
  metrics.value = {}
  if (!props.advertiserId) return
  if (metricPeriod.value === 'custom' && customRange.value?.length !== 2) return
  try {
    const data = await fetchMaterialRank({
      advertiserId: props.advertiserId,
      scope: 'session',
      period: metricPeriod.value,
      startDate: metricPeriod.value === 'custom' ? customRange.value[0] : '',
      endDate: metricPeriod.value === 'custom' ? customRange.value[1] : '',
      sort: 'cost',
      limit: 2000,
      sources: 'live_video,live_screen',
    })
    const map = {}
    for (const item of data?.rows || []) map[String(item.materialId)] = item
    metrics.value = map
  } catch (error) {
    metrics.value = {}
  }
}

const loadTaskStates = async () => {
  taskIndex.value = {}
  pausedTaskIds.value = new Set()
  removedMaterialIds.value = new Set()
  if (!props.advertiserId || !props.planId) return
  try {
    const data = await fetchControlTasks(
      {
        advertiserId: props.advertiserId,
        planId: props.planId,
        marketingGoal: 'LIVE_PROM_GOODS',
      },
      { silent: true },
    )
    const map = {}
    for (const task of data?.items || []) {
      for (const id of task.materialIds || []) {
        ;(map[String(id)] ||= []).push(task)
      }
    }
    Object.values(map).forEach((list) =>
      list.sort((a, b) => String(b.createTime || '').localeCompare(String(a.createTime || ''))),
    )
    taskIndex.value = map
    pausedTaskIds.value = new Set((data?.pausedTaskIds || []).map(String))
    removedMaterialIds.value = new Set((data?.removedMaterialIds || []).map(String))
  } catch (error) {
    taskIndex.value = {}
  }
}

// 状态优先级与外围素材表一致：调控中 > 已暂停 > 已结束；曾进过任务 → 调控结束
const stateOf = (row) => {
  const tasks = taskIndex.value[String(row.materialId)] || []
  if (!tasks.length) {
    return removedMaterialIds.value.has(String(row.materialId))
      ? { label: '调控结束', tone: 'off' }
      : { label: '未追投', tone: 'none' }
  }
  if (tasks.some((task) => task.status === 'PROCESSING')) return { label: '调控中', tone: 'on' }
  if (
    tasks.some(
      (task) => task.status === 'DISABLE' && pausedTaskIds.value.has(String(task.taskId)),
    )
  ) {
    return { label: '已暂停', tone: 'paused' }
  }
  return { label: '已结束', tone: 'off' }
}

const metricText = (value) => formatMoney(Number(value) || 0, 2)

// 与外围素材表完全同口径：只用所选维度的报表值，缺失按 0，避免两处数字不一致
const moneyOf = (row) => {
  const metric = metrics.value[String(row.materialId)] || {}
  return {
    cost: metricText(metric.cost ?? 0),
    settle: metricText(metric.settleAmount),
    roi: typeof metric.roi === 'number' ? formatRoi(metric.roi) : '—',
  }
}

const loadRows = async () => {
  loading.value = true
  try {
    const data = await fetchLiveLibrary({
      advertiserId: props.advertiserId,
      keyword: keyword.value.trim(),
      tagId: tagId.value || '',
      page: page.value,
      pageSize: PAGE_SIZE,
    })
    rows.value = data.items || []
    total.value = data.total || 0
    if (data.domainError) ElMessage.warning(`素材域校验失败：${data.domainError}`)
  } catch (error) {
    rows.value = []
    total.value = 0
    ElMessage.error(`候选素材加载失败：${error?.message || '未知错误'}`)
  } finally {
    loading.value = false
  }
}

const loadTagOptions = async () => {
  try {
    const data = await fetchMaterialTags({ advertiserId: props.advertiserId })
    tagOptions.value = data.items || []
  } catch (error) {
    tagOptions.value = []
  }
}

const search = () => {
  page.value = 1
  loadRows()
}

// 维度切换只重算指标列，候选素材与追投状态不变；custom 起止与口径同时变化只请求一次
watch([metricPeriod, customRange], () => {
  if (props.modelValue) loadMetrics()
})
const onOpen = async () => {
  picked.value = (props.selected || []).map((item) => ({ ...item }))
  page.value = 1
  if (!tagOptions.value.length) await loadTagOptions()
  await Promise.all([loadRows(), loadMetrics(), loadTaskStates()])
}

const confirm = () => {
  emit('confirm', picked.value.slice(0, props.max))
  emit('update:modelValue', false)
}
</script>

<style scoped>
.lv-picker__filters {
  display: flex;
  gap: 10px;
  margin-bottom: 10px;
}

/* 搜索框与标签筛选同一行、等宽 */
.lv-picker__search,
.lv-picker__tag {
  flex: 1 1 0;
  width: auto;
  min-width: 0;
}

.lv-picker__notice {
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.lv-picker__total {
  padding: 8px 10px;
  background: #f7f8fa;
  font-size: 12px;
  color: var(--qc-ink-2);
  border-radius: 6px 6px 0 0;
}

.lv-row {
  display: flex;
  gap: 10px;
  padding: 4px 0;
}

.lv-row__cover {
  width: 38px;
  height: 38px;
  object-fit: cover;
  border-radius: 5px;
  flex: none;
}

.lv-row__text {
  min-width: 0;
}

.lv-row__title {
  font-size: 12.5px;
  color: var(--qc-ink-1);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.lv-row__id {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.lv-state {
  font-size: 12px;
}

.lv-state--on {
  color: var(--qc-success);
}

.lv-state--paused {
  color: var(--qc-warning);
}

.lv-state--off,
.lv-state--none {
  color: var(--qc-ink-3);
}

.lv-tags {
  display: inline-flex;
  gap: 4px;
  flex-wrap: wrap;
}

.lv-tag {
  padding: 0 5px;
  font-size: 10px;
  line-height: 16px;
  border-radius: 3px;
  background: #f1f2f5;
  color: var(--qc-ink-2);
}

.lv-picker__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
}
</style>
