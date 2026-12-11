<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">经营分析</h1>
        <p class="page__subtitle">
          统计周期 {{ overview.periodLabel || '-' }}
          <span v-if="overview.startDate">
            （{{ overview.startDate }} ~ {{ overview.endDate }}）
          </span>
          <el-tag
            v-if="overview.isIntraday"
            type="warning"
            effect="plain"
            size="small"
            round
            class="page__intraday"
          >
            含今日盘中值
          </el-tag>
          ·
          <span :class="{ 'page__sync-stale': lastSyncStale }">数据截至 {{ lastSyncText }}</span>
          （{{ syncScopeText }}）
          <el-tag
            v-if="syncIncomplete"
            type="warning"
            effect="plain"
            size="small"
            round
            class="page__sync-pending"
          >
            数据为上一轮（{{ lastSyncText }}），正在同步
          </el-tag>
          · {{ countdownText }} · {{ pollingText }} ·
          {{ accountStore.isAll ? '全部账户汇总' : accountStore.currentLabel }} ·
          直播 / 商品 / 合计三视图各自独立，合计只展示可加指标
        </p>
      </div>
      <div class="flex-between">
        <el-tag v-if="scopeIsSingle" type="primary" effect="plain" round>
          {{ accountStore.currentAccount?.authStatus === 'pending' ? '无权限账户' : '单账户视角' }}
        </el-tag>
        <RefreshControl
          :advertiser-ids="scopeParam"
          :start-date="overview.startDate"
          :end-date="overview.endDate"
          :domains="['account', 'plan']"
          @done="load"
        />
      </div>
    </div>

    <div class="scope-bar">
      <div class="scope-bar__group">
        <span class="scope-bar__label">统计周期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          @change="onDateRangeChange"
        />
      </div>
      <div class="scope-bar__group">
        <span class="scope-bar__label">成本口径</span>
        <el-radio-group v-model="view" size="small">
          <el-radio-button v-for="item in PROMOTION_SCOPES" :key="item.value" :value="item.value">
            {{ item.label }}
          </el-radio-button>
        </el-radio-group>
      </div>
      <div class="scope-bar__group">
        <span class="scope-bar__label">趋势粒度</span>
        <el-radio-group v-model="granularity" size="small">
          <el-radio-button value="day">按日</el-radio-button>
          <el-radio-button value="hour" :disabled="!supportsHourly">按小时</el-radio-button>
        </el-radio-group>
        <el-tooltip
          v-if="!supportsHourly"
          content="全域推广报表接口无 time_granularity 参数，真实数据只有日粒度"
          placement="top"
        >
          <span class="scope-bar__note">小时粒度仅模拟源可用</span>
        </el-tooltip>
      </div>
      <span class="scope-bar__note scope-bar__note--fill">
        <template v-if="view === 'total'">
          账户综合成本（含达人佣金）= 乘方计划综合成本（推直播间 + 推商品）+ 品牌投放消耗；品牌投放单独成列，
          取不到时显示「—」并标注原因，不影响合计视图
        </template>
        <template v-else>
          投放状态取 uni_promotion/list 官方 status 原文，仅「关联直播间未开播」表达开播情况，其余状态不推断开播；
          成本为综合成本（含达人佣金），ROI 为 1h净成交综合ROI（分母含达人佣金）
        </template>
      </span>
    </div>

    <el-alert
      v-if="errorMessage"
      class="page__alert"
      type="warning"
      :closable="false"
      show-icon
      title="本次刷新失败，页面保留的是上一次成功的数据"
      :description="`${errorMessage}。可点右上角「刷新」重试；若持续失败，请把该提示发给技术支持。`"
    />

    <el-alert
      v-if="accountStore.currentAccount?.authStatus === 'pending'"
      class="page__alert"
      type="error"
      :closable="false"
      show-icon
      title="该账户当前无接口权限（code=40002）"
      description="已占位展示，不参与汇总与批量调控；需业务方补充授权后才会拉取数据。这与「有权限但当天没投」、以及「接口返回成功但消耗为 0」是三种不同情况。"
    />

    <el-alert
      v-if="overview.periodNotice"
      class="page__alert"
      type="warning"
      :closable="false"
      show-icon
      title="统计周期已按接口限制调整"
      :description="overview.periodNotice"
    />

    <el-alert
      v-if="view === 'total' && overview.summary?.brandUnavailableCount"
      class="page__alert"
      type="warning"
      :closable="false"
      show-icon
      title="品牌投放消耗暂不可用，合计视图仍可正常查看"
      :description="`${overview.summary.brandError || '品牌投放报表未返回可用数据'}。品牌投放列已显示「—」，乘方计划成本与成交指标不受影响；账户综合成本需等品牌数据恢复后计算。`"
    />

    <SummaryCards :summary="overview.summary" :view="view" class="summary-block" />

    <div class="dash-grid">
      <section class="panel">
        <div class="panel__head">
          <h2 class="panel__title">{{ metricMeta.title }}趋势</h2>
          <span class="muted" style="font-size: 12px">
            {{ granularity === 'day' ? '近 7 天累计（固定窗口）' : '当日累计（固定窗口）' }}
            {{ metricMeta.prefix }}{{ metricMeta.value }} · {{ PROMOTION_SCOPE_LABEL[view] }}
          </span>
        </div>
        <div class="panel__body">
          <TrendChart
            v-model:metric="metric"
            :points="trend.points"
            :accounts="trend.accounts"
            :buckets="trend.buckets"
            :granularity="granularity"
            :scope-id="scopeParam"
            :loading="loading"
          />
        </div>
      </section>

      <section class="panel">
        <div class="panel__head">
          <h2 class="panel__title">异常提示</h2>
          <span class="tag-soft">{{ alerts.length }} 项</span>
        </div>
        <div class="panel__body">
          <AlertPanel :alerts="alerts" />
        </div>
      </section>
    </div>

    <section class="panel accounts-block">
      <div class="panel__head">
        <h2 class="panel__title">账户列表</h2>
        <span class="muted" style="font-size: 12px">点击行或「计划下钻」查看计划明细</span>
      </div>
      <AccountTable
        v-loading="loading"
        :accounts="overview.accounts"
        :view="view"
        @drill="openDrawer"
        @materials="openMaterialDrawer"
      />
    </section>

    <CreativeRankPanel />

    <AccountPlansDrawer v-model="drawerVisible" :account="activeAccount" />
    <MaterialRankDrawer v-model="materialVisible" :account="materialAccount" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'

import DateRangePicker from '@/components/common/DateRangePicker.vue'
import RefreshControl from '@/components/common/RefreshControl.vue'
import CreativeRankPanel from '@/components/creative/CreativeRankPanel.vue'
import AccountPlansDrawer from '@/components/dashboard/AccountPlansDrawer.vue'
import AccountTable from '@/components/dashboard/AccountTable.vue'
import AlertPanel from '@/components/dashboard/AlertPanel.vue'
import MaterialRankDrawer from '@/components/dashboard/MaterialRankDrawer.vue'
import SummaryCards from '@/components/dashboard/SummaryCards.vue'
import TrendChart from '@/components/dashboard/TrendChart.vue'
import { useDashboardData } from '@/composables/useDashboardData'
import { PROMOTION_SCOPES, PROMOTION_SCOPE_LABEL } from '@/constants'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { useAccountStore } from '@/stores/account'
import { formatMoney, formatRoi, formatUtcDateTime } from '@/utils/format'

const accountStore = useAccountStore()
const {
  overview,
  trend,
  alerts,
  loading,
  errorMessage,
  load,
  polling,
  countdown,
  nowTick,
  scopeParam,
  view,
  granularity,
  supportsHourly,
  period,
  customRange,
} = useDashboardData()

// 日期口径统一由共享的 DateRangePicker 下发：快捷口径直接切 period，
// 手动选择的区间落到 customRange，再由 useDashboardData 组装请求参数
const onDateRangeChange = ({ period: nextPeriod, startDate, endDate }) => {
  if (nextPeriod === 'custom') {
    customRange.value = [startDate, endDate]
  }
  period.value = nextPeriod
}

const metric = ref('cost')
const drawerVisible = ref(false)
const activeAccount = ref(null)
const materialVisible = ref(false)
const materialAccount = ref(null)
const scopeIsSingle = computed(() => !accountStore.isAll)
// 只对在播账户拉报表，所以「在播 N 家」直接决定轮询间隔
const liveCount = computed(
  () => (overview.value.accounts || []).filter((item) => item.deliveryStatus === 'DELIVERY_OK').length,
)
const backoffCount = computed(() => Object.keys(polling.value.backoff || {}).length)
const lastSyncText = computed(() =>
  polling.value.oldestSyncedAt ? formatUtcDateTime(polling.value.oldestSyncedAt) : '—',
)
// 数据截至超过 15 分钟：标黄提醒，不再静默展示旧值
const lastSyncStale = computed(() => {
  const raw = polling.value.oldestSyncedAt
  if (!raw) return false
  const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(raw) ? raw : `${raw}Z`
  const ts = new Date(normalized).getTime()
  return Number.isFinite(ts) ? nowTick.value - ts > 15 * 60 * 1000 : false
})
// 首轮同步未完成：页面保留的是上一轮数据，必须显式提示
const syncIncomplete = computed(() => polling.value.syncComplete === false)
// 数据截至按最旧的在播账户算；没同步完就如实显示 N/M，不用最新账户时间冒充整体
const syncScopeText = computed(() => {
  const live = polling.value.liveCount || 0
  const synced = polling.value.syncedCount || 0
  if (!live) return '当前无在播账户'
  return polling.value.syncComplete
    ? `在播 ${live} 家已同步`
    : `已同步 ${synced}/${live} 家`
})
const countdownText = computed(() => {
  if (!liveCount.value) return '暂无在播账户，不拉报表'
  return countdown.value > 0 ? `下次刷新 ${countdown.value}s` : '本轮已到期'
})
const pollingText = computed(() => {
  const mode = polling.value.mode === 'manual' ? '手动高密度 1 分钟' : '常规 5 分钟均分'
  const backoff = backoffCount.value ? ` · 限流退避 ${backoffCount.value} 家` : ''
  return `${mode}（在播 ${liveCount.value} 家）${backoff}`
})
const trendTotal = computed(() => {
  const points = trend.value.points || []
  if (metric.value === 'revenue') {
    return points.reduce((sum, item) => sum + (item.revenue || 0), 0)
  }
  if (metric.value === 'roi') {
    const cost = points.reduce((sum, item) => sum + (item.cost || 0), 0)
    const settleReady = points.every(
      (item) => item.settleAmount !== null && item.settleAmount !== undefined,
    )
    const settle = points.reduce((sum, item) => sum + (item.settleAmount || 0), 0)
    return settleReady && cost > 0 ? settle / cost : 0
  }
  return points.reduce((sum, item) => sum + (item.cost || 0), 0)
})
const metricMeta = computed(() => {
  if (metric.value === 'revenue') {
    return { title: '成交', prefix: '¥', value: formatMoney(trendTotal.value) }
  }
  if (metric.value === 'roi') {
    return { title: NET_SETTLE_ROI_LABEL, prefix: '', value: formatRoi(trendTotal.value) }
  }
  return { title: '综合成本', prefix: '¥', value: formatMoney(trendTotal.value) }
})

const openDrawer = (row) => {
  activeAccount.value = row
  drawerVisible.value = true
}

const openMaterialDrawer = (row) => {
  if (row.deliveryStatus !== 'DELIVERY_OK') return
  materialAccount.value = row
  materialVisible.value = true
}
</script>

<style scoped>
.page__alert {
  margin-bottom: 16px;
}

.page__intraday {
  margin-left: 4px;
  vertical-align: 1px;
}

/* 数据截至超过 15 分钟：标黄提醒，避免把上一轮数值当成当前值 */
.page__sync-stale {
  color: var(--el-color-warning);
  font-weight: 600;
}

.page__sync-pending {
  margin: 0 4px;
  vertical-align: 1px;
}

/* 筛选栏：不再套白卡，用一条底边线挂在页头下方，和内容同处一张纸 */
.scope-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  padding: 2px 0 12px;
  margin-bottom: 16px;
  background: none;
  border: 0;
  border-bottom: 1px solid var(--qc-line);
  border-radius: 0;
  box-shadow: none;
}

.scope-bar__group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.scope-bar__label {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.scope-bar__note {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.scope-bar__note--fill {
  margin-left: auto;
}

.summary-block {
  margin-bottom: 16px;
}

.dash-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.75fr) minmax(320px, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}

.accounts-block {
  overflow: hidden;
}

@media (max-width: 1200px) {
  .dash-grid {
    grid-template-columns: 1fr;
  }
}
</style>
