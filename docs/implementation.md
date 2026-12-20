# 实现说明：真实 / 模拟边界与接真数据改动点

## 1. 一句话结论

本期交付的是**可运行、可联调、可验收交互与权限的完整闭环**：登录鉴权、盯盘、下钻、素材、批量预览/执行/回滚、审计全部真实实现；**外部数据与写接口用模拟实现**，且模拟实现放在可替换的适配层后面，不散落在业务代码里。

## 2. 哪些是真实实现

| 模块 | 状态 | 说明 |
|---|---|---|
| 员工登录 / JWT / 改密 | 真实 | PBKDF2-HMAC-SHA256 哈希，HS256 JWT，Bearer 鉴权 |
| 接口级鉴权 | 真实 | `require_permission(code)` 依赖注入，非管理员越权直接 403 |
| 行级数据范围 | 真实 | `user.data_scope=all/bound` + `user_account_scope`，所有查询经 `get_visible_advertiser_ids` 过滤 |
| 员工管理 | 真实 | 新建（初始密码、首次登录改密标记）、停用、重置密码、改角色/数据范围/绑定账户；不能停用或改自己的角色 |
| 审计 | 真实 | 登录、员工变更、批量预览/执行/回滚、同步均写 `audit_logs`；非管理员只能看自己 |
| 指标存储与幂等 | 真实 | 唯一键 `(advertiser_id, dimension_type, dimension_id, source, metric_scope, promotion_scope, granularity, stat_date, stat_hour)` + 方言 upsert，重复拉取不产生重复行 |
| 多账户聚合 / 趋势（日/小时）/ 下钻 / 素材排行 | 真实 | 全部由数据库查询聚合，不依赖前端假数据；「合计」视图在查询期由 live + product 相加，不落库 |
| 批量校验 / 预览 / 审计 / 保护 / 回滚 | 真实 | 条数上限、单账户每小时配额、同计划冷却、待执行批次互斥、中止、失败自动回滚 |
| 无权限 / 无数据 / 口径不匹配区分 | 真实 | 数据源层归一为 `SourceStatus`（`OK`/`EMPTY`/`ZERO_COST`/`PERMISSION_DENIED`/`ERROR`），账户 `dataState` 三态与告警类型独立 |

> **全域推广三视图口径（写死）**：`promotion_scope=live`（直播全域，`LIVE_PROM_GOODS`）与 `product`（商品全域，`VIDEO_PROM_GOODS`）互斥、可相加。后台「整体消耗」默认只勾「仅直播间」，等于直播全域，**不含商品全域**；因此看板必须有「直播 / 商品 / 合计」三视图，统计卡与趋势图联动切换，否则永远和后台对不上。

## 3. 哪些是模拟

| 模块 | 状态 | 位置 | 说明 |
|---|---|---|---|
| 报表数据 | 模拟 | `app/datasource/mock.py` | 2026-11-05~11-11 消耗为核对值；账户 1721805372122123 直播全域的成交/净成交/退款按核对总量分摊到 7 天，其余账户与商品全域为确定性模拟；可注入 `MOCK_FAIL_RATE` 模拟失败；演示数据截止 2026-11-11（报表 T+1）。计划/素材维度按投放效率系数拆分成交，各单元 ROI 有差异但维度合计仍等于账户口径（否则「按 ROI 筛选素材」在演示数据上恒为空） |
| 账户/计划/素材元数据 | 部分模拟 | `app/seed_data.py` + `init_db._seed_plans_and_creatives` | 5 个账户均为真实 advertiser_id/名称/行业；计划与素材名为种子生成，并标注 `promotion_scope` |
| 计划写操作 | 模拟 | `app/executor/mock.py` | 只改本库 `ad_plans` 并 sleep 0.12s；不调用千川写接口 |
| 千川取数 | 已完成全域接口适配 | `app/datasource/qianchuan.py` | 已实现 `report/uni_promotion/data/get` 调用（含成交/净成交/退款/ROI 全部字段）、429 退避重试、状态归一；计划/素材维度接口待确认（当前返回 `EMPTY` 并说明） |
| 抖店数据 | 本期不做 | — | 仅数据模型与权限预留（见第 6 节） |

前端顶栏会显示「模拟数据源 / 模拟执行器」标签，`GET /api/v1/meta/system` 返回 `mockDataSource`、`mockExecutor`、`roiBasis`、限额参数，可据此在前端做提示条。

## 4. 切换真实数据源要改哪里

### 4.1 取数（只动数据源层）

1. `.env` 设 `DATA_SOURCE=qianchuan`。
2. 在 `backend/app/datasource/qianchuan.py` 补齐：
   - `list_advertisers()`：按授权账户列表返回 `advertiser_id/name`；
   - `fetch_metrics()`：调 `/open_api/v1.0/qianchuan/report/uni_promotion/data/get/`，按 `promotion_scope` 分别请求一次：
     - `live` → `data_topic=OVERALL_ROI_LIVE_AWEME`，消耗字段 `stat_cost`；
     - `product` → `data_topic=OVERALL_ROI_PRODUCT_PROJECT`，**消耗字段是 `stat_cost_for_roi2`**（该主题不返回 `stat_cost`）；
     - `dimensions=[]` 取区间汇总；`filters=[]` 与 `order_by=[{"type":2,"field":消耗字段}]` **均为必填**（不传 `order_by` 报 `40000`）；
     - 时间用 `start_time` / `end_time`（`YYYY-MM-DD HH:MM:SS`），不是 `start_date` / `end_date`。
   - **不要再用 `/report/uni_promotion/get/` 取成交类字段**：该接口对净成交、退款、结算类字段会「静默返回空」（`code=0` 且 `data={}`），极易误判成「当天没数据」。详见 4.1.1。
   - **不要传** `page`/`page_size`/`time_granularity`/`filtering`：传了会返回 `50000`，容易被误判成权限问题；
   - 限流与重试：429/5xx 指数退避，沿用现有 3 次重试；`40000`/`50000` 不重试，直接 `ERROR`；
   - 错误归一：`code=40002` → `PERMISSION_DENIED`，`code=0` + 空 rows → `EMPTY`，`code=0` 但总消耗为 0 → `ZERO_COST`（写 `logger.warning`，便于排查「标准推广已迁移到全域」这类口径不匹配），其余 → `ERROR`；
   - **任何字段缺失一律写 `None`，前端显示「—」并标注不可用，禁止用 0 顶替**（不同账户、不同主题的字段支持度不同）。

#### 4.1.1 字段契约（`uni_promotion/data/get`，直播全域）

返回结构为 `data.rows[].metrics.<字段>.Value`：金额单位为元；比率字段 `unit=10`，即返回 `24.98` 表示 `24.98%`。

| 界面指标 | 千川字段 |
|---|---|
| 整体消耗 | `stat_cost` |
| 综合成本 | `stat_cost_for_overall_roi2` |
| 整体成交金额 | `total_pay_order_gmv_include_coupon_for_roi2` |
| 整体成交订单数 | `total_pay_order_count_for_roi2` |
| 整体支付ROI | `total_prepay_and_pay_order_roi2` |
| 净成交金额 | `total_order_settle_amount_for_roi2_1h` |
| 净成交订单数 | `total_order_settle_count_for_roi2_1h` |
| 净成交ROI | `total_prepay_and_pay_settle_roi2_1h` |
| 综合营销ROI | `total_prepay_and_pay_settle_overall_roi2_1h` |
| 净成交订单成本 | `total_cost_per_pay_order_settle_for_roi2_1h` |
| 综合订单成本 | `total_cost_per_pay_order_settle_for_overall_roi2_1h` |
| 用户实际支付净成交金额 | `total_order_real_settle_amount_for_roi2_1h` |
| 1小时退款订单数 | `total_refund_order_count_for_roi2_1h` |
| 1小时退款金额 | `total_refund_order_gmv_for_roi2_1h_all` |
| 1小时退款率 | `total_refund_order_gmv_for_roi2_1h_rate` |

商品全域口径差异：`data_topic=OVERALL_ROI_PRODUCT_PROJECT`，消耗字段为 `stat_cost_for_roi2`，其余字段名相同但部分字段可能不返回（按缺失处理，不补 0）。
3. 凭证：写入 `credentials` 表（`platform='qianchuan'`），token 只从环境变量或凭证表读取，**不进前端、不硬编码**。
4. 落库口径：`sync_service` 用 `source.platform` 作为指标 `source`，适配器实现类名只写入 `sync_runs.source`，两者不要混用。

`app/datasource/factory.py`、`sync_service.py`、看板查询都不需要改。

### 4.2 写操作（只动执行器）

1. `.env` 设 `EXECUTOR=qianchuan`。
2. 实现 `backend/app/executor/qianchuan.py` 的 `apply()` / `revert()`：调千川计划更新接口（改预算/出价/ROI目标/状态），返回真实结果。
3. 批量预览、审计、限额、冷却、回滚编排都在 `batch_service`，不需要动。

### 4.3 调控任务与账户字段（功能 → 接口 → 可行性）

| 功能 | 接口 | 状态 |
|---|---|---|
| 素材追投（创建） | `POST /open_api/v1.0/qianchuan/uni_promotion/ad/control_task/create/`，`scene=MATERIAL_ADD_BUDGET`，`smart_bid_type` 区分放量 / 控成本，控成本传 `bid`、控ROI传 `roi2_goal` | 已实现（收益方需申请「工具-全域计划调控工具」权限） |
| 调控任务查询 / 启停 | `GET .../control_task/list/`、`POST .../control_task/status/update/` | 开放平台已提供，本期仅用启停做回滚占位 |
| 一键调速 | `POST .../control_task/smart_control/status/update/` | 仅直播全域一键控量计划 |
| 一键控本 | `/qianchuan/roi/goal/update` + 计划更新 | 无原生 scene，按计划批量改 `roi_goal` 近似实现 |
| 搜索抢首屏 | 未检索到开放接口 | **未开放** → 界面置灰 + 跳千川后台 |
| 人群追投 | create 接口只收 `material_ids`，无人群包参数 | **部分开放** → 置灰 + 跳后台 |
| 账户余额 | `GET /open_api/v1.0/qianchuan/account/balance/get/` | 待接真实凭证 |
| 账户日预算 | `GET /open_api/v1.0/qianchuan/account/budget/get/` | 待接；**预算类型「不限」返回 0**，需用 `budget_unlimited` 标记，不能显示 ¥0 |
| 综合ROI目标 | 无账户级接口，取 `GET /qianchuan/uni_promotion/list/` 的计划 `roi2_goal` | 计划级聚合；多计划不一致时不应伪造单一值 |
| 素材标签 | 开放平台无标签接口 | 本地 `creatives.tags`，逗号分隔 |

执行约束：单次素材 1~20 个且仅视频；预算 ≤ 账户日预算；时长 0.5~24 小时、步进 0.5；控成本 0.01~10000 元；控ROI 0.01~100。全部在 `boost_service._validate` 服务端强制校验，前端只做提示。

## 5. 还缺什么才能接真数据

- 千川开放平台应用审核通过，拿到可用的 `APP_ID` / `SECRET` 与正式的 OAuth 回调地址。
- 5 个 advertiser_id **已全部授权成功**（1721805372122123 / 1750433182156815 / 1772821825448963 / 1800998531129353 / 1866351496458307），且均已从标准推广迁移到全域推广。
- 全域推广接口的**成交/净成交/退款字段已确认并对账通过**：`uni_promotion/data/get`，账户 1721805372122123、11-05~11-11 的 10 项基准（消耗、整体成交、整体订单、净成交、净订单、综合ROI、综合订单成本、1小时退款率/金额/订单数）全部一致；**旧接口 `uni_promotion/get` 对这些字段静默返回空，不要再使用**。
- 全域推广下**计划/素材维度**的报表接口与字段待确认（当前适配层返回 `EMPTY` 并提示，不会伪造数据）。
- 写接口的权限范围（是否允许批量改预算/出价/状态）与单账户 QPS 限制。
- 调控任务接口需单独申请「工具-全域计划调控工具」权限；账户余额需「资金与流水查询-账户钱包」，账户日预算需「投放管理-账户日预算」。三者与报表权限不是同一套。
- 账户余额 / 日限额 / ROI 目标在 `DATA_SOURCE=mock` 下为模拟值，界面与「模拟数据源」标签保持一致，**不能被当成真实余额**。
- 生产数据库与部署环境（PostgreSQL、域名、HTTPS、进程守护）。
- 定时拉数调度（当前为启动时灌数 + 手动 `POST /sync/metrics`；接真后建议用 Redis + RQ 定时任务，接口已预留 `sync_recent_days`）。

### 直播场次指标口径（room 维度）

- 场次发现：`GET /open_api/v1.0/qianchuan/today_live/room/get/`（列表，`date_time` 支持历史回溯）+ `room/detail/get`（实际开播/下播时间，用户已核对与千川后台一致）。v3 `report/live_room/analysis/get` 是**巨量引擎 v3.0 接口**（类名 `ReportLiveRoomAnalysisGetV30Api`，路径 `/open_api/v3.0/`），千川应用在鉴权阶段即 40002，已停用；不要因「参数没对齐」重接。
- 场次指标：`GET /open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/`，`room_id` 是**顶层请求参数**；`start_time`=开播、`end_time`=下播（FINISH 用平台 `end_time`，在播用 now）；**不传 `data_period`**（SDK 参数表未声明该接口有该参数），也不再做「带参数失败再重试」。
- B 的 metrics 不再硬编码：先读 `report/uni_promotion/config/get` 的 `metrics[].field/unit`，按消耗/GMV/ROI 语义选字段（`ROOM_METRIC_ROLES` 只表示优先级）；字段不在声明里就不发，单位按声明换算（`0` 无单位 / `1` 千分之一分 / `2` 分 / `3` 元 / `4` 个 / `10` 百分比）。消耗/GMV/ROI 任一未声明时不发 B 请求，也不用 0 补。
- 探针在跨 topic 混选之外，额外打一枪 `OVERALL_ROI_LIVE_AWEME` 单 topic 对照：只发该 topic 声明内的 `stat_cost` / `total_pay_order_gmv_for_roi2` / `total_prepay_and_pay_order_roi2`，顶层 `room_id`、不传 `data_period`，并排打印 `code/request_id`、原始行与单位；声明缺一个就不发。对照只用于定位全 0，不改变 production 选字段。
- B 成功响应也带 `platformCode/platformMessage/request_id`；`step4Rows`、`step5CrossCheck` 单独完整输出，避免诊断 JSON 被截断后误判。
- 新版探针（`探针版本=2026-12-21-b-aweme-control-v1`）已完成 AWEME 单 topic 对照：5 个账户声明命中，36/36 场请求都已发出，原始行只有 gmv/roi=0，`stat_cost` 完全不返回；混选同样 36/36 场 `rows=1` 全 0。**B 在这批账户/窗口不可用**，production 不接 B 字段，也不再扩 B 字段组合；场次指标改由「直播计划小时归因」回填（见下一条），报表失败/为空才回退本地小时快照。
- 运行机 `room/config` 实测返回 `board_traffic_source` / `board_product_list` 别名，不是 SDK 枚举；声明查找已归一为 `ROOM_FLOW_PERFORMANCE` / `ROOM_PRODUCT_LIST`，`room/data` 仍按 SDK 枚举发，不拿平台别名猜请求参数。旧输出因未归一而没有真正发出 `room/data`，下一次复跑再验证 `order_by/filters/dimensions`。
- **旧结论作废（契约 v1.3 §9.5.3）**：「`config/get` 没有 `room_id` 维度 → 场次级不可取 / 该维度不被支持」是跨接口外推，不成立。正确表述是三条：① `report/uni_promotion/data/get` 没有 `room_id` 维度 → 该接口不能拆场次；② 场次级有官方专接口 `dimension_data/room/get`，`room_id` 为顶层必填 → 「不能按 room_id 取数」为假；③ 返回 1 行全 0 推不出「维度不支持」，只能说明本次请求的指标/窗口/分区/该场实际消耗中至少一项不匹配。
- 全 0 按契约 §9.5.4 五步判定，不得跳步：① 核 `config/get` 的 `metrics[].field/unit/exclusion_dims`；② 发一次**不带 `data_period`** 的干净请求；③ 窗口对齐 `room/detail` 实际开播/下播；④ 行数与零值三态（`empty` / `zero_cost` / `error`）；⑤ 同窗口 `data/get` 的 `range_stat_time_hour` 整桶汇总交叉验证。只有 ①②③ 全部成立且仍全 0，才可写「该场在该分区确无乘方消耗」。
- 替代路径（`report/uni_promotion/data/get` + `room_name` / `anchor_show_id` / `stat_time_day`）只在探针里试，拿到非 0 前**不写场次指标**：`room_name` 可能串场、`anchor_show_id` 是账号级、日是账号对照，都不能直接当本场值。**小时维度（`range_stat_time_hour`）单独作为生产回填来源**，见下一节。

#### 直播计划小时归因（2026-12-21 起为场次指标主来源）

- **接口与参数（实测可用组合，不猜）**：`GET /open_api/v1.0/qianchuan/report/uni_promotion/data/get/`
  - `data_topic=OVERALL_ROI_LIVE_AWEME`（直播全域-抖音号，**只含直播计划，不含商品计划**）；
  - `dimensions=["range_stat_time_hour"]`（只要整点桶；该 topic 声明里没有 `ad_id`，取回来就是该小时全部直播计划合计）；
  - `metrics=["stat_cost","total_pay_order_gmv_for_roi2","total_pay_order_count_for_roi2","total_prepay_and_pay_order_roi2"]`
    （与 `AWEME_CONTROL_FIELDS` 同一组已声明字段）；
  - `data_period=settings.report_data_period`（默认 `OVER_ALL_DATA`）；
  - `order_by=[{"type":2,"field":"stat_cost"}]`（必填，且排序字段必须在本主题 metrics 内）；
  - `start_time` / `end_time` 为北京自然日 `00:00:00` / `23:59:59`；跨零点场次按天各请求一次。
  - **不用标准推广 `report/ad/get`**：那是标准推广计划报表，本仓库全域链路只接 `uni_promotion`；
    且 `today_live` 的标准口径字段 `stat_cost` 实测对这批全域账户全 0，标准链路拿不到本场消耗。
- **归因规则（沿用现有口径，不改）**：归因小时 = 开播所在小时 → 下播所在小时闭区间（下播整点归上一小时）；
  跨零点带出次日 0 点桶；同一小时被同账户多场覆盖按直播分钟占比拆分；
  同一小时重复行只计一次（维度里没有 `ad_id`/`material_id`，本身就不会跨计划重复相加）。
  **现状说明**：代码里没有「下播后 5–10 分钟滑翔」这条规则，`session_hour_keys` 只到下播所在小时；
  本次未新增滑翔分钟数，避免改动既有小时桶口径。若确需固定滑翔窗口，请指定分钟数后再统一改。
- **指标**：`cost` / `gmv` / `payOrderCount` 直接取自同小时行（字段缺失 → `null`，不用 0 补）；
  `roi` 用 `gmv ÷ cost` 现算（平台 ROI 是比率，逐小时相加无意义）；净成交/退款族无对应字段 → `null`。
- **DTO 标记**：`metrics.metricsStatus="live_plan_hour"`、`metrics.source/sourceLabel="直播计划小时归因"`、
  `metrics.estimate=false`、`metrics.platformMetricsStatus` 保留 B 的原状态；
  列表行同名字段 `metricsSource/metricsSourceLabel`；详情 `sessionCostSource="live_plan_hour"`、
  `sessionCostIsEstimate=false`，并在 `notes` 写明「是直播计划口径，不是平台场次级原值」。
- **回退**：报表请求失败、0 行、或缺 `stat_cost`、或消耗为 0（`zero_cost`）时，
  退回现有本地小时快照（视频素材 + 直播间画面）估算，保留 `estimate=true` / `estimateSource=hour_bucket_sum`，
  并在 `estimate.planHourReason` 写明为什么没用直播计划小时归因；绝不静默填 0。
- 该归因为**读时计算**（报表行按 60 秒缓存），不新增表/字段，也不改小时桶归因口径。
- `report/today_live/room/config|data` 按 SDK 精确参数：config 只传 `advertiser_id` + `data_topics`（只有 `ROOM_FLOW_PERFORMANCE` / `ROOM_PRODUCT_LIST` 两个枚举）；data 传 `data_topic` / `dimensions`(string[]) / `metrics`(string[]) / `filters`(object[]，空传 `[]`) / `start_time` / `end_time` / `order_by`(object[]，空传 `[]`) / `page_size=100`；**没有 `data_period`，也没有顶层 `room_id`**。`ROOM_PRODUCT_LIST` 的声明里有 `room_id`，但 data/get 传 `room_id` 会被拒，禁止传；排序字段必须在本主题 metrics/dimensions 内。
- 直播大屏的 `order_by` 只按 SDK 对象数组调用；若被 40000/400153 拒绝，唯一降级是空数组 `[]` 并记录失败原因，不再轮流试省略/字符串等形状。
- 探针必须先打印 `report/today_live/room/config/get` 的 `status/code/message/request_id/rateLimited/params/raw`，再决定是否发 `room/data`；config 为空时把原因写进跳过结果，不能静默。config 撞 40100 记录后等待 3 秒重试一次，`room/data` 用 `retries=1` 走共享 limiter 冷却，40100 不当作参数错误。
- 因此场次 DTO 增加 `metricsStatus`：`nonzero`（平台场次级可用）/ `live_plan_hour`（直播计划小时归因回填）/ `zero_cost`（有行但全 0，不当真实 0）/ `no_rows`（无事实行或 0 行）/ `error`（报错或无权限）。`nonzero` 与 `live_plan_hour` 返回数值，其余返回 `null`（前端显示「—」），原始 0 值保留在 `platformRaw` 作为证据。
- 平台场次级（B）不可用时，先按直播计划小时归因回填；报表也失败/为空才用本地小时快照估算并标 `estimate=true` / `estimateSource=hour_bucket_sum`，绝不静默填 0；小时桶归因口径不变。
- 重复拉取保护：若本次 B 返回全 0 而库里已有非 0 值，保留上次非 0 值（`pull_error` 记 `zero_cost`），避免一次抖动把历史数据擦成 0。
- 抖音头像：`today_live` 的 `aweme_avatar` 是带签名、会过期的直链。后端只把 `aweme_avatar[0]`、`aweme_name`、`room_title` 落库（`dim_live_room_session` 与 `advertisers`），页面统一读 `GET /api/v1/live-analysis/aweme-avatar?advertiserId=&awemeId=`：302 跳到最新直链，后端 10 分钟短缓存并回源 today_live 刷新签名。
- 错误原文：`material_board_service._get` 现在把平台 `code` / `message` / `request_id` 一起透出，`SyncRun.message` 与 `session_data_status` 返回 `platformCode` / `platformMessage` / `requestId`，前端红条不再只剩通用文案。

### 场次商品与直播间人群（P0，现有可得范围）

**数据来源（官方文档 2026-12 核对，字段名以应答原文为准）**

| 能力 | 接口 | 关键限制 |
|---|---|---|
| 场次 × 商品 | `GET /open_api/v1.0/qianchuan/today_live/room/product_list/get/` | `room_id`、`fields` 必填、**无 `date_time`** → 只有当日/在播场次；**有 `page/page_size`（SDK 为准，默认 1/20）**，官方页参数表漏列属文档缺口，代码第 1 页起就带 `page/page_size`，读 `page_info` 翻页，绝不截断后当全量 |
| 直播间人群 | `GET /open_api/v1.0/qianchuan/today_live/room/user/get/` | `dimension` 仅 `CITY`/`GENDER`/`AGE`，且**必须是数组**（实测 `dimension=["CITY"]` 被接受，标量被 `40000 error unmarshaling parameter "dimension"` 拒绝）；不传 `fields`（该接口没有这个参数）；`action_event` 仅 `ENTER`/`PAY`，`flow_source` 仅 `ALL`/`PC`；返回人数（`value`），无日期参数 → 只对当日场次 |

**商品字段（原样落 `fact_live_session_product`，唯一键 `advertiser_id + room_id + stat_date + product_id`）**

- 商品：`product_id`（SPU，接口无 SKU 字段）、`title`、`img_url`、`explain_status`（`BEINGEXPLAIN`/`HASEXPLAIN`/`UNEXPLAIN`）、`live_product_explain_cnt`
- 金额与效率：`live_cost_per_product`（消耗）、`luban_live_pay_order_gmv`（营销 GMV）、`live_pay_order_gmv_alias`（**累积/全店 GMV，与营销 GMV 分列，禁止相加**）、`luban_live_pay_order_count`、`live_pay_order_count_alias`、`live_pay_order_roi_per_product`（直接支付 ROI）、`live_product_price`、`live_product_Inventory`、`live_order_refund_amount`
- 7 天结算族：`live_order_settle_amount_7d` / `_count_7d` / `_rate_7d`、`ad_live_order_settle_roi_per_product_7d`、`ad_live_order_settle_cost_per_product_7d`
- 其它：`product_click_pay_ucnt_ratio`、`total_live_pay_order_gpm_ecom`、`live_product_bind_time`（上架时间，原值字符串）
- **单位**：官方只标 `float`，未写单位 → 全部原值落库并标 `unit=unknown`，不做元/分换算，页面按「未知单位」展示。

**人群口径**：`CITY`/`GENDER`/`AGE` × `ENTER`/`PAY`，落 `fact_live_room_audience`（唯一键 `advertiser_id + room_id + stat_date + dimension + action_event + value_label`），每次拉取覆盖为**最新快照**并记 `captured_at`；占比按同一维度同一事件的合计现算（不落库，避免不同快照混算）。

**可用性状态（绝不用 0 补）**：`dim_live_room_session` 增加 `products_status` / `audience_status`，取值 `not_pulled` / `ok` / `empty` / `unavailable` / `error`：
- **直播中快照（2026-12-20 新增）**：`product_list` / `room/user` 只对当日开放，已下播场次实测返回 0 行；因此调度对 `room_status=LIVING` 的当日场次**每 5 分钟**抓一次商品与人群，落现有 `fact_live_session_product` / `fact_live_room_audience`（不新建表），下播后不再请求、保留最后一次快照（`productsStatus=ok`，`note=已下播，保留最后一次直播中快照`）。**注意：2026-12-20 20:55 与 21:10 两次复测，4 个账户各自的 LIVING 场次仍全部 0 行**（第 5 个账户当天无在播；`room/user` 需 `dimension=["CITY"]` 数组形状才被接受，`product_list` 需 `fields` 必填），「仅直播中可采」未证实，快照保留但不能承诺一定有数据。
- 历史场次：商品按用户要求「也试一次并记录是否返回」——首次（`not_pulled`）对历史 `room_id` 调一次 `product_list`，返回商品则按实测入库（`products_note` 记「实测可返回」），不返回则 `unavailable` 并记「已实测一次」，之后不再重复打平台；人群直接 `unavailable`（`room/user` 无日期参数）。两种情况下详情都是 `productsAvailable=false` / `audienceAvailable=false`，不会用 0 补；
- 平台返回 0 行：`empty`，文案明确「平台返回 0 行；该场已结束，商品/人群明细可能仅直播中可采…不计为 0」，不显示成「0 个商品 / 0 人」；调用失败：`error` 并保留 `code` / `message` / `request_id`。

**调用约束**：只有当日（北京）场次才拉；详情页按需补齐（同场次 single-flight + 300 秒 TTL）；调度在每 30 分钟的「今日」相位里补齐当日场次，另对 `LIVING` 场次每 5 分钟抓一次快照；均按账户串行、商品与人群之间 0.2 秒间隔，与直播大屏按账户刷新共用全局并发上限。

**接口字段**：`GET /api/v1/live-analysis/sessions/{room_id}?advertiserId=` 返回 `products[]`（上述字段 + `unavailable`）、`productsStatus`、`productsAvailable`、`productsUnavailable`、`productsMessage`、`productsFetchedAt`、`productUnit`、`productCount`、`audience`（`city`/`gender`/`age` 各含 `label`、`enter`、`pay`、`enterShare`、`payShare`，另有 `totals`、`capturedAt`、`status`）、`audienceAvailable`、`audienceStatus`；列表每行增加 `productCount`、`productsStatus`、`productsAvailable`、`audienceAvailable`、`audienceStatus`（只读库，不额外打接口）。

**四要素口径不变**：绑定率仍按素材ID + 计划ID + 场次ID + SKU版本严格全命中计算；商品覆盖在 `compute_binding_report` 里单列 `productCoverage`（`excludedFromBindingRate=true`，分 `todayCoverageRate` 与窗口 `coverageRate`），历史场次商品维度为 `unavailable`，**不计入绑定率分子分母，也不按 0 计**。


## 6. 抖店（交易侧）预留，本期不实现

已按约束完成 4 件低成本的事，未写任何抖店业务代码：

1. `advertisers.shop_id` 可空；独立映射表 `shop_advertiser_map(shop_id, advertiser_id, is_primary)`，联合主键，一对多（一个店铺可挂多个千川账户）。当前 shop 侧留空占位。
2. 凭证表 `credentials(id, platform, owner_id, app_key_or_app_id, access_token, refresh_token, expires_at, scope_json)`，`platform` 至少含 `qianchuan` / `doudian`；两个平台的域名、签名、授权粒度不同，token 不复用。
3. 所有指标行统一带 `source`（`qianchuan` / `doudian`）与 `metric_scope`（`ad_attributed` 广告归因 / `shop_total` 全店口径）。
4. `user_account_scope(user_id, resource_type, resource_id)` 同时容纳 `advertiser` / `shop` / `live_room`，未把字段写死成广告主。

### ROI 口径（重要，写死为约束）

**本期 ROI 一律按千川报表口径（广告归因），已能算真实值。** 三个口径分工固定如下，禁止互换：

| 字段 | 含义 | 计算/来源 |
|---|---|---|
| `roi` | 综合营销ROI（界面「综合ROI」） | 净成交金额 / 消耗，等于接口 `total_prepay_and_pay_settle_overall_roi2_1h` |
| `pay_roi` | 整体支付ROI | 整体成交金额 / 消耗，等于接口 `total_prepay_and_pay_order_roi2` |
| `refund_rate` | 退款率 | 退款金额 / 整体成交金额 × 100 |

注意：ROI **不能**再用 `revenue / cost` 计算——那算出来是整体支付ROI（130.2），不是综合营销ROI（97.68）。`metric_points.revenue` / `roi` 等字段允许为 `NULL`（接口未返回该字段时），界面显示「— 不可用」并注明原因，**绝不用 0 冒充**；`build_alerts` 仅在 `roi` 非 `NULL` 时产生 `roi_low` 告警。抖店数据日后只做交叉校验，不在同一张卡片上并列展示两个 ROI。代码中所有看板查询固定 `metric_scope='ad_attributed'`，`/meta/system` 返回 `roiBasis=qianchuan_ad_attributed`、`roiAvailable=true` 与提示文案。

## 7. 已知边界

- `ad_plans` / `advertisers` 的金额字段在模型里是 Float（本地 SQLite 足够），指标表为 `NUMERIC(14,2)`；上 PostgreSQL 生产前建议把计划金额统一改为 Numeric。
- 批量后台执行使用 FastAPI `BackgroundTasks` + 独立 DB 会话，适合单机；多实例部署需换成 Redis + RQ（已预留依赖方向）。
- 全域推广报表**没有小时粒度**（`supports_hourly=False`），真实源下前端「按小时」置灰；Mock 演示数据截止 2026-11-11，与后台核对窗口一致。
- 页面默认落到「最新可取数日」而非系统当天（报表 T+1），避免默认当天时统计卡与后台核对窗口对不上。
- 运营/剪辑角色为占位：`live:view`、`live:review`、`script:diagnose` 权限码已定义但无页面。
