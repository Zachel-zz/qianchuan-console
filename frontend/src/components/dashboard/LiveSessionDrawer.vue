<template>
  <el-drawer
    v-model="visible"
    class="lsd-drawer"
    size="78%"
    :title="drawerTitle"
    @open="load"
    @closed="reset"
  >
    <div v-loading="loading" class="lsd" data-testid="live-session-drawer">
      <el-alert
        v-if="error"
        class="lsd__alert"
        type="error"
        :closable="false"
        show-icon
        title="场次详情加载失败"
        data-testid="live-session-detail-error"
      >
        <div class="lsd__alert-body">
          <span>{{ error }}</span>
          <el-button size="small" type="primary" plain @click="load">重试</el-button>
        </div>
      </el-alert>

      <template v-else-if="detail">
        <!-- v3 已停用：历史场次只剩本地观测，不是权限错误 -->
        <el-alert
          v-if="detailLocalOnly"
          class="lsd__alert"
          type="info"
          :closable="false"
          show-icon
          title="历史场次仅本地观测，无法回补"
          data-testid="live-session-local-only-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailLocalOnlyText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <!-- 真实 40002（其他接口/历史记录）仍按权限问题展示 -->
        <el-alert
          v-else-if="detailDenied"
          class="lsd__alert"
          type="error"
          :closable="false"
          show-icon
          title="缺少直播场次报表权限"
          data-testid="live-session-permission-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailPermissionText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <el-alert
          v-else-if="detailPartial"
          class="lsd__alert"
          type="warning"
          :closable="false"
          show-icon
          :title="detailPartialTitle"
          data-testid="live-session-partial-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailPermissionText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <el-alert
          v-else-if="detailError"
          class="lsd__alert"
          type="error"
          :closable="false"
          show-icon
          title="场次同步失败"
          data-testid="live-session-status-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailPermissionText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <!-- B 场次指标真实返回 40002 时单独提示，与已停用的 v3 报表无关 -->
        <el-alert
          v-if="detailMetricsDenied"
          class="lsd__alert"
          type="warning"
          :closable="false"
          show-icon
          title="场次指标接口无权限（40002）"
          data-testid="live-session-metrics-permission-alert"
        >
          <div class="lsd__alert-body">
            <span class="lsd__alert-text">{{ detailMetricsDeniedText }}</span>
            <el-button size="small" type="primary" plain @click="load">重试</el-button>
          </div>
        </el-alert>

        <!-- 口径提示常驻：素材估算 / 场次平台口径 / token 校准前待校准 -->
        <div class="lsd__caliber" data-testid="live-session-caliber">
          <el-icon class="lsd__caliber-icon"><WarningFilled /></el-icon>
          <div>
            <p class="lsd__caliber-title">
              素材消耗为估算，场次指标为平台口径；真实 token 校准前场次指标待校准
            </p>
            <p class="lsd__caliber-desc">
              素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
              AIGC / AI成片当前无接口，与差额合并展示；素材合计与场次总消耗的差额见 overflowCost。
              素材侧为估算，场次侧为平台口径，两侧不可直接相加或互相校验。
            </p>
          </div>
        </div>

        <div class="lsd__head">
          <div class="lsd__head-main">
            <span class="lsd__status">
              <i class="led" :class="statusDotClass(detail.status)" />
              {{ detail.statusLabel || detail.status || '未知' }}
            </span>
            <span v-if="detail.windowMismatch" class="lsd__mismatch">
              <el-icon><WarningFilled /></el-icon>
              时间不一致
            </span>
          </div>
          <dl class="lsd__meta">
            <div>
              <dt>账户</dt>
              <dd>{{ advertiserName || detail.advertiserId }}</dd>
            </div>
            <div>
              <dt>直播间</dt>
              <dd class="mono">{{ detail.roomId }}</dd>
            </div>
            <div>
              <dt>主播</dt>
              <dd>{{ detail.anchorNick || '-' }}</dd>
            </div>
            <div>
              <dt>场次时间（北京）</dt>
              <dd class="num">{{ displayTime(detail.startAt) }} ~ {{ displayTime(detail.endAt, '未结束') }}</dd>
            </div>
            <div>
              <dt>时长</dt>
              <dd class="num">{{ formatDuration(detail.durationMinutes) }}</dd>
            </div>
            <div>
              <dt>抖音号</dt>
              <dd class="mono">{{ detail.awemeId || '-' }}</dd>
            </div>
          </dl>
        </div>

        <el-alert
          v-if="detail.windowMismatch"
          class="lsd__alert"
          type="warning"
          :closable="false"
          show-icon
          title="场次时间与本地状态事件不一致"
          :description="mismatchText"
        />

        <div class="lsd__metrics" data-testid="live-session-metrics">
          <article v-for="item in metricItems" :key="item.key" class="lsd__metric">
            <span class="lsd__metric-label">{{ item.label }}</span>
            <b class="lsd__metric-value num">{{ item.value }}</b>
            <span v-if="item.tip" class="lsd__metric-tip">{{ item.tip }}</span>
          </article>
        </div>

        <p class="lsd__metric-note" :class="{ 'lsd__metric-note--warn': !metricsReady }">
          {{ metricStatusText }}
        </p>
        <p v-if="adCostNote" class="lsd__metric-note">{{ adCostNote }}</p>

        <section class="panel lsd__drill">
          <div class="panel__head">
            <h3 class="panel__title">
              素材消耗下钻
              <span class="tag-soft">估算</span>
            </h3>
            <span class="lsd__drill-meta">
              <template v-if="detail.drilldownAvailable">
                共 {{ materials.length }} 条
              </template>
              <template v-else>本场不可下钻</template>
            </span>
          </div>

          <div v-if="!detail.drilldownAvailable" class="panel__body">
            <el-alert
              type="info"
              :closable="false"
              show-icon
              title="本场不展示素材明细"
              :description="detail.drilldownReason || '场次时长不足或指标未就绪，素材拆分误差过大，不做估算。'"
              data-testid="live-session-drilldown-disabled"
            />
          </div>

          <template v-else>
            <el-table
              v-if="materials.length"
              :data="materials"
              size="small"
              max-height="360"
              row-key="materialId"
              data-testid="live-session-materials"
            >
              <el-table-column label="封面" width="60">
                <template #default="{ row }">
                  <MaterialCover
                    v-if="isNumericId(row.materialId)"
                    :advertiser-id="detail.advertiserId"
                    :material-id="String(row.materialId)"
                    :size="34"
                    :radius="5"
                    eager
                  />
                  <span v-else class="lsd__cover-fallback">
                    {{ row.type === 'live_screen' ? '画面' : '素材' }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="标题" min-width="220">
                <template #default="{ row }">
                  <span class="lsd__material-title" :title="row.title || row.materialId">
                    {{ row.title || '未命名素材' }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="素材 ID" min-width="140">
                <template #default="{ row }">
                  <span class="mono">{{ row.materialId }}</span>
                </template>
              </el-table-column>
              <el-table-column label="类型" width="96">
                <template #default="{ row }">
                  <el-tag
                    v-if="row.type === 'live_screen'"
                    size="small"
                    type="info"
                    effect="plain"
                  >
                    直播间画面
                  </el-tag>
                  <span v-else class="lsd__type">视频素材</span>
                </template>
              </el-table-column>
              <el-table-column label="归因消耗" width="112" align="right">
                <template #default="{ row }">
                  <span class="num">¥{{ money(row.costEstimate) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="占比" width="82" align="right">
                <template #default="{ row }">
                  <span class="num">{{ percent(row.costShare) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="小时桶数" width="90" align="right">
                <template #default="{ row }">
                  <el-tooltip
                    v-if="row.hourKeys && row.hourKeys.length"
                    placement="top"
                    :show-after="100"
                  >
                    <template #content>
                      <div class="lsd__hour-tip">{{ row.hourKeys.join('、') }}</div>
                    </template>
                    <span class="num lsd__bucket">{{ countOrDash(row.bucketCount) }}</span>
                  </el-tooltip>
                  <span v-else class="num">{{ countOrDash(row.bucketCount) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="是否估算" width="92" align="center">
                <template #default="{ row }">
                  <el-tag v-if="row.estimated" size="small" type="warning" effect="plain">
                    估算
                  </el-tag>
                  <span v-else class="muted">平台原值</span>
                </template>
              </el-table-column>
            </el-table>

            <div v-else class="panel__body">
              <el-empty
                description="本场没有可归属的视频素材消耗"
                :image-size="60"
              />
            </div>
          </template>
        </section>

        <!-- 归因小时桶：默认折叠，避免占用版面 -->
        <details
          v-if="detail.drilldownAvailable && hourBuckets.length"
          class="lsd__hours"
          data-testid="live-session-hour-buckets"
        >
          <summary class="lsd__hours-summary">
            归因小时桶
            <span class="muted">共 {{ hourBuckets.length }} 个</span>
          </summary>
          <div class="lsd__hours-list">
            <span v-for="hour in hourBuckets" :key="hour" class="lsd__hour">{{ hour }}</span>
          </div>
        </details>

        <!-- 场次 × 商品：只有当日场次可得；历史场次 unavailable，绝不用 0 补 -->
        <section class="panel lsd__drill" data-testid="live-session-products">
          <div class="panel__head">
            <h3 class="panel__title">
              商品
              <span class="tag-soft">{{ productTag }}</span>
            </h3>
            <span class="lsd__drill-meta">
              <template v-if="productsAvailable">共 {{ products.length }} 个</template>
              <template v-else>{{ productStatusText }}</template>
              <template v-if="detail.productsFetchedAt">
                · 取数 {{ formatUtcDateTime(detail.productsFetchedAt) }}
              </template>
            </span>
          </div>

          <div v-if="productsAvailable && productUnitUnknown" class="lsd__unit-note">
            <el-icon><InfoFilled /></el-icon>
            <span>
              单位未标注：平台未返回金额 / 价格单位（productUnit=unknown），
              表格按平台原值展示，未按元或分换算。
            </span>
          </div>

          <el-table
            v-if="productsAvailable"
            :data="products"
            size="small"
            max-height="360"
            row-key="productId"
            data-testid="live-session-products-table"
          >
            <el-table-column label="封面" width="56">
              <template #default="{ row }">
                <ProductCover
                  :advertiser-id="detail.advertiserId"
                  :product-id="row.productId"
                  :size="32"
                  :radius="4"
                  eager
                />
              </template>
            </el-table-column>
            <el-table-column label="商品 ID" min-width="132">
              <template #default="{ row }">
                <span class="mono">{{ row.productId }}</span>
              </template>
            </el-table-column>
            <el-table-column label="标题" min-width="200">
              <template #default="{ row }">
                <span class="lsd__material-title" :title="row.title || row.productId">
                  {{ row.title || '未命名商品' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column width="112" align="right">
              <template #header>
                消耗
                <el-tooltip
                  v-if="productUnitUnknown"
                  content="单位未标注（productUnit=unknown），未做元/分换算"
                  placement="top"
                  :show-after="100"
                >
                  <el-icon class="lsd__unit-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <span class="num">{{ unitValue(row.cost) }}</span>
              </template>
            </el-table-column>
            <el-table-column width="112" align="right">
              <template #header>
                GMV
                <el-tooltip
                  v-if="productUnitUnknown"
                  content="单位未标注（productUnit=unknown），未做元/分换算"
                  placement="top"
                  :show-after="100"
                >
                  <el-icon class="lsd__unit-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <span class="num">{{ unitValue(row.gmv) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="ROI" width="82" align="right">
              <template #default="{ row }">
                <span class="num">{{ roiText(row.roi) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="成交订单" width="96" align="right">
              <template #default="{ row }">
                <span class="num">{{ countText(row.payOrderCount) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="讲解次数" width="96" align="right">
              <template #default="{ row }">
                <span class="num">{{ countText(row.explainCount) }}</span>
              </template>
            </el-table-column>
            <el-table-column width="112" align="right">
              <template #header>
                价格
                <el-tooltip
                  v-if="productUnitUnknown"
                  content="单位未标注（productUnit=unknown），未做元/分换算"
                  placement="top"
                  :show-after="100"
                >
                  <el-icon class="lsd__unit-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </template>
              <template #default="{ row }">
                <span class="num">{{ unitValue(row.price) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="库存" width="90" align="right">
              <template #default="{ row }">
                <span class="num">{{ countText(row.inventory) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="上架/绑定时间" width="150">
              <template #default="{ row }">
                <span class="num">{{ displayTime(row.bindTime) }}</span>
              </template>
            </el-table-column>
          </el-table>

          <!-- 未就绪：历史场次 / 拉取失败 / 平台返回空 / 尚未拉取 分开说，都不显示 0 -->
          <div v-else class="panel__body" data-testid="live-session-products-state">
            <div class="lsd__state">
              <p class="lsd__state-title">{{ productStateTitle }}</p>
              <p class="lsd__state-desc">{{ productStateDesc }}</p>
              <p v-if="productErrorMeta" class="lsd__state-meta">{{ productErrorMeta }}</p>
            </div>
          </div>
        </section>

        <!-- 直播间人群：城市 / 性别 / 年龄，进入与成交人数 + 占比 -->
        <section class="panel lsd__drill" data-testid="live-session-audience">
          <div class="panel__head">
            <h3 class="panel__title">
              人群
              <span class="tag-soft">城市 / 性别 / 年龄</span>
            </h3>
            <span class="lsd__drill-meta">
              <template v-if="audienceAvailable">
                采集 {{ formatUtcDateTime(audience.capturedAt) }}
              </template>
              <template v-else>— 不可用</template>
            </span>
          </div>

          <div v-if="!audienceAvailable" class="panel__body" data-testid="live-session-audience-state">
            <div class="lsd__state">
              <p class="lsd__state-title">— 不可用</p>
              <p class="lsd__state-desc">{{ audienceMessage }}</p>
            </div>
          </div>

          <div v-else class="panel__body lsd__aud" data-testid="live-session-audience-table">
            <div v-for="group in audienceGroups" :key="group.key" class="lsd__aud-group">
              <div class="lsd__aud-head">
                <span class="lsd__aud-title">{{ group.label }}</span>
                <span class="lsd__aud-total">
                  进入 {{ group.totalEnter }} · 成交 {{ group.totalPay }}
                </span>
              </div>
              <table class="lsd__aud-table">
                <thead>
                  <tr>
                    <th>取值</th>
                    <th class="num">进入人数</th>
                    <th class="num">成交人数</th>
                    <th class="num">进入占比</th>
                    <th class="num">成交占比</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in group.items" :key="item.label">
                    <td>{{ item.label }}</td>
                    <td class="num">{{ countText(item.enter) }}</td>
                    <td class="num">{{ countText(item.pay) }}</td>
                    <td class="num">{{ ratioText(item.enterShare) }}</td>
                    <td class="num">{{ ratioText(item.payShare) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="lsd__aud-note">
              人群为最新一次快照（每场按需拉取）；占比按同维度同事件现算。
              某一侧人数或占比缺失时显示「—」，不用 0 填。
            </p>
          </div>
        </section>

        <section class="lsd__notes">
          <h4 class="lsd__notes-title">口径与说明</h4>
          <ul class="lsd__notes-list">
            <li v-for="(note, index) in detail.notes || []" :key="index">{{ note }}</li>
          </ul>
        </section>

        <!-- 底部固定汇总：按最终契约分项展示，不强行拼等式 -->
        <div class="lsd__summary" data-testid="live-session-summary">
          <div class="lsd__summary-grid">
            <div class="lsd__summary-item" data-testid="live-session-platform-cost">
              <span class="lsd__summary-label">平台场次消耗</span>
              <b class="lsd__summary-value num">{{ platformCostDisplay }}</b>
              <span class="lsd__summary-tip">{{ platformCostTip }}</span>
              <span v-if="hourBucketSum" class="lsd__summary-warn">平台场次值缺失，用小时桶合计</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-live-screen-cost">
              <span class="lsd__summary-label">直播画面</span>
              <b class="lsd__summary-value num">{{ liveScreenDisplay }}</b>
              <span class="lsd__summary-tip">直播间画面小时桶</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-video-cost">
              <span class="lsd__summary-label">视频素材</span>
              <b class="lsd__summary-value num">{{ videoMaterialDisplay }}</b>
              <span class="lsd__summary-tip">视频素材小时桶</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-ai-cost">
              <span class="lsd__summary-label">AIGC + AI成片（差额估算）</span>
              <b class="lsd__summary-value num">{{ aiCombinedDisplay }}</b>
              <span class="lsd__summary-tip">当前无接口，合并展示；有接口后拆分</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-material-cost">
              <span class="lsd__summary-label">素材归因合计</span>
              <b class="lsd__summary-value num">{{ materialCostDisplay }}</b>
              <span class="lsd__summary-tip">整小时桶估算</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-overflow-cost">
              <span class="lsd__summary-label">差额</span>
              <b class="lsd__summary-value num">{{ overflowDisplay }}</b>
              <span class="lsd__summary-tip">overflowCost</span>
              <span v-if="overflowPositive" class="lsd__summary-warn">素材合计高于平台场次值</span>
            </div>
          </div>
          <p class="lsd__summary-desc">
            素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
            AIGC / AI成片当前无接口，合并展示；有接口后拆分。素材合计可能高于平台场次值，
            高出的部分记 overflowCost，不再用「素材合计 + 未归属 = 平台场次消耗」强行对齐。
          </p>
        </div>
      </template>

      <el-empty v-else-if="!loading" description="暂无场次详情" :image-size="64" />
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, ref } from 'vue'

import MaterialCover from '@/components/common/MaterialCover.vue'
import ProductCover from '@/components/common/ProductCover.vue'
import { fetchLiveAnalysisSession } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import {
  formatMoney,
  formatNumber,
  formatPercent,
  formatRoi,
  formatUtcDateTime,
} from '@/utils/format'
import { InfoFilled, WarningFilled } from '@element-plus/icons-vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // 列表行：详情只带 roomId，账户 ID / 账户名从行上带过来
  session: { type: Object, default: null },
  advertiserName: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const detail = ref(null)
const loading = ref(false)
const error = ref('')
let loadSeq = 0

const PULL_STATUS_LABEL = {
  ok: '已就绪',
  pending: '待拉取',
  empty: '接口返回空',
  error: '拉取失败',
  missing: '尚未拉取',
  permission_denied: '无权限（平台 40002）',
}

const STATUS_DOT = {
  LIVING: '',
  END: 'led--off',
  PAUSE: 'led--warning',
  PREPARING: 'led--warning',
}

const drawerTitle = computed(() => {
  const room = detail.value?.roomTitle || props.session?.roomTitle || props.session?.roomId || '场次'
  return `场次详情 · ${room}`
})

const statusDotClass = (status) => STATUS_DOT[status] || 'led--off'
const isNumericId = (id) => /^\d+$/.test(String(id || ''))
const metricsReady = computed(() => detail.value?.metrics?.available === true)

// 详情数据状态：local_only（v3 停用）/ 真实 40002 / partial / error 分别说明
const detailDataStatus = computed(() => detail.value?.dataStatus || null)
const detailStatus = computed(() => detailDataStatus.value?.status || '')
const detailLocalOnly = computed(
  () => detailStatus.value === 'local_only' || detailDataStatus.value?.localOnly === true,
)
const detailDenied = computed(() => detailStatus.value === 'permission_denied')
const detailPartial = computed(() => detailStatus.value === 'partial')
const detailError = computed(() => detailStatus.value === 'error')
const detailPartialTitle = computed(() => {
  const accounts = detailDataStatus.value?.accounts || []
  const denied = accounts.some((item) => item.status === 'permission_denied')
  return denied ? '部分账户缺少直播场次报表权限' : '部分账户仅本地观测，无法回补'
})
const detailPermissionText = computed(() => {
  const meta = detailDataStatus.value
  if (!meta) return ''
  const parts = []
  if (meta.platformCode) parts.push(`平台码 code=${meta.platformCode}`)
  if (meta.message) parts.push(meta.message)
  if (meta.platformMessage) parts.push(`接口原文：${meta.platformMessage}`)
  if (meta.hint && meta.hint !== meta.message) parts.push(meta.hint)
  return parts.join('；') || '接口未返回说明；指标显示「-」不代表 0。'
})
const detailLocalOnlyText = computed(
  () =>
    detailDataStatus.value?.hint ||
    detailDataStatus.value?.message ||
    'v3 report/live_room/analysis/get 已停用，历史场次仅保留本地已观测记录，无法回补。',
)

// B 场次指标真实 40002：只有这一类才继续用「缺少权限」的说法
const detailMetricsDenied = computed(
  () => detail.value?.metrics?.pullStatus === 'permission_denied',
)
const detailMetricsDeniedText = computed(() => {
  const metrics = detail.value?.metrics
  const parts = []
  if (metrics?.pullError) parts.push(metrics.pullError)
  parts.push('场次指标接口返回 40002，需在千川开放平台确认 B 报表接口权限；指标显示「-」不代表 0。')
  return parts.join('；')
})

// 素材归因合计：最终契约用 attributedCost，materialCostSum 保留为别名
const attributedCost = computed(
  () => detail.value?.attributedCost ?? detail.value?.materialCostSum ?? null,
)

const hourBuckets = computed(() => detail.value?.hourBuckets || [])
const hourBucketSum = computed(() => detail.value?.sessionCostSource === 'hour_bucket_sum')
const platformCostTip = computed(() =>
  hourBucketSum.value ? '小时桶合计' : '平台口径原值',
)
const breakdown = computed(() => detail.value?.typeBreakdown || {})
const overflowPositive = computed(() => Number(detail.value?.overflowCost || 0) > 0)

const money = (value) =>
  value === null || value === undefined || value === '' ? '-' : formatMoney(value)
const yuan = (value) =>
  value === null || value === undefined || value === '' ? '-' : `¥${formatMoney(value)}`
const percent = (value) => formatPercent(value)

// 差额可能为负：负数写成 -¥x.xx，避免出现 ¥-x.xx
const signedMoney = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) {
    return '-'
  }
  return number < 0 ? `-¥${formatMoney(Math.abs(number))}` : `¥${formatMoney(number)}`
}

// 汇总分项：不可用显示「-」，不拿 0 冒充
const materialCostDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(attributedCost.value)
})

const platformCostDisplay = computed(() => {
  const data = detail.value
  if (!data) return '-'
  // 平台场次值缺失、小时桶也没有可用消耗时显示「-」，不用 ¥0.00 冒充
  if (hourBucketSum.value && !(Number(attributedCost.value) > 0)) return '-'
  return yuan(data.sessionCost)
})

const liveScreenDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(breakdown.value.liveScreen)
})

const videoMaterialDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(breakdown.value.videoMaterial)
})

// AIGC / AI成片当前无接口：aigc + aiVideo + residual 合并展示
const aiCombinedDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  const b = breakdown.value
  const total = [b.aigc, b.aiVideo, b.residual].reduce((sum, value) => {
    const number = Number(value)
    return sum + (Number.isFinite(number) ? number : 0)
  }, 0)
  return `¥${formatMoney(total)}`
})

const countOrDash = (value) => {
  const number = Number(value)
  return Number.isFinite(number) ? formatNumber(number) : '-'
}

const overflowDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return signedMoney(data.overflowCost)
})

const displayTime = (text, fallback = '-') => {
  const raw = String(text || '')
  return raw ? raw.slice(0, 16) : fallback
}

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

const metricValue = (value, formatter) => {
  if (!metricsReady.value || value === null || value === undefined || value === '') return '-'
  return formatter(value)
}

const metricItems = computed(() => {
  const m = detail.value?.metrics || {}
  return [
    { key: 'cost', label: '消耗', value: metricValue(m.cost, (v) => `¥${formatMoney(v)}`) },
    { key: 'gmv', label: 'GMV', value: metricValue(m.gmv, (v) => `¥${formatMoney(v)}`) },
    { key: 'roi', label: 'ROI', value: metricValue(m.roi, formatRoi) },
    {
      key: 'settleAmount',
      label: '净成交',
      value: metricValue(m.settleAmount, (v) => `¥${formatMoney(v)}`),
    },
    {
      key: 'settleOrderCount',
      label: '净成交订单',
      value: metricValue(m.settleOrderCount, formatNumber),
    },
    {
      key: 'payOrderCount',
      label: '支付订单',
      value: metricValue(m.payOrderCount, formatNumber),
    },
    {
      key: 'refundAmount',
      label: '退款金额',
      value: metricValue(m.refundAmount, (v) => `¥${formatMoney(v)}`),
    },
    {
      key: 'refundOrderCount',
      label: '退款订单',
      value: metricValue(m.refundOrderCount, formatNumber),
    },
  ]
})

const metricStatusText = computed(() => {
  const m = detail.value?.metrics
  if (!m) return '场次指标未返回'
  if (m.available) {
    const fetched = m.fetchedAt ? formatUtcDateTime(m.fetchedAt) : '-'
    const source = m.roiSource === 'computed' ? 'ROI 由 GMV ÷ 消耗计算' : 'ROI 取平台原值'
    return `场次指标已就绪 · ${source} · 取数时间 ${fetched}`
  }
  const status = PULL_STATUS_LABEL[m.pullStatus] || m.pullStatus || '未就绪'
  const reason = m.pullError ? ` · ${m.pullError}` : ''
  return `场次指标未就绪：${status}${reason}；指标显示「-」不代表 0`
})

const adCostNote = computed(() => {
  const m = detail.value?.metrics
  if (!m || m.adCostRaw === null || m.adCostRaw === undefined) return ''
  const unit = m.adCostUnit === 'unknown' ? '单位未标注' : m.adCostUnit
  return `抖音号维度消耗原值 ${m.adCostRaw}（${unit}）仅用于核对，未计入本场消耗。`
})

const mismatchText = computed(() => {
  const w = detail.value?.window || {}
  const parts = []
  if (w.mismatchReason) parts.push(w.mismatchReason)
  if (w.statusEventAt) {
    parts.push(`本地状态事件：${w.statusEventAt}${w.statusEventStatus ? `（${w.statusEventStatus}）` : ''}`)
  }
  if (w.startTimeRaw) parts.push(`平台开播原文：${w.startTimeRaw}`)
  if (w.endTimeRaw) parts.push(`平台关播原文：${w.endTimeRaw}`)
  return parts.join('；') || '场次时间与本地状态事件相差超过 10 分钟。'
})

const materials = computed(() => detail.value?.materials || [])

// ---------- 场次 × 商品 ----------
const products = computed(() => detail.value?.products || [])
const productsStatus = computed(() => detail.value?.productsStatus || 'not_pulled')
// available=false 一律不渲染表格，也不把「0 个」当成取数结果
const productsAvailable = computed(
  () => detail.value?.productsAvailable === true && products.value.length > 0,
)
const PRODUCT_STATUS_LABEL = {
  ok: '已就绪',
  not_pulled: '尚未拉取',
  empty: '平台返回空',
  unavailable: '历史场次不可用',
  error: '拉取失败',
}
const productStatusText = computed(
  () => PRODUCT_STATUS_LABEL[productsStatus.value] || productsStatus.value,
)
const productTag = computed(() =>
  productsAvailable.value ? '平台商品维度' : productStatusText.value,
)
// product_list 没有金额单位：unknown 时只展示平台原值，绝不按元/分换算
const productUnitUnknown = computed(() => {
  const unit = detail.value?.productUnit
  return !unit || unit === 'unknown'
})
const unitValue = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return formatMoney(number)
}
const countText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return formatNumber(number)
}
const roiText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return formatRoi(number)
}
// 占比：真实 0 显示 0.00%，只有缺失才显示「—」
const ratioText = (value) => {
  const number = Number(value)
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—'
  return `${formatMoney(number * 100, 2)}%`
}
const productEmpty = computed(
  () =>
    productsStatus.value === 'empty' ||
    (productsStatus.value === 'ok' && !products.value.length),
)
const productStateTitle = computed(() => {
  if (productsStatus.value === 'unavailable') return '历史场次商品维度不可用（已实测一次）'
  if (productsStatus.value === 'error') return '商品维度拉取失败'
  if (productEmpty.value) return '平台返回空：本场没有商品维度记录'
  return '尚未拉取商品维度'
})
const productStateDesc = computed(() => {
  const message = detail.value?.productsMessage || ''
  if (productsStatus.value === 'unavailable') {
    return (
      message ||
      '商品接口 product_list 没有 date_time，只有当日场次能按场取到商品；历史场次不做回补，也不按 0 个商品计。'
    )
  }
  if (productsStatus.value === 'error') {
    return message || '平台接口返回失败，商品表暂不可用；显示「—」不代表 0。'
  }
  if (productEmpty.value) {
    return message || '接口调用成功但没有返回商品行；这不等于「本场 0 个商品消耗」。'
  }
  return message || '打开详情时会按需补齐商品维度，稍后重试或等后台同步完成。'
})
// 错误里带平台 code / request_id（后端返回了才展示，不自己编）
const productErrorMeta = computed(() => {
  const data = detail.value || {}
  const parts = []
  const code = data.productsCode ?? data.productsPlatformCode
  const requestId = data.productsRequestId
  if (code !== null && code !== undefined && code !== '') parts.push(`平台 code=${code}`)
  if (requestId) parts.push(`request_id=${requestId}`)
  return parts.join(' · ')
})

// ---------- 直播间人群 ----------
const audience = computed(() => detail.value?.audience || {})
const AUDIENCE_STATUS_LABEL = {
  ok: '已就绪',
  not_pulled: '尚未拉取',
  empty: '接口返回空',
  unavailable: '历史场次不可用',
  error: '拉取失败',
}
const AUDIENCE_GROUPS = [
  { key: 'city', label: '城市' },
  { key: 'gender', label: '性别' },
  { key: 'age', label: '年龄' },
]
const audienceGroups = computed(() => {
  const data = audience.value
  return AUDIENCE_GROUPS.map((group) => {
    const items = Array.isArray(data[group.key]) ? data[group.key] : []
    const totals = data.totals?.[group.key] || {}
    return {
      key: group.key,
      label: group.label,
      items,
      totalEnter: countText(totals.enter),
      totalPay: countText(totals.pay),
    }
  }).filter((group) => group.items.length)
})
// available=false 一律「— 不可用」，不渲染 0 行
const audienceAvailable = computed(() => {
  if (detail.value?.audienceAvailable === false) return false
  return audience.value.available === true && audienceGroups.value.length > 0
})
const audienceMessage = computed(() => {
  const status = audience.value.status || detail.value?.audienceStatus || 'not_pulled'
  const label = AUDIENCE_STATUS_LABEL[status] || status
  return (
    [label, audience.value.message].filter(Boolean).join('；') ||
    '直播间人群接口暂未返回数据'
  )
})

const reset = () => {
  detail.value = null
  error.value = ''
  loading.value = false
  loadSeq += 1
}

const load = async () => {
  const row = props.session
  if (!row?.roomId || !row?.advertiserId) {
    error.value = '缺少 roomId / advertiserId，无法加载场次详情'
    detail.value = null
    return
  }
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  try {
    // 同一 roomId 可能跨天/同日多场：把列表行的 statDate 与 startAt 一起带上，
    // 后端按它们定位到点开的那一场；都不带时后端退回取最新一场。
    const params = { advertiserId: row.advertiserId }
    if (row.statDate) params.statDate = row.statDate
    if (row.startAt) params.startAt = row.startAt
    const data = await fetchLiveAnalysisSession(
      row.roomId,
      params,
      { silent: true },
    )
    if (seq !== loadSeq) return
    detail.value = data
  } catch (err) {
    if (seq !== loadSeq) return
    detail.value = null
    error.value = describeApiError(err)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}
</script>

<style scoped>
.lsd {
  min-height: 240px;
}

.lsd__alert {
  margin-bottom: 12px;
}

.lsd__alert-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
}

.lsd__alert-text {
  flex: 1;
  min-width: 200px;
  line-height: 1.7;
  word-break: break-word;
}

.lsd__caliber {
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

.lsd__caliber-icon {
  margin-top: 2px;
  color: var(--qc-warning);
  flex: none;
}

.lsd__caliber-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--qc-warning);
}

.lsd__caliber-desc {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.lsd__head {
  display: flex;
  gap: 20px;
  flex-wrap: wrap;
  justify-content: space-between;
  padding-bottom: 12px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--qc-line);
}

.lsd__head-main {
  display: flex;
  align-items: center;
  gap: 10px;
}

.lsd__status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__mismatch {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0 7px;
  border: 1px solid rgba(179, 38, 30, 0.4);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
  color: var(--qc-danger);
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
}

.lsd__meta {
  display: grid;
  grid-template-columns: repeat(3, minmax(180px, auto));
  gap: 6px 24px;
  margin: 0;
  font-size: 12px;
}

.lsd__meta div {
  display: flex;
  gap: 8px;
  min-width: 0;
}

.lsd__meta dt {
  flex: none;
  color: var(--qc-ink-3);
}

.lsd__meta dd {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink-2);
}

.lsd__metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
  border-top: 1px solid var(--qc-line);
  border-bottom: 1px solid var(--qc-line);
}

.lsd__metric {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 14px 10px 0;
  border-right: 1px solid var(--qc-line);
}

.lsd__metric:nth-child(4n) {
  border-right: 0;
  padding-right: 0;
}

.lsd__metric-label {
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--qc-ink-3);
}

.lsd__metric-value {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.15;
}

.lsd__metric-tip {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.lsd__metric-note {
  margin: 8px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lsd__metric-note--warn {
  color: var(--qc-warning);
  font-weight: 600;
}

.lsd__drill {
  margin-top: 16px;
  overflow: hidden;
}

.lsd__drill-meta {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.lsd__material-title {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink);
}

.lsd__type {
  font-size: 12px;
  color: var(--qc-ink-2);
}

.lsd__bucket {
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

.lsd__hour-tip {
  max-width: 360px;
  line-height: 1.7;
  white-space: normal;
}

.lsd__hours {
  margin-top: 12px;
  padding: 8px 12px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  font-size: 11.5px;
}

.lsd__hours-summary {
  cursor: pointer;
  color: var(--qc-ink-2);
  list-style: none;
}

.lsd__hours-summary::-webkit-details-marker {
  display: none;
}

.lsd__hours-summary::before {
  content: '▸';
  display: inline-block;
  width: 14px;
  color: var(--qc-ink-3);
}

.lsd__hours[open] .lsd__hours-summary::before {
  content: '▾';
}

.lsd__hours-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 6px;
  margin-top: 8px;
}

.lsd__hour {
  padding: 1px 6px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-card);
  font-variant-numeric: tabular-nums;
  color: var(--qc-ink-2);
}

.lsd__cover-fallback {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 5px;
  background: var(--qc-bg-soft);
  font-size: 10px;
  color: var(--qc-ink-3);
}

/* 商品：单位未标注提示 + 未就绪四态（历史/失败/空/未拉取） */
.lsd__unit-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0 14px 8px;
  padding: 6px 10px;
  border: 1px solid rgba(162, 98, 0, 0.3);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-warning-soft);
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-warning);
}

.lsd__unit-help {
  margin-left: 2px;
  font-size: 11px;
  color: var(--qc-ink-3);
  cursor: help;
  vertical-align: -1px;
}

.lsd__state {
  padding: 10px 2px;
}

.lsd__state-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink-2);
}

.lsd__state-desc {
  margin: 4px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lsd__state-meta {
  margin: 6px 0 0;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: var(--qc-ink-3);
}

/* 人群：城市 / 性别 / 年龄三组并排，窄屏自动单列 */
.lsd__aud {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px 16px;
}

.lsd__aud-group {
  min-width: 0;
}

.lsd__aud-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--qc-line);
}

.lsd__aud-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__aud-total {
  font-size: 10.5px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
}

.lsd__aud-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}

.lsd__aud-table th,
.lsd__aud-table td {
  padding: 3px 4px;
  text-align: left;
  font-weight: 400;
  color: var(--qc-ink-2);
  border-bottom: 1px dashed var(--qc-line);
}

.lsd__aud-table th {
  font-size: 10.5px;
  font-weight: 600;
  color: var(--qc-ink-3);
}

.lsd__aud-table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.lsd__aud-note {
  grid-column: 1 / -1;
  margin: 0;
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

@media (max-width: 1100px) {
  .lsd__aud {
    grid-template-columns: 1fr;
  }
}

.lsd__notes {
  margin-top: 16px;
  padding-top: 10px;
  border-top: 1px dashed var(--qc-line);
}

.lsd__notes-title {
  margin: 0 0 6px;
  font-size: 12.5px;
  color: var(--qc-ink);
}

.lsd__notes-list {
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--qc-ink-3);
}

/* 底部固定汇总：平台 / 直播画面 / 视频素材 / AIGC+AI成片 / 素材合计 / 差额 */
.lsd__summary {
  position: sticky;
  bottom: -20px;
  z-index: 2;
  margin: 16px -20px -20px;
  padding: 12px 20px;
  border-top: 1px solid var(--qc-line);
  background: var(--qc-card);
  box-shadow: 0 -6px 12px rgba(17, 22, 26, 0.05);
}

.lsd__summary-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
}

.lsd__summary-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding-right: 12px;
  border-right: 1px solid var(--qc-line);
}

.lsd__summary-item:last-child {
  padding-right: 0;
  border-right: 0;
}

.lsd__summary-label {
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--qc-ink-3);
}

.lsd__summary-value {
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.2;
  color: var(--qc-ink);
}

.lsd__summary-tip {
  font-size: 10.5px;
  line-height: 1.45;
  color: var(--qc-ink-3);
}

.lsd__summary-warn {
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--qc-danger);
}

.lsd__summary-desc {
  margin: 8px 0 0;
  font-size: 10.5px;
  line-height: 1.65;
  color: var(--qc-ink-3);
}

@media (max-width: 1100px) {
  .lsd__metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .lsd__metric:nth-child(4n) {
    border-right: 1px solid var(--qc-line);
    padding-right: 14px;
  }

  .lsd__metric:nth-child(2n) {
    border-right: 0;
    padding-right: 0;
  }

  .lsd__meta {
    grid-template-columns: repeat(2, minmax(160px, auto));
  }

  .lsd__summary-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .lsd__summary-item:nth-child(3n) {
    padding-right: 0;
    border-right: 0;
  }
}
</style>
