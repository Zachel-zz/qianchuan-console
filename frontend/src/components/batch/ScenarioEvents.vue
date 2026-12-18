<template>
  <div class="scenario-events">
    <el-alert
      v-if="sandbox"
      class="scenario-events__sandbox"
      type="warning"
      :closable="false"
      show-icon
      title="当前为沙盘，不会真实建任务"
      description="真实执行开关关闭时，下面的判定只写流水，不会调用千川写接口，也不产生消耗。"
    />

    <div class="scenario-events__toolbar">
      <DateRangePicker :period="period" :model-value="customRange" @change="onDateRangeChange" />
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
      <span class="muted scenario-events__meta">共 {{ total }} 条，按时间倒序</span>
    </div>

    <el-table v-if="!isStop" v-loading="loading" :data="rows" size="small" empty-text="暂无判定流水">
      <el-table-column label="时间" width="150">
        <template #default="{ row }">
          <span class="mono muted">{{ formatUtcDateTime(row.createdAt) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="计划" min-width="150" show-overflow-tooltip>
        <template #default="{ row }"><span class="mono">{{ row.planId || '—' }}</span></template>
      </el-table-column>
      <el-table-column label="决策" width="88">
        <template #default="{ row }">
          <el-tag :type="DECISION[row.decision]?.type || 'info'" size="small" effect="light">
            {{ DECISION[row.decision]?.label || row.decision }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column
        label="命中优先级"
        width="168"
        show-overflow-tooltip
        :tooltip-formatter="tierTooltip"
      >
        <template #default="{ row }">
          <el-tag
            v-if="row.ruleTier"
            size="small"
            :type="row.ruleTier === 'P0' ? 'warning' : 'primary'"
            effect="plain"
          >
            {{ row.ruleTier }}
          </el-tag>
          <span class="muted scenario-events__tier-text">
            {{ RULE_CONDITIONS[row.ruleCondition] || row.ruleCondition || '—' }}
          </span>
        </template>
      </el-table-column>
      <el-table-column
        label="原因码"
        width="188"
        show-overflow-tooltip
        :tooltip-formatter="reasonTooltip"
      >
        <template #default="{ row }">
          <span class="mono scenario-events__code">{{ row.reasonCode || '—' }}</span>
          <span v-if="REASON_LABELS[row.reasonCode]" class="muted scenario-events__code-label">
            · {{ REASON_LABELS[row.reasonCode] }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="理由（含阈值算式）" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">{{ row.reason || '—' }}</template>
      </el-table-column>
      <el-table-column label="本场 ROI" width="84">
        <template #default="{ row }">{{ roiText(row.sessionRoi) }}</template>
      </el-table-column>
      <el-table-column label="目标 ROI" width="84">
        <template #default="{ row }">{{ roiText(row.targetRoi) }}</template>
      </el-table-column>
      <el-table-column label="阈值 ROI" width="84">
        <template #default="{ row }"><span class="scenario-events__hit">{{ roiText(row.thresholdRoi) }}</span></template>
      </el-table-column>
      <el-table-column label="素材" width="78">
        <template #default="{ row }">
          <el-tooltip v-if="row.materialCount" :content="idText(row.materialIds)" placement="top">
            <span>{{ row.materialCount }} 条</span>
          </el-tooltip>
          <span v-else class="muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="结果" min-width="172" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="row.ok" class="muted">ok</span>
          <span v-else class="scenario-events__fail">{{ row.code || '—' }} {{ row.message }}</span>
        </template>
      </el-table-column>
    </el-table>

    <el-table v-else v-loading="loading" :data="rows" size="small" empty-text="暂无停投流水">
      <el-table-column label="时间" width="150">
        <template #default="{ row }">
          <span class="mono muted">{{ formatUtcDateTime(row.createdAt) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="计划" min-width="150" show-overflow-tooltip>
        <template #default="{ row }"><span class="mono">{{ row.planId || '—' }}</span></template>
      </el-table-column>
      <el-table-column label="判定节点" width="84">
        <template #default="{ row }">第 {{ row.hourIndex }} 次</template>
      </el-table-column>
      <el-table-column label="状态" width="88">
        <template #default="{ row }">
          <el-tag :type="STOP_STATUS[row.status]?.type || 'info'" size="small" effect="light">
            {{ STOP_STATUS[row.status]?.label || row.status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column
        label="原因码"
        width="188"
        show-overflow-tooltip
        :tooltip-formatter="reasonTooltip"
      >
        <template #default="{ row }">
          <span class="mono scenario-events__code">{{ row.reasonCode || '—' }}</span>
          <span v-if="REASON_LABELS[row.reasonCode]" class="muted scenario-events__code-label">
            · {{ REASON_LABELS[row.reasonCode] }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="理由（含阈值算式）" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">{{ row.reason || '—' }}</template>
      </el-table-column>
      <el-table-column label="本场 ROI" width="84">
        <template #default="{ row }">{{ roiText(row.sessionRoi) }}</template>
      </el-table-column>
      <el-table-column label="目标 ROI" width="84">
        <template #default="{ row }">{{ roiText(row.targetRoi) }}</template>
      </el-table-column>
      <el-table-column label="阈值 ROI" width="84">
        <template #default="{ row }"><span class="scenario-events__hit">{{ roiText(row.thresholdRoi) }}</span></template>
      </el-table-column>
      <el-table-column label="结束" width="84">
        <template #default="{ row }">
          <el-tooltip :content="idText(row.stoppedTasks)" placement="top">
            <el-tag v-if="row.stoppedTasks?.length" type="danger" size="small" effect="plain">
              结束 {{ row.stoppedTasks.length }}
            </el-tag>
            <span v-else class="muted">—</span>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="暂停" width="84">
        <template #default="{ row }">
          <el-tooltip :content="idText(row.pausedTasks)" placement="top">
            <el-tag v-if="row.pausedTasks?.length" type="warning" size="small" effect="plain">
              暂停 {{ row.pausedTasks.length }}
            </el-tag>
            <span v-else class="muted">—</span>
          </el-tooltip>
        </template>
      </el-table-column>
    </el-table>

    <div class="scenario-events__pager">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :page-sizes="[10, 20, 50, 100, 200]"
        :total="total"
        size="small"
        background
        layout="total, sizes, prev, pager, next"
        @size-change="onSizeChange"
        @current-change="load"
      />
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { fetchAutoBoostEvents, fetchAutoStopRuns } from '@/api/modules/batch'
import DateRangePicker from '@/components/common/DateRangePicker.vue'
import { resolvePresetRange } from '@/utils/dateRange'
import { formatUtcDateTime } from '@/utils/format'

const props = defineProps({
  scenario: { type: String, required: true },
  advertiserId: { type: String, default: '' },
  sandbox: { type: Boolean, default: true },
})

const DECISION = {
  skip: { label: '跳过', type: 'info' },
  blocked: { label: '被拦截', type: 'danger' },
  boost_ok: { label: '已追投', type: 'success' },
  boost_sandbox: { label: '沙盘追投', type: 'warning' },
  boost: { label: '已追投', type: 'success' },
  stop: { label: '已停投', type: 'success' },
  stop_sandbox: { label: '沙盘停投', type: 'warning' },
  stop_ok: { label: '已停投', type: 'success' },
  done: { label: '已执行', type: 'success' },
}

const STOP_STATUS = {
  running: { label: '执行中', type: 'info' },
  triggered: { label: '已处理', type: 'success' },
  not_hit: { label: '未命中', type: 'info' },
  skipped: { label: '跳过', type: 'warning' },
  failed: { label: '失败', type: 'danger' },
}

// 条件说明：优先级已由前面的 P0/P1 标签表达，这里不再重复前缀，保证单行放得下
const RULE_CONDITIONS = {
  SESSION_UNDER_MIN_HOURS: '不足门槛时长，直接追投',
  ROI_ABOVE: '条件一 · ROI ≥ 目标×系数',
  ROI_BELOW: '条件二 · ROI < 目标×系数',
  ROI_NO_MATCH: '两条条件都未命中',
  ROI_UNAVAILABLE: '本场 ROI 取不到',
  ROI_TARGET_MISSING: '缺目标 ROI',
}

const REASON_LABELS = {
  ROI_BELOW_THRESHOLD: '本场 ROI 低于阈值',
  SESSION_ROI_BELOW: '素材 ROI 低于阈值',
  ACTIVITY_WINDOW: '命中大场窗口，只 add',
  BOOST_BLOCKED: '追投被拦截',
  NO_CANDIDATES: '没有可追投的素材',
  ROI_TARGET_MISSING: '缺少计划 ROI 目标',
  ROI_UNAVAILABLE: '本场 ROI 取不到',
  NOT_LIVE: '当前未开播',
  ACCOUNT_MISSING: '账户不存在或未授权',
  BOOST_SANDBOX: '沙盘：只记录不建任务',
  BOOST_NO_CALL: '未调用千川写接口',
  SESSION_UNDER_2H: '本场不足最短时长，跳过判定',
  SESSION_UNDER_2H_BOOST: '本场不足最短时长，直接追投',
  P0_BOOST: '命中 P0：不足时长直接追投',
  P0_NO_CANDIDATES: '命中 P0，但没有可追投的新素材',
  P1_HIGH_BOOST: '命中 P1-条件一：ROI 达标追投',
  P1_LOW_BOOST: '命中 P1-条件二：ROI 未达标追投',
  P1_HIGH_DISABLED: '命中 P1-条件一，但该块已停用',
  P1_LOW_DISABLED: '命中 P1-条件二，但该块已停用',
  ROI_NO_MATCH: '未命中任何 P1 条件（系数配置不一致）',
  MATERIAL_ALREADY_CONTROLLED: '素材已在调控任务中，不重复追投',
  MATERIAL_BOOST_IN_FLIGHT: '素材已在追投任务中，等待结果',
  MATERIAL_BOOST_FAILED_MAX: '素材建单失败达上限，需人工处理',
  MATERIAL_SANDBOX_ONLY: '素材仅沙盘演练过，真实执行前不重复建单',
  BOOST_HISTORY_UNAVAILABLE: '平台调控历史回查不完整，本轮跳过',
  STOCK_NOT_LIVE: '本场未开播',
  STOCK_SESSION_DONE: '本场已判定过存量素材',
  STOCK_MATERIAL_REPORT_FAILED: '素材报表拉取失败',
  STOCK_PLAN_TOTAL_FAILED: '计划整体数据拉取失败',
  STOCK_PLAN_ZERO_COST: '计划整体无消耗',
  STOCK_NO_CANDIDATE: '没有符合条件的素材',
  STOCK_BOOST_OK: '存量素材追投成功',
  STOCK_BOOST_FAILED: '存量素材追投失败',
  STOP_SANDBOX: '沙盘：只记录不真停投',
  AUTO_STOP_NOT_HIT: '未到停投阈值',
  AUTO_STOP_NO_TARGET_ROI: '缺少直播目标 ROI',
  AUTO_STOP_ROI_UNAVAILABLE: '本场 ROI 取不到',
  AUTO_STOP_NO_TASKS: '本场没有可停的调控任务',
  AUTO_STOP_DONE: '已处理停投任务',
  COST_SHARE_BELOW: '素材消耗占比不足',
  STOCK_EMPTY: '没有符合条件的历史素材',
}

const rows = ref([])
const loading = ref(false)
const total = ref(0)
// 时间范围与分页：默认今天、每页 10 条，交互与素材库一致
const period = ref('today')
const customRange = ref([])
const page = ref(1)
const pageSize = ref(10)
const isStop = computed(() => props.scenario === 'STOP_SESSION_LOW_ROI')

// 当前口径对应的起止日期；custom 用自定义区间，其余按快捷口径解析
const range = computed(() => {
  if (period.value === 'custom') return customRange.value || []
  return resolvePresetRange(period.value) || []
})

const onDateRangeChange = ({ period: nextPeriod, startDate, endDate }) => {
  if (nextPeriod === 'custom') customRange.value = [startDate, endDate]
  period.value = nextPeriod
  page.value = 1
  load()
}

const onSizeChange = () => {
  page.value = 1
  load()
}

const roiText = (value) => (value === null || value === undefined ? '—' : Number(value).toFixed(2))

// 悬停浮层文案：「标签 + 说明」拼在一行显示不全时，浮层给完整可读文本
const tierTooltip = ({ row }) => {
  const condition = RULE_CONDITIONS[row.ruleCondition] || row.ruleCondition || ''
  return [row.ruleTier, condition].filter(Boolean).join(' · ') || '—'
}

const reasonTooltip = ({ row }) => {
  const label = REASON_LABELS[row.reasonCode] || ''
  return [row.reasonCode, label].filter(Boolean).join(' · ') || '—'
}

const idText = (ids) => {
  const list = (ids || []).slice(0, 30).map((id) => String(id))
  return list.length ? list.join(', ') : '—'
}

const load = async () => {
  loading.value = true
  try {
    const [startDate, endDate] = range.value
    const params = { page: page.value, pageSize: pageSize.value }
    if (startDate) params.startDate = startDate
    if (endDate) params.endDate = endDate
    if (props.advertiserId) params.advertiserId = props.advertiserId
    const data = isStop.value
      ? await fetchAutoStopRuns({ ...params, rule: props.scenario })
      : await fetchAutoBoostEvents({ ...params, scenario: props.scenario })
    rows.value = data.items || []
    total.value = Number(data.total || 0)
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.scenario, props.advertiserId],
  () => {
    page.value = 1
    load()
  },
  { immediate: true },
)
</script>

<style scoped>
.scenario-events__sandbox {
  margin-bottom: 12px;
}

.scenario-events__toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.scenario-events__meta {
  font-size: 12px;
}

.scenario-events__pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

/* 判定流水：行高固定 44px，单元格只排一行；显示不全的内容走悬停浮层 */
.scenario-events :deep(.el-table td.el-table__cell) {
  height: 44px;
  padding-top: 0;
  padding-bottom: 0;
}

.scenario-events :deep(.el-table td.el-table__cell > .cell) {
  line-height: 44px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.scenario-events__tier-text {
  margin-left: 6px;
  font-size: 12px;
}

.scenario-events__code {
  font-size: 11.5px;
}

.scenario-events__code-label {
  font-size: 11.5px;
}

.scenario-events__hit {
  color: var(--qc-primary);
  font-weight: 600;
}

.scenario-events__fail {
  font-size: 11.5px;
  color: var(--el-color-danger);
}
</style>
