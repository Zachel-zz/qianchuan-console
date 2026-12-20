import request, { describeApiError } from '../request'

// 主播信息库：沿用既有主播台账接口（live_host 唯一权威），不绑定品牌/抖音号
const BASE = '/live-hosts'

export const fetchLiveHosts = (params, config = {}) =>
  request.get(BASE, { params, silent: true, ...config })

// 后端现有 POST /live-hosts 为按 host_id upsert：新建与编辑都走它，停用传 enabled=false
export const saveLiveHost = (payload, config = {}) =>
  request.post(BASE, payload, { silent: true, ...config })

export const hostRequestState = (error) => {
  const status = error?.response?.status
  if (status === 404) {
    return {
      kind: 'notReady',
      text: '主播台账接口未就绪（HTTP 404），后端补字段后刷新即可；当前不展示编造数据。',
    }
  }
  if (status === 403) {
    return { kind: 'forbidden', text: '当前账号没有主播库查看权限（需 live:view）。' }
  }
  if (error?.code === 'ECONNABORTED' || error?.code === 'ETIMEDOUT') {
    return { kind: 'timeout', text: '请求超时，后端可能仍在处理；页面保留上一次成功的数据。' }
  }
  if (!error?.response) {
    return { kind: 'offline', text: '无法连接后端服务，请确认后端已启动；页面保留上一次成功的数据。' }
  }
  return { kind: 'error', text: describeApiError(error) }
}

export const hostErrorText = (error) => {
  const status = error?.response?.status
  const detail = error?.response?.data?.detail
  if (status === 404) return '主播台账接口未就绪（HTTP 404），本次操作未生效'
  if (status === 403) return '缺少权限（需 live:task_edit），本次操作未生效'
  if (typeof detail === 'string' && detail) return detail
  return describeApiError(error)
}
