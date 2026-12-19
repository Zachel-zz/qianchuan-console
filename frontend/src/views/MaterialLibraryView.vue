<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">素材库</h1>
        <p class="page__subtitle">
          统计周期 {{ windowInfo.periodLabel || '-' }}
          <span v-if="windowInfo.startDate">
            （{{ windowInfo.startDate }} ~ {{ windowInfo.endDate }}）
          </span>
          · {{ accountStore.currentLabel }} ·
          素材 → 计划 → 商品 / 直播间；所有指标仅统计视频素材（图片素材不纳入），
          推商品计划（plan_type=product）的素材消耗与成交即直接成交，消耗/成交/ROI 同基数。
          可切换「挂车短视频 / 非挂车短视频」，列表、汇总与分页均按筛选结果统计。
        </p>
        <p class="page__freshness" :class="{ 'page__freshness--stale': freshness.stale }">
          数据截至 {{ freshness.text }}
        </p>
      </div>
      <RefreshControl
        :advertiser-ids="accountStore.currentAccountId || 'all'"
        :start-date="windowInfo.startDate"
        :end-date="windowInfo.endDate"
        :domains="['material', 'product']"
        @done="load"
      />
    </div>

    <CaliberStatusBanner />

    <div class="catalog-bar">
      <div class="catalog-bar__group">
        <span class="catalog-bar__label">统计周期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          @change="onDateRangeChange"
        />
      </div>
      <div class="catalog-bar__group">
        <span class="catalog-bar__label">视频类型</span>
        <el-radio-group v-model="attached" size="small">
          <el-radio-button value="attached">挂车短视频</el-radio-button>
          <el-radio-button value="unattached">非挂车短视频</el-radio-button>
        </el-radio-group>
      </div>
      <div class="catalog-bar__group">
        <span class="catalog-bar__label">排序</span>
        <el-select v-model="sortBy" size="small" class="catalog-bar__select">
          <el-option label="综合成本从高到低" value="cost" />
          <el-option label="成交金额从高到低" value="gmv" />
          <el-option label="净成交金额从高到低" value="settle" />
          <el-option :label="`${NET_SETTLE_ROI_LABEL}从高到低`" value="roi" />
          <el-option label="eCPM 从高到低" value="ecpm" />
        </el-select>
      </div>
      <div class="catalog-bar__group">
        <span class="catalog-bar__label">eCPM 诊断</span>
        <el-button
          size="small"
          :type="ecpmFilter === 'highClickLowCvr' ? 'primary' : 'default'"
          @click="toggleEcpmFilter"
        >
          高点击低转化
        </el-button>
        <FieldHint :content="METRIC_HINTS.ecpmQuick" label="口径" />
      </div>
      <div class="catalog-bar__group catalog-bar__group--grow">
        <el-input
          v-model="keyword"
          size="small"
          clearable
          placeholder="搜索素材 ID / 素材名称 / 账户"
          class="catalog-bar__search"
          @keyup.enter="search"
          @clear="search"
        />
        <el-button size="small" type="primary" @click="search">查询</el-button>
        <el-button size="small" @click="resetFilters">重置</el-button>
        <el-upload
          class="catalog-bar__upload"
          :show-file-list="false"
          accept=".xlsx"
          :http-request="handleDoudianUpload"
        >
          <el-button size="small" :loading="doudianImporting">导入抖店周报</el-button>
        </el-upload>
        <FieldHint
          :content="METRIC_HINTS.doudianImport"
          label="抖店口径"
        />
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
      v-if="materialBaseline.applied || materialBaseline.freshDateCount"
      class="page__alert"
      type="info"
      :closable="false"
      show-icon
      title="素材数据口径"
      :description="baselineDescription"
    />

    <div class="catalog-summary">
      <div class="catalog-stat">
        <span class="catalog-stat__label">素材数</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.materials) }}</span>
      </div>
      <div class="catalog-stat">
        <FieldHint
          class="catalog-stat__label"
          :content="METRIC_HINTS.materialCost"
          label="综合成本"
        />
        <span class="catalog-stat__value">¥{{ formatMoney(summary.cost) }}</span>
      </div>
      <div v-if="attached !== 'unattached'" class="catalog-stat">
        <FieldHint
          class="catalog-stat__label"
          :content="METRIC_HINTS.videoCost"
          label="直接成交综合成本"
        />
        <span class="catalog-stat__value">¥{{ formatMoney(summary.directCost) }}</span>
      </div>
      <div class="catalog-stat">
        <FieldHint
          class="catalog-stat__label"
          :content="METRIC_HINTS.videoGmv"
          label="成交金额"
        />
        <span class="catalog-stat__value">¥{{ formatMoney(summary.gmv) }}</span>
      </div>
      <div class="catalog-stat">
        <FieldHint
          class="catalog-stat__label"
          :content="METRIC_HINTS.videoSettle"
          label="净成交金额"
        />
        <span class="catalog-stat__value">¥{{ formatMoney(summary.settleAmount) }}</span>
      </div>
      <div class="catalog-stat">
        <FieldHint
          class="catalog-stat__label"
          :content="METRIC_HINTS.roiNet"
          :label="NET_SETTLE_ROI_LABEL"
        />
        <span class="catalog-stat__value">{{ formatRoi(summary.roi) }}</span>
      </div>
      <div class="catalog-stat">
        <FieldHint
          class="catalog-stat__label"
          :content="METRIC_HINTS.ecpm"
          label="eCPM"
        />
        <span class="catalog-stat__value">{{ formatMoneyOptional(summary.ecpm) }}</span>
        <span class="catalog-stat__sub">
          覆盖消耗 {{ formatMoneyOptional(summary.ecpmCoveredCost) }}
        </span>
      </div>
      <div class="catalog-stat">
        <span class="catalog-stat__label">直接成交素材</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.directMaterials) }}</span>
      </div>
      <div class="catalog-stat">
        <span class="catalog-stat__label">有挂车素材</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.withProduct) }}</span>
      </div>
    </div>

    <p v-if="ecpmBaseline.materials" class="catalog-note">
      eCPM = 出价 × CTR × CVR × 1000。当期素材 CTR 中位数
      {{ formatPercentValue(ecpmBaseline.ctr) }}（{{ ecpmBaseline.ctrSamples }} 条可算）、CVR 中位数
      {{ formatPercentValue(ecpmBaseline.cvr) }}（有成交素材 {{ ecpmBaseline.cvrSamples }} 条）、eCPM 中位数
      {{ formatMoneyOptional(ecpmBaseline.ecpm) }}（{{ ecpmBaseline.ecpmSamples }} 条可算）；
      <template v-if="ecpmFilter === 'highClickLowCvr'">
        已筛出 {{ total }} 条「高点击低转化」素材（CTR 高于中位数且 CVR 低于中位数），可直接下调出价或换承接话术。
      </template>
      <template v-else>中位数按当前账户、时间范围、挂车筛选后的全部素材计。</template>
    </p>

    <section class="panel">
      <div class="panel__head">
        <h2 class="panel__title">素材明细</h2>
        <span class="muted" style="font-size: 12px">
          展开行查看素材 → 计划 → 商品 / 直播间完整归因链路
        </span>
      </div>
      <MaterialLibraryTable :rows="data.items || []" :loading="loading" :attached="attached" />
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
import { computed, ref } from 'vue'

import DateRangePicker from '@/components/common/DateRangePicker.vue'
import CaliberStatusBanner from '@/components/common/CaliberStatusBanner.vue'
import MaterialLibraryTable from '@/components/catalog/MaterialLibraryTable.vue'
import FieldHint from '@/components/catalog/FieldHint.vue'
import RefreshControl from '@/components/common/RefreshControl.vue'
import { ElMessage } from 'element-plus'
import { fetchMaterialLibrary, importDoudianWorkbook } from '@/api/modules/ops'
import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { useCatalogLibrary } from '@/composables/useCatalogLibrary'
import { useAccountStore } from '@/stores/account'
import { formatMoney, formatMoneyOptional, formatNumber, formatPercentValue, formatRoi } from '@/utils/format'

const accountStore = useAccountStore()
const {
  period,
  customRange,
  keyword,
  sortBy,
  attached,
  ecpmFilter,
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
} = useCatalogLibrary(fetchMaterialLibrary, { pageSize: 10 })

const summary = computed(() => data.value.summary || {})
// eCPM 诊断基线：当期素材的 CTR / CVR / eCPM 中位数（快筛前后不变）
const ecpmBaseline = computed(() => data.value.ecpmBaseline || {})
// 高点击低转化开关：请求参数变化由 useCatalogLibrary 的 watch 触发重新加载
const toggleEcpmFilter = () => {
  ecpmFilter.value = ecpmFilter.value === 'highClickLowCvr' ? 'all' : 'highClickLowCvr'
}

// 抖店周报导入：5 种表按表头自动识别，同账户同周期重复导入整段覆盖
const doudianImporting = ref(false)
const handleDoudianUpload = async ({ file }) => {
  const advertiserId = accountStore.currentAccountId?.[0]
  if (!advertiserId) {
    ElMessage.warning('请先选择一个账户')
    return
  }
  doudianImporting.value = true
  try {
    const res = await importDoudianWorkbook(file, advertiserId)
    const info = res?.data ?? res
    const kindLabel = {
      shop_carrier: '店铺×类目×载体',
      product_carrier: '商品×载体',
      room_product: '直播间×商品场次',
      video_cart: '挂车短视频',
      video_nocart: '非挂车短视频',
    }[info?.kind] || info?.kind || ''
    ElMessage.success(`已导入抖店「${kindLabel}」${info?.inserted ?? 0} 行（${(info?.period || []).join(' ~ ')}）`)
    await load()
  } catch (err) {
    ElMessage.error(err?.response?.data?.detail || err?.message || '抖店周报导入失败')
  } finally {
    doudianImporting.value = false
  }
}
const windowInfo = computed(() => data.value.window || {})
const materialBaseline = computed(() => data.value.materialBaseline || {})
const baselineDescription = computed(() => {
  const info = materialBaseline.value
  if (!info.applied && !info.freshDateCount) return ''
  const sources = Object.entries(info.sourceCounts || {})
    .map(([key, days]) => `${key === 'quanyu' ? '全域（历史）' : '乘方'} ${days} 天`)
    .join('、')
  const range = info.dateCount
    ? `${info.startDate} ~ ${info.endDate}，共 ${info.dateCount} 天导出基准`
    : ''
  const prefix = [range, sources ? `（${sources}）` : ''].join('')
  return `${prefix}${prefix ? '。' : ''}${info.note || ''}`
})
</script>

<style scoped>
.page__alert {
  margin-bottom: 14px;
}

.catalog-bar {
  display: flex;  flex-wrap: wrap;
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

.catalog-summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 1px;
  margin-bottom: 14px;
  background: var(--qc-line);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  overflow: hidden;
}

.catalog-stat {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 10px 14px;
  text-align: center;
  background: var(--qc-card);
}

.catalog-stat__label {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.catalog-stat__value {
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}

.catalog-stat__sub {
  font-size: 10.5px;
  color: var(--qc-ink-3);
}

/* eCPM 中位数与快筛说明：贴着汇总条，不抢主数据视觉 */
.catalog-note {
  margin: -4px 0 14px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.catalog-pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 14px;
  border-top: 1px solid var(--qc-line);
}
</style>
