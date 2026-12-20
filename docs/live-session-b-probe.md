# 直播场次指标（B）探针步骤与判断表

> 目的：用运行机真实返回回答三个问题，**不猜字段**：
> ① `report/uni_promotion/config/get` 声明了哪些消耗/GMV/ROI 字段与单位；
> ② B 按 SDK（顶层 `room_id`、不传 `data_period`、metrics 取声明）能否拿到非 0；
> ③ `report/today_live/room/config|data` 按 SDK 精确参数能否拿到今日场次指标。
>
> 全部只读：探针不改库、不建表、不触发同步、不改配置。

## 0. 结论先行（2026-12-20 运行机实测）

1. **旧结论已作废（契约 v1.3 §9.5.3）**：「五个 topic 没有 `room_id` 维度 → 不能按 room_id 取数 /
   该维度不被支持」是跨接口外推。正确表述：① `report/uni_promotion/data/get` 没有 `room_id` 维度
   → 该接口不能拆场次；② 场次级有官方专接口 `dimension_data/room/get`，`room_id` 为**顶层必填**
   → 「不能按 room_id」为假；③ 返回 1 行全 0 推不出「维度不支持」。
   B 已收口为：顶层 `room_id`、**不传 `data_period`**、metrics 取 `config/get` 声明并换算单位；
   全 0 按 §9.5.4 五步记录原因，不写「维度不支持」。12-19 场次 `7720982503498435362`
   本地估算 2664.59 元，仍需按五步第 5 步小时桶交叉验证，不能与本机估算互证。
2. 人群 `dimension=["CITY"]` 被接受（标量被 40000 拒）；已下播场次返回 0 行。
3. 商品 `fields` 必填；已下播场次 0 行。**2026-12-20 20:55 与 21:10 两次复测，4 个账户各自的
   LIVING 场次商品/人群仍全部 0 行**（第 5 个账户当天无在播），因此「仅直播中可采」
   尚未证实；5 分钟快照保留，但不能再把它当必然能取到数据。
4. 直播大屏 `order_by`：省略报 `required`、字符串数组报 `Field must be set to object`、
   对象数组（`type=2` + 声明指标）报 `40000 参数错误`（原文没有说明限制）；
   已补 `type=1` 与不带 `type` 两种对象形状继续排查。排序字段必须在本主题 metrics/dimensions 内。
5. B 的 `room_name` 等替代策略在 2026-12-20 20:55 因脚本 `NameError` 未发出；
   21:10 复跑已发出，但四策略同时被 `40000 order_by: parameter "order_by" is required, but missing`
   拒绝——是探针漏传 `order_by`，**不是策略本身无效，也不是全 0**。已补
   `order_by=[{"type":2,"field":本策略首个指标}]`，需再跑一次才能判定。

## 1. 运行步骤（Windows 运行机）

1. 确认后端已更新到最新 `master`，`backend/.env` 有可用的 `QC_ACCESS_TOKEN`（或已完成授权写入 `credentials`）。
2. 在仓库根目录执行（输出直接复制回传）：

   ```bat
   探测直播场次.bat --advertiser-id 1772821825448963 > probe-1772821825448963.log 2>&1
   ```

   想一次跑全部账户就去掉 `--advertiser-id`；只想跑场次/权限、不跑 B 就加 `--no-b`。
3. 日志里重点找这几段（脚本标题固定，可直接搜索）：
   - `--- B 指标声明（report/uni_promotion/config/get） advertiser_id=... ---`
     （看 topics / 选中字段 / 单位换算 / 声明未命中；这是 B metrics 的唯一来源）
   - `--- B dimension_data/room  room_id=... ---`
     （看请求参数里是否有顶层 `room_id`、**没有** `data_period`、metrics 是否与声明一致；
     全 0 时看 `§9.5.4 五步归因` 的 step1~step5）
   - `--- report/today_live/room/config/get ... ---` 与紧跟的
     `--- report/today_live/room/data/get ... ---`（看 SDK 必填四件套与 order_by 形状）
   - `--- 场次画像参数探针 room_id=... ---`
     （`room/user` 只看 `dimension_json_array`；标量那条只是降级留证；`product_list` 只看
     `sdk_fields_page`；`room/data` 看 `sdk_object` / `empty_array`）
4. 回传时保留 **code / message / 字段名 / 行数 / 数值**，不要只发结论。

## 2. 判断表（按输出特征判，不看文档猜测）

| # | 输出特征（原文） | 结论 | 下一步 |
|---|---|---|---|
| 1 | `config/get` 对应 topic `code=0`，`metrics` 里**有**消耗/GMV/ROI 语义字段并带 `unit` | 字段声明可用；B 会只发这些字段并按 `unit` 换算 | 看 B 段请求参数与 `units`；声明原文留档 |
| 2 | `config/get` 的 `metrics` 里**没有**消耗/GMV/ROI 任一字段 | 按「声明里没有就不发」，B 不发请求、不写 0 | 把声明原文回传；**不猜字段**，也不写「维度不支持」 |
| 3 | B 请求参数里出现 `data_period` | 不符合 SDK（该接口未声明此参数） | 删掉该参数；本仓库 B 已固定不传 |
| 4 | `rows=0`（`code=0`） | `empty`：平台返回 0 行，不是 0 消耗 | 看 `diagnosis.step4Rows`，保持「—」 |
| 5 | `rows≥1` 但消耗/GMV/订单全 0 | `zero_cost`：按 §9.5.4 五步记录原因 | 看 `diagnosis.step1~step5`；补第 5 步小时桶交叉验证，**不写「维度不支持」「当天没投放」** |
| 6 | 第 5 步小时桶汇总非 0、单场仍 0 | 差异需能被小时边界解释 | 对比窗口：`start_time`/`end_time` 用 today_live detail 的实际开播/关播；窗口不一致先修窗口 |
| 7 | `today_live/room/config/get` `code=0`，`ROOM_FLOW_PERFORMANCE` 声明里有消耗/GMV/ROI；`data/get` `code=0` 且有行 | 今日大屏指标可用 | 按声明字段接入今日指标，仍只在非 0 时展示 |
| 8 | `today_live/room/data/get` 返回 `40000`，message 指向 `order_by` | SDK 对象数组形状未被接受 | 看日志 `orderByShape`：唯一降级是 `empty_array`；仍失败就按原文回传，不再试字符串/省略 |

## 3. 今日场次商品 / 人群（12-20 是否真的取到）

详情接口 `GET /api/v1/live-analysis/sessions/{room_id}?statDate=2026-12-20` 看两个字段：

| 字段 | 取值 | 含义 |
|---|---|---|
| `productsStatus` | `ok` | 今日场次已拉到商品 |
| | `empty` | 接口 `code=0` 但返回 0 条（不是没拉） |
| | `error` | 平台报错，看 `productsError` 里的 code/request_id |
| | `unavailable` | 历史场次（`product_list` 无 `date_time`），或未配置 token |
| | `not_pulled` | 定时任务还没跑到该场 |
| `audienceStatus` | `ok` / `empty` / `error` / `unavailable` / `not_pulled` | 同上，`room/user` 只有当日场次可拉 |

排查顺序：
1. `productsStatus=not_pulled` → 等下一轮 5 分钟直播中快照（仅 `LIVING` 场次），或看调度日志 `直播中商品/人群快照`；
2. `error` → 用原文 code/message 判断是权限（40002）还是参数（40000），不要重试到封禁；
3. `empty` → 平台确实返回 0 行，页面显示「平台返回 0 行…仅直播中可采」，不能显示成「0 个商品」；
4. `unavailable` 且 `stat_date` 是今天 → 检查 `_session_is_today` 的北京日切和 token。

> 2026-12-20 起：`LIVING` 场次每 5 分钟抓一次 `product_list` + `room/user` 落现有
> `fact_live_session_product` / `fact_live_room_audience`；下播后不再请求，保留最后一次快照
> （`productsStatus=ok`，`note=已下播，保留最后一次直播中快照`）。历史场次仍无法回补。

## 3.5 场次画像参数形状（2026-12-20 运行机实测）

```bat
探测直播场次.bat --advertiser-id 1772821825448963 --extras-room-id 7721255606186855208
```

实测原文（room_id=7721255606186855208，18:42 已下播）：

| 形状 | 结果 |
|---|---|
| `dimension=CITY` | 拒绝 `code=40000 dimensions: error unmarshaling parameter "dimension"` |
| `dimension=["CITY"]` | **接受** `code=0 rows=0` |
| `dimensions=["CITY"]` | 拒绝 `code=40000 dimension: parameter "dimension" is required, but missing` |
| `dimensions=CITY` | 同上 |
| `dimension=[{"dimension":"CITY"}]` | 拒绝，message 明确允许值是 `AGE, CITY, GENDER` |

结论与代码对齐：

- 人群业务链路**只发 SDK 数组形状** `dimension=["CITY"]`，不传 `fields`；探针保留数组形状 +
  一次标量降级（`fallback=true`，仅记录平台拒绝原文，业务不使用）。
- `rows=0` 标 `empty`，文案「平台返回 0 行；该场已结束，人群明细可能仅直播中可采…不计为 0 人」。
- 商品：`fields` 必填（不带 fields 报 `code=40000 fields: parameter "fields" is required, but missing`），
  同步与探针都**只发带 fields + page/page_size 的 SDK 形状**，不再试「去掉 fields」；
  已结束场次 0 行按「仅直播中可采」提示。注意：2026-12-20 20:55 复测的 4 场 LIVING 也全部 0 行
  （见 3.8），该提示只是保守措辞，**不代表直播中一定能采到**。

## 3.6 B 场次级：旧结论作废（contract v1.3 §9.5.3）

`report/uni_promotion/config/get` 五个 topic 的 `dimensions` 并集（2026-12-20 实测）：

```
ad_id, ad_name, anchor_icon, anchor_id, anchor_name, anchor_show_id,
qianchuan_product_id, qianchuan_product_name, qianchuan_product_info,
range_stat_time_hour, room_icon, room_name, stat_time_day, ...
```

**确实没有任何 topic 声明 `room_id`**，但这只能推出「`report/uni_promotion/data/get` 不能按场次拆」，
**推不出「`dimension_data/room/get` 不能用」**：
`dimension_data/room/get` 的 `room_id` 是**顶层必填请求参数**（SDK `QianchuanReportUniPromotionDimensionDataRoomGetV10Api`），
不是维度。旧文「传 room_id 只能 1 行全 0 → 该维度不被支持 → uni_promotion 不能按 room_id 取场次级指标」
**作废**。

收口后的 B：

- 顶层 `room_id`；**不传 `data_period`**（SDK 未声明该接口有该参数）；
- `metrics` 读 `config/get` 的 `metrics[].field/unit`，按消耗/GMV/ROI 语义选字段，声明里没有就不发；
- 单位按声明换算；`order_field` 用声明内命中的消耗字段；
- 全 0 按 §9.5.4 五步记录（声明 → 不带 data_period → 窗口 → 行数/零值 → 小时桶交叉验证），
  **不得写「维度不支持」**，也不得用 0 当真实值。

替代探针（`report/uni_promotion/data/get`）会依次跑：

| 策略 | dimensions | 过滤 | 性质 |
|---|---|---|---|
| `room_name` | `room_name, stat_time_day` | `room_name=本场直播间名` | 最接近场次级；名字重复会串场 |
| `anchor_show_id` | `anchor_show_id` | 抖音号 | **账号级**，不是场次级，不能直接写场次指标 |
| `stat_time_day` | `stat_time_day` | 无 | 日级对照 |
| `range_stat_time_hour` | `range_stat_time_hour` | 无 | 小时对照，按场次窗口求和（跨小时有偏差） |

判断：任何一档 `totals` 出现 >0 才算该路径可用；全 0 / 报错按原文回传。
当前生产链路**仍以本地小时快照估算**（`estimate=true` / `estimateSource=hour_bucket_sum`），
不在探针确认前把账号级/日级数字写进场次。

## 3.7 直播大屏参数（2026-12-20 实测）

`report/today_live/room/config/get` 声明：

- `ROOM_FLOW_PERFORMANCE`：dimensions 含 `room_id`、`combined_third_flow_category_expand_ecom_nature`；
  metrics 为 `total_live_watch_cnt_flow_ecom`、`total_live_pay_order_gmv_flow_ecom`。
- `ROOM_PRODUCT_LIST`：dimensions 含 `product_id`、`room_id` 等；**该主题禁止传 `room_id`**
  （`code=40000 数据主题【直播间商品列表】的维度字段禁止传入room_id`）。

`data/get` 的 `order_by` 现在只按 SDK 形状调用：对象数组 `[{"field": 声明字段, "type": 2}]`；
若被 40000/400153 拒绝，唯一降级是空数组 `[]`（必填空传）并记录失败原因，
不再试省略/字符串/`type=1`/不带 type 等形状。排序字段必须在本主题 metrics/dimensions 内；
`ROOM_PRODUCT_LIST` 不传 `room_id`（声明里有也不传）。

## 3.8 2026-12-20 20:55 复测：修正探针本身的问题

这次输出的两处「旧参数」不是生产代码，而是探针脚本里残留的旧函数：

| 现象 | 原因 | 处理 |
|---|---|---|
| `today_live/room/data/get` 仍传 `dimensions=["room_id"]`、旧 metrics、`order_by` 字符串 | `_print_today_room_report` 旧函数硬编码 `room_id`，且从 config 节点名（`board_traffic_source`/`board_product_list`）匹配不到 `ROOM_FLOW_PERFORMANCE`/`ROOM_PRODUCT_LIST`，退回旧候选指标 | 已删除该旧函数；统一走 `live_audience_service.probe_room_board`（config 声明维度/指标 + SDK order_by + 空数组降级 + 实际参数） |
| 替代路径只打「没有可用的对照场次，未调用」 | 账户 2 没有 12-19 固定对照场次 | 已加回退：无固定对照时取本地当天（优先 LIVING）最近一场，仍打印窗口 |
| 账户 1 替代路径报 `name 'live_analysis_service' is not defined` | 脚本导入别名是 `svc` | 已改为 `svc.probe_room_metric_dimensions` |

本次 order_by 实测（account 1750433182156815，room 7721351848728267560）：

| 形状 | 返回 |
|---|---|
| 省略 | `40000 order_by: parameter "order_by" is required, but missing` |
| 字符串数组 | `40000 order_by: 0: Field must be set to object` |
| 对象数组（`stat_cost`） | `40000 排序字段(stat_cost)未在指标或维度中传入` |

→ 形状应是**对象数组**，但字段必须是本主题 metrics/dimensions 里的字段（flow 用
`total_live_watch_cnt_flow_ecom`，product 用 `live_cost_per_product`）；产品主题的
dimensions 仍不能带 `room_id`。

**商品/人群复测**（同一时间窗，多场均为 `LIVING`）：

| room_id | 平台状态 | `room/user`（CITY:ENTER） | `product_list`（带 fields） |
|---|---|---|---|
| 7721351848728267560 | LIVING 19:50 | `code=0 rows=0` | `code=0 count=0` |
| 7721338175997627178 | LIVING 18:56 | `code=0 rows=0` | `code=0 count=0` |
| 7721355305740765952 | LIVING 20:03 | `code=0 rows=0` | `code=0 count=0` |
| 7721344654611860274 | LIVING 19:21 | `code=0 rows=0` | `code=0 count=0` |

结论：这两个接口对这些账户/场次在**直播中同样返回 0 行**，「仅直播中可采」不成立或不是唯一条件；
不能推断成 0 个商品/0 人。5 分钟快照保留（无害），但要等有数据的账户/场次才能验证。

## 3.9 2026-12-20 21:10 复测：B 四策略被 order_by 提前拦住（历史，已由 3.10 取代）

四个策略（room_id=7720982503498435362，12-19 窗口 19:55:31~次日 00:38:39，
本地快照差分估算 2664.59 元）全部返回：

```
code=40000 order_by: parameter "order_by" is required, but missing
request_id=...632B8B（room_name）/ ...5D8A2A（anchor_show_id）
          / ...632BA5（stat_time_day）/ ...8A49（range_stat_time_hour）
```

这不是单账户偶发：5 个账户 × 4 策略 = 20 次请求**全部**是这条原文
（其余账户 request_id 尾号 …11DBF / …33F3 / …6F04 / …CE90 等），
`rows=0`、`totals={}`，**没有任何一条进入查数阶段**。

原因：`report/uni_promotion/data/get` 也要求 `order_by` 必填，而探针没传。
**这既不能证明策略不可用，也不能证明全 0**，四条策略都没有真正查数。
已修复：每次请求带 `order_by=[{"type":2,"field":本策略第一个指标}]`；若平台以
metric 错误拒绝，再退化为 `stat_cost` 并同步改写 order_by。复跑后才会出现
`totals` 或真正的指标错误。

同轮大屏 `room/data` 用 config 声明参数后的原文：

| 主题 | 形状 | 返回 |
|---|---|---|
| flow | 省略 / 字符串数组 | `required` / `Field must be set to object` |
| flow | `[{"type":2,"field":"total_live_watch_cnt_flow_ecom"}]` | `40000 参数错误`（无细节） |
| product | 省略 / 字符串数组 | `required` / `Field must be set to object` |
| product | `[{"type":2,"field":"live_cost_per_product"}]` | `40000 参数错误`（无细节） |

所以 dimension 用 `product_id`、不传 `room_id` 是对的（已不再报「维度禁止 room_id」）；
`order_by` 对象结构当时未定论，已在 3.10 收口为「SDK 对象数组 + 空数组降级」，不再追加 `type=1` 等形状。

同轮商品/人群：5 个账户都跑了探针，其中 4 个账户各 1 场 LIVING
（1721805372122123 / 7721355305740765952 20:03、1750433182156815 / 7721351848728267560 19:48、
1772821825448963 / 7721338175997627178 18:55、1800998531129353 / 7721344654611860274 19:20），
第 5 个账户 1866351496458307 当天无在播场次。四场在播全部
`room/user dimension=["CITY"] → code=0 rows=0`、`product_list with_fields → code=0 count=0`
（`data_keys=list,page_info`），没有可记录的字段结构/单位/首条 sample。
维持 `empty` 与「未证实」文案，不推断成 0 个商品/0 人。

另：`room/user` 的 `dimension` 只接受 JSON 数组（`["CITY"]`）；标量被
`40000 error unmarshaling parameter "dimension"` 拒，`dimensions` 键被
`40000 parameter "dimension" is required, but missing` 拒，
对象数组被 `40000 0: value is not one of the allowed values ... correct is AGE, CITY, GENDER` 拒。

## 3.10 2026-12-20 契约 v1.3 收口（本次）

本次不再扩大探针矩阵，按 SDK 契约固定形状：

- **B（`dimension_data/room/get`）**
  - 顶层 `room_id`；`start_time` = detail 实际开播，`end_time` = 平台 `end_time`（FINISH）或 now；
  - **不传 `data_period`**，也不再跑 `ALL_DATA / OVER_ALL_DATA / UNI_DATA` 三档；
  - B 段先打印 `report/uni_promotion/config/get` 的 `topics / 选中字段 / 单位换算 / 声明未命中`；
    请求 `metrics` 与声明一致；全 0 打印 §9.5.4 五步归因。
- **今日大屏（`report/today_live/room/config|data`）**
  - config 只传 `advertiser_id + data_topics`（两个枚举）；
  - data 传 `data_topic / dimensions(string[]) / metrics(string[]) / filters([]) /
    start_time / end_time / order_by(object[]) / page=1 / page_size=100`；
  - 无 `data_period`、无顶层 `room_id`；`ROOM_PRODUCT_LIST` 不传 `room_id`；
  - `order_by` 只打 `sdk_object`，被拒时降级 `empty_array` 并记录原因。
- **场次画像**
  - `room/user`：`dimension=["CITY"]`（`dimension_json_array`）打一次；标量仅 `fallback=true` 留证；
  - `product_list`：`fields + page/page_size` 的 `sdk_fields_page` 打一次，不再试不带 fields。

**下一次运行机探针该看哪几段**（按顺序）：

1. `--- B 指标声明（report/uni_promotion/config/get） ... ---`
   → 看 `topics` 是否 `code=0`、跨 topic 选中字段、`AWEME 单 topic 对照声明` 是否命中；
2. `--- B dimension_data/room  room_id=... ---`
   → 看请求参数无 `data_period`、有顶层 `room_id`、`code/message/request_id`、`原始行`；
   全 0 看 `step4Rows` 与 `step5CrossCheck` 独立输出（不再被 1800 字符截断）；
   同一段下的 `[B 单 topic 对照 OVERALL_ROI_LIVE_AWEME]` 与混合结果并排看；
3. `[today_live config] report/today_live/room/config/get`
   → 先看 `status/code/message/request_id/rateLimited/params/raw`，确认声明是否拿到；
4. `[room/data] flow/ROOM_FLOW_PERFORMANCE` 与 `[room/data] product/ROOM_PRODUCT_LIST`
   → 只有 config 有声明才会出现；看 `data_topics` 两个枚举、`filters=[]`、
   `order_by` 形状与 `page_size=100`；
5. `--- 场次画像参数探针 room_id=... ---`
   → `room/user` 只看 `dimension_json_array` 是否 `code=0`；`product_list` 只看 `sdk_fields_page`；
   有行时看 `字段/单位/sample`；`room/data` 只看 `sdk_object` 是否被接受，失败时看 `empty_array` 的原文。

判断口径：只有非 0 才叫可用；`empty` 与 `zero_cost` 都不是 0 值，页面继续显示「—」。

## 3.11 2026-12-21 探针可观测性修复（本次）

运行机上一轮暴露了四个问题，本次只在探针/服务只读返回上修，不改业务判定：

1. **B 单 topic 对照**：新增 `OVERALL_ROI_LIVE_AWEME` 单 topic 请求，只发该 topic 声明内的
   `stat_cost`、`total_pay_order_gmv_for_roi2`、`total_prepay_and_pay_order_roi2`，
   顶层 `room_id`、不传 `data_period`；与当前跨 topic 混选结果并排打印
   `mixed vs aweme` 的 `cost/gmv/roi`、`code/request_id`、原始行与单位。
   声明缺任一字段就不发，不猜字段。
2. **today_live config 不再静默**：`report/today_live/room/config/get` 一律打印
   `status/code/message/request_id/rateLimited/params/raw`（raw 为空也打印「（空）」）；
   `probe_room_board` 只在拿到可用声明后才发 `room/data`，跳过时原因带上 config
   `status/message`，不再只说「声明缺少字段」。
3. **40100 退避**：config 撞 40100 时记录 `platformCode/request_id`，等待
   `RATE_LIMIT_BACKOFF_SECONDS=3s` 后重试一次；`room/data` 用 `retries=1` 走共享 limiter
   冷却，40100 不降级 `order_by`、不当参数错误。
4. **五步与 request_id**：B 的 `step4Rows`、`step5CrossCheck` 单独完整打印，完整
   `diagnosis` 也不再走 1800 字符截断；B 成功响应打印 `platformCode/platformMessage/request_id`；
   `room/user`、`product_list` 成功时用 `request_id` / `log_id` 兜底，不再只显示 `-`。
   有行时打印 `字段/单位/sample`；仍 0 行保持 `empty`，不推断成 0 人/0 商品。

本次只改探针与只读返回字段，没有改 B 的 production 选字段规则，也没有改品牌管理代码。

## 3.12 2026-12-20 23:14 运行机输出：旧脚本（已由 3.13 复跑替代）

这次上传的输出**不是 3.11 的新探针**：

- 第 1 行是 `探测日期（北京）…`，没有 `探针版本=`；
- 全文没有 `AWEME 单 topic 对照声明`、`[B 单 topic 对照 OVERALL_ROI_LIVE_AWEME]`；
- 全文没有 `[today_live config]` 段，`room/data` 仍是旧的静默跳过文案。

因此 3.11 新增的「AWEME 单 topic 对照」和「config 原文」**本次没有真正执行**，不能据此判断 AWEME 是否全 0。

已执行的 B 混选结果仍是：

- 36/36 场 `rows=1`、`分类=zero_cost`，cost/gmv/roi 全 0；分账户 8 / 9 / 7 / 9 / 3 场，非 0 场次为 0；
- 与上一轮相同，说明当前跨 topic 混选在这批账户/窗口没有产出可用值。

**当时结论（已被 3.13 复跑替代）**：

- 事实：已执行的混选 36/36 场 `rows=1` 且 cost/gmv/roi 全 0；这只是混选结果，**不能据此写「B 不可用」定案**。
- AWEME 单 topic 对照**本次未执行**，结论**待复跑**；不能用「AWEME 全 0」或「AWEME 非 0」下判断，也不能把 `stat_cost` 接进 production B。
- 生产在复跑前**暂时继续用本地小时快照估算**（`estimate=true` / `hour_bucket_sum`），但该选择标为「**待 AWEME 对照后定案**」，不是最终口径。
- `dimension_data/room/get` 的字段/分区组合暂不继续扩，但也不写「停止追 B」；等运行机用带 `探针版本=` 的新脚本复跑 AWEME 对照后再定。

同一批旧输出的其他事实：

- `report/today_live/room/config/get` 没有打印 `status/code/message/request_id/rateLimited/raw`；`room/data` 没有真正发出，`order_by/filters/dimensions` 接受情况仍无法验证。
- `room/user`：5 个账户均 `code=0 rows=0`；`product_list`：5 个账户均 `code=0 count=0`，保持 `empty`，不推断 0 人/0 商品。
- 本次没有 `40100`，退避未被触发；旧的 45 处 `40000` 仍来自替代路径与标量降级，不是新异常。

为避免再次出现「旧脚本当成新结果」，探针头已加 `探针版本=2026-12-21-b-aweme-control-v1`；没有这一行的输出一律视为旧版本。

## 3.13 2026-12-21 新版探针：AWEME 对照 36/36 全 0，B 定案不可用

第一行确认：

```text
探针版本=2026-12-21-b-aweme-control-v1  探测日期（北京）：2026-12-20 ...
```

### B：AWEME 对照已执行，仍全 0

- `AWEME 单 topic 对照声明` 5 个账户都命中，字段为
  `stat_cost(3)`、`total_pay_order_gmv_for_roi2(3)`、`total_prepay_and_pay_order_roi2(0)`。
- 36 场都发出了 AWEME 单 topic 请求，顶层 `room_id`、无 `data_period`。
- 36/36 场原始行只有：
  `total_pay_order_gmv_for_roi2=0`、`total_prepay_and_pay_order_roi2=0`；
  **`stat_cost` 字段完全不在返回行里**。
- 同时混选 36/36 场 `rows=1`、`zero_cost`、cost/gmv/roi 全 0。

当时 `fetch_room_metrics` 的「缺核心字段」分支没有把 `platformCode/request_id` 和已返回的
gmv/roi 带出，所以探针显示 `code=None`、`request_id=-`、对照三项「无该字段」；这是探针
输出缺陷，不是平台没返回行。已修正：该分支现在保留 `code/message/request_id`、
`totals`（仅已命中字段）、`missingFields`，下一次输出会直接显示。

**定案**：

- AWEME 单 topic 对照 36/36 场没有非 0，且核心消耗字段 `stat_cost` 不返回；
  **B 在这批账户/窗口不可用**。
- production 不接 B 字段，固定用本地小时快照估算（`estimate=true` / `hour_bucket_sum`）。
- **停止追 B**：不再扩 `dimension_data/room/get` 的字段/分区组合。

### today_live config：拿到声明，但 topic 名是 board_* 别名

5 个账户 config 均为：

```text
status=ok code=0 rateLimited=False request_id=<平台返回>
raw.data.custom_config_datas[].data_topic = board_traffic_source / board_product_list
```

即运行机返回的是 `board_traffic_source`、`board_product_list`，不是 SDK 枚举
`ROOM_FLOW_PERFORMANCE`、`ROOM_PRODUCT_LIST`。旧代码按枚举名查声明，查不到，
所以 `room/data` **这轮没有真正发出**，`order_by/filters/dimensions` 是否接受仍未被验证。

已按原文加别名归一：`board_traffic_source → ROOM_FLOW_PERFORMANCE`、
`board_product_list → ROOM_PRODUCT_LIST`；声明查找用归一后的 key，
`room/data` 请求仍按 SDK 枚举发 `ROOM_*`，不拿平台别名猜请求参数。下一次复跑才会真正发出
`room/data`，届时看 `order_by` 对象数组/空数组降级是否被接受。

### 画像与限流

- `room/user`：5 个账户均 `code=0 rows=0`，保持 `empty`。
- `product_list`：5 个账户均 `code=0 count=0`，保持 `empty`。
- 无字段/单位/sample；不推断 0 人/0 商品。
- 本次 **0 次 `40100`**，退避未触发；无 NameError/Traceback/超时。

## 4. 边界（不得违反）

- 探针只打印原文，不做 0 推断；任何字段是否可用，以 `code/message/字段名/行数` 为准。
- 页面指标只有「非 0」才展示数值；`zero_cost` / `no_rows` 一律显示「—」，原始 0 只留在 `platformRaw` 作证据。
- 不因为「文档没写」推断平台不支持；也不因为「返回 0」推断字段错误。
- B 全 0 时**不得写「维度不支持」**；只能按契约 §9.5.4 五步记录到哪一步、还缺哪一步。
