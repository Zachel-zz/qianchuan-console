<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">商品库</h1>
        <p class="page__subtitle">
          统计周期 {{ windowInfo.periodLabel || '-' }}
          <span v-if="windowInfo.startDate">
            （{{ windowInfo.startDate }} ~ {{ windowInfo.endDate }}）
          </span>
          · {{ accountStore.currentLabel }} ·
          收起行展示「计划商品整体」口径（ad/product/get，含视频与非视频全部素材）；
          展开行可查看商品计划来源、挂车短视频投放数据与整体口径。
        </p>
        <p class="page__freshness" :class="{ 'page__freshness--stale': freshness.stale }">
          数据截至 {{ freshness.text }}
        </p>
      </div>
      <div class="page__actions">
        <el-badge :value="unreadAlertCount" :hidden="!unreadAlertCount" :max="99">
          <el-button size="small" @click="openAlertDrawer">差额提醒</el-button>
        </el-badge>
        <RefreshControl
          :advertiser-ids="accountStore.currentAccountId || 'all'"
          :start-date="windowInfo.startDate"
          :end-date="windowInfo.endDate"
          :domains="['product', 'material']"
          @done="load"
        />
      </div>
    </div>

    <CaliberStatusBanner />

    <div class="catalog-bar">
      <div class="catalog-bar__group">
        <span class="catalog-bar__label">统计周期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          :max-span-days="PRODUCT_REPORT_MAX_LOOKBACK_DAYS"
          :min-date="minSelectableDate"
          :min-date-hint="`推商品报表仅支持近 ${PRODUCT_REPORT_MAX_LOOKBACK_DAYS} 天数据`"
          @change="onDateRangeChange"
        />
      </div>
      <div class="catalog-bar__group">
        <span class="catalog-bar__label">排序</span>
        <el-select v-model="sortBy" size="small" class="catalog-bar__select">
          <el-option label="综合成本从高到低" value="cost" />
          <el-option label="成交金额从高到低" value="gmv" />
          <el-option label="净成交金额从高到低" value="settle" />
          <el-option :label="`${NET_SETTLE_ROI_LABEL}从高到低`" value="roi" />
        </el-select>
      </div>
      <div class="catalog-bar__group">
        <el-checkbox v-model="onlyWithData" size="small">只看有投放数据</el-checkbox>
      </div>
      <div class="catalog-bar__group catalog-bar__group--grow">
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="搜索商品 ID / 商品名称 / 类目 / 账户"
          class="catalog-bar__search"
          @keyup.enter="search"
          @clear="search"
        />
        <el-button size="small" type="primary" @click="search">查询</el-button>
        <el-button size="small" @click="resetFilters">重置</el-button>
      </div>
    </div>

    <el-alert
      v-if="windowInfo.notice"
      class="page__alert"
      type="warning"
      :closable="false"
      show-icon
      title="统计周期已按接口限制调整"
      :description="windowInfo.notice"
    />

    <el-alert
      v-if="coverageHint"
      class="page__alert"
      :type="coverageHint.type"
      :closable="false"
      show-icon
      :title="coverageHint.title"
      :description="coverageHint.description"
    />

    <div v-if="baselineInfo" class="baseline-bar">
      <div class="baseline-bar__text">
        <strong>数据口径：</strong>
        <span v-if="basisText">{{ basisText }}。</span>
        <span v-else>所选区间没有后台导出基准，全部按接口展示。</span>
        <span v-if="sourceText">来源：{{ sourceText }}。</span>
        <span v-if="baselineDiffs.length">
          11~50 天档中 {{ baselineDiffs.length }} 天接口与后台导出存在差额（接口 − 导出）。
        </span>
      </div>
      <el-button
        v-if="baselineDiffs.length"
        link
        type="primary"
        @click="baselineDialog = true"
      >
        查看差额明细
      </el-button>
    </div>

    <el-dialog v-model="baselineDialog" title="接口 vs 后台导出差额（11~50 天档）" width="900px">
      <p class="baseline-note">
        差额 = 接口 − 后台导出；正数表示接口比后台高，负数表示接口比后台低。
        仅统计 11~50 天档；0~10 天以接口最新值为准，不参与比对。
      </p>
      <el-table :data="baselineDiffs" size="small" max-height="520">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="baseline-detail">
              <div v-if="!(row.products || []).length" class="baseline-detail__empty">
                该日只有计划级汇总差额，没有商品级明细。
              </div>
              <el-table v-else :data="row.products" size="small">
                <el-table-column prop="advertiserId" label="账户 ID" width="150" />
                <el-table-column prop="productId" label="商品 ID" width="180" />
                <el-table-column
                  prop="productName"
                  label="商品名称"
                  min-width="180"
                  show-overflow-tooltip
                />
                <el-table-column label="接口−后台 整体成交" width="180">
                  <template #default="{ row: item }">
                    {{ signedMoney(item.diff?.gmv) }}
                    <span class="baseline-direction">{{ directionText(item.diff?.gmv) }}</span>
                  </template>
                </el-table-column>
                <el-table-column label="接口−后台 1h净成交" width="180">
                  <template #default="{ row: item }">
                    {{ signedMoney(item.diff?.settle_amount) }}
                    <span class="baseline-direction">
                      {{ directionText(item.diff?.settle_amount) }}
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="接口−后台 净成交单" width="150">
                  <template #default="{ row: item }">
                    {{ signedCount(item.diff?.settle_order_count) }}
                  </template>
                </el-table-column>
                <el-table-column label="接口−后台 综合成本" width="170">
                  <template #default="{ row: item }">
                    {{ signedMoney(item.diff?.cost) }}
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="date" label="日期" width="110" />
        <el-table-column label="口径" width="90">
          <template #default="{ row }">
            {{ levelText(row.level) }}
          </template>
        </el-table-column>
        <el-table-column label="接口−后台 整体成交" width="180">
          <template #default="{ row }">
            {{ signedMoney(row.diff?.gmv) }}
            <span class="baseline-direction">{{ directionText(row.diff?.gmv) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="接口−后台 1h净成交" width="180">
          <template #default="{ row }">
            {{ signedMoney(row.diff?.settle_amount) }}
            <span class="baseline-direction">{{ directionText(row.diff?.settle_amount) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="接口−后台 净成交单" width="150">
          <template #default="{ row }">
            {{ signedCount(row.diff?.settle_order_count) }}
          </template>
        </el-table-column>
        <el-table-column label="接口−后台 综合成本" width="170">
          <template #default="{ row }">
            {{ signedMoney(row.diff?.cost) }}
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-drawer v-model="alertDrawer" title="差额提醒（11~50 天档）" size="560px">
      <div class="alert-drawer__head">
        <span class="muted" style="font-size: 12px">
          仅在差额新出现、变大或方向反转时提醒；首次比对只建档不提醒。
        </span>
        <el-button link type="primary" :disabled="!unreadAlertCount" @click="markAllRead">
          全部已读
        </el-button>
      </div>
      <div v-if="!alerts.length" class="alert-drawer__empty">暂无差额提醒。</div>
      <div
        v-for="item in alerts"
        :key="item.id"
        class="alert-card"
        :class="{ 'alert-card--unread': !item.read }"
      >
        <div class="alert-card__head">
          <div class="alert-card__title">
            <el-tag size="small" :type="kindTagType(item.kind)">{{ kindText(item.kind) }}</el-tag>
            <strong>{{ item.date }}</strong>
            <span class="muted">账户 {{ item.advertiserId }}</span>
          </div>
          <el-button v-if="!item.read" link type="primary" size="small" @click="markRead(item)">
            标记已读
          </el-button>
        </div>
        <p class="alert-card__message">{{ item.message }}</p>
        <div class="alert-card__diff">
          <span>整体成交：{{ signedMoney(item.prevDiff?.gmv) }} → {{ signedMoney(item.currDiff?.gmv) }}</span>
          <span>
            1h净成交：{{ signedMoney(item.prevDiff?.settle_amount) }} →
            {{ signedMoney(item.currDiff?.settle_amount) }}
          </span>
          <span>
            净成交单：{{ signedCount(item.prevDiff?.settle_order_count) }} →
            {{ signedCount(item.currDiff?.settle_order_count) }}
          </span>
        </div>
        <el-collapse v-if="(item.rows || []).length">
          <el-collapse-item :title="`涉及 ${item.rows.length} 行（商品/计划）`" :name="item.id">
            <el-table :data="item.rows" size="small">
              <el-table-column label="商品 / 计划" min-width="180">
                <template #default="{ row }">
                  <div>{{ row.name || row.key }}</div>
                  <span class="muted">
                    {{ row.keyType === 'product' ? '商品' : '计划' }} {{ row.key }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="接口−后台 整体成交" width="150">
                <template #default="{ row }">{{ signedMoney(row.diff?.gmv) }}</template>
              </el-table-column>
              <el-table-column label="接口−后台 1h净成交" width="150">
                <template #default="{ row }">{{ signedMoney(row.diff?.settle_amount) }}</template>
              </el-table-column>
              <el-table-column label="净成交单差" width="100">
                <template #default="{ row }">{{ signedCount(row.diff?.settle_order_count) }}</template>
              </el-table-column>
            </el-table>
          </el-collapse-item>
        </el-collapse>
      </div>
    </el-drawer>

    <CatalogSummary :summary="summary" />

    <section class="panel">
      <div class="panel__head">
        <h2 class="panel__title">商品明细</h2>
        <span class="muted" style="font-size: 12px">
          展开行查看商品计划来源、商品—素材—素材投放数据与整体口径
        </span>
      </div>
      <ProductLibraryTable :rows="data.items || []" :loading="loading" />
      <div class="catalog-pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :total="total"
          :page-sizes="[10, 20, 50, 100, 200]"
          layout="total, sizes, prev, pager, next"
          background
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </div>
    </section>

  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import DateRangePicker from '@/components/common/DateRangePicker.vue'
import CaliberStatusBanner from '@/components/common/CaliberStatusBanner.vue'
import CatalogSummary from '@/components/catalog/CatalogSummary.vue'
import ProductLibraryTable from '@/components/catalog/ProductLibraryTable.vue'
import RefreshControl from '@/components/common/RefreshControl.vue'
import { PRODUCT_REPORT_MAX_DAYS, MAX_PERIOD_LOOKBACK_DAYS, PRODUCT_REPORT_MAX_LOOKBACK_DAYS } from '@/constants'
import { addDays, formatDate, todayOf } from '@/utils/dateRange'
import {
  fetchBaselineAlerts,
  fetchProductLibrary,
  markBaselineAlertsRead,
} from '@/api/modules/ops'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { useCatalogLibrary } from '@/composables/useCatalogLibrary'
import { useAccountStore } from '@/stores/account'
import { formatMoney, formatNumber } from '@/utils/format'

const accountStore = useAccountStore()
const minSelectableDate = formatDate(
  addDays(todayOf(), -PRODUCT_REPORT_MAX_LOOKBACK_DAYS),
)
const {
  period,
  customRange,
  keyword,
  sortBy,
  onlyWithData,
  page,
  pageSize,
  data,
  loading,
  total,
  freshness,
  load,
  search,
  resetFilters,
  onPageChange,
  onSizeChange,
  onDateRangeChange,
} = useCatalogLibrary(fetchProductLibrary, { pageSize: 10 })

const summary = computed(() => data.value.summary || {})
const windowInfo = computed(() => data.value.window || {})
const coverage = computed(() => data.value.coverage || {})
const materialCoverage = computed(() => data.value.materialCoverage || {})

const baselineInfo = computed(() => data.value.baseline || null)
const baselineDiffs = computed(() => baselineInfo.value?.diffs || [])
const baselineDialog = ref(false)
const basisText = computed(() => {
  const info = baselineInfo.value
  if (!info) return ''
  const parts = []
  if (info.freshDateCount) {
    parts.push(`近 10 天以接口为准（${info.freshDateCount} 天）`)
  }
  if (info.dynamicDateCount) {
    parts.push(`11~50 天以后台导出为准（${info.dynamicDateCount} 天）`)
  }
  if (info.dynamicFallbackDays) {
    parts.push(`11~50 天中 ${info.dynamicFallbackDays} 天无导出基准，回落接口`)
  }
  if (info.fixedDateCount) {
    parts.push(`50 天以前固定导出（${info.fixedDateCount} 天）`)
  }
  if (info.fixedFallbackDays) {
    parts.push(`50 天以前 ${info.fixedFallbackDays} 天无导出基准，回落接口`)
  }
  return parts.join('；')
})

// 差额提醒：只做商品库页面内提醒，不推送飞书。
const alertDrawer = ref(false)
const alerts = ref([])
const unreadAlertCount = ref(0)
let alertTimer = null

const loadAlerts = async () => {
  try {
    const data = await fetchBaselineAlerts({ limit: 100 })
    alerts.value = data.items || []
    unreadAlertCount.value = data.unreadCount || 0
  } catch (error) {
    // 提醒接口异常不影响商品库主体
  }
}
const openAlertDrawer = async () => {
  alertDrawer.value = true
  await loadAlerts()
}
const markRead = async (item) => {
  try {
    await markBaselineAlertsRead({ ids: [item.id] })
    item.read = true
    unreadAlertCount.value = Math.max(0, unreadAlertCount.value - 1)
  } catch (error) {
    // 标记失败保留未读状态
  }
}
const markAllRead = async () => {
  try {
    await markBaselineAlertsRead({ all: true })
    alerts.value = alerts.value.map((item) => ({ ...item, read: true }))
    unreadAlertCount.value = 0
  } catch (error) {
    // 标记失败保留未读状态
  }
}
const kindText = (kind) =>
  ({ new: '新出现差额', grow: '差额变大', flip: '方向反转' })[kind] || '差额变化'
const kindTagType = (kind) =>
  ({ new: 'danger', grow: 'warning', flip: 'danger' })[kind] || 'info'
const sourceText = computed(() => {
  const counts = baselineInfo.value?.sourceCounts || {}
  const parts = []
  if (counts.quanyu) parts.push(`全域（历史） ${counts.quanyu} 天`)
  if (counts.chengfang) parts.push(`乘方 ${counts.chengfang} 天`)
  // 跨断点查询按日期拼接两套来源：全域段与乘方段直接相加，混合投放行照常计入。
  const ranges = baselineInfo.value?.sourceRanges || []
  const chengfang = ranges.find((item) => item.source === 'chengfang')
  if (counts.quanyu && chengfang) {
    parts.push(`${chengfang.startDate} 起由全域切换为乘方（切换当天含混合投放行，已计入合计）`)
  }
  return parts.join(' / ')
})

const signedMoney = (value) => {
  const number = Number(value || 0)
  if (Math.abs(number) < 0.005) return '¥0.00'
  return `${number > 0 ? '+' : '-'}¥${formatMoney(Math.abs(number))}`
}
const signedCount = (value) => {
  const number = Number(value || 0)
  if (Math.abs(number) < 0.005) return '0'
  return `${number > 0 ? '+' : '-'}${formatNumber(Math.abs(number))}`
}
const directionText = (value) => {
  const number = Number(value || 0)
  if (Math.abs(number) < 0.005) return ''
  return number > 0 ? '（后台高）' : '（后台低）'
}
const levelText = (level) =>
  level === 'product' ? '商品级' : level === 'plan' ? '计划级' : '混合'

const pendingCount = computed(
  () =>
    (coverage.value.pendingDates || []).length +
    (materialCoverage.value.pendingDates || []).length,
)

const _dateList = (dates) => {
  const list = dates || []
  if (!list.length) return ''
  return list.length > 5 ? `${list.slice(0, 5).join('、')} 等 ${list.length} 天` : list.join('、')
}

const _hintParts = (item, label, limitDays) => {
  const pending = item.pendingDates || []
  const failed = item.failedDates || []
  const backfilled = item.backfilledDates || []
  const empty = item.emptyDates || []
  const zeroSpend = item.zeroSpendDates || []
  const outOfRange = item.outOfRangeDates || []
  const parts = []
  if (zeroSpend.length) {
    parts.push(`已确认零投放 ${zeroSpend.length} 天（导出无行且接口消耗为 0，不再补采）：${_dateList(zeroSpend)}`)
  }
  if (pending.length) {
    parts.push(
      `正在补采/刷新 ${pending.length} 天：${_dateList(pending)}；` +
        '当前汇总未包含这些天，属于不完整数据，补完自动刷新',
    )
  }
  if (backfilled.length) {
    parts.push(`已补采 ${backfilled.length} 天：${_dateList(backfilled)}`)
  }
  if (empty.length) {
    parts.push(`${empty.length} 天补采完成但确认无投放数据：${_dateList(empty)}`)
  }
  if (failed.length) {
    parts.push(`补采失败 ${failed.length} 天：${_dateList(failed)}（下次查询会重试）`)
  }
  if (outOfRange.length) {
    parts.push(`超出 ${limitDays} 天可补采范围：${_dateList(outOfRange)}`)
  }
  if (item.gap) {
    parts.push(
      `缺口约：消耗 ¥${formatMoney(item.gap.cost)}、` +
        `成交 ¥${formatMoney(item.gap.gmv)}、` +
        `净成交 ¥${formatMoney(item.gap.settleAmount)}`,
    )
  }
  return parts.map((text) => `${label}：${text}`)
}

const coverageHint = computed(() => {
  const parts = [
    ..._hintParts(coverage.value, '整体数据', PRODUCT_REPORT_MAX_DAYS),
    ..._hintParts(materialCoverage.value, '视频素材', MAX_PERIOD_LOOKBACK_DAYS),
  ]
  if (!parts.length) return null
  const hasFailed =
    (coverage.value.failedDates || []).length +
      (materialCoverage.value.failedDates || []).length >
    0
  const hasIncomplete = hasFailed || pendingCount.value > 0
  return {
    type: hasIncomplete ? 'warning' : 'success',
    title: hasIncomplete
      ? '当前汇总不完整：历史数据补采中'
      : '历史数据补采结果',
    description: parts.join('；'),
  }
})

let pollTimer = null
const stopPoll = () => {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

const pollBackfill = () => {
  stopPoll()
  if (!pendingCount.value) return
  pollTimer = setTimeout(async () => {
    pollTimer = null
    await load()
    pollBackfill()
  }, 8000)
}

watch(pendingCount, () => pollBackfill())
onMounted(() => {
  loadAlerts()
  alertTimer = setInterval(loadAlerts, 5 * 60 * 1000)
})
onUnmounted(() => {
  stopPoll()
  if (alertTimer) {
    clearInterval(alertTimer)
    alertTimer = null
  }
})
</script>

<style scoped>
.page__alert {
  margin-bottom: 14px;
}

.page__actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.alert-drawer__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.alert-drawer__empty {
  padding: 24px 0;
  text-align: center;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.alert-card {
  margin-bottom: 12px;
  padding: 12px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: 8px;
}

.alert-card--unread {
  border-color: var(--el-color-primary);
}

.alert-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.alert-card__title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.alert-card__message {
  margin: 8px 0;
  font-size: 13px;
}

.alert-card__diff {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.catalog-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  padding: 10px 16px;
  margin-bottom: 14px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.catalog-bar__group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.catalog-bar__group--grow {
  flex: 1;
  min-width: 260px;
  justify-content: flex-end;
}

.catalog-bar__label {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.catalog-bar__select {
  width: 190px;
}

.catalog-bar__search {
  max-width: 300px;
}

.baseline-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  margin-bottom: 14px;
  font-size: 12px;
  color: var(--qc-ink-2);
  background: #f0f9eb;
  border: 1px solid #d8efc8;
  border-radius: var(--qc-radius);
}

.baseline-bar__text {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  line-height: 1.6;
}

.baseline-note {
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.baseline-direction {
  margin-left: 4px;
  color: var(--qc-ink-3);
}

.baseline-detail {
  padding: 6px 12px 10px;
}

.baseline-detail__empty {
  padding: 6px 0;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.catalog-pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 14px;
  border-top: 1px solid var(--qc-line);
}
</style>
