import axios from 'axios'
import { ElMessage } from 'element-plus'

const TOKEN_KEY = 'qc_ops_token'

export const tokenStorage = {
  get: () => localStorage.getItem(TOKEN_KEY) || '',
  set: (token) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
}

const request = axios.create({
  baseURL: '/api/v1',
  timeout: 30000,
})

request.interceptors.request.use((config) => {
  const token = tokenStorage.get()
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

/** 把后端错误整理成一句可排查的中文：HTTP 状态 + detail/code。 */
export function describeApiError(error) {
  if (!error) return '未知错误'
  const status = error.response?.status
  const data = error.response?.data
  let detail = data?.detail
  if (Array.isArray(detail)) {
    detail = detail.map((item) => item?.msg || JSON.stringify(item)).join('；')
  }
  if (!detail) detail = data?.message || error.message || '未知错误'
  const code = data?.code ? `（错误码 ${data.code}）` : ''
  if (status) return `HTTP ${status}：${detail}${code}`
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') {
    const seconds = Math.round((error.config?.timeout || 30000) / 1000)
    return `请求超时（${seconds} 秒），后端可能仍在处理，请先核对批次再重试`
  }
  if (!error.response) return '无法连接后端服务，请确认后端已启动'
  return `${detail}${code}`
}

// 短时间内的同类错误只弹一条，避免切口径时堆一屏 toast
const TOAST_WINDOW = 2000
let lastToast = { message: '', at: 0 }

function toastError(message) {
  const now = Date.now()
  if (lastToast.message === message && now - lastToast.at < TOAST_WINDOW) return
  lastToast = { message, at: now }
  ElMessage.error(message)
}

request.interceptors.response.use(
  (response) => response.data,
  (error) => {
    if (axios.isCancel(error) || error.code === 'ERR_CANCELED') {
      return Promise.reject(error)
    }
    const status = error.response?.status
    if (status === 401) {
      tokenStorage.clear()
      if (!window.location.pathname.startsWith('/login')) {
        window.location.href = '/login'
      }
    } else if (!error.config?.silent) {
      const message = describeApiError(error)
      if (/40100|系统请求频率超限|限流/.test(message)) {
        // 千川 40100 属于平台限流，后台已统一降速重试；不要把原始报文透传到页面
        toastError('平台接口限流，后台已自动降速重试，请稍后再试')
      } else {
        toastError(`请求失败：${message}`)
      }
    }
    return Promise.reject(error)
  },
)

export default request
