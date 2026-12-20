import request from '../request'

export const fetchOverview = (params, config = {}) =>
  request.get('/dashboard/overview', { params, ...config })
export const fetchTrend = (params, config = {}) =>
  request.get('/dashboard/trend', { params, ...config })
export const fetchAlerts = (params, config = {}) =>
  request.get('/dashboard/alerts', { params, ...config })
export const pollDashboard = (params, config = {}) =>
  request.post('/dashboard/poll', null, { params, ...config })
export const fetchMaterialRank = (params, config = {}) =>
  request.get('/dashboard/materials', { params, ...config })
// 多直播间大屏：一次返回当前所有在播账户的实时快照（状态 60s 探测、素材 300s 快照）
export const fetchLiveBoard = (params, config = {}) =>
  request.get('/dashboard/live-board', { params, ...config })
// 大屏按账户独立刷新第一步：只取在播账户列表（轻量，60s 一次），据此建卡
export const fetchLiveBoardAccounts = (params, config = {}) =>
  request.get('/dashboard/live-board/accounts', { params, ...config })
// 大屏按账户独立刷新第二步：单账户快照（refresh=true 跳过后端缓存；响应含 cooldown / screenStatus）
export const fetchLiveBoardRoom = (params, config = {}) =>
  request.get('/dashboard/live-board/room', { params, ...config })
export const fetchLiveBoardTasks = (params, config = {}) =>
  request.get('/dashboard/live-board/tasks', { params, ...config })
// 「另有 N 条入池时间未知」明细：按字段给出原因，供用户自查是报表没给还是素材已消失
export const fetchUnknownJoinMaterials = (params, config = {}) =>
  request.get('/dashboard/live-board/new-materials/unknown', { params, ...config })
// 可恢复任务：本系统手动暂停的任务池（纯读本地，长期保留）
export const fetchRecoverableTasks = (params, config = {}) =>
  request.get('/dashboard/live-board/tasks/recoverable', { params, ...config })
// 恢复前实时校验平台状态；已删除/已恢复会移出池并返回说明
export const restoreRecoverableTask = (payload, config = {}) =>
  request.post('/dashboard/live-board/tasks/recoverable/restore', payload, config)
// 只删本地池记录，不操作平台任务
export const deleteRecoverableTask = (taskId, params, config = {}) =>
  request.delete(`/dashboard/live-board/tasks/recoverable/${taskId}`, { params, ...config })
// 点击可恢复池任务按钮前，实时查询平台该任务状态（GONE/DISABLE/PROCESSING/OTHER）
export const fetchRecoverableTaskPlatformStatus = (taskId, params, config = {}) =>
  request.get(`/dashboard/live-board/tasks/recoverable/${taskId}/platform-status`, {
    params,
    ...config,
  })
// 任务可改字段与状态按钮由接口决定，前端不自行判断任务类型
export const fetchLiveBoardTaskEditOptions = (params, config = {}) =>
  request.get('/dashboard/live-board/tasks/edit-options', { params, ...config })
export const updateLiveBoardTask = (taskId, payload, config = {}) =>
  request.patch(`/dashboard/live-board/tasks/${taskId}`, payload, config)
export const updateLiveBoardTaskStatus = (payload, config = {}) =>
  request.post('/dashboard/live-board/tasks/status', payload, config)
// 调度状态 + 在播直播间数（只读库，不触发上游请求），导航角标用它，避免重复拉大屏
export const fetchLiveBoardStatus = (config = {}) =>
  request.get('/dashboard/live-board/status', config)
// 经营分析内嵌素材排行：与直播大屏同口径（直播视频素材 + 直播间画面）
export const fetchLiveMaterialRanking = (params, config = {}) =>
  request.get('/dashboard/live-materials', { params, ...config })
// 直播分析：场次列表（按开播时间倒序，日期按北京日切；分页默认 10）
export const fetchLiveAnalysisSessions = (params, config = {}) =>
  request.get('/live-analysis/sessions', { params, ...config })
// 直播分析：场次详情（场次指标 + 素材消耗估算下钻 + 未归属 + 口径说明）
export const fetchLiveAnalysisSession = (roomId, params, config = {}) =>
  request.get(`/live-analysis/sessions/${encodeURIComponent(roomId)}`, { params, ...config })
// 录屏底座：按场次列录屏元数据（后端 DTO 只回文件名，不含绝对路径）
export const fetchLiveRecordings = (params, config = {}) =>
  request.get('/live-recordings', { params, silent: true, ...config })
// 录屏详情：assets + segments（AI 拆解，按 analysisVersion 隔离）
export const fetchLiveRecording = (recordingId, config = {}) =>
  request.get(`/live-recordings/${recordingId}`, { silent: true, ...config })
// 未匹配录屏人工绑定场次（advertiserId + roomId）；错误由抽屉内联提示，不弹全局 toast
export const matchLiveRecording = (recordingId, payload, config = {}) =>
  request.post(`/live-recordings/${recordingId}/match`, payload, { silent: true, ...config })
// 本地目录 / 插件 ZIP 导入：dryRun 只预检不写库；403 由页面收起入口，不刷错误提示
export const importLiveRecordingPath = (payload, config = {}) =>
  request.post('/live-recordings/import-path', payload, { silent: true, ...config })
// 上传文件入口（仅作补充路径，大文件仍建议走本地目录导入）
export const uploadLiveRecording = (form, config = {}) =>
  request.post('/live-recordings/import', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    silent: true,
    ...config,
  })
// 目标人群画像：scope=room&scopeId=<roomId>，默认取最新版本，没有返回 persona=null
export const fetchPersona = (params, config = {}) =>
  request.get('/personas', { params, silent: true, ...config })
// 商品主图走后端代理：规整相对地址 + 白名单 CDN + 本地缓存，避免商品库/商品视图破图
export const fetchProductCover = (params, config = {}) =>
  request.get('/catalog-library/product-cover', {
    params,
    responseType: 'blob',
    silent: true,
    ...config,
  })
export const fetchMaterialMeta = (params, config = {}) =>
  request.get('/dashboard/materials/meta', { params, ...config })
// 封面走后端代理：白名单 CDN + 本地短时缓存，避免签名 URL 过期裂图
export const fetchMaterialCover = (params, config = {}) =>
  request.get('/dashboard/materials/cover', {
    params,
    responseType: 'blob',
    silent: true,
    ...config,
  })
// 原片：后端按千川素材接口解析直链并落盘缓存，前端按 blob 播放
export const fetchMaterialVideo = (params, config = {}) =>
  request.get('/dashboard/materials/video', {
    params,
    responseType: 'blob',
    silent: true,
    ...config,
  })
// 原片缓存状态（是否已落盘、直链过期时间），列表侧只读查询
export const fetchMaterialVideoMeta = (params, config = {}) =>
  request.get('/dashboard/materials/video/meta', { params, silent: true, ...config })
export const fetchAdvertisers = () => request.get('/advertisers')
// 只刷余额（后端 5 分钟 TTL 节流，不触发报表/整页数据刷新）
export const fetchAdvertiserBalances = () =>
  request.get('/advertisers/balances', { silent: true })
export const fetchPlans = (params) => request.get('/plans', { params })
export const fetchPlanDetail = (planPk) => request.get(`/plans/${planPk}`)
export const fetchSystemMeta = (config = {}) => request.get('/meta/system', config)
// P1-1 接口路径只在封装处维护；统一走 /api/v1，页面不出现硬编码路径
const API_V1 = '/api/v1'
const M0_STATUS_PATH = `${API_V1}/m0/status`
const SYSTEM_CONTRACT_PATH = `${API_V1}/system/contract`
const SYSTEM_HEALTH_PATH = `${API_V1}/health`

// M0 口径状态：readiness{state,label,bindingRate,thresholds,message} + 绑定率/缺口明细
export const fetchM0Status = (config = {}) =>
  request.get(M0_STATUS_PATH, { baseURL: '', silent: true, ...config })
// 乘方报表契约自检：status(ok|error) + dataPeriod + topics；失败按「自检不可用」降级
export const fetchSystemContract = (config = {}) =>
  request.get(SYSTEM_CONTRACT_PATH, { baseURL: '', silent: true, ...config })
// 服务健康检查：只用于口径横幅旁的健康状态，不参与 readiness 推断
export const fetchSystemHealth = (config = {}) =>
  request.get(SYSTEM_HEALTH_PATH, { baseURL: '', silent: true, ...config })
// 商品库 / 素材库：按 DateRangePicker 的 period + 自定义区间聚合
export const fetchMaterialLibrary = (params, config = {}) =>
  request.get('/catalog-library/materials', { params, ...config })
export const fetchProductLibrary = (params, config = {}) =>
  request.get('/catalog-library/products', { params, ...config })
// 导入抖店后台按周导出的 Excel（5 种表按表头自动识别），补商品库/素材库的店铺口径数据
export const importDoudianWorkbook = (file, advertiserId, config = {}) => {
  const form = new FormData()
  form.append('file', file)
  form.append('advertiserId', advertiserId)
  return request.post('/catalog-library/doudian-import', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    ...config,
  })
}
// 素材诊断（经营分析面板专用）：自然周维度，分「推直播 / 推商品」两个板块的结构化结论
export const fetchMaterialDiagnosis = (params, config = {}) =>
  request.get('/catalog-library/diagnosis', { params, ...config })
// 原片拉片结论（按诊断周缓存；含 pending / failed 状态，前端轮询用）
export const fetchDiagnosisInsights = (params, config = {}) =>
  request.get('/catalog-library/diagnosis/insights', { params, ...config })
// 后台批量拉片（对诊断周该板块消耗 TOP 素材跑多模态理解），进度查 fetchDiagnosisInsights
export const analyzeDiagnosisMaterials = (payload, config = {}) =>
  request.post('/catalog-library/diagnosis/analyze-materials', payload, config)
// 周报 / 月报 HTML 导出（blob 下载，带登录态）
export const fetchDiagnosisReport = (params, config = {}) =>
  request.get('/catalog-library/diagnosis/report', {
    params,
    responseType: 'blob',
    silent: true,
    ...config,
  })
// 新建乘方商品推广计划（productIds 一次 1~30，预留批量）
export const createProductPlan = (payload, config = {}) =>
  request.post('/catalog-library/product-plan', payload, config)
// 后台导出基准差额提醒（仅商品库页面内提醒，不推送飞书）
export const fetchBaselineAlerts = (params, config = {}) =>
  request.get('/catalog-library/baseline-alerts', { params, ...config })
export const markBaselineAlertsRead = (payload, config = {}) =>
  request.post('/catalog-library/baseline-alerts/read', payload, config)
export const fetchBaselineFreeze = (params, config = {}) =>
  request.get('/catalog-library/baseline-freeze', { params, ...config })
// 全站统一刷新：账户 + 日期区间 + 数据域，后台任务 + 轮询进度 + 可停止
export const startRefresh = (payload, config = {}) =>
  request.post('/refresh', payload, config)
export const fetchRefresh = (taskId, config = {}) =>
  request.get(`/refresh/${taskId}`, { silent: true, ...config })
export const cancelRefresh = (taskId, config = {}) =>
  request.post(`/refresh/${taskId}/cancel`, null, config)
// 后台整体成交：开放接口只有毛成交，后台剔除异常交易后的值按账户+区间人工录入
export const fetchBackendOverall = (params, config = {}) =>
  request.get('/catalog-library/backend-overall', { params, ...config })
export const saveBackendOverall = (payload, config = {}) =>
  request.put('/catalog-library/backend-overall', payload, config)
export const deleteBackendOverall = (entryId, config = {}) =>
  request.delete(`/catalog-library/backend-overall/${entryId}`, config)
