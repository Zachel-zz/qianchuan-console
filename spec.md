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
