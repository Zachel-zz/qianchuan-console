<template>
  <div ref="wrapRef" class="accounts" :class="{ 'accounts--compact': compact }">
    <el-table
      :data="accounts"
      :size="compact ? 'small' : 'default'"
      :row-class-name="rowClassName"
      @row-click="handleRowClick"
    >
      <el-table-column label="账户" :width="compact ? bw('account') : 220">
        <template #default="{ row }">
          <!-- 批量页：补店铺头像；经营分析保持原有纯文字两行 -->
          <div v-if="compact" class="accounts__account">
            <!-- 在播：头像变成带红圈呼吸 + 角标的按钮，点击进入对应直播间盯盘 -->
            <button
              v-if="row.isLive"
              type="button"
              class="accounts__avatar-btn"
              :title="`${row.name || '直播间'} 正在直播，点击进入直播间盯盘`"
              @click.stop="emit('room', row)"
            >
              <RoomAvatar size="md" :src="row.roomAvatar" :name="row.name" />
              <span class="accounts__live-dot" aria-hidden="true" />
            </button>
            <RoomAvatar v-else size="md" :src="row.roomAvatar" :name="row.name" />
            <div class="accounts__name">
              <span class="accounts__title" :title="row.name">{{ row.name }}</span>
              <span class="mono muted" :title="row.advertiserId">{{ row.advertiserId }}</span>
            </div>
          </div>
          <div v-else class="accounts__name">
            <span class="accounts__title" :title="row.name">{{ row.name }}</span>
            <span class="mono muted" :title="row.advertiserId">{{ row.advertiserId }}</span>
          </div>
        </template>
      </el-table-column>
      <!-- 批量页把「行业」换成当前店铺在投直播主计划 ID -->
      <el-table-column v-if="compact" label="直播主计划ID" :width="bw('planId')">
        <template #default="{ row }">
          <span class="mono accounts__plan-id" :title="row.livePlanId || ''">{{ row.livePlanId || '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column v-else label="行业" width="110">
        <template #default="{ row }">
          <span class="muted">{{ row.industry || '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="投放状态" :width="compact ? bw('delivery') : 170">
        <template #default="{ row }">
          <el-tooltip :content="deliveryTip(row)" placement="top">
            <div class="delivery">
              <StatusLight
                :tone="toneOf(deliveryMeta(row.deliveryStatus).type)"
                :label="deliveryText(row)"
              />
            </div>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="数据状态" :width="compact ? bw('dataState') : 140">
        <template #default="{ row }">
          <el-tooltip :content="row.reason || '数据正常'" placement="top">
            <StatusLight :tone="toneOf(stateMeta(row.dataState).type)" :label="row.dataStateLabel" />
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="账户余额" :width="compact ? bw('balance') : 120" align="right">
        <template #default="{ row }">
          <QcUnavailable
            :value="row.balance"
            :reason="balanceTip(row)"
            :kind="missingKind(row)"
            format="money"
          />
        </template>
      </el-table-column>
      <el-table-column label="直播计划日预算" :width="compact ? bw('dayBudget') : 132" align="right">
        <template #default="{ row }">
          <el-popover
            v-if="canEditPlan(row)"
            :visible="editKey === `${row.advertiserId}:budget`"
            placement="top"
            :width="286"
            trigger="click"
            @update:visible="(visible) => toggleEdit(visible, row, 'budget')"
          >
            <template #reference>
              <button
                type="button"
                class="num accounts__editable"
                :class="{ muted: !row.budgetUnlimited && !hasNumber(row.dailyBudget) }"
                title="点击修改直播计划日预算"
                @click.stop
              >
                <span v-if="row.budgetUnlimited">不限</span>
                <QcUnavailable
                  v-else
                  :value="row.dailyBudget"
                  :reason="budgetTip(row)"
                  :kind="budgetMissingKind(row)"
                  format="money"
                />
                <el-icon class="accounts__edit-icon"><Edit /></el-icon>
              </button>
            </template>
            <div class="accounts__editor" @click.stop>
              <div class="accounts__editor-title">直播计划日预算</div>
              <el-input-number
                v-model="draftValue"
                class="accounts__editor-input"
                size="small"
                :precision="2"
                :step="0.01"
                :controls="false"
                placeholder="输入新的日预算"
              />
              <p class="accounts__editor-hint">{{ editHint('budget') }}</p>
              <div class="accounts__editor-actions">
                <el-button size="small" @click="closeEdit">取消</el-button>
                <el-button
                  size="small"
                  type="primary"
                  :disabled="!isDraftChanged(row, 'budget')"
                  @click="submitEdit(row, 'budget')"
                >
                  确认修改
                </el-button>
              </div>
            </div>
          </el-popover>
          <template v-else>
            <span v-if="row.budgetUnlimited" class="num">不限</span>
            <QcUnavailable
              v-else
              :value="row.dailyBudget"
              :reason="budgetTip(row)"
              :kind="budgetMissingKind(row)"
              format="money"
            />
          </template>
        </template>
      </el-table-column>
      <el-table-column label="直播计划ROI目标" :width="compact ? bw('roiTarget') : 140" align="right">
        <template #default="{ row }">
          <el-popover
            v-if="canEditPlan(row)"
            :visible="editKey === `${row.advertiserId}:roi_goal`"
            placement="top"
            :width="286"
            trigger="click"
            @update:visible="(visible) => toggleEdit(visible, row, 'roi_goal')"
          >
            <template #reference>
              <button
                type="button"
                class="num accounts__editable"
                :class="{ muted: !hasNumber(row.roiTarget) }"
                title="点击修改直播计划 ROI 目标"
                @click.stop
              >
                <QcUnavailable
                  :value="row.roiTarget"
                  :reason="roiTargetReason(row)"
                  :kind="budgetMissingKind(row)"
                  format="roi"
                  zero-as-missing
                />
                <el-icon class="accounts__edit-icon"><Edit /></el-icon>
              </button>
            </template>
            <div class="accounts__editor" @click.stop>
              <div class="accounts__editor-title">直播计划 ROI 目标</div>
              <el-input-number
                v-model="draftValue"
                class="accounts__editor-input"
                size="small"
                :precision="2"
                :step="0.01"
                :controls="false"
                placeholder="输入新的 ROI 目标"
              />
              <p class="accounts__editor-hint">{{ editHint('roi_goal') }}</p>
              <p class="accounts__editor-warn">
                1 小时内调整 ROI 目标会导致成本保障失效，请确认
              </p>
              <div class="accounts__editor-actions">
                <el-button size="small" @click="closeEdit">取消</el-button>
                <el-button
                  size="small"
                  type="primary"
                  :disabled="!isDraftChanged(row, 'roi_goal')"
                  @click="submitEdit(row, 'roi_goal')"
                >
                  确认修改
                </el-button>
              </div>
            </div>
          </el-popover>
          <template v-else>
            <QcUnavailable
              :value="row.roiTarget"
              :reason="roiTargetReason(row)"
              :kind="budgetMissingKind(row)"
              format="roi"
              zero-as-missing
            />
          </template>
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" :label="view === 'total' ? '综合成本 · 合计' : `综合成本 · ${viewMeta.short}`" width="170" align="right">
        <template #default="{ row }">
          <div class="accounts__cost" :title="costTip(row)">
            <QcUnavailable
              :value="row.cost"
              :reason="costTip(row)"
              kind="failure"
              format="money"
              prefix="¥"
            />
            <!-- 只在合计视图展示跨渠道拆分；单渠道视图保持纯净 -->
            <span v-if="view === 'total'" class="accounts__cost-sub num">
              直播 {{ formatMoney(row.costLive) }} · 商品 {{ formatMoney(row.costProduct) }}
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column v-if="view === 'total'" label="品牌投放" width="116" align="right">
        <template #default="{ row }">
          <QcUnavailable
            :value="row.brandCost"
            :reason="brandTip(row)"
            kind="failure"
            format="money"
            prefix="¥"
          />
        </template>
      </el-table-column>
      <el-table-column v-if="view === 'total'" label="账户综合成本" width="132" align="right">
        <template #default="{ row }">
          <QcUnavailable
            :value="row.accountCostTotal"
            :reason="accountCostTip(row)"
            kind="failure"
            format="money"
            prefix="¥"
          />
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" label="整体成交" width="136" align="right">
        <template #default="{ row }">
          <div class="accounts__cost">
            <QcUnavailable
              :value="row.revenue"
              :reason="tradeTip(row)"
              :kind="missingKind(row)"
              format="money"
            />
            <span
              v-if="hasNumber(row.revenue) && hasNumber(row.orderCount)"
              class="accounts__cost-sub num"
            >
              {{ row.orderCount }} 单
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" :label="NET_SETTLE_ROI_LABEL" width="144" align="right">
        <template #default="{ row }">
          <QcUnavailable
            :value="row.roi"
            :reason="roiReason(row)"
            :kind="hasNumber(row.roi) ? 'zero' : missingKind(row)"
            format="roi"
            zero-as-missing
          />
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" label="1h 退款率" width="104" align="right">
        <template #default="{ row }">
          <QcUnavailable
            :value="row.refundRate"
            :reason="refundRateReason(row)"
            :kind="hasNumber(row.refundRate) ? 'zero' : missingKind(row)"
            format="percentValue"
            zero-as-missing
          />
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" label="在投计划" width="100" align="right">
        <template #default="{ row }">
          <QcUnavailable
            :value="row.activePlanCount"
            :reason="row.reason || '接口未返回在投计划数'"
            :kind="missingKind(row)"
            format="number"
          />
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" label="直播预算使用率" width="164">
        <template #default="{ row }">
          <div v-if="hasNumber(row.budgetUsage)" class="usage">
            <BudgetGauge
              :usage="row.budgetUsage"
              :show-label="false"
              :show-budget="false"
            />
          </div>
          <QcUnavailable
            v-else
            :value="null"
            reason="预算使用率只对直播主计划计算；商品视图与合计视图不展示"
            kind="empty"
            format="percentValue"
          />
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="compact ? bw('actions') : 150" align="right" fixed="right">
        <template #default="{ row }">
          <div class="accounts__actions">
            <!-- 一键调速：加号 = 起量 / 控量面板；控量进行中时变为暂停按钮 -->
            <el-tooltip v-if="compact && row.livePlanId" :content="speedTip(row)" placement="top">
              <span class="accounts__speed-wrap">
                <button
                  v-if="speedStateOf(row).boost?.running"
                  type="button"
                  class="accounts__speed-text accounts__speed-text--end"
                  @click.stop="emit('speed-end', row)"
                >
                  结束
                </button>
                <button
                  v-else-if="speedStateOf(row).control?.running"
                  type="button"
                  class="accounts__speed-text accounts__speed-text--pause"
                  @click.stop="emit('speed-stop', row)"
                >
                  暂停
                </button>
                <button
                  type="button"
                  class="accounts__speed-trigger"
                  :class="{
                    'accounts__speed-trigger--disabled':
                      speedStateOf(row).boost?.running || speedStateOf(row).control?.running,
                  }"
                  :disabled="speedStateOf(row).boost?.running || speedStateOf(row).control?.running"
                  @click.stop="emit('speed', row)"
                >
                  <span>一键调速</span>
                  <span class="accounts__speed-icon">
                    <el-icon><Plus /></el-icon>
                  </span>
                </button>
              </span>
            </el-tooltip>
            <el-tooltip
              v-if="showDrill"
              :disabled="!compact"
              :content="
                row.deliveryStatus === 'DELIVERY_OK'
                  ? '查看该账户正在调控的任务，可直接编辑'
                  : '账户未在播，直播大屏不展示其调控任务与素材'
              "
              placement="top"
            >
              <span>
                <el-button
                  link
                  type="primary"
                  :disabled="row.dataState === 'no_permission' || (compact && row.deliveryStatus !== 'DELIVERY_OK')"
                  @click.stop="emit('drill', row)"
                >
                  计划下钻
                </el-button>
              </span>
            </el-tooltip>
            <el-tooltip
              :content="
                compact
                  ? row.deliveryStatus === 'DELIVERY_OK'
                    ? '直播大屏素材排行：按消耗 / ROI 排序'
                    : '账户未在播，直播大屏不展示其调控任务与素材'
                  : row.deliveryStatus === 'DELIVERY_OK'
                    ? '当前小时素材实时榜'
                    : '仅对在播账户拉取素材数据'
              "
              placement="top"
            >
              <span>
                <el-button
                  link
                  type="primary"
                  :disabled="row.deliveryStatus !== 'DELIVERY_OK'"
                  @click.stop="emit('materials', row)"
                >
                  素材榜
                </el-button>
              </span>
            </el-tooltip>
          </div>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Edit, Plus } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { DATA_STATE, DELIVERY_STATUS, PROMOTION_SCOPES } from '@/constants'
import { NET_SETTLE_ROI_LABEL, PROMOTION_SCOPE_NAME } from '@/constants/metricMeta'
import BudgetGauge from '@/components/common/BudgetGauge.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import StatusLight from '@/components/common/StatusLight.vue'
import {
  formatMoney,
  formatMoneyOrDash,
  formatRoi,
  formatRoiOrDash,
  formatUtcDateTime,
} from '@/utils/format'

const props = defineProps({
  accounts: { type: Array, default: () => [] },
  view: { type: String, default: 'live' },
  // 'batch'：批量调控页的紧凑单行版（头像 / 计划ID），不影响经营分析默认行为
  variant: { type: String, default: 'default' },
  // 批量页：日预算 / ROI 目标是否允许行内修改（约束由后端接口 /batch/live-plan 下发）
  editable: { type: Boolean, default: false },
  editMeta: { type: Object, default: () => ({}) },
  // 批量页不再提供「计划下钻」；经营分析页保持默认展示
  showDrill: { type: Boolean, default: true },
  // 一键调速状态：{ [advertiserId]: { boost:{running,...}, control:{running,...} } }
  speedStates: { type: Object, default: () => ({}) },
})
const emit = defineEmits([
  'drill',
  'materials',
  'edit-field',
  'speed',
  'speed-stop',
  'speed-end',
  'room',
])

const compact = computed(() => props.variant === 'batch')

// 批量页：字号/内边距与经营分析一致（表头 13px、正文 13px、单元格左右 12px），
// 8 列按内容所需等比铺满；1366 时容器约 1080 ≥ 合计 942，不出现横向滚动
const BATCH_COL_MIN = {
  // 字号放大后账户名需要更多横向空间，从同样会省略显示的计划 ID 列匀 12px 过来
  account: 196,
  planId: 134,
  delivery: 104,
  dataState: 80,
  balance: 100,
  dayBudget: 120,
  roiTarget: 118,
  actions: 196,
}
const BATCH_COL_TOTAL = Object.values(BATCH_COL_MIN).reduce((sum, value) => sum + value, 0)

const wrapRef = ref(null)
const tableWidth = ref(0)
let resizeObserver = null

onMounted(() => {
  if (typeof ResizeObserver === 'undefined' || !wrapRef.value) return
  resizeObserver = new ResizeObserver((entries) => {
    const width = Math.round(entries[0]?.contentRect?.width || 0)
    if (width && width !== tableWidth.value) tableWidth.value = width
  })
  resizeObserver.observe(wrapRef.value)
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
})

const batchCols = computed(() => {
  const keys = Object.keys(BATCH_COL_MIN)
  const total = Math.max(tableWidth.value, BATCH_COL_TOTAL)
  const result = {}
  let used = 0
  keys.forEach((key, index) => {
    // 最后一列吃掉取整误差
    const width = index === keys.length - 1
      ? total - used
      : Math.floor((BATCH_COL_MIN[key] * total) / BATCH_COL_TOTAL)
    result[key] = width
    used += width
  })
  return result
})

const bw = (key) => batchCols.value?.[key]

// 行内编辑：一次只打开一个单元格；确认后 emit，由批量页调平台并原样透出错误
const EDIT_LABELS = { budget: '直播计划日预算', roi_goal: '直播计划ROI目标' }
const editKey = ref('')
const draftValue = ref(null)

const canEditPlan = (row) =>
  compact.value && props.editable && !!row.livePlanId && row.dataState !== 'no_permission'

// 一键调速状态来自 /batch/live-plan/speed-state：起量读平台，控量读本地记账
const speedStateOf = (row) => props.speedStates?.[row.advertiserId] || {}

const speedRemainingText = (control) => {
  const seconds = control?.remainingSeconds
  if (!Number.isFinite(seconds)) return ''
  return `${Math.max(Math.ceil(seconds / 60), 0)} 分钟`
}

const speedTip = (row) => {
  const state = speedStateOf(row)
  if (state.boost?.running) {
    return `正在一键起量（任务 ${state.boost.taskId || '—'}，平台状态 ${
      state.boost.status || '—'
    }）；点击左侧「结束」结束起量，起量期间加号不可用`
  }
  if (state.control?.running) {
    const budget = hasNumber(state.control.budget) && state.control.budget > 0
      ? `控量预算 ¥${formatMoney(state.control.budget)}，`
      : ''
    return `正在一键控量（${budget}剩余约 ${speedRemainingText(state.control)}）；点击左侧「暂停」。平台无控量查询接口，客户后台发起的控量读不到`
  }
  return '一键调速：一键起量 / 一键控量'
}

const editHint = (field) => {
  const meta = props.editMeta?.[field] || {}
  const decimals = meta.decimals ?? 2
  const unit = meta.unit ? `，单位 ${meta.unit}` : ''
  if (meta.hint) return meta.hint
  return `平台接口仅声明最多 ${decimals} 位小数${unit}；范围、步进与增减方向由平台校验，报错将原样展示。`
}

const toggleEdit = (visible, row, field) => {
  if (!visible) {
    editKey.value = ''
    return
  }
  editKey.value = `${row.advertiserId}:${field}`
  draftValue.value = field === 'budget' ? row.dailyBudget : row.roiTarget
}

const closeEdit = () => {
  editKey.value = ''
}

// 单字段行内编辑：草稿与原值一致时「确认修改」置灰，避免空提交
const isDraftChanged = (row, field) => {
  const value = Number(draftValue.value)
  if (!Number.isFinite(value)) return false
  const current = field === 'budget' ? row.dailyBudget : row.roiTarget
  if (!hasNumber(current)) return true
  return Math.abs(value - current) >= 0.005
}

const submitEdit = async (row, field) => {
  const value = Number(draftValue.value)
  if (!Number.isFinite(value)) {
    ElMessage.warning('请输入有效数值')
    return
  }
  const current = field === 'budget' ? row.dailyBudget : row.roiTarget
  const currentText = field === 'budget'
    ? (row.budgetUnlimited ? '不限' : formatMoneyOrDash(current))
    : formatRoiOrDash(current)
  if (hasNumber(current) && Math.abs(value - current) < 0.005) {
    ElMessage.info('与当前值相同，无需提交')
    return
  }
  editKey.value = ''
  try {
    await ElMessageBox.confirm(
      `将把「${EDIT_LABELS[field]}」从 ${currentText} 改为 ${value}，提交后将直接修改线上计划。`,
      '二次确认',
      { type: 'warning', confirmButtonText: '确认修改', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  emit('edit-field', { row, field, value })
}

const viewMeta = computed(() => {
  const item =
    PROMOTION_SCOPES.find((scope) => scope.value === props.view) || PROMOTION_SCOPES[0]
  return { ...item, label: PROMOTION_SCOPE_NAME[item.value] || item.label }
})
// 缺数分类只影响 tooltip 前缀，具体原因一律用后端字段原文
const missingKind = (row) =>
  row.dataState === 'no_permission' ? 'permission' : 'failure'
const budgetMissingKind = (row) => {
  if (row.dataState === 'no_permission') return 'permission'
  return props.view === 'live' ? 'empty' : 'pending'
}
const roiReason = (row) =>
  hasNumber(row.roi) && row.roi === 0 ? '没有净成交，ROI 无法计算' : roiTip(row)
const refundRateReason = (row) =>
  hasNumber(row.refundRate) && row.refundRate === 0
    ? '没有退款或没有可计算成交，退款率无法计算'
    : refundRateTip(row)
const roiTargetReason = (row) =>
  hasNumber(row.roiTarget) && row.roiTarget === 0
    ? 'ROI 目标为 0，接口未给出有效目标'
    : roiTargetTip(row)
const stateMeta = (state) => DATA_STATE[state] || DATA_STATE.no_data
// 投放状态：DELIVERY_OK → 直播中 / 投放中；LIVE_ROOM_OFF → 未开播；
// 其余状态（已暂停、余额不足、超出预算等）只显示官方文案，不标注开播
const deliveryMeta = (code) => DELIVERY_STATUS[code] || { label: code || '—', type: 'info' }
const deliveryText = (row) =>
  row.deliveryStatusDisplay || deliveryMeta(row.deliveryStatus).label || '—'
const deliveryTip = (row) => {
  if (!row.deliveryStatus) return row.deliveryError || '暂未取到官方投放状态'
  return [
    `官方 status：${row.deliveryStatus}（${row.deliveryStatusLabel}）`,
    `opt_status：${row.deliveryOptStatus || '—'}`,
    `计划：${row.deliveryPlanName || '—'}（${row.deliveryPlanId || '—'}）`,
    `预算：${formatMoneyOrDash(row.deliveryPlanBudget)}`,
    `ROI 目标：${formatRoi(row.deliveryPlanRoiGoal)}`,
    `主播：${row.deliveryAnchorName || '—'}`,
    `modify_time：${row.deliveryModifyTime || '—'}`,
    `同步于：${formatUtcDateTime(row.deliverySyncedAt)}`,
  ].join(' · ')
}
// 状态灯沿用常量里的语义 type，不再用彩色胶囊：success→绿、warning→琥珀、danger→红、其余灰
const TONE_BY_TYPE = { success: 'ok', warning: 'warn', danger: 'crit', info: 'off' }
const toneOf = (type) => TONE_BY_TYPE[type] || 'off'
const rowClassName = ({ row }) => (row.dataState === 'no_permission' ? 'row--disabled' : '')

const tradeTip = (row) => {
  if (row.revenue === null || row.revenue === undefined) return '接口未返回成交字段，不可用'
  return `${viewMeta.value.label}口径 · 净成交 ${formatMoneyOrDash(row.settleAmount)} · 净成交 ${row.settleOrderCount || 0} 单`
}

const roiTip = (row) => {
  if (row.roi === null || row.roi === undefined) return '接口未返回 ROI 字段，不可用'
  return `${viewMeta.value.label}${NET_SETTLE_ROI_LABEL}（分母为综合成本，含达人佣金）`
}

// 1h 退款率：官方 refund_rate 字段恒为 0，这里按 1h 退款额 ÷ 整体成交金额自算
const refundRateTip = (row) => {
  if (!hasNumber(row.refundRate)) return '1h 口径：1h 退款额 ÷ 整体成交金额（自算）；当前无可计算数据'
  return `1h 口径：1h 退款额 ¥${formatMoney(row.refundAmount)} ÷ 整体成交金额 ¥${formatMoney(row.revenue)}（自算，非官方退款率字段）· 1h 退款 ${row.refundOrderCount || 0} 单`
}

const costTip = (row) => {
  if (row.costSource === 'db_fallback') {
    return `区间汇总接口取数失败，已回落到本地日数据加总（可能不完整）${row.costError ? `：${row.costError}` : ''}`
  }
  if (row.costSource === 'qianchuan_range') {
    return '统计周期内乘方计划综合成本（含达人佣金），来自乘方区间汇总接口（直播 + 商品）'
  }
  return '本地日数据加总（综合成本）'
}

const brandTip = (row) => {
  if (hasNumber(row.brandCost)) {
    return '品牌投放消耗：qianchuan/brand/report/ad/get 计划维度 stat_cost 翻页求和（marketing_goal=ALL）'
  }
  return `品牌投放数据不可用：${row.brandError || '接口未返回 stat_cost'}`
}

const accountCostTip = (row) => {
  if (hasNumber(row.accountCostTotal)) {
    return `账户综合成本 = 乘方计划综合成本 ¥${formatMoney(row.costTotal)} + 品牌投放 ¥${formatMoney(row.brandCost)}`
  }
  return '品牌投放数据不可用，账户综合成本暂无法计算；乘方计划综合成本不受影响'
}

const hasNumber = (value) => typeof value === 'number' && Number.isFinite(value)

const balanceTip = (row) =>
  hasNumber(row.balance)
    ? '账户余额：qianchuan/account/balance/get 的 account_general_total（单位 1/100000 元，已换算）'
    : `余额未取到${row.balanceError ? `：${row.balanceError}` : '：接口未返回或缺少资金查询权限'}`

const budgetTip = (row) => {
  if (row.budgetUnlimited) return '账户日预算类型为「不限」，接口返回 0 不代表 0 元'
  if (!hasNumber(row.dailyBudget)) {
    return props.view === 'live'
      ? '该账户当前没有在投直播主计划，取不到日预算'
      : '商品计划未接入，商品 / 合计视图不展示直播计划预算'
  }
  return '直播主计划日预算（每抖音号一条计划）'
}

const roiTargetTip = (row) => {
  if (hasNumber(row.roiTarget)) {
    return '直播主计划的综合营销ROI目标（与1h净成交综合ROI同源，分母含达人佣金）'
  }
  return props.view === 'live'
    ? '该账户当前没有在投直播主计划，取不到 ROI 目标'
    : '商品计划未接入，商品 / 合计视图不展示直播计划 ROI 目标'
}

const handleRowClick = (row) => {
  if (row.dataState !== 'no_permission') emit('drill', row)
}
</script>

<style scoped>
.accounts__name {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

/* 批量页账户列：头像 + 两行文字 */
.accounts__account {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.accounts__account .accounts__name {
  min-width: 0;
}

/* 在播头像：红圈呼吸 + 右下角标，整体仍是 32px，不挤占列宽 */
.accounts__avatar-btn {
  position: relative;
  display: inline-flex;
  flex: 0 0 auto;
  padding: 0;
  border: 0;
  background: none;
  line-height: 0;
  cursor: pointer;
  border-radius: 10px;
  transition: transform 0.16s ease;
}

.accounts__avatar-btn:hover {
  transform: translateY(-1px);
}

.accounts__avatar-btn:focus-visible {
  outline: 2px solid #f04438;
  outline-offset: 2px;
}

.accounts__avatar-btn::after {
  content: '';
  position: absolute;
  inset: -3px;
  border-radius: 12px;
  border: 2px solid #f04438;
  pointer-events: none;
  animation: live-avatar-breathe 1.8s ease-in-out infinite;
}

.accounts__live-dot {
  position: absolute;
  right: -3px;
  bottom: -3px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #f04438;
  border: 2px solid #fff;
  box-shadow: 0 0 0 1px rgba(240, 68, 56, 0.35);
  pointer-events: none;
}

@keyframes live-avatar-breathe {
  0%,
  100% {
    opacity: 1;
    box-shadow: 0 0 0 0 rgba(240, 68, 56, 0.32);
  }
  50% {
    opacity: 0.55;
    box-shadow: 0 0 0 4px rgba(240, 68, 56, 0);
  }
}

/* 批量页紧凑版：固定表格布局 + 百分比列宽，13 列合计 100%，常见屏宽不出横向滚动条 */
.accounts--compact :deep(.el-table__header),
.accounts--compact :deep(.el-table__body) {
  table-layout: fixed;
  width: 100%;
}

.accounts--compact :deep(.el-table .cell) {
  padding: 0 12px;
  line-height: 22px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.accounts--compact :deep(.el-table th.el-table__cell) {
  padding: 8px 0;
}

.accounts--compact :deep(.el-table th.el-table__cell .cell) {
  font-size: 13px;
  font-weight: 500;
}

.accounts--compact :deep(.el-table .cell) {
  font-size: 15px;
}

/* 在播头像外围红圈 + 呼吸光晕最多外扩 7px，行高留足空间，避免被 cell 的 overflow 裁掉 */
.accounts--compact .accounts__account {
  padding: 6px 0;
}

.accounts--compact :deep(.el-table td.el-table__cell) {
  padding: 8px 0;
}

.accounts--compact :deep(.status) {
  font-size: 14px;
}

.accounts--compact .accounts__title {
  font-size: 15px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.accounts--compact .accounts__name {
  gap: 0;
  line-height: 20px;
}

.accounts--compact .accounts__name .mono {
  font-size: 14px;
}

.accounts--compact .accounts__plan-id {
  font-size: 15px;
  letter-spacing: 0;
}

.accounts--compact .num {
  font-size: 15px;
  font-variant-numeric: tabular-nums;
}

.accounts--compact .accounts__cost-main {
  font-size: 15px;
}

.accounts--compact .accounts__cost-sub {
  font-size: 14px;
  white-space: nowrap;
}

.accounts--compact .accounts__actions :deep(.el-button) {
  font-size: 15px;
  padding: 0 2px;
}

/* 调速/暂停按钮与右侧「素材榜」拉开 5px，避免贴在一起 */
.accounts--compact .accounts__speed-wrap {
  margin-right: 5px;
}

.accounts--compact .accounts__speed-trigger,
.accounts--compact .accounts__speed-text {
  font-size: 14px;
}

.accounts__title {
  font-weight: 500;
}

/* 行内编辑：值本身是按钮，悬停出现铅笔；弹层内为输入 + 确认 */
.accounts__editable {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  cursor: pointer;
}

.accounts__editable:hover {
  color: var(--qc-primary);
}

.accounts__edit-icon {
  font-size: 12px;
  opacity: 0;
  transition: opacity 0.15s;
}

.accounts__editable:hover .accounts__edit-icon {
  opacity: 0.85;
}

.accounts__editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.accounts__editor-title {
  font-size: 13px;
  font-weight: 600;
}

.accounts__editor-input {
  width: 100%;
}

.accounts__editor-hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--qc-ink-3);
}

.accounts__editor-warn {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--qc-warning);
}

.accounts__editor-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.accounts__cost {
  display: flex;
  flex-direction: column;
  gap: 2px;
  align-items: flex-end;
}

.accounts__cost-main {
  font-weight: 600;
}

.accounts__cost-sub {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.delivery {
  display: flex;
  align-items: center;
}

.accounts__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
}

/* 一键调速：圆形加号；控量进行中变为「暂停 + 正在一键控量」胶囊 */
.accounts__speed-wrap {
  display: inline-flex;
  align-items: center;
}

/* 一键调速入口：文字 + 圆形加号，宽度按内容自适应 */
.accounts__speed-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 6px 0 4px;
  border: 1px solid transparent;
  border-radius: var(--qc-radius-sm);
  background: none;
  color: var(--qc-primary);
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}

.accounts__speed-trigger:hover {
  background: var(--qc-primary-soft);
}

.accounts__speed-trigger--disabled,
.accounts__speed-trigger:disabled {
  color: var(--qc-ink-3);
  cursor: not-allowed;
}

.accounts__speed-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border: 1px solid currentColor;
  border-radius: 50%;
  font-size: 11px;
}

/* 状态按钮：起量中「结束」/ 控量中「暂停」，只在对应状态出现在加号左侧 */
.accounts__speed-text {
  height: 22px;
  padding: 0 7px;
  border-radius: var(--qc-radius-sm);
  border: 1px solid;
  background: #fff;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}

.accounts__speed-text--pause {
  border-color: var(--qc-warning);
  color: var(--qc-warning);
}

.accounts__speed-text--pause:hover {
  background: var(--qc-warning);
  color: #fff;
}

.accounts__speed-text--end {
  border-color: var(--qc-danger);
  color: var(--qc-danger);
}

.accounts__speed-text--end:hover {
  background: var(--qc-danger);
  color: #fff;
}

.usage {
  display: flex;
  align-items: center;
  gap: 8px;
}

.usage :deep(.gauge) {
  width: 100%;
}

.usage :deep(.gauge__value) {
  width: 38px;
  text-align: right;
}

:deep(.row--disabled) {
  opacity: 0.55;
  background: #fbfbfc;
}
</style>
