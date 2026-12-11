import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { fetchAlerts, fetchOverview, fetchSystemMeta, fetchTrend, pollDashboard } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import { useAccountStore } from '@/stores/account'

export function useDashboardData() {
  const accountStore = useAccountStore()
  const overview = ref({ summary: {}, accounts: [] })
  const trend = ref({ buckets: [], points: [], accounts: [] })
  const alerts = ref([])
  const loading = ref(false)
  const errorMessage = ref('')
  // 轮询状态：上次同步时间 / 下次刷新时间 / 模式 / 退避，由后端统一调度
  const polling = ref({})
  const countdown = ref(0)
  // 当前时间心跳：让「数据截至超过 15 分钟」告警能随秒级定时器自动刷新
  const nowTick = ref(Date.now())

  // 全域推广三视图：直播 / 商品 / 合计（合计 = 直播 + 商品，不落库）
  const view = ref('live')
  const granularity = ref('day')
  // 统计周期：今天 / 昨天 / 最近3天 / 最近7天 / 最近15天 / 最近30天 / 上周 / 本月 / 上月 / 自定义
  // 具体起止日期由后端 resolve_period 统一换算（最近 N 天不含今天）
  const period = ref('today')
  // 自定义周期：['YYYY-MM-DD', 'YYYY-MM-DD']，没选全时先不请求，避免把空区间发到后端
  const customRange = ref([])
  // 全域推广报表没有 time_granularity 参数，真实源只有日粒度
  const supportsHourly = ref(true)

  const scopeParam = computed(() =>
    accountStore.isAll ? 'all' : accountStore.currentAccountId,
  )

  // 请求序号 + AbortController：切口径时丢弃旧响应，避免旧数据覆盖新视图
  let requestSeq = 0
  let controller = null

  const load = async () => {
    const seq = ++requestSeq
    controller?.abort()
    controller = new AbortController()
    const config = { signal: controller.signal, silent: true }
    loading.value = true

    const params = {
      advertiserIds: scopeParam.value,
      promotionScope: view.value,
      period: period.value,
    }
    if (period.value === 'custom') {
      // 起止必须成对，缺一个就等用户选完，不拿半截区间去请求
      if (customRange.value?.length !== 2) {
        loading.value = false
        return
      }
      params.startDate = customRange.value[0]
      params.endDate = customRange.value[1]
    }
    const results = await Promise.allSettled([
      fetchOverview(params, config),
      // 趋势是固定 7 天窗口，不跟随统计周期
      fetchTrend(
        {
          advertiserIds: scopeParam.value,
          promotionScope: view.value,
          granularity: granularity.value,
        },
        config,
      ),
      fetchAlerts(params, config),
    ])

    // 已经有更新的请求发出：本次结果整体丢弃
    if (seq !== requestSeq) return

    const [overviewResult, trendResult, alertResult] = results
    if (overviewResult.status === 'fulfilled') {
      overview.value = overviewResult.value
      if (overviewResult.value.polling) polling.value = overviewResult.value.polling
    }
    if (trendResult.status === 'fulfilled') trend.value = trendResult.value
    if (alertResult.status === 'fulfilled') alerts.value = alertResult.value.items || []

    const failures = results
      .filter((item) => item.status === 'rejected')
      .map((item) => item.reason)
      .filter((reason) => reason?.code !== 'ERR_CANCELED')

    if (failures.length) {
      // 接口失败时保留上一份可用数据，只提示一次真实原因
      errorMessage.value = describeApiError(failures[0])
      ElMessage.warning(`刷新失败（${failures.length}/3 个请求），已保留上次数据：${errorMessage.value}`)
    } else {
      errorMessage.value = ''
    }
    loading.value = false
  }

  const loadMeta = async () => {
    try {
      const meta = await fetchSystemMeta({ silent: true })
      supportsHourly.value = meta.supportsHourly !== false
      if (!supportsHourly.value) granularity.value = 'day'
    } catch (error) {
      // 元信息拿不到时保持默认日粒度，不影响盯盘主流程
      supportsHourly.value = false
      granularity.value = 'day'
    }
  }

  loadMeta()
  watch(
    [
      () => accountStore.currentAccountId,
      view,
      granularity,
      period,
      customRange,
    ],
    load,
    { immediate: true },
  )

  // 轮询：每 10 秒问一次后端「谁该拉」，后端按 5 分钟均分只挑一个在播账户；
  // 真正拉到数据或状态有变化时才重新拉页面数据，避免每账户每分钟都打接口。
  const POLL_INTERVAL_MS = 10 * 1000
  let pollPromise = null

  const applyPolling = (data) => {
    if (data?.polling) polling.value = data.polling
  }

  const runPoll = async (manual) => {
    try {
      const data = await pollDashboard(
        { advertiserIds: scopeParam.value, manual },
        { silent: true },
      )
      applyPolling(data)
      return data
    } catch (error) {
      // 轮询失败保持上一份数据，不打断盯盘
      return null
    }
  }

  const poll = (manual = false) => {
    if (pollPromise) {
      // 手动刷新不并入普通轮询，等当前这次结束再单独跑一次
      return manual ? pollPromise.then(() => poll(true)) : pollPromise
    }
    pollPromise = runPoll(manual).finally(() => {
      pollPromise = null
    })
    return pollPromise
  }

  const manualRefresh = async () => {
    if (loading.value) return
    loading.value = true
    try {
      const data = await poll(true)
      // 手动刷新：后端已一次拉完全部在播账户，再取回页面数据
      await load()
      if (!data) {
        ElMessage.warning('手动刷新未完成，已保留上次数据')
      } else if (data.polling?.syncComplete === false) {
        const live = data.polling.liveCount || 0
        const synced = data.polling.syncedCount || 0
        ElMessage.warning(`本轮已同步 ${synced}/${live} 家在播账户，剩余账户数据仍是上一轮，可稍后重试`)
      }
    } finally {
      loading.value = false
    }
  }

  const refreshCountdown = () => {
    const target = polling.value?.nextRefreshAt
    if (!target) {
      countdown.value = 0
      return
    }
    // 后端时间是 UTC 且不带时区后缀，这里补 Z，否则浏览器会按本地时间解析
    const normalized = /[zZ]|[+-]\d{2}:\d{2}$/.test(target) ? target : `${target}Z`
    const seconds = Math.round((new Date(normalized).getTime() - Date.now()) / 1000)
    countdown.value = Math.max(0, seconds)
  }

  const pollTimer = setInterval(async () => {
    const data = await poll(false)
    const changed = data?.pulled || (data?.statusRefreshed?.refreshed ?? 0) > 0
    if (changed) await load()
  }, POLL_INTERVAL_MS)

  const countdownTimer = setInterval(() => {
    refreshCountdown()
    nowTick.value = Date.now()
  }, 1000)
  // 进页面先跑一次，建立排期并把首个到期账户拉掉，倒计时立刻有值
  poll(false)
  refreshCountdown()

  onUnmounted(() => {
    clearInterval(pollTimer)
    clearInterval(countdownTimer)
    controller?.abort()
    requestSeq += 1
  })

  return {
    overview,
    trend,
    alerts,
    loading,
    errorMessage,
    load,
    polling,
    countdown,
    nowTick,
    manualRefresh,
    scopeParam,
    view,
    granularity,
    supportsHourly,
    period,
    customRange,
  }
}
