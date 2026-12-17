# 「本场」跨天整段口径改造

## 目标
「本场」统一改为：**开播所在整点 → 现在（未下播）/ 下播时间**，跨天整段累计，昨日消耗与成交必须计入。
保持不变：日预算使用率、「日消耗即将达上限」预警仍按**自然日**（今日 00:00 → 现在 的账户日消耗 ÷ 直播计划日预算）。

## 现状：按自然日切割的位置（已核实）
| # | 位置 | 现状 |
|---|---|---|
| 1 | `backend/app/services/live_status_service.py` `resolve_session` L433-436 | 在播且跨天时 `window_start = 今日北京 00:00`，`startAt` 被同步裁剪，下游全部只算今天 |
| 2 | `backend/app/services/material_board_service.py` `_hour_start` | 只解析 `"20:00 ~ 21:00"` 钟点，固定按“今天”定日；跨天时昨日桶被当成今天 |
| 3 | `material_board_service.get_material_rank` | `fetch_since` 取自被裁剪的 `startAt`，请求起点=今日 00:00 |
| 4 | `live_board_service._task_materials_approx` L341 | 用无日期的小时解析过滤任务时间窗；昨日桶会被判到窗口外而丢弃 |
| 5 | `live_board_service._control_task_details` L681-683 | 素材行起点硬裁到今日 00:00，跨天任务的昨日素材数据缺失 |
| 6 | `frontend/src/components/batch/LiveSessionStats.vue` L123-130 | 「直播预算使用率」用本场消耗 ÷ 日预算派生，会随本场口径漂移 |
| 7 | `LiveBoardPanel.vue` / `CreativeRankPanel.vue` / `live_board_service` notes | 文案「本场跨天 · 仅统计今日」 |

## 平台事实（已用 11-24 19:00 → 11-25 00:30 实测）
- `uni_promotion/data/get` 的小时桶同时返回 `range_stat_time_hour`（`20:00 ~ 21:00`，无日期）与 `stat_time_hour`（`2026-11-24 20:00`，带日期）。
- 一次区间请求即返回昨日 + 今日全部桶，**零点桶只出现一次**；视频/画面两个 topic 均如此。
- 账户级 `dimensions=[]` 区间汇总与小时桶求和完全一致（实测 984.42 = 22.82+316.38+280.32+174.48+110.61+79.81）。
- 结论：无需拆成两天两次请求；按带日期的 `stat_time_hour` 定日 + 同 (素材, 小时) 去重即可保证零点桶只计一次。

## 改动清单（决策已定）
### 后端
1. `live_status_service.resolve_session`
   - 删除跨天裁剪：`window_start = effective_start`（保留 `crossDay` 标记与 `sessionStartOriginalAt`）。
   - 跨天 note 改为「按开播时间 → 现在整段累计（含昨日）」。
   - 不再因跨天把 `sessionWindowStartAt` 置为今日 00:00。
2. `material_board_service`
   - 新增 `_row_hour(item)`：优先解析 `stat_time_hour`（`ValueStr` 文本，失败用毫秒时间戳 +8h），回退 `range_stat_time_hour`。
   - `_accumulate`、`_session_start`、`get_material_rank` 的 `session_hour_set` 全部改用 `_row_hour`。
   - `_fetch_source_rows` 增加 `_dedupe_rows`：按 (小时桶, 素材 ID, 素材名) 去重，零点桶只计一次。
   - `MAX_SESSION_PAGES` 14 → 20（跨天窗口行数约翻倍，留余量；不多翻页）。
3. `live_board_service`
   - `_task_materials_approx` 改用 `material_board_service._row_hour(raw)`。
   - `_control_task_details` 素材行起点：`base_since = min(今日00:00, 本场起点整点)`，再与最早任务创建整点取 min；非跨天行为不变。
   - `_build_room`：跨天时允许开播时间人工校对（日期键已是真实开播日），`sessionCrossDayNote` 改为「已含昨日」。
   - `notes.sessionScope / notes.crossDay / 素材排行 notes / sessionCrossDayNote` 文案同步。
4. 不改：`dashboard_service` 的 `budgetUsage`、`live_board_service` 的 `dayCost/budgetUsage`、`budgetWarning.js`、快照 5m/1h 增量——保持自然日/滚动窗口口径。
5. 自动追投/停投（`auto_boost_service`、`auto_stop_service`）用 `startAt`，自动获得整场口径，无需单独改。

### 前端
6. `LiveBoardPanel.vue`：跨天徽标「本场跨天 · 仅统计今日」→「本场跨天 · 已含昨日」，tooltip 同步。
7. `CreativeRankPanel.vue`：同上。
8. `LiveSessionStats.vue`：预算使用率改用 `room.dayCost`（今日日消耗）÷ 日预算，标签注明「自然日」；口径文案补「跨天整段」。

## 验证（改后必做）
1. 重启后端（uvicorn 无 --reload）。
2. 跨天样本（当前 3 个在播账户均为 11-24 19:00 左右开播、仍未下播）：
   - `1721805372122123`：改前本场消耗 71.15 / 净成交 7913.00 → 期望 984.42 / 132347.44
   - `1750433182156815`：32.15 / 4048.00 → 556.92 / 54727.00
   - `1800998531129353`：3.83 / 3965.04 → 518.33 / 18383.58
   - 校验 `sessionWindowStart` = 昨日开播整点；小时桶求和 = 区间汇总（零点桶不重复）。
3. 非跨天核对：`_session_totals(今日00:00 → 现在)` 改前/改后数值一致（71.15/32.15/3.83）；代码路径不变量：`startAt ≥ 今日00:00` 时 `window_start == startAt`，与旧逻辑一致。
4. 日预算：`budgetUsage` 仍等于今日日消耗 ÷ 日预算，与改前同值。
5. 批量页本场块、群卡片 `feishu_bot_service` 读同一份 room，抽查一条卡片文本。

## 风险
- 单账户本场请求量随窗口翻倍，行数可能触达分页上限；已提高页数上限，仅在实际 total_page 需要时才多翻。
- 跨天时缓存起点前移到昨日，5 分钟快照预热的今日缓存无法复用（会多一次拉取），只影响跨天账户。

---

# 素材诊断线：自然周化 + 原片拉片 + 周报/月报导出（2026-12-14）

## 目标
经营分析「素材诊断」从「近 7 天」改为**自然周（周一~周日，北京日）**维度；分析内容扩展为：
投放数据环比、自然周内新素材（首次产生消耗）投放数据与占比、内容类型占比（含新素材拆分）、
选题、人群分析（原片拉片）；支持导出周报 / 月报 HTML；原「综合成本趋势」板块删除，素材诊断挪到该位置。

## 口径（锁死，禁止漂移）
1. 自然周 = 周一 ~ 周日（北京日）；默认诊断周 = **上一个完整自然周**（进行中的周可选但不做默认，盘中值环比失真）。
2. 新素材 = 该素材在 fact_material_daily **首次产生消耗的日期**落在诊断周内（即「自然周期内新创建进投放池的素材」）。存量素材首次出现日期早于诊断周。
3. 环比 = 诊断周 vs 上一自然周，同板块同口径求和对比（消耗 / 1h净成交 / ROI / 退款率 / 素材数）。
4. ROI = 1h净成交综合ROI（净成交 ÷ 综合成本，含达人佣金），与素材库完全一致；退款率 = 1h退款 ÷ 整体成交。
5. 成本门槛 ¥30、单板块最多 40 条，与上一版诊断一致。
6. 人群 / 内容类型（真人出镜 / 口播 / 剧情 / 混剪 / 图文）**只来自原片拉片**（多模态 LLM 按画面与话术推断，按素材消耗加权），数据层规则引擎不编造人群；未拉片素材不参与，覆盖率 <100% 时面板显式标注。

## 架构
- `diagnosis_service.py`：`build_range_diagnosis(begin, finish, prev_begin, prev_finish)` 任意区间诊断内核（周报传周、月报传月）；`build_weekly_diagnosis(week_start)` 周包装（含 8 周选项、进行中标注）。
- `llm_video_insight_service.py`：原片拉片管线 ensure_cached（需原片通道）→ ffmpeg 抽帧（每 3s 一帧、短边 544、最多 12 帧）→ OpenAI 兼容 chat/completions（vision）→ 强制 JSON → 落库。模型走 backend/.env 的 `MATERIAL_LLM_*`（默认 glm-5.3-flash，日常批量；GLM 5.4 / Qwen 4 Max 做重点精拉）。
- `diagnosis_video_insight` 表：同 (advertiser, material, week_start) 唯一，按诊断周缓存；status = pending / ok / failed，失败写原因不用半截结果冒充。
- `diagnosis_report_service.py`：自包含 HTML 周报/月报（面板与导出同一份数据，导出不做二次计算）。
- 接口：`GET /catalog-library/diagnosis`（weekStart）、`POST /diagnosis/analyze-materials`（后台线程，独立 DB 会话）、`GET /diagnosis/insights`（轮询）、`GET /diagnosis/report?kind=week|month`。

## 前端
- DashboardView：删「综合成本趋势」+ 趋势粒度控件 + useDashboardData 的 fetchTrend/granularity/supportsHourly；DiagnosisPanel 挪到 SummaryCards 之后（原趋势位）；异常提示、账户列表顺序不变。
- DiagnosisPanel：周选择器（8 周）、环比卡、新素材卡、类型占比三小表（时长/挂车/选题，含新素材列）、人群卡（拉片覆盖度）、AI 拉片 TOP10 按钮（后台执行 + 10s 轮询）、导出周报/月报（blob 下载带登录态）。

## 模型选型建议（2026-12）
- 拉片日常批量（周报全量 TOP10×2 板块）：GLM 5.3 Flash（0.08x，成本可忽略）；
- 重点素材精拉（跑量优质 / 大消耗）：GLM 5.4（0.80x）或 Qwen 4 Max（0.47x），视觉理解显著更强；DeepSeek V4 系无视觉能力不适用拉片；
- 后期网站内嵌主力：智谱 GLM（OpenAI 兼容、国内合规、按量付费、便宜）；长文本对比分析备选 Kimi K3.1 Pro。

## 遗留
- 原片通道仍未打通（40002 无 file/video/ad/get 权限 + 用户自有代理 URL 未提供）——拉片依赖 ensure_cached，原片取不到时结论层为 failed 并写原因，数据层诊断不受影响。
- 千川官方人群画像报表（八大人群）尚未接入；当前人群来自拉片推断，后续可加 `report/crowd` 类接口做数据层人群交叉验证。

## 拉片标签体系 v2（2026-12-14）
- 内容形态 `form`（切细直播切片）：直播切片-纯展示 / 直播切片-纯口播 / 直播切片-展示+口播 / 实拍-纯展示 / 实拍-展示+语音 / 实拍-口播讲解 / 混剪卡点 / 图文轮播；判定依据写 `liveEvidence`；旧 v1 数据无 form 时按 `_FORM_BY_CONTENT_TYPE` 兜底。
- 方法论字段：`dynamics{primary,secondary,subTags}`（五类主导动能）、`entryReason`（推直播六类进房理由，挂车写「不适用」）、`breakPoint`（推商品 7 步购买断点）、`vectors{topic,human}`、`assets{keep,change}`、`nextTest{variable,keep,metric}`。
- 人群卡 7 行：内容形态 / 进房理由（直播）或购买断点（商品）/ 主导动能 / 人群画像 / 年龄段 / 消费层级；全部按素材消耗加权，「不适用」不计。
- 诊断取全量素材：`build_material_library(all_pages=True)`，不再只看首页 200 条（中位数不再偏高）。
- 会话内拉片落库：`backend/data/write_kaijian_v2.py`（幂等 upsert；抖音 aweme→千川 materialId 映射；同一素材双板块按高消耗板块定 section 并合并另一板块字段）。拉片走抖音公开页，被「内容方设置」拦截的记 failed 不重试。
- 流程约定：**先对齐一个店铺（开间KEIGAN旗舰店）再推广到全部店铺**；S5 单条精拉 / S6 好差对比的结论按本 schema 回填。

## 数据接入二期（2026-12-14 收尾）
- **千川素材播放/点击**：`report/uni_promotion/config/get/` 取真实字段名 → `fact_material_daily` 16 列（show/click/ctr/play_cnt/play_2s~10s_rate/avg_watch_sec/play_finish_rate/like/comment/follow + material_advice / material_video_type / material_create_time）。比率是百分数、均播是秒；跨天按播放次数加权；老数据 NULL 显示「—」。5 账户已回填 12-07~12-13，覆盖率 90%+。
- **抖店周表**：`models/doudian.py` 五张表（店铺×类目×载体 / 商品×载体 / 直播间×商品场次 / 挂车短视频 / 非挂车短视频），导入 `import_doudian_workbook`（按表头识别、同账户同周期整段覆盖），接口 `POST /catalog-library/doudian-import`，入口在素材库页面。抖店比率是小数，展示时 ×100。
- **对齐口径**：抖店「短视频ID」= 抖音 aweme_item_id = 千川 `bridge_plan_material.aweme_item_id`；抖店「直播间ID」替换原来占位的 room_01~05。
- **场次桥**：`live_scheduler._session_bridge_loop` 每 30 分钟重建最近 48 小时的 `bridge_material_session` + `dim_session_hour`（纯本地快照，不打千川）。查询侧丢弃「无结束时间且开播 >36 小时」的陈旧场次。
- **原片通道**：千川 `file/video/ad/get` 仍 40002；替代方案 `brandbai-douyin-download` 用登录态 Chrome 把原片下到 `backend/data/video_cache/{账户}/{素材ID}.mp4`，网站与后端抽帧都能用。**后端拉片仍无 ASR**，口播类标签须靠会话内 S5。
- 交接与遗留全量清单见 `docs/平台切换移交清单.md`。
