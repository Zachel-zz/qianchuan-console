<template>
  <el-table
    v-loading="loading"
    :data="rows"
    row-key="key"
    size="small"
    border
    :max-height="maxHeight"
    scrollbar-always-on
    class="catalog-table"
    @selection-change="onSelectionChange"
  >
    <el-table-column v-if="selectable" type="selection" width="40" />
    <el-table-column type="expand" width="36">
      <template #default="{ row }">
        <div class="pdetail">
          <HScrollBox :min-width="1560">
          <div class="pmeta">
            <div class="pmeta__item">
              <span class="pmeta__label">商品ID</span>
              <span class="mono">{{ row.productId }}</span>
            </div>
            <div class="pmeta__item pmeta__item--wide">
              <span class="pmeta__label">商品计划</span>
              <PlanListCell :plans="row.plans || row.planSources || []" />
            </div>
            <div class="pmeta__item">
              <span class="pmeta__label">首次入库</span>
              <span>{{ formatUtcDateTime(row.firstSeenAt) }}</span>
            </div>
            <div class="pmeta__item">
              <span class="pmeta__label">最近更新</span>
              <span>{{ formatUtcDateTime(row.lastSeenAt) }}</span>
            </div>
            <div class="pmeta__item">
              <span class="pmeta__label">多商品共用视频</span>
              <span>{{ row.sharedMaterialCount || 0 }}</span>
            </div>
          </div>

          <h4 class="pdetail__title">商品投产口径（按所选时间段聚合）</h4>
          <table class="ptable">
            <thead>
              <tr>
                <th>口径</th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.cost" label="综合成本" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.gmvGross" label="成交金额" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.settle1h" label="1h 净成交" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.refundRate" label="1h 退款率" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.roiNet" :label="NET_SETTLE_ROI_LABEL" />
                </th>
                <th class="num">
                  <FieldHint :content="PAY_ROI_HINT" :label="PAY_ROI_LABEL" />
                </th>
                <th class="num">订单数</th>
                <th class="num">净成交单</th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.refund1h" label="退款金额" />
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>视频素材直接成交</td>
                <td class="num">¥{{ formatMoney(row.videoMetrics.cost) }}</td>
                <td class="num">¥{{ formatMoney(row.videoMetrics.gmv) }}</td>
                <td class="num">¥{{ formatMoney(row.videoMetrics.settleAmount) }}</td>
                <td class="num">{{ formatPercent(row.videoMetrics.refundRate) }}</td>
                <td class="num">{{ formatRoi(row.videoMetrics.roi) }}</td>
                <td class="num muted">{{ formatRoi(row.videoMetrics.payRoi) }}</td>
                <td class="num">{{ formatNumber(row.videoMetrics.orderCount) }}</td>
                <td class="num">{{ formatNumber(row.videoMetrics.settleOrderCount) }}</td>
                <td class="num">¥{{ formatMoney(row.videoMetrics.refundAmount) }}</td>
              </tr>
              <tr v-if="row.planOverallAvailable">
                <td>非视频素材（整体 − 视频）</td>
                <td class="num">¥{{ formatMoney(row.nonVideoMetrics.cost) }}</td>
                <td class="num">¥{{ formatMoney(row.nonVideoMetrics.gmv) }}</td>
                <td class="num">¥{{ formatMoney(row.nonVideoMetrics.settleAmount) }}</td>
                <td class="num">{{ formatPercent(row.nonVideoMetrics.refundRate) }}</td>
                <td class="num">{{ formatRoi(row.nonVideoMetrics.roi) }}</td>
                <td class="num muted">{{ formatRoi(row.nonVideoMetrics.payRoi) }}</td>
                <td class="num">{{ formatNumber(row.nonVideoMetrics.orderCount) }}</td>
                <td class="num">{{ formatNumber(row.nonVideoMetrics.settleOrderCount) }}</td>
                <td class="num">¥{{ formatMoney(row.nonVideoMetrics.refundAmount) }}</td>
              </tr>
              <tr class="ptable__total">
                <td>计划商品整体（全部素材）</td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.cost"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.gmv"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.settleAmount"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.refundRate"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="percentValue"
                    zero-as-missing
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.roi"
                    :reason="isMissingOverall(row) ? MISSING_OVERALL_REASON : '没有净成交，ROI 无法计算'"
                    :kind="isMissingOverall(row) ? 'pending' : 'zero'"
                    format="roi"
                    zero-as-missing
                  />
                </td>
                <td class="num muted">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.payRoi"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="roi"
                    zero-as-missing
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.orderCount"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="number"
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.settleOrderCount"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="number"
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    :value="isMissingOverall(row) ? null : row.metrics.refundAmount"
                    :reason="MISSING_OVERALL_REASON"
                    kind="pending"
                    format="money"
                    prefix="¥"
                  />
                </td>
              </tr>
            </tbody>
          </table>
          <p v-if="row.basis === 'missing_overall'" class="pdetail__warn">
            该商品在所选周期内没有「计划商品整体」快照，收起行整体指标留空；
            下方视频素材数据仅作参考，不能当作整体口径。
          </p>
          <p v-else class="pdetail__note">
            视频素材 = 已归属该商品的视频素材日事实；非视频 = 计划商品整体 − 视频素材，
            差额同时包含非视频素材和未能归属到商品的视频素材；整体 = 千川
            ad/product/get 的计划商品 stats_info，含全部素材类型。
          </p>
          <p v-if="row.videoCapped" class="pdetail__note">
            该商品的视频素材存在跨商品共用，视频行已按整体口径上限收口，超出部分计入非视频差额，
            确保 视频 + 非视频 = 整体。
          </p>
          <p v-if="row.sharedMaterialCount" class="pdetail__note">
            该商品下有 {{ row.sharedMaterialCount }} 个视频素材同时绑定多个商品，
            视频素材行会在多个商品下重复展示；整体口径按商品精确拆分。
          </p>

          <h4 class="pdetail__title pdetail__title--gap">挂车短视频投放数据</h4>
          <el-table
            :data="row.materials || []"
            size="small"
            border
            scrollbar-always-on
            class="pmaterial-table"
            empty-text="该商品在所选周期内没有已归属的视频素材"
          >
            <el-table-column label="素材" min-width="280">
              <template #default="{ row: material }">
                <div class="pcell">
                  <MaterialCover
                    :advertiser-id="material.advertiserId || row.advertiserId"
                    :material-id="String(material.materialId)"
                    :size="38"
                    :radius="4"
                    eager
                  />
                  <div class="pcell__text">
                    <div class="pcell__name" :title="material.name">
                      {{ material.name || '未命名素材' }}
                    </div>
                    <div class="pcell__sub mono">ID {{ material.materialId }}</div>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="来源" width="110" align="center">
              <template #default="{ row: material }">
                {{ sourceLabel(material.materialSource) }}
              </template>
            </el-table-column>
            <el-table-column label="所属计划" width="140" align="center">
              <template #default="{ row: material }">
                <PlanListCell :plans="material.plans || material.planSources || []" />
              </template>
            </el-table-column>
            <el-table-column label="计划综合成本" width="108" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.videoCost" label="计划综合成本" />
              </template>
              <template #default="{ row: material }">
                ¥{{ formatMoney(material.metrics.cost) }}
              </template>
            </el-table-column>
            <el-table-column label="计划成交" width="105" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.videoGmv" label="计划成交" />
              </template>
              <template #default="{ row: material }">
                ¥{{ formatMoney(material.metrics.gmv) }}
              </template>
            </el-table-column>
            <el-table-column label="净成交" width="100" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.videoSettle" label="净成交" />
              </template>
              <template #default="{ row: material }">
                ¥{{ formatMoney(material.metrics.settleAmount) }}
              </template>
            </el-table-column>
            <el-table-column label="直接成交ROI" width="110" align="center">
              <template #header>
                <FieldHint :content="METRIC_HINTS.videoRoi" label="直接成交ROI" />
              </template>
              <template #default="{ row: material }">
                {{ formatRoi(material.metrics.roi) }}
              </template>
            </el-table-column>
            <el-table-column label="订单数" width="80" align="center">
              <template #default="{ row: material }">
                {{ formatNumber(material.metrics.orderCount) }}
              </template>
            </el-table-column>
            <el-table-column label="综合成本" width="104" align="center">
              <template #default="{ row: material }">
                ¥{{ formatMoney(material.overallCost) }}
              </template>
            </el-table-column>
          </el-table>
          </HScrollBox>
        </div>
      </template>
    </el-table-column>

    <el-table-column label="商品" min-width="320" fixed>
      <template #default="{ row }">
        <div class="pcell">
          <ProductCover
            :advertiser-id="row.advertiserId"
            :product-id="row.productId"
            :size="38"
            :radius="3"
          />
          <div class="pcell__text">
            <div class="pcell__title">
              <div class="pcell__name" :title="row.name">{{ row.name || '未落库商品' }}</div>
              <el-tooltip
                v-if="isMissingOverall(row)"
                content="所选周期没有「计划商品整体」快照，整体指标待核；视频素材数据不能冒充整体口径"
                placement="top"
              >
                <el-tag
                  class="pcell__pending"
                  type="warning"
                  effect="plain"
                  size="small"
                  data-testid="qc-caliber-pending"
                  data-scope="product"
                  data-state="pending"
                >
                  待核
                </el-tag>
              </el-tooltip>
            </div>
            <div class="pcell__sub mono">ID {{ row.productId }}</div>
          </div>
        </div>
      </template>
    </el-table-column>
    <el-table-column prop="advertiserName" label="账户" width="150" align="center" show-overflow-tooltip />
    <el-table-column prop="categoryName" label="类目" width="130" align="center" show-overflow-tooltip />
    <el-table-column label="标签" min-width="150" align="center">
      <template #default="{ row }">
        <div v-if="String(row.tags || '').trim()" class="ptags">
          <span
            v-for="tag in String(row.tags || '').split(',').filter(Boolean)"
            :key="tag"
            class="ptags__item"
            :class="{ 'ptags__item--promo': isPromoTag(tag) }"
          >
            {{ tag }}
          </span>
        </div>
        <span v-else class="muted">—</span>
      </template>
    </el-table-column>
    <el-table-column label="销量" width="90" align="center">
      <template #default="{ row }">{{ row.sellNum ?? '—' }}</template>
    </el-table-column>
    <el-table-column label="库存" width="90" align="center">
      <template #default="{ row }">{{ row.stockNum ?? '—' }}</template>
    </el-table-column>
    <el-table-column label="首次上架时间" width="165" align="center">
      <template #default="{ row }">{{ row.saleTime || '—' }}</template>
    </el-table-column>
    <el-table-column label="综合成本" width="115" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.cost" label="综合成本" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.cost"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="money"
          prefix="¥"
        />
      </template>
    </el-table-column>
    <el-table-column label="整体成交金额" width="150" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.gmvGross" label="整体成交金额" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.gmv"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="money"
          prefix="¥"
        />
      </template>
    </el-table-column>
    <el-table-column label="1h 净成交" width="120" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.settle1h" label="1h 净成交" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.settleAmount"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="money"
          prefix="¥"
        />
      </template>
    </el-table-column>
    <el-table-column label="1h 退款率" width="105" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.refundRate" label="1h 退款率" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.refundRate"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="percentValue"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column :label="NET_SETTLE_ROI_LABEL" width="150" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.roiNet" :label="NET_SETTLE_ROI_LABEL" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.roi"
          :reason="isMissingOverall(row) ? MISSING_OVERALL_REASON : '没有净成交，ROI 无法计算'"
          :kind="isMissingOverall(row) ? 'pending' : 'zero'"
          format="roi"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column label="订单数" width="85" align="center">
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.orderCount"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="number"
        />
      </template>
    </el-table-column>
    <el-table-column label="净成交单" width="90" align="center">
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.settleOrderCount"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="number"
        />
      </template>
    </el-table-column>
    <el-table-column label="退款金额" width="110" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.refund1h" label="退款金额" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          :value="isMissingOverall(row) ? null : row.metrics.refundAmount"
          :reason="MISSING_OVERALL_REASON"
          kind="pending"
          format="money"
          prefix="¥"
        />
      </template>
    </el-table-column>
    <el-table-column label="抖店周数据" width="190">
      <template #header>
        <FieldHint :content="METRIC_HINTS.doudianImport" label="抖店周数据" />
      </template>
      <template #default="{ row }">
        <div v-if="row.doudian" class="pdetail__doudian">
          <div>支付 ¥{{ formatMoney(row.doudian.payAmount) }} · {{ row.doudian.orders ?? '—' }} 单</div>
          <div>曝光 {{ formatNumber(row.doudian.showCnt) }} · 点击 {{ formatNumber(row.doudian.clickCnt) }} · 加购 {{ formatNumber(row.doudian.cartCnt) }}</div>
          <div>CTR {{ formatPercentValue(row.doudian.ctr) }} · 点击成交 {{ formatPercentValue(row.doudian.clickCvr) }}</div>
          <div class="muted">{{ row.doudian.period }}（店铺口径）</div>
        </div>
        <span v-else class="muted">—</span>
      </template>
    </el-table-column>
    <el-table-column label="视频素材" width="100" align="center">
      <template #default="{ row }">
        <div>{{ row.materialCount || 0 }}</div>
        <div v-if="row.sharedMaterialCount" class="muted">
          含 {{ row.sharedMaterialCount }} 共用
        </div>
      </template>
    </el-table-column>
    <el-table-column v-if="!hideTailColumns" label="商品计划" width="100" align="center">
      <template #default="{ row }">{{ row.planIds?.length || 0 }}</template>
    </el-table-column>
    <el-table-column v-if="!hideTailColumns" label="库存 / 销量" width="110" align="center">
      <template #default="{ row }">{{ row.stockNum ?? '—' }} / {{ row.sellNum ?? '—' }}</template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import HScrollBox from '@/components/common/HScrollBox.vue'
import MaterialCover from '@/components/common/MaterialCover.vue'
import ProductCover from '@/components/common/ProductCover.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import PlanListCell from '@/components/catalog/PlanListCell.vue'
import FieldHint from '@/components/catalog/FieldHint.vue'
import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL, PAY_ROI_HINT, PAY_ROI_LABEL } from '@/constants/metricMeta'
import {
  formatMoney,
  formatNumber,
  formatPercent,
  formatPercentValue,
  formatRoi,
  formatUtcDateTime,
} from '@/utils/format'

defineProps({
  rows: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  // 可选多选列：商品追投「新建计划」需要勾选商品，商品库保持原样不传
  selectable: { type: Boolean, default: false },
  // 计划下钻：不展示「商品计划数 / 库存·销量」这两个收尾列
  hideTailColumns: { type: Boolean, default: false },
  // 表格最大高度：固定后横向滚动条常驻在表格底部，不用先滚到表格最底部
  maxHeight: { type: [Number, String], default: undefined },
})

const emit = defineEmits(['selection-change'])
const onSelectionChange = (rows) => emit('selection-change', rows)

const isMissingOverall = (row) => row.basis === 'missing_overall'
const MISSING_OVERALL_REASON =
  '所选周期没有「计划商品整体」快照，整体指标待核；不拿视频素材口径冒充整体口径'

const sourceLabel = (source) => {
  if (!source) return '—'
  if (source === 'LOCAL' || source === 'AD') return '本地'
  return source
}

// 大促类标签（红字粉底），其余标签（蓝字蓝底）
const PROMO_TAGS = ['优惠券', '增发', '大促', '双11', '双十二', '年终', '狂欢', '返现', '补贴']
const isPromoTag = (tag) => PROMO_TAGS.some((kw) => (tag || '').includes(kw))
</script>

<style scoped>
.pdetail__doudian {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--qc-ink-2);
}

.catalog-table {
  width: 100%;
  font-size: 12px;
}

.pcell {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.pcell__text {
  min-width: 0;
}

.pcell__title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.pcell__title .pcell__name {
  flex: 1 1 auto;
  min-width: 0;
}

.pcell__pending {
  flex: none;
}

.pcell__name {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--qc-ink);
}

.pcell__sub {
  color: var(--qc-ink-3);
  font-size: 10.5px;
}

.ptags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  justify-content: center;
}

.ptags__item {
  padding: 1px 8px;
  font-size: 11px;
  line-height: 18px;
  color: #409eff;
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 10px;
  white-space: nowrap;
}

.ptags__item--promo {
  color: #f56c6c;
  background: #fef0f0;
  border: 1px solid #fbc4c4;
}

.pdetail {
  /* 展开行宽度等于整张表（比视口宽），必须按视口收口，
     否则 HScrollBox 量不到溢出，横向滑块不会出现 */
  max-width: calc(100vw - 260px);
  padding: 12px 16px 16px;
  background: var(--qc-inset);
}

.pmeta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 22px;
  padding: 8px 10px;
  margin-bottom: 12px;
  background: var(--qc-card);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
}

.pmeta__item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 11.5px;
  color: var(--qc-ink);
}

.pmeta__item--wide {
  flex: 1;
  min-width: 240px;
}

.pmeta__label {
  flex: none;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.pmeta__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pdetail__title {
  margin: 0 0 6px;
  font-size: 12.5px;
  color: var(--qc-ink);
}

.pdetail__title--gap {
  margin-top: 16px;
}

.pmaterial-table {
  width: 100%;
}

.pmaterial-cover {
  display: flex;
  justify-content: center;
}

.pdetail__note,
.pdetail__warn {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.pdetail__warn {
  color: var(--qc-warning);
}

.ptable {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
  background: var(--qc-card);
}

.ptable th,
.ptable td {
  padding: 5px 6px;
  border: 1px solid var(--qc-line);
  text-align: center;
  vertical-align: middle;
}

.ptable th {
  background: var(--qc-bg-soft);
  color: var(--qc-ink-3);
  font-weight: 500;
  white-space: nowrap;
}

.ptable td.num,
.ptable th.num {
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.ptable__total td {
  font-weight: 600;
  background: var(--qc-bg-soft);
}
</style>
