<template>
  <section class="panel creative-rank">
    <div class="panel__head creative-rank__head">
      <div class="creative-rank__title">
        <h2 class="panel__title">素材排行 TOP {{ DISPLAY_LIMIT }}</h2>
        <span class="tag-soft">直播口径：直播视频素材 + 直播间画面</span>
        <el-tag v-if="crossDayNote" size="small" type="warning" effect="plain" :title="crossDayNote">
          本场跨天 · 已含昨日
        </el-tag>
      </div>
      <div class="creative-rank__actions">
        <span class="muted creative-rank__label">排序</span>
        <el-radio-group v-model="sortBy" size="small" @change="load">
          <el-radio-button value="cost">综合成本</el-radio-button>
          <el-radio-button value="roi">{{ NET_SETTLE_ROI_LABEL }}</el-radio-button>
        </el-radio-group>
        <span class="muted creative-rank__label">按 ROI 排序时，无成交与消耗 &lt; 1 元的素材排末尾并标注</span>
      </div>
    </div>

    <div v-if="!items.length" class="creative-rank__empty">
      {{ loading ? '正在读取素材排行…' : '当前账户范围内没有在播直播间的素材数据' }}
    </div>
    <div v-else class="creative-rank__scroll">
      <table class="creative-rank__table">
        <thead>
          <tr>
            <th class="col-index">#</th>
            <th>素材</th>
            <th>所属账户</th>
            <th class="col-kind">来源</th>
            <th class="num">综合成本</th>
            <th class="num">{{ NET_SETTLE_ROI_LABEL }}</th>
            <th class="num">订单</th>
            <th class="num">成交金额</th>
            <th class="col-flag">备注</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, index) in items" :key="`${row.advertiserId}-${row.materialId}`">
            <td class="col-index num">{{ index + 1 }}</td>
            <td>
              <div class="creative-rank__name" :title="row.name">{{ row.name }}</div>
              <div class="creative-rank__id mono">{{ row.materialId }}</div>
            </td>
            <td class="creative-rank__account" :title="row.advertiserName">{{ row.advertiserName }}</td>
            <td class="col-kind">{{ row.kindLabel || '—' }}</td>
            <td class="num">{{ formatMoney(row.cost) }}</td>
            <td class="num" :class="{ 'is-zero': !row.roiAvailable }">
              {{ row.roiAvailable ? formatRoi(row.roi) : '无成交' }}
            </td>
            <td class="num">{{ row.settleOrderCount ?? 0 }}</td>
            <td class="num">{{ formatMoney(row.settleAmount) }}</td>
            <td class="col-flag">
              <!-- 未加入投放的素材全域也会自动测并消耗，但不可调控，必须显式标出来 -->
              <el-tooltip
                v-if="row.adjustable === false"
                :content="adjustTip(row)"
                placement="top"
                :show-after="120"
              >
                <el-tag size="small" type="warning" effect="plain">不可调控</el-tag>
              </el-tooltip>
              <el-tag v-if="row.zeroDeal" size="small" type="warning" effect="plain">无成交</el-tag>
              <el-tag v-else-if="row.roiLowSample" size="small" type="info" effect="plain">低消耗</el-tag>
              <span v-if="row.adjustable !== false && !row.zeroDeal && !row.roiLowSample" class="muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="creative-rank__tip">
      与直播间盯盘大屏同一口径：只含直播视频素材与直播间画面，不含商品素材；按账户本场（开播所在整点 → 现在，跨天整段累计）聚合。
      按1h净成交综合ROI 排序时，无成交（ROI 为 0）与消耗不足 1 元的素材排到末尾并标注，避免低样本素材冒充高 ROI。
      标注「不可调控」的素材未加入全域投放（或已加入但当前不可投），全域仍会自动测并消耗，消耗照常展示，但不能追投。
    </p>
  </section>
</template>

<script setup>
import { ref, watch } from 'vue'

import { fetchLiveMaterialRanking } from '@/api/modules/ops'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatRoi } from '@/utils/format'
import { useAccountStore } from '@/stores/account'

const DISPLAY_LIMIT = 30

const accountStore = useAccountStore()
const items = ref([])
const loading = ref(false)
const sortBy = ref('cost')
// 本场跨天提示：账户昨晚开播后未下播时，素材数据按开播时间整段累计（含昨日）
const crossDayNote = ref('')

// 未加入全域投放 = 不在计划素材清单里，全域会测但不可追投；消耗照常展示
const adjustTip = (row) => {
  if (row.inPlan === false) {
    return `未加入全域投放（${row.materialStatusLabel || '未加入投放'}）：全域会自动测并产生消耗，但不能追投；需先在千川「我的视频」里手动加入全域投放`
  }
  return `已加入投放但当前不可调控：${row.materialStatusLabel || '不可投'}`
}

const load = async () => {
  loading.value = true
  try {
    const data = await fetchLiveMaterialRanking(
      {
        advertiser_ids: accountStore.isAll ? 'all' : accountStore.currentAccountId,
        material_sort: sortBy.value,
        material_limit: DISPLAY_LIMIT,
      },
      { silent: true },
    )
    items.value = data.items || []
    crossDayNote.value = data.sessionCrossDayNote || ''
  } catch (error) {
    items.value = []
    crossDayNote.value = ''
  } finally {
    loading.value = false
  }
}

watch(() => accountStore.currentAccountId, load, { immediate: true })
</script>

<style scoped>
.creative-rank {
  margin-bottom: 16px;
  overflow: hidden;
}

.creative-rank__head {
  flex-wrap: wrap;
}

.creative-rank__title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.creative-rank__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.creative-rank__label {
  font-size: 12px;
}

.creative-rank__scroll {
  max-height: 460px;
  overflow-y: auto;
}

.creative-rank__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.creative-rank__table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--qc-bg-soft, #f8fafc);
  color: var(--qc-ink-3);
  font-weight: 500;
  text-align: left;
  padding: 8px 12px;
  white-space: nowrap;
}

.creative-rank__table td {
  padding: 8px 12px;
  border-top: 1px solid var(--qc-line);
  vertical-align: middle;
}

.creative-rank__table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.creative-rank__table .col-index {
  width: 44px;
  text-align: center;
  color: var(--qc-ink-3);
}

.creative-rank__table .col-kind {
  width: 60px;
  white-space: nowrap;
}

.creative-rank__table .col-flag {
  width: 132px;
  white-space: nowrap;
}

.creative-rank__table .col-flag .el-tag {
  margin-right: 4px;
}

.creative-rank__name {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.creative-rank__id {
  font-size: 10px;
  color: var(--qc-ink-3);
}

.creative-rank__account {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.creative-rank__table td.is-zero {
  color: var(--qc-ink-3);
}

.creative-rank__empty {
  padding: 28px 18px;
  text-align: center;
  color: var(--qc-ink-3);
  font-size: 12.5px;
}

.creative-rank__tip {
  margin: 0;
  padding: 10px 18px 14px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}
</style>
