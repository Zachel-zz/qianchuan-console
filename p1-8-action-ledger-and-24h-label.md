# P1-8 动作台账五要素与 24h 效果标签定义（测试判定基准）

- 版本：v1.0（初版）　|　日期：2026-12-19　|　负责人：千川数据口径工程师
- 代码基线：`master de6ca3e`；本轮**只读代码**，未改业务代码、未改 `frontend/`、未 commit/push
- 上游：业务产品设计师 P1-8 判定基准补充要求；《千川产品优化步骤清单_P0-P3_v1.0》P1-8；设计师 v1.3
- 证据标记沿用契约 v1.2：`【码】`仓库代码事实（读代码可复核）　`【文】`仓库内文档/设计稿（非业务确认）　`【官】`官方文档原文　`【推】`推断（写明缺什么）　`【待确认】`无代码/文档依据，需业务或平台确认
- **前置结论（决定本文件性质）**：仓库**没有** `fact_action` 表、**没有**动作台账服务/接口/页面、**没有**效果标签、**没有**驳回原因字段或枚举。因此本文件是**定义草案 + 待确认清单**，不是既成事实，也不能作为「已实现」的测试通过依据。
- 交付时间点：本文件即初版（2026-12-19 交）。待确认项回填版（v1.1）取决于业务确认时间，收到确认后当日可出；本文不阻塞 C-8。

---

## 0. 一页汇总

| 要素 | 代码是否有基线 | 能否给出确定定义 | 本文给出的内容 |
|---|---|---|---|
| 结论 | 否（只有设计稿提到 `fact_conclusion`，无表） | **否** | 候选枚举 + 待确认，不替业务拍板 |
| 动作 | **是**（`BatchJob.action_type` / `ACTION_LABELS` / 调控 `opt_type`） | 部分（仅覆盖批量调控写动作） | 现有枚举 + 与「结论」的区别 |
| 责任人 | 部分（有执行人 `operator_id/operator_name`，无「责任人/指派人」） | **否** | 字段草案 + 必填规则待确认 |
| 期限 | 否（全仓无业务 `due_at/deadline`） | **否** | 时间语义基线（UTC 存储 / 北京自然日）+ 草案 |
| 结果 | **是**（作业 7 态、明细 6 态、前端中文映射） | 是（执行结果部分） | 完整映射表；业务效果不属此要素 |
| 24h 效果标签 | 否（仅两份设计稿有窗口/基线描述） | **否** | 实体/指标/异常值规则草案，全部标待确认 |

**计数**：可直接复核的确定项 **9 条**（见 §1.5、§2.2 中标「已确认」者）；待确认项 **18 条**（§4）。

**一句话总则（建议写进 CI 注释）**：P1-8 的用例只能断言「本仓库代码的行为」；在 §4 的 Q1–Q18 关闭前，效果标签必须显示**「待确认」**，不得输出 `effective/ineffective` 结论。

---

## 1. 五要素定义表

### 1.0 现状核对（先看这个，避免把设计稿当实现）

| 检查项 | 结果 | 证据 |
|---|---|---|
| 是否存在 `fact_action` 表/模型 | **不存在**。`backend/app/models/` 仅 `advertising/catalog/doudian/live/m0/metrics/ops/rbac` 八个模块；`ops.py` 只有 `BatchJob`、`BatchJobItem`、`AuditLog`、`ControlTaskMaterialSnapshot` | 【码】[ops.py](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L20-L134) |
| 是否存在动作台账接口/页面 | **不存在**。`/batch` 路由清单无台账端点；批量页只有 3 个 tab（直播素材·画面追投 / 商品追投 / 自动规则）+ 批次历史表 | 【码】[batch.py](file:///workspace/qianchuan-console-b1qppirl/backend/app/api/v1/batch.py#L1145-L1185)、[BatchView.vue](file:///workspace/qianchuan-console-b1qppirl/frontend/src/views/BatchView.vue#L62-L292) |
| 是否存在效果标签字段/模型 | **不存在**。全仓 `effect_label`/`outcome` 0 命中 | 【码】grep 结果；`fact_action` 仅出现在 3 份设计文档 |
| 是否存在驳回原因枚举 | **不存在**。`reject_reason`/`reason_code` 仅用于自动停投、追投规则命中，不是「驳回结论」 | 【码】`reason_code` 命中见 `auto_stop_service.py`、`auto_boost_service.py`（均为规则原因码） |
| 设计稿里的 `fact_action` 字段 | 动作ID、来源结论ID、动作类型、对象、建议级别、状态、责任人、截止时间、结果 | 【文】[实施方案](file:///workspace/qianchuan-console-b1qppirl/docs/千川盯盘台AI升级_第一批落地实施方案.md#L325) 、[§表设计](file:///workspace/qianchuan-console-b1qppirl/docs/千川盯盘台AI升级_第一批落地实施方案.md#L775) |
| 设计稿里的驳回原因 | 两套且**互相不一致**（见 Q12） | 【文】[实施方案 R3.6](file:///workspace/qianchuan-console-b1qppirl/docs/千川盯盘台AI升级_第一批落地实施方案.md#L335)：数据不对/动作不可行/时机不对/已人工处理；[ai-analyst 7.3](file:///workspace/qianchuan-console-b1qppirl/docs/ai-analyst-design.md#L493)：数据不对/动作太激进/时机不对/其他 |

> 结论：五要素中只有「动作」「结果」有代码枚举可依据；「结论」「责任人」「期限」必须由业务确认，本文只给格式与校验草案。

### 1.1 五要素总表

| 要素 | 业务定义（草案） | 取值枚举 / 格式 / 范围 | 必填规则 | 校验规则 | 来源 | 示例 |
|---|---|---|---|---|---|---|
| **结论** | 该动作为什么被提出：来源判断结论的引用，不重复存全文 | **枚举待确认（Q1）**。候选（无仓库依据，仅供业务挑选，不得直接采用）：放量 / 降本 / 关停 / 改素材 / 改出价 / 其他。必须同时存 `source_conclusion_id`（来源结论ID）或 `evidence_id` | 必填（结论ID + 结论类型） | ① 类型必须在业务确认后的白名单内；② `source_conclusion_id` 为空时必须有 `evidence_id`，二者不可同时为空；③ 结论类型与动作类型不得矛盾（如「关停」+「改预算」需二次确认） | 【待确认】仅设计稿提到 `fact_conclusion`（无表、无接口） | `结论=降本；source_conclusion_id=FC-20261219-0007` |
| **动作** | 要执行/已执行的投放操作，含对象与参数 | **动作类型（有代码基线）**：`budget` 改预算 / `bid` 改出价 / `status` 开关计划 / `roi_goal` 改ROI目标 / `boost` 调控任务；调控任务另有 `opt_type`：`PAUSE`/`ENABLE`/`DISABLE`/`DELETE`。是否还需「改素材」「关停账户」「改投放时长」→ **待确认（Q2）**。**参数结构**：`action_value` 单值字符串，逐对象 `field/old_value/new_value`；真实调控另记 `api_path/params_json/result_id/duration_ms`。**对象**：`advertiser_id` + `plan_id`（素材/画面用 `material_ids` JSON），无 SKU 概念 | 必填：动作类型、执行对象（至少 `advertiser_id`）、参数 | ① 类型白名单；② `value` 与类型匹配（budget 正数、status ∈ `enable/disable`、roi_goal 0.01~100）；③ 对象必须在操作人数据范围内；④ 动作类型必须能映射到执行器支持集 | 【码】[batch_service.py:33-39](file:///workspace/qianchuan-console-b1qppirl/backend/app/services/batch_service.py#L33-L39)、[ops.py:30-31](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L30-L31)、[control_task_edit_service.py:1062-1080](file:///workspace/qianchuan-console-b1qppirl/backend/app/services/control_task_edit_service.py#L1062-L1080) | `动作=改预算；对象=plan 7xx；old=800→new=600` |
| **责任人** | 对「期限」与「结果」负责的人 | **格式草案**：`assignee_user_id`（int，外键 `users.id`）+ `assignee_name` 快照 + `assignee_role_code`（`admin/buyer/operator/editor`）。是否允许只填角色不填人 → **待确认（Q3）** | **待确认（Q3）**；本文建议必填 `assignee_user_id`（否则完整率无法测） | ① 用户必须 `status=active`；② 角色码必须在 `Role.code` 内；③ 责任人数据范围须覆盖动作对象账户（同 `data_scope`）；④ 责任人 ≠ 执行人时，两者都要留痕 | 【码】执行人基线：[ops.py:27-28](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L27-L28)（`operator_id/operator_name`）、[rbac.py:45-58](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/rbac.py#L45-L58)、[permissions.py:44-80](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/permissions.py#L44-L80)；**「责任人」字段本身无代码** | `责任人=李四(buyer, id=12)`；执行人=王五 |
| **期限** | 该动作的完成/验证截止时刻 | `due_at`：**UTC naive datetime 存储**（与 `utcnow()` 一致），展示按北京时间 +8h；**自然日口径**为北京 `00:00:00~23:59:59`（与报表请求一致）。**是否允许为空 → 待确认（Q4）**；到期提醒渠道/提前量 → **待确认（Q5）** | 待确认；本文建议必填（否则「五要素完整率 100%」不可测） | ① `due_at > created_at`；② 上限（如 ≤7 天）无依据 → 待确认；③ 跨时区只存 UTC 不存本地时间；④ 过期后状态置「已超期」，不得静默保留「进行中」 | 【码】时间基线：[clock.py:4-6](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/clock.py#L4-L6)、[qianchuan.py:1893-1894](file:///workspace/qianchuan-console-b1qppirl/backend/app/datasource/qianchuan.py#L1893-L1894)；**业务 `due_at`/提醒全仓无实现** | `due_at=2026-12-20T12:00:00Z`（北京 20:00） |
| **结果** | 动作**执行**的终态与原因（不是业务效果，效果见 §2） | **枚举（有代码基线）**：`pending` 未执行 / `running` 执行中 / `success` 成功 / `partial` 部分成功 / `failed` 失败 / `aborted` 已中止 / `rolled_back` 已回滚；明细另有 `skipped` 跳过、`valid` 可执行、`blocked` 已阻断。附 `message`（≤255）与 `result_id`（平台返回） | 必填（终态 + 原因码/消息） | ① 执行中不得作为最终结果参与完整率统计（需定为「未完成」）；② `partial` 不得记为成功（见 T-06 同源原则）；③ 失败必须有 `message`；④ 结果只能由执行器回写，不允许人工直接改写终态（人工修正需留审计） | 【码】[ops.py:32-33](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L32-L33)、[ops.py:60-62](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L60-L62)、[index.js:29-37](file:///workspace/qianchuan-console-b1qppirl/frontend/src/constants/index.js#L29-L37) | `结果=partial；成功 3 / 失败 1；message=计划 X 预算已低于下限` |

### 1.2 「结论」与「动作」不是同一字段（防混用）

| 维度 | 结论 | 动作 |
|---|---|---|
| 语义 | 判断（为什么） | 操作（做什么） |
| 代码基线 | **无** | 有（5 类动作 + 4 个调控 opt_type） |
| 可否枚举复用 | **不可**把 `ACTION_LABELS` 当结论枚举 | 可直接用 |
| 典型错误 | 把「改预算」写成结论 | 把「降本」当动作类型落执行器 |

> 说明：业务给的候选「放量/降本/关停/改素材/改出价/其他」中，**降本≈改预算、关停≈status=disable、改出价≈bid**，属于「结论 → 动作」的映射关系，不能合并成一个字段。映射表本身**待确认（Q1）**。

### 1.3 「责任人」与审计字段的关系（不可互相替代）

| 字段 | 含义 | 现有实现 | 能否当责任人用 |
|---|---|---|---|
| `BatchJob.operator_id/operator_name` | 提交并执行的人 | 有（`ops.py:27-28`） | **不能**，这是执行人 |
| `AuditLog.user_id/username` | 谁在何时做了什么 | 有（`ops.py:78-87`，只追加） | **不能**，这是留痕不是分工 |
| `assignee_user_id` | 被指派对该动作结果负责 | **无** | 这才是责任人 |
| 飞书 `open_id` + 白名单 | 卡片操作身份 | 有（`feishu_bot_service.py:301-311`） | 只能作外部身份核验 |

规则草案：责任人可空转交（需审计 `action.assignee.transfer`），但**转交记录不可覆盖原值**（与 `AuditLog` 只追加一致）。

### 1.4 「结果」枚举与执行器状态映射（已确认部分）

| 台账结果 | 代码状态 | 前端文案 | 是否算「已完结」 | 证据 |
|---|---|---|---|---|
| 未执行 | `pending` | 排队中 | 否 | 【码】`index.js:30` |
| 执行中 | `running` | 执行中 | 否 | 【码】`index.js:31` |
| 成功 | `success` | 全部成功 | 是 | 【码】`index.js:32` |
| 部分成功 | `partial` | 部分失败 | 是（但不得判「成功」） | 【码】`index.js:33` |
| 失败 | `failed` | 执行失败 | 是 | 【码】`index.js:34` |
| 已中止 | `aborted` | 已中止 | 是 | 【码】`index.js:35` |
| 已回滚 | `rolled_back` | 已回滚 | 是 | 【码】`index.js:36` |
| 跳过 | 明细 `skipped` | 跳过 | 是（对该对象） | 【码】`index.js:43` |
| 阻断 | 预览 `blocked` | 已阻断 | 否（未提交） | 【码】`index.js:42` |

**缺口**：`AuditLog.result` 是自由字符串（默认 `"success"`，[ops.py:85](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L85)），**没有枚举约束**。台账若直接复用它，会出现未登记值 → 见 Q6。

**另有一处代码与注释不一致**（可直接作为测试断言依据）：`ops.py:30` 注释写 `action_type` 只有 `budget|bid|status`，而实现枚举已扩到 5 个（含 `roi_goal`/`boost`）。台账动作类型必须以后者为准，并修注释。

### 1.5 五要素必填量化的测试含义（已确认）

- 完整率 = 五要素均非空且通过校验的台账行 ÷ 台账总行数；**`pending/running` 行算「未完成」，不得计入分子**（否则「完成即完整」会被前移）。该口径属实现约定，需在 Q7 确认后写死在测试里。
- 现状：无表 → 该指标当前**无法计算**，任何「100%」结论都不可采信。

---

## 2. 24h 效果标签

### 2.1 实体与主外键（草案，**表未建**）

| 项 | 定义 | 依据 / 状态 |
|---|---|---|
| 主体 | **建议独立子表** `fact_action_effect`，一动作多行（按对象 × 指标窗） | 【待确认】Q8；不新增表则由台账行内 JSON 存，二者都未实现 |
| 主键 | `id` | 【待确认】 |
| 外键 | `action_id → fact_action.id`（1:N） | 【待确认】 |
| 幂等键（建议） | `(action_id, target_type, target_id, window_start, window_end)` 唯一 | 【待确认】；参照 `metric_points` 唯一键风格 [metrics.py:20-33](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/metrics.py#L20-L33) |
| 对象类型 | `plan` / `material` / `account` —— 与动作对象一致；**不得混入 SKU** | 【码】全链路只有 `product_id`，无 SKU |
| 一动作多效果聚合 | 候选A：按对象逐行展示、动作级不聚合；候选B：动作级 = 全部对象 `effective` 才 `effective`；候选C：任一对象 `ineffective` 即 `ineffective`，其余 `inconclusive` | **【待确认】Q9**，本文不选定 |

建议字段（全部待确认，仅给结构与空值规则）：

| 字段 | 类型 | 空值规则 |
|---|---|---|
| `label` | enum `effective/ineffective/inconclusive/pending_confirm` | 不判即 `pending_confirm`，**不得留空** |
| `window_start/window_end` | datetime（UTC naive） | 必填 |
| `metric_scope` | `cost/revenue/order_count/pay_roi/settle_roi_1h` | 必填 |
| `value_before/value_after/delta` | decimal | 缺数写 `NULL`，**禁止 0** |
| `baseline_kind` | `prev_24h/prev_day/prev_7d_avg` | 待确认后写死 |
| `sample_ok` | bool | 样本不足 `false` → `inconclusive` |
| `confounded` | bool | 同期有其他动作 → `true` |
| `data_state` | `ok/empty/zero_cost/no_permission/pending_confirm` | 与 §2.4 一致 |
| `cost_basis` | `stat_cost_for_overall_roi2/stat_cost_for_roi2` | 必填（C-5 落地前必须记来源） |
| `evaluated_at` | datetime | 必填 |

### 2.2 指标：取哪个字段（硬约束在这里）

| 指标 | 接口字段 | 数据源接口 / topic | 单位 | 24h 窗可用性 | 证据 |
|---|---|---|---|---|---|
| 消耗（综合成本） | `stat_cost_for_overall_roi2` | `report/uni_promotion/data/get`；按视图选 topic | 元 | **可用** | 【码】[metric_fields.py:11-12](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/metric_fields.py#L11-L12)、[qianchuan.py:1886-1895](file:///workspace/qianchuan-console-b1qppirl/backend/app/datasource/qianchuan.py#L1886-L1895) |
| 消耗（纯投放） | `stat_cost_for_roi2` | 同上（兜底路径） | 元 | 可用但**与上者不同外延** | 【码】`product_catalog_service.py:1102-1103`、`material_board_service.py:1467-1468` |
| 整体成交金额（含券） | `total_pay_order_gmv_include_coupon_for_roi2` | 同上 | 元 | **可用** | 【码】`MetricPoint.revenue`（[metrics.py:51](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/metrics.py#L51)） |
| 整体成交订单数 | `total_pay_order_count_for_roi2` | 同上 | 单 | **可用** | 【码】`MetricPoint.order_count` |
| 整体支付ROI | `total_prepay_and_pay_order_roi2` | 同上 | 倍 | **可用**（仅参考，非乘方出价目标） | 【码】`MetricPoint.pay_roi`；契约 D20 |
| 净成交金额 | `total_order_settle_amount_for_roi2_1h` | 同上 | 元 | **只有 1h 口径** | 【码】[metric_fields.py:14-21](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/metric_fields.py#L14-L21) |
| 净成交综合ROI | `total_prepay_and_pay_settle_overall_roi2_{1h\|24h}` | 同上 | 倍 | **24h 后缀未验证开放** | 【码】`_NET_ROI_WINDOWS` 含 `24h` 但默认 `1h`，注释写「24h 接口开放后」；契约 P2-4 待证 |

**由此得出的一条硬结论（可作测试断言）**：

1. **不能用「T+24h 的净成交 ROI」作为主判定指标** —— 净成交字段目前只有 1h 口径；`24h` 后缀是否返回、返回是否有值，**未实测**（Q10）。
2. 24h 窗内**可用**的指标是：消耗、整体成交金额、整体成交订单数、整体支付ROI。
3. `roi` ≠ `pay_roi` ≠ `refund_rate`，三者不得互换（契约 §3.3）；`pay_roi` 必须在标签旁标注「非乘方出价目标，仅参考」。
4. 视图不可混算：动作对象属商品计划 → `OVERALL_ROI_PRODUCT_PROJECT`；属直播间/画面 → `OVERALL_ROI_LIVE_AWEME`；合计视图**不落库**、不得用于单动作效果（契约 §3.1）。

### 2.3 判定口径（草案 + 待确认）

| 判定项 | 候选方案 | 仓库依据 | 状态 |
|---|---|---|---|
| 起点 | ① 执行**完成时刻** `finished_at + 24h`；② 动作所在**自然日 T+1 全天** | P1-8 原文「完成 24h 后」倾向①；`finished_at` 字段存在（[ops.py:42](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L42)）；设计稿「追投结束 + 24h」（[business-analysis-design.md:790](file:///workspace/qianchuan-console-b1qppirl/docs/business-analysis-design.md#L790)） | **待确认 Q11**（①有文档倾向，但 24h 窗跨两个自然日，日粒度报表需两日相加） |
| 观察窗长度 | 24h；退款类 72h | 【文】[ai-analyst-design.md:453](file:///workspace/qianchuan-console-b1qppirl/docs/ai-analyst-design.md#L453)（设计稿，未实现） | **待确认 Q11** |
| 基线 | ① 执行前 24h；② 前一自然日；③ 执行前 7 天日均（剔 3σ，优先上周同星期） | 【文】ai-analyst-design.md:461-462；business-analysis-design.md:790-792 | **待确认 Q12**（三种都在文档里出现过，不替业务选） |
| 提升/下降阈值 | **无任何依据** | 全仓无阈值实现；C-6 同结论（`percentile/P25/quantile` 0 命中） | **待确认 Q13**；不得用行业惯例填 |
| 样本门槛 | 无（如最小消耗/最小订单数） | 同上 | **待确认 Q13** |
| 标签取值 | `effective` / `ineffective` / `inconclusive`（+ 本文新增 `pending_confirm` 表示口径未定） | 【文】business-analysis-design.md:790；ai-analyst-design.md:455 | 标签名有文档依据；`pending_confirm` 为本文件为满足「未确认不下结论」而加，**待确认 Q14** |

> 在 Q11–Q14 关闭前，正确行为是：**计算窗口、记录前后值、展示「待确认（阈值未定）」，不输出 effective/ineffective。**

### 2.4 异常值处理（每种给「标记/排除/待数」，禁止静默当 0）

| 异常 | 现象/判定条件 | 处理规则 | 禁止做法 | 依据 |
|---|---|---|---|---|
| 零消耗 | `code=0`、行非空、消耗合计=0 | 标 `data_state=zero_cost` + `label=pending_confirm` | ❌ 当「效果无效」；❌ 当「今天没投」 | 【码】`qianchuan.py:264-277`；契约 §3.4（`zero_cost` 与真实零消耗字段不可区分） |
| 缺数 | 字段 `None` / 接口未返回该字段 | 标 `data_state=empty`，值写 `NULL`，UI 显示「— 不可用」，标签 `pending_confirm` | ❌ 写 0；❌ 用另一主题的值顶替 | 【码】`docs/implementation.md:51`；契约 §3.7 |
| 无权限 | 平台 `code=40002` | 标 `no_permission`，**排除**该对象，不影响同批其他对象 | ❌ 显示「无数据」；❌ 重试后当空 | 【码】`qianchuan.py:1913-1920`；契约 §3.4 |
| 退款/结算延迟 | 24h 窗内退款未回写；净成交为 1h 口径 | 标 `settlement_pending`，24h 标签 `inconclusive`；是否需 72h 复核 → Q15 | ❌ 用 1h 净成交当 24h 净成交 | 【码】净成交仅 `_1h` 字段；【文】ai-analyst:453（72h 为设计稿） |
| 归因重叠 | 窗口内同账户还有其他动作（批量/自动追投/自动停投/人工后台操作） | 标 `confounded=true` → `inconclusive`；窗口内动作来源需查 `batch_jobs`/`AuditLog`/`live_auto_boost_events`/`live_auto_stop_runs` | ❌ 把大盘波动算成动作效果 | 【文】ai-analyst:463；【码】上述表均存在，可关联（关联规则待确认 Q16） |
| 部分成功 | 作业 `status=partial` | 只对 `status=success` 的对象逐个评估；动作级标签 `inconclusive` | ❌ 用整批汇总值判整批有效 | 【码】`ops.py:33`；T-06 同源原则 |
| 跨天 | 24h 窗跨两个北京自然日 | 按 `stat_date` 两日相加（消耗/成交可加），ROI **不得相加**，需重算或取字段值 | ❌ 只取起始日；❌ 两日 ROI 相加 | 【码】日粒度请求 `00:00:00~23:59:59`；契约 §3.1「消耗可加、ROI 不可加」 |
| 账户切乘方 / `data_period` | 计划有全域→乘方升级记录 | 标 `data_period=unknown`、`label=pending_confirm` | ❌ 用 `ALL_DATA` 合并值下结论 | 【码】全仓未传 `data_period`；契约 C-2 |
| 消耗双字段 | 行内 `cost` 来自 `stat_cost_for_roi2` 兜底 | 必须写 `cost_basis`，UI 标「纯投放消耗（不含佣金）」 | ❌ 与综合成本混算 | 【码】C-5 / D28 |
| ROI 分母未定 | C-3 未关闭 | 只展示字段原值 + 「分母口径待确认」，禁止用 `settle/cost` 自算值做阈值判定 | ❌ 自算 ROI 当接口 ROI | 【码】`dashboard_service.py:231-246` vs `qianchuan.py:1979`；契约 D26 |

### 2.5 与 C 项的关系（未确认时标签必须显示「待确认」）

| C 项 | 未确认会污染什么 | 对效果标签的强制规则 |
|---|---|---|
| C-2 `data_period` | 跨升级计划的消耗/成交/ROI 可能是两阶段合并 | 无法判定分区 → 标签 `pending_confirm`，tooltip 写「数据分区口径待确认」 |
| C-3 ROI 分母 | 自算 ROI 与接口 ROI 可能不等 | 禁止用 ROI 阈值判定；只展示原值 + 来源字段名 |
| C-4 合计视图不对称 | 合计消耗含品牌、ROI 不含品牌 | 单动作效果**不得**用合计视图 |
| C-5 消耗口径 | 同一「消耗」两字段混用 | 必须落 `cost_basis`，否则不给标签 |
| C-6 阈值/样本 | 无阈值即无法判 effective/ineffective | 只能 `inconclusive`/`pending_confirm` |

---

## 3. 测试判定基准（P1-8 用例表）

> 编写约束（沿用 `test-baseline.md` 总原则）：只断言「本仓库代码行为」或「官方文档原文」；需要真实 token/后台截图的用例标 `requires_token` 并 skip，**不得用 mock 数据替代后记为通过**。
> **现状提醒**：§1/§2 的表与字段**均未实现**，因此 T-P18-01~14 中的「数据层」用例当前**必然失败**；应先把它们作为「实现后必须转绿」的验收用例登记，不允许用「接口返回 200」判通过。

| 用例编号 | 覆盖点 | 输入 | 期望 | 失败判定 | 证据要求 |
|---|---|---|---|---|---|
| T-P18-01 | 五要素-结论必填 | 创建台账行，`结论类型` 与 `source_conclusion_id/evidence_id` 全空 | 拒绝创建，错误信息含「结论」；返回 400 而非 500 | 创建成功；或默认填「其他」放行 | 请求-响应 JSON + 单测名 `test_action_requires_conclusion` |
| T-P18-02 | 五要素-动作必填与枚举 | `action_type` 为空 / 传 `"change_material"`（未登记） | 空 → 拒绝；未登记枚举 → 拒绝并回显合法枚举 | 未登记值被写入（说明枚举未收口） | 单测断言枚举集合 = 代码 `ACTION_LABELS` 键集（5 个） |
| T-P18-03 | 五要素-责任人必填 | `assignee_user_id` 为空 / 指向 `status=disabled` 用户 / 角色码不存在 | 三种全部拒绝，分别给不同原因 | 允许空责任人；或允许已禁用用户 | 单测覆盖 3 分支；断言错误码可区分 |
| T-P18-04 | 五要素-期限必填与时区 | ① `due_at` 为空；② `due_at < created_at`；③ 传入北京本地时间串不带时区 | ① 拒绝；② 拒绝；③ 明确按 UTC 解析或拒绝，**不得静默当北京时间** | 允许空期限；或时区被隐式 +8h 后入库 | 单测断言库内值为 UTC naive（对照 `utcnow()`）；响应里带时区说明 |
| T-P18-05 | 五要素-结果必填与终态 | 行仅有 `pending`；或人工直接 PUT `success` | `pending` 不计入完成率；人工改写终态被拒（需走执行器/审计修正） | 把 `pending` 计入「完成」；或人工可随意改终态 | 单测 + `AuditLog` 断言（无对应审计则失败） |
| T-P18-06 | 五要素完整率 | 构造 10 行：6 行五要素齐全、2 行缺期限、1 行 `partial`、1 行 `pending` | 完整率 = 6/10；接口返回分子/分母原始计数，不只返回百分比 | 返回 100%；或把 `pending` 计入分子 | 响应 JSON 含 `complete/total` 两字段；前端展示可复核 |
| T-P18-07 | 驳回必填原因 | 驳回请求不带 `reason_code` / 带 `""` | 拒绝，提示「请选择驳回原因」；台账状态保持「待确认」不变 | 驳回成功且 `reason_code` 为空 | 请求-响应 + DB 断言 |
| T-P18-08 | 驳回原因枚举一致性 | 用 Q12 确认后的一套枚举穷举 | 全部通过；两套文档枚举混用时非法值被拒 | 同时接受两套（说明枚举未统一） | 单测枚举断言 + 文档引用（当前两套文档冲突，用例先 skip 并注明 Q12） |
| T-P18-09 | 24h 标签自动生成 | 某种作 `finished_at = T`，数据覆盖 `T~T+24h` | 生成 1 条效果记录，`window_start=T`、`window_end=T+24h`；`label` 在枚举内 | 未生成；或窗口起止为自然日 00:00~23:59（与 Q11 不符时需按确认结果断言） | DB 行 + 幂等重跑（同键不产生第二行） |
| T-P18-10 | 零消耗不当无效 | 窗口内消耗=0、有成交 | `data_state=zero_cost`、`label=pending_confirm` | 判 `ineffective`；或值写成 0 | 单测构造 `code=0` 空消耗行 + DB 断言 |
| T-P18-11 | 缺数不当 0 | 接口不返回 `settle_amount` | 值 `NULL`，UI 文案含「不可用」，标签 `pending_confirm` | 落库 0；或显示「0 元」 | 单测 + 序列化断言（`None` 不得变 0） |
| T-P18-12 | 部分成功不整体评估 | 作业 4 对象：3 success / 1 failed | 只评估 3 条；动作级标签 `inconclusive`；失败对象标「未执行完」 | 用 4 对象汇总值判整批有效 | DB 断言 + 响应 `evaluatedCount=3` |
| T-P18-13 | 跨天窗口 | 窗口跨两个自然日 | 消耗/成交=两日之和；ROI 取字段值或重算，**断言不等于两日 ROI 相加** | 只取起始日；或 ROI 相加 | 单测用两日构造值，断言精确加和 |
| T-P18-14 | 未确认口径显式标注 | C-2/C-3/C-5 任一未关闭状态下打开标签详情 | 标签显示「待确认」+ 缺口名称，且 `label ≠ effective/ineffective` | 直接给 `effective`；或只写「待确认」不给缺口原因 | **字符串断言**：响应/页面必须含缺口标识（如 `data_period`、`cost_basis`） |
| T-P18-15 | 三视图不混算 | 动作对象=商品计划，但读取合计视图 | 拒绝或仅用 `product` 主题数据；响应带 `promotionScope=product` | 用合计/直播数据算商品动作效果 | 单测断言 topic 映射；跨视图相加即失败 |
| T-P18-16 | 归因重叠降级 | 窗口内同账户存在另一条 `batch_jobs` 成功记录 | `confounded=true`、`label=inconclusive` | 仍判 `effective` | 单测构造两批任务；DB 断言 `confounded` |
| T-P18-17 | 权限边界 | 无 `audit:view` 角色读取台账 / 无 `batch:execute` 角色提交驳回 | 读取 403、驳回 403；前端隐藏按钮不算通过 | 仅前端隐藏、接口可越权调用 | 接口级 403 断言（`requires_token` 标记）+ 路由权限码引用 |
| T-P18-18 | 台账与审计不可互替 | 台账责任人 ≠ 执行人 | 两字段分别落库；`AuditLog` 记执行人，台账记责任人，界面分列 | 用 `operator_name` 充当责任人 | DB 断言两字段不同值 |

---

## 4. 待确认清单（缺什么证据 / 需谁确认）

| 编号 | 待确认内容 | 缺什么证据 | 需谁确认 | 影响用例 |
|---|---|---|---|---|
| Q1 | 「结论」枚举与「结论→动作」映射 | 业务给出枚举全集与映射表；仓库只有候选词，无表无接口 | 业务产品设计师 | 01 |
| Q2 | 「动作」是否需要扩展（改素材 / 关停账户 / 改时长 / 删除计划） | 业务确认；现有代码只有 budget/bid/status/roi_goal/boost + 调控 PAUSE/ENABLE/DISABLE/DELETE | 业务产品 + 后端 | 02 |
| Q3 | 责任人是否必填、能否只填角色、是否需与数据范围联动 | 业务确认 + 权限模型定稿（P1-8 前置项「权限模型确认」本身未完成） | 业务产品 + 后端 | 03 |
| Q4 | 期限是否允许为空、上限多长 | 业务确认；仓库无任何业务期限字段 | 业务产品 | 04 |
| Q5 | 期限到期提醒渠道与提前量（飞书 / 站内 / 无） | 业务确认；提醒链路无实现 | 业务产品 + 运维 | 04 |
| Q6 | 台账「结果」是否复用 `BatchJob.status` 七态、是否新增 `not_executed`/`expired` | 后端设计确认；`AuditLog.result` 为自由字符串需收口 | 后端 | 05/06 |
| Q7 | `pending/running` 是否计入完整率分母 | 业务确认统计口径 | 业务产品 | 06 |
| Q8 | 效果标签用独立子表还是台账行内 JSON | 后端设计确认（任务边界要求「不新增表」，故只能行内 JSON 或另立需求） | 后端 + 业务产品 | 09 |
| Q9 | 一动作多对象时动作级标签如何聚合（A/B/C 三候选） | 业务确认 | 业务产品 | 09/12 |
| Q10 | `*_24h` 净成交字段是否已开放、是否有值 | 带 Access-Token 调 `total_prepay_and_pay_settle_overall_roi2_24h` 与 `total_order_settle_amount_for_roi2_24h`，记录 `code/message/值`（契约 P2-4） | 有 token 的后端 | 14（决定主指标能否用净成交 ROI） |
| Q11 | T+24h 起点（`finished_at+24h` vs 自然日 T+1）、退款类是否 72h | 业务确认；设计稿只写「追投结束+24h」「退款类 72h」 | 业务产品 | 09/13 |
| Q12 | 基线（前 24h / 前一自然日 / 前 7 天日均）与是否剔 3σ | 业务确认；三种都在设计稿出现 | 业务产品 | 09 |
| Q13 | 提升/下降阈值与样本门槛（最小消耗、最小订单数） | 业务给出数值；仓库 0 实现，C-6 同样未定 | 业务产品 + 数据口径 | 14 |
| Q14 | 是否接受新增 `pending_confirm` 作为第五种标签值 | 业务确认（否则「未确认」无处表达） | 业务产品 | 14 |
| Q15 | 退款/结算延迟是否强制 72h 复核后再定标签 | 业务确认 + 退款字段实测（官方 `*_rate` 恒 0 的适用范围 P1-4） | 业务产品 + 数据口径 | 10/11 |
| Q16 | 归因重叠（`confounded`）判定范围与数据源 | 需确认是否只关联 `batch_jobs`，还是含 `live_auto_boost_events`/`live_auto_stop_runs`/后台人工操作 | 后端 + 业务产品 | 16 |
| Q17 | 驳回原因枚举以哪套文档为准 | 两份设计稿不一致（4 条 vs 4 条，2 条不同）；需业务拍板一套并同步另一份 | 业务产品 | 08 |
| Q18 | 台账读/驳回的权限码 | P1-8 前置「权限模型确认」未完成；现有 `audit:view`/`batch:execute` 是否复用未定 | 业务产品 + 后端 | 17 |

---

## 5. 证据索引

### 5.1 代码（可复核，行号为 `master de6ca3e`）

| 用途 | 文件:行 | 说明 |
|---|---|---|
| 无台账模型 | [ops.py:20-134](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L20-L134) | 仅 BatchJob / BatchJobItem / AuditLog / ControlTaskMaterialSnapshot |
| 动作类型枚举 | [batch_service.py:33-39](file:///workspace/qianchuan-console-b1qppirl/backend/app/services/batch_service.py#L33-L39) | `budget/bid/status/roi_goal/boost` |
| 注释与实现不一致 | [ops.py:30](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L30) | 注释只写 3 类 |
| 结果七态 | [ops.py:32-33](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L32-L33)、[ops.py:60-62](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L60-L62) | 作业 / 明细状态 |
| 结果中文映射 | [index.js:29-43](file:///workspace/qianchuan-console-b1qppirl/frontend/src/constants/index.js#L29-L43) | 前端展示枚举 |
| 台账可复用数据 | [batch_service.py:677-715](file:///workspace/qianchuan-console-b1qppirl/backend/app/services/batch_service.py#L677-L715) | `serialize_job` 已含 actionType/operator/status/计数/时间 |
| 责任人基线 | [ops.py:27-28](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L27-L28)、[rbac.py:45-58](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/rbac.py#L45-L58)、[permissions.py:44-80](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/permissions.py#L44-L80) | 执行人 / 用户 / 角色 |
| 审计 | [audit_service.py:10-34](file:///workspace/qianchuan-console-b1qppirl/backend/app/services/audit_service.py#L10-L34)、[ops.py:73-87](file:///workspace/qianchuan-console-b1qppirl/backend/app/models/ops.py#L73-L87) | 只追加；`result` 自由字符串 |
| 时间语义 | [clock.py:4-6](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/clock.py#L4-L6)、[qianchuan.py:1893-1894](file:///workspace/qianchuan-console-b1qppirl/backend/app/datasource/qianchuan.py#L1893-L1894) | UTC naive 存储 / 北京自然日窗口 |
| 24h 净成交未开放 | [metric_fields.py:4-21](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/metric_fields.py#L4-L21) | 默认 `1h`，`24h` 仅占位 |
| 缺数禁 0 | [implementation.md:51](file:///workspace/qianchuan-console-b1qppirl/docs/implementation.md#L51) | `None` → 「— 不可用」 |
| ROI 公式矛盾 | [implementation.md:131](file:///workspace/qianchuan-console-b1qppirl/docs/implementation.md#L131) vs [metric_fields.py:11-12](file:///workspace/qianchuan-console-b1qppirl/backend/app/core/metric_fields.py#L11-L12) | C-3 / D6 未修 |
| 执行器结果结构 | [executor/base.py:12-18](file:///workspace/qianchuan-console-b1qppirl/backend/app/executor/base.py#L12-L18) | `ExecutionResult(success, old, new, message)` |
| 回调确认（非驳回） | [feishu_bot_service.py:353-365](file:///workspace/qianchuan-console-b1qppirl/backend/app/services/feishu_bot_service.py#L353-L365) | 30 秒二次确认，无驳回原因 |

### 5.2 文档（仓库内，均为设计稿/未实现）

| 内容 | 位置 | 性质 |
|---|---|---|
| `fact_action` 九字段 | [实施方案:325](file:///workspace/qianchuan-console-b1qppirl/docs/千川盯盘台AI升级_第一批落地实施方案.md#L325)、[:775](file:///workspace/qianchuan-console-b1qppirl/docs/千川盯盘台AI升级_第一批落地实施方案.md#L775) | 设计稿，无表 |
| 驳回原因（一套） | [实施方案:335](file:///workspace/qianchuan-console-b1qppirl/docs/千川盯盘台AI升级_第一批落地实施方案.md#L335) | 设计稿 |
| 驳回原因（另一套） | [ai-analyst-design.md:493](file:///workspace/qianchuan-console-b1qppirl/docs/ai-analyst-design.md#L493) | 设计稿，与上冲突 |
| 24h 观察窗 / 72h / 基线 / confounded | [ai-analyst-design.md:453-464](file:///workspace/qianchuan-console-b1qppirl/docs/ai-analyst-design.md#L453-L464) | 设计稿 |
| 动作→窗口→基线→标签 | [business-analysis-design.md:788-795](file:///workspace/qianchuan-console-b1qppirl/docs/business-analysis-design.md#L788-L795) | 设计稿，含 `effective/ineffective/inconclusive` |
| P1-8 验收原文 | `千川产品优化步骤清单_P0-P3_v1.0.html` §P1-8（「五要素完整率 100%；驳回必填原因；完成 24h 后自动效果标签」） | 派工依据 |

### 5.3 契约条目（`qianchuan-api-metrics-contract-v1.2.md`）

- §3.1 三视图不可混算（`data_topic` 映射、合计不落库）
- §3.2 字段字典（消耗/成交/净成交/ROI 字段名与单位）
- §3.3 `roi` / `pay_roi` / `refund_rate` 不可互换
- §3.4 三态 `permission_denied` / `empty` / `zero_cost`
- §3.6 `data_period` 分区（C-2）
- §3.7 单位、缺失与时间窗硬规则
- §5 P2-4「24h 净成交字段是否已开放」→ 仍待证（对应本文 Q10）

### 5.4 未实现声明（避免误读）

> 本文 §1、§2 所有**字段名、表名（`fact_action` / `fact_action_effect`）、枚举值**除标注【码】者外，**均为待确认定义草案**。仓库当前没有动作台账与效果标签的任何代码、数据表、接口或页面；用例 T-P18-01~18 在实现落地前应登记为「预期失败」，不得计入 P1-8 通过。
