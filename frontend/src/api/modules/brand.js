import request, { describeApiError } from '../request'

// 品牌管理接口（简化口径：品牌 → 抖音号 → 主播；千川账户只读关联）
// 路径只在封装处维护，页面不出现硬编码
const BASE = '/brands'

// 读接口统一 silent：页面自己区分 404 / 403 / 超时并保留旧数据，避免全局 toast 重复刷屏
const readConfig = (params) => (params === undefined ? { silent: true } : { params, silent: true })
// 写接口同样 silent：弹窗内联展示后端 409 原因（已属其他品牌 / 重复绑定等）
const writeConfig = (config = {}) => ({ silent: true, ...config })

export const fetchBrands = (params, config = {}) =>
  request.get(BASE, { ...readConfig(params), ...config })

export const fetchBrand = (brandId, config = {}) =>
  request.get(`${BASE}/${brandId}`, { ...readConfig(), ...config })

export const createBrand = (payload, config = {}) =>
  request.post(BASE, payload, writeConfig(config))

export const updateBrand = (brandId, payload, config = {}) =>
  request.patch(`${BASE}/${brandId}`, payload, writeConfig(config))

export const updateBrandProfile = (brandId, payload, config = {}) =>
  request.patch(`${BASE}/${brandId}/profile`, payload, writeConfig(config))

export const archiveBrand = (brandId, config = {}) =>
  request.post(`${BASE}/${brandId}/archive`, null, writeConfig(config))

// 未绑定的抖音号候选（含头像、昵称、关联千川账户），供绑定弹窗搜索
export const fetchAwemeOptions = (config = {}) =>
  request.get(`${BASE}/aweme-options`, { ...readConfig(), ...config })

// 识别 / 同步抖音号：从千川账户侧拉取并回填品牌下的抖音号
export const syncBrandAwemes = (payload = {}, config = {}) =>
  request.post(`${BASE}/aweme-sync`, payload, writeConfig(config))

// 绑定已有抖音号（不手工输入 aweme_id 作为主路径）
export const bindBrandAweme = (brandId, payload, config = {}) =>
  request.post(`${BASE}/${brandId}/awemes`, payload, writeConfig(config))

// 解绑抖音号：按后端约定 DELETE 同一集合路径，awemeId 放请求体
export const unbindBrandAweme = (brandId, awemeId, config = {}) =>
  request.delete(`${BASE}/${brandId}/awemes`, {
    data: { awemeId },
    ...writeConfig(config),
  })

export const bindAwemeHost = (brandId, awemeId, payload, config = {}) =>
  request.post(
    `${BASE}/${brandId}/awemes/${encodeURIComponent(awemeId)}/hosts`,
    payload,
    writeConfig(config),
  )

export const updateAwemeHost = (brandId, awemeId, hostId, payload, config = {}) =>
  request.patch(
    `${BASE}/${brandId}/awemes/${encodeURIComponent(awemeId)}/hosts/${encodeURIComponent(hostId)}`,
    payload,
    writeConfig(config),
  )

export const unbindAwemeHost = (brandId, awemeId, hostId, config = {}) =>
  request.delete(
    `${BASE}/${brandId}/awemes/${encodeURIComponent(awemeId)}/hosts/${encodeURIComponent(hostId)}`,
    writeConfig(config),
  )

// 主播台账沿用既有接口（live_host 唯一权威），绑定弹窗只读选择
export const fetchLiveHosts = (params, config = {}) =>
  request.get('/live-hosts', { ...readConfig(params), ...config })

/**
 * 统一错误语义（设计稿 §2.3 / §7 风险）：
 * - 404：后端品牌接口尚未合入，给「接口未就绪」空态，不伪装成「暂无品牌」
 * - 403：无权限，列表/详情走 /403
 * - 超时 / 断网：明确文案，不清空已渲染的数据
 */
export const brandRequestState = (error) => {
  const status = error?.response?.status
  if (status === 404) {
    return {
      kind: 'notReady',
      text: '品牌接口未就绪（HTTP 404），后端合入后刷新即可；当前不展示任何编造数据。',
    }
  }
  if (status === 403) {
    return {
      kind: 'forbidden',
      text: '当前账号没有品牌查看权限（HTTP 403），请联系管理员分配 brand:view。',
    }
  }
  if (error?.code === 'ECONNABORTED' || error?.code === 'ETIMEDOUT') {
    return { kind: 'timeout', text: '请求超时，后端可能仍在处理；页面保留上一次成功的数据。' }
  }
  if (!error?.response) {
    return { kind: 'offline', text: '无法连接后端服务，请确认后端已启动；页面保留上一次成功的数据。' }
  }
  return { kind: 'error', text: describeApiError(error) }
}

// 写操作错误：把后端 409 的 detail 原文直接给用户（已属品牌 / 重复绑定等）
export const brandErrorText = (error) => {
  const status = error?.response?.status
  const detail = error?.response?.data?.detail
  if (status === 404) return '品牌接口未就绪（HTTP 404），本次操作未生效'
  if (status === 403) return '缺少权限（HTTP 403），本次操作未生效'
  if (typeof detail === 'string' && detail) return detail
  if (status === 409) return error?.response?.data?.message || '数据冲突，请刷新后重试'
  return describeApiError(error)
}
