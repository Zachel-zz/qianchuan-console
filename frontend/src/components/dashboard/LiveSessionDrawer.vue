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
        <!-- 口径提示常驻：素材估算 / 场次平台口径 / token 校准前待校准 -->
        <div class="lsd__caliber" data-testid="live-session-caliber">
          <el-icon class="lsd__caliber-icon"><WarningFilled /></el-icon>
          <div>
            <p class="lsd__caliber-title">
              素材消耗为估算，场次指标为平台口径；真实 token 校准前场次指标待校准
            </p>
            <p class="lsd__caliber-desc">
              素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
              场次归因窗口延到下一场同账户开播前，最后一场按下播 +15 分钟封顶，下播后滑翔消耗已归上一场；
              素材合计与平台场次消耗的差额见 overflowCost。两侧口径不同，不可直接相加或互相校验。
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

        <!-- 素材归因窗口：下一场切割 / 最后一场滑翔封顶 / 直播中 -->
        <div v-if="attributionWindow" class="lsd__attribution" data-testid="live-session-attribution">
          <span class="lsd__attribution-title">素材归因窗口</span>
          <span class="num">
            {{ displayTime(attributionWindow.startAt) }} ~
            {{ displayTime(attributionWindow.endAt) }}
          </span>
          <span class="lsd__attribution-basis">{{ endBasisText }}</span>
          <span v-if="attributionWindow.tailMinutes">
            滑翔封顶 {{ attributionWindow.tailMinutes }} 分钟
          </span>
          <span v-if="matchText">· {{ matchText }}</span>
          <span v-if="attributionWindow.nextSessionStartAt" class="num">
            · 下一场 {{ displayTime(attributionWindow.nextSessionStartAt) }}
            （{{ attributionWindow.nextSessionRoomId }}）
          </span>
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
                共 {{ materials.length }} 条 · 素材归因合计 ¥{{ money(attributedCost) }}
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
                  <span v-else class="lsd__cover-fallback">素材</span>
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
              <el-table-column label="其中核心 / 滑翔" width="150" align="right">
                <template #default="{ row }">
                  <div class="lsd__split num">
                    <span>核心 ¥{{ money(row.coreCost) }}</span>
                    <span class="lsd__split-tail">滑翔 ¥{{ money(row.tailCost) }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="整桶数" width="78" align="right">
                <template #default="{ row }">
                  <span class="num">{{ formatNumber(row.bucketCount) }}</span>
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

        <section class="lsd__notes">
          <h4 class="lsd__notes-title">口径与说明</h4>
          <ul class="lsd__notes-list">
            <li v-for="(note, index) in detail.notes || []" :key="index">{{ note }}</li>
          </ul>
        </section>

        <!-- 底部固定汇总：六段分开显示，不强行拼「素材合计 + 未归属 = 场次消耗」 -->
        <div class="lsd__summary" data-testid="live-session-summary">
          <div class="lsd__summary-grid">
            <div class="lsd__summary-item" data-testid="live-session-material-cost">
              <span class="lsd__summary-label">素材归因合计</span>
              <b class="lsd__summary-value num">{{ materialCostDisplay }}</b>
              <span class="lsd__summary-tip">整小时桶估算</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-core-cost">
              <span class="lsd__summary-label">其中核心段</span>
              <b class="lsd__summary-value num">{{ coreCostDisplay }}</b>
              <span class="lsd__summary-tip">[开播, 下播)</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-tail-cost">
              <span class="lsd__summary-label">其中滑翔段</span>
              <b class="lsd__summary-value num">{{ tailCostDisplay }}</b>
              <span class="lsd__summary-tip">下播后归上一场</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-platform-cost">
              <span class="lsd__summary-label">平台场次消耗</span>
              <b class="lsd__summary-value num">{{ platformCostDisplay }}</b>
              <span class="lsd__summary-tip">平台口径原值</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-unassigned-cost">
              <span class="lsd__summary-label">未归属</span>
              <b class="lsd__summary-value num">{{ unassignedDisplay }}</b>
              <span class="lsd__summary-tip">核心窗口未归到素材</span>
            </div>
            <div class="lsd__summary-item" data-testid="live-session-overflow-cost">
              <span class="lsd__summary-label">差额</span>
              <b class="lsd__summary-value num">{{ overflowDisplay }}</b>
              <span class="lsd__summary-tip">overflowCost</span>
            </div>
          </div>
          <p class="lsd__summary-desc">
            素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
            下播后滑翔消耗已归上一场；素材合计与平台场次消耗的差额见 overflowCost。
            素材归因合计可能高于平台场次消耗，高出的部分就是滑翔 / 跨场差，
            不再用「素材合计 + 未归属 = 平台场次消耗」强行对齐。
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
import { fetchLiveAnalysisSession } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import {
  formatMoney,
  formatNumber,
  formatPercent,
  formatRoi,
  formatUtcDateTime,
} from '@/utils/format'
import { WarningFilled } from '@element-plus/icons-vue'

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

// 素材归因合计：最终契约用 attributedCost，materialCostSum 保留为别名
const attributedCost = computed(
  () => detail.value?.attributedCost ?? detail.value?.materialCostSum ?? null,
)

const attributionWindow = computed(() => detail.value?.attributionWindow || null)

const END_BASIS_LABEL = {
  next_session: '结束依据：下一场开播切割',
  tail_cap: '结束依据：下播 + 滑翔封顶',
  living: '结束依据：直播中，截至当前',
}
const MATCH_LABEL = {
  same_aweme: '同抖音号优先',
  same_account: '同账户',
}
const endBasisText = computed(
  () => END_BASIS_LABEL[attributionWindow.value?.endBasis] || '结束依据：待确认',
)
const matchText = computed(() => MATCH_LABEL[attributionWindow.value?.match] || '')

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

// 四段汇总分开显示：不可用显示「-」，不拿 0 冒充
const materialCostDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(attributedCost.value)
})

const coreCostDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(data.coreAttributedCost)
})

const tailCostDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(data.tailCost)
})

const platformCostDisplay = computed(() => {
  const data = detail.value
  if (!metricsReady.value) return '-'
  return yuan(data.sessionCost)
})

const unassignedDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable) return '-'
  return yuan(data.unassignedCost)
})

const overflowDisplay = computed(() => {
  const data = detail.value
  if (!data?.drilldownAvailable || !metricsReady.value) return '-'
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

.lsd__attribution {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-bottom: 12px;
  padding: 7px 12px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  font-size: 11.5px;
  color: var(--qc-ink-2);
}

.lsd__attribution-title {
  font-weight: 700;
  color: var(--qc-ink);
}

.lsd__attribution-basis {
  color: var(--qc-ink-3);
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

.lsd__split {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 11px;
  line-height: 1.45;
}

.lsd__split-tail {
  color: var(--qc-warning);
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

/* 底部固定四段汇总：素材归因 / 其中滑翔 / 平台场次 / 未归属差额 */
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
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10.5px;
  color: var(--qc-ink-3);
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
