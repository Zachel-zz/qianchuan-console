<template>
  <div class="lsb">
    <!-- 直播画面 -->
    <section v-if="slice === 'all' || slice === 'screen'" class="lsb__block">
      <div class="lsb__head">
        <div class="lsb__title">
          <RoomAvatar :src="roomAvatar" :name="roomAnchorName || '直播间画面'" />
          <div>
            <div class="lsb__name">直播间画面</div>
            <div class="muted lsb__sub">
              {{ roomAnchorName || '未取到主播名' }} · {{ periodHint }}
            </div>
            <div class="muted lsb__sub">
              画面素材 ID：<span class="mono">{{ roomMaterialId || '未取到' }}</span>
            </div>
          </div>
        </div>
        <el-button
          type="primary"
          size="small"
          :disabled="!roomMaterialId || !sessionLive"
          @click="$emit('boost-screen')"
        >
          追投画面
        </el-button>
      </div>
      <div v-if="screenRow" class="lsb__metrics">
        <div class="lsb__metric"><span class="muted">消耗</span><b>¥{{ money(screenRow.cost) }}</b></div>
        <div class="lsb__metric"><span class="muted">1h 净成交</span><b>¥{{ money(screenRow.settleAmount) }}</b></div>
        <div class="lsb__metric"><span class="muted">净 ROI</span><b>{{ roi(screenRow.roi) }}</b></div>
        <div class="lsb__metric"><span class="muted">1h 成交</span><b>¥{{ money(screenRow.gmv) }}</b></div>
        <div class="lsb__metric"><span class="muted">展示</span><b>{{ count(screenRow.showCount) }}</b></div>
        <div class="lsb__metric"><span class="muted">点击</span><b>{{ count(screenRow.clickCount) }}</b></div>
      </div>
      <div v-else class="muted lsb__empty">所选维度暂无画面消耗数据</div>
      <div v-if="!sessionLive" class="muted lsb__hint">账户当前未在投放中，已跳过本场数据拉取。</div>
    </section>

    <!-- 素材 -->
    <section v-if="slice === 'all' || slice === 'videos'" class="lsb__block">
      <div class="lsb__head">
        <div class="lsb__title">
          <div>
            <div class="lsb__name">直播视频素材</div>
            <div class="muted lsb__sub">
              全量可追投素材 · 共 {{ libraryTotal }} 条
              <template v-if="auditExcluded">
                · 已排除审核未通过 {{ auditExcluded }} 条
              </template>
              · 标签为本地标签库（与千川后台标签互不同步）
            </div>
          </div>
        </div>
        <div class="lsb__filters">
          <!-- 指标维度：默认今日，切换后消耗 / 1h 净成交 / 净 ROI 全部重算 -->
          <DateRangePicker
            :period="metricPeriod"
            :model-value="customRange"
            :presets="MATERIAL_PERIOD_PRESETS"
            :extra-presets="LIVE_PERIOD_EXTRAS"
            @change="onPeriodChange"
          />
          <el-input
            v-model="keyword"
            size="small"
            clearable
            placeholder="素材 ID / 名称，回车搜索"
            class="lsb__search"
            @keyup.enter="applySearch"
            @clear="applySearch"
          />
          <el-button size="small" @click="applySearch">搜索</el-button>
          <el-select
            v-model="tagFilter"
            size="small"
            multiple
            collapse-tags
            collapse-tags-tooltip
            clearable
            placeholder="标签（可多选）"
            class="lsb__tag"
          >
            <el-option v-for="tag in tagList" :key="tag.id" :label="tag.name" :value="tag.id" />
          </el-select>
          <el-button size="small" @click="openTagManager">标签管理</el-button>
          <!-- 手动刷新：追投状态强制回源，绕过 60 秒快照缓存 -->
          <el-button
            size="small"
            :loading="libraryLoading || taskLoading"
            title="强制刷新素材与追投状态（跳过缓存）"
            @click="refreshAll"
          >
            刷新
          </el-button>
        </div>
      </div>

      <div v-if="selectedRows.length" class="lsb__bulk">
        <span class="lsb__bulk-count">已选 <b>{{ selectedRows.length }}</b> 个视频</span>
        <el-button type="primary" size="small" :disabled="!sessionLive" @click="boostSelected">
          追投
        </el-button>
        <el-button size="small" @click="openBatchTagEditor">添加标签</el-button>
        <el-button link size="small" @click="clearSelection">清空</el-button>
      </div>

      <el-table
        ref="tableRef"
        v-loading="libraryLoading"
        :data="displayRows"
        row-key="materialId"
        size="small"
        @selection-change="onSelectionChange"
        @sort-change="handleSortChange"
      >
        <el-table-column
          type="selection"
          width="38"
          reserve-selection
          :selectable="isRowSelectable"
        />
        <el-table-column label="素材" min-width="260">
          <template #default="{ row }">
            <div class="lsb__material">
              <MaterialCover
                :advertiser-id="advertiserId"
                :material-id="String(row.materialId)"
                :size="40"
                :radius="4"
              />
              <div class="lsb__material-text">
                <el-tooltip
                  :content="row.title || '未命名素材'"
                  placement="top-start"
                  :show-after="200"
                >
                  <span class="lsb__material-name">{{ row.title || '未命名素材' }}</span>
                </el-tooltip>
                <span class="mono muted lsb__material-id">{{ row.materialId }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column
          prop="createTime"
          label="创建时间"
          width="160"
          sortable="custom"
          :sort-orders="SORT_ORDERS"
        >
          <template #default="{ row }">
            <span class="muted">{{ row.createTime || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="素材追投" width="124">
          <template #default="{ row }">
            <div v-if="boostStateOf(row) === 'PROCESSING'" class="lsb__boost">
              <span class="lsb__boost-on"><i class="led" />调控中</span>
              <el-button
                link
                type="primary"
                size="small"
                class="lsb__boost-link"
                @click.stop="locateTask(row)"
              >
                查看详情
              </el-button>
            </div>
            <span v-else-if="boostStateOf(row) === 'PAUSED'" class="lsb__boost-paused">
              <i class="led led--warning" />已暂停
            </span>
            <span v-else-if="boostStateOf(row) === 'ENDED'" class="lsb__boost-off">
              <i class="led led--off" />已结束
            </span>
            <span v-else-if="boostStateOf(row) === 'REMOVED'" class="lsb__boost-off">
              <i class="led led--off" />调控结束
            </span>
            <span v-else class="lsb__boost-off"><i class="led led--off" />未追投</span>
          </template>
        </el-table-column>
        <el-table-column
          prop="cost"
          label="消耗"
          width="96"
          align="right"
          sortable="custom"
          :sort-orders="SORT_ORDERS"
        >
          <template #default="{ row }">¥{{ money(metricOf(row).cost) }}</template>
        </el-table-column>
        <el-table-column
          prop="settle"
          label="1h 净成交"
          width="104"
          align="right"
          sortable="custom"
          :sort-orders="SORT_ORDERS"
        >
          <template #default="{ row }">¥{{ money(metricOf(row).settleAmount) }}</template>
        </el-table-column>
        <el-table-column
          prop="roi"
          label="净 ROI"
          width="84"
          align="right"
          sortable="custom"
          :sort-orders="SORT_ORDERS"
        >
          <template #default="{ row }">{{ roi(metricOf(row).roi) }}</template>
        </el-table-column>
        <el-table-column label="标签" width="210">
          <template #default="{ row }">
            <div class="lsb__tags">
              <el-tooltip
                :content="tagNamesOf(row)"
                placement="top"
                :disabled="!(row.tags || []).length"
                :show-after="200"
              >
                <div class="lsb__tags-list">
                  <el-tag
                    v-for="tag in visibleTags(row)"
                    :key="tag.id"
                    size="small"
                    effect="plain"
                    class="lsb__tag-item"
                  >
                    {{ tag.name }}
                  </el-tag>
                  <span v-if="hiddenTagCount(row)" class="lsb__tag-more">
                    +{{ hiddenTagCount(row) }}
                  </span>
                  <span v-if="!(row.tags || []).length" class="muted">—</span>
                </div>
              </el-tooltip>
              <el-button
                link
                type="primary"
                size="small"
                title="设置标签"
                class="lsb__tag-add"
                @click.stop="openTagEditor(row)"
              >
                <el-icon><Plus /></el-icon>
              </el-button>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="86" align="center">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              :disabled="!sessionLive || row.adjustable === false"
              @click.stop="$emit('boost-material', { materialId: String(row.materialId), name: row.title || '' })"
            >
              追投
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="lsb__pager">
        <el-pagination
          v-model:current-page="libraryPage"
          :page-size="LIBRARY_PAGE_SIZE"
          :total="libraryTotal"
          layout="total, prev, pager, next, jumper"
          small
          background
          @current-change="handlePageChange"
        />
      </div>
      <div v-if="libraryError || error" class="muted lsb__hint">{{ libraryError || error }}</div>
    </section>

    <MaterialTagDialogs
      ref="tagDialogsRef"
      :advertiser-id="advertiserId"
      @tags-change="onTagsChange"
      @tags-mutated="onTagsMutated"
      @saved="onTagsSaved"
    />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { fetchControlTasks, fetchLiveLibrary } from '@/api/modules/batch'
import { fetchMaterialRank } from '@/api/modules/ops'
import DateRangePicker from '@/components/common/DateRangePicker.vue'
import MaterialTagDialogs from '@/components/batch/MaterialTagDialogs.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import MaterialCover from '@/components/common/MaterialCover.vue'
import { DEFAULT_MATERIAL_PERIOD, MATERIAL_PERIOD_PRESETS } from '@/constants/materialPeriod'
import { formatMoney, formatNumber, formatRoi } from '@/utils/format'

const props = defineProps({
  advertiserId: { type: String, required: true },
  planId: { type: String, default: '' },
  roomMaterialId: { type: String, default: '' },
  roomAvatar: { type: String, default: '' },
  roomAnchorName: { type: String, default: '' },
  // all=两块全显示；screen/videos=只显示对应切片
  slice: { type: String, default: 'all' },
})
const emit = defineEmits(['boost-screen', 'boost-material', 'boost-materials', 'locate-task'])

const tableRef = ref(null)
const selectedRows = ref([])

const onSelectionChange = (rows) => {
  selectedRows.value = rows
}

// 只有平台口径可追投（直播计划内、审核通过在投）的素材可选；未知时不阻断，后端仍会校验
const isRowSelectable = (row) => row?.adjustable !== false

const clearSelection = () => {
  tableRef.value?.clearSelection()
  selectedRows.value = []
}

const boostSelected = () => {
  const materialIds = selectedRows.value.map((row) => String(row.materialId)).filter(Boolean)
  if (!materialIds.length) return
  // 名称一并带出，弹窗预填卡片无需再请求候选接口
  emit('boost-materials', {
    materialIds,
    materials: selectedRows.value.map((row) => ({
      materialId: String(row.materialId),
      name: row.title || row.name || '',
    })),
  })
}

const rows = ref([])
const loading = ref(false)
const error = ref('')
const sessionLive = ref(true)
// 指标维度：默认今日；切换后下方消耗 / 1h 净成交 / 净 ROI 全部按所选窗口重算
const metricPeriod = ref(DEFAULT_MATERIAL_PERIOD)
const customRange = ref([])
// 本场是直播专属口径，没有日历区间，作为额外一项挂在口径列里
const LIVE_PERIOD_EXTRAS = [{ value: 'session', label: '本场', displayText: '本场（开播至今）' }]

const periodLabel = computed(() => {
  if (metricPeriod.value === 'custom') {
    return customRange.value?.length === 2
      ? `${customRange.value[0]} ~ ${customRange.value[1]}`
      : '自定义'
  }
  if (metricPeriod.value === 'session') return '本场'
  return MATERIAL_PERIOD_PRESETS.find((item) => item.value === metricPeriod.value)?.label || '今日'
})

const periodHint = computed(() =>
  metricPeriod.value === 'session'
    ? '与直播大屏同一口径（1h 净成交）'
    : `按「${periodLabel.value}」维度统计（1h 净成交）`,
)

// 共享日期控件统一下发口径；custom 的起止落到 customRange，再由 loadMaterials 组装参数
const onPeriodChange = ({ period, startDate, endDate }) => {
  if (period === 'custom') customRange.value = [startDate, endDate]
  metricPeriod.value = period
}

// 全量可追投素材库：服务端分页（每页 10），搜索与标签筛选都走服务端
const LIBRARY_PAGE_SIZE = 10
const libraryRows = ref([])
const libraryLoading = ref(false)
const libraryTotal = ref(0)
const libraryPage = ref(1)
const auditExcluded = ref(0)
const libraryError = ref('')
const keyword = ref('')
// 标签筛选：多选，命中任一标签即保留
const tagFilter = ref([])
// 本地标签库（与千川后台标签互不同步）
const tagList = ref([])
const tagDialogsRef = ref(null)

const money = (value) => formatMoney(Number(value) || 0, 2)
const roi = (value) => (typeof value === 'number' ? formatRoi(value) : '—')
const count = (value) => (Number(value) > 0 ? formatNumber(Number(value)) : '0')

const screenRow = computed(() => rows.value.find((row) => row.materialId === 'LIVE_SCREEN'))
// 本场报表（仅有消耗的素材）：按素材 ID 映射，给全量库补消耗 / 净成交 / ROII
const metricsMap = computed(() => {
  const map = {}
  rows.value.forEach((row) => {
    if (row.materialId && /^\d+$/.test(String(row.materialId))) {
      map[String(row.materialId)] = row
    }
  })
  return map
})
const EMPTY_METRIC = { cost: 0, settleAmount: null, roi: null }
const metricOf = (row) => metricsMap.value[String(row.materialId)] || EMPTY_METRIC

// 三列共用一套排序状态；切换列时直接以点击的三角方向为准
const sortState = ref({ key: '', order: '' })
// 只保留升 / 降两态：Element Plus 默认还有「第三次点击清空」，
// 清空后表头箭头消失、列表回到默认顺序，看起来像「点了没反应」
const SORT_ORDERS = ['ascending', 'descending']
// 排序生效时的全量素材池：1h 净成交 / 净 ROI 来自本场报表，服务端分页拿不到跨页数值
const sortPool = ref(null)
let libraryRequestSeq = 0

const SORT_VALUE_OF = {
  cost: (row) => {
    const metric = metricsMap.value[String(row.materialId)]
    return typeof metric?.cost === 'number' ? metric.cost : null
  },
  settle: (row) => {
    const metric = metricsMap.value[String(row.materialId)]
    return typeof metric?.settleAmount === 'number' ? metric.settleAmount : null
  },
  roi: (row) => {
    const metric = metricsMap.value[String(row.materialId)]
    // 净 ROI 为 0 时单元格显示「—」，排序同样按缺失处理，避免空值混在升序中间
    return typeof metric?.roi === 'number' && metric.roi !== 0 ? metric.roi : null
  },
}

// 空值 / 缺失数据的行固定排在最后，不随升降序插到中间
const sortedPoolRows = computed(() => {
  const { key, order } = sortState.value
  if (!key || !sortPool.value) return []
  const getValue = SORT_VALUE_OF[key]
  if (!getValue) return sortPool.value
  const present = []
  const missing = []
  for (const row of sortPool.value) {
    const value = getValue(row)
    if (value === null) missing.push(row)
    else present.push({ row, value })
  }
  const direction = order === 'asc' ? 1 : -1
  present.sort((a, b) => (a.value - b.value) * direction)
  return [...present.map((item) => item.row), ...missing]
})

const displayRows = computed(() => {
  if (!sortState.value.key || !sortPool.value) return libraryRows.value
  const start = (libraryPage.value - 1) * LIBRARY_PAGE_SIZE
  return sortedPoolRows.value.slice(start, start + LIBRARY_PAGE_SIZE)
})

// 素材追投状态：一次拉当前计划下调控任务（含暂停/结束），本地按素材建索引，避免逐行请求
const taskIndex = ref({})
// 「已暂停」只认后端基于审计的暂停集合（平台 DISABLE 同时代表手动暂停与手动结束）
const pausedTaskIds = ref(new Set())
// 曾在任务素材清单里、本次已不在任何任务清单里的素材
const removedMaterialIds = ref(new Set())
const taskLoading = ref(false)
// 追投状态快照：后端 TTL 60 秒，切页先拿上次快照；过期时后端后台刷新，
// 前端隔几秒再取一次，最多追 3 次，避免无限轮询
const TASK_STALE_RETRY_MS = 4000
const TASK_STALE_MAX_RETRIES = 3
let taskStaleTimer = null
let taskStaleRetries = 0

const scheduleTaskStaleRetry = () => {
  if (taskStaleTimer || taskStaleRetries >= TASK_STALE_MAX_RETRIES) return
  taskStaleRetries += 1
  taskStaleTimer = setTimeout(() => {
    taskStaleTimer = null
    loadMaterialTasks(false)
  }, TASK_STALE_RETRY_MS)
}

const loadMaterialTasks = async (force = false) => {
  taskIndex.value = {}
  pausedTaskIds.value = new Set()
  removedMaterialIds.value = new Set()
  if (!props.advertiserId || !props.planId) return
  taskLoading.value = true
  try {
    const data = await fetchControlTasks(
      {
        advertiserId: props.advertiserId,
        planId: props.planId,
        marketingGoal: 'LIVE_PROM_GOODS',
        // 手动刷新强制回源，绕过服务端 60 秒快照
        refresh: force ? true : undefined,
      },
      { silent: true },
    )
    const map = {}
    for (const task of data?.items || []) {
      for (const id of task.materialIds || []) {
        const key = String(id)
        ;(map[key] ||= []).push(task)
      }
    }
    Object.values(map).forEach((list) =>
      list.sort((a, b) => String(b.createTime || '').localeCompare(String(a.createTime || ''))),
    )
    taskIndex.value = map
    pausedTaskIds.value = new Set((data?.pausedTaskIds || []).map(String))
    removedMaterialIds.value = new Set((data?.removedMaterialIds || []).map(String))
    if (force || !data?.stale) taskStaleRetries = 0
    if (!force && data?.stale) scheduleTaskStaleRetry()
  } catch (err) {
    taskIndex.value = {}
  } finally {
    taskLoading.value = false
  }
}

// 手动刷新：素材库 + 追投状态全部强制回源
const refreshAll = () => {
  taskStaleRetries = 0
  if (taskStaleTimer) {
    clearTimeout(taskStaleTimer)
    taskStaleTimer = null
  }
  loadMaterials()
  loadLibrary()
  loadMaterialTasks(true)
}

onBeforeUnmount(() => {
  if (taskStaleTimer) clearTimeout(taskStaleTimer)
})

const tasksOf = (row) => taskIndex.value[String(row.materialId)] || []

// 状态由包含该素材的任务决定，优先级：调控中 > 已暂停 > 已结束；
// 都没命中时，曾进过任务（快照里出现过）→ 调控结束，从未进过 → 未追投。
const boostStateOf = (row) => {
  const tasks = tasksOf(row)
  if (!tasks.length) {
    return removedMaterialIds.value.has(String(row.materialId)) ? 'REMOVED' : 'NONE'
  }
  if (tasks.some((task) => task.status === 'PROCESSING')) return 'PROCESSING'
  if (
    tasks.some(
      (task) => task.status === 'DISABLE' && pausedTaskIds.value.has(String(task.taskId)),
    )
  ) {
    return 'PAUSED'
  }
  return 'ENDED'
}

// 多条任务时按创建时间从新到旧传给任务表，由它优先定位最新一条
const locateTask = (row) => {
  const list = tasksOf(row)
  if (!list.length) return
  emit('locate-task', {
    materialId: String(row.materialId),
    taskIds: list.map((task) => String(task.taskId)),
  })
}

const loadMaterials = async () => {
  if (!props.advertiserId) return
  if (metricPeriod.value === 'custom' && customRange.value?.length !== 2) return
  loading.value = true
  error.value = ''
  try {
    const data = await fetchMaterialRank({
      advertiserId: props.advertiserId,
      scope: 'session',
      period: metricPeriod.value,
      startDate: metricPeriod.value === 'custom' ? customRange.value[0] : '',
      endDate: metricPeriod.value === 'custom' ? customRange.value[1] : '',
      sort: 'cost',
      // 近 7 天 / 近 30 天 / 自定义区间素材量大，取全量聚合结果，避免长尾素材显示 0
      limit: 2000,
      // 只取直播域（视频+画面），商品计划视频素材不得混入直播素材表
      sources: 'live_video,live_screen',
    })
    if (data.enabled === false) {
      rows.value = []
      sessionLive.value = false
      error.value = data.reason || ''
      return
    }
    sessionLive.value = data.sessionIsLive !== false
    rows.value = data.rows || []
    error.value = data.error || ''
  } catch (err) {
    rows.value = []
    error.value = err?.message || '素材数据拉取失败'
  } finally {
    loading.value = false
  }
}

// 排序时按当前筛选把整库拉全，交给前端排序与分页（每页仍展示 10 条）
const loadSortPool = async () => {
  const pageSize = 50
  const items = []
  let total = 0
  let audit = 0
  let domainError = ''
  for (let pageNo = 1; pageNo <= 40; pageNo += 1) {
    const data = await fetchLiveLibrary({
      advertiserId: props.advertiserId,
      keyword: keyword.value.trim(),
      tagId: tagFilter.value.join(','),
      page: pageNo,
      pageSize,
    })
    const batch = data.items || []
    total = data.total || 0
    audit = data.auditExcluded || 0
    domainError = data.domainError || ''
    items.push(...batch)
    if (!batch.length || items.length >= total) break
  }
  return { items, total, auditExcluded: audit, domainError }
}

const loadLibrary = async () => {
  if (!props.advertiserId) return
  const seq = ++libraryRequestSeq
  libraryLoading.value = true
  libraryError.value = ''
  try {
    // 创建时间排序由服务端全量排序后再分页，不能只排当前页
    if (sortState.value.key === 'createTime') {
      const data = await fetchLiveLibrary({
        advertiserId: props.advertiserId,
        keyword: keyword.value.trim(),
        tagId: tagFilter.value.join(','),
        sort: 'create_time',
        order: sortState.value.order || 'desc',
        page: libraryPage.value,
        pageSize: LIBRARY_PAGE_SIZE,
      })
      if (seq !== libraryRequestSeq) return
      sortPool.value = null
      libraryRows.value = data.items || []
      libraryTotal.value = data.total || 0
      auditExcluded.value = data.auditExcluded || 0
      libraryError.value = data.domainError || ''
      return
    }
    if (sortState.value.key) {
      const data = await loadSortPool()
      if (seq !== libraryRequestSeq) return
      sortPool.value = data.items
      libraryTotal.value = data.total
      auditExcluded.value = data.auditExcluded
      libraryError.value = data.domainError
      return
    }
    const data = await fetchLiveLibrary({
      advertiserId: props.advertiserId,
      keyword: keyword.value.trim(),
      tagId: tagFilter.value.join(','),
      page: libraryPage.value,
      pageSize: LIBRARY_PAGE_SIZE,
    })
    if (seq !== libraryRequestSeq) return
    sortPool.value = null
    libraryRows.value = data.items || []
    libraryTotal.value = data.total || 0
    auditExcluded.value = data.auditExcluded || 0
    libraryError.value = data.domainError || ''
  } catch (err) {
    if (seq !== libraryRequestSeq) return
    sortPool.value = null
    libraryRows.value = []
    libraryTotal.value = 0
    libraryError.value = err?.message || '素材库拉取失败'
  } finally {
    if (seq === libraryRequestSeq) libraryLoading.value = false
  }
}

// 表头三角：升序 / 降序各点各的，各列共享同一份排序状态；
// 创建时间走服务端排序，消耗 / 净成交 / ROI 仍用本地全量池（指标来自本场报表）
const handleSortChange = ({ prop, order }) => {
  const nextKey = order ? String(prop || '') : ''
  const nextOrder = order === 'ascending' ? 'asc' : order === 'descending' ? 'desc' : ''
  if (sortState.value.key === nextKey && sortState.value.order === nextOrder) return
  sortState.value = { key: nextKey, order: nextOrder }
  if (nextKey === 'createTime') sortPool.value = null
  libraryPage.value = 1
  loadLibrary()
}

const handlePageChange = () => {
  // 服务端排序 / 未排序时翻页要重新请求；本地排序池只切片，不再请求
  if (sortState.value.key === 'createTime' || !sortState.value.key) loadLibrary()
}

const applySearch = () => {
  libraryPage.value = 1
  loadLibrary()
}

watch(tagFilter, () => {
  libraryPage.value = 1
  loadLibrary()
})

// 切换维度只影响指标列，素材库与追投状态不变，无需重拉；
// custom 的起止与口径同时变化时合并成一次请求
watch([metricPeriod, customRange], () => {
  loadMaterials()
})

const openTagEditor = (row) => {
  const current = (row.tags || []).map((tag) => tag.id)
  tagDialogsRef.value?.openSingle({
    materialId: String(row.materialId),
    label: `${row.title || '未命名素材'} · ${row.materialId}`,
    current,
  })
}

// 标签列只排一行：最多放 2 个，其余收成 +N，避免换行把行高撑开；
// 悬停浮层给出该素材的全部标签名
const VISIBLE_TAG_COUNT = 2
const visibleTags = (row) => (row.tags || []).slice(0, VISIBLE_TAG_COUNT)
const hiddenTagCount = (row) => Math.max((row.tags || []).length - VISIBLE_TAG_COUNT, 0)
const tagNamesOf = (row) => (row.tags || []).map((tag) => tag.name).join('、')

// 批量：只新增绑定，不回填、不移除已有标签
const openBatchTagEditor = () => {
  const materialIds = selectedRows.value.map((row) => String(row.materialId)).filter(Boolean)
  if (!materialIds.length) return
  tagDialogsRef.value?.openBatch({
    materialIds,
    label: `已选 ${materialIds.length} 个素材`,
  })
}

const openTagManager = () => tagDialogsRef.value?.openManager()

const onTagsChange = (items) => {
  tagList.value = items || []
  // 被删掉的标签从筛选中移除，避免继续带着不存在的 tagId 查询
  const ids = new Set(tagList.value.map((tag) => tag.id))
  if (tagFilter.value.some((id) => !ids.has(id))) {
    tagFilter.value = tagFilter.value.filter((id) => ids.has(id))
  }
}

// 标签绑定 / 标签增删后刷新素材行上的标签与筛选结果
const refreshTagData = () => {
  loadMaterials()
  loadLibrary()
}
const onTagsSaved = refreshTagData
const onTagsMutated = refreshTagData

const reload = () => {
  keyword.value = ''
  tagFilter.value = []
  libraryPage.value = 1
  // 切店铺 / 计划时清掉排序，恢复服务端默认顺序
  const hadSort = Boolean(sortState.value.key)
  sortState.value = { key: '', order: '' }
  sortPool.value = null
  taskStaleRetries = 0
  if (taskStaleTimer) {
    clearTimeout(taskStaleTimer)
    taskStaleTimer = null
  }
  clearSelection()
  if (hadSort) tableRef.value?.clearSort()
  loadMaterials()
  loadLibrary()
  loadMaterialTasks()
}

// 切换切片时重拉一次任务索引，避免暂停/新建任务后状态过期
watch(
  () => props.slice,
  (slice) => {
    if (slice === 'videos' || slice === 'all') loadMaterialTasks()
  },
)

watch(() => [props.advertiserId, props.planId], reload)
onMounted(reload)
</script>

<style scoped>
.lsb {
  display: grid;
  gap: 14px;
}

.lsb__block {
  padding: 14px 16px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-card);
}

.lsb__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.lsb__title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.lsb__name {
  font-size: 14px;
  font-weight: 700;
  color: var(--qc-ink-1);
}

.lsb__sub {
  margin-top: 2px;
  font-size: 12px;
}

.lsb__metrics {
  display: flex;
  gap: 26px;
  flex-wrap: wrap;
}

.lsb__metric {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.lsb__metric b {
  font-size: 16px;
  color: var(--qc-ink-1);
}

.lsb__bulk {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  padding: 5px 10px;
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  background: var(--qc-fill, #f7f8fa);
  font-size: 12px;
}

.lsb__bulk-count b {
  color: var(--qc-ink-1);
}

.lsb__filters {
  display: flex;
  align-items: center;
  gap: 8px;
}

.lsb__search {
  width: 220px;
}

.lsb__tag {
  width: 190px;
}

/* 素材表：行高固定 56px，单元格单行展示；完整标题走悬停浮层 */
.lsb :deep(.el-table td.el-table__cell) {
  height: 56px;
  padding-top: 0;
  padding-bottom: 0;
}

/* 勾选框随行高一起居中，避免 56px 行里贴顶 */
.lsb :deep(.el-table td.el-table__cell > .cell .el-checkbox) {
  vertical-align: middle;
}

.lsb__tags {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.lsb__tags-list {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  overflow: hidden;
}

/* 标签名过长时截断，完整标签名在悬停浮层里给出 */
.lsb__tag-item {
  max-width: 90px;
}

.lsb__tag-item :deep(.el-tag__content) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lsb__tag-more {
  flex: none;
  font-size: 11px;
  color: var(--qc-ink-3);
}

/* 加标签入口做成细虚线小方框，默认淡出、悬停行或聚焦时出现，避免和标签挤在一起 */
.lsb__tag-add {
  flex: none;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px dashed var(--qc-line-strong);
  border-radius: var(--qc-radius-sm);
  color: var(--qc-ink-3);
  opacity: 0;
  transition: opacity 0.15s;
}

.lsb :deep(.el-table__row:hover) .lsb__tag-add,
.lsb__tag-add:focus-visible {
  opacity: 1;
}

.lsb__tag-add:hover {
  border-color: var(--qc-primary);
  color: var(--qc-primary);
}

/* 素材追投：状态灯 + 文案，绿色「调控中」，琥珀色「已暂停」，灰色「已结束 / 调控结束 / 未追投」 */
.lsb__boost {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.lsb__boost-on,
.lsb__boost-paused,
.lsb__boost-off {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
}

.lsb__boost-on {
  color: var(--qc-success);
}

.lsb__boost-paused {
  color: var(--qc-warning);
}

.lsb__boost-off {
  color: var(--qc-ink-3);
}

.lsb__boost-link {
  padding: 0;
  height: auto;
  font-size: 12px;
}

.lsb__tag-item {
  margin-right: 0;
}

.lsb__tag-create {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}

.lsb__tag-note,
.lsb__dialog-tip {
  font-size: 12px;
  color: var(--qc-ink-3, #909399);
  line-height: 1.5;
  margin-bottom: 10px;
}

.lsb__tag-check {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  margin-bottom: 8px;
}

/* 素材勾选框放大：14px → 20px；label 高度收紧到方框本身，
   只有点在方框范围内才切换，点卡片其它位置不响应 */
.lsb :deep(.el-table .el-checkbox) {
  height: 20px;
  margin-right: 0;
}

.lsb :deep(.el-table .el-checkbox__inner) {
  width: 20px;
  height: 20px;
  border-radius: 4px;
}

.lsb :deep(.el-table .el-checkbox__inner::after) {
  left: 7px;
  top: 2px;
  width: 4px;
  height: 10px;
  border-width: 0 2px 2px 0;
}

.lsb :deep(.el-table .el-checkbox__inner::before) {
  top: 8px;
}

.lsb__material {
  display: flex;
  align-items: center;
  gap: 10px;
  line-height: 1.35;
  min-width: 0;
}

.lsb__material-text {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  max-width: 100%;
}

.lsb__material--stack {
  flex-direction: column;
  align-items: flex-start;
  gap: 0;
}

/* 标题一行截断，完整标题在悬停浮层里看；素材 ID 作为第二行弱化展示 */
.lsb__material-name {
  display: block;
  max-width: 100%;
  line-height: 20px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lsb__material-id {
  line-height: 16px;
}

.lsb__empty,
.lsb__hint {
  font-size: 12px;
}

.lsb__pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
}
</style>
