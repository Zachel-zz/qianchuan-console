# 「本场」跨天整段口径 · 执行任务

- [x] T1 后端 `live_status_service.resolve_session` 去掉跨天自然日裁剪（含 note 文案）
- [x] T2 后端 `material_board_service` 新增 `_row_hour`、接入 3 处、加去重、页数上限 14→20
- [x] T3 后端 `live_board_service`：`_task_materials_approx` 用带日期桶、`_control_task_details` 起点随本场起点前移
- [x] T4 后端 `live_board_service`：跨天校对与 note/notes 文案更新
- [x] T5 前端 `LiveBoardPanel.vue` / `CreativeRankPanel.vue` 跨天文案
- [x] T6 前端 `LiveSessionStats.vue` 预算使用率改自然日（`room.dayCost`）
- [x] T7 重启后端；跨天样本改前/改后对比（消耗、净成交、窗口起点）
- [x] T8 非跨天核对（今日 00:00 窗口重算一致）+ 日预算使用率/预警不变
- [x] T9 前端构建并抽查批量页本场块、群卡片口径

## 验证结果
- 跨天回放（真实场次 11-24 19:00 开播、11-25 01:32 下播）：
  - 1721805372122123：865.44 / 58,903.02 → **1770.05 / 183,764.02**，窗口起点 11-25 00:00 → **11-24 19:00**
  - 1750433182156815：58.45 / 3,248.00 → **581.79 / 51,428.00**
  - 1800998531129353：5.54 / 1,878.48 → **520.04 / 16,297.02**
- 小时桶：跨天 7 个桶、零点桶仅 1 个、去重 0 条、桶和 1770.05 = 区间汇总 1770.05（差 0.00）
- 非跨天：同日窗口新旧定日 0 处不一致；`dayCost` 两口径均为 853.68 / 50.84 / 4.80
- 前端 `npm run build` 通过；批量页本场块无 console error

## 验证命令
- 后端：`cwd=backend`，`& ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000`
- 前端：`cwd=frontend`，`npm run build`
- 接口：`GET /api/v1/dashboard/live-board?advertiser_ids=1721805372122123,1750433182156815,1800998531129353`

# 素材诊断自然周化 · 执行任务（2026-12-14）

- [x] T1 后端 `diagnosis_service` 重构为自然周引擎：week 工具 / 环比 / 新素材（首次产生消耗日）/ 类型占比 / 板块结论
- [x] T2 后端新增 `llm_video_insight_service`（ffmpeg 抽帧 + OpenAI 兼容多模态）+ `diagnosis_video_insight` 表（按周缓存）
- [x] T3 后端新增 `diagnosis_report_service`（自包含 HTML 周报/月报）
- [x] T4 接口 4 个：diagnosis（weekStart）/ analyze-materials（后台线程）/ insights（轮询）/ report
- [x] T5 config + .env 模板：MATERIAL_LLM_*（默认 glm-5.3-flash）
- [x] T6 前端删「综合成本趋势」+ 趋势粒度 + fetchTrend/granularity/supportsHourly；DiagnosisPanel 挪到原趋势位
- [x] T7 DiagnosisPanel 重写：周选择器 / 环比卡 / 新素材卡 / 类型占比 / 人群卡 / AI 拉片 / 导出
- [x] T8 真实库验证：12-07~12-13 周，推商品 68 条（环比消耗 +46.2%、ROI -7.0%、新素材 3 条占 1.7%）、推直播 160 条（新素材 58 条占 28.6%）；周报 24KB / 月报（2026-11）26KB 渲染通过
- [x] T9 后端重启（4 个 diagnosis 接口注册确认）；前端 vite build 通过（24s）

## 验证命令
- 冒烟：`build_weekly_diagnosis` + `render_report(kind=week|month)`（真实库）
- 接口：`GET /api/v1/catalog-library/diagnosis?weekStart=2026-12-07`、`GET .../diagnosis/report?kind=week&weekStart=...`
- 拉片前置：backend/.env 配 `MATERIAL_LLM_API_KEY` + 原片通道可用（素材库「原片」能播放）

# 上周素材内容分析补齐 · 会话内拉片落库（2026-12-14）

- [x] T10 选定每店每板块消耗 TOP2 共 14 条（`backend/data/last_week_picked.json`），用豆包会话模型（Qwen 4 Max）经 extract_video 抽帧+ASR 拉片：9 条成功、5 条被抖音内容方设置拦截（status=failed 如实记录，不重试不编造）
- [x] T11 结论按 `_INSIGHT_SCHEMA` 落 `diagnosis_video_insight`（week_start=2026-12-07，model="Qwen 4 Max（豆包会话拉片）"）：脚本 `backend/data/write_week_insights.py`（幂等 upsert）+ 数据 `backend/data/week_insights_20261207.json`
- [x] T12 验证：推商品人群卡 covered 4/69（消耗覆盖 10.6%）、推直播 8/160（16.4%）；同一素材在商品/直播两计划侧都有消耗时两板块各计一次（口径正确）；纯数据写入无需重启后端
- [x] T23 交接收尾（12-14）：未完成项全量盘点并落文 `docs/平台切换移交清单.md`；16 个自定义 skill 已整体拷贝到 `E:\qianchuan-console\skills\`（13.24MB，robocopy 排除 __pycache__/.git/.venv/node_modules）；`spec.md` 追加「数据接入二期」；原因：本地平台积分耗尽，转新平台继续。
- [ ] T24 推广到其余 4 店 v2 拉片（未开始）：开间服饰 1 ok/3 failed、NANS 4 ok、独束 1/1、Flower 1/6；需按各店中位数阈值逐店跑 S5 并幂等落库。
- [ ] T25 拉片覆盖率补齐（未开始）：开间直播侧尾部约 115 条（<¥300）未拉；18 条被「内容方设置」永久拦截的需走 BrandBAI 下载原片后补拉。
- [ ] T26 后端拉片接 ASR（未开始）：`analyze_material` 只有抽帧无语音转写，导致纯口播/话术类标签只能会话内人工跑，是「一键全店拉片」的硬缺口。
- [ ] T27 其余 4 店 + 历史周抖店表导入（未开始）：目前只有开间 12-07~12-13，入口已就绪（素材库「导入抖店周报」）。
- [x] T28 eCPM = 出价 × CTR × CVR 分解 + 「高点击低转化」快捷筛选（12-14）：素材库加 eCPM / CVR / 转化成本(出价) 列，展开行给合计与分侧拆解（展示/点击/订单/CTR/CVR/出价/eCPM/还原值/差异）；后端 `build_material_library` 新增 `ecpm_filter=highClickLowCvr`（CTR > 当期有展示素材中位数、CVR < 当期有成交素材中位数）与 `ecpmBaseline` 中位数；接口 `/catalog-library/materials` 加 `ecpmFilter`。验证：开间 1721805372122123 周 12-07~12-13 快筛 37 条 / ¥10,197.59（占账户 18.7%，中位 CTR 9.30%、CVR 4.46%）；1772821825448963 14 条 / ¥4,136.56（23.0%，中位 7.04% / 3.15%）；1800998531129353 6 条 / ¥966.71（15.1%）；1750433182156815 与 Flower 0 条（如实为空）。eCPM 原值核对 3 条与 fact_material_daily 直接 SQL 逐位一致（如 7711262506928980006：cost 2946.30 / show 61,857 / click 2,994 / order 113 → eCPM 47.63、CTR 4.84%、CVR 3.77%、出价 26.07）；恒等式还原差异 ≤0.11。后端重启、前端 build 通过。
- [x] T29 拉片断点 vs 千川播放曲线落差对照表（12-14）：诊断面板每个板块加「拉片断点 vs 千川播放曲线（校准拉片准确度）」块 = 汇总行（可对照样本/断点一致率/平均落差/模型断点均 vs 实际掉点均）+ 按内容形态准确度表 + 逐条素材明细表（模型 breakPoint 与锚点秒、千川 2/3/5/10 秒播放率、实际掉点、落差、判定）；未拉片/缺播放数据/断点「不适用」一律显示「—」并计入 counts，样本 <5 条显式标注「样本不足」。口径：①模型断点秒数 = breakPoint 按决策阶梯落到千川锚点（停下 2s、看懂 3s、有关 5s、值得/可信/划算 10s、下单 均播、不后悔 时长；10 秒以后千川无里程碑只能合并，是口径假设）；②实际掉点 = 以 2 秒播放率（已停留人群）为基线，留存跌到基线一半的秒数，2/3/5/10 秒锚点之间线性插值、短素材用完播兜底、锚点取前缀最小值修平非单调噪声（不用绝对 50%：2 秒播放率中位数仅约 3 成，绝对口径下所有素材都落在 1.5~1.8 秒没有区分度）；③一致 = |实际掉点 − 模型断点| ≤ 2 秒。改动：`backend/app/services/llm_video_insight_service.py`（`week_insight_map` / `BREAK_POINT_ANCHORS` / `_retention_points` / `_baseline_rate` / `_half_baseline_sec` / `_model_break_sec` / `build_breakpoint_alignment`，`aggregate_audience` 改为可复用已加载 insights）、`backend/app/services/diagnosis_service.py`（每个板块注入 `breakpointAlignment`，拉片结论按周只查一次）、`frontend/src/components/dashboard/DiagnosisPanel.vue`（新块 + `align/fmtSignedSec/gapClass/bpTagType` + 样式）。验证：真实库 12-07~12-13、5 账户聚合——推商品 可对照 21 条（有消耗 107 / 已拉片 26），一致 3 条 = **14.3%**，平均落差 **3.77 秒**（带符号 −3.75，即模型普遍比数据晚约 3.8 秒），模型断点均 9.43s vs 实际掉点均 5.69s；按形态：实拍-纯展示 10 条 0%/4.06s、实拍-口播讲解 10 条 20%/3.70s、直播切片-纯口播 1 条 100%/1.5s；推直播 可对照 0 条（20 条拉片把 breakPoint 标成「不适用」，引流素材无购买断点，如实标注不拿 0 冒充）。后端服务 `QianchuanConsole` 已重启、前端 `npm run build` 通过（17.1s），Playwright 实测两板块渲染正常、无 console error（截图 `.screenshots/t29-breakpoint-alignment.png`、`t29-breakpoint-alignment-live-block.png`）。
- [ ] T30 两个 Chrome 扩展实测（未开始）：BrandBAI 电商采集大师 v0.11.164、社媒助手 `dbichmdlbjdeplpkhcejgkakobjbjalc`，目标打通「批量链接 → 采集 → 导出/同步飞书」。
- [ ] T31 直播承接两率（未开始）：直播间进入率、进房后停留仍无数据源。
- 遗留（完整版见 `docs/平台切换移交清单.md`）：12-07~12-11 白天无素材级快照导致该段场次归属为「—」（不可回溯）；《挂车内容 AI 分析实战包》只读到 02 篇（其余 6 篇跨租户搜不到）；千川 `file/video/ad/get` 40002、`MATERIAL_VIDEO_PROXY_URL` 为空；BrandBAI 工具为 PolyForm 非商业许可；S6 模式二（竞品对标）需罗盘/蝉妈妈授权；抖店官方 CLI 只覆盖商品、不覆盖罗盘交易指标。

# 拉片标签体系 v2 + 开间精细化拉片 + 方法论集成（2026-12-14）
- [x] T13 v2 `_INSIGHT_SCHEMA`：form/voice/liveEvidence/dynamics/entryReason/breakPoint/vectors/assets/nextTest；提示词加直播切片判定规则；`_form_of()` 旧数据兜底
- [x] T14 `aggregate_audience` 新增 forms/voices/dynamics/entryReasons/breakPoints（消耗加权）；周报 `_audience_html` 改 7 行；前端 `audienceRows(section,key)`；`npm run build` 通过（26s）
- [x] T15 账户纠错：1866351496458307 = Flower says wonderful服饰旗舰店；上周推直播 7 条达标（TOP ¥212.54 ROI 19.4），推商品 0 条
- [x] T16 开间精细化拉片：商品侧 ≥¥150.7 共 27 条、直播侧 ≥¥300 共 25 条；GLM 5.4 会话抽帧+ASR；成功 47 / 拦截 13（含 Flower 6）；落 `diagnosis_video_insight`（model="GLM 5.4（豆包会话拉片）"），脚本 `backend/data/write_kaijian_v2.py`，数据 `kaijian_insights_b1~b13.json`
- [x] T17 诊断改全量素材（`all_pages=True`），修正 aweme 被当作 materialId 写入的 40 行脏数据
- [x] T18 后端重启（PID 53680）、前端 build；函数级验证：开间商品侧 covered 23/54（消耗覆盖 64%）、直播侧 25/140（53%）；Flower 直播侧 1/7（31%）
- [x] T19 `docs/投放与短视频内容归因方法论集成方案.md`：方法论→字段映射、数据缺口、S5/S6 边界与配合流程、开间结论、下一步
- [x] T20 千川素材播放/点击指标接入：官方 `report/uni_promotion/config/get/` 拿到真实字段名（商品侧 `product_show/click_count_for_roi2`、`product_cvr_rate_for_roi2`；直播侧 `live_show_count_for_roi2_v2`、`live_watch_count_for_roi2_v2`、`live_cvr_rate_for_roi2_v2`；播放类两侧同名 `video_play_count_for_roi2_v2` / `video_play_duration_2s|3s|5s|10s_rate_for_roi2` / `video_avg_watch_duration_for_roi2` / `video_play_finish_rate_for_roi2_v2`）；`fact_material_daily` 新增 16 列（show/click/ctr/play/2s~10s/avg/finish/like/comment/follow + 千川标签 material_advice / 视频类型 / 素材创建时间），老行为 NULL；同步脚本带重试，并把「接口 code≠0」改为错误（原逻辑会把部分页当完整数据、整日重建时删掉没拉到的行）；回填 5 账户 12-07~12-13；素材库表加 CTR / 2秒跳出 / 均播 / 完播列 + 展开行分侧播放表；诊断面板加「留存曲线」块（整体 + 按拉片形态分组）与素材行留存列；周报 HTML 同步；修复 `aggregate_audience` 的 `audienceLabels` 未定义 bug。后端重启（PID 41432），前端 build。
- [x] T21 抖店 5 表接入 + 直播时间段修复：新表 `doudian_shop_carrier_weekly / doudian_product_carrier_weekly / doudian_live_room_product / doudian_video_cart_weekly / doudian_video_nocart_weekly`（`models/doudian.py`），导入服务 `doudian_import_service.import_doudian_workbook`（按表头识别 5 种表，同账户同周期整段覆盖），接口 `POST /catalog-library/doudian-import`，素材库页面「导入抖店周报」按钮；开间 12-07~12-13 已导入（商品 3011 行 / 场次 5937 行 / 挂车视频 619 / 非挂车 6788）。商品库行新增 `doudian`（周支付/曝光/点击/加购/CTR/点击成交率/退款 + 分载体），素材库行新增 `doudian`（按 aweme_item_id 对挂车视频：观看/完播/引流直播间/短视频支付，423/1973 对上）。直播时间段不准的两个根因：① `bridge_material_session` 自 12-01 后无人重建（只有手动接口）→ 加 30 分钟定时线程 `_session_bridge_loop`（回看 48h），重建后场次与抖店真实开播时间误差 ≤2 分钟；② 旧数据里有 end 为空的陈旧场次把后续素材都吸进来 → 清理 422 行 + `_session_map` 过滤「无结束且开播 >36h」；场次直播间 ID/名称改用抖店真实场次（roomSource=doudian）。12-07~12-11 白天素材级快照缺失（12-11 晚起才有），这些天的素材无场次归属，显示「—」。
- [x] T22 采集工具评估：`brandbai-douyin-download v0.6.0` 已装独立 venv（`.venv`），dry-run + 实跑通过：对被抖音「内容方限制」拦截的素材 7718369290801938466（aweme 7718366808093441254）成功下载原片 mp4（720×1280，9.2s，带音轨），已放入 `backend/data/video_cache/`；第二条返回 partial_metadata_unavailable。它不产出代理 URL，而是把文件下到本地；需要用户在独立 Chrome 登录一次（资料夹 `C:\Users\600D\.brandbai_login_profile`）。缺口：后端拉片 `analyze_material` 只抽帧无 ASR，口播/展示类标签仍靠会话内 S5（extract_video+analyze_audio）；千川 `file/video/ad/get` 仍 40002 无权限。
- 遗留：直播侧尾部 115 条（<¥300）未拉；四维三率里「直播间进入率」仍无数据（商品点击率/点击成交率已由抖店商品表补上）；《挂车内容 AI 分析实战包》只读到 02 篇（其余 6 篇需用户补链接，跨租户搜不到）；后端拉片无 ASR；其余店铺 12-07 之前的历史播放数据未回填；BrandBAI 两个工具为 PolyForm 非商业许可，商用需授权

## T29 验证记录（12-14，真实库 12-07~12-13 · 5 账户 1721805372122123 / 1772821825448963 / 1800998531129353 / 1750433182156815 / 1866351496458307）
- 对照表条数：推商品 明细 40 行（= 面板上限，其中可对照 21 条、已拉片 26 条、有消耗素材 107 条）；推直播 明细 40 行、可对照 0 条
- 断点一致率：推商品 3/21 = 14.3%；推直播 —（20 条 breakPoint 标「不适用」，无购买断点）
- 平均落差：3.77 秒（带符号 −3.75，模型断点均 9.43s vs 实际掉点均 5.69s，即模型判断系统性偏晚约 3.8 秒）
- 按形态：实拍-纯展示 10 条 0% / 4.06s；实拍-口播讲解 10 条 20% / 3.70s；直播切片-纯口播 1 条 100% / 1.50s（<5 条一律标「样本不足」）
- 掉点判定：阈值 = 2 秒播放率 × 50%（相对基线），2/3/5/10 秒锚点线性插值，锚点取前缀最小值修平非单调噪声，短素材用完播兜底；一致 = |实际 − 模型| ≤ 2 秒
- 服务 `QianchuanConsole` 已重启（`POST /api/v1/admin/restart-service` 202），`GET /catalog-library/diagnosis?weekStart=2026-12-07` 返回 `sections.*.breakpointAlignment`；前端 `npm run build` 17.1s；Playwright 实测两板块正常渲染、无 console error（截图 `.screenshots/t29-breakpoint-alignment.png` / `-live-block.png`），推直播显示「可对照 0 条 + 样本不足」
