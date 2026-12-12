import request from '../request'

export const previewBatch = (payload) => request.post('/batch/preview', payload)
export const executeBatch = (payload) => request.post('/batch/execute', payload)
export const fetchJobs = (params) => request.get('/batch/jobs', { params })
export const fetchJob = (jobNo) => request.get(`/batch/jobs/${jobNo}`)
export const abortJob = (jobNo) => request.post(`/batch/jobs/${jobNo}/abort`)
export const rollbackJob = (jobNo) => request.post(`/batch/jobs/${jobNo}/rollback`)
export const previewBoost = (payload) =>
  request.post('/batch/boost/preview', payload, { timeout: 120000 })
// 提交走独立超时（默认 30s 对限流退避不够）；错误由弹窗自行提示，避免重复 toast
export const executeBoost = (payload, config = {}) =>
  request.post('/batch/boost/execute', payload, { silent: true, timeout: 180000, ...config })
// 按提交幂等键回查：前端超时后用它区分「已受理」和「失败」
export const fetchBoostRequest = (requestId) =>
  request.get(`/batch/boost/requests/${encodeURIComponent(requestId)}`, {
    silent: true,
    timeout: 15000,
  })
// 追投候选（快速激活素材 - 添加视频）：仅直播计划 / 自提 / 审核通过 / 全域在投
export const fetchBoostCandidates = (params) => request.get('/batch/boost/candidates', { params })
// 直播计划全量可追投素材库：服务端分页 / 搜索 / 标签筛选（非本场报表）
export const fetchLiveLibrary = (params) => request.get('/batch/live-library', { params })
export const fetchControlTasks = (params, config = {}) =>
  request.get('/batch/control-tasks', { params, ...config })
// 直播主计划 + 画面素材 id（60s 服务端缓存；refresh=true 跳过缓存）
export const fetchLivePlan = (params) => request.get('/batch/live-plan', { params })
// 商品计划视图：计划本体 + 本地 1h 指标 + 自选/托管来源
export const fetchProductPlans = (params) => request.get('/batch/product-plans', { params })
// 计划下钻：计划 → 商品（含指标）→ 挂车短视频
export const fetchProductPlanProducts = (planId, params) =>
  request.get(`/batch/product-plans/${planId}/products`, { params })
// 删除商品计划：千川 uni_promotion/ad/status/update（opt_status=DELETE），仅推商品计划支持
export const deleteProductPlan = (data) => request.post('/batch/product-plans/delete', data)
// 编辑计划本体：日预算 / 支付ROI目标 / 投放开关（全店托管同样支持）
export const updateProductPlan = (data) =>
  request.post('/batch/product-plans/update', data, { silent: true })
// 千川账户下授权抖音号列表（本店 + 达人）
export const fetchAwemes = (params) => request.get('/batch/awemes', { params })
// 已投商品计划的商品 ID（新建计划选本店抖音号时提示冲突）
export const fetchExistingPlanProducts = (params) =>
  request.get('/batch/existing-plan-products', { params })
// 商品素材追投候选：仅自选计划 + CUSTOM + DELIVERY_OK + 非 REJECT
export const fetchProductBoostCandidates = (params) =>
  request.get('/batch/product-boost/candidates', { params })
// 直播计划日预算 / ROI 目标：走平台 uni_promotion update 接口，confirmed=true 才提交
export const updateLivePlan = (payload) =>
  request.post('/batch/live-plan/update', payload, { silent: true })
// 一键调速：起量读平台状态，控量只有本地记账（平台无控量查询接口）
export const fetchLiveSpeedState = (params) =>
  request.get('/batch/live-plan/speed-state', { params, silent: true })
export const createSmartBoost = (payload) =>
  request.post('/batch/live-plan/smart-boost', payload, { silent: true })
export const endSmartBoost = (payload) =>
  request.post('/batch/live-plan/smart-boost/stop', payload, { silent: true })
export const createSmartControl = (payload) =>
  request.post('/batch/live-plan/smart-control', payload, { silent: true })
export const markSmartControl = (payload) =>
  request.post('/batch/live-plan/smart-control/mark', payload, { silent: true })
export const stopSmartControl = (payload) =>
  request.post('/batch/live-plan/smart-control/stop', payload, { silent: true })

// 本地素材标签库：千川无自定义标签接口，与后台「标签管理」互不同步
export const fetchMaterialTags = (params) => request.get('/batch/material-tags', { params })
// 按素材批量回读标签：用于任务编辑面板「标签」列
export const fetchMaterialTagsByMaterial = (params) =>
  request.get('/batch/material-tags/by-material', { params })
export const createMaterialTag = (payload) => request.post('/batch/material-tags', payload)
export const deleteMaterialTag = (id, params) =>
  request.delete(`/batch/material-tags/${id}`, { params })
export const bindMaterialTags = (payload) => request.post('/batch/material-tags/bind', payload)
export const unbindMaterialTags = (payload) => request.post('/batch/material-tags/unbind', payload)

// 大场活动日期窗口
export const fetchBigEventWindows = (params) => request.get('/batch/big-event-windows', { params })
export const createBigEventWindow = (payload) => request.post('/batch/big-event-windows', payload)
export const updateBigEventWindow = (id, payload) =>
  request.put(`/batch/big-event-windows/${id}`, payload)
export const deleteBigEventWindow = (id) => request.delete(`/batch/big-event-windows/${id}`)

// 新素材自动追投 / 刚开播存量追投规则（按场景 + 账户）/ 审计 / 判定流水
export const fetchAutoBoostSettings = (params) => request.get('/batch/auto-boost/settings', { params })
export const updateAutoBoostSettings = (payload) => request.put('/batch/auto-boost/settings', payload)
export const fetchAutoBoostAudits = (params) => request.get('/batch/auto-boost/audits', { params })
export const fetchAutoBoostEvents = (params) => request.get('/batch/auto-boost/events', { params })

// 低 ROI 自动停投：规则与执行流水
export const fetchAutoStopSettings = (params) => request.get('/batch/auto-stop/settings', { params })
export const updateAutoStopSettings = (payload) => request.put('/batch/auto-stop/settings', payload)
export const fetchAutoStopRuns = (params) => request.get('/batch/auto-stop/runs', { params })

// 人群定向候选数据（地域逐级下钻 / 达人类目 / 达人搜索与推荐）
export const fetchAudienceRegions = (params) => request.get('/audience/regions', { params })
export const fetchAudienceCities = (params) => request.get('/audience/regions/cities', { params })
export const fetchAwemeCategories = (params) => request.get('/audience/aweme-categories', { params })
export const searchAwemeAuthors = (params) => request.get('/audience/aweme-authors/search', { params })
export const recommendAwemeAuthors = (params) =>
  request.get('/audience/aweme-authors/recommend', { params })
