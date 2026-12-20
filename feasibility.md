# 归因四要素齐备后的人群 / 品牌 / 人群资产 / 三类画像 —— 开放接口可行性核实

- 核实对象：仓库 `qianchuan-console`（master），业务背景为「千川全域推广多账户盯盘 + 素材 AI 诊断」
- 核实时间：2026-12-20（全部官方页面均为当日抓取）
- 核实性质：**只做接口/字段可行性核实，未修改任何业务代码**
- 标注约定：
  - 【官】官方原文/接口文档（给链接，必要时抄原文）
  - 【实】实测（本仓库代码注释里的实测记录，或明确写出「需在运行机实测」）
  - 【推】推断（写明缺什么证据才能证实）
  - 【不】明确不可获取（附证据，不只写「文档没写」）

---

## 0. 核实范围与方法（先说明「没有」是怎么查的）

「没有开放接口」这类结论如果不交代查证范围，等于没说。本次做法如下：

| 查证动作 | 范围/结果 |
|---|---|
| 全量枚举千川文档树标题 | 抓 `open.oceanengine.com` 文档中心「巨量千川-全部接口」文档树，得 **488 篇**文档标题，逐条 grep 关键词：人群 / 画像 / 洞察 / 受众 / 兴趣 / 品牌 / 云图 / 5A / 资产 / 商品 / 素材 / 自定义报表 |
| 全量枚举巨量营销文档树标题 | 同上，「巨量营销-全部接口」**1157 篇**，同关键词 grep（用于区分「千川没有」≠「巨量引擎没有」） |
| 权限点清单 | 千川：<https://open.oceanengine.com/labels/12/docs/1699625068225550>（一级/二级/三级权限点 + 接口路径 + 描述）；巨量营销：<https://open.oceanengine.com/labels/34/docs/1699352157034496>（Scope 权限点清单） |
| 接口页正文核对 | 逐个打开候选接口页读取「请求参数 / 应答字段 / 权限点 / 应用类型 / 接入能力范围」，见下文明细 |
| 文档中心检索 | 用文档中心搜索接口按 `brand/report/ad`、`品牌广告计划`、`人群管理`、`直播间商品报表`、`受众画像`、`云图`、`5A`、`yuntu`、`audience_list` 等词检索，确认是否存在未在树中展示的隐藏页 |
| 仓库契约交叉核对 | `docs/implementation.md`、`docs/品牌竞价接口能力.md`、`backend/app/services/material_board_service.py` 头部实测口径注释、`backend/app/datasource/qianchuan.py` 常量 |

> 说明：千川文档中心的「品牌广告数据」类接口（8 个，见 §3.1）在**权限点清单页有列出**，但**文档树与检索都找不到对应接口页**。这种情况只能判定「接口存在、字段未公开」，不能判定「接口不存在」，下文按【推】处理并给出验证方法。

---

## 1. 一页结论

### 1.1 能抓（千川开放平台现有权限即可，P0）

| # | 能力 | 接口 | 关键限制 |
|---|---|---|---|
| 1 | **商品ID（SPU）维度**：消耗 / 商品名 / 讲解次数 / 上架时间 / GMV / 直接支付ROI / 7天结算ROI | `GET /open_api/v1.0/qianchuan/today_live/room/product_list/get/` | `room_id` 必填、**无 date_time** → 仅当日/在播场次 |
| 2 | **商品ID 历史维度（商品全域）** | `report/uni_promotion/data/get` + `data_topic=SITE_PROMOTION_PRODUCT_PRODUCT`（商品全域-商品数据）/ `OVERALL_ROI_PRODUCT_PRODUCT`（乘方商品-商品数据） | 180 天；维度字段名需用 `config/get` 实测确认（`query_limit.max_day=180`） |
| 3 | **素材ID 维度** | `report/uni_promotion/data/get` + `OVERALL_ROI_LIVE_MATERIAL_VIDEO` / `OVERALL_ROI_PRODUCT_MATERIAL` / `OVERALL_ROI_LIVE_MATERIAL_LIVE`；`report/custom/get` + `SITE_PROMOTION_POST_DATA_*` | 180 天；直播素材需带 `anchor_id` 过滤 |
| 4 | **场次ID 维度** | `today_live/room/get`（场次发现）+ `report/uni_promotion/dimension_data/room/get`（消耗/成交/ROI） | 180 天；场次发现 `date_time` 必填 |
| 5 | **计划ID 维度** | `data_topic=*_PROJECT`、`dimensions=["ad_id"]`；托管计划从报表 `ad_id` 反查 `promshop/product/get` | 180 天 |
| 6 | **直播间人群画像（3 维）** | `GET /open_api/v1.0/qianchuan/today_live/room/user/get/` | 仅 `CITY / GENDER / AGE`，返回**人数**，按 `ENTER/PAY` 拆分；`room_id` 必填、无日期 |
| 7 | **素材内容吸引力（秒级）** | `report/video_user_lose/get`（`h_sec` 秒级 点击/点赞/评论/关注/流失数）+ `file/material_attributes/list`（优质/低质/同质化/AIGC/首发） | 单素材过滤、T+1、跨度≤180 天；**不是人群属性** |
| 8 | **人群包清单（含来源）** | `qianchuan/audience_list/get` | 只给人群包元信息，`audience_source` 可见「0 云图 / 1 千川DMP / 3 抖点罗盘」等来源，**无画像明细** |

### 1.2 抓不到（或抓不全）

| 能力 | 判定 | 一句话原因 |
|---|---|---|
| 账户 / 计划 / 素材 维度的人群画像（年龄/性别/地域/兴趣/消费力） | 【不】 | 千川 488 篇接口文档里没有任何「人群画像 / 受众分析」类报表接口；`custom/get`、`uni_promotion/data/get` 的维度均由 `config/get` 动态声明，主题枚举里也没有人群主题 |
| 消费力、兴趣、八大人群、5A 等**更细人群维度** | 【不】（千川侧） | 千川唯一人群报表 `today_live/room/user/get` 的 `dimension` 枚举固定为 `CITY/GENDER/AGE` 三项 |
| 商品用户画像（谁买了这个 SPU） | 【不】 | 商品维度（`product_list`、商品全域 topic）只有消耗/GMV/订单/ROI，无任何人群字段；抖店/罗盘侧也只有圈包能力，罗盘官方明确「接口未开放」 |
| 素材人群画像（这条素材打给谁） | 【不】 | 素材维度只有秒级互动流失 + 素材质量标签；无人群字段 |
| 5A / 品牌资产的**数值查询**（A1~A5 规模、流转） | 【不】（开放接口层） | 云图在开放平台只开放 7 个接口：品牌元信息、人群标签增删查、人群包增删查；5A 仅作为「圈包标签」出现，没有「查 5A 资产报告」的接口 |
| 千川品牌报表的**完整字段清单**（是否含 A1/A3） | 【推】 | 接口在权限点清单里存在，但接口页未公开可检索；仓库实测仅确认 `fields=["stat_cost"]` 可用 |
| 历史场次的**直播间商品**数据（>当天） | 【推】 | `product_list` 无日期参数；直播大屏 `ROOM_PRODUCT_LIST` 有 `start_time/end_time` 但文档未写时间上限，需实测 |
| 抖音电商罗盘数据（含人群画像） | 【不】 | 抖店开放平台官方 FAQ 原文：电商罗盘接口未开放，仅支持后台查看 |

### 1.3 关于「三类画像是否一致」这个最关键的问题

**结论：用官方字段无法直接回答。** 三者的可获取维度集合天然不对齐：

| 画像 | 官方可获取的维度 | 缺什么 |
|---|---|---|
| 素材人群画像 | **无**（仅秒级互动流失 + 质量标签） | 人群年龄/性别/地域/兴趣/消费力全部缺 |
| 商品用户画像 | **无**（仅消耗/GMV/订单/ROI/退款） | 同上 |
| 直播间内容引导用户画像 | 城市/性别/年龄 + 进入vs成交拆分（千川）；+ 省份/平台（巨量营销） | 兴趣、消费力、5A、八大人群 |

所以「三者一致」只能做**间接可比**：直播间内部做 `ENTER` 与 `PAY` 的结构差异对照（同一接口、同一场次、同刻快照，可比性最高）；商品/素材侧只能拿效率指标做旁证。任何「素材人群 = 商品人群」的结论都属于【推】，**没有接口字段支撑，不能当结论输出**。

---

## 2. 维度 × 接口 × 字段 × 单位 × 权限 × 时限 矩阵

### 2.1 归因四要素（素材 / 计划 / 场次 / 商品）

| 归因要素 | 接口（全路径） | 关键字段（官方原名） | 单位 | 权限点 / 应用与账户 | 时限 |
|---|---|---|---|---|---|
| **商品ID**（当日/在播场次）【官】 | `/open_api/v1.0/qianchuan/today_live/room/product_list/get/` | `productId`(商品id)、`title`、`img_url`、`explain_status`(BEINGEXPLAIN/HASEXPLAIN/UNEXPLAIN)、`live_cost_per_product`(消耗)、`live_product_bind_time`(上架时间)、`live_product_price`(价格)、`live_product_explain_cnt`(讲解次数)、`live_product_Inventory`(库存)、`live_order_refund_amount`(营销实时退款金额)、`live_order_settle_amount_7d`/`_count_7d`/`_rate_7d`(营销7天结算金额/订单数/结算率)、`ad_live_order_settle_roi_per_product_7d`(营销7天结算ROI)、`ad_live_order_settle_cost_per_product_7d`(营销7天结算成本)、`live_pay_order_gmv_alias`(累积GMV)、`luban_live_pay_order_gmv`(营销GMV)、`live_pay_order_count_alias`(累计成交订单)、`luban_live_pay_order_count`(营销成交订单)、`live_pay_order_roi_per_product`(直接支付ROI)、`product_click_pay_ucnt_ratio`(点击-成交转化率)、`total_live_pay_order_gpm_ecom`(GPM) | 文档只标 `float`/`number`，**未写单位**；金额按元、比率为比值（【推】，需对账确认） | 数据报表-数据报表-获取今日直播数据；应用类型：自研投放应用/提供第三方服务；能力范围：千川PC版、千川随心推、两者组合；账户：客户投放账户 | **无日期入参** → 仅当日（【推】）；`room_id` 必填 |
| **商品ID**（历史，商品全域）【官】 | `/open_api/v1.0/qianchuan/report/uni_promotion/data/get/` `data_topic=SITE_PROMOTION_PRODUCT_PRODUCT` | 维度/指标名由 `report/uni_promotion/config/get` 返回（`field/name/unit/query_limit`）；商品ID字段名**未在文档写死** | 由 config 的 `unit` 决定（3=元、10=百分比、4=个…） | 数据报表-获取全域投放数据（22100600） | `query_limit.max_day=180`；`start_time/end_time` 必填 |
| **素材ID**【官】+【实】 | 同上，`data_topic=OVERALL_ROI_LIVE_MATERIAL_VIDEO` / `OVERALL_ROI_PRODUCT_MATERIAL` / `OVERALL_ROI_LIVE_MATERIAL_LIVE`；或 `report/custom/get` + `SITE_PROMOTION_POST_DATA_*` | `material_id`、`roi2_material_video_name`、`material_create_time_v2`、`range_stat_time_hour`；指标含 `stat_cost_for_overall_roi2`、`total_prepay_and_pay_settle_overall_roi2_1h`、`total_order_settle_amount_for_roi2_1h` 等 | 元 / 比率【实】；注意画面主题 `total_pay_order_gmv_include_coupon_for_roi2` 单位是**分**（仓库实测放大 100 倍，须用 `*_fork` 字段） | 同上报权限点；直播素材必须带 `anchor_id` 过滤 | 180 天；素材小时维度用 `range_stat_time_hour`，传 `stat_time_hour` 报 40000【实】 |
| **场次ID**【官】+【实】 | `today_live/room/get/`（列表，`date_time` 必填 YYYY-MM-DD）+ `today_live/room/detail/get/`（实际开播/下播）；指标 `report/uni_promotion/dimension_data/room/get/` | `room_id`、`room_status`、`room_title`、`start_time`、`end_time`、`aweme_id/aweme_name`；指标 `stat_cost_for_roi2`、`total_pay_order_gmv_for_roi2`、`total_prepay_and_pay_order_roi2`、净成交族 `*_for_roi2_1h` | 元（文档明确「单位元，小数点2位」） | 数据报表-获取今日直播数据（场次列表/详情）；获取全域投放数据（场次指标） | `start_time` 不得早于今日-180；小时维度跨度≤7 天，其余≤180 天 |
| **计划ID** | `report/uni_promotion/data/get` `dimensions=["ad_id"]`，`data_topic=*_PROJECT`；`uni_promotion/list`（不含托管计划） | `ad_id`；托管计划靠报表 `ad_id` 反查 `uni_promotion/promshop/product/get` | 同 config | 同上 + PC全域投放管理 | 180 天 |

三个补充事实（与仓库既有约束一致）：

- 【官】`product_list` 的 `productId` 是 **SPU**，接口无任何 SKU 字段，与「全链路只有 product_id」的业务约束一致。
- 【官】`product_list` 指标里 **没有「直接成交 / 间接成交」拆分**（只有 `luban_*` 营销口径与 `*_alias` 全店口径 + `live_pay_order_roi_per_product` 直接支付ROI）；「推商品计划素材产生的消耗与成交即直接成交」这条业务口径在接口层无字段可验证，只能作为业务定义。
- 【官】文档「请求参数」表里 `product_list` 没有 `page/page_size`，但同页 SDK 示例里出现了 `page/page_size` —— **文档自相矛盾**，分页能力需实测（商品多的场次可能截断）。

### 2.2 人群维度

| 能力 | 接口 | 维度枚举 | 指标/返回 | 单位 | 权限点 | 时限 |
|---|---|---|---|---|---|---|
| 直播间用户洞察（千川）【官】 | `/open_api/v1.0/qianchuan/today_live/room/user/get/` | `dimension` 仅 `"CITY","GENDER","AGE"`；`action_event` = `ENTER`(进入直播间) / `PAY`(支付成功)；`flow_source` = `ALL` / `PC` | `city[].city_name`+`value`(人数)、`gender[].gender_type`+`value`、`age[].age_type`+`value` | 人 | 数据报表-数据报表-获取今日直播数据 | `room_id` 必填、**无日期** → 仅当日（【推】） |
| 直播间用户洞察 v2（千川）【官-清单】【推】 | `/open_api/v1.0/qianchuan/today_live_v2/room/user/get/`「获取直播间用户洞察v2」 | 文档中心检索不到该接口页 | — | — | 同「获取今日直播数据」 | 需实测（是否补了兴趣/消费力维度，是本次最值得试的一个） |
| 直播间流量表现（千川）【官】 | `/open_api/v1.0/qianchuan/today_live/room/flow_performance/get/` | `flow_source` = `AllEcomFlowSource`(营销大屏-流量来源) / `AllEcomGmvSource`(营销大屏-成交来源) | 文档「应答字段」段为空，**无字段说明** | — | 同上 | 当日 |
| 直播大屏数据（千川）【官】 | `/open_api/v1.0/qianchuan/report/today_live/room/data/get/` | `data_topic` = `ROOM_FLOW_PERFORMANCE`(流量表现) / `ROOM_PRODUCT_LIST`(商品列表)；`dimensions/metrics` 由 `report/today_live/room/config/get` 动态返回 | 动态（config 里 `unit`：0无/1千分之一分/2分/3元/4个/10百分比） | 见 unit | 同上 | `start_time/end_time` 必填，**文档未写上限**（【推】需实测） |
| 直播间受众分析报表（**巨量营销**）【官】 | `/open_api/v3.0/report/report/live_room/audience/portrait/get/` | `dimension` = `PROVINCE / AGE / PLATFORM / CITY / GENDER`；`filtering.room_id` 必填 | `fields`：`all_live_watch_cnt_td`(整体观看数)、`all_live_single_watch_over_1m_cnt_td`、`all_avg_live_watch_duration_seconds_td`(停留时长)、互动族（点赞/评论/分享/关注/加团）、表单/下载/激活族 | 人 / 秒 / 次数 | 巨量营销 Scope（权限点清单「电商直播数据 40001」段下 `/report/report/live_room/audience/portrait/get/` 获取直播间受众画像） | `start_time/end_time` 未写限制（【推】） |
| 定向受众预估（千川）【官】 | `/open_api/v1.0/qianchuan/tools/estimate_audience/` | 入参为**你设定的定向**（含 `audience`、`product_id`、`aweme_id`、`marketing_goal`、`external_action`） | 预估受众数量 / 曝光量 | 人 | 工具-查询工具 | 投放前预估，非实际人群 |
| 人群包管理（千川）【官】 | `/open_api/v1.0/qianchuan/audience_list/get/` | `audience_source`：0 云图 / 1 千川DMP / 2 用户360 / 3 抖点罗盘 / 4 抖点用户中心 / 5 巨量引擎DMP；`audience_type`：BASIC/EXTEND/UPLOAD；`status` 1~9 | 人群ID、名称、分组、创建时间、库存数量（品牌计划才有） | — | 工具-DMP人群管理-查询人群包列表 | 无 180 天限制（按创建时间筛） |
| 人群上传/推送（千川）【官】 | `POST /open_api/v1.0/qianchuan/audience/create_by_file/`、`POST /open_api/v1.0/qianchuan/audience/push/`、`GET /open_api/v1.0/qianchuan/dmp/audiences/get/`（创编可选人群，**不返回**高关注/高活跃/抖音号粉丝三个平台精选包） | — | — | — | 工具-人群&定向管理 | — |

### 2.3 品牌维度

| 能力 | 接口 | 可拿到什么 | 权限点 | 与千川/云图的关系 |
|---|---|---|---|---|
| 千川品牌竞价计划数据【官-清单】+【实】 | `GET /open_api/v1.0/qianchuan/brand/report/ad/get/` | 计划维度指标；`filtering.marketing_goal` **只接受** `ALL/LIVE_PROM_GOODS/VIDEO_PROM_GOODS`（传 `BRAND` 报参数错误）；账户级需翻页求和；仓库实测 `fields=["stat_cost"]` 可用，其余指标未逐项验证 | 品牌广告数据 200000043 | 千川账户内的品牌竞价投放，**只读**；千川无品牌竞价创建接口 |
| 千川品牌竞价账户数据【官-清单】 | `GET /open_api/v1.0/qianchuan/brand/report/advertiser/get/` | 账户维度指标 | 品牌广告数据 200000043 | 同上 |
| 千川品牌只读周边【官-清单】 | `/brand/ma/order/list/`、`/brand/ma/account/list/`、`/brand/ma/material/list/`、`/brand/ma/warning_order/list/`、`/brand/ma/half_self_ad_info/get/`、`/brand/ma/half_self_creative_info/get/` | 预定单、广告主信息、创意 Material、预警、半自助计划/创意 | 品牌广告数据 200000043 | 无 5A/品牌资产字段（文档未列） |
| 千川品牌新客定向【官】 | `/open_api/v1.0/qianchuan/brand/authorized/get/` | `brand_id`、`brand_name`、`brand_logo` | 投放对象管理-获取投放对象信息 | 只解决「哪些品牌可选」；定向语义：投放给近 365 天未在该品牌下成交过的人群 |
| 巨量营销品牌广告2.0 报表【官】 | `/open_api/v3.0/...`「AD品牌2.0数据报表查询」 | 含**云图 5A 指标**：`scene_brand_yuntu_a3_increase`（新增主动A3（问询）数）、`scene_brand_yuntu_cpa3`（新增A3成本）；字段说明原文：「A3为巨量云图O-5A关系资产中的「问询」人群，为品牌人群资产中最有潜力发生后续转化的种草人群。本数据采用「实时触点归因」，将新增A3人群归因到最后一个触达的营销预定单」；另有搜后行为率 `scene_brand_after_show_search_rate_1/3/7days`、`scene_brand_after_click_search_rate_1/3/7days` | 品牌广告 100000014（巨量营销） | **AD 品牌账户体系**，不是千川电商品广账户；数据源自云图 |
| 巨量营销品牌报表族【官】 | `/report/brand/advertiser/get/`、`/report/brand/campaign/get/`、`/report/brand/ad/get/`、`/report/brand/creative/get/` | 品牌广告主/广告组/计划/创意数据 | 数据报表 4 段（40/42/43/44） | 同上 |

**三者关系（回答「与千川品牌广告、巨量云图分别是什么关系」）**：

- **千川品牌竞价** = 千川账户内的品牌投放产品（人群种草/店铺引流/直播加热三目标），开放平台只有 8 个只读接口，无创建接口（仓库 `docs/品牌竞价接口能力.md` 已逐条论证）。
- **巨量营销品牌广告 2.0** = AD 品牌账户体系的品牌广告（含 `/brand/ad/create/` 等写接口），数据报表里有云图 A3 指标；与千川账户、三类电商目标**没有文档层映射**。
- **巨量云图** = 5A 定义方与品牌数据资产平台；品牌报表里的 A3 数值由云图供给（字段说明原文已写明「巨量云图O-5A关系资产」）。**不能用千川品牌报表反推云图 5A 全量。**

### 2.4 人群资产 / 云图

| 能力 | 接口 | 说明 | 权限点 |
|---|---|---|---|
| 云图品牌元信息【官】 | `GET /open_api/v1.0/yuntu/brand_meta_info/get/`（权限清单写作 `/yuntu/brand_info/get/`「获取品牌元信息」，两处路径不一致，以实测为准） | 返回云图品牌虚拟 `advertiser_id`、行业信息（创建人群包/标签时用） | 云图品牌版工具 200000022 / 人群圈包工具 300000018 |
| 云图人群标签【官】 | `/yuntu/audience_label/create|delete|get/` | 创建/删除/查询人群标签 | 同上 + 云图 100000010 / 人群包管理 200000020 / 人群包创建 300000014 |
| 云图人群包【官】 | `/open_api/v3.0/yuntu/audience_info/create|delete|get/` | 自定义人群包（运算池 + 标签） | 同上 |
| 5A 作为圈包条件【官】 | `yuntu/audienceAsset`（品牌5A）、`yuntu/audienceAssetSPU`（SPU5A） | `card_list` 枚举：大众行业 1了解/2吸引/3问询/4行动/5拥护；全域行业 1/2/3 + 704站内行动/705站内拥护/706站外行动/707站外拥护/708全域行动/709全域拥护；需 `brand_id`/`industry_id`（SPU5A 需 `spu_ids`），时间窗支持相对/绝对、结束-开始<90天 | 同上 |
| 云图 5A 资产**数值查询** | 无 | 见 §3.5 证据 | — |

**接入要求（云图圈包 API 官方原文）**：「需要和营销科学的运营同学取得联系，这是一个白名单开启的 API，没有在白名单内的开发者无法使用 API。」「品牌主在云图授权服务商账号【账号 B】特定的 API 权限；服务商在开放平台注册相关账号【账号 A】（以公司的身份入驻，和群峰主体保持一致）；服务商在开放平台注册云图相关应用，并且勾选云图的权限点。」（来源：<https://open.oceanengine.com/labels/7/docs/1810634332022170>）

### 2.5 三类画像

| 画像 | 官方是否有对应字段 | 最近的可替代数据源 | 各自缺什么 |
|---|---|---|---|
| **素材人群画像** | 【不】无 | ①千川 `report/video_user_lose/get`：按 `material_id` 过滤，返回 `h_sec`(视频进度秒) + `click_cnt/dy_like/dy_comment/dy_follow/user_lose_cnt`，T+1、跨度≤180 天、单素材；②`file/material_attributes/list`：优质/低质/同质化/AIGC/首发/搬运风险标签；③星图「订单投后受众报表」（仅星图订单维度） | 没有任何年龄/性别/地域/兴趣字段；秒级曲线只能说明「第几秒劝退」，不能说明「谁被劝退」 |
| **商品用户画像** | 【不】无 | ①千川商品全域 topic 的消耗/GMV/订单/ROI；②`product_list` 的 `live_pay_order_roi_per_product`、`live_order_refund_amount`、`live_product_price`；③抖店开放平台 `sms/*` 人群 API（`/sms/queryAudienceByCondition` 查询人群信息、`/sms/saveSecondPartyAudience` 保存二方人群「目前只支持罗盘人群」、`/sms/uploadAudience`、`/sms/getAccurateUserAmount` 预估人群大小、`/sms/queryPublicDomainAudience` 公域标签圈选人群包） | `sms/*` 只做**人群包**（圈/存/推），不返回画像分布；罗盘后台画像无 API |
| **直播间内容引导用户画像** | 【部分】有 | ①千川 `today_live/room/user/get`（CITY/GENDER/AGE × ENTER/PAY × ALL/PC）②巨量营销 `report/report/live_room/audience/portrait/get`（PROVINCE/AGE/PLATFORM/CITY/GENDER + 观看/停留/互动）③千川 `today_live/room/flow_performance/get`（流量来源/成交来源结构）④巨量营销 `/v3.0/report/live_room/analysis/get`：`filtering.room_ids`/`aweme_ids`、`first_flow_category`=AD 竞价/BRAND/DOU+/NATURAL 自然流量/OTHER，2020-07-01 起、**最大 62 天**、T+1 | 缺兴趣/消费力/5A/八大人群；「内容引导」只能用自然流量占比 + 停留/互动近似，**没有「内容引导用户」这个官方口径** |

---

## 3. 每个「不能」的证据

### 3.1 千川没有「账户/计划/素材维度的人群画像」报表

- 【官】千川权限点清单（<https://open.oceanengine.com/labels/12/docs/1699625068225550>）「数据报表 → 数据报表 22100000」下全部 29 个接口中，与人群相关的只有：`/qianchuan/report/video_user_lose/get/`（此接口用于获取视频互动流失数据）、`/qianchuan/today_live/room/user/get/`（获取直播间用户洞察）、`/qianchuan/today_live_v2/room/user/get/`（获取直播间用户洞察v2）。**没有任何以账户/计划/素材为维度的「人群/受众画像」接口。**
- 【官】`report/custom/get` 同路径被两组文档共用：营销基础数据主题 `ECP_BASIC_DATA`（<https://open.oceanengine.com/labels/12/docs/1786524924620875>），全域素材主题 `SITE_PROMOTION_POST_DATA_*` / `SITE_PROMOTION_PRODUCT_POST_DATA_*`（<https://open.oceanengine.com/labels/12/docs/1824289996057844>）。全域报表 `uni_promotion/data/get` 的主题枚举共 19 个（SITE_PROMOTION_*、OVERALL_ROI_*、ROI2_IMAGE_AGG_MATERIAL_ANALYSIS），**全部是「计划/商品/素材/抖音号/调控」维度，没有人群主题**（来源：<https://open.oceanengine.com/labels/12/docs/1823297941140569>）。
- 【官】`today_live/room/user/get` 的 `dimension` 参数原文：「洞察维度，可选择 `"CITY", "GENDER", "AGE"`」——三个值就是全集（<https://open.oceanengine.com/labels/12/docs/1763409882431488>）。
- 【实】仓库 `material_board_service.py` 头部口径注释记录：素材维度用 `range_stat_time_hour / material_id / roi2_material_video_name / material_create_time_v2`，指标全是消耗/成交/退款族，无人群字段（2026-11-13 实测账户 1721805372122123）。
- 【不】结论：**千川开放平台无账户/计划/素材人群画像接口**。不是「文档没写」，而是权限点清单 + 主题枚举 + 参数枚举三处交叉都封闭。

### 3.2 商品维度没有人群字段（商品用户画像不可得）

- 【官】`product_list` 应答字段 22 个（见 §2.1），全部是商品、价格、库存、讲解、消耗、GMV、订单、ROI、转化率、GPM，**无人群字段**。
- 【官】商品全域主题 `SITE_PROMOTION_PRODUCT_PRODUCT`（商品全域-商品数据）与乘方 `OVERALL_ROI_PRODUCT_PRODUCT`（乘方商品-商品数据）均在 `uni_promotion/config/get` 中声明维度与指标，`query_limit` 里只有时间限制，**无人群维度主题**。
- 【不】结论：商品ID 能归因「卖了多少」，不能归因「谁买的」。

### 3.3 素材人群画像不可得

- 见 §3.1；另【官】`report/video_user_lose/get` 参数说明原文：「此接口用于获取：视频互动流失数据，统计用户点击详情按钮或者左滑进入落地页的点击类行为发生在视频播放的第几秒」，「不支持获取当天数据」，`filtering.material_id` **仅支持单个素材**。它是内容行为，不是人群属性。
- 【不】结论：素材侧只有「秒级行为 + 质量标签」，无人群。

### 3.4 罗盘数据无开放接口

- 【官】抖店开放平台 FAQ「抖音电商的罗盘商品直播数据可以从哪里获取？」原文答复：「你好，电商罗盘接口未开放，不支持对接使用；当前仅支持在抖店后台查看。」（<https://op.jinritemai.com/docs/question-docs/96/4985>，页面更新时间 2026-08-06）
- 【官】抖店开放平台「会员中心API」里与人群相关的是 `/sms/*` 一族的圈包接口（`/sms/saveSecondPartyAudience` 页面注明「目前只支持罗盘人群（biz_source=1 resource_type=0）」）—— **是把罗盘人群包搬出来/推进去，不是读罗盘画像报表**。
- 【不】结论：罗盘侧画像只能人工导出（P2）。

### 3.5 云图 5A 资产无「查询」接口

- 【官】巨量营销 Scope 权限点清单（<https://open.oceanengine.com/labels/34/docs/1699352157034496>）中与云图相关的两条权限路径下，接口全集为：
  - 云图 100000010 → 人群包管理 200000020 → 人群包创建 300000014 → `/yuntu/audience_label/get/`（查询人群标签）
  - 云图品牌版工具 200000022 → 人群圈包工具 300000018 → `/yuntu/brand_info/get/`（获取品牌元信息）、`/yuntu/audience_label/create/`、`/yuntu/audience_label/delete/`
  - 另有 `/yuntu/audience_info/create|delete|get/`（创建/删除/查询人群包）
  - **合计 7 个接口，全部是「圈包 / 标签 / 品牌元信息」，没有 5A 资产规模、流转、报告类接口。**
- 【官】5A 在这套 API 里的形态是**圈包标签**：`yuntu/audienceAsset`（品牌5A）、`yuntu/audienceAssetSPU`（SPU5A），参数 `card_list` + `brand_id` + `industry_id`（+ `spu_ids`），时间窗「结束日期-开始日期必须<90天」（<https://open.oceanengine.com/labels/7/docs/1809087083519067>）。
- 【官】品牌报表里能看到 5A 的**单点结果**（A3 增量/成本），但那是「品牌广告2.0 报表」字段，不是「查 5A 资产」接口（<https://open.oceanengine.com/labels/7/docs/1817609898417187>）。
- 【推】不能据此断定「云图永远不给 5A 数值接口」：云图存在白名单制的营销科学数据合作通道，需向对接的营销科学运营确认是否有「5A 资产报告 API」。**要证实需要：云图品牌账号 + 营销科学侧书面确认 + 应用白名单开通记录。**

### 3.6 千川品牌报表「是否有 A1/A3/品牌资产字段」无法定论

- 【官-清单】接口存在：`/qianchuan/brand/report/ad/get/`、`/qianchuan/brand/report/advertiser/get/`，权限点「品牌广告数据 200000043」，与 `/brand/ma/*` 共 8 个只读接口（权限点清单页）。
- 【不-文档】这两个接口页在文档树（488 篇）与文档中心检索（`brand/report/ad`、`品牌广告计划`、`品牌广告数据`）中**都找不到**，无法抄录 `fields` 枚举。
- 【实】仓库 `docs/品牌竞价接口能力.md` 记录：`filtering.marketing_goal` 只接受 `ALL/LIVE_PROM_GOODS/VIDEO_PROM_GOODS`；`fields=["stat_cost"]` 可用；账户级需翻页求和；文中提到的「新增 A1/A3 人群」等指标**尚未逐项实测**。
- 【推】结论：不能写「千川品牌报表有/没有品牌5A」，只能说「接口存在、字段未公开、A1/A3 待实测」。验证方法见 §5 问题 2。

### 3.7 历史场次商品数据（>当天）不确定

- 【官】`product_list` 请求参数只有 `advertiser_id / room_id / fields / explain_status`，**无 date_time**；权限点名称为「获取今日直播数据」。
- 【官】`today_live/room/get` 的 `date_time` 是「开播日期」（必填，格式 2021-04-05），文档标题写「支持时间筛选范围内直播间列表」，但**未写可回溯天数**。
- 【推】因此「昨日 room_id 能否查 product_list」只能实测。同日替代路径：`report/today_live/room/data/get`（`data_topic=ROOM_PRODUCT_LIST`，带 `start_time/end_time`）——但该接口文档未写时间上限，且归属「今日直播数据」权限点。

---

## 4. 建议的数据获取路径与优先级

### P0 —— 现在就能做（纯千川开放平台，现有权限点覆盖，不改代码即可先验证）

1. **商品ID 当日维度**：`today_live/room/get(date_time=today)` → 逐 `room_id` 调 `product_list`，落「场次×商品」事实表（消耗/营销GMV/直接支付ROI/7天结算ROI/讲解次数/上架时间）。
   - 先做三件事：①验证 `product_list` 金额单位（与后台同刻对账）；②验证是否支持分页（文档自相矛盾）；③验证昨日 `room_id` 是否可查（历史性）。
2. **商品ID 历史维度（商品全域）**：`uni_promotion/data/get` `data_topic=SITE_PROMOTION_PRODUCT_PRODUCT`，先用 `config/get` 打印维度/指标/`query_limit`，确认商品ID字段名后再取数（180 天）。
3. **素材ID 维度**：直接复用仓库已验证的三个素材 topic + `custom/get` 的四个素材形态 topic（180 天）。
4. **场次ID 维度**：沿用 `dimension_data/room`（仓库已实现，注意「全 0 不当真实 0」的三态处理）。
5. **直播间人群（3 维）**：`today_live/room/user/get`，按 `action_event=ENTER/PAY` 各取一次，得到「进入人群 vs 成交人群」的 城市/性别/年龄 结构差异 —— 这是归因分析里**唯一可直接做一致性对照的人群数据**。
6. **素材内容吸引力**：`video_user_lose`（秒级流失）+ `material_attributes/list`（质量标签），用于「素材劝退点」诊断，注意它不是人群。
7. **人群包台账**：`audience_list/get` 拉人群包清单与 `audience_source`，用于回答「哪些人群资产已经进了千川、来自云图还是罗盘」。

### P1 —— 需要云图 / 罗盘 / 巨量营销应用（先申请权限、再实测）

1. **直播间 5 维人群画像**：巨量营销 `/v3.0/report/report/live_room/audience/portrait/get/`（PROVINCE/AGE/PLATFORM/CITY/GENDER + 观看/停留/互动）。
   - 前置：需要**巨量营销（AD）应用 + 对应权限点**，且账户要能访问该直播抖音号。参考仓库结论：千川应用调 v3 `report/live_room/analysis/get` 实测 40002，因此这条**必须换应用体系**，不能指望千川 token 直通。
2. **直播历史商品报表**：巨量营销 `/v3.0/report/live_room/product/get/`（权限清单「电商直播数据 40001」段下），补「>当天」的商品维度历史。
3. **直播间「内容引导」口径**：巨量营销 `/v3.0/report/live_room/analysis/get/`（`first_flow_category` = AD/BRAND/DOU/NATURAL，62 天上限），做「自然流量 vs 竞价流量」的场次结构对比。
4. **品牌 A3**：品牌广告2.0 报表 `scene_brand_yuntu_a3_increase` / `scene_brand_yuntu_cpa3`（需 AD 品牌账户 + 品牌广告权限点）。
5. **云图圈包（人群资产用起来）**：白名单 + 品牌方授权 + 云图应用勾选权限点后，用 `yuntu/audienceAsset`（5A）或 `yuntu/audienceAssetSPU`（SPU5A）圈包 → 推送千川（`qianchuan/audience/push`）→ 用 `audience_list/get` 核对到账。

### P2 —— 只能人工导出 / 后台看

1. **抖音电商罗盘**：画像与直播/商品复盘数据，官方明确无开放接口 → 后台导出（CSV/截图）后入库。
2. **云图 5A 资产报告**：资产规模、流转、行业对比等报表 → 云图后台导出（除非营销科学开通 5A 数据 API，见 §5 问题 4）。
3. **商品用户画像**：目前无任何开放来源，唯一现实路径是「罗盘/云图人工导出 + 商品维度成交数据」拼装。
4. **素材人群画像**：同上；若素材来自星图达人，可考虑星图「订单投后受众报表」（仅星图订单维度）。

---

## 5. 待用户/业务确认的问题

1. **「商品维度」在直播全域下要不要历史？** 若只要当日，`product_list` 够用（P0）；若要 180 天，必须走巨量营销 `/report/live_room/product/get/`（P1，需新应用）或接受「商品全域 topic 只有商品全域计划、不含直播间商品」这一事实。请业务明确：直播场次的商品归因，时间窗是「当天」还是「180 天」。
2. **千川品牌报表要不要现在去实测 `fields` 枚举？** 需要一个有品牌广告数据的广告主 + 品牌广告数据权限点，逐项试 `fields`，确认是否真有「新增 A1/A3」类字段。没有这个前置，报告里不能写「千川品牌报表有品牌 5A」。
3. **是否愿意为「直播间 5 维画像 + 历史商品报表」新开巨量营销应用？** 这是把 3 维扩到 5 维、并拿到历史商品数据的唯一官方路径；涉及新应用审核、新权限点与账户授权范围。
4. **云图 5A 数值能否通过营销科学白名单拿到 API？** 需要品牌方（或服务商）与营销科学运营书面确认；在此之前 5A 只能「用来圈人」或「人工导出」。
5. **「三类画像一致」的判定标准是什么？** 建议先定义可算的指标，例如：直播间 `PAY` 人群与 `ENTER` 人群的 年龄/性别 分布差异（JS 散度或占比差）、商品价格带与成交人群年龄段的对应关系、素材秒级流失拐点与商品讲解时点的对齐。否则「一致」无法验收。
6. **`product_list` 的金额口径**：`live_cost_per_product` 是消耗，但文档未写单位与是否含优惠券/退款；`live_pay_order_gmv_alias`（累积GMV）与 `luban_live_pay_order_gmv`（营销GMV）必须区分，不能相加。需要一个场次与千川后台「商品」页同刻对账。
7. **`today_live_v2/room/user/get` 是否新增了维度？** 权限点清单有该接口、文档中心无页面。若 v2 补了兴趣/消费力，会直接改变 P0 的人群能力边界，值得第一时间实测。

---

## 6. 与仓库现有契约的交叉引用（只读，未改代码）

| 仓库位置 | 与本报告一致的结论 |
|---|---|
| `docs/implementation.md` §5「直播场次指标口径（room 维度）」 | 场次发现 `today_live/room/get`（`date_time` 支持历史）+ `room/detail/get`；场次指标用 `dimension_data/room`；v3 `report/live_room/analysis/get` 属巨量引擎接口、千川应用 40002 已停用 —— 与 §3.1、§4-P1 一致 |
| `docs/implementation.md` §4.1.1 | `uni_promotion/data/get` 字段与单位（金额元、比率 unit=10）—— 本报告 §2.1 沿用 |
| `docs/品牌竞价接口能力.md` | 千川品牌只有 8 个只读接口、无创建；`marketing_goal` 只接受三值；品牌计划只能查不能建 —— 本报告 §2.3 沿用 |
| `backend/app/services/material_board_service.py` 文件头 | 素材三 topic 的维度/指标/单位陷阱（画面主题金额为分）—— 本报告 §2.1 的【实】来源 |
| `backend/app/datasource/qianchuan.py` `BRAND_REPORT_PATH` 等常量 | 千川侧已对接的接口集合，无任何人群/画像接口 |
