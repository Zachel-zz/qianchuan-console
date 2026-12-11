import { onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { abortJob, executeBatch, fetchJob, previewBatch, rollbackJob } from '@/api/modules/batch'

export function useBatchOperation() {
  const preview = ref(null)
  const job = ref(null)
  const previewVisible = ref(false)
  const previewLoading = ref(false)
  const executing = ref(false)
  const jobLoading = ref(false)
  let timer = null

  const stopPolling = () => {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }

  const pollJob = (jobNo) => {
    stopPolling()
    timer = setInterval(async () => {
      try {
        const data = await fetchJob(jobNo)
        job.value = data
        if (!['pending', 'running'].includes(data.status)) {
          stopPolling()
          if (data.status === 'success') ElMessage.success('批处理执行完成')
          else if (data.status === 'partial') ElMessage.warning('部分计划执行失败，可回滚')
          else if (data.status === 'aborted') ElMessage.info('批次已中止')
        }
      } catch (error) {
        stopPolling()
      }
    }, 1000)
  }

  const loadPreview = async (payload) => {
    previewLoading.value = true
    try {
      preview.value = await previewBatch(payload)
      previewVisible.value = true
      return preview.value
    } finally {
      previewLoading.value = false
    }
  }

  const confirmExecute = async (payload) => {
    executing.value = true
    try {
      const data = await executeBatch(payload)
      job.value = data
      previewVisible.value = false
      ElMessage.success(`批次 ${data.jobNo} 已提交，正在执行`)
      pollJob(data.jobNo)
      return data
    } finally {
      executing.value = false
    }
  }

  const handleAbort = async () => {
    if (!job.value) return
    jobLoading.value = true
    try {
      job.value = await abortJob(job.value.jobNo)
      ElMessage.warning('已发送中止指令，剩余计划不再执行')
    } finally {
      jobLoading.value = false
    }
  }

  const handleRollback = async (jobNo) => {
    jobLoading.value = true
    try {
      job.value = await rollbackJob(jobNo)
      ElMessage.success(`已回滚 ${job.value.rollbackCount} 条计划`)
    } finally {
      jobLoading.value = false
    }
  }

  const openJob = async (jobNo) => {
    jobLoading.value = true
    try {
      job.value = await fetchJob(jobNo)
      if (['pending', 'running'].includes(job.value.status)) pollJob(jobNo)
    } finally {
      jobLoading.value = false
    }
  }

  onUnmounted(stopPolling)

  return {
    preview,
    job,
    previewVisible,
    previewLoading,
    executing,
    jobLoading,
    loadPreview,
    confirmExecute,
    handleAbort,
    handleRollback,
    openJob,
    stopPolling,
  }
}
