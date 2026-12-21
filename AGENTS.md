# AGENTS.md

## qianchuan-console 项目记忆入口

千川盯盘台：面向千川投手的「多账户盯盘 + 批量操作」Web 后台，前端 Vue 3 + Element Plus，后端 FastAPI + SQLAlchemy，整合全域推广报表、素材排行、直播大屏、批量调控、飞书卡片与素材 AI 诊断。

关键目录：

- `backend/app`：FastAPI 服务端主体（REST 接口、JWT/RBAC 与行级数据范围、ORM、Mock/千川双数据源适配、批量执行器、业务服务、建表与种子数据）
- `frontend/src`：Vue 3 单页应用（Vite 将 `/api` 代理到 8000）
- `scripts`：Windows 运行机启动与运维脚本
- `docs`：口径文档与设计文档（`docs/implementation.md` 为核心口径）

最新 master HEAD：`cbdf5d3`（2026-12-21）。

### 必读文档索引

- `docs/implementation.md`：口径主文档
- `docs/video-learning-p0.md`：视频学习层设计
- `docs/clipdirector-source-assessment.md`：ClipDirector 源码评估
- `docs/live-recording-foundation.md`：录屏底座
- `docs/千川乘方与全店托管业务规则.md`：乘方/全店托管业务规则
- `docs/PROJECT_MEMORY.md`：完整项目记忆

### 口径红线（8 条）

1. 报表显式 `data_period`；计划列表显式 `adlab_scene=OVERALL_PROJECT`。
2. 三态/不可用不混用：`permission_denied`/`empty`/`zero_cost`/`error`；字段缺失一律 `null` + 前端「—」，禁止 0 顶替。
3. 乘方净成交是 `*_1h`，不得写 24h；官方退款率字段恒 0，退款率自算；`roi`/`pay_roi`/`refund_rate` 不互换。
4. 合计视图消耗含品牌、ROI 不含品牌，界面必须标注不对称。
5. 场次指标 `metricsStatus=live_plan_hour` 是「直播计划口径」，不是平台场次级原值，界面必须标注；回退本地快照时 `estimate=true`。
6. 不设滑翔，按下播所在整点截断。
7. B（`dimension_data/room`）不可用，不要回接。
8. ClipDirector 源码无 LICENSE，不得复制进仓库；clean-room 或取得书面许可后再移植。

### 验证与重启

- 后端：`cd backend && pytest -q`（当前 329 passed）
- 前端：`cd frontend && npm run build`
- Windows 服务：服务名 `QianchuanConsole`，用 `backend/scripts/restart_service.ps1` 重启（新增接口/字段必须重启才生效）
- 可选：跑 `探测直播场次.bat --advertiser-id 1721805372122123`

### 外部 Agent 约束

- 仓库是 depth-1 浅快照：`git fetch` 后不要假设有共同祖先，合并前先 `git diff origin/master HEAD` 确认差异，优先「对齐 master 再叠加改动」。
- 不要用 `--allow-unrelated-histories` 硬合并。
- 提交信息用规范中文（`docs(...)`/`feat(...)`/`fix(...)`）。
- 工作区可能自动提交成 `feat: update workspace`，遇到先核对 `git diff origin/master HEAD` 再决定处理方式。

完整项目记忆见 `docs/PROJECT_MEMORY.md`。
