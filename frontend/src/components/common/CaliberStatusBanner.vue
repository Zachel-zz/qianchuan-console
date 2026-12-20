<template>
  <section
    class="caliber"
    :class="`caliber--${tone}`"
    data-testid="qc-caliber-banner"
    :data-state="tone"
  >
    <div class="caliber__row">
      <span class="caliber__dot" aria-hidden="true" />
      <strong
        class="caliber__state"
        data-testid="qc-banner-readiness"
        :data-state="readinessState"
        :data-label="stateText"
        :data-source="statusSource"
      >
        {{ stateText }}
      </strong>
      <el-tooltip :content="bindingTip" placement="top" :show-after="120">
        <span
          class="caliber__meta"
          data-testid="qc-banner-binding"
          :data-state="bindingState"
          :data-rate="bindingRate ?? ''"
        >
          四要素绑定率 {{ bindingText }}
        </span>
      </el-tooltip>
      <span class="caliber__sep">·</span>
      <!-- 商品ID覆盖单列：不参与四要素绑定率，四要素仍按严格全命中 -->
      <el-tooltip :content="productCoverageTip" placement="top" :show-after="120">
        <span
          class="caliber__meta"
          data-testid="qc-banner-product-coverage"
          :data-state="productCoverageState"
          :data-rate="productCoverageRate ?? ''"
        >
          商品ID覆盖（今日） {{ productCoverageText }}
        </span>
      </el-tooltip>
      <span class="caliber__sep">·</span>
      <el-tooltip
        content="C-2 未定：只显示后端返回的当前 data_period 分区，不把合并口径写成默认"
        placement="top"
        :show-after="120"
      >
        <span
          class="caliber__meta caliber__meta--partition"
          data-testid="qc-banner-partition"
          :data-period="contract?.dataPeriod || 'unknown'"
        >
          当前分区：{{ partitionText }}
        </span>
      </el-tooltip>
      <span class="caliber__sep">·</span>
      <el-tooltip content="含品牌/含佣金，待核" placement="top" :show-after="120">
        <span class="caliber__pill" data-testid="qc-banner-cost-scope" data-state="pending">
          消耗口径待核
        </span>
      </el-tooltip>
      <span class="caliber__sep">·</span>
      <span
        class="caliber__meta"
        :class="{ 'caliber__meta--error': Boolean(contractError) }"
        data-testid="qc-banner-contract"
        :data-state="contractState"
        :data-ok-count="contractOkCount"
        :data-topic-count="topicRows.length"
      >
        报表契约 {{ contractText }}
      </span>
      <span class="caliber__sep">·</span>
      <el-tooltip :content="healthError || 'GET /api/v1/health'" placement="top" :show-after="120">
        <span
          class="caliber__meta"
          :class="{ 'caliber__meta--error': Boolean(healthError) }"
          data-testid="qc-banner-health"
          data-source="health"
          :data-state="healthState"
        >
          服务 {{ healthText }}
        </span>
      </el-tooltip>
      <el-button
        link
        type="primary"
        size="small"
        class="caliber__more"
        data-testid="qc-banner-details-trigger"
        @click="detailsVisible = true"
      >
        查看缺口
      </el-button>
    </div>
    <p v-if="statusError" class="caliber__hint" data-testid="qc-banner-status-error">
      口径状态接口暂不可用：{{ statusError }}。页面数据不受影响，仍可正常查看与操作。
    </p>

    <el-drawer v-model="detailsVisible" title="口径状态与缺口明细" size="540px">
      <div class="caliber-detail" data-testid="qc-banner-details">
        <p class="caliber-detail__lead">
          {{ readiness?.message || statusError || '口径状态接口暂不可用，无法读取绑定率与缺口。' }}
        </p>
        <p class="caliber-detail__text">
          服务健康：{{ healthText }}
          <template v-if="healthError">（{{ healthError }}）</template>
        </p>
        <p class="caliber-detail__text">
          readiness.bindingRate：{{ bindingRate === null ? '— 不可用' : pct(bindingRate) }}；
          阈值 alert {{ pct(readiness?.thresholds?.alert) }} / stop
          {{ pct(readiness?.thresholds?.stop) }}
        </p>

        <h4 class="caliber-detail__title">四要素绑定率</h4>
        <table v-if="elementRows.length" class="caliber-detail__table">
          <thead>
            <tr>
              <th>要素</th>
              <th class="num">已绑定</th>
              <th class="num">绑定率</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in elementRows" :key="item.key">
              <td>{{ item.name }}</td>
              <td class="num">{{ item.bound }}</td>
              <td class="num">{{ pct(item.rate) }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="caliber-detail__empty">暂无绑定率数据（库内可能还没有素材级快照）。</p>

        <h4 class="caliber-detail__title">商品ID覆盖（今日）</h4>
        <p class="caliber-detail__text" data-testid="qc-banner-product-coverage-detail">
          今日 {{ productCoverage?.todaySessionsWithProducts ?? 0 }}/{{
            productCoverage?.todaySessions ?? 0
          }}
          场有商品维度记录，todayCoverageRate =
          {{ productCoverageRate === null ? '— 不可用' : pct(productCoverageRate) }}；
          当前窗口 {{ productCoverage?.sessionsWithProducts ?? 0 }}/{{ productCoverage?.sessions ?? 0 }}
          场（{{ pct(productCoverage?.coverageRate) }}，被历史场次拉低，不作为劣化指标）。
        </p>
        <p class="caliber-detail__text">
          历史场次商品维度不可用（product_list 无 date_time），不计入今日覆盖率，也不按 0 个商品计；
          excludedFromBindingRate={{ productCoverage?.excludedFromBindingRate === true ? 'true' : '—' }}，
          四要素绑定率仍按严格全命中计算，商品维度不进入其分子分母。
        </p>

        <h4 class="caliber-detail__title">指标登记表</h4>
        <p class="caliber-detail__text">
          共 {{ registry?.total ?? 0 }} 项，登记完整 {{ registry?.complete ?? 0 }} 项，
          完整率 {{ pct(registry?.completenessRate) }}；待核 {{ registry?.pending ?? 0 }} 项。
        </p>

        <h4 class="caliber-detail__title">首要缺口</h4>
        <ul v-if="gaps.length" class="caliber-detail__gaps">
          <li
            v-for="gap in gaps"
            :key="gap.code"
            data-testid="qc-banner-gap"
            :data-code="gap.code"
          >
            <b>{{ gap.item }}</b>
            <span>{{ gap.impact }}</span>
            <p>{{ gap.detail }}</p>
          </li>
        </ul>
        <p v-else class="caliber-detail__empty">当前没有返回缺口。</p>

        <h4 class="caliber-detail__title">报表契约自检</h4>
        <p class="caliber-detail__text">
          {{ contractError || `4 个乘方 topic 中 ${contractOkCount} 个字段声明可用。` }}
          <template v-if="!contractError && contract?.reason">失败原因：{{ contract.reason }}</template>
        </p>
        <ul v-if="topicRows.length" class="caliber-detail__topics">
          <li
            v-for="item in topicRows"
            :key="item.key"
            data-testid="qc-banner-contract-topic"
            :data-topic="item.key"
            :data-state="item.ok ? 'ok' : 'error'"
            :data-code="item.code || ''"
          >
            <div class="caliber-detail__topic-main">
              <span class="caliber-detail__topic-name">{{ item.key }}</span>
              <span :class="item.ok ? 'is-ok' : 'is-error'">
                {{ item.ok ? '可用' : '请求失败' }}
              </span>
            </div>
            <div v-if="item.ok" class="caliber-detail__topic-meta">
              code {{ item.code || '—' }} · metrics {{ item.metrics.length }} ·
              dimensions {{ item.dimensions.length }} · max_day {{ item.maxDay || '—' }} ·
              raw {{ item.hasRaw ? '有' : '—' }}
              <template v-if="item.maxDayByHour">· max_day_by_hour {{ item.maxDayByHour }}</template>
            </div>
            <!-- 平台 code!=0：只给请求失败原因，不展示 0 个指标/维度，避免被读成「账号未绑定」 -->
            <div v-else class="caliber-detail__topic-meta caliber-detail__topic-error">
              请求失败 · code {{ item.code !== '' ? item.code : '—' }} ·
              {{ item.reason || '上游未返回原因' }}
            </div>
          </li>
        </ul>

        <p class="caliber-detail__note">
          消耗口径（C-5）尚未确认：综合成本含品牌投放、含达人佣金，当前按「含品牌/含佣金，待核」展示。
        </p>
      </div>
    </el-drawer>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import { fetchM0Status, fetchSystemContract, fetchSystemHealth } from '@/api/modules/ops'
import { reportDataPeriodLabel } from '@/constants/metricMeta'

const status = ref(null)
const contract = ref(null)
const health = ref(null)
const statusError = ref('')
const contractError = ref('')
const healthError = ref('')
// readiness 只认 /m0/status；不再从 binding-report 反推
const statusSource = ref('m0-status')
const detailsVisible = ref(false)

const load = async () => {
  const [statusResult, contractResult, healthResult] = await Promise.allSettled([
    fetchM0Status(),
    fetchSystemContract(),
    fetchSystemHealth(),
  ])
  if (statusResult.status === 'fulfilled' && statusResult.value?.readiness) {
    status.value = statusResult.value
    statusSource.value = 'm0-status'
  } else {
    // /m0/status 失败或缺少 readiness：一律降级为「自检不可用」，不阻塞页面
    statusSource.value = 'error'
    statusError.value =
      statusResult.status === 'rejected'
        ? statusResult.reason?.response?.data?.detail ||
          statusResult.reason?.message ||
          '接口请求失败'
        : '响应缺少 readiness'
  }
  if (contractResult.status === 'fulfilled') {
    const data = contractResult.value || {}
    contract.value = data
    // ok / partial 都算「读到了有效自检」；只有全部失败（error）或缺 topics 才整体降级。
    // partial 时保留 okCount，按实际成功数展示，不把参数错误算成 0%。
    if (data.status !== 'ok' && data.status !== 'partial') {
      contractError.value = data.reason || '自检不可用'
    } else if (!Object.keys(data.topics || {}).length) {
      contractError.value = '自检不可用：响应缺少 topics'
    }
  } else {
    contractError.value =
      contractResult.reason?.response?.data?.detail || contractResult.reason?.message || '自检不可用'
  }
  if (healthResult.status === 'fulfilled' && healthResult.value?.status === 'ok') {
    health.value = healthResult.value
  } else {
    healthError.value =
      healthResult.status === 'rejected'
        ? healthResult.reason?.response?.data?.detail ||
          healthResult.reason?.message ||
          '健康检查失败'
        : '健康检查未返回 ok'
  }
}

const readiness = computed(() => status.value?.readiness || null)
const stateText = computed(() => {
  if (statusError.value) return '自检不可用'
  return readiness.value?.label || '口径状态读取中'
})
const tone = computed(() => {
  if (statusError.value) return 'unknown'
  if (!readiness.value) return 'unknown'
  // 统计超时/后台刷新中：降级不是「不可用」，用黄色提示，不把整块判红
  if (status.value?.degraded) return 'warn'
  if (readiness.value.state === '就绪') return 'ok'
  if (readiness.value.state === '部分待核') return 'warn'
  return 'danger'
})
const readinessState = computed(() => {
  if (statusError.value) return 'error'
  const state = readiness.value?.state
  if (state === '就绪') return 'ready'
  if (state === '部分待核') return 'partial'
  if (state === '未就绪') return 'not-ready'
  return 'loading'
})
const healthState = computed(() => {
  if (healthError.value) return 'error'
  return health.value?.status === 'ok' ? 'ok' : 'loading'
})
const healthText = computed(() => {
  if (healthError.value) return '不可用'
  return health.value?.status === 'ok' ? '正常' : '检查中'
})
const pct = (value) => {
  const number = Number(value)
  return Number.isFinite(number) ? `${(number * 100).toFixed(1)}%` : '—'
}
// readiness 口径：绑定率只取 readiness.bindingRate
const bindingRate = computed(() => {
  const value = readiness.value?.bindingRate
  if (value === null || value === undefined) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
})
const binding = computed(() => status.value?.binding || null)
const bindingAvailable = computed(() => {
  if (bindingRate.value === null) return false
  // 有 denominator 时以它判断是否有可校验样本，避免 0/0 被展示成 0%
  if (binding.value && binding.value.denominator !== undefined) {
    return binding.value.denominator > 0
  }
  return true
})
const bindingState = computed(() => (bindingAvailable.value ? 'available' : 'unavailable'))
const bindingText = computed(() => {
  if (!bindingAvailable.value) return '— 不可用'
  const denominator = binding.value?.denominator
  const count = binding.value?.allFour
  return denominator ? `${pct(bindingRate.value)}（${count}/${denominator}）` : pct(bindingRate.value)
})
const bindingTip = computed(() => {
  if (!bindingAvailable.value) {
    if (statusError.value) return '自检不可用：无法读取 readiness.bindingRate'
    return readiness.value?.message || '库内没有可校验的素材快照'
  }
  const thresholds = readiness.value?.thresholds || {}
  const tips = []
  if (thresholds.alert !== undefined && thresholds.alert !== null) {
    tips.push(`≥ ${pct(thresholds.alert)} 就绪`)
  }
  if (thresholds.stop !== undefined && thresholds.stop !== null) {
    tips.push(`< ${pct(thresholds.stop)} 未就绪`)
  }
  const thresholdText = tips.length ? `；阈值：${tips.join('，')}` : ''
  return `readiness.bindingRate=${pct(bindingRate.value)}${thresholdText}`
})
// 商品ID覆盖单列：只读 productCoverage.todayCoverageRate，不参与四要素绑定率
const productCoverage = computed(() => status.value?.productCoverage || null)
const productCoverageRate = computed(() => {
  const value = productCoverage.value?.todayCoverageRate
  if (value === null || value === undefined) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
})
const productCoverageState = computed(() =>
  productCoverageRate.value === null ? 'unavailable' : 'available',
)
const productCoverageText = computed(() => {
  if (productCoverageRate.value === null) return '— 不可用'
  const coverage = productCoverage.value || {}
  const withProducts = coverage.todaySessionsWithProducts
  const total = coverage.todaySessions
  return Number(total) > 0
    ? `${pct(productCoverageRate.value)}（${withProducts}/${total}）`
    : pct(productCoverageRate.value)
})
const productCoverageTip = computed(() => {
  const coverage = productCoverage.value
  if (!coverage) return '/m0/status 未返回 productCoverage，商品覆盖率暂不可用'
  return [
    `todayCoverageRate=${pct(coverage.todayCoverageRate)}（今日 ${coverage.todaySessionsWithProducts}/${coverage.todaySessions} 场）`,
    `窗口覆盖 ${pct(coverage.coverageRate)}（${coverage.sessionsWithProducts}/${coverage.sessions} 场，历史场次天然拿不到商品）`,
    coverage.excludedFromBindingRate === true
      ? '历史不计入；四要素绑定率仍按严格全命中，商品不进入其分子分母'
      : '商品维度与四要素绑定率分开统计',
  ].join('；')
})
// C-2 未定：分区只取契约接口返回的 data_period，取不到就写未知，绝不写死
const partitionText = computed(() =>
  contract.value?.dataPeriod ? reportDataPeriodLabel(contract.value.dataPeriod) : '当前分区未知',
)
const registry = computed(() => status.value?.registry || null)
const gaps = computed(() => status.value?.topGaps || [])

const elementRows = computed(() => {
  const elements = binding.value?.elements || {}
  return Object.entries(elements).map(([key, item]) => ({
    key,
    name: item?.name || key,
    bound: item?.bound ?? 0,
    rate: item?.rate,
  }))
})

const topicRows = computed(() => {
  const topics = contract.value?.topics || {}
  return Object.entries(topics).map(([key, item]) => ({
    key,
    ok: item?.status === 'ok',
    status: item?.status || 'missing',
    reason: item?.reason || '',
    code: item?.code || '',
    metrics: item?.metrics || [],
    dimensions: item?.dimensions || [],
    maxDay: item?.max_day || '',
    maxDayByHour: item?.max_day_by_hour || '',
    hasRaw: item?.raw !== undefined && item?.raw !== null,
  }))
})
const contractOkCount = computed(() => topicRows.value.filter((item) => item.ok).length)
const contractFailedCount = computed(() => topicRows.value.length - contractOkCount.value)
const contractState = computed(() => {
  if (contractError.value) return 'unavailable'
  if (!contract.value) return 'loading'
  return contractOkCount.value === topicRows.value.length ? 'ok' : 'partial'
})
const contractText = computed(() => {
  if (contractError.value) return '自检不可用'
  if (!topicRows.value.length) return '读取中'
  if (!contractFailedCount.value) return `${contractOkCount.value}/${topicRows.value.length} 可用`
  // 部分失败按实际成功数展示，并显式标出失败项数量（平台 code!=0 不等于「未绑定」）
  return `${contractOkCount.value}/${topicRows.value.length} 可用 · ${contractFailedCount.value} 项请求失败`
})

onMounted(load)
</script>

<style scoped>
.caliber {
  margin-bottom: 14px;
  padding: 8px 12px;
  border: 1px solid var(--qc-line);
  border-left: 3px solid var(--qc-ink-3);
  border-radius: var(--qc-radius);
  background: var(--qc-card);
}

.caliber--ok {
  border-left-color: var(--qc-success);
}

.caliber--warn {
  border-left-color: var(--qc-warning);
}

.caliber--danger {
  border-left-color: var(--qc-danger);
}

.caliber--unknown {
  border-left-color: var(--qc-ink-3);
  background: var(--qc-inset);
}

.caliber__row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.caliber__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--qc-ink-3);
  flex: none;
}

.caliber--ok .caliber__dot {
  background: var(--qc-success);
}

.caliber--warn .caliber__dot {
  background: var(--qc-warning);
}

.caliber--danger .caliber__dot {
  background: var(--qc-danger);
}

.caliber__state {
  font-size: 12.5px;
  color: var(--qc-ink);
}

.caliber__meta {
  color: var(--qc-ink-2);
  font-variant-numeric: tabular-nums;
}

.caliber__meta--partition {
  border-bottom: 1px dashed var(--qc-ink-4);
  cursor: help;
}

.caliber__meta--error {
  color: var(--qc-warning);
  font-weight: 600;
}

.caliber__sep {
  color: var(--qc-ink-4);
}

.caliber__pill {
  padding: 1px 7px;
  border: 1px dashed rgba(162, 98, 0, 0.45);
  border-radius: 999px;
  background: var(--qc-warning-soft);
  color: var(--qc-warning);
  font-size: 11px;
  cursor: help;
  white-space: nowrap;
}

.caliber__more {
  margin-left: auto;
}

.caliber__hint {
  margin: 4px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-warning);
}

.caliber-detail__lead {
  margin: 0 0 12px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.caliber-detail__title {
  margin: 14px 0 6px;
  font-size: 12.5px;
  color: var(--qc-ink);
}

.caliber-detail__table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.caliber-detail__table th,
.caliber-detail__table td {
  padding: 5px 8px;
  border: 1px solid var(--qc-line);
  text-align: left;
}

.caliber-detail__table th {
  background: var(--qc-bg-soft);
  color: var(--qc-ink-3);
  font-weight: 500;
}

.caliber-detail__table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.caliber-detail__text,
.caliber-detail__empty {
  margin: 0;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.caliber-detail__gaps,
.caliber-detail__topics {
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.caliber-detail__gaps li {
  padding: 7px 0;
  border-bottom: 1px dashed var(--qc-line);
}

.caliber-detail__gaps li:last-child {
  border-bottom: 0;
}

.caliber-detail__gaps b {
  margin-right: 6px;
  color: var(--qc-ink);
}

.caliber-detail__gaps p {
  margin: 3px 0 0;
  color: var(--qc-ink-3);
  line-height: 1.6;
}

.caliber-detail__topics li {
  display: block;
  padding: 4px 0;
  border-bottom: 1px dashed var(--qc-line);
}

.caliber-detail__topic-main {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.caliber-detail__topic-meta {
  margin-top: 2px;
  font-size: 11px;
  color: var(--qc-ink-4);
}

/* 请求失败项：用警告色写明 code 与原因，不与「0 个指标」混淆 */
.caliber-detail__topic-error {
  color: var(--qc-warning);
}

.caliber-detail__topic-name {
  font-family: var(--qc-mono, monospace);
  font-size: 11.5px;
}

.caliber-detail__topics .is-ok {
  color: var(--qc-success);
}

.caliber-detail__topics .is-error {
  color: var(--qc-warning);
}

.caliber-detail__note {
  margin: 14px 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--qc-line);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

@media (max-width: 1100px) {
  .caliber__more {
    margin-left: 0;
  }
}
</style>
