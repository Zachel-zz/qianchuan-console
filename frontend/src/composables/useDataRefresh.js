import { computed, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { cancelRefresh, fetchRefresh, startRefresh } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'

const DAY_MS = 24 * 60 * 60 * 1000

const STATUS_TEXT = {
  queued: '排队中',
  running: '同步中',
  done: '已完成',
  partial: '部分成功',
  failed: '失败',
  cancelled: '已停止',
}

function toBeijingText(value) {
  if (!value) return ''
  const parsed = new Date(value.endsWith('Z') ? value : `${value}Z`)
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleString('zh-CN', { hour12: false })
}

/**
 * 全站统一刷新：状态、轮询、停止、结果都在这里，页面只负责传日期区间、账户和数据域。
 */
export function useDataRefresh({ domains = [], onDone } = {}) {
  const task = ref(null)
  const running = ref(false)
  const cancelling = ref(false)
  const resultVisible = ref(false)
  let timer = null

  const isRunning = computed(
    () => running.value || ['queued', 'running'].includes(task.value?.status),
  )
  const totalDays = computed(() => (task.value?.dates || []).length)
  const doneDays = computed(() => (task.value?.doneDates || []).length)
  const progressText = computed(() => {
    const current = task.value
    if (!current) return '正在提交刷新任务…'
    const scope = current.currentDate
      ? `；当前 ${current.currentDate} ${current.currentScopeLabel || ''}`
      : ''
    return `已回源 ${doneDays.value}/${totalDays.value} 天${scope}`
  })
  const lastSyncText = computed(() => toBeijingText(task.value?.lastSyncAt))

  const statusText = (value) => STATUS_TEXT[value] || value || '—'
  const statusTagType = (value) =>
    ({
      ok: 'success',
      partial: 'warning',
      error: 'danger',
      done: 'success',
      cancelled: 'info',
      running: 'primary',
    })[value] || 'info'

  const stopTimer = () => {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }

  const poll = (taskId) => {
    stopTimer()
    timer = setTimeout(async () => {
      timer = null
      try {
        const current = await fetchRefresh(taskId)
        task.value = current
        if (['queued', 'running'].includes(current.status)) {
          poll(taskId)
          return
        }
        running.value = false
        cancelling.value = false
        resultVisible.value = true
        if (current.status === 'done') {
          ElMessage.success(
            `同步完成：回源 ${totalDays.value} 天，拉取 ${current.summary?.rows || 0} 行，` +
              `耗时 ${current.durationSeconds ?? '—'} 秒`,
          )
        } else if (current.status === 'partial') {
          ElMessage.warning('同步部分完成，请查看失败账户原因')
        } else if (current.status === 'cancelled') {
          ElMessage.info(current.message || '已停止刷新')
        } else {
          ElMessage.error(`同步失败：${current.message || '请查看明细'}`)
        }
        await onDone?.()
      } catch (err) {
        running.value = false
        cancelling.value = false
        ElMessage.error(`刷新结果查询失败：${describeApiError(err)}`)
      }
    }, 1500)
  }

  const start = async ({ advertiserIds, startDate, endDate }) => {
    if (isRunning.value) return
    if (!startDate || !endDate) {
      ElMessage.warning('当前页面的日期区间还在加载，请稍后再刷新')
      return
    }
    const days =
      Math.round((new Date(`${endDate}T00:00:00`) - new Date(`${startDate}T00:00:00`)) / DAY_MS) + 1
    if (days > 7) {
      try {
        await ElMessageBox.confirm(
          `本次区间 ${days} 天，回源耗时可能较长，建议先刷新近 7 天。是否继续？`,
          '刷新区间较大',
          { type: 'warning', confirmButtonText: '继续刷新', cancelButtonText: '取消' },
        )
      } catch {
        return
      }
    }
    running.value = true
    cancelling.value = false
    task.value = null
    try {
      const current = await startRefresh({
        advertiserIds: advertiserIds || 'all',
        startDate,
        endDate,
        domains,
      })
      task.value = current
      if (current.notice) ElMessage.warning(current.notice)
      ElMessage.info(
        `已开始回源 ${current.requestedRange?.startDate}~${current.requestedRange?.endDate}，` +
          `实际 ${current.dates?.length || 0} 天`,
      )
      poll(current.taskId)
    } catch (err) {
      running.value = false
      ElMessage.error(`刷新失败：${describeApiError(err)}`)
    }
  }

  const cancel = async () => {
    if (!task.value?.taskId || cancelling.value) return
    cancelling.value = true
    try {
      task.value = await cancelRefresh(task.value.taskId)
      ElMessage.info('已请求停止，当前请求完成后停止')
    } catch (err) {
      cancelling.value = false
      ElMessage.error(`停止失败：${describeApiError(err)}`)
    }
  }

  onUnmounted(stopTimer)

  return {
    task,
    running,
    cancelling,
    resultVisible,
    isRunning,
    totalDays,
    doneDays,
    progressText,
    lastSyncText,
    statusText,
    statusTagType,
    start,
    cancel,
    closeResult: () => {
      resultVisible.value = false
    },
  }
}
