<template>
  <div>
    <div class="catalog-summary">
      <div class="catalog-stat">
        <span class="catalog-stat__label">商品数</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.products) }}</span>
      </div>
      <div class="catalog-stat">
        <span class="catalog-stat__label">有投放数据</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.withData) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.cost" placement="top" effect="dark">
          <span class="catalog-stat__label">综合成本</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.cost) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.gmvGross" placement="top" effect="dark">
          <span class="catalog-stat__label">整体成交金额</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.gmv) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.settle1h" placement="top" effect="dark">
          <span class="catalog-stat__label">1h 净成交</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.settleAmount) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.refundRate" placement="top" effect="dark">
          <span class="catalog-stat__label">1h 退款率</span>
        </el-tooltip>
        <span class="catalog-stat__value">{{ formatPercent(summary.refundRate) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.roiNet" placement="top" effect="dark">
          <span class="catalog-stat__label">{{ NET_SETTLE_ROI_LABEL }}</span>
        </el-tooltip>
        <span class="catalog-stat__value">{{ formatRoi(summary.roi) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.videoCost" placement="top" effect="dark">
          <span class="catalog-stat__label">视频直接综合成本</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.videoCost) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.videoGmv" placement="top" effect="dark">
          <span class="catalog-stat__label">视频直接成交金额</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.videoGmv) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.videoSettle" placement="top" effect="dark">
          <span class="catalog-stat__label">视频直接 1h 净成交</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.videoSettleAmount) }}</span>
      </div>
      <div class="catalog-stat">
        <span class="catalog-stat__label">视频直接 1h 退款金额</span>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.videoRefundAmount) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.videoRefundRate" placement="top" effect="dark">
          <span class="catalog-stat__label">视频直接 1h 退款率</span>
        </el-tooltip>
        <span class="catalog-stat__value">{{ formatPercent(summary.videoRefundRate) }}</span>
      </div>
      <div class="catalog-stat">
        <el-tooltip :content="METRIC_HINTS.nonVideoCost" placement="top" effect="dark">
          <span class="catalog-stat__label">非视频差额成本</span>
        </el-tooltip>
        <span class="catalog-stat__value">¥{{ formatMoney(summary.nonVideoCost) }}</span>
      </div>
      <div class="catalog-stat">
        <span class="catalog-stat__label">关联视频素材</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.materials) }}</span>
      </div>
      <div class="catalog-stat">
        <span class="catalog-stat__label">整体快照缺失商品</span>
        <span class="catalog-stat__value">{{ formatNumber(summary.overallMissingProducts) }}</span>
      </div>
    </div>

    <p v-if="summary.overallMissingProducts" class="catalog-note">
      有 {{ summary.overallMissingProducts }} 个商品在所选周期内没有计划商品整体快照，
      收起行整体指标留空，不拿视频素材口径代替；展开行仍可查看视频素材数据。
    </p>

    <p v-if="summary.videoCappedProducts" class="catalog-note">
      有 {{ summary.videoCappedProducts }} 个商品的视频素材存在跨商品共用，视频行按整体上限收口，
      超出部分计入非视频差额，保证 视频 + 非视频 = 整体。
    </p>

    <p v-if="summary.sharedMaterials" class="catalog-note">
      有 {{ summary.sharedMaterials }} 个视频素材同时绑定多个商品：视频素材行会在多个商品下重复展示；
      整体口径由 ad/product/get 按商品精确拆分。{{ summary.multiProductNote }}
    </p>

    <p v-if="summary.unmappedMaterials" class="catalog-note">
      另有 {{ summary.unmappedMaterials }} 条推商品视频素材未能在关系表匹配到商品，涉及消耗
      ¥{{ formatMoney(summary.unmappedCost) }}、成交 ¥{{ formatMoney(summary.unmappedGmv) }}；
      这部分已包含在计划商品整体口径中，但不会出现在展开行的「视频素材直接成交」行。
    </p>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatNumber, formatPercent, formatRoi } from '@/utils/format'

const props = defineProps({
  summary: { type: Object, default: () => ({}) },
})

const summary = computed(() => props.summary || {})
</script>

<style scoped>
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

.catalog-note {
  margin: -4px 0 14px;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}
</style>
