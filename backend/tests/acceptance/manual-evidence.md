# P1 验收：自动化 + 手工证据清单

- 契约基线：`backend/tests/fixtures/p1_contract.py`（2026-12-19 前后端口径已确认；
  P1-8 已按 `action_service` 实际口径登记）
- 自动化用例：`backend/tests/acceptance/`
- 真实环境脚本：`backend/tests/acceptance/real_env/`（默认全部跳过，需 `QC_REAL_ENV=1`）
- 分支：`feat/p1-test`；本目录只新增用例，不改 `backend/tests/test_p0_*`、不改业务代码、不改 `conftest.py`
- 前端：已合入 `feat/p1-frontend` @ `7d037be`（仅为能执行前端 data-testid 断言，非本分支自有改动）

## 1. 本次自动化执行结果（实际运行，非推测）

验证基线：后端 `feat/p1-backend` @ `7c985f8` + 前端 `feat/p1-frontend` @ `7d037be`，
把本分支的 `tests/acceptance/` 与 `tests/fixtures/` 拷到该组合快照后执行：

```bash
cd backend && pytest tests -q
# 169 passed, 1 failed, 7 skipped, 1 xfailed（共 178 条）
# 其中验收用例 62 条：53 passed, 1 failed, 7 skipped, 1 xfailed
# 唯一失败：test_p1_1_banner_matrix.py::test_p1_1_06_readiness_banner_degradation_chain
```

说明：`backend/requirements.txt` 锁定的 uvicorn/fastapi 版本在本沙箱镜像中不可得，
本次用兼容版本（fastapi 0.141.1 / SQLAlchemy 2.0.51 / pydantic 2.13.4）执行；
**运行机发布前请用 `pip install -r requirements.txt -r requirements-dev.txt` 重跑一遍**。

本轮变更：
- 前端 7 条由 skip 转为真实断言：**6 通过，1 失败**（`P1-1-06`，见下方缺陷）。
- 新增 testid `qc-product-plan-error` 与用例 `P1-6-08`（商品面板计划列表 partial/error 阻断渲染）。
- 调整 `assert_testid_contract`：四态开关的 `data-*` 由 `v-for` 渲染在 `DefaultLayout.vue`，
  属性断言改为「testid 字面量文件 + 渲染模板」一起检查（不是放宽，而是按真实渲染方式校验）。

在 `feat/p1-test` 合并后（后端 P1 未合入）直接跑：87 passed / 16 failed / 7 skipped / 1 xfailed，
16 条失败全部属于「后端改动未合入」，不是用例缺陷。

跳过项（只剩真实环境，不是通过）：

| 用例 | 跳过原因 |
|---|---|
| P1-REAL-01/02/03（真实环境） | 无千川凭证与运行机网络（7 条） |

仍需真实账户才能验的口径：**C-8 平台「同一抖音号 40 个在投任务」**。当前代码把 40 当
「本地保守阈值」并显式标注「平台是否按同一抖音号限制 40 个尚未实测」，本地只能验阻断
逻辑（P1-REAL-05），平台真实语义需在运行机用 A30/B25 账户验证。

已知缺陷：

- **P1-1-BUG-03（本轮新增，前端）** `CaliberStatusBanner.vue` 的 `data-source` 只实现了
  `m0-status` / `error` 两级，缺契约里确认过的中间级 `binding-report-fallback`
  （源码注释写明「readiness 只认 /m0/status；不再从 binding-report 反推」）。
  断言位置 `test_p1_1_banner_matrix.py:185-196`。
  需要口径裁决：①前端补 fallback；或 ②确认后端 `/m0/status` 空库已 500 修复、中间级作废，
  由前端/产品正式把 `data-source` 取值域改为两级后，再改 `p1_contract.py`。
  在裁决前不放宽断言。
- **P1-5-BUG-01（已修复）** `meta/system` 已补 `autoBoostRealExecute` 与 `autoBoostNotice`。
- **P1-1-BUG-02（已修复，`7c985f8`）** 空库 `readiness` 补齐 `thresholds`，
  `test_p1_1_02` 转绿。

## 2. 手工证据（需在运行机 / 真实环境执行）

> 状态列如实标注：`未执行` 表示本次未验证，不可当作通过。

### P1-1 四页横幅状态矩阵

| 步骤 | 预期 | 记录点 | 状态 |
|---|---|---|---|
| 1. 断开千川授权（或把账户置 pending）后打开账户汇总页 | 顶部横幅显示「无数据权限」+ 降级文案 + 原因（含 40002） | 截图 + `qc-caliber-banner[data-state]` | 未执行 |
| 2. 清空当天快照后打开直播大屏 | `qc-banner-readiness` 为 `not-ready`/`error`，`data-source` 落在 m0-status → binding-report-fallback → error 三档内 | 截图 | 未执行 |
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
| 5. 模拟后端未下发 `autoBoostRealExecute` | `qc-state-auto-boost-real-execute[data-state]` 必须是 `unknown`（回落到「关闭」即视为失败） | 未执行 |

记录点：`qc-switch-states` 容器内四个节点
`qc-state-data-source` / `qc-state-executor` / `qc-state-boost-real-execute` /
`qc-state-auto-boost-real-execute`，看 `data-state` 与 `data-field`。

### P1-6 不得假通过

| 场景 | 操作 | 预期 | 状态 |
|---|---|---|---|
| partial | 刷新时让其中一个账户失败 | 页面显示「部分成功」，不显示「通过」 | 未执行 |
| 翻页截断 | 构造 `total_page > MAX_SESSION_PAGES` 的账户 | 显示「数据可能被截断」，不判通过 | 未执行（**当前无截断标记，见遗留风险 R1**） |
| 接口异常 | 断开千川或注入 40100 | 显示接口异常原因，不判通过 | 未执行 |
| 商品计划 partial/error | 让 `/product-plans` 返回 `ERROR` 或 `partial=true` | 出现 `qc-product-plan-error`（`data-state=partial\|error`）+ message，计划表格与在投统计为空，`total` 为 0，`data.plans` 不出现在页面上 | 未执行（静态断言已覆盖节点/清空逻辑，渲染效果需人工确认） |

接口级证据（已自动化）：`/api/v1/refresh` 对 120 天跨度返回 400（90 天上限）；
`/api/v1/catalog-library/products` 对 181 天返回 400（180 天上限）；刷新汇总 status 优先级 ok < partial < error；
`/batch/control-tasks` 上游失败降级 200 且 `partial=true + messages`（P1-6-03），
上游自标 `partial=true` 时原样透传（P1-6-06），直播大屏调控任务失败/回退旧快照均标 `partial=true`（P1-6-07）。

### P1-8 五要素 / 驳回 / 24h 效果标签（真实出口 `/api/v1/batch/actions`）

| 步骤 | 预期 | 状态 |
|---|---|---|
| 1. 调控预览缺计划 / 缺素材 / 未授权账户 | 400 + 可读中文原因，不建批次 | 已自动化验证（3 条参数化，`boost/preview`） |
| 2. 台账创建缺任一项五要素（对象/动作/责任人/截止/停止条件） | 400 且点名缺项，不落库 | 已自动化验证（5 条参数化，P1-8-06） |
| 3. 五要素齐全创建台账 | 201 + `ACT-YYYYMMDD-xxxx` + 状态待处理 | 已自动化验证（P1-8-06 反向） |
| 4. 驳回不填原因 / 填非法原因 | 400 + 提示可选原因；合法中文原因归一成原因码 | 已自动化验证（P1-8-03） |
| 5. 已完成但未满 24h 回填效果 | 409 + 最早可回填时间 | 已自动化验证（P1-8-05） |
| 6. 满 24h 回填「有效/无效/无法判断」 | 200 + `effectLabel/effectLabelText/effectAt/effectDueAt/effectNote` | 已自动化验证（P1-8-05） |
| 7. 生产库上真实点击一遍（驳回、完成、24h 后回填） | 与上表一致，审计流水可查 | 未执行（需运行机与真实台账数据） |

口径说明（来自 `action_service`，非测试自拟）：五要素=对象/动作类型/责任人/截止时间/停止条件；
驳回原因码=`data_wrong / action_too_aggressive / action_infeasible / timing_wrong / manual_done`；
效果标签=`effective / ineffective / inconclusive`（「观察中」是状态不是标签）；
完成到可回填固定 24h（退款类 72h 待产品确认，见 R7）；关闭权限暂为「创建人本人 + 管理员」（R8）。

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
2. **R2 契约已确认**：`system/contract`、`m0/status` readiness、四态开关字段、前端 `data-testid`、
   在投任务数三态、P1-8 五要素/驳回原因/效果标签均已按实际实现对齐；未定义项见 R7/R8。
3. **R3 P1-8 两个口径待产品确认**：关闭权限模型（现为「创建人本人 + 管理员」）与
   退款类 72h 观察窗口（现统一 24h）。二者未定义前，测试只按现有实现断言，不假定未来口径。
4. **R4 A30/B25 语义待确认**：派工单未给出这两个标识到账户 ID 的映射，脚本用环境变量注入，
   联调时需数据口径确认哪两个账户属于本轮拦截范围。
5. **R5 空库 readiness 缺 thresholds**：已于 `7c985f8` 修复，`P1-1-02` 转绿。
6. **R6 平台「同一抖音号 40 个」未实测（C-8）**：本地只验阻断逻辑，平台真实语义需真实账户，
   代码注释已声明为「本地保守阈值」。
7. **R7 退款类 72h 未实现**：`EFFECT_DELAY_HOURS` 统一 24h，退款类动作的 72h 窗口待产品确认，
   当前用例只校验 24h 分支，不对 72h 做断言（避免把待定口径写成契约）。
8. **R8 关闭权限模型未定**：`_can_close` 现为「创建人本人或管理员」，代码内有 TODO；
   用例只验证「无 batch:execute 的角色 403」，不假定「责任人本人可关闭」等未定规则。
9. **R9 就绪横幅降级链口径待裁决（P1-1-BUG-03）**：契约三档 vs 前端两档。裁决后只改
   `p1_contract.py` 的 `BANNER_READINESS_SOURCE_ORDER` / `DATA_TESTID_ATTRIBUTES`，或用例随前端补齐。

## 4. 就绪判定与 system/contract 已确认口径（后端 2026-12-19）

### 4.1 就绪判定（没有 `system/readiness` 端点）

- `GET /api/v1/m0/status`（需登录）→ `readiness{state, label, bindingRate, thresholds{alert,stop}, message}`
  - `state ∈ {就绪, 部分待核, 未就绪}`；`thresholds = {alert: 0.95, stop: 0.80}`
  - 空库也必须返回完整结构：`window=null`、`binding.denominator=0` 且
    `allFour=0 / rate=0.0`（不伪造绑定率）
- `GET /api/v1/health`（免登录）→ `{"status": "ok"}`
- 前端降级链：`m0-status` → `binding-report-fallback` → `error`（口径状态不可用）

### 4.2 system/contract

- 路径：`GET /api/v1/system/contract`（需登录 + DB，支持 `force`）
- 四个 topic：`OVERALL_ROI_LIVE_AWEME`、`OVERALL_ROI_PRODUCT_PROJECT`、
  `OVERALL_ROI_LIVE_MATERIAL_VIDEO`、`OVERALL_ROI_PRODUCT_MATERIAL`
- 顶层响应：`status(ok|error)`、`reason`、`dataPeriod`、`advertiserId`、`cached`、`fetchedAt`
- `topics` 为**对象**（主题名为键），每个 topic：
  `{status, reason, code, metrics[], dimensions[], max_day, max_day_by_hour, raw}`
  - 取数失败：`metrics=[]`、`max_day=None`、`raw={}`（不得写死 180 或编造字段）
  - 取数成功：`max_day` 必须等于 `raw.query_limit.max_day`（不得写死）
- 在投任务数三态 `activeTaskCountState ∈ {ok, degraded, unavailable}`（在 `/batch/boost/preview`）：
  `degraded → ACTIVE_TASK_COUNT_PARTIAL`、`unavailable → ACTIVE_TASK_COUNT_UNKNOWN`、
  达到 40 个 → `ACTIVE_TASK_LIMIT`。取不到不得当成 0 个任务放行。

对应断言：`test_p1_9_04_system_contract_endpoint`（真实断言基线已通过）、
`test_p1_9_06_active_task_blocking_semantics_fixed`、`test_p1_real_05_active_task_state_blocks`
（4 个参数化：unavailable / degraded / 满 40 / 正常）、`real_env/test_real_contract_topics.py`（联调时执行）。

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
| 商品面板 | `qc-product-plan-error` | `data-state=partial\|error`，块内透出 message；计划列表与 `total` 清空；`data.plans` 仅诊断不渲染 | P1-6-08 |
| 额外 | `qc-banner-health` | `data-source=health`、`data-state`（前端自加的 `/health` 展示，非 P1 契约项） | 未纳入断言 |

降级链（`/m0/status` 取不到的场景）：契约要求 `m0-status` → `binding-report-fallback` → `error`；
实际前端只实现 `m0-status` / `error` 两级（缺陷 P1-1-BUG-03，待口径裁决）。
readiness 字段级口径已按 `/m0/status` 确认，P1-1-02 已对后端字段做真实断言；
前端 7 条已随 `feat/p1-frontend` 合入转为真实断言（6 通过 / 1 失败）。

## 6. PR 描述用验收用例 ID

P1-1-01 ~ P1-1-06；P1-2-01 ~ P1-2-08；P1-5-01 ~ P1-5-06；P1-6-01 ~ P1-6-07；
P1-8-01 ~ P1-8-06；P1-REAL-01 ~ P1-REAL-05（完整描述见 `p1_contract.py:CASE_IDS`）。
