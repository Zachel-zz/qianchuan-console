# 直播场次指标（B）探针步骤与判断表

> 目的：用运行机真实返回回答三个问题，**不猜字段**：
> ① `report/uni_promotion/config/get` 是否声明了 room 维度与当前 metrics；
> ② B 对 T-1 / T-7 换 `data_period` 三档是否有值；
> ③ `report/today_live/room/config|data` 修正参数后能否拿到今日场次指标。
>
> 全部只读：探针不改库、不建表、不触发同步、不改配置。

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
1. `productsStatus=not_pulled` → 等下一轮 30 分钟刷新，或看调度日志 `场次商品/人群同步失败`；
2. `error` → 用原文 code/message 判断是权限（40002）还是参数（40000），不要重试到封禁；
3. `empty` → 平台确实返回 0 条，页面应显示「平台返回 0 个商品」，不能显示成「不可用」；
4. `unavailable` 且 `stat_date` 是今天 → 检查 `_session_is_today` 的北京日切和 token。

## 3.5 人群 dimension 形状与商品字段探针（本轮新增）

```bat
探测直播场次.bat --advertiser-id 1772821825448963 --extras-room-id 7721255606186855208
```

不加 `--extras-room-id` 时默认取今日第一场。输出两段：

- `[room/user] dimension_scalar: dimension=CITY → 拒绝 code=40000 ... request_id=...`
  `[room/user] dimension_json_array: dimension=["CITY"] → 接受 code=0 rows=...`
  最后一行 `被接受的 dimension 形状：...` 就是结论。
- `[product_list] with_fields: 接受 code=0 count=N data_keys=...`
  `[product_list] without_fields: 接受 code=0 count=M data_keys=...`

| 输出 | 结论 | 处理 |
|---|---|---|
| 只有 `dimension=CITY` 被拒、`dimension=["CITY"]` 接受 | 平台要求数组形状 | 已固定为自动回退：标量被拒后改用 `dimension=["CITY"]`，同一次同步后续维度复用该形状 |
| `dimensions=["CITY"]` 才接受 | 平台字段名是复数 | 代码已覆盖该形状（第三顺位），无需改字段名 |
| 全部形状都被拒且 code 相同 | 不是形状问题（权限/参数名/room_id） | 回传每行 code/message/request_id，再按原文定位；不猜字段 |
| `with_fields` 0 行、`without_fields` >0 行 | `fields` 筛选导致空 | 今日场次已自动去掉 `fields` 复查并入库，`note` 标「去掉 fields 复查后才有返回」 |
| 两档都 0 行，且同账户在播场次有行 | 商品明细**仅直播中可采** | 已结束场次显示「平台返回 0 行；本场已结束，商品明细仅直播中可采」，不再显示成 0 个商品 |
| 两档都 0 行，在播场次也 0 行 | 平台/账户维度确实没有商品 | 保持 `empty`，显示「平台返回 0 个商品（直播中）」，不写 0 |

`room_id` 必须取 `today_live/room/get` 返回的 `room_id`（当前报错场次 7721255606186855208 即该来源），不要用 `web_rid` 或抖音号。

## 4. 边界（不得违反）

- 探针只打印原文，不做 0 推断；任何字段是否可用，以 `code/message/字段名/行数` 为准。
- 页面指标只有「非 0」才展示数值；`zero_cost` / `no_rows` 一律显示「—」，原始 0 只留在 `platformRaw` 作证据。
- 不因为「文档没写」推断平台不支持；也不因为「返回 0」推断字段错误。
