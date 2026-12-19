<template>
  <section class="la" data-testid="live-analysis-panel">
    <!-- 口径提示必须常驻可见，不能折叠成小字或 tooltip -->
    <div class="la__caliber" data-testid="live-analysis-caliber">
      <el-icon class="la__caliber-icon"><WarningFilled /></el-icon>
      <div>
        <p class="la__caliber-title">
          素材消耗为估算，场次指标为平台口径；真实 token 校准前场次指标待校准
        </p>
        <p class="la__caliber-desc">
          素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
          AIGC / AI成片当前无接口，合并展示；有接口后拆分。
          素材合计与场次总消耗的差额见 overflowCost。
          表中「-」表示本场指标未就绪或字段未返回，不代表 0。
        </p>
      </div>
    </div>

    <div class="la__filters">
      <div class="la__filter">
        <span class="la__label">账户</span>
        <el-select
          v-model="advertiserId"
          class="la__account"
          size="small"
          filterable
          placeholder="全部有权限账户"
          @change="handleAccountChange"
        >
          <el-option label="全部有权限账户" value="" />
          <el-option
            v-for="item in accountStore.accounts"
            :key="item.advertiserId"
            :label="item.name || item.advertiserId"
            :value="item.advertiserId"
            :disabled="item.authStatus === 'pending'"
          >
            <span>{{ item.name || item.advertiserId }}</span>
            <span v-if="item.authStatus === 'pending'" class="la__option-hint">无权限</span>
          </el-option>
        </el-select>
      </div>
      <div class="la__filter">
        <span class="la__label">开播日期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          :presets="datePresets"
          @change="handleDateChange"
        />
        <span
          v-if="dateClamped"
          class="la__scope-hint"
          data-testid="live-analysis-date-hint"
        >
          <el-icon><WarningFilled /></el-icon>
          直播分析只含昨日及之前
        </span>
      </div>
      <span class="la__hint">按北京日切 · 默认按开播时间倒序 · 默认每页 10 条</span>
      <el-button class="la__refresh" size="small" :loading="loading" @click="reload">
        刷新
      </el-button>
    </div>

    <el-alert
      v-if="error"
      class="la__alert"
      type="error"
      :closable="false"
      show-icon
      title="场次加载失败"
      data-testid="live-analysis-error"
    >
      <div class="la__alert-body">
        <span>{{ error }}</span>
        <el-button size="small" type="primary" plain @click="reload">重试</el-button>
      </div>
    </el-alert>

    <el-alert
      v-else-if="note"
      class="la__alert"
      type="info"
      :closable="false"
      show-icon
      :title="note"
    />

    <section class="panel la__panel">
      <div class="panel__head">
        <h2 class="panel__title">直播场次</h2>
        <span class="tag-soft">{{ total }} 场</span>
      </div>
      <el-table
        v-loading="loading"
        :data="rows"
        class="la__table"
        data-testid="live-analysis-table"
        size="small"
        row-key="rowKey"
        @row-click="openDetail"
      >
        <el-table-column label="账户" min-width="118">
          <template #default="{ row }">
            <div class="la__account-cell">
              <span class="la__account-name">{{ row.advertiserName || row.advertiserId }}</span>
              <span class="la__sub mono">{{ row.advertiserId }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="直播间" min-width="230">
          <template #default="{ row }">
            <div class="la__room">
              <RoomAvatar
                size="md"
                :src="row.roomCover"
                :name="row.roomTitle || row.anchorNick || row.roomId"
              />
              <div class="la__room-text">
                <span class="la__room-title" :title="row.roomTitle || row.roomId">
                  {{ row.roomTitle || '未命名直播间' }}
                </span>
                <span class="la__sub mono">
                  roomId {{ row.roomId }}
                  <template v-if="row.anchorNick"> · {{ row.anchorNick }}</template>
                </span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="开播 - 结束" min-width="172">
          <template #default="{ row }">
            <div class="la__time">
              <span class="num">{{ shortDateTime(row.startAt) }}</span>
              <span class="la__sub num">
                {{ row.endAt ? shortDateTime(row.endAt) : '未结束' }}
              </span>
              <span
                v-if="row.windowMismatch"
                class="la__mismatch"
                title="场次起止时间与本地状态事件相差超过 10 分钟，详情里给出双值"
              >
                <el-icon><WarningFilled /></el-icon>
                时间不一致
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="时长" min-width="86">
          <template #default="{ row }">
            <span class="num" :class="{ 'la__short': isShort(row.durationMinutes) }">
              {{ formatDuration(row.durationMinutes) }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="消耗" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyCell(row, row.cost) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="GMV" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyCell(row, row.gmv) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="ROI" min-width="76" align="right">
          <template #default="{ row }">
            <span class="num">{{ roiCell(row, row.roi) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="净成交" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyCell(row, row.settleAmount) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="订单数" min-width="76" align="right">
          <template #default="{ row }">
            <span class="num">{{ countCell(row, row.payOrderCount) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="状态" min-width="84">
          <template #default="{ row }">
            <span class="la__status">
              <i class="led" :class="statusDotClass(row.status)" />
              {{ row.statusLabel || row.status || '未知' }}
            </span>
          </template>
        </el-table-column>

        <template #empty>
          <el-empty
            v-if="!error"
            class="la__empty"
            :description="loading ? '正在加载场次…' : '所选范围内没有场次'"
            :image-size="64"
          >
            <p v-if="!loading" class="la__empty-hint">
              场次由后台定时同步写入；接口正常返回但无数据不代表消耗为 0。可调整日期或账户后重试。
            </p>
            <el-button v-if="!loading" size="small" @click="reload">重新加载</el-button>
          </el-empty>
        </template>
      </el-table>

      <div class="la__pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          small
          background
          @current-change="handlePageChange"
          @size-change="handleSizeChange"
        />
      </div>
    </section>

    <LiveSessionDrawer
      v-model="detailVisible"
      :session="activeRow"
      :advertiser-name="activeRow?.advertiserName || ''"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import DateRangePicker from '@/components/common/DateRangePicker.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import LiveSessionDrawer from '@/components/dashboard/LiveSessionDrawer.vue'
import { fetchLiveAnalysisSessions } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import { PERIOD_OPTIONS } from '@/constants'
import { useAccountStore } from '@/stores/account'
import { addDays, formatDate, resolvePresetRange, todayOf } from '@/utils/dateRange'
import { formatMoney, formatNumber, formatRoi } from '@/utils/format'
import { WarningFilled } from '@element-plus/icons-vue'

const accountStore = useAccountStore()

// 官方直播分析只含昨日及之前：日期上限固定为昨天，不含今天
const yesterdayText = () => formatDate(addDays(todayOf(), -1))

const clampToYesterday = (startDate, endDate) => {
  const limit = yesterdayText()
  let start = startDate
  let end = endDate
  let clamped = false
  if (end && end > limit) {
    end = limit
    clamped = true
  }
  if (start && end && start > end) {
    start = end
    clamped = true
  }
  return { startDate: start, endDate: end, clamped }
}

// 与素材库 / 商品库同一套 DateRangePicker 交互：昨天 / 最近7天 / 最近30天，
// 自定义区间由日历点选起止；默认「最近7天」，结束日固定为昨天
const DEFAULT_PERIOD = 'last7'
const defaultRange = (() => {
  const [start, end] = resolvePresetRange(DEFAULT_PERIOD) || []
  const range = clampToYesterday(start, end)
  return [range.startDate, range.endDate]
})()

const advertiserId = ref('')
const period = ref(DEFAULT_PERIOD)
const customRange = ref([...defaultRange])
const dateClamped = ref(false)
const datePresets = PERIOD_OPTIONS.filter((item) =>
  ['yesterday', 'last7', 'last30'].includes(item.value),
)

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const error = ref('')
const note = ref('')

const detailVisible = ref(false)
const activeRow = ref(null)

let loadSeq = 0

const dateParams = computed(() => {
  let range = null
  if (period.value === 'custom') {
    const [startDate, endDate] = customRange.value || []
    if (startDate && endDate) range = [startDate, endDate]
  } else {
    range = resolvePresetRange(period.value)
  }
  if (!range) range = defaultRange
  // 兜底：任何路径都不允许把今天带进请求
  const clamped = clampToYesterday(range[0], range[1])
  return { startDate: clamped.startDate, endDate: clamped.endDate }
})

const load = async () => {
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  note.value = ''
  try {
    const data = await fetchLiveAnalysisSessions(
      {
        // 空值不传：后端按当前账号可见的全部账户返回，传空串会被当成指定账户
        advertiserId: advertiserId.value || undefined,
        ...dateParams.value,
        page: page.value,
        pageSize: pageSize.value,
      },
      { silent: true },
    )
    if (seq !== loadSeq) return
    rows.value = (data.items || []).map((item) => ({
      ...item,
      rowKey: `${item.advertiserId}-${item.roomId}-${item.startAt || ''}`,
    }))
    total.value = Number(data.total || 0)
    if (data.page) page.value = Number(data.page)
    if (data.pageSize) pageSize.value = Number(data.pageSize)
    note.value = data.notes || ''
  } catch (err) {
    if (seq !== loadSeq) return
    rows.value = []
    total.value = 0
    error.value = describeApiError(err)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const reload = () => load()

const handleAccountChange = () => {
  page.value = 1
  load()
}

const handleDateChange = ({ period: nextPeriod, startDate, endDate }) => {
  period.value = nextPeriod
  if (nextPeriod === 'custom' && startDate && endDate) {
    const range = clampToYesterday(startDate, endDate)
    customRange.value = [range.startDate, range.endDate]
    dateClamped.value = range.clamped
  } else {
    dateClamped.value = false
  }
  page.value = 1
  load()
}

const handlePageChange = (nextPage) => {
  page.value = nextPage
  load()
}

const handleSizeChange = (nextSize) => {
  pageSize.value = nextSize
  page.value = 1
  load()
}

const openDetail = (row) => {
  activeRow.value = row
  detailVisible.value = true
}

// 指标单元格：hasMetrics=false / null 显示「-」，绝不显示 0
const moneyCell = (row, value) => {
  if (!row.hasMetrics || value === null || value === undefined || value === '') return '-'
  return `¥${formatMoney(value)}`
}

const roiCell = (row, value) => {
  if (!row.hasMetrics || value === null || value === undefined || value === '') return '-'
  return formatRoi(value)
}

const countCell = (row, value) => {
  if (!row.hasMetrics || value === null || value === undefined || value === '') return '-'
  return formatNumber(value)
}

const shortDateTime = (text) => {
  const raw = String(text || '')
  if (!raw) return '-'
  // 后端给的是北京时间 "YYYY-MM-DD HH:MM:SS"，列表里只保留 月-日 时:分
  return raw.length >= 16 ? `${raw.slice(5, 10)} ${raw.slice(11, 16)}` : raw
}

const isShort = (minutes) => Number(minutes) < 10

const formatDuration = (minutes) => {
  const value = Number(minutes)
  if (!Number.isFinite(value) || value <= 0) return '-'
  if (value < 60) return `${Math.round(value)} 分钟`
  let hours = Math.floor(value / 60)
  let rest = Math.round(value - hours * 60)
  if (rest === 60) {
    hours += 1
    rest = 0
  }
  return rest ? `${hours} 小时 ${rest} 分` : `${hours} 小时`
}

const STATUS_DOT = {
  LIVING: '',
  END: 'led--off',
  PAUSE: 'led--warning',
  PREPARING: 'led--warning',
}
const statusDotClass = (status) => STATUS_DOT[status] || 'led--off'

onMounted(load)
</script>

<style scoped>
.la__caliber {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 14px;
  padding: 10px 14px;
  border: 1px solid rgba(162, 98, 0, 0.36);
  border-left: 3px solid var(--qc-warning);
  border-radius: var(--qc-radius);
  background: var(--qc-warning-soft);
}

.la__caliber-icon {
  margin-top: 2px;
  color: var(--qc-warning);
  flex: none;
}

.la__caliber-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--qc-warning);
}

.la__caliber-desc {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.la__filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  padding: 2px 0 12px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--qc-line);
}

.la__filter {
  display: flex;
  align-items: center;
  gap: 8px;
}

.la__label {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.la__scope-hint {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--qc-warning);
}

.la__account {
  width: 220px;
}

.la__option-hint {
  margin-left: 8px;
  font-size: 11px;
  color: var(--qc-danger);
}

.la__hint {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.la__refresh {
  margin-left: auto;
}

.la__alert {
  margin-bottom: 12px;
}

.la__alert-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
}

.la__panel {
  overflow: hidden;
}

.la__table :deep(.el-table__row) {
  cursor: pointer;
}

.la__account-cell,
.la__time {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.la__account-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink);
}

.la__room {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.la__room-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.la__room-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink);
  line-height: 1.4;
}

.la__sub {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.la__mismatch {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  align-self: flex-start;
  margin-top: 3px;
  padding: 0 6px;
  border: 1px solid rgba(179, 38, 30, 0.4);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
  color: var(--qc-danger);
  font-size: 11px;
  font-weight: 700;
  line-height: 17px;
  white-space: nowrap;
}

.la__short {
  color: var(--qc-warning);
}

.la__status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.la__empty-hint {
  max-width: 520px;
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.la__pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px;
}

@media (max-width: 1100px) {
  .la__account {
    width: 180px;
  }

  .la__refresh {
    margin-left: 0;
  }
}
</style>
