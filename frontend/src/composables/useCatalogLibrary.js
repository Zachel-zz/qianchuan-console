import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { describeApiError } from '@/api/request'
import { useAccountStore } from '@/stores/account'
import { formatUtcDateTime } from '@/utils/format'

const FRESHNESS_LABELS = { fresh: '数据新鲜', stale: '数据已过期', empty: '无数据' }

// 商品库 / 素材库共用：日期口径、搜索、排序、分页与请求竞态处理
export function useCatalogLibrary(fetcher, options = {}) {
  const accountStore = useAccountStore()

  // 与经营分析一致的默认口径；DateRangePicker 负责下发快捷口径或自定义区间
  const period = ref('today')
  const customRange = ref([])
  const keyword = ref('')
  const sortBy = ref('cost')
  const onlyWithData = ref(false)
  // 素材库挂车筛选；商品库不使用该参数
  const attached = ref('attached')
  // 素材库 eCPM 快捷筛选：all / highClickLowCvr（CTR 高于中位数、CVR 低于中位数）
  const ecpmFilter = ref('all')
  // 商品库筛选：所属计划类型（self=商品自选 / full=全店托管 / all=全部）与有无消耗
  const planType = ref('all')
  const hasCost = ref('all')
  // 只看可投商品（product/available/get 可售列表）/ 只看跑量优选商品
  const availableOnly = ref(false)
  const runGoodOnly = ref(false)
  const page = ref(1)
  const pageSize = ref(Number(options.pageSize) || 20)

  const data = ref({ window: {}, summary: {}, items: [], total: 0 })
  const loading = ref(false)
  const error = ref('')
  const total = computed(() => Number(data.value.total || 0))
  // 读契约：asOf / dataStatus 由后端本地库最后写入时间给出
  const freshness = computed(() => {
    const asOf = data.value.asOf
    const status = data.value.dataStatus || ''
    const label = FRESHNESS_LABELS[status] || ''
    if (!asOf) {
      return {
        text: status === 'empty' ? '无数据' : '暂无同步记录',
        stale: status !== 'fresh',
      }
    }
    return {
      text: `${formatUtcDateTime(asOf)}${label ? `（${label}）` : ''}`,
      stale: status !== 'fresh',
    }
  })

  let requestSeq = 0
  let controller = null

  const load = async () => {
    const seq = ++requestSeq
    controller?.abort()
    controller = new AbortController()
    const config = { signal: controller.signal, silent: true }
    const params = {
      advertiserIds: accountStore.currentAccountId,
      period: period.value,
      keyword: keyword.value.trim(),
      sortBy: sortBy.value,
      page: page.value,
      pageSize: pageSize.value,
    }
    if (onlyWithData.value) params.onlyWithData = true
    if (attached.value !== 'all') params.attached = attached.value
    if (ecpmFilter.value !== 'all') params.ecpmFilter = ecpmFilter.value
    if (planType.value !== 'all') params.planType = planType.value
    if (hasCost.value !== 'all') params.hasCost = hasCost.value
    if (availableOnly.value) params.availableOnly = true
    if (runGoodOnly.value) params.runGoodOnly = true
    if (period.value === 'custom') {
      // 起止必须成对，缺一个就等用户选完，避免把半截区间发到后端
      if (customRange.value?.length !== 2) return
      params.startDate = customRange.value[0]
      params.endDate = customRange.value[1]
    }

    loading.value = true
    try {
      const result = await fetcher(params, config)
      if (seq !== requestSeq) return
      data.value = result
      error.value = ''
    } catch (err) {
      if (err?.code === 'ERR_CANCELED') return
      error.value = describeApiError(err)
      ElMessage.warning(`加载失败，已保留上次数据：${error.value}`)
    } finally {
      if (seq === requestSeq) loading.value = false
    }
  }

  const onDateRangeChange = ({ period: nextPeriod, startDate, endDate }) => {
    if (nextPeriod === 'custom') customRange.value = [startDate, endDate]
    period.value = nextPeriod
    page.value = 1
  }

  const search = () => {
    page.value = 1
    load()
  }

  const resetFilters = () => {
    keyword.value = ''
    sortBy.value = 'cost'
    onlyWithData.value = false
    attached.value = 'attached'
    ecpmFilter.value = 'all'
    planType.value = 'all'
    hasCost.value = 'all'
    availableOnly.value = false
    runGoodOnly.value = false
    page.value = 1
    load()
  }

  const onPageChange = (value) => {
    page.value = value
    load()
  }

  const onSizeChange = (value) => {
    pageSize.value = value
    page.value = 1
    load()
  }

  watch(
    [() => accountStore.currentAccountId, period, customRange, sortBy, onlyWithData, attached, ecpmFilter, planType, hasCost, availableOnly, runGoodOnly],
    () => {
      page.value = 1
      load()
    },
    { immediate: true },
  )

  onUnmounted(() => {
    controller?.abort()
    requestSeq += 1
  })

  return {
    period,
    customRange,
    keyword,
    sortBy,
    onlyWithData,
    attached,
    ecpmFilter,
    planType,
    hasCost,
    availableOnly,
    runGoodOnly,
    page,
    pageSize,
    data,
    loading,
    error,
    total,
    freshness,
    load,
    search,
    resetFilters,
    onPageChange,
    onSizeChange,
    onDateRangeChange,
  }
}
