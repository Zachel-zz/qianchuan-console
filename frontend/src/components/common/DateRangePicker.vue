<template>
  <div ref="rootRef" class="date-scope">
    <button
      type="button"
      class="date-scope__trigger"
      :class="{ 'date-scope__trigger--open': open }"
      @click="toggle"
    >
      <span class="date-scope__text">{{ displayText }}</span>
      <el-icon class="date-scope__icon"><Calendar /></el-icon>
    </button>

    <div
      v-if="open"
      class="date-scope__panel"
      :class="{ 'date-scope__panel--right': align === 'right' }"
      role="dialog"
      aria-label="选择日期范围"
    >
      <div class="date-scope__presets">
        <button
          v-for="item in presets"
          :key="item.value"
          type="button"
          class="date-scope__preset"
          :class="{
            'date-scope__preset--active': period === item.value && !pendingStart,
            'date-scope__preset--hover': hoverPreset === item.value,
          }"
          @mouseenter="onPresetHover(item.value)"
          @mouseleave="hoverPreset = ''"
          @click="applyPreset(item.value)"
        >
          {{ item.label }}
        </button>
        <template v-if="extraPresets.length">
          <span class="date-scope__divider" />
          <button
            v-for="item in extraPresets"
            :key="item.value"
            type="button"
            class="date-scope__preset"
            :class="{
              'date-scope__preset--active': period === item.value && !pendingStart,
              'date-scope__preset--hover': hoverPreset === item.value,
            }"
            @mouseenter="onPresetHover(item.value)"
            @mouseleave="hoverPreset = ''"
            @click="applyPreset(item.value)"
          >
            {{ item.label }}
          </button>
        </template>
      </div>

      <div class="date-scope__calendar">
        <div class="date-scope__cal-head">
          <button
            type="button"
            class="date-scope__nav"
            aria-label="上一月"
            @click="shiftMonth(-1)"
          >
            <el-icon><ArrowLeft /></el-icon>
          </button>
          <div class="date-scope__cal-titles">
            <span v-for="month in months" :key="month.key" class="date-scope__month">
              {{ month.title }}
            </span>
          </div>
          <button
            type="button"
            class="date-scope__nav"
            aria-label="下一月"
            @click="shiftMonth(1)"
          >
            <el-icon><ArrowRight /></el-icon>
          </button>
        </div>

        <div class="date-scope__months">
          <div v-for="month in months" :key="month.key" class="date-scope__month-body">
            <div class="date-scope__week">
              <span v-for="label in WEEK_LABELS" :key="label">{{ label }}</span>
            </div>
            <div class="date-scope__days" @mouseleave="hoverDate = ''">
              <button
                v-for="cell in month.cells"
                :key="cell.key"
                type="button"
                class="date-scope__day"
                :class="dayClass(cell)"
                :disabled="cell.isDisabled || !cell.inMonth"
                @click="onDayClick(cell)"
                @mouseenter="onDayHover(cell)"
              >
                {{ cell.inMonth ? cell.day : '' }}
              </button>
            </div>
          </div>
        </div>
        <p v-if="maxSpanDays" class="date-scope__limit">
          单次最多可选 {{ maxSpanDays }} 天跨度（含首尾 {{ maxSpanDays + 1 }} 天）
        </p>
        <p v-if="minDateHint || minDate" class="date-scope__limit">
          {{ minDateHint || `最早可选 ${minDate}` }}
        </p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ArrowLeft, ArrowRight, Calendar } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

import { PERIOD_OPTIONS } from '@/constants'
import {
  addDays,
  addMonths,
  formatDate,
  orderRange,
  parseDate,
  resolvePresetRange,
  startOfMonth,
  todayOf,
} from '@/utils/dateRange'

const props = defineProps({
  // 当前口径：today / yesterday / last3 / ... / lastMonth / custom
  period: { type: String, default: '' },
  // 自定义区间：['YYYY-MM-DD', 'YYYY-MM-DD']
  modelValue: { type: Array, default: () => [] },
  // 左侧口径列，默认是全量自然日口径；后端只支持部分口径的页面可传子集
  presets: { type: Array, default: () => PERIOD_OPTIONS },
  // 直播等业务特有的非日期口径，如本场：{ value, label, displayText }
  extraPresets: { type: Array, default: () => [] },
  // 面板展开方向：过滤栏在右侧时用 right，避免超出视口
  align: { type: String, default: 'left' },
  // 单次可选区间跨度上限（end − start，含首尾为 +1 天）；0 表示不限制。
  // 推商品报表 90 天跨度（含首尾最多 91 天），与千川后台一致。
  maxSpanDays: { type: Number, default: 0 },
  // 最早可选日期（YYYY-MM-DD）；早于该日期的格子置灰。
  minDate: { type: String, default: '' },
  // 最早可选日期提示文案
  minDateHint: { type: String, default: '' },
})

const emit = defineEmits(['update:period', 'update:modelValue', 'change'])

// 周一为一周起始，与千川后台一致
const WEEK_LABELS = ['一', '二', '三', '四', '五', '六', '日']
const DAY_CELLS = 42

const rootRef = ref(null)
const open = ref(false)
const todayStr = ref(formatDate(todayOf()))
const viewMonth = ref(startOfMonth(todayOf()))
const hoverPreset = ref('')
const hoverDate = ref('')
// 手动点选起止时记录起点，选到终点后立即应用
const pendingStart = ref('')

const specialPreset = computed(
  () => props.extraPresets.find((item) => item.value === props.period) || null,
)

const committedRange = computed(() => {
  if (props.period && props.period !== 'custom') {
    return resolvePresetRange(props.period)
  }
  const [start, end] = props.modelValue || []
  if (start && end) return orderRange(start, end)
  return null
})

// 悬停口径 > 手动选起止 > 已生效区间
const activeRange = computed(() => {
  if (hoverPreset.value) return resolvePresetRange(hoverPreset.value)
  if (pendingStart.value) {
    const end = hoverDate.value || pendingStart.value
    return orderRange(pendingStart.value, end)
  }
  return committedRange.value
})

const displayText = computed(() => {
  const special = specialPreset.value
  if (special) return special.displayText || special.label
  const range = committedRange.value
  if (!range) return '选择日期'
  return `${range[0]} ~ ${range[1]}`
})

const months = computed(() =>
  [0, 1].map((offset) => {
    const first = addMonths(viewMonth.value, offset)
    const year = first.getFullYear()
    const month = first.getMonth()
    // 周一为一周起始：把 1 号之前空出来的位置用上月末补齐
    const offsetDays = (new Date(year, month, 1).getDay() + 6) % 7
    const start = new Date(year, month, 1 - offsetDays)
    const cells = Array.from({ length: DAY_CELLS }, (_, index) => {
      const date = addDays(start, index)
      const dateStr = formatDate(date)
      return {
        key: dateStr,
        dateStr,
        day: date.getDate(),
        inMonth: date.getMonth() === month,
        isToday: dateStr === todayStr.value,
        isDisabled:
          (Boolean(props.minDate) && dateStr < props.minDate) || dateStr > todayStr.value,
      }
    })
    return {
      key: `${year}-${month}`,
      title: `${year}年${month + 1}月`,
      cells,
    }
  }),
)

const dayClass = (cell) => {
  const range = activeRange.value
  const isStart = Boolean(range) && cell.dateStr === range[0]
  const isEnd = Boolean(range) && cell.dateStr === range[1]
  return {
    'date-scope__day--outside': !cell.inMonth,
    'date-scope__day--today': cell.isToday,
    'date-scope__day--edge': cell.inMonth && (isStart || isEnd),
    'date-scope__day--in-range':
      cell.inMonth && Boolean(range) && cell.dateStr > range[0] && cell.dateStr < range[1],
  }
}

const resetTransient = () => {
  hoverPreset.value = ''
  hoverDate.value = ''
  pendingStart.value = ''
}

const toggle = () => {
  if (open.value) {
    open.value = false
    resetTransient()
    return
  }
  todayStr.value = formatDate(todayOf())
  const range = committedRange.value
  const today = todayOf()
  const start = range ? parseDate(range[0]) : today
  const sameMonth =
    start.getFullYear() === today.getFullYear() && start.getMonth() === today.getMonth()
  const singleDay = !range || range[0] === range[1]
  // 默认「今天」时左月放上个月，双月里能直接看到今天且不留一整页未来日期
  viewMonth.value = startOfMonth(singleDay && sameMonth ? addMonths(start, -1) : start)
  resetTransient()
  open.value = true
}

const shiftMonth = (step) => {
  viewMonth.value = addMonths(viewMonth.value, step)
}

const onPresetHover = (value) => {
  hoverPreset.value = value
  const range = resolvePresetRange(value)
  if (!range) return
  // 预览区间不在当前双月视图内时，翻到该口径所在月份
  const visible = months.value.map((month) => month.key)
  const target = parseDate(range[0])
  const targetKey = `${target.getFullYear()}-${target.getMonth()}`
  if (!visible.includes(targetKey)) viewMonth.value = startOfMonth(target)
}

const applyRange = (periodValue, start, end) => {
  const [begin, finish] = orderRange(start, end)
  if (props.minDate && begin < props.minDate) {
    ElMessage.warning(props.minDateHint || `最早可选 ${props.minDate}`)
    resetTransient()
    return
  }
  emit('update:period', periodValue)
  emit('update:modelValue', [begin, finish])
  emit('change', { period: periodValue, startDate: begin, endDate: finish })
  open.value = false
  resetTransient()
}

const applyPreset = (value) => {
  const range = resolvePresetRange(value)
  if (range) {
    applyRange(value, range[0], range[1])
    return
  }
  // 本场等特殊口径没有日历区间，直接切换并收起面板
  const special = props.extraPresets.find((item) => item.value === value)
  if (!special) return
  emit('update:period', value)
  emit('change', { period: value, startDate: '', endDate: '' })
  open.value = false
  resetTransient()
}

const onDayClick = (cell) => {
  if (cell.isDisabled || !cell.inMonth) return
  if (!pendingStart.value) {
    pendingStart.value = cell.dateStr
    hoverDate.value = ''
    return
  }
  const [begin, finish] = orderRange(pendingStart.value, cell.dateStr)
  if (props.maxSpanDays > 0) {
    const span = Math.round((parseDate(finish) - parseDate(begin)) / 86400000)
    if (span > props.maxSpanDays) {
      ElMessage.warning(
        `单次最多可选 ${props.maxSpanDays} 天跨度（含首尾 ${props.maxSpanDays + 1} 天），请缩小日期范围`,
      )
      hoverDate.value = ''
      return
    }
  }
  applyRange('custom', pendingStart.value, cell.dateStr)
}

const onDayHover = (cell) => {
  if (pendingStart.value && cell.inMonth && !cell.isDisabled) hoverDate.value = cell.dateStr
}

// 点击面板外部 / Esc 收起，避免下拉悬空
const onDocumentMouseDown = (event) => {
  if (!open.value) return
  if (rootRef.value && !rootRef.value.contains(event.target)) {
    open.value = false
    resetTransient()
  }
}

const onDocumentKeydown = (event) => {
  if (event.key === 'Escape' && open.value) {
    open.value = false
    resetTransient()
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocumentMouseDown)
  document.addEventListener('keydown', onDocumentKeydown)
})

onUnmounted(() => {
  document.removeEventListener('mousedown', onDocumentMouseDown)
  document.removeEventListener('keydown', onDocumentKeydown)
})
</script>

<style scoped>
.date-scope {
  position: relative;
  display: inline-flex;
}

/* 常驻日期框：对齐 el-input small 尺寸，右侧日历图标 */
.date-scope__trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: 250px;
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--el-border-color);
  border-radius: var(--el-border-radius-small);
  background: var(--qc-card, #fff);
  color: var(--qc-ink-2, #465159);
  font-size: 12px;
  line-height: 1;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s;
}

.date-scope__trigger:hover,
.date-scope__trigger--open {
  border-color: var(--el-color-primary);
}

.date-scope__trigger:focus-visible {
  outline: none;
  border-color: var(--el-color-primary);
  box-shadow: 0 0 0 2px var(--el-color-primary-light-9);
}

.date-scope__text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}

.date-scope__icon {
  flex: none;
  font-size: 13px;
  color: var(--qc-ink-3, #6b757c);
}

.date-scope__panel {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 2200;
  display: flex;
  /* 绝对值元素默认按触发框宽度收缩，这里给足双月 + 口径列的空间 */
  width: 580px;
  background: var(--qc-card, #fff);
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  box-shadow: 0 8px 24px rgba(17, 22, 26, 0.12);
}

.date-scope__panel--right {
  left: auto;
  right: 0;
}

/* 左侧口径列 */
.date-scope__presets {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 2px;
  width: 108px;
  padding: 8px 6px;
  border-right: 1px solid var(--el-border-color-light);
}

.date-scope__preset {
  padding: 6px 10px;
  border: 0;
  border-radius: 2px;
  background: none;
  color: var(--qc-ink-2, #465159);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

/* 业务特殊口径（如本场）与日期口径分隔 */
.date-scope__divider {
  height: 1px;
  margin: 4px 6px;
  background: var(--el-border-color-light);
}

.date-scope__preset--hover {
  background: var(--qc-bg-soft, #eef1f2);
}

.date-scope__preset--active {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}

/* 右侧双月日历 */
.date-scope__calendar {
  flex: 1;
  min-width: 0;
  padding: 8px 12px 12px;
}

.date-scope__cal-head {
  position: relative;
  display: flex;
  align-items: center;
  height: 30px;
  margin-bottom: 4px;
}

.date-scope__nav {
  position: absolute;
  top: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  margin-top: -12px;
  border: 0;
  border-radius: 2px;
  background: none;
  color: var(--qc-ink-3, #6b757c);
  cursor: pointer;
}

.date-scope__nav:first-child {
  left: 0;
}

.date-scope__nav:last-child {
  right: 0;
}

.date-scope__nav:hover {
  background: var(--qc-bg-soft, #eef1f2);
  color: var(--el-color-primary);
}

.date-scope__cal-titles {
  flex: 1;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
}

.date-scope__month {
  text-align: center;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--qc-ink, #11161a);
}

.date-scope__months {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
}

.date-scope__week,
.date-scope__days {
  display: grid;
  grid-template-columns: repeat(7, 30px);
}

.date-scope__week {
  margin-bottom: 2px;
}

.date-scope__week span {
  height: 24px;
  line-height: 24px;
  text-align: center;
  font-size: 11px;
  color: var(--qc-ink-3, #6b757c);
}

.date-scope__limit {
  margin: 6px 0 0;
  font-size: 11px;
  line-height: 1.4;
  color: var(--qc-ink-3, #6b757c);
}

.date-scope__day {
  position: relative;
  width: 30px;
  height: 30px;
  border: 0;
  border-radius: 2px;
  background: none;
  color: var(--qc-ink-2, #465159);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}

.date-scope__day:hover:not(:disabled) {
  background: var(--qc-bg-soft, #eef1f2);
}

/* 选中区间：端点深蓝、区间内浅蓝底 */
.date-scope__day--in-range {
  background: #e8f1ff;
  border-radius: 0;
  color: var(--qc-ink, #11161a);
}

.date-scope__day--edge {
  background: #2f6fed;
  border-radius: 2px;
  color: #fff;
  font-weight: 600;
}

.date-scope__day--edge:hover:not(:disabled) {
  background: #245bd0;
}

.date-scope__day--outside {
  color: var(--qc-line-strong, #c2cacf);
}

.date-scope__day--today::after {
  content: '';
  position: absolute;
  left: 50%;
  bottom: 3px;
  width: 3px;
  height: 3px;
  margin-left: -1.5px;
  border-radius: 50%;
  background: currentColor;
}

.date-scope__day:disabled {
  color: var(--el-text-color-disabled, #c0c4cc);
  cursor: not-allowed;
}
</style>
