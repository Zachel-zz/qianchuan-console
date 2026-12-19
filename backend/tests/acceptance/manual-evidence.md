# P1 验收：自动化 + 手工证据清单

- 契约基线：`backend/tests/fixtures/p1_contract.py`（测试侧拟定，待前后端与数据口径确认）
- 自动化用例：`backend/tests/acceptance/`
- 真实环境脚本：`backend/tests/acceptance/real_env/`（默认全部跳过，需 `QC_REAL_ENV=1`）
- 分支：`feat/p1-test`；本目录只新增用例，不改 `backend/tests/test_p0_*`、不改业务代码、不改 `conftest.py`

## 1. 本次自动化执行结果（实际运行，非推测）

执行命令与结果（2026-12-19，本机沙箱）：

```bash
cd backend && pytest tests -q
# 59 passed, 1 failed, 19 skipped, 1 xfailed（共 80 条）
# 失败：tests/acceptance/test_p1_5_four_state.py::test_p1_5_02_meta_system_exposes_auto_boost_real_execute
#   断言：meta/system 缺少 autoBoostRealExecute（缺陷 P1-5-BUG-01，需后端补字段）
```

说明：`backend/requirements.txt` 锁定的 uvicorn/fastapi 版本在本沙箱镜像中不可得，
本次用兼容版本（fastapi 0.141.1 / SQLAlchemy 2.0.51 / pydantic 2.13.4）执行；
**运行机发布前请用 `pip install -r requirements.txt -r requirements-dev.txt` 重跑一遍**。

跳过项（均为「未实现 / 分支未合入」，不是通过）：

| 用例 | 跳过原因 |
|---|---|
| P1-1-02 / P1-6-03 | `/api/v1/system/readiness` 未实现（口径仍在核对） |
| P1-8-03 | `/api/v1/batch/boost/reject` 未实现 |
| P1-8-05 | `/api/v1/batch/boost/effect-label` 未实现 |
| P1-REAL-03（本地） | `/api/v1/system/contract` 未实现（口径已确认，等端点合入） |
| P1-1-05 / P1-1-06 | 前端分支未合入（`feat/p1-frontend` 未并入本分支，`frontend/src` 无 `data-testid`） |
| P1-2-07 / P1-2-08 | 同上 |
| P1-5-05 / P1-5-06 | 同上 |
| P1-REAL-04 | 同上 |
| P1-REAL-01/02/03（真实环境） | 无千川凭证与运行机网络（7 条） |

前端相关共 7 条 skip，统一原因「前端分支未合入」；前端 P1 已在 `feat/p1-frontend` 完成
（`npm run build` 通过），合入后这 7 条会自动转为真实断言，无需改测试。

已知缺陷（自动化已暴露，1 条）：

- **P1-5-BUG-01** `GET /api/v1/meta/system` 只返回 `boostRealExecute`，未返回
  `autoBoostRealExecute`。前端拿不到该字段时只能回落 `false`，即把「取不到」显示成「关闭」，
  与 P1-5「缺失时必须显示未知」直接冲突。修复方式：`system_meta()` 增加
  `"autoBoostRealExecute": settings.auto_boost_real_execute`。

## 2. 手工证据（需在运行机 / 真实环境执行）

> 状态列如实标注：`未执行` 表示本次未验证，不可当作通过。

### P1-1 四页横幅状态矩阵

| 步骤 | 预期 | 记录点 | 状态 |
|---|---|---|---|
| 1. 断开千川授权（或把账户置 pending）后打开账户汇总页 | 顶部横幅显示「无数据权限」+ 降级文案 + 原因（含 40002） | 截图 + `qc-caliber-banner[data-state]` | 未执行 |
| 2. 清空当天快照后打开直播大屏 | `qc-banner-readiness` 为 `not-ready`/`error`，`data-source` 落在三档内 | 截图 | 未执行 |
| 3. 用无 `dashboard:view` 的账号登录并直接访问概览 | 横幅「无数据权限」，不是「暂无数据」 | 截图 + 接口 403 detail | 未执行 |
| 4. 构造契约失败返回（临时改字段名） | `qc-caliber-banner` 为 `danger`，`qc-banner-contract` 为 `partial/unavailable`，不展示 0 值 | 截图 | 未执行 |

### P1-2 缺数一致性（四场景）

| 场景 | 操作 | 预期 | 状态 |
|---|---|---|---|
| 无快照 | 新账户首日接入后打开大屏 | 指标为「—」，悬浮有原因；不出现 0 | 未执行 |
| 超时 | 把 `LIVE_BOARD_BUILD_TIMEOUT_SECONDS` 调到 0.05 后刷新 | 展示上次快照 + 「本次刷新超时」原因 | 未执行 |
| 权限不足 | 授权过期账户进入概览 | 「无数据权限」+ 原因，汇总里单独计数 | 未执行 |
| 零消耗 | 有权限但当日零消耗账户 | 「有权限但当日无投放」+ zero_cost 提示，不判有数 | 未执行 |

接口级证据（已在自动化中验证）：`/api/v1/dashboard/overview` 的 `dataState`、`reason`；
`/api/v1/dashboard/alerts` 的 `zero_cost` 告警；大屏 `missing` 字典逐键有原因。

### P1-5 四态开关

| 步骤 | 预期 | 状态 |
|---|---|---|
| 1. 默认配置（两个开关均 false）打开自动追投设置 | 显示「关闭」，并说明「真实执行未开启」 | 未执行 |
| 2. 只开 `AUTO_BOOST_REAL_EXECUTE=1` | 仍显示「关闭」（需两个同时开） | 未执行 |
| 3. 两个开关都开 | 显示「开启」+ 会产生实际消耗的提示 | 未执行 |
| 4. 用一个无 `batch:preview` 的账号打开该页 | 显示「无权限」而不是「关闭」 | 未执行 |
| 5. 模拟后端未下发 `autoBoostRealExecute` | `qc-state-auto-boost-real-execute[data-state]` 必须是 `unknown`（当前会显示 `disabled`，即缺陷 P1-5-BUG-01） | 未执行 |

记录点：`qc-switch-states` 容器内四个节点
`qc-state-data-source` / `qc-state-executor` / `qc-state-boost-real-execute` /
`qc-state-auto-boost-real-execute`，看 `data-state` 与 `data-field`。

### P1-6 不得假通过

| 场景 | 操作 | 预期 | 状态 |
|---|---|---|---|
| partial | 刷新时让其中一个账户失败 | 页面显示「部分成功」，不显示「通过」 | 未执行 |
| 翻页截断 | 构造 `total_page > MAX_SESSION_PAGES` 的账户 | 显示「数据可能被截断」，不判通过 | 未执行（**当前无截断标记，见遗留风险 R1**） |
| 接口异常 | 断开千川或注入 40100 | 显示接口异常原因，不判通过 | 未执行 |

接口级证据（已自动化）：`/api/v1/refresh` 对 120 天跨度返回 400（90 天上限）；
`/api/v1/catalog-library/products` 对 181 天返回 400（180 天上限）；刷新汇总 status 优先级 ok < partial < error。

### P1-8 五要素 / 驳回 / 24h 效果标签

| 步骤 | 预期 | 状态 |
|---|---|---|
| 1. 追投预览缺计划 / 缺素材 / 未授权账户 | 400 + 可读中文原因，不建批次 | 已自动化验证（3 条参数化） |
| 2. 驳回建议不填原因码 | 400 并提示缺 reasonCode | 未执行（接口未实现） |
| 3. 采纳后 24h 到期回填效果标签 | 有数据回「有效/无效」，无数据回「观察中/不可判定」+ 原因 | 未执行（接口未实现） |

### 真实环境（A30+B25 / 乘方 / system contract）

在运行机执行（脚本已就绪，本次云端未执行）：

```bash
QC_REAL_ENV=1 \
QC_REAL_BASE_URL=http://127.0.0.1:8000 \
QC_REAL_USERNAME=admin QC_REAL_PASSWORD=*** \
QC_REAL_ADV_A30=<A30 账户ID> QC_REAL_ADV_B25=<B25 账户ID> \
QC_REAL_ADV_PRODUCT=<有商品在投的账户ID> QC_REAL_ADV_NO_PERM=<无权限账户ID> \
QC_REAL_EVIDENCE_DIR=./evidence \
pytest tests/acceptance/real_env -q -s
```

| 用例 | 断言 | 文案证据 |
|---|---|---|
| P1-REAL-01 | A30 / B25 追投预览必须出现阻断项，阻断码在枚举内，文案非空 | `evidence/*.jsonl` 的 `P1-REAL-01` 记录 |
| P1-REAL-02①②③ | 缺 `productIds` 被拒并指到字段；无权限账户被拒且中文可读；放量带 `roi2_goal` 被拒 | `P1-REAL-02-*` 记录 |
| P1-REAL-03 | 四 topic 字段清单齐全；181 天拒绝、180 天放行 | `P1-REAL-03-*` 记录 |

## 3. 遗留风险

1. **R1 翻页截断无上报**：素材报表达到 `MAX_SESSION_PAGES` 后直接丢弃后续页，
   响应里没有 `truncated` 标记（`test_p1_6_05` 以 xfail 记录）。建议后端在 rank/board 返回
   `truncated: true` + 少取页数，前端横幅降级。
2. **R2 契约未全部书面确认**：`system/contract` 口径已由后端确认（见第 4 节）；前端 `data-testid`
   清单已由前端确认（见第 5 节），但 `feat/p1-frontend` 尚未合入本分支；仍待确认：
   `system/readiness` 端点命名与字段级 payload、五要素取值、24h 效果标签实体。
   确认后只改 `p1_contract.py` 即可。
3. **R3 五要素/24h 标签无实体**：当前只做契约守卫与接口探针，无法验证真实回填逻辑。
4. **R4 A30/B25 语义待确认**：派工单未给出这两个标识到账户 ID 的映射，脚本用环境变量注入，
   联调时需数据口径确认哪两个账户属于本轮拦截范围。

## 4. system/contract 已确认口径（后端 2026-12-19）

- 路径：`GET /api/v1/system/contract`
- 四个 topic：`OVERALL_ROI_LIVE_AWEME`、`OVERALL_ROI_PRODUCT_PROJECT`、
  `OVERALL_ROI_LIVE_MATERIAL_VIDEO`、`OVERALL_ROI_PRODUCT_MATERIAL`
- 顶层响应：`status(ok|error)`、`reason`、`dataPeriod`、`advertiserId`、`cached`、`fetchedAt`
- `topics` 为**对象**（主题名为键），每个 topic：
  `{status, reason, code, metrics[], dimensions[], max_day, max_day_by_hour, raw}`
- 在投任务数三态 `activeTaskCountState ∈ {ok, degraded, unavailable}`：
  `degraded → ACTIVE_TASK_COUNT_PARTIAL`（partial/翻页不完整）、
  `unavailable → ACTIVE_TASK_COUNT_UNKNOWN`（完全取不到）、达到 40 个 → `ACTIVE_TASK_LIMIT`。
  取不到任务数不得当成 0 个任务放行。

对应断言：`test_p1_9_04_system_contract_endpoint`（端点合入后自动生效）、
`test_p1_9_06_active_task_blocking_semantics_fixed`（已生效）、
`real_env/test_real_contract_topics.py`（联调时执行）。

## 5. 前端 data-testid 清单（前端 2026-12-19 确认，`feat/p1-frontend`）

| 分组 | testid | 关键属性 / 取值域 | 用例 |
|---|---|---|---|
| 横幅 | `qc-caliber-banner` | `data-state=ok\|warn\|danger\|unknown` | P1-1-05 |
| 横幅 | `qc-banner-readiness` | `data-state=loading\|ready\|partial\|not-ready\|error`、`data-label`、`data-source=m0-status\|binding-report-fallback\|error` | P1-1-05 / P1-1-06 |
| 横幅 | `qc-banner-binding` | `data-state=available\|unavailable`、`data-rate` | P1-1-05 |
| 横幅 | `qc-banner-partition` | `data-period` | P1-1-05 |
| 横幅 | `qc-banner-cost-scope` | `data-state=pending` | P1-1-05 |
| 横幅 | `qc-banner-contract` | `data-state=loading\|ok\|partial\|unavailable`、`data-ok-count`、`data-topic-count` | P1-REAL-04 |
| 横幅 | `qc-banner-details-trigger` / `qc-banner-details` | — | P1-1-05 |
| 横幅 | `qc-banner-gap` / `qc-banner-contract-topic` | `data-code`；`data-topic`、`data-state=ok\|error` | P1-REAL-04 |
| 横幅 | `qc-banner-status-error` | — | P1-1-05 |
| 缺数 | `qc-unavailable` / `qc-unavailable-text` | `data-state=available\|unavailable`、`data-kind`、`data-format`、`data-reason` | P1-2-07 |
| 四态 | `qc-switch-states` | 容器 | P1-5-05 |
| 四态 | `qc-state-data-source` | `data-state=mock\|real\|unknown`、`data-field=DATA_SOURCE` | P1-5-06 |
| 四态 | `qc-state-executor` | `data-state=mock\|real\|unknown`、`data-field=EXECUTOR` | P1-5-06 |
| 四态 | `qc-state-boost-real-execute` | `data-state=enabled\|disabled\|unknown`、`data-field=BOOST_REAL_EXECUTE` | P1-5-06 |
| 四态 | `qc-state-auto-boost-real-execute` | `data-state=enabled\|disabled\|unknown`、`data-field=AUTO_BOOST_REAL_EXECUTE` | P1-5-06 |
| 行内 | `qc-caliber-pending` | `data-scope=material\|product`、`data-state=pending` | P1-2-08 |

降级链（`/m0/status` 空库 500 场景）：`m0-status` → `binding-report-fallback` → 显示
「口径状态不可用」（`data-source=error`）。未确认 readiness 字段级 payload 前，
用例只断言 testid 存在与 `data-state` / `data-source` 取值域，不假设 `health` 等字段。

## 6. PR 描述用验收用例 ID

P1-1-01 ~ P1-1-06；P1-2-01 ~ P1-2-08；P1-5-01 ~ P1-5-06；P1-6-01 ~ P1-6-05；
P1-8-01 ~ P1-8-05；P1-REAL-01 ~ P1-REAL-04（完整描述见 `p1_contract.py:CASE_IDS`）。
