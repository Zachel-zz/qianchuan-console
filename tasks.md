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
