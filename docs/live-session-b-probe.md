# 直播场次指标（B）探针步骤与判断表

> 目的：用运行机真实返回回答三个问题，**不猜字段**：
> ① `report/uni_promotion/config/get` 是否声明了 room 维度与当前 metrics；
> ② B 对 T-1 / T-7 换 `data_period` 三档是否有值；
> ③ `report/today_live/room/config|data` 修正参数后能否拿到今日场次指标。
>
> 全部只读：探针不改库、不建表、不触发同步、不改配置。

## 0. 结论先行（2026-12-20 运行机实测）

1. `uni_promotion` 五个 topic 的 `dimensions` **都没有 `room_id`** → B 按 `room_id` 取场次指标不可得，
   `zero_cost` 不是「当天没投放」，是维度不被支持；场次消耗/GMV 继续用本地小时快照估算并标 `estimate`。
   12-19 场次 `7720982503498435362` 三档 `data_period` 均返回 1 行全 0，本地估算 2664.59 元。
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
   - `--- report/uni_promotion/config/get  data_topic=OVERALL_ROI_LIVE_AWEME ---`
   - `--- B data_period 三档实测  room_id=... ---`（固定对照场次 7720982503498435362）
   - `--- T-1/T-7 data_period 三档 ---`（本轮新增，对 T-1 / T-7 各最多 4 场）
   - `--- report/today_live/room/config/get  room_id=... ---` 与紧跟的 `data/get`
4. 回传时保留 **code / message / 字段名 / 行数 / 数值**，不要只发结论。

## 2. 判断表（按输出特征判，不看文档猜测）

| # | 输出特征（原文） | 结论 | 下一步 |
|---|---|---|---|
| 1 | `config/get` 对应 topic `code=0`，且该 topic 的 `dimensions` 里**有** `room_id`，`metrics` 里**有** `stat_cost_for_roi2` / `total_pay_order_gmv_for_roi2`，并带 `unit` | room 维度已被该 topic 声明，字段名可用 | 继续看第 3/4 行；单位以声明为准写入口径文档 |
| 2 | `config/get` 的 `dimensions` **没有** `room_id`，或 `metrics` 里没有上述字段 | B 的 room 维度/字段不在声明里，现在的全 0 不能解释为「当天没投放」 | 停止用未声明字段；把声明原文回传后按声明替换字段，**不猜** |
| 3 | 同一历史 room，`ALL_DATA` 有行且消耗>0，`OVER_ALL_DATA` 有行但全 0，`UNI_DATA` 同 | **分区值（data_period）导致全 0** | 把 `REPORT_DATA_PERIOD` 改成 `ALL_DATA` 后重启后端，再核对同一场 |
| 4 | 三档都被接受（`code=0`）且有行，但三项指标全 0 | 该场在该分区确实没有全域投放，或字段口径不匹配 | 用第 1 行的声明字段复核；仍无值就保持「—」并标 zero_cost，**不写 0** |
| 5 | 三档返回参数错误（如 `400153` / `40000`，message 提到 `data_period`） | 该接口不接受 `data_period` | 保持现有「去掉参数重试」逻辑；把 code/message 原文回传 |
| 6 | T-1 / T-7 三档有行且非 0，12-19 场次仍全 0 | 12-19 那场本身无全域投放或窗口不对 | 对比窗口：`start_time`/`end_time` 用 today_live detail 的实际开播/关播；窗口不一致先修窗口 |
| 7 | `today_live/room/config/get` `code=0`，`ROOM_FLOW_PERFORMANCE` 声明里有消耗字段；`data/get` `code=0` 且有行 | 今日大屏指标可用 | 按声明字段接入今日指标，仍只在非 0 时展示 |
| 8 | `today_live/room/data/get` 返回 `40000`，message 指向 `order_by` / 参数 | 参数形状不被接受 | 以日志里 `orderByShape` 被接受的形状为准，改请求参数（脚本会两种形状都试） |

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

- 人群固定**第一条**就用 `dimension=["CITY"]`（`AUDIENCE_DIMENSION_SHAPES` 首位），标量只作兜底；
  不再每次都先打一次必然失败的标量请求。
- `rows=0` 标 `empty`，文案「平台返回 0 行；该场已结束，人群明细可能仅直播中可采…不计为 0 人」。
- 商品：`fields` 必填（不带 fields 报 `code=40000 fields: parameter "fields" is required, but missing`），
  **已删除「去掉 fields 重试」**，同步只带 fields 打一次；已结束场次 0 行按「仅直播中可采」提示。
  注意：2026-12-20 20:55 复测的 4 场 LIVING 也全部 0 行（见 3.8），该提示只是保守措辞，
  **不代表直播中一定能采到**。

## 3.6 B 换路径：uni_promotion 没有 room_id 维度（2026-12-20 实测）

`report/uni_promotion/config/get` 五个 topic 的 `dimensions` 并集：

```
ad_id, ad_name, anchor_icon, anchor_id, anchor_name, anchor_show_id,
qianchuan_product_id, qianchuan_product_name, qianchuan_product_info,
range_stat_time_hour, room_icon, room_name, stat_time_day, ...
```

**没有任何 topic 声明 `room_id`**。因此 `dimension_data/room/get` 传 `room_id` 只能拿到 1 行，
且 `ALL_DATA / OVER_ALL_DATA / UNI_DATA` 三档对 7 场历史场次全部 `zero_cost` —— 不是分区值问题，
也不是字段名问题，是该维度不被支持。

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

`data/get` 的 `order_by` 三种形状由探针逐个打：省略 / 字符串数组 / 对象数组；同时打印
`code / count / request_id / data_keys / 首条 sample / 实际参数`。实测三种里只有对象数组形状正确，
且排序字段必须是本主题 metrics/dimensions 内的字段（见 3.8）；裸字符串与字符串数组都会被 40000 拒。

## 3.8 2026-12-20 20:55 复测：修正探针本身的问题

这次输出的两处「旧参数」不是生产代码，而是探针脚本里残留的旧函数：

| 现象 | 原因 | 处理 |
|---|---|---|
| `today_live/room/data/get` 仍传 `dimensions=["room_id"]`、旧 metrics、`order_by` 字符串 | `_print_today_room_report` 旧函数硬编码 `room_id`，且从 config 节点名（`board_traffic_source`/`board_product_list`）匹配不到 `ROOM_FLOW_PERFORMANCE`/`ROOM_PRODUCT_LIST`，退回旧候选指标 | 已删除该旧函数；统一走 `live_audience_service.probe_room_board`（config 声明维度 + 3 种 order_by + 实际参数） |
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

## 3.9 2026-12-20 21:10 复测：B 四策略被 order_by 提前拦住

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

所以 dimension 用 `product_id`、不传 `room_id` 是对的（已不再报「维度禁止 room_id」），
当前唯一卡点是 `order_by` 对象结构；已追加 `type=1`、不带 `type` 两种形状。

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

## 4. 边界（不得违反）

- 探针只打印原文，不做 0 推断；任何字段是否可用，以 `code/message/字段名/行数` 为准。
- 页面指标只有「非 0」才展示数值；`zero_cost` / `no_rows` 一律显示「—」，原始 0 只留在 `platformRaw` 作证据。
- 不因为「文档没写」推断平台不支持；也不因为「返回 0」推断字段错误。
