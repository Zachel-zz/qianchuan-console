<template>
  <div v-loading="loading" class="scenario-logs">
    <el-table :data="audits" size="small" empty-text="暂无变更记录">
      <el-table-column label="时间" width="165">
        <template #default="{ row }">
          <span class="mono muted">{{ formatUtcDateTime(row.createdAt) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="账户" width="150">
        <template #default="{ row }">
          <span v-if="!row.advertiserId" class="muted">全局默认</span>
          <span v-else>{{ accountName(row.advertiserId) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作人" width="110">
        <template #default="{ row }">{{ row.operator || '—' }}</template>
      </el-table-column>
      <el-table-column label="变更内容" min-width="320">
        <template #default="{ row }">
          <div v-for="line in diffLines(row)" :key="line.key" class="scenario-logs__diff">
            <span class="muted">{{ line.label }}：</span>
            <span class="mono">{{ line.before }}</span>
            <span class="scenario-logs__arrow">→</span>
            <span class="mono scenario-logs__after">{{ line.after }}</span>
          </div>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'

import { fetchAutoBoostAudits } from '@/api/modules/batch'
import { useAccountStore } from '@/stores/account'
import { formatUtcDateTime } from '@/utils/format'

const props = defineProps({
  // 留空表示按账户聚合全部场景的变更日志
  scenario: { type: String, default: '' },
  advertiserId: { type: String, default: '' },
})

const accountStore = useAccountStore()
const loading = ref(false)
const audits = ref([])

const accountName = (advertiserId) =>
  accountStore.accounts.find((item) => item.advertiserId === advertiserId)?.name || advertiserId

// 字段标签按场景区分：同一 key（如 roiRatio）在不同场景含义不同
const SCENARIO_LABELS = {
  NEW_MATERIAL: {
    roiRatio: '素材 ROI 系数',
    costRatio: '素材消耗占比',
    packSize: '每包素材数',
    budget: '追投预算（元）',
    durationHours: '追投时长（小时）',
    boostMode: '追投方式',
    minSessionHours: '起播时长门槛（小时）',
  },
  SESSION_START: {
    roiRatio: '素材 ROI 系数',
    costRatio: '素材消耗占比',
    packSize: '每包素材数',
    budget: '追投预算（元）',
    durationHours: '追投时长（小时）',
    boostMode: '追投方式',
  },
  STOP_SESSION_LOW_ROI: {
    roiRatio: '停投阈值系数',
    minSessionHours: '起判时长（小时）',
  },
}
const EXTRA_LABELS = {
  enabled: '启用状态',
  costRoiTarget: '净成交 ROI 目标',
  costBid: '成交出价（元）',
  audience: '人群定向',
  p0: 'P0 规则块',
  p1High: 'P1-条件一 规则块',
  p1Low: 'P1-条件二 规则块',
  roomRatios: '房间 ROI 系数',
  stopCostRatio: '无成交停投消耗比例',
  maxMaterialsPerRound: '每轮素材上限',
  autoBoostRealExecute: '自动追投真实执行',
  boostRealExecute: '真实执行开关',
}

const TIER_KEYS = ['p0', 'p1High', 'p1Low']
const AUDIENCE_GENDERS = [
  { value: 'GENDER_FEMALE', label: '女性' },
  { value: 'GENDER_MALE', label: '男性' },
  { value: 'NONE', label: '不限' },
]
const AUDIENCE_AGES = [
  { value: 'AGE_BETWEEN_18_23', label: '18-23 岁' },
  { value: 'AGE_BETWEEN_24_30', label: '24-30 岁' },
  { value: 'AGE_BETWEEN_31_40', label: '31-40 岁' },
  { value: 'AGE_BETWEEN_41_49', label: '41-49 岁' },
  { value: 'AGE_ABOVE_50', label: '50 岁以上' },
]
const AUDIENCE_BEHAVIORS = [
  { value: 'COMMENTED_USER', label: '评论过' },
  { value: 'FOLLOWED_USER', label: '关注过' },
  { value: 'GOODS_CARTS_CLICK', label: '购物车点击' },
  { value: 'GOODS_CARTS_ORDER', label: '购物车下单' },
  { value: 'LIKED_USER', label: '点赞过' },
  { value: 'LIVE_COMMENT', label: '直播评论' },
  { value: 'LIVE_EFFECTIVE_WATCH', label: '直播有效观看' },
  { value: 'LIVE_EXCEPTIONAL', label: '直播精彩互动' },
  { value: 'LIVE_GOODS_CLICK', label: '直播商品点击' },
  { value: 'LIVE_GOODS_ORDER', label: '直播商品下单' },
  { value: 'LIVE_WATCH', label: '直播观看' },
  { value: 'SHARED_USER', label: '分享过' },
]
const AUDIENCE_DAYS = [
  { value: 'DAYS_15', label: '近 15 天' },
  { value: 'DAYS_30', label: '近 30 天' },
  { value: 'DAYS_60', label: '近 60 天' },
]
const REGION_LABELS = {
  ALL: '不限',
  CURRENT: '当前城市',
  HOME: '家乡',
  TRAVEL: '旅行',
  CITY: '按城市',
  COUNTY: '按区县',
  NONE: '不限',
}

const optionLabel = (options, value) =>
  options.find((item) => item.value === value)?.label || value

// 比例类参数界面统一按百分比展示（接口与落库仍是小数）
const pctText = (value) =>
  value === null || value === undefined ? '—' : `${Math.round(value * 1000) / 10}%`

const labelOf = (key, scenario) =>
  SCENARIO_LABELS[scenario || props.scenario]?.[key] || EXTRA_LABELS[key] || key

const formatValue = (key, value) => {
  if (key === 'enabled') return value ? '开启' : '停用'
  if (key.endsWith('RealExecute')) return value ? '开启' : '停用'
  if (key === 'boostMode') return value === 'cost' ? '控成本追投' : '放量追投'
  if (TIER_KEYS.includes(key)) {
    if (!value || typeof value !== 'object') return '未设置'
    const mode = value.boostMode === 'cost' ? '控成本' : '放量'
    const cond =
      key === 'p0'
        ? `不足${value.minSessionHours}h 直接追`
        : `ROI ${key === 'p1High' ? '≥' : '<'} 目标×${value.roiRatio}`
    const cap = `${value.maxMaterialsPerRound ?? '—'} 个/轮`
    const stop = `无成交 ${pctText(value.stopCostRatio)} 停投`
    return `${mode} / ¥${value.budget} / ${value.durationHours}h / 上限${cap} / ${stop} / ${cond}${value.enabled === false ? '（停用）' : ''}`
  }
  if (key === 'roomRatios') {
    return (value || []).map((item) => `${item.keyword}=${item.ratio}`).join('、') || '无'
  }
  if (key === 'audience') {
    if (!value || typeof value !== 'object') return '不限'
    const parts = []
    if (value.gender) parts.push(`性别：${optionLabel(AUDIENCE_GENDERS, value.gender)}`)
    if (value.age?.length) parts.push(`年龄：${value.age.map((v) => optionLabel(AUDIENCE_AGES, v)).join('/')}`)
    if (value.awemeFanBehaviors?.length) {
      const behaviors = value.awemeFanBehaviors
        .map((v) => optionLabel(AUDIENCE_BEHAVIORS, v))
        .join('/')
      const days = value.awemeFanBehaviorsDays
        ? `（${optionLabel(AUDIENCE_DAYS, value.awemeFanBehaviorsDays)}）`
        : ''
      parts.push(`行为：${behaviors}${days}`)
    }
    if (value.locationType) parts.push(`地域：${REGION_LABELS[value.locationType] || value.locationType}`)
    if (value.district) parts.push(`粒度：${REGION_LABELS[value.district] || value.district}`)
    if (value.city?.length) parts.push(`城市码：${value.city.join('/')}`)
    if (value.awemeFanCategories?.length) parts.push(`类目：${value.awemeFanCategories.length} 个`)
    if (value.awemeFanAccounts?.length) parts.push(`达人：${value.awemeFanAccounts.length} 位`)
    parts.push(value.districtType ? '地域动作：排除' : '地域动作：定向')
    return parts.length ? parts.join('；') : '不限'
  }
  if (value === null || value === undefined || value === '') return '未设置'
  if (key === 'costRatio' || key === 'stopCostRatio') return pctText(value)
  if (key === 'budget' || key === 'costTarget') return `¥${value}`
  return String(value)
}

const diffLines = (audit) =>
  Object.keys(audit.changed || {}).map((key) => ({
    key,
    label: labelOf(key, audit.scenario),
    before: formatValue(key, audit.changed[key].before),
    after: formatValue(key, audit.changed[key].after),
  }))

const load = async () => {
  loading.value = true
  try {
    const params = { limit: 20 }
    if (props.scenario) params.scenario = props.scenario
    if (props.advertiserId) params.advertiserId = props.advertiserId
    const data = await fetchAutoBoostAudits(params)
    audits.value = data.items || []
  } finally {
    loading.value = false
  }
}

watch(() => [props.scenario, props.advertiserId], load)
onMounted(load)
</script>

<style scoped>
.scenario-logs {
  min-height: 60px;
}

.scenario-logs__diff {
  font-size: 12px;
  line-height: 1.7;
}

.scenario-logs__diff + .scenario-logs__diff {
  margin-top: 2px;
}

.scenario-logs__arrow {
  margin: 0 6px;
  color: var(--qc-ink-3);
}

.scenario-logs__after {
  color: var(--qc-primary, #2563eb);
  font-weight: 600;
}
</style>
