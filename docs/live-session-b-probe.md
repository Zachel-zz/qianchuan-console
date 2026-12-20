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
2. 人群 `dimension=["CITY"]` 被接受（标量被 40000 拒）；已下播场次返回 0 行。
3. 商品 `fields` 必填；已下播场次 0 行 → **仅直播中可采**，因此 `LIVING` 场次每 5 分钟抓快照。
4. 直播大屏 `order_by` 裸字符串被 40000 拒；`ROOM_PRODUCT_LIST` 禁止传 `room_id`。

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
`code / count / request_id / data_keys / 首条 sample`。原请求 `order_by=stat_cost`（裸字符串）
被 `code=40000 order_by: error unmarshaling parameter "order_by"` 拒绝，以探针结果固定形状。

## 4. 边界（不得违反）

- 探针只打印原文，不做 0 推断；任何字段是否可用，以 `code/message/字段名/行数` 为准。
- 页面指标只有「非 0」才展示数值；`zero_cost` / `no_rows` 一律显示「—」，原始 0 只留在 `platformRaw` 作证据。
- 不因为「文档没写」推断平台不支持；也不因为「返回 0」推断字段错误。
