<template>
  <div class="product-control">
    <div class="product-control__bar">
      <div class="product-control__group">
        <span class="product-control__label">统计周期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          :max-span-days="PRODUCT_REPORT_MAX_LOOKBACK_DAYS"
          :min-date="minSelectableDate"
          :min-date-hint="`推商品报表仅支持近 ${PRODUCT_REPORT_MAX_LOOKBACK_DAYS} 天数据`"
          @change="onDateRangeChange"
        />
      </div>
      <span class="product-control__freshness" :class="{ 'is-stale': freshness.stale }">
        数据截至 {{ freshness.text }}
      </span>
      <el-button size="small" @click="reloadAll">刷新</el-button>
    </div>

    <!-- 与商品库同一组件、同一数据源、同一口径 -->
    <CatalogSummary :summary="summary" />

    <div class="product-control__views" role="tablist" aria-label="商品追投视图">
      <button
        v-for="item in VIEWS"
        :key="item.key"
        type="button"
        role="tab"
        class="product-control__view"
        :class="{ 'is-active': view === item.key }"
        :aria-selected="view === item.key"
        @click="view = item.key"
      >
        {{ item.title }}
      </button>
    </div>

    <template v-if="view === 'product'">
      <section class="panel">
        <div class="panel__head">
          <h2 class="panel__title">商品视图</h2>
          <span class="muted" style="font-size: 12px; margin-right: auto">
            与商品库同一份数据 · 共 {{ formatNumber(total) }} 个商品
          </span>
          <el-button
            size="small"
            type="primary"
            class="pc-new-plan"
            :disabled="!selectedProducts.length"
            @click="openCreatePlan"
          >
            新建计划{{ selectedProducts.length ? `（${selectedProducts.length}）` : '' }}
          </el-button>
        </div>
        <div class="product-control__filters">
          <el-input
            v-model="keyword"
            size="small"
            clearable
            placeholder="搜索商品 ID / 商品名称"
            class="product-control__search"
            @keyup.enter="search"
            @clear="search"
          />
          <el-select v-model="planType" size="small" style="width: 140px">
            <el-option label="全部计划类型" value="all" />
            <el-option label="商品自选" value="self" />
            <el-option label="全店托管" value="full" />
          </el-select>
          <el-select v-model="hasCost" size="small" style="width: 130px">
            <el-option label="全部消耗" value="all" />
            <el-option label="有消耗" value="has_cost" />
            <el-option label="无消耗" value="no_cost" />
          </el-select>
          <el-checkbox v-model="availableOnly" size="small">只看可投商品</el-checkbox>
          <el-checkbox v-model="runGoodOnly" size="small">只看跑量优选商品</el-checkbox>
          <el-button size="small" @click="resetFilters">重置</el-button>
        </div>
        <!-- 照搬商品库表格：同一数据源、同一口径，含展开下钻（商品投产口径 + 挂车短视频投放数据） -->
        <ProductLibraryTable
          :rows="data.items || []"
          :loading="loading"
          selectable
          @selection-change="onProductSelectionChange"
        />
        <div class="product-control__pager">
          <el-pagination
            :current-page="page"
            :page-size="pageSize"
            :total="total"
            :page-sizes="[20, 50, 100, 200]"
            layout="total, sizes, prev, pager, next"
            background
            @current-change="onPageChange"
            @size-change="onSizeChange"
          />
        </div>
      </section>
    </template>

    <template v-else>
      <div class="product-control__slices" role="tablist" aria-label="计划视图切片">
        <button
          v-for="item in PLAN_SLICES"
          :key="item.key"
          type="button"
          role="tab"
          class="product-control__slice"
          :class="{ 'is-active': planSlice === item.key }"
          :aria-selected="planSlice === item.key"
          @click="planSlice = item.key"
        >
          {{ item.title }}
        </button>
        <span class="product-control__freshness" :class="{ 'is-stale': planFreshness.stale }">
          计划数据截至 {{ planFreshness.text }}
        </span>
      </div>

      <div class="product-control__filters">
        <el-input
          v-model="planKeyword"
          size="small"
          clearable
          placeholder="搜索计划名称 / 计划ID"
          class="product-control__search"
          @keyup.enter="loadPlans()"
          @clear="loadPlans()"
        />
        <el-select v-model="planHavingCost" size="small" style="width: 120px" @change="loadPlans()">
          <el-option label="全部消耗" value="ALL" />
          <el-option label="有消耗" value="YES" />
          <el-option label="无消耗" value="NO" />
        </el-select>
        <el-select v-model="planStatus" size="small" style="width: 150px" @change="loadPlans()">
          <el-option label="全部状态" value="ALL" />
          <el-option label="投放中" value="DELIVERY_OK" />
          <el-option label="已暂停" value="DISABLE" />
          <el-option label="新建审核中" value="AUDIT" />
          <el-option label="修改审核中" value="REAUDIT" />
          <el-option label="审核不通过" value="OFFLINE_AUDIT" />
          <el-option label="已完成" value="TIME_DONE" />
          <el-option label="已删除" value="DELETED" />
          <el-option label="余额不足" value="OFFLINE_BALANCE" />
          <el-option label="系统暂停" value="SYSTEM_DISABLE" />
          <el-option label="冻结" value="FROZEN" />
        </el-select>
        <el-button size="small" @click="resetPlanFilters">重置</el-button>
      </div>

      <div v-if="planData.planListError" class="product-control__notice">
        {{ planData.planListError }}，以下仅展示本地已落库计划。
      </div>

      <div class="product-control__plan-layout">
        <section class="panel product-control__plan-table">
          <div class="panel__head">
            <h2 class="panel__title">
              {{ planSlice === 'self' ? '商品自选计划' : '全店托管计划' }}
            </h2>
            <span class="muted" style="font-size: 12px">
              共 {{ slicePlans.length }} 条 · 全店托管与来源未知计划只读，接口层同样拒绝调控
            </span>
          </div>

          <div v-if="planSlice === 'full'" class="pc-agc">
            <div class="pc-agc__text">
              <strong>AGC 自动创意</strong>
              <span>
                全店托管由系统自动生成创意，计划与调控均只读；如需补充素材，请前往千川后台操作。
              </span>
            </div>
            <el-button size="small" disabled title="全店托管只读，请在千川后台补充素材">
              添加更多素材
            </el-button>
          </div>

          <el-table
            v-loading="planLoading"
            :data="slicePlans"
            row-key="planId"
            size="small"
            border
            max-height="560"
            empty-text="所选周期内没有计划"
          >
            <el-table-column label="计划" min-width="220" fixed>
              <template #default="{ row }">
                <div class="pc-plan__name">{{ row.name || '未命名计划' }}</div>
                <div class="pc-plan__sub mono">ID {{ row.planId }}</div>
              </template>
            </el-table-column>
            <el-table-column label="包邮" width="78" align="center">
              <template #header>
                <FieldHint content="千川商品计划接口未返回包邮字段" label="包邮" />
              </template>
              <template #default>未知</template>
            </el-table-column>
            <el-table-column label="抖音号" width="96" align="center">
              <template #header>
                <FieldHint content="千川商品计划接口未返回抖音号字段" label="抖音号" />
              </template>
              <template #default>未知</template>
            </el-table-column>
            <el-table-column label="素材数" width="82" align="center">
              <template #default="{ row }">{{ formatNumber(row.materialCount) }}</template>
            </el-table-column>
            <el-table-column label="投放状态" width="100" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="row.statusType || 'info'" effect="plain">
                  {{ row.statusLabel || '未知' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="投放设置" min-width="184">
              <template #default="{ row }">
                <div class="pc-plan__setting">
                  日预算 <b>¥{{ formatMoney(row.budget) }}</b>
                </div>
                <div class="pc-plan__setting">
                  综合ROI目标 <b>{{ row.roiGoal == null ? '未知' : row.roiGoal }}</b>
                </div>
                <div class="pc-plan__setting muted">
                  投放优化周期
                  <el-tooltip content="千川商品计划接口未返回投放优化周期" placement="top">
                    <span>未知</span>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="营销服务" min-width="220">
              <template #default="{ row }">
                <div class="pc-plan__services">
                  <el-button
                    link
                    type="primary"
                    :disabled="!row.controllable"
                    :title="row.controllable ? '' : row.blockedReason"
                    @click="emit('oneclick-plan', row)"
                  >
                    一键起量
                  </el-button>
                  <el-button
                    link
                    type="success"
                    :disabled="!row.controllable"
                    :title="row.controllable ? '' : row.blockedReason"
                    @click="emit('boost-plan', row)"
                  >
                    素材追投
                  </el-button>
                  <el-tooltip content="千川商品计划接口未返回搜索抢首屏状态" placement="top">
                    <span class="pc-plan__unknown">搜索抢首屏 未知</span>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="调控工具" width="152" align="center">
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  :disabled="!row.controllable"
                  :title="row.controllable ? '' : row.blockedReason"
                  @click="emit('edit-plan', row)"
                >
                  编辑
                </el-button>
                <el-button link @click="openLog(row)">日志</el-button>
                <el-tooltip content="计划删除接口未接入，请在千川后台操作" placement="top">
                  <span><el-button link disabled>删除</el-button></span>
                </el-tooltip>
              </template>
            </el-table-column>
            <el-table-column label="投放类型" width="104" align="center">
              <template #default="{ row }">
                <el-tooltip
                  v-if="row.blockedReason"
                  :content="row.blockedReason"
                  placement="top"
                >
                  <el-tag size="small" :type="row.planType === 'full' ? 'warning' : 'info'" effect="plain">
                    {{ row.planTypeLabel }}
                  </el-tag>
                </el-tooltip>
                <el-tag v-else size="small" type="success" effect="plain">
                  {{ row.planTypeLabel }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column :label="NET_SETTLE_ROI_LABEL" width="136" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.roiNet" :label="NET_SETTLE_ROI_LABEL" />
              </template>
              <template #default="{ row }">{{ formatRoi(row.metrics?.roi) }}</template>
            </el-table-column>
            <el-table-column label="1h 净成交金额" width="132" align="right">
              <template #header>
                <FieldHint :content="METRIC_HINTS.settle1h" label="1h 净成交金额" />
              </template>
              <template #default="{ row }">
                <span class="num">¥{{ formatMoney(row.metrics?.settleAmount) }}</span>
              </template>
            </el-table-column>
          </el-table>
        </section>

        <aside class="panel product-control__plan-config">
          <div class="panel__head">
            <h2 class="panel__title">2. 计划调控</h2>
          </div>
          <div class="panel__body">
            <slot name="config">
              <p class="muted">点击商品自选计划的「编辑」，在此调整预算、出价、ROI目标或开关计划。</p>
            </slot>
          </div>
        </aside>
      </div>

      <slot name="tasks" />
    </template>

    <el-dialog v-model="logVisible" :title="`调控日志 · ${logPlan?.name || logPlan?.planId || ''}`" width="980px">
      <ControlTaskTable
        v-if="logVisible && logPlan"
        :key="logPlan.planId"
        :advertiser-id="accountStore.currentAccountId"
        :plan-id="logPlan.planId"
        marketing-goal="VIDEO_PROM_GOODS"
      />
    </el-dialog>

    <el-dialog v-model="createPlanVisible" title="新建商品推广计划" width="560px">
      <div v-loading="createPlanLoading">
        <p class="pc-new-plan__summary">
          已选 <b>{{ selectedProducts.length }}</b> 个商品投放
          （单计划 1~30 个商品，预留批量选品）
        </p>
        <el-form label-width="96px" size="small">
          <el-form-item label="计划名称">
            <el-input v-model="createPlanForm.name" placeholder="选填，1~100 字符" />
          </el-form-item>
          <el-form-item label="抖音号">
            <el-input v-model="createPlanForm.awemeId" placeholder="选填，有号商家必填" />
          </el-form-item>
          <el-form-item label="出价方式">
            <el-radio-group v-model="createPlanForm.smartBidType">
              <el-radio-button value="SMART_BID_CONSERVATIVE">放量投放</el-radio-button>
              <el-radio-button value="SMART_BID_CUSTOM">控成本投放</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="日预算">
            <el-input-number
              v-model="createPlanForm.budget"
              :min="0"
              :precision="2"
              :step="100"
              placeholder="选填，0 或留空为不限"
            />
          </el-form-item>
          <el-form-item
            v-if="createPlanForm.smartBidType === 'SMART_BID_CUSTOM'"
            label="支付ROI目标"
          >
            <el-input-number
              v-model="createPlanForm.roi2Goal"
              :min="0.01"
              :precision="2"
              :step="0.1"
              placeholder="控成本投放必填"
            />
          </el-form-item>
        </el-form>
      </div>
      <template #footer>
        <el-button size="small" @click="createPlanVisible = false">取消</el-button>
        <el-button
          size="small"
          type="primary"
          :loading="createPlanLoading"
          @click="submitCreatePlan"
        >
          创建计划
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import CatalogSummary from '@/components/catalog/CatalogSummary.vue'
import ProductLibraryTable from '@/components/catalog/ProductLibraryTable.vue'
import ControlTaskTable from '@/components/batch/ControlTaskTable.vue'
import DateRangePicker from '@/components/common/DateRangePicker.vue'
import FieldHint from '@/components/catalog/FieldHint.vue'
import { PRODUCT_REPORT_MAX_LOOKBACK_DAYS } from '@/constants'
import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { useCatalogLibrary } from '@/composables/useCatalogLibrary'
import { useAccountStore } from '@/stores/account'
import { createProductPlan, fetchProductLibrary } from '@/api/modules/ops'
import { fetchProductPlans } from '@/api/modules/batch'
import {
  addDays,
  formatDate,
  resolvePresetRange,
  todayOf,
} from '@/utils/dateRange'
import { formatMoney, formatNumber, formatRoi, formatUtcDateTime } from '@/utils/format'

const emit = defineEmits(['edit-plan', 'oneclick-plan', 'boost-plan'])

const VIEWS = [
  { key: 'product', title: '商品视图' },
  { key: 'plan', title: '计划视图' },
]
const PLAN_SLICES = [
  { key: 'self', title: '商品自选' },
  { key: 'full', title: '全店托管' },
]
const FRESHNESS_LABELS = { fresh: '数据新鲜', stale: '数据已过期', empty: '无数据' }

const accountStore = useAccountStore()
const view = ref('product')
const planSlice = ref('self')
const minSelectableDate = formatDate(
  addDays(todayOf(), -PRODUCT_REPORT_MAX_LOOKBACK_DAYS),
)

const {
  period,
  customRange,
  keyword,
  planType,
  hasCost,
  availableOnly,
  runGoodOnly,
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
} = useCatalogLibrary(fetchProductLibrary)

const summary = computed(() => data.value.summary || {})

const planData = ref({ plans: [], planListError: '', asOf: null, dataStatus: '' })
const planLoading = ref(false)
let planRequestSeq = 0
// 计划视图筛选：关键词（计划名称/ID）、有无消耗、计划状态
const planKeyword = ref('')
const planHavingCost = ref('ALL')
const planStatus = ref('ALL')

const planRange = computed(() => {
  if (period.value === 'custom' && customRange.value?.length === 2) {
    return customRange.value
  }
  return resolvePresetRange(period.value) || resolvePresetRange('today')
})

const planFreshness = computed(() => {
  const asOf = planData.value.asOf
  const status = planData.value.dataStatus || ''
  const label = FRESHNESS_LABELS[status] || ''
  if (!asOf) {
    return {
      text: status === 'empty' ? '无数据' : '暂无同步记录',
      stale: status !== 'fresh',
    }
  }
  return {
    text: `${formatUtcDateTime(asOf)}${label ? `（${label}）` : ''}`,
    stale: status !== 'fresh',
  }
})

const slicePlans = computed(() => {
  const plans = planData.value.plans || []
  if (planSlice.value === 'full') {
    return plans.filter((item) => item.planType === 'full')
  }
  // 来源未知的计划放入商品自选切片，但保持只读，避免被误当成可调控
  return plans.filter((item) => item.planType !== 'full')
})

const loadPlans = async (refresh = false) => {
  const advertiserId = accountStore.currentAccountId
  const range = planRange.value
  if (!advertiserId || !range?.length) return
  const seq = ++planRequestSeq
  planLoading.value = true
  try {
    const result = await fetchProductPlans({
      advertiserId,
      startDate: range[0],
      endDate: range[1],
      keyword: planKeyword.value.trim(),
      havingCost: planHavingCost.value,
      status: planStatus.value,
      ...(refresh ? { refresh: true } : {}),
    })
    if (seq !== planRequestSeq) return
    planData.value = result || { plans: [] }
  } catch (error) {
    if (seq !== planRequestSeq) return
    ElMessage.warning(`计划视图加载失败，已保留上次数据：${error?.message || '未知错误'}`)
  } finally {
    if (seq === planRequestSeq) planLoading.value = false
  }
}

const resetPlanFilters = () => {
  planKeyword.value = ''
  planHavingCost.value = 'ALL'
  planStatus.value = 'ALL'
  loadPlans()
}

const reloadAll = () => {
  load()
  if (view.value === 'plan') loadPlans()
}

// 新建商品推广计划：勾选商品后弹出，预留后续批量选品能力
const createPlanVisible = ref(false)
const createPlanLoading = ref(false)
const selectedProducts = ref([])
const createPlanForm = reactive({
  name: '',
  awemeId: '',
  smartBidType: 'SMART_BID_CONSERVATIVE',
  roi2Goal: null,
  budget: null,
})

const onProductSelectionChange = (rows) => {
  selectedProducts.value = rows
}

const openCreatePlan = () => {
  if (!selectedProducts.value.length) {
    ElMessage.warning('请先在商品视图勾选要投放的商品')
    return
  }
  createPlanForm.name = ''
  createPlanForm.awemeId = ''
  createPlanForm.smartBidType = 'SMART_BID_CONSERVATIVE'
  createPlanForm.roi2Goal = null
  createPlanForm.budget = null
  createPlanVisible.value = true
}

const submitCreatePlan = async () => {
  if (!selectedProducts.value.length) return
  if (createPlanForm.smartBidType === 'SMART_BID_CUSTOM' && !createPlanForm.roi2Goal) {
    ElMessage.warning('控成本投放需填写 ROI 目标')
    return
  }
  createPlanLoading.value = true
  try {
    const deliverySetting = { smart_bid_type: createPlanForm.smartBidType }
    if (createPlanForm.budget != null) {
      deliverySetting.budget = Number(createPlanForm.budget)
    }
    if (createPlanForm.smartBidType === 'SMART_BID_CUSTOM' && createPlanForm.roi2Goal != null) {
      deliverySetting.roi2_goal = Number(createPlanForm.roi2Goal)
    }
    const result = await createProductPlan(
      {
        advertiserId: accountStore.currentAccountId,
        productIds: selectedProducts.value.map((row) => String(row.productId)),
        awemeId: createPlanForm.awemeId,
        name: createPlanForm.name,
        deliverySetting,
      },
      { silent: true },
    )
    ElMessage.success(result?.message || '已创建商品推广计划')
    createPlanVisible.value = false
    selectedProducts.value = []
    load()
  } catch (err) {
    ElMessage.error(err?.message || '创建失败')
  } finally {
    createPlanLoading.value = false
  }
}

const logVisible = ref(false)
const logPlan = ref(null)
const openLog = (row) => {
  logPlan.value = row
  logVisible.value = true
}

watch(
  [view, () => accountStore.currentAccountId, period, customRange],
  () => {
    if (view.value === 'plan') loadPlans()
  },
  { immediate: true },
)

defineExpose({ reloadPlans: loadPlans })
</script>

<style scoped>
.product-control__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
  margin-bottom: 14px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.product-control__group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.product-control__filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 10px 16px;
  margin-bottom: 12px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.product-control__search {
  width: 240px;
}

.pc-new-plan__summary {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--qc-ink-2);
}

.product-control__label {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.product-control__freshness {
  margin-left: auto;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.product-control__freshness.is-stale {
  color: var(--qc-warning);
}

.product-control__views {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 14px;
  padding: 4px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.product-control__view,
.product-control__slice {
  flex: 0 0 auto;
  padding: 7px 18px;
  border: 1px solid transparent;
  border-radius: var(--qc-radius-sm);
  background: transparent;
  color: var(--qc-ink-2);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.product-control__view:hover,
.product-control__slice:hover {
  background: var(--qc-card);
  color: var(--qc-ink);
}

.product-control__view.is-active,
.product-control__slice.is-active {
  border-color: var(--qc-ink-3);
  background: var(--qc-card);
  color: var(--qc-ink);
  font-weight: 700;
}

.product-control__slices {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 14px;
  padding: 4px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.product-control__notice {
  padding: 8px 12px;
  margin-bottom: 12px;
  font-size: 12px;
  color: var(--qc-warning);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-card);
}

.product-control__plan-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 14px;
  margin-bottom: 14px;
}

.product-control__plan-table {
  min-width: 0;
}

.product-control__plan-config {
  align-self: start;
}

.product-control__pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 14px;
  border-top: 1px solid var(--qc-line);
}

.pc-plan__name {
  font-size: 12.5px;
  color: var(--qc-ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pc-plan__sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.pc-plan__setting {
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.pc-plan__setting b {
  color: var(--qc-ink-1);
  font-weight: 600;
}

.pc-plan__services {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 8px;
}

.pc-plan__unknown {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.pc-agc {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 14px;
  margin: 0 14px 12px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.pc-agc__text {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.pc-agc__text strong {
  color: var(--qc-ink-1);
}

@media (max-width: 1440px) {
  .product-control__plan-layout {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
