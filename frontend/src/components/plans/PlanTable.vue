<template>
  <div class="plan-table">
    <div v-if="showFilters" class="plan-table__filters">
      <el-input
        v-model="keyword"
        placeholder="搜索计划名称"
        clearable
        size="small"
        class="plan-table__search"
        @change="reload"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-select v-model="status" placeholder="全部状态" clearable size="small" @change="reload">
        <el-option label="投放中" value="enable" />
        <el-option label="已暂停" value="disable" />
      </el-select>
      <span class="plan-table__count muted">共 {{ total }} 条</span>
    </div>

    <el-table
      :data="items"
      v-loading="loading"
      size="small"
      row-key="planPk"
      :max-height="maxHeight"
      @selection-change="handleSelection"
      @row-click="(row) => emit('view', row)"
    >
      <el-table-column v-if="selectable" type="selection" width="42" reserve-selection />
      <el-table-column label="计划名称" min-width="190">
        <template #default="{ row }">
          <div class="plan-table__name">
            <span>{{ row.name }}</span>
            <span class="mono muted">{{ row.planId }}</span>
            <span v-if="scope === 'product' && row.productNames?.length" class="plan-table__products">
              {{ row.productNames.join(' / ') }}{{ row.productCount > row.productNames.length ? ' 等' : '' }}
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="88">
        <template #default="{ row }">
          <el-tag :type="row.statusType || planTag(row.status).type" size="small" effect="light">
            {{ row.statusLabel || planTag(row.status).label }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="scope !== 'product'" label="审核" width="94">
        <template #default="{ row }">
          <el-tag :type="auditTag(row.auditStatus).type" size="small" effect="plain">
            {{ auditTag(row.auditStatus).label }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="scope === 'product'" label="在投" width="80">
        <template #default="{ row }">
          <el-tag :type="row.inDelivery ? 'success' : 'info'" size="small" effect="plain">
            {{ row.inDelivery ? '在投' : '未在投' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column v-if="scope !== 'product'" label="口径" width="92">
        <template #default="{ row }">
          <el-tag :type="row.promotionScope === 'product' ? 'success' : 'primary'" size="small" effect="plain">
            {{ PROMOTION_SCOPE_NAME[row.promotionScope] || '乘方直播间' }}
          </el-tag>
        </template>
      </el-table-column>
      <template v-if="scope === 'product'">
        <el-table-column label="日预算" width="100" align="right">
          <template #default="{ row }">
            <span class="num" :class="{ muted: row.budget === null }">{{ formatMoneyOrDash(row.budget) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="ROI 目标" width="96" align="right">
          <template #default="{ row }">
            <span class="num" :class="{ muted: row.roiGoal === null }">{{ formatRoiOrDash(row.roiGoal) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="商品数" width="80" align="right">
          <template #default="{ row }"><span class="num">{{ row.productCount ?? '—' }}</span></template>
        </el-table-column>
        <el-table-column label="修改时间" width="150">
          <template #default="{ row }">
            <span class="mono muted">{{ row.updatedAt || '—' }}</span>
          </template>
        </el-table-column>
      </template>
      <template v-else>
        <el-table-column label="综合成本" width="108" align="right">
          <template #default="{ row }"><span class="num">{{ formatMoney(row.cost) }}</span></template>
        </el-table-column>
        <el-table-column label="整体成交" width="116" align="right">
          <template #default="{ row }">
            <span class="num" :class="{ muted: row.revenue === null }">
              {{ formatMoneyOrDash(row.revenue) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column :label="NET_SETTLE_ROI_LABEL" width="124" align="right">
          <template #default="{ row }">
            <span class="num" :class="{ muted: row.roi === null }">{{ formatRoiOrDash(row.roi) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="出价" width="80" align="right">
          <template #default="{ row }"><span class="num">¥{{ formatMoney(row.bid) }}</span></template>
        </el-table-column>
        <el-table-column label="预算" width="94" align="right">
          <template #default="{ row }"><span class="num">¥{{ formatMoney(row.budget) }}</span></template>
        </el-table-column>
      </template>
      <el-table-column label="" width="64" align="right">
        <template #default>
          <el-icon class="plan-table__arrow"><ArrowRight /></el-icon>
        </template>
      </el-table-column>
    </el-table>

    <div v-if="showPager" class="plan-table__pager">
      <el-pagination
        v-model:current-page="page"
        :page-size="pageSize"
        :total="total"
        layout="prev, pager, next"
        small
        @current-change="load"
      />
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'

import { fetchPlans } from '@/api/modules/ops'
import { AUDIT_STATUS, PLAN_STATUS } from '@/constants'
import { PROMOTION_SCOPE_NAME } from '@/constants/metricMeta'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatMoneyOrDash, formatRoiOrDash } from '@/utils/format'

const props = defineProps({
  advertiserId: { type: String, required: true },
  selectable: { type: Boolean, default: false },
  showFilters: { type: Boolean, default: true },
  showPager: { type: Boolean, default: true },
  pageSize: { type: Number, default: 20 },
  maxHeight: { type: [Number, String], default: 520 },
  // live / product：按渠道过滤，避免商品视图混进直播主计划
  scope: { type: String, default: '' },
})
const emit = defineEmits(['view', 'selection-change', 'loaded'])

const items = ref([])
const total = ref(0)
const page = ref(1)
const keyword = ref('')
const status = ref('')
const loading = ref(false)

const planTag = (value) => PLAN_STATUS[value] || { label: value, type: 'info' }
const auditTag = (value) => AUDIT_STATUS[value] || { label: value, type: 'info' }

const load = async () => {
  if (!props.advertiserId) return
  loading.value = true
  try {
    const data = await fetchPlans({
      advertiserId: props.advertiserId,
      keyword: keyword.value,
      status: status.value,
      promotionScope: props.scope || '',
      page: page.value,
      pageSize: props.pageSize,
    })
    items.value = data.items || []
    total.value = data.total
    emit('loaded', { ...data, items: items.value, total: data.total })
  } finally {
    loading.value = false
  }
}

const reload = () => {
  page.value = 1
  load()
}

const handleSelection = (rows) => emit('selection-change', rows)

defineExpose({ reload, items })

onMounted(load)
</script>

<style scoped>
.plan-table__filters {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.plan-table__search {
  width: 220px;
}

.plan-table__count {
  margin-left: auto;
  font-size: 12px;
}

.plan-table__name {
  display: flex;
  flex-direction: column;
  gap: 1px;
  line-height: 1.4;
}

.plan-table__products {
  font-size: 11px;
  color: var(--qc-ink-3);
  line-height: 1.4;
}

.plan-table__arrow {
  color: var(--qc-ink-3);
}

.plan-table__pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}
</style>
