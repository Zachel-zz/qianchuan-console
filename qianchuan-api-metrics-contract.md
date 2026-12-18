# 千川接口与指标口径契约（v1.1 · 乘方主线）

> 核实日期：2026-12-19　|　适用仓库：qianchuan-console（master）　|　核实人：千川数据口径工程师
> 用途：供业务产品设计师核实、完善规划与现状评估；结论摘要可直接粘贴进项目记忆。
>
> **v1.1 变更（2026-12-19 第二轮核实）**
> 1. 业务前提变更：所有千川账户已切乘方，全域后续下线 → 文档主线改为**乘方优先**，全域降为兼容项（§0.1 / §0.2 / §2.8）。
> 2. 本轮改用**本机浏览器（已登录/可见官方页面）逐页取正文 + 复制全文**核对，补齐 v1.0 §1.4 的部分缺口（D1 权限点全表、旧 `report/uni_promotion/get`、素材四个接口、`report/live/get`、乘方创编接口）。
> 3. 仍无法核实：`report/uni_promotion/config/get` 的**实际返回**（需 Access-Token，本机无凭证）、`report/today_live/*` 系列、`material/ad/get` 之外的部分写接口字段细节。见 §1.4。
>
> **证据标记（全文强制）**
> `【官】` 官方文档原文，附链接与原文关键句；`【实】` 仓库代码注释中记录的接口实测（附文件:行）；
> `【档】` 官方文档存在但本项目未实测；`【推】` 推断且无接口字段支撑（必须写明还需要什么证据）；
> `【不】` 明确不可获取。
>
> **禁止用法**：本文任何「推断」条目不得升级为结论；不得用「非视频差额 / 总消耗减明细」等间接指标反推
> 直接成交、间接成交、SKU 归属后再当口径输出。

---

## 0. 结论摘要（可直接粘贴进项目记忆）

### 0.1 乘方现状（主线：所有账户已切乘方）

1. **乘方出价只支持净成交**：`overall_live/create` 的 `deep_external_action` 默认 `AD_CONVERT_TYPE_LIVE_PURE_PAY_ROI`（净成交ROI），文档原文「**乘方仅支持净成交**」。【官】[新建乘方直播投放计划](https://open.oceanengine.com/docs/1871954016096256)　→ 乘方主指标必须是净成交族（`total_prepay_and_pay_settle_overall_roi2_1h` / `total_order_settle_amount_for_roi2_1h`），**不得用整体支付ROI替代或并列同名**。
2. **乘方取数主题（官方中文名）**：`OVERALL_ROI_LIVE_AWEME`＝乘方直播间-抖音号数据、`OVERALL_ROI_PRODUCT_PROJECT`＝乘方商品-计划数据、`OVERALL_ROI_PRODUCT_PRODUCT`＝乘方商品-商品数据、`OVERALL_ROI_LIVE_MATERIAL_VIDEO`＝乘方直播间-素材、`OVERALL_ROI_LIVE_MATERIAL_LIVE`＝乘方直播间-直播间画面。【官】[获取千川数据报表数据](https://open.oceanengine.com/docs/1823297941140569)
3. **`data_period` 三态**：`ALL_DATA`（整体，默认）/`OVER_ALL_DATA`（乘方期间）/`UNI_DATA`（全域期间），**仅乘方主题可传**。仓库当前不传＝整体数据；必须在取数层显式化并落库（§5-P0-2）。【官】同上 + `uni_promotion/list` 同名字段
4. **乘方创编权限点独立**：`投放管理-千川-乘方-投放管理`（代表值 **200000064**），覆盖 `overall_video/*`、`overall_live/*`、`overall/suggest/roi/get`、`overall_aweme/list`、`overall_star_product/get`。【官】[权限点与接口关系](https://open.oceanengine.com/labels/12/docs/1699625068225550)
5. **例外**：「全域计划升级为乘方计划」`ad/overall_marketing/update` 挂的是 `投放管理-PC全域投放管理`（**21010000**），不是 200000064；入参 `advertiser_id` + `ad_id_list[{ad_id, roi2_goal(综合ROI，必填)}]`。【官】[全域计划升级为乘方计划](https://open.oceanengine.com/docs/1866761206705753)
6. **乘方创编的官方硬限制**：暂不支持通过 API 创建「乘方放量投放计划」；**达人ADV 不支持乘方相关操作**；商品乘方用 `product_ids` + `multi_product_creative_list`（有号必须传 `aweme_uid`，无号商家用 `no_aweme_id=true` 投商城）；直播乘方用 `deep_external_action` + `overall_cost_items` + `programmatic_creative_media_list`。【官】[新建乘方商品投放计划](https://open.oceanengine.com/docs/1872485038037385)、D-1871954016096256
7. **成本项开关会改变"消耗"外延**：`star_task_material_switch`（星选素材）、`alliance_commision_switch`（达人带货佣金优化，仅 `VIDEO_PROM_GOODS` 且有号）、`enable_aigc_creative`（AIGC 动态创意）。开启佣金优化后，`stat_cost_for_overall_roi2`（综合成本含佣金）与纯投放消耗不再等值 → 展示"消耗"必须标明是否含佣金。【官】同上
8. **仓库现状**：账户级、素材小时、商品计划三个维度都已按乘方主题取数，且账户 1721805372122123 在 11-05~11-11 的 10 项基准与后台对账一致。【实】`docs/implementation.md:108`、`qianchuan.py:153-161`、`material_board_service.py:53-55`

### 0.2 全域（SITE_PROMOTION_*）兼容与下线影响

1. 全域主题（`SITE_PROMOTION_PRODUCT_AD/PRODUCT/POST_ASSIST_TASK`、`SITE_PROMOTION_POST_DATA_LIVE/VIDEO/OTHER/TITLE`、`SITE_PROMOTION_PRODUCT_POST_DATA_*`）在 `data/get` 文档里仍然存在，但**仓库一处都未使用**（全仓仅出现 `OVERALL_ROI_*`）。→ 主题下线对现有取数无直接影响。【官】D-1823297941140569；【实】§2.8 依赖清单
2. 真正依赖"全域"的是三处入口：① `uni_promotion/list` **默认 `UNI_PROJECT`**（不传 `adlab_scene` 只返回全域计划）；② 商品计划创建走 `uni_aweme/ad/create`（全域商品写接口）；③ 计划升级走 `ad/overall_marketing/update`（全域→乘方，升级是剪切迁移）。
3. 全域期间的历史数据不会随下线消失（升级已把数据迁到乘方计划下），但 `data_period=UNI_DATA` 分区可能先停止返回 → 需要监控 + 冻结快照。
4. **任何新代码禁止再依赖默认值**：`uni_promotion/list` 必须显式传 `adlab_scene`；报表必须显式传 `data_period`。
5. 下线影响逐项清单见 §2.8。

---

### 0.3 通用口径（乘方/全域共用；v1.0 条目保留，编号 A–G）

**A. 接口族与覆盖**

1. 千川报表存在**两套互不等价的接口族**：标准推广（`report/ad/get`、`report/advertiser/get`、`report/material/get`、`report/ad/material/get`）与全域/乘方（`report/uni_promotion/*`、`uni_promotion/*`）。【官】`report/ad/get` 的 RDS 名称是「千川**标准投放**计划报表」，字段是「直接成交金额 / 直接支付ROI」体系（[获取计划数据](https://open.oceanengine.com/labels/12/docs/1697466415173644)）。
2. 官方**未在任何已核实文档中写明**「标准推广接口不覆盖乘方/全域」。这条目前只有仓库实测与命名差异支撑，属**待实测确认**（见 §5-P1-1）。
3. 全域/乘方的取数与写操作都在 `uni_promotion/*` 与 `report/uni_promotion/*` 下；权限点分三处：报表 `数据报表-数据报表-获取全域投放数据`(22100600)、计划管理 `投放管理-PC全域投放管理`(21010000)、乘方写 `千川-乘方-投放管理`(200000064)；调控任务另属 `工具-全域计划调控工具`。【官】[权限点与接口关系](https://open.oceanengine.com/labels/12/docs/1699625068225550)、[创建调控任务](https://open.oceanengine.com/docs/1825827435645963)
4. 权限点传**一级大类即覆盖其下二级**；同时传一级与二级时以一级为准。【官】权限点文档开头原文。

**B. data_topic 命名陷阱（最高优先级）**

5. `OVERALL_ROI_*` 在官方文档里的中文名是**乘方**，不是全域：`OVERALL_ROI_LIVE_AWEME`=乘方直播间-抖音号数据、`OVERALL_ROI_PRODUCT_PROJECT`=乘方商品-计划数据；`SITE_PROMOTION_*` 才是**全域**（商品全域/直播全域投放-素材）。【官】[获取千川数据报表数据](https://open.oceanengine.com/docs/1823297941140569) data_topic 枚举原文。
6. 仓库 `promotion_scope=live/product` 绑定的是 `OVERALL_ROI_LIVE_AWEME` / `OVERALL_ROI_PRODUCT_PROJECT`（乘方主题），代码与 `docs/implementation.md` 却把它称作「直播全域/商品全域」。**名字是全域、接口是乘方**，对外文案必须改口径或改注释。【实】`backend/app/datasource/qianchuan.py:153-161`
7. 乘方主题支持 `data_period`：`ALL_DATA`（默认，整体）/`OVER_ALL_DATA`（乘方期间）/`UNI_DATA`（全域期间），**仅乘方 data_topic 可传**。仓库当前不传 → 取默认「整体数据」。【官】同上文档 data_period 原文；【推】平台对未传参数的默认行为按文档「默认值」执行，需一次带/不带 `data_period` 的同日对比实测证实。
8. 乘方手册口径：乘方期间**只展示综合营销ROI**，全域期间**只展示支付ROI/净成交ROI**，整体数据**不展示任何ROI**（两阶段算法不同，合并无意义）。因此「默认 ALL_DATA 且直接读 ROI 字段」存在口径风险，必须显式定 `data_period` 并在界面标注。【实】`docs/千川乘方与全店托管业务规则.md:87-99`（该文自身标注为手册原文整理）

**C. 时间窗**

9. 「180 天」不是全局常量，而是**按 data_topic 由 `report/uni_promotion/config/get` 返回的 `query_limit.max_day`**（官方原文：「为180代表最大可以查距今180天的数据」），并配 `max_day_by_day`（分日跨度）、`max_day_by_hour`（分时跨度）、`earliest_day`。【官】[可用维度和指标](https://open.oceanengine.com/labels/12/docs/1823296280645708)
10. 标准推广报表的 180 天有**两条独立限制**：起始日不得早于「今日−180」；且 `end−start` 跨度在无粒度时 ≤180 天、`TIME_GRANULARITY_DAILY` ≤30 天、`TIME_GRANULARITY_HOURLY` ≤7 天。【官】[获取计划数据](https://open.oceanengine.com/labels/12/docs/1697466415173644)、[获取投放账户数据](https://open.oceanengine.com/docs/1697466393573376)、[获取素材数据](https://open.oceanengine.com/labels/12/docs/1745207002572807)
11. `uni_promotion/list` 也是 180 天：`start_time`/`end_time` 必填，「仅支持查询近180天以内的数据」，跨度 ≤180 天。【官】[获取千川投放计划列表](https://open.oceanengine.com/labels/12/docs/1771195810853899)
12. **「更早场次可用 v3 补消耗与互动」不成立**：`v3.0/report/live_room/analysis/get` 官方写明「最大时间范围为62天」，且其字段清单只有消耗（`std_ad_cost_amount_td`）、观看/进入率/PCU/停留等，**未见 GMV/ROI 字段**。【官】[直播间分析报表【新】](https://open.oceanengine.com/labels/7/docs/1844117189152843)
13. 仓库**没有调用任何官方「场次成交」接口**：场次由直播状态事件 + 5 分钟账户快照差分在本地切分，`session_id` 本地生成。【实】`backend/app/services/m0_service.py:1-10`、`docs/...` 同源实现

**D. 计划/商品/托管**

14. `uni_promotion/list` 有 `adlab_scene`：`UNI_PROJECT`（全域，**默认**）/ `OVERALL_PROJECT`（乘方）；不传只会拿到全域计划。【官】同上第 11 条文档请求参数原文。
15. 「`uni_promotion/list` 不返回全店托管计划」**官方文档未写明**，仅仓库实测与实现结论：托管计划与商品必须从报表 `ad_id` 维度取计划号，再走 `uni_promotion/promshop/product/get`；该接口**不返回计划名**。【实】`backend/app/services/product_catalog_service.py:1059-1064, 1185-1212`
16. `promshop/product/get` 必填 `advertiser_id/ad_id/start_date/end_date/fields`，可选 `ad_product_block_status_list`(0未排除/1手动排除/2系统排除)、`order_type`、`order_field`（必须在 fields 内）、`page/page_size`(10/20/50/100)。【官】[获取全店托管计划下商品列表](https://open.oceanengine.com/labels/12/docs/1870062108453964)
17. 官方字段清单中商品主键只有 `product_id`（商品ID），**没有任何 SKU / 规格字段**；仓库 M0 亦记录「当前千川/罗盘数据里没有任何 SKU 字段，dim_sku_version 行数为 0」。【官】同上 `product_info` 字段；【实】`backend/app/models/m0.py:117-121`、`backend/app/services/m0_service.py:1006-1014`

**E. 指标语义**

18. `roi` / `pay_roi` / `refund_rate` 三个口径**分子分母都不同，禁止互换、禁止互推**：
    `roi`=`total_prepay_and_pay_settle_overall_roi2_1h`（净成交综合ROI）；
    `pay_roi`=`total_prepay_and_pay_order_roi2`（整体支付ROI）；
    `refund_rate`=1h 退款金额 ÷ 整体成交金额 ×100（自算）。【实】`backend/app/datasource/qianchuan.py:1973-1981`、`backend/app/core/metric_fields.py:11-21`
19. 官方给 `total_prepay_and_pay_settle_roi2_1h` 的中文名是「净成交 ROI」，`total_prepay_and_pay_order_roi2` 是「整体支付ROI」，`total_refund_order_gmv_for_roi2_1h_rate` 是「1 小时内退款率」；**官方未在已核实清单中给出 `*_overall_roi2_*` 的中文名**，「综合（含达人佣金）」语义来自乘方手册与仓库对账。【官】[promshop/product/get](https://open.oceanengine.com/labels/12/docs/1870062108453964) 字段表；【实】`docs/implementation.md:108`
20. 官方 `total_refund_order_gmv_for_roi2_1h_rate` 在**素材/账户维度实测恒为 0**，故退款率一律自算；不得把「字段为 0」读成「零退款」。【实】`qianchuan.py:1973`、`material_board_service.py:18-19`、`live_board_service.py:7`
21. 同一字段在不同 data_topic 下**单位可能不同**：`OVERALL_ROI_LIVE_MATERIAL_LIVE` 的 `total_pay_order_gmv_include_coupon_for_roi2` 实测为「分」（放大 100 倍），必须改用 `*_fork` 字段；`material_id` 可能返回 `"-"`。【实】`material_board_service.py:20-26, 74-85`
22. 全域/乘方字段族是「整体 + 净成交」：`total_pay_order_gmv_for_roi2`（用户实际支付）、`total_pay_order_gmv_include_coupon_for_roi2`（整体成交含券）、`total_order_settle_amount_for_roi2_1h`（净成交）、`total_order_real_settle_amount_for_roi2_1h`（用户实际支付净成交）。**只有 1h 净成交口径**，仓库明确「界面不得出现 24 小时净成交」。【官】同上字段表；【实】`material_board_service.py:16-17`

**F. 直接/间接成交**

23. 全域/乘方的官方字段清单里**没有直接/间接成交拆分字段**（只有整体/净成交）；标准推广 `report/ad/get` 才有「直接成交金额 `pay_order_amount` / 直接下单金额 / 直接支付ROI」等「直接」命名。【官】`promshop/product/get` 字段表 + `report/ad/get` 字段表
24. 「推商品计划素材产生的消耗与成交即直接成交」是**业务约定，不是接口字段**，必须在界面注明「按业务约定归入直接成交」，不得表述为平台直接成交口径。【实】`backend/app/services/catalog_library_service.py:5`、`docs/千川盯盘台AI升级_第一批落地实施方案.md:96`（原文标 ⚠️ 部分）

**G. 三视图与三态**

25. 直播视图 / 商品视图 / 合计视图**必须分开**：直播与商品是两个不同 data_topic、两套计划集合；「合计」只在查询期相加，不落库（库表唯一键含 `promotion_scope`，相加必双计）。【实】`docs/implementation.md:16-21`、`backend/app/services/dashboard_service.py:34-40`
26. 合计视图的「消耗」= 乘方直播+乘方商品+品牌投放消耗；但品牌侧只有 `stat_cost` 可用、无成交，**ROI 分母不含品牌消耗**，所以合计视图的「消耗」与「ROI」外延不一致，界面必须显式标注。【实】`dashboard_service.py:6-16`、`docs/品牌竞价接口能力.md:60`
27. 三态必须严格区分且互不替代：`permission_denied`（code=40002）、`empty`（code=0 且 rows 为空）、`zero_cost`（code=0 且 rows 非空但消耗合计为 0），另有 `error`（网络/限流/其它码）。【实】`backend/app/datasource/base.py:19-24`、`qianchuan.py:245-277`
28. 字段缺失一律 `NULL` + 前端「— / 接口未返回，不可用」，**禁止用 0 顶替**；`build_alerts` 仅在 `roi` 非 NULL 时产 `roi_low`。【实】`docs/implementation.md:51,135`、`frontend/src/utils/format.js:57-58`

---

## 1. 核实范围、方法与证据分级

### 1.1 官方文档核实情况

| # | 文档 | 链接 | 抓取结果 |
|---|---|---|---|
| D1 | 权限点与接口关系（入门指南） | https://open.oceanengine.com/labels/12/docs/1699625068225550 | **v1.1 已取全表**：7 个一级类目（千川账户管理 20000000 / 投放管理 21000000 / 数据报表 22000000 / 素材管理 23000000 / 工具 24000000 / 资金与流水查询 25000000 / 随心推投放 26000000）及其二级/三级代表值已逐行核对 |
| D2 | 获取千川数据报表数据（`report/uni_promotion/data/get`） | https://open.oceanengine.com/docs/1823297941140569 | **完整取到**（请求参数、应答结构、错误码 400153） |
| D3 | 获取千川数据报表-可用维度和指标（`report/uni_promotion/config/get`） | https://open.oceanengine.com/labels/12/docs/1823296280645708 | 取到请求参数与应答结构（含 `query_limit.max_day/max_day_by_day/max_day_by_hour`、`unit` 枚举）；**具体 topic 的指标/维度清单是运行时动态返回，文档不枚举，本次无法离线核实** |
| D4 | 获取投放计划数据（`report/ad/get`） | https://open.oceanengine.com/labels/12/docs/1697466415173644 | 取到权限点、时间限制、`filtering` 参数、部分返回字段（直接成交体系） |
| D5 | 获取投放账户数据（`report/advertiser/get`） | https://open.oceanengine.com/docs/1697466393573376 | 仅取到时间限制片段（搜索摘要级），字段表未逐项核实 |
| D6 | 获取素材数据（`report/material/get`） | https://open.oceanengine.com/labels/12/docs/1745207002572807 | 取到时间限制（180 天）+ `material_type` 枚举片段；完整字段表未核实 |
| D7 | 获取千川投放计划列表（`uni_promotion/list`） | https://open.oceanengine.com/labels/12/docs/1771195810853899 | 取到权限点、时间限制、`adlab_scene`、`data_period`、`status` 枚举 |
| D8 | 获取全店托管计划下商品列表（`promshop/product/get`） | https://open.oceanengine.com/labels/12/docs/1870062108453964 | **完整取到**（参数 + 全量返回字段 + 中文名 + 单位） |
| D9 | 获取全域投放直播间维度数据 | https://open.oceanengine.com/labels/12/docs/1786235355858947 | 仅摘要级：权限点 + 请求地址 + 180 天限制片段 |
| D10 | 获取全域投放抖音号维度数据 | https://open.oceanengine.com/labels/12/docs/1786236031165513 | 仅摘要级：部分字段名（`stat_cost`、`total_prepay_and_pay_order_roi2` 等） |
| D11 | 获取全域投放账户维度数据（旧 `report/uni_promotion/get`） | https://open.oceanengine.com/labels/12/docs/1770675169146947 | 仅摘要级：请求地址 + 权限点；**字段表未取到** |
| D12 | 直播间分析报表【新】（`v3.0/report/live_room/analysis/get`） | https://open.oceanengine.com/labels/7/docs/1844117189152843 | 取到数据范围（2020-07-01 起、次日凌晨产出、**最大 62 天**）、权限点、字段片段 |
| D13 | 获取今日直播数据（`report/live/get`） | https://open.oceanengine.com/docs/1763406675800128 | 仅摘要级：权限点 + 定位 |
| D14 | 获取账户余额（`account/balance/get`） | https://open.oceanengine.com/docs/1783322092364800 | 取到权限点「资金与流水查询-账户钱包-查询账户钱包」+ 请求地址 |
| D15 | 创建调控任务 / 修改调控状态 / 修改投放时长 | https://open.oceanengine.com/docs/1825827435645963 · https://open.oceanengine.com/docs/1825827367287017 · https://open.oceanengine.com/docs/1848754090824768 | 取到权限点「工具-全域计划调控工具」+ 请求地址 |
| D16 | 获取全域投放计划下素材（`uni_promotion/ad/material/get`） | https://open.oceanengine.com/labels/12/docs/1804363488115850 | 仅摘要级：权限点「投放管理-PC全域投放管理」+ RDS 名 |
| D17 | 获取计划素材（`material/ad/get`）/ 获取计划（`ad/get`）/ 账户下素材列表和数据 | https://open.oceanengine.com/labels/12/docs/1816411517288523 · https://open.oceanengine.com/labels/12/docs/1697467544882191 · https://open.oceanengine.com/labels/12/docs/1810701753348235 | 仅摘要级：权限点「投放管理-素材管理-获取计划素材」「投放管理-计划管理-获取计划」 |

| D18 | 新建乘方商品投放计划（`overall_video/create`） | https://open.oceanengine.com/docs/1872485038037385 | **v1.1 正文已取到**：权限点「千川-乘方-投放管理」、两条硬限制、顶层与创意参数 |
| D19 | 新建乘方直播投放计划（`overall_live/create`） | https://open.oceanengine.com/docs/1871954016096256 | **v1.1 正文已取到**：含 `deep_external_action`「乘方仅支持净成交」原文 |
| D20 | 全域计划升级为乘方计划（`ad/overall_marketing/update`） | https://open.oceanengine.com/docs/1866761206705753 | **v1.1 正文已取到**（整页 4 个参数，权限点属 PC全域投放管理） |
| D21 | 获取素材数据（`report/material/get`） | https://open.oceanengine.com/labels/12/docs/1745207002572807 | **v1.1 正文已取到**：180 天双限制、filtering 全枚举、字段表（直接成交体系） |
| D22 | 获取计划素材（`material/ad/get`） | https://open.oceanengine.com/labels/12/docs/1816411517288523 | **v1.1 正文已取到**：素材→计划，`material_id` 必填，180 天 |
| D23 | 获取账户下素材列表和数据（`material/get`） | https://open.oceanengine.com/labels/12/docs/1810701753348235 | **v1.1 正文已取到**：参数全枚举、`ad_material_infos` 结构、指标（含 7 日间接成交字段） |
| D24 | 获取今日直播数据（`report/live/get`） | https://open.oceanengine.com/docs/1763406675800128 | **v1.1 正文已取到**：单日窗口、`aweme_id` 必填、金额单位「千分之一分」 |
| D25 | 获取全域投放数据（旧 `report/uni_promotion/get`） | https://open.oceanengine.com/labels/12/docs/1770675169146947 | **v1.1 正文已取到**：参数 6 个、**无分页**、**全文无「天」/180 限制**、字段表 9 个指标 |

### 1.2 仓库核对范围

- 口径文档：`docs/implementation.md`、`docs/千川乘方与全店托管业务规则.md`、`docs/品牌竞价接口能力.md`、`docs/商品计划新建接口与选品梳理.md`、`docs/千川盯盘台AI升级_第一批落地实施方案.md`
- 适配层：`backend/app/datasource/qianchuan.py`（2.2k 行）、`base.py`、`factory.py`
- 同步与聚合：`services/sync_service.py`、`dashboard_service.py`、`material_board_service.py`、`product_catalog_service.py`、`catalog_library_service.py`、`material_pool_service.py`、`live_board_service.py`、`live_snapshot_service.py`、`m0_service.py`
- 前端口径呈现：`frontend/src/constants/index.js`、`frontend/src/utils/format.js`、`components/dashboard/*`

### 1.3 证据分级定义

| 标记 | 含义 | 使用要求 |
|---|---|---|
| 【官】 | 官方文档原文或原文字段名 | 可作结论；引用时必须带链接 |
| 【实】 | 仓库代码/注释中记录的**真实账户实测**或对账结果 | 可作结论，但需注明账户号、日期（若注释有） |
| 【档】 | 文档存在、本项目未实测 | 只能描述「文档声称」，不得描述「我们可用」 |
| 【推】 | 无字段支撑的推断 | 必须写「需要的证据」；不得进入对外口径、不得进产品需求验收 |
| 【不】 | 明确不可获取 | 界面置灰/标注，不留「以后再说」的模糊态 |

### 1.4 本次未能核实（如实记录）

1. ~~**D1 权限点表被截断**~~ → **v1.1 已补齐**：浏览器取到全表（含 工具 24000000 / 资金与流水查询 25000000 / 随心推投放 26000000 及各三级代表值），见 §2.5、§2.6。
2. **D3 各 data_topic 的可用指标全量清单**：官方文档不枚举，只能运行时调用 `config/get`。本轮**仍未能取到实际返回**——需要 Access-Token（本机浏览器未登录开发者后台，仓库无 `.env` 凭证）。因此「某字段某主题是否返回」一律按「已实测/未实测」区分，不做「应该支持」的判断。
3. ~~**D11 旧全域接口字段表未取到**~~ → **v1.1 已取到全文**：该接口字段表只有 9 个指标（整体消耗/整体支付ROI/用户实际支付金额/整体成交订单数/整体成交订单成本/整体预售订单数/整体预售订单金额/未完结预售预估/优惠券金额/平台补贴/整体成交金额），**没有净成交、退款、结算字段**，参数也没有 `page/page_size`，全文无 180 天限制 → 仓库「净成交/退款静默返回空」的根因即"传了该接口未定义的 fields"。
4. ~~**素材四个接口未逐页核实**~~ → **v1.1 已取到 `report/material/get`、`material/ad/get`、`material/get` 正文**（参数+字段+时间限制，见 §2.2）；`report/ad/material/get` 仍未取正文，保持「未核实」。
5. **直播大屏系列（`today_live/room/get`、`report/today_live/room/data/get`、`report/today_live/get`）** 的字段与限制**仍未核实**；仓库也未调用。本轮只补齐了 `report/live/get`（今日直播单日数据）正文。
6. 官方文档站点为前端渲染页，直连 HTML 只有壳（1.6KB），正文需渲染后获取。v1.1 采用「本机 Chrome 打开 → Ctrl+A/C 复制全文 → 按标记截取」的方式，**取到的是页面正文原文**，不再是摘要级；凡页面里没有的，本文标注「页面未写」，不等于「平台不支持」。
7. **`config/get` 的实际 metrics/dimensions/query_limit 仍未核实**（阻塞项）：需要一次带 Access-Token 的真实调用。拿到后应回填 §3.2 的官方中文名/单位与各 topic 的 `max_day`。

---

## 2. 接口清单

> 状态列：✅已验证可获取（仓库真实调用过）／📄文档存在但未实测／⛔不可获取。
> 权限点数值为官方代表值；「-」表示该接口未在已抓取片段中出现。

### 2.1 报表域（数据报表 22000000 / 数据报表 22100000）

| 接口 | 名称 / 用途 | 关键入参与字段 | 返回核心指标 | 权限点 | 覆盖范围 | 明确不支持 | 状态 |
|---|---|---|---|---|---|---|---|
| `/open_api/v1.0/qianchuan/report/uni_promotion/data/get/` | 获取千川数据报表数据（全域/乘方统一取数入口） | 必填 `advertiser_id`、`data_topic`、`dimensions`、`metrics`、`filters`(field/operator=7/values)、`start_time`/`end_time`(`yyyy-MM-dd HH:mm:ss`)、`order_by`(type 1升2降, field 必须在 metrics|dimensions 内)；可选 `page`/`page_size`(10/20/50/100/200)、`data_period`(仅乘方主题) | 由 metrics 决定：消耗/整体成交/整体订单/整体支付ROI/净成交金额/净成交单/净成交ROI/退款额/退款单/退款率等 | 数据报表-数据报表-获取全域投放数据 **22100600** | 乘方 7 个主题 + 全域 11 个主题 + 图文素材主题；账户/计划/商品/素材/抖音号/直播间画面维度 | 无直接/间接成交拆分；无 SKU；无分钟粒度（实测 13 个候选维度全 40000）；文档未列 24h 净结算字段 | ✅（账户汇总、素材小时、商品计划 ad_id 均实测） |
| `/open_api/v1.0/qianchuan/report/uni_promotion/config/get/` | 获取全域数据-可用指标和维度（**字段自检闸门**） | 必填 `advertiser_id`、`data_topics[]` | 每个 topic 的 `dimensions[]`（含 `is_required`/`exclusion_dims`）、`metrics[]`（含 `unit` 0无/1千分之一分/2分/3元/4个/10百分比、`sort_able`、`exclusion_dims`）、`filters[]`、`query_limit{max_dimension_limit, max_day, earliest_day, max_day_by_day, max_day_by_hour}` | 同上 22100600 | 全部全域/乘方主题 | - | 📄（仓库未接入；**建议作为接真与回归的第一道校验**） |
| `/open_api/v1.0/qianchuan/report/uni_promotion/get/` | 获取全域投放数据（**旧**，账户维度） | 账户 + 时间窗（摘要级） | 消耗/成交等基础字段；净成交/退款/结算类字段实测「静默空」 | 数据报表-数据报表-获取全域投放数据 **22100600** | 全域账户维度 | 仓库结论：净成交、退款、结算类不可信 | ✅（能取消耗；成交类实测为空 → 已弃用） |
| `/open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/author/get/` | 获取全域投放抖音号维度数据 | 账户 + 抖音号 + `start_time`（不得早于今日−180）+ `end_time` | `stat_cost`、`total_prepay_and_pay_order_roi2`、`total_pay_order_gmv_for_roi2`、`total_pay_order_count_for_roi2` 等 | 同上 22100600 | 抖音号维度 | 摘要级未见直接/间接 | 📄 |
| `/open_api/v1.0/qianchuan/report/uni_promotion/dimension_data/room/get/` | 获取全域投放（分维度）直播间数据 | 必填 `advertiser_id`、`room_id`，`start_time` 不得早于今日−180 | 同族指标（未取到完整字段表） | 同上 22100600 | 直播间维度 | - | 📄 |
| `/open_api/v1.0/qianchuan/report/ad/get/` | 获取投放计划数据（**标准推广**） | 必填 `advertiser_id`、`start_date`(≥今日−180)、`end_date`、`fields`、`filtering`（含 `marketing_goal` 必填 VIDEO/LIVE/ALL）；跨度：无粒度≤180、日≤30、小时≤7；`ad_ids` 最多 100 | `stat_cost`、`pay_order_amount`(直接成交金额)、`pay_order_count`(直接成交订单数)、`prepay_and_pay_order_roi`(直接支付ROI)、展示/点击/CTR 等 | 数据报表-数据报表-获取计划数据 **22101100** | 标准推广计划；RDS 名为「千川标准投放计划报表」 | 官方文档**未**写不支持全域/乘方（见 §5-P1-1） | 📄（仓库未调用） |
| `/open_api/v1.0/qianchuan/report/advertiser/get/` | 获取投放账户数据 | `start_date` 不得早于今日−180；跨度≤180（无粒度）/≤30（DAILY） | 账户级消耗/成交/ROI 等 | 数据报表-数据报表-获取投放账户数据 **22101000** | 标准推广账户汇总 | 仓库实测：对已迁乘方的 5 个账户**返回全零** | ✅（实测为全零 → 已弃用） |
| `/open_api/v1.0/qianchuan/report/material/get/` | 获取素材维度数据 | `material_type`(video/image/carousel)、时间窗（≤180 天，起始≥今日−180）、`fields` | 素材级消耗/展示/点击/成交（金额单位元） | 数据报表-数据报表-获取素材报表 **22100100** | 标准推广素材 | 是否覆盖乘方素材未实测 | 📄 |
| `/open_api/v1.0/qianchuan/report/ad/material/get/` | 获取计划下素材数据 | 计划 + 时间 + fields | 计划×素材维度指标 | 同上 **22100100** | 标准推广 | 同上 | 📄 |
| `/open_api/v1.0/qianchuan/report/live/get/`、`report/today_live/room/data/get/`、`report/today_live/get/` | 今日直播数据/直播大屏 | 账户 + 直播间 + 时间 | 直播整体数据（自然+营销） | 数据报表-数据报表-获取今日直播数据 **22100400** | 今日直播 | 历史场次不覆盖（仅今日） | 📄（仓库未调用） |
| `/open_api/v3.0/report/live_room/analysis/get/` | 直播间分析报表【新】 | `advertiser_id`、`start_time`/`end_time`（天级、0 点起）、`fields`、`filtering`(room_ids ≤100)；**最大 62 天** | `std_ad_cost_amount_td`(消耗)、整体观看数/进入率/PCU/停留、组件点击等 | 数据报表-电商直播数据 | 2020-07-01 之后；**次日凌晨产出** | **无 GMV/ROI**（已取字段片段内未见） | 📄 |
| `/open_api/v1.0/qianchuan/report/custom/get/` | 自定义报表 | topic/维度/指标 | 取决于配置 | 自定义报表 **300000001** | 通用 | 需先查 config/get | 📄 |
| `/open_api/v1.0/qianchuan/report/all_promotion/get/` | 获取千川投放账户维度数据 | 账户 + 时间 | 账户维度 | -（未在已抓取片段） | 账户 | - | 📄 |
| `/open_api/v1.0/qianchuan/brand/report/ad/get/` | 获取新版品牌广告计划数据 | 必填 `advertiser_id`、`start_date`、`end_date`、`fields`、`filtering`（`marketing_goal` 必填 ALL/LIVE/VIDEO，传 BRAND 报参数错误）、`page`、`page_size` | 计划维度（`ad_id`+指标）；实测 `fields=["stat_cost"]` 可用 | 数据报表-品牌广告数据 **200000043** | 品牌竞价（只读） | 其它指标未逐项实测；不能建/改品牌计划 | ✅（仅 stat_cost 实测） |
| `/open_api/v1.0/qianchuan/brand/report/advertiser/get/` | 获取品牌广告账户数据 | 账户 + 时间 | 账户级品牌数据 | 同上 **200000043** | 品牌 | - | 📄 |

**报表域关键补充**

- `report/uni_promotion/data/get` 的 `dimensions`、`metrics`、`filters` 官方标「必填」，错误码 400153 明确「维度、指标不允许传空」；但仓库实测 `dimensions=[]`（空数组）可返回区间汇总，`filters=[]` 可传空数组。【官】D2 错误码表；【实】`qianchuan.py:1889-1895`
- `order_by` 官方标必填且 `field` 必须在所选 `metrics`/`dimensions` 中；仓库实测**完全不传会报 40000**，传 `[]` 与传 `[{type:2,field:cost}]` 均可用。【官】D2；【实】`qianchuan.py:1892`、`catalog_library_service.py:80`
- `page`/`page_size` 官方为可选参数（10/20/50/100/200），仓库在多处正常使用（`page_size=100/200`）。`docs/implementation.md` 里「不要传 page/page_size」的说法与仓库自身代码冲突（见 §4-D3）。
- **v1.1 旧接口正文核实（`report/uni_promotion/get`）**：【官】[获取全域投放数据](https://open.oceanengine.com/labels/12/docs/1770675169146947)
  - 请求参数只有 6 个：`advertiser_id`、`start_date`（格式 `2021-04-05 00:00:00`）、`end_date`（`23:59:59`）、`marketing_goal`（`ALL` 默认 / `LIVE_PROM_GOODS` 直播全域 / `VIDEO_PROM_GOODS` 商品全域）、`order_platform`（`ALL`/`QIANCHUAN` 默认/`ECP_AWEME`）、`fields`；**没有 `page`/`page_size`，也没有任何 180 天/时间范围说明（全文无「天」字）**。
  - 返回字段只有：`stat_cost`、`total_prepay_and_pay_order_roi2`、`total_pay_order_gmv_for_roi2`、`total_pay_order_count_for_roi2`、`total_cost_per_pay_order_for_roi2`、`total_prepay_order_count_for_roi2`（仅直播全域）、`total_prepay_order_gmv_for_roi2`（仅直播全域）、`total_unfinished_estimate_order_gmv_for_roi2`、`total_pay_order_coupon_amount_for_roi2`、`total_ecom_platform_subsidy_amount_for_roi2`、`total_pay_order_gmv_include_coupon_for_roi2`。
  - **结论修正**：该接口**字段表里本来就没有净成交/退款/结算字段**。仓库传 `total_order_settle_amount_for_roi2_1h` 等字段得到 `code=0 + data={}`，是"传了未定义 fields"的行为，不是"字段存在但返回空"。→ 与「不要用旧接口取成交类字段」的工程结论一致，但原因描述应改为"未定义字段"。
- **v1.1 `report/material/get` 正文核实**：【官】[获取素材数据](https://open.oceanengine.com/labels/12/docs/1745207002572807)
  - 时间限制原文：`start_date`「开始时间不得早于**今日-180天**」；`end_date`「时间跨度不能超过**180天**」。
  - `filtering` 全枚举：`material_type`(必填 video/image/carousel)、`video_source`(E_COMMERCE/LIVE_HIGHLIGHT/旧版工作台/VIDEO_CAPTURE/ARTHUR/STAR/TADA/CREATIVE_CENTER/AWEME/AGENT)、`material_id[]`、`material_mode`(VIDEO_LARGE/VIDEO_VERTICAL/SMALL/LARGE/LARGE_VERTICAL/SQUARE)、`image_source`、`carousel_source`、`analysis_type`(first_publish/high_quality/low_efficiency/poor_quality/improvable)。
  - `page`/`page_size`(1-100) 可用；返回「金额相关单位为元」。
  - 字段是**标准推广「直接」体系**：`pay_order_count`(直接成交订单数)、`pay_order_amount`(直接成交金额)、`prepay_and_pay_order_roi`(直接支付ROI)、`create_order_amount`(直接下单金额)、`prepay_order_amount`(直接预售金额)，**无净成交/退款字段、无 SKU**。
- **v1.1 `report/live/get` 正文核实**：【官】[获取今日直播数据](https://open.oceanengine.com/docs/1763406675800128)
  - `aweme_id` **必填**；`start_time`/`end_time` 只能是同一天（0 点~24 点）；`stats_authority`=`CURRENT`（默认）/`QUALIFICATION`（仅直客，可看同主体全部账户）。
  - **单位陷阱**：官方原文「金额相关指标的单位为**千分之一分**」（即 1/100000 元），与 `data/get` 的「元」不同。
  - 指标含 `total_live_pay_order_gpm`(GPM)、`live_pay_order_gmv_alias`(累计成交金额)、`luban_live_pay_order_gmv`(营销成交金额)、`live_pay_order_gmv_roi`(整体ROI，**仅直客官方/自运营抖音号**)、`ad_live_prepay_and_pay_order_gmv_roi`(营销ROI)。
  - **无净成交/退款字段**；属于"今日整场"粒度，不能替代场次级历史数据。

### 2.2 素材域

| 接口 | 名称 / 用途 | 关键入参与字段 | 返回核心指标 | 权限点 | 覆盖范围 | 明确不支持 | 状态 |
|---|---|---|---|---|---|---|---|
| `/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/` | 获取全域投放计划下创意/素材 | `advertiser_id`、`ad_id`、`marketing_goal`、`page/page_size` | 素材 ID 列表、`material_status`（投放中/不可投/已删除）、`product_id_list`、`product_info`、`aweme_id_list`、`material_type`(VIDEO) | 投放管理-PC全域投放管理 **21010000** | 乘方/全域计划素材 | 不返回「未加入投放」的素材（素材池需另抓抖音主页+素材库） | ✅ |
| `/open_api/v1.0/qianchuan/file/video/aweme/get/` | 抖音号主页视频 | 抖音号 + 翻页 | 主页视频（含未加入投放），**无创建时间字段** | -（未在已抓取片段） | 抖音主页 | 无入池时间 | ✅ |
| `/open_api/v1.0/qianchuan/video/get/` | 千川素材库视频 | 账户 + 翻页 | 本地上传视频，含 `create_time` | - | 素材库 | - | ✅ |
| `/open_api/v1.0/qianchuan/ad/material/get/` | 获取计划下素材列表（标准推广） | `ad_id`、`material_type` | 计划素材集合（用于追投前取素材 id） | 投放管理-素材管理-获取计划素材 **300000013** | 标准推广计划素材 | 乘方计划素材走 `uni_promotion/ad/material/get` | ✅（仓库用于取计划素材 id 集合） |
| `/open_api/v1.0/qianchuan/material/get/` | 获取账户下素材列表和数据 | 账户 + 时间 + 翻页 | 账户素材库 | **300000013** | 账户素材库 | - | 📄 |
| `/open_api/v1.0/qianchuan/material/ad/get/` | 获取素材关联计划 | 素材 id | 素材→计划关系 | **300000013** | 素材-计划关系 | - | 📄 |
| `/open_api/v1.0/qianchuan/ad/material/delete/` | 删除计划下素材 | ad_id + material_ids | 操作结果 | 投放管理-素材管理-更新计划素材 **300000012** | 标准推广 | - | 📄 |
| `/open_api/v1.0/qianchuan/uni_promotion/ad/material/add/`、`/delete/` | 全域计划添加/删除素材 | ad_id + material_ids | 操作结果 | **21010000** | 乘方/全域 | 直播间画面素材不可修改（实测 40000） | ✅（add 实测） |
| `/file/video/ad/`、`/file/image/ad/`、`/qianchuan/file/video/delete/` 等 | 上传/删除素材 | 文件 + 账户 | 素材 id | 素材管理-图片与视频管理-上传/更新数据 **23101000** | - | - | 📄 |

**v1.1 素材接口正文核实（两个接口用途不同，别混）**

| 接口 | 关键参数（原文） | 返回结构 | 时间限制 | 用途/限制 |
|---|---|---|---|---|
| `material/ad/get`（获取计划素材） | `advertiser_id`、`material_id`（**必填，单个**）、`material_type`(IMAGE/LIVE_ROOM/TITLE/VIDEO)、`marketing_scene`(FEED/SEARCH/SHOPPING_MALL)、`marketing_goal`(VIDEO/LIVE_PROM_GOODS)、`start_time`、`end_time`、`fields`、`order_field/order_type`、`page/page_size`(10/20/50/100) | `data.ad_list[]`：`ad_id`、`ad_name`、`metrics{stat_cost, all_order_prepay_and_pay_roi_7days, all_order_pay_gmv_7days, all_order_pay_count_7days, pay_order_count(直接成交订单数), pay_order_amount(直接成交金额), prepay_and_pay_order_roi(直接支付ROI), total_play, dy_like/comment/share...}` | 「`start_time` 最早开始时间不大于**当前时间-180天**」 | **素材→计划**反查（一次一个素材），不是素材清单 |
| `material/get`（账户下素材列表和数据） | `advertiser_id`、`marketing_goal`、`campaign_scene[]`(DAILY_SALE/LIVE_HEAT/PLANT_GRASS)、`marketing_scene`、`filtering{material_type, image_mode[], having_cost(ALL/YES), video_source[], analysis_type[]}`、`search_keyword`、`start_time`/`end_time`(`yyyy-MM-dd HH:mm:ss`)、`fields`、`page/page_size`(10/20/50/100) | `data.ad_material_infos[]`：`material_info{video_material/image_material/title_material/room_material}` + `metrics{indirect_order_pay_count_7days, indirect_order_prepay_count_7days, pay_order_count, pay_order_amount, create_order_roi, qianchuan_estimated_commission, ...}` | **页面未写 180 天限制**（全文无「180」） | 账户级素材清单；`LIVE_ROOM` 仅直播投放计划、`IMAGE` 仅商品投放计划 |

- 【官】[获取计划素材](https://open.oceanengine.com/labels/12/docs/1816411517288523)、[获取账户下素材列表和数据](https://open.oceanengine.com/labels/12/docs/1810701753348235)
- **直接/间接成交字段确实存在于标准推广素材接口**：`indirect_order_pay_count_7days`（7日间接成交订单数）、`indirect_order_prepay_count_7days`（7日间接预售订单数），以及直接侧 `pay_order_count`/`pay_order_amount`/`prepay_and_pay_order_roi`。→ §3.5 的结论要精确化为「**乘方/全域没有**直接/间接，不是千川全平台没有」，且这些字段都是 **7 日累计**、只在标准推广素材接口。

### 2.3 直播间域

| 接口 | 名称 / 用途 | 关键入参与字段 | 返回核心指标 | 权限点 | 覆盖范围 | 明确不支持 | 状态 |
|---|---|---|---|---|---|---|---|
| `report/uni_promotion/data/get` + `data_topic=OVERALL_ROI_LIVE_MATERIAL_VIDEO` | 直播视频素材小时表现 | `dimensions=[range_stat_time_hour, material_id, roi2_material_video_name, material_create_time_v2]`；筛选 `roi2_material_type_v3=3`（视频） | 消耗/整体成交/净成交/净成交ROI/退款额/退款单 | **22100600** | 直播视频素材（小时） | 素材维度退款率字段恒 0；`stat_time_hour` 报 40000 | ✅ |
| 同上 + `data_topic=OVERALL_ROI_LIVE_MATERIAL_LIVE` | 直播间画面 | `dimensions=[range_stat_time_hour]`（只支持小时） | 画面素材消耗/成交（**必须用 `*_fork` 字段**，非 fork 字段单位为分） | **22100600** | 直播间画面（单小时桶一行） | 取不到素材级拆分 | ✅ |
| 同上 + `data_topic=OVERALL_ROI_LIVE_AWEME` | 乘方直播间-抖音号（账户直播口径） | `dimensions=[]` 取当日汇总 | 综合成本/整体成交/净成交/退款 | **22100600** | 直播计划账户级 | 文档未列 24h 净结算 | ✅ |
| `uni_promotion/list` | 计划列表 + 投放状态 | 必填 `advertiser_id`、`start_time`/`end_time`、`marketing_goal`；`adlab_scene=OVERALL_PROJECT` | `ad_id`、`ad_name`、`status`（DELIVERY_OK/LIVE_ROOM_OFF/OFFLINE_*/AUDIT/REAUDIT/FROZEN/TIME_*/ROI2_DISABLE/QUOTA_DISABLE/SYSTEM_DISABLE/DELETED）、`roi2_goal`、成本保障状态 | 投放管理-PC全域投放管理 **21010000** | 乘方/全域计划 | 实测不返回全店托管计划（官方未写明） | ✅ |
| `report/live/get` / `today_live/room/*` | 今日直播/直播间列表/详情/流量表现/用户洞察/商品列表 | 账户 + 房间 | 今日直播整体数据 | 数据报表-获取今日直播数据 **22100400** | 今日 | 历史场次 | 📄 |
| `v3.0/report/live_room/analysis/get` | 直播间分析报表【新】 | 见 §2.1 | 消耗 + 基础/互动 | 数据报表-电商直播数据 | 2020-07-01 起、最大 62 天、次日产出 | 无 GMV/ROI | 📄 |

**v1.1 补充：`report/live/get` 是唯一能拿到"今日整场"成交的直播报表**
- 必填 `aweme_id`，`start_time`/`end_time` 必须是同一天（0 点~24 点），因此**是按天而不是按场次**；`stats_authority` 可切 `CURRENT`（默认，当前账户）与 `QUALIFICATION`（仅直客，可看同主体全部账户）。【官】[获取今日直播数据](https://open.oceanengine.com/docs/1763406675800128)
- **金额单位是「千分之一分」**（官方原文），不是元 → 接入时必须除以 100000。
- `live_pay_order_gmv_roi`（整体ROI）与 `live_create_order_rate`/`live_pay_order_rate` 等「整体」指标「仅支持直客客户的官方/自运营抖音号」；其它账户只有「营销」口径（`luban_*` / `ad_live_*`）。
- **无净成交、无退款字段** → 不能用来补乘方的净成交口径，也不能替代场次数据。

**直播间域关键结论**：仓库的「场次」不是官方对象。官方没有任何「场次成交」报表接口（本次核实范围内），仓库用 `live_plan_status_events` 首次转 `DELIVERY_OK` 的时间切场次，用 5 分钟快照差分算增量。【实】`live_status_service.py`、`live_snapshot_service.py:1-26`、`m0_service.py:497-561`。因此团队结论「场次成交统一 180 天」**在本仓库没有对应链路**（见 §5-P0-1）。

### 2.4 商品 / 店铺域

| 接口 | 名称 / 用途 | 关键入参与字段 | 返回核心指标 | 权限点 | 覆盖范围 | 明确不支持 | 状态 |
|---|---|---|---|---|---|---|---|
| `/open_api/v1.0/qianchuan/uni_promotion/promshop/product/get/` | 获取全店托管计划下商品列表 | 必填 `advertiser_id`、`ad_id`、`start_date`、`end_date`、`fields`；可选 `ad_product_block_status_list`(0/1/2)、`order_type`、`order_field`(须在 fields 内)、`page/page_size` | `product_id`、`aweme_id_list`、`product_info{product_id,product_name,product_image,audit_status,product_tag}`、`stats_info`：`stat_cost_for_roi2`(整体消耗,元)、`total_pay_order_gmv_for_roi2`、`total_pay_order_gmv_include_coupon_for_roi2`、`total_pay_order_count_for_roi2`、`total_prepay_and_pay_order_roi2`(整体支付ROI)、`total_order_settle_amount_for_roi2_1h`(净成交金额)、`total_prepay_and_pay_settle_roi2_1h`(净成交ROI)、`total_refund_order_gmv_for_roi2_1h_rate`(1h退款率)、结算率 | 投放管理-PC全域投放管理 **21010000** | 全店托管计划 × 商品 | **无 SKU**；无直接/间接；无计划名；无 overall_* 字段 | ✅ |
| `/open_api/v1.0/qianchuan/uni_promotion/ad/product/get/` | 获取全域计划下商品列表 | 必填 `ad_id`、`marketing_goal`、`start_date`、`end_date`、`fields`；`fields` **只接受指标字段**（传 product_id 会 400154） | 商品 id/名称/主图随行返回 + 指标 | **21010000** | 商品自选（乘方商品）计划 | 实测不返回 overall 字段（静默忽略）；无 SKU | ✅ |
| `/open_api/v1.0/qianchuan/uni_promotion/product/get/` | 获取商家可投全域商品列表 | 必填 `advertiser_id`；`aweme_id` 条件必填（有号商家必填）；`platform` | 可选商品列表 | **21010000** | 商家自投 | - | ✅ |
| `/open_api/v1.0/qianchuan/uni_promotion/product/aweme/get/` | 获取达人可投全域商品列表 | 达人/机构 + 商品 | 达人可选商品 | **21010000** | 达人 | - | 📄 |
| `/open_api/v1.0/qianchuan/product/available/get/` | 获取可投商品列表（标准推广） | 账户 + 店铺 | 店铺可售商品全量 | 投放管理-投放对象管理-获取投放对象信息 **21121000** | 店铺商品全量 | - | ✅ |
| `/open_api/v1.0/qianchuan/shop/authorized/get/` | 获取客户绑定的店铺 | 账户 | 店铺 id/名称 | **21121000** | 店铺授权 | - | 📄 |
| `/open_api/v1.0/qianchuan/aweme/authorized/get/`、`uni_aweme/authorized/get/` | 获取已授权抖音号 / 可投全域抖音号 | 账户 | 抖音号 id/类型 | **21121000** | 抖音号授权 | - | ✅ |
| `/open_api/v1.0/qianchuan/shop/get/` | 获取店铺账户信息 | 店铺/账户 | 店铺信息 | 千川账户管理-店铺账号管理-获取店铺账户信息 **20121000** | 店铺 | - | 📄 |
| `/open_api/v1.0/qianchuan/shop/advertiser/list/` | 获取店铺关联的千川投放账户列表 | 店铺 | 账户列表 | 获取店铺账户下千川账户列表 **20121100** | 店铺→账户 | - | 📄 |
| `/open_api/v1.0/qianchuan/uni_promotion/authorizable_shop/list/` | 获取商品全域可授权店铺列表 | 账户 | 可授权店铺 | **21010000** | 商品全域授权 | - | 📄 |
| `/open_api/v1.0/qianchuan/uni_promotion/authorization/apply/` | 广告主申请全域投放授权 | 账户 + 店铺/抖音号 | 申请结果 | **21010000** | 授权 | - | 📄 |

**商品域关键结论**
- **全链路只有 `product_id`（SPU），没有 SKU**：官方商品接口字段清单（含 `product_info`）无任何 SKU/规格字段【官 D8】；仓库 M0 也记录 SKU 行数为 0【实】`models/m0.py:117-121`。任何「SKU 级」需求（SKU 版本、SKU 维度 GPM）**当前无数据源**，只能靠商品后台/罗盘导出或人工补录。
- 全店托管计划**没有计划名**：`promshop/product/get` 只给 `product_id` 维度，计划名来自 `uni_promotion/list`，而托管计划不在该列表 → 仓库用「全店托管计划」类型标签兜底。【实】`product_catalog_service.py:1211-1216`

### 2.5 全域 / 乘方推广域（读 + 写）

| 接口 | 名称 / 用途 | 关键入参与字段 | 权限点 | 覆盖范围 | 明确不支持 | 状态 |
|---|---|---|---|---|---|---|
| `/uni_promotion/list/` | 获取全域/乘方投放列表 | 见 §2.3 | **21010000** | 乘方(`OVERALL_PROJECT`)/全域(`UNI_PROJECT`) | 不含随心推；实测不含全店托管 | ✅ |
| `/uni_promotion/ad/detail/` | 获取全域投放计划详情 | ad_id | **21010000** | 计划详情 | - | ✅ |
| `/uni_promotion/ad/status/update/` | 更改全域计划状态 | ad_id + opt_status | **21010000** | 计划状态 | - | ✅ |
| `/uni_promotion/ad/budget/update/` | 更新全域计划预算 | ad_id + budget | **21010000** | 预算 | - | ✅ |
| `/uni_promotion/ad/roi2_goal/update/` | 更新全域计划支付ROI目标 | ad_id + roi2_goal | **21010000** | ROI 目标 | 1 小时内调 ROI 目标会使成本保障失效（手册规则） | ✅ |
| `/uni_aweme/ad/create/`、`/update/` | 新建/编辑全域投放计划（商品全域） | `marketing_goal`、`aweme_id`(有号必填)、`product_ids`(1~30)、`product_channel_info`、`delivery_setting{smart_bid_type,budget,roi2_goal,qcpx_mode,video_schedule_type,...}`、`creative_setting`、`multi_product_creative_list` | **21010000** | 商品全域 | 实测报「请使用多品结构」，多品结构组织方式仍未补全 | ✅（get/写接口通，多品结构待补） |
| `/uni_promotion/ad/control_task/create|list|update|budget/update|duration/update|status/update/` | 调控任务（素材追投、一键起量等） | `advertiser_id`、`marketing_goal`、`ad_id`、`scene`、`start_time`/`end_time`；`fields` 不传时 metrics 恒 null | **工具-全域计划调控工具** | 乘方/全域计划调控 | `list` 传 `scene=SMART_CONTROL` 报 40000；`smart_control/list|get|detail` 实测 404 | ✅（素材追投实测可用） |
| `/uni_promotion/ad/control_task/smart_control/create|status/update/` | 一键控量 | ad_id + budget | 同上 | 直播全域一键控量 | 只读查询接口 404 → 状态只能本地记账 | ✅（写）/ 查询 ⛔ |
| `/qianchuan/roi/goal/update`、`/qianchuan/ad/budget/update/`、`/qianchuan/ad/status/update/` | 标准推广计划改 ROI/预算/状态 | ad_id + 值 | 投放管理-计划管理-创建/更新计划 **21101000** | 标准推广 | 无「一键控本」原生 scene | 📄 |
| `/qianchuan/overall_video/create/|update/`、`/overall_live/create/|update/`、`/overall/suggest/roi/get/`、`/overall_aweme/list/`、`/overall_star_product/get/` | 乘方计划创建/编辑/建议ROI/抖音号/星选商品 | 乘方创编字段 | **千川-乘方-投放管理 200000064** | 乘方商品/直播计划 | - | 📄 |
| `/qianchuan/ad/overall_marketing/update/` | 全域计划升级为乘方计划 | ad_id | **21010000** | 升级 | 升级是「剪切」，历史数据迁移到乘方 | 📄 |
| 搜索抢首屏 | - | - | - | - | **未检索到开放接口** | ⛔ |
| 人群追投（人群包） | control_task/create | 只收 `material_ids`，无人群包参数 | 调控工具 | - | **只支持素材级追投** | ⛔（部分） |

**写域关键结论**
- 权限点是**三套独立**的：报表(22100600) / 计划管理(21010000) / 乘方创编(200000064) / 调控工具 / 账户预算(200000001) / 账户钱包。任一缺失都会表现为 40002，容易被误判为「账户没授权」。【官 D1、D14、D15】
- 调控任务 `list` 不传 `fields` 时 `metrics` 恒为 null；传 `stat_cost_for_roi2_assist` 等 `*_assist` 字段才有任务级消耗/成交。【实】`qianchuan.py:104-117`

**v1.1 乘方创编接口（主线，权限点 200000064；升级接口例外走 21010000）**

| 接口 | 用途 | 关键入参（官方原文） | 权限点 | 状态 |
|---|---|---|---|---|
| `POST /qianchuan/overall_video/create/` | 新建乘方商品投放计划 | `advertiser_id`、`name`、`product_ids[]`、`delivery_setting{roi2_goal(必填,元,2位小数), budget(必填), qcpx_mode, video_schedule_type(FROM_NOW/START_END), start_time, end_time, overall_cost_items{star_task_material_switch, alliance_commision_switch, enable_aigc_creative, no_aweme_id}}`、`multi_product_creative_list[{product_id, aweme_uid, hide_in_aweme, video_material[], image_material[], title_material[], dynamic_words[]}]` | **千川-乘方-投放管理 200000064** | 📄（仓库仍用 `uni_aweme/ad/create`，需迁移） |
| `POST /qianchuan/overall_video/update/` | 编辑乘方商品计划 | 同上 | 200000064 | 📄 |
| `POST /qianchuan/overall_live/create/` | 新建乘方直播投放计划 | `advertiser_id`、`name`、`aweme_id`、`delivery_setting{roi2_goal(必填), budget(必填), qcpx_mode, live_schedule_type, start_time, end_time, deep_external_action(默认 `AD_CONVERT_TYPE_LIVE_PURE_PAY_ROI`；原文「乘方仅支持净成交」), overall_cost_items{star_task_material_switch, enable_aigc_creative}, selected_star_pids[]}`、`creative_setting{smart_select_material, hide_in_aweme, programmatic_creative_media_list{video_material[], title_material[], block_video_material[]}}` | 200000064 | 📄 |
| `POST /qianchuan/overall_live/update/` | 编辑乘方直播计划 | 同上 | 200000064 | 📄 |
| `GET /qianchuan/overall/suggest/roi/get/` | 乘方控成本计划建议支付ROI | 字段未取正文 | 200000064 | 📄 |
| `GET /qianchuan/overall_aweme/list/` | 乘方创编-抖音号选择列表 | 字段未取正文 | 200000064 | 📄 |
| `GET /qianchuan/overall_star_product/get/` | 乘方星选素材可投商品 | 字段未取正文 | 200000064 | 📄 |
| `POST /qianchuan/ad/overall_marketing/update/` | **全域计划升级为乘方计划** | `advertiser_id`、`ad_id_list[{ad_id(必填), roi2_goal(必填, float, 综合ROI)}]` | **PC全域投放管理 21010000** | 📄 |

**乘方创编硬限制（原文）**：【官】[overall_video/create](https://open.oceanengine.com/docs/1872485038037385)、[overall_live/create](https://open.oceanengine.com/docs/1871954016096256)
1. 「暂不支持通过 API 创建**乘方放量投放计划**」；
2. 「**达人ADV 不支持乘方相关操作**」；
3. 商品乘方：有号商家 `aweme_uid` 必填；无号商家用 `no_aweme_id=true` 投商城；多号场景不用传渠道品，平台按 `product_id × aweme_uid` 自动匹配；
4. `alliance_commision_switch`（达人带货佣金优化）「当且仅当用户在白，且 marketing_goal=VIDEO_PROM_GOODS 商品投放。无号不支持」；
5. 直播乘方的优化目标只有净成交（`AD_CONVERT_TYPE_LIVE_PURE_PAY_ROI`）。

### 2.6 账户 / 权限点 / 资金

| 接口 | 名称 / 用途 | 关键字段 | 权限点 | 状态 |
|---|---|---|---|---|
| `/open_api/v1.0/qianchuan/account/budget/get/` | 获取账户日预算 | `budget`、`budget_unlimited`（**「不限」返回 0，必须用 unlimited 标记**） | 投放管理-投放账户预算 **200000001** | 📄 |
| `/open_api/v1.0/qianchuan/account/budget/update/` | 更新账户日预算 | budget | **200000001** | 📄 |
| `/open_api/v1.0/qianchuan/account/balance/get/` | 获取账户余额 | `account_general_total`，单位 1/100000 元（仓库常量 `BALANCE_UNIT=100000`） | 资金与流水查询-账户钱包-查询账户钱包 | ✅（v1 仅自有钱包，共享钱包账户返回全 0） |
| `/open_api/v3.0/account/fund/get/` | 账户钱包（含共享子钱包） | 金额单位：分 | 同上 | ✅（v1 全 0 时回落 v3 的反向策略：优先 v3） |
| `/open_api/v1.0/qianchuan/advertiser/type/get/` | 获取千川客户角色 | 角色枚举 | - | 📄 |
| `/advertiser/info/` | 客户信息 | 账户名/主体 | 千川账户管理-客户管理-获取客户信息 **20101000** | 📄 |
| `/qianchuan/ad/quota/get/` | 查询客户 quota | quota | 查询客户quota信息 **20121101** | 📄 |

**v1.1 权限点全表补全（浏览器取全表，仅列 v1.0 缺失的分区）**【官】[权限点与接口关系](https://open.oceanengine.com/labels/12/docs/1699625068225550)

| 一级类目（代表值） | 二级类目（代表值） | 三级类目（代表值） | 代表接口 |
|---|---|---|---|
| 素材管理 **23000000** | 图片与视频管理 **23100000** | 上传/更新数据 **23101000** | `/file/image/ad/`、`/file/video/ad/`、`/qianchuan/file/image/delete/`、`/qianchuan/file/video/delete/`、`/file/preaudit/submit|get/`、`/file/quality/submit|get/`、`/file/video/pause/`、`/file/audio/ad/`、`/carousel/create/`、`/tools/ebp/*` |
| | | 获取数据 **23101100** | `/qianchuan/file/video/aweme/get/`、`/qianchuan/video/get/`、`/qianchuan/image/get/`、`/qianchuan/carousel/get/`、`/qianchuan/carousel/aweme/get/`、`/file/material/list|detail/`、`/qianchuan/file/video/efficiency/get/`、`/qianchuan/file/video/original/get/`、`/file/material_attributes/list/` |
| 工具 **24000000** | 查询工具 **24100000** | 行为兴趣词 **24101000** / 抖音达人定向 **24101100** / 动态创意词包 **24101200** / 校验管理 **24101300** / 工具 **24100100** | `/tools/interest_action/*`、`/tools/aweme_*`、`/tools/creative_word/select/`、`/qianchuan/track_url/check/`、`/qianchuan/tools/estimate_audience/`、`/qianchuan/tools/log_search/` |
| | | 违规积分明细 **300000016** | `/security/score_violation_event/get/`、`/security/score_total/get/` |
| | | DMP **24110000** / 查询人群包 **24111000** / 获取定向包 **24110100** / 管理人群包 **24110200** | `/qianchuan/dmp/audiences/get/`、`/qianchuan/audience_list/get/`、`/qianchuan/audience/push|delete/`、`/qianchuan/orientation_package/get/` |
| | 计划一键起量 **24010000** | - | `/qianchuan/tools/smart_boost/ad_boost/set|report/get|status/get/` |
| | 评论管理 **200000004** | - | `/tools/comment/*`、`/tools/aweme_banned/*` |
| | 审核查询工具 **200000014** | 素材前测 **300000010** / 素材预审 **300000048** | `/diagnosis_task/adv|agent/*`、`/security/audit_results/`、`/security/open_material_audit/`、`/open_material_audit/pro/*` |
| | 即创AIGC **200000031** | 元素管理 **300000033** / 视频生成 **300000034** | `/aic/element/get/`、`/tools/hot_material_derive/*` |
| | 代理自查封停 **200000036** | 查询和封停adv **300000043** | `/agent/adv/perennially|temporary/punish/` |
| | **全域计划调控工具 200000037** | - | `/qianchuan/uni_promotion/ad/control_task/create|list|update|status/update|budget/update|duration/update/`、`.../smart_control/create|status/update/` |
| | 【代理】激励政策 **200000062** | - | `/file/incentive_policy_base_info/get/` |
| 资金与流水查询 **25000000** | 账户钱包 **25100000** | 查询账户钱包 **25101000** | `/qianchuan/finance/wallet/get/`、**`/qianchuan/account/balance/get/`（获取账户余额新）**、`/account/fund/get/`（批量）、`/charge_contract/list/`、`/subject_bank_info/get/` |
| | | 共享钱包 **300000007** | `/shared_wallet/*`、`/cg_transfer/*/wallet/transfer*`、`/near_realtime_cost/get/` |
| | 财务流水 **25110000** | 查询财务流水 **25111000** | `/qianchuan/finance/detail/get/`、`/advertiser/fund/transaction/get/`、`/advertiser/fund/daily_stat/` |
| | 代理商转账 **25010000** | - | `/cg_transfer/query_transfer_balance/`、`/cg_transfer/create_transfer/`、`/agent/charge/verify/` |
| | 代理商结算/返点/发票 **200000010** | - | `/query/statement/`、`/query/rebate_balance/`、`/create/statement/`、`/query/invoice/` |
| | 工作台资金管理 **200000033** | 转账管理 **300000037** | `/cg_transfer/v2/bp/*` |
| | 直客开票 **200000060** | - | `/invoice/ticket/list/`、`/invoice/apply_order/create/` |
| 随心推投放 **26000000** | 订单管理 **26010000** / 数据报表 **26020000** / 投放工具 **26030000** | - | `/qianchuan/aweme/order/*`、`/qianchuan/aweme/report/order/get/`、`/qianchuan/aweme/suggest_roi|suggest_bid/` |

> 结论：**账户余额（新）在「查询账户钱包 25101000」**，不在数据报表；**调控任务在「全域计划调控工具 200000037」**，不在 21010000。这三套权限与报表权限互不覆盖，任一缺失都表现为 40002。

### 2.7 明确不可获取 / 未开放（产品侧必须置灰或降级）

| 能力 | 结论 | 依据 |
|---|---|---|
| SKU 级任何指标 | ⛔ 无字段 | 【官 D8】商品接口仅 product_id；【实】`models/m0.py:117-121` |
| 直接成交 / 间接成交拆分（全域/乘方） | ⛔ 无字段 | 【官 D8】字段清单只有整体/净成交 |
| 分钟级（1/5 分钟）消耗 | ⛔ 接口无 | 【实】`live_snapshot_service.py:3-7`：13 个候选维度全 40000；`uni_promotion/report/get`、`report/live/material/get` 404 |
| 24 小时净成交 | ⛔ 未验证 | 仓库仅 1h 口径；`metric_fields.py` 预留 `QC_NET_SETTLE_ROI_WINDOW=24h` 但未实测 |
| 超 180 天历史报表 | ⛔ | 【官 D2/D3/D4】；v3 直播分析仅 62 天 |
| 超 62 天历史直播场次（官方） | ⛔ | 【官 D12】 |
| 搜索抢首屏 | ⛔ 无开放接口 | 【实】`docs/implementation.md:95` |
| 人群包级追投 | ⛔ | 【实】`docs/implementation.md:96` |
| 品牌竞价计划创建/修改 | ⛔ | 【实】`docs/品牌竞价接口能力.md:11-12` |
| 素材标签 | ⛔ 无接口 | 【实】`docs/implementation.md:100`（本地 `creatives.tags`） |
| 全店托管计划名称 | ⛔ | 【实】`product_catalog_service.py:1211-1216` |
| 直播大屏「近5分钟」原生粒度 | ⛔（自建快照差分近似） | 【实】`live_snapshot_service.py:8-10` |

---

### 2.8 全域（`SITE_PROMOTION_*` / `UNI_PROJECT` / 全域写接口）兼容与下线影响清单

> 核对方式：对仓库全量 grep `SITE_PROMOTION`、`UNI_PROJECT`、`uni_aweme/ad/create`、`overall_marketing`，逐项判定依赖。
> 结论：**报表层零依赖全域主题；依赖集中在"计划列表/建计划/升级"三个动作**。

| 现有能力 / 页面 | 现依赖的接口或主题 | 全域下线后 | 处置动作 | 依据 |
|---|---|---|---|---|
| 账户汇总卡 / 趋势 / 下钻（直播、商品、合计） | `OVERALL_ROI_LIVE_AWEME`、`OVERALL_ROI_PRODUCT_PROJECT` | ✅ 不受影响 | 无需迁移；只需把 `promotion_scope` 文案改成「乘方」 | 【实】`qianchuan.py:153-161` |
| 素材榜 / 素材小时 / 直播间画面 | `OVERALL_ROI_LIVE_MATERIAL_VIDEO`、`_LIVE`、`OVERALL_ROI_PRODUCT_MATERIAL` | ✅ 不受影响 | 无 | 【实】`material_board_service.py:53-55` |
| 商品库（自选 + 全店托管） | `uni_promotion/ad/product/get`、`promshop/product/get`、报表 `ad_id` 维度 | ✅ 不受影响（与全域主题无关） | 无；保留 `promshop` 兜底 | 【实】`product_catalog_service.py:1185-1212` |
| 计划列表 / 开播状态 / roi2_goal | `uni_promotion/list` + **显式** `adlab_scene=OVERALL_PROJECT` | ✅ 可用 | 保持显式传参；**禁止依赖默认值**（默认是 `UNI_PROJECT`） | 【官】D7；【实】`qianchuan.py:667` |
| 新建商品计划 | `uni_aweme/ad/create`（**全域商品写接口**） | ⚠️ 需迁移 | 切 `overall_video/create`：`product_ids` + `delivery_setting`（含 `overall_cost_items`）+ `multi_product_creative_list`；注意不支持放量投放 | 【实】`qianchuan.py:48-49`；【官】D18 |
| 新建直播计划 | 仓库未实现 | — | 若上线直接做 `overall_live/create`，不要先做全域再升级 | 【官】D19 |
| 计划"全域→乘方"升级 | `ad/overall_marketing/update` | ⚠️ 依赖全域概念，全域下线后该接口大概率一并下线 | 准备两条路径：①继续用该接口；②直接 `overall_video/create`/`overall_live/create` 新建并按需迁移配置 | 【官】D20 |
| 全域期间历史数据 | `data_period=UNI_DATA` | ⚠️ 可能停止返回 | 上监控：值为 0/空时告警；对历史区间冻结快照（乘方升级是剪切迁移，数据仍在乘方计划下） | 【官】D2、D7 |
| 报表 `SITE_PROMOTION_*` 主题 | **零使用** | ✅ 无影响 | 禁止新增依赖；代码 review 加一条 grep 门禁 | 【实】全仓 grep |
| 一键控量/素材追投 | `uni_promotion/ad/control_task/*`（权限 200000037） | ✅ 不受影响（挂在"全域计划调控工具"名下但作用于乘方计划） | 权限名不改，能力保留 | 【官】D1；【实】`qianchuan.py:42-58` |

**给产品的三条硬提醒**
1. "全域下线"不等于"全域数据消失"：升级是**剪切**，历史数据迁到乘方计划下，`UNI_DATA` 只是"分区视图"。
2. 唯一需要动代码的写路径是**新建商品计划**（`uni_aweme/ad/create` → `overall_video/create`），其余是文案/默认值风险。
3. 报表口径不受影响，但**`data_period` 不显式化**会让乘方期间与全域期间混算——这是比"下线"更早发生的口径风险。

---

## 3. 指标口径

### 3.1 三视图（直播 / 商品 / 合计）不可混算

| 项 | 直播视图 | 商品视图 | 合计视图 |
|---|---|---|---|
| data_topic | `OVERALL_ROI_LIVE_AWEME`（乘方直播间-抖音号） | `OVERALL_ROI_PRODUCT_PROJECT`（乘方商品-计划） | 无单独 topic，查询期相加 |
| 计划集合 | 每抖音号一条直播计划（乘方后） | 商品自选 + 全店托管（含多计划） | 两者并集 |
| 是否落库 | 落库，`promotion_scope='live'` | 落库，`promotion_scope='product'` | **不落库**，查询期相加 |
| 消耗口径 | 综合成本（含达人佣金） | 综合成本（含达人佣金） | 直播+商品+品牌投放消耗 |
| ROI 分母 | 本视图消耗 | 本视图消耗 | **不含品牌消耗** |
| 可用的计划级字段 | 预算 / ROI 目标 / 在投计划 | ❌ 不得展示直播计划字段 | ❌ 不得把两套预算相加 |

依据：
- 官方 data_topic 分开、字段同族但分母语义不同。【官 D2】
- 仓库库表唯一键含 `promotion_scope`，合计只能查询期相加；`VIEW_SCOPES` 明确三视图映射。【实】`docs/implementation.md:16-17`、`dashboard_service.py:34-40`
- 「合计 = 直播+商品+品牌消耗，ROI 分母不含品牌」为仓库写死约束。【实】`dashboard_service.py:6-15`
- **【推】「后台『整体消耗』默认只勾『仅直播间』= 直播视图」**：这是业务口头结论，无接口字段支撑。证实方式：千川后台同账户同日同刻截图（筛选条件可见）+ 接口同日 `OVERALL_ROI_LIVE_AWEME` 汇总值，两者相等才算证实；不等则说明后台还含商品或品牌。

### 3.2 字段字典（接口字段 ↔ 仓库落库 ↔ 展示）

| 展示指标 | 官方字段 | 官方中文名/单位 | 仓库字段 | 备注 |
|---|---|---|---|---|
| 综合成本（含达人佣金） | `stat_cost_for_overall_roi2` | 未取到官方中文名（摘要级未见）；仓库按「综合成本」使用 | `MetricPoint.cost` | 乘方两个主题实测可用；`ad/product/get` 实测**不返回** overall 字段 |
| 整体消耗 | `stat_cost_for_roi2` | 整体消耗，单位元 | 仅 `promshop/ad_product` 商品行使用 | 与 `stat_cost`（旧/标准推广）不是同一字段 |
| 整体成交金额 | `total_pay_order_gmv_include_coupon_for_roi2` | — | `revenue` | 含券；**画面主题需用 `*_fork`** |
| 用户实际支付金额 | `total_pay_order_gmv_for_roi2` | 用户实际支付金额，单位元 | 未落库（仅商品接口） | 与含券口径不可互换 |
| 整体成交订单数 | `total_pay_order_count_for_roi2` | 整体成交订单数 | `order_count` | 画面主题用 `*_fork` |
| 整体支付ROI | `total_prepay_and_pay_order_roi2` | 整体支付ROI | `pay_roi` | 分母=消耗 |
| 净成交金额 | `total_order_settle_amount_for_roi2_1h` | 净成交金额 | `settle_amount` | **只有 1h** |
| 净成交订单数 | `total_order_settle_count_for_roi2_1h` | 净成交订单数 | `settle_order_count` | - |
| 净成交ROI | `total_prepay_and_pay_settle_roi2_1h` | 净成交 ROI | 未直接落库 | 与「综合」ROI 不同字段 |
| 净成交综合ROI | `total_prepay_and_pay_settle_overall_roi2_1h` | **官方中文名未取到** | `roi` | 仓库口径见 §3.3 |
| 用户实际支付净成交金额 | `total_order_real_settle_amount_for_roi2_1h` | — | `real_settle_amount` | - |
| 1 小时退款订单数 | `total_refund_order_count_for_roi2_1h` | 1 小时内退款订单数 | `refund_order_count` | - |
| 1 小时退款金额 | `total_refund_order_gmv_for_roi2_1h_all` | 1 小时内退款金额 | `refund_amount` | - |
| 1 小时退款率 | `total_refund_order_gmv_for_roi2_1h_rate` | 1 小时内退款率（unit=10 即百分比） | `refund_rate`（自算） | 实测该字段恒 0 |
| 净成交订单成本 | `total_cost_per_pay_order_settle_for_roi2_1h` | 净成交订单成本，单位元 | 未落库 | - |
| 净成交订单结算率 | `total_order_settle_count_rate_for_roi2_1h` | 净成交订单结算率 | 未落库 | 新字段，可补 |
| 净成交金额结算率 | `total_order_settle_amount_rate_for_roi2_1h` | 净成交金额结算率 | 未落库 | 新字段，可补 |
| 追投消耗 | `stat_cost_for_roi2_assist` | 调控任务口径 | `*_assist` 系列 | 任务级必须传 `fields` |
| 素材追投增量消耗 | `additional_delivery_stat_cost_for_roi2_assist` | — | 素材/画面维度 | 按小时窗口返回窗口内增量 |

### 3.3 `roi` / `pay_roi` / `refund_rate` 的定义与不可互换关系

| 字段 | 定义 | 接口来源 | 单位 | 禁止用法 |
|---|---|---|---|---|
| `roi` | 净成交综合ROI（仓库展示为「净成交综合ROI / 综合ROI」） | `total_prepay_and_pay_settle_overall_roi2_1h` | 倍（97.68 = 97.68 倍） | 不得用 `revenue/cost` 代替（那是 `pay_roi`，实测同一账户 130.2 vs 97.68 的差异即来自此） |
| `pay_roi` | 整体支付ROI（成交/消耗） | `total_prepay_and_pay_order_roi2` | 倍 | 不得当「净成交ROI」用于成本保障/结算判断 |
| `refund_rate` | 1 小时退款率 = 1h 退款金额 ÷ 整体成交金额 ×100 | 自算（官方字段恒 0） | 百分数（24.98 = 24.98%） | 不得读官方 `*_rate` 字段当真实退款率；不得用退款金额 ÷ 净成交金额 |

**「综合」语义的争议（必须在产品文案上定死）**
- 乘方手册（经仓库整理）：基础投放时「综合营销ROI = 净成交金额 ÷ 整体消耗」；开启含达人佣金出价后「= 净成交金额 ÷（消耗 + 预估达人佣金 + 预估团长服务费）」；自 2026-08-01 起电商技术服务费不纳入。【实】`docs/千川乘方与全店托管业务规则.md:101-113`
- 仓库 `metric_fields.py` 把分母固定为「综合成本（含达人佣金）」`stat_cost_for_overall_roi2`；`docs/implementation.md:131` 却写「净成交金额 / 消耗」。**两处对分母的表述不一致**，见 §4-D6。
- 官方接口只给字段名与数值，不给公式 → 「overall 字段的分母是否含佣金」**无法从文档证实**，只能用「同日 `net_settle / stat_cost_for_overall_roi2` 反算是否等于接口 `*_overall_roi2_1h`」来验证。

### 3.4 三态判定（permission_denied / empty / zero_cost）

| 状态 | 判定条件 | 仓库实现 | 展示处理 | 禁止做法 |
|---|---|---|---|---|
| `permission_denied` | 千川 `code=40002`（无账户权限）；HTTP 40104（token 缺失）不算权限，算配置错误 | `qianchuan.py:1913-1918` 归一；`base.py:24` | 账户行置灰、`dataState=no_permission`、告警 `无授权`；不阻止页面其余账户 | ❌ 不得显示为「无数据」；❌ 不得自动重试 3 次后当空 |
| `empty` | `code=0` 且 `rows` 为空；或该 topic 无可查维度 | `qianchuan.py:256-261` | `dataState=no_data`、文案「有权限 / 当日无数据」；90 秒负缓存 | ❌ 不得写 0 行指标；❌ 不得触发「消耗偏慢」告警 |
| `zero_cost` | `code=0`、`rows` 非空、消耗合计 = 0 | `qianchuan.py:263-277` + `logger.warning` | 告警 `口径疑似不匹配`（warning），提示「疑似 data_topic/消耗字段不匹配」 | ❌ 不得显示成「今天没投」；❌ 不得自动改成别的 topic 猜数 |
| `error` | 其它 code（40000/50000/40100/HTTP 5xx/超时） | `qianchuan.py:1919-1937`；40000/50000 不重试 | 保留上次快照 + 标注失败原因；40100 指数退避 | ❌ 不得把 40000（参数错）当权限问题 |

**补充判定规则（建议写进代码）**
- `zero_cost` 与「真实零消耗」在字段上**无法区分**。【推】区分方式：同日调用 `config/get` 确认该 topic 是否声明了该消耗字段（`metrics[].field` 存在 + `unit=3`），再用另一主题交叉验证；两者都不成立才可判「真零消耗」。需要的证据：`config/get` 返回 + 后台同日截图。
- 账户级三态与告警文案**必须分开**存储（仓库已分开：`data_state` 与 `alert_type`）。【实】`frontend/src/constants/index.js:97-140`

### 3.5 全域/乘方下直接成交与间接成交的处理规则

1. **不存在平台字段**：全域/乘方所有已核实字段清单里只有「整体 / 净成交」两族，没有「直接 / 间接」。【官 D8】
2. **业务约定（唯一可用口径）**：推商品计划（含其素材）产生的消耗与成交 = 直接成交；推直播素材/直播间画面产生的成交 = 直播归因成交，不称「间接成交」。【实】`catalog_library_service.py:5-7`、`api/v1/catalog_library.py:10`
3. **展示规则**：任何「直接成交」标签旁必须标注「按业务约定归入，非平台直接成交字段」；不得出现「间接成交」独立指标卡（无字段支撑）。
4. **禁止反推**：不得用「商品计划整体成交 − 视频素材成交 = 非视频差额」冒充间接成交；不得用账户合计减明细差额做归因。仓库历史上「非视频差额」只作为明细完整性提示，不得升级为口径。【实】`catalog_library_service.py:136, 1389`（原文为「非视频差额」提示语）
5. **v1.1 精确化（重要）**：直接/间接拆分的字段**确实存在**，但只在**标准推广素材接口**里，而且是「7 日」口径：
   - `material/get` 返回 `indirect_order_pay_count_7days`（7日间接成交订单数）、`indirect_order_prepay_count_7days`（7日间接预售订单数）；
   - 同接口直接侧为 `pay_order_count`(直接成交订单数)、`pay_order_amount`(直接成交金额)、`prepay_and_pay_order_roi`(直接支付ROI)、`create_order_roi`(直接下单ROI)；
   - `report/material/get`、`material/ad/get` 只有「直接」字段（`pay_order_amount` / `prepay_and_pay_order_roi`），**没有 `indirect_order_*`**。【官】D21/D22/D23
   → 正确表述是「**乘方/全域字段表没有直接/间接拆分**」，而不是「千川没有」。若要用 7 日间接口径补乘方，**先证明这些字段对已迁乘方账户仍有值**（P1-9），否则不得引用。
6. 乘方的「直接成交」只能用业务约定：`plan_type=product` 的素材消耗/成交归为直接成交，且必须在字段旁标注「业务约定，非平台字段」。【实】`catalog_library_service.py:5-7`

### 3.6 `data_period` 数据分区（乘方/全域）

| data_period | 含义 | 官方约束 | 对指标的影响 |
|---|---|---|---|
| `ALL_DATA`（默认） | 整体数据 | 仅乘方 topic 可传 | **手册称整体数据不展示任何 ROI**（两阶段算法不同） |
| `OVER_ALL_DATA` | 乘方期间数据 | 同上 | 只展示综合营销 ROI |
| `UNI_DATA` | 全域期间数据 | 同上 | 只展示支付ROI / 净成交ROI |

- 【官】D2 参数说明 + D7 同样参数存在于 `uni_promotion/list`；【实】手册整理 `docs/千川乘方与全店托管业务规则.md:87-99`
- 仓库当前**不传** `data_period` → 取 `ALL_DATA`。【实】`qianchuan.py:1886-1895`
- **v1.1 口径定位**：`data_period` 属于**乘方主线**参数（仅乘方主题可传），全域主题传了无效；全域下线后该参数仍然保留，因为"乘方期间 / 全域期间"两个分区都挂在乘方计划下。因此它是长期参数，不是过渡参数。
- **风险**：若计划经历了全域→乘方升级（剪切），其历史全域数据迁到乘方计划下，`ALL_DATA` 会把两阶段合并；而平台明确「合并计算会得出无意义且易误导的数值」。→ 见 §5-P0-2。

### 3.7 单位、缺失与时间窗硬规则

| 规则 | 内容 | 依据 |
|---|---|---|
| 比率单位 | `unit=10` → 返回 `24.98` 表示 24.98%；ROI 返回 `97.68` 表示 97.68 倍 | 【官 D3】unit 枚举；【实】`qianchuan.py:18-19` |
| 金额单位差异 | 大多数主题为元；`OVERALL_ROI_LIVE_MATERIAL_LIVE` 的同名非 fork 字段为**分**；账户余额 v1 为 1/100000 元、v3 为分 | 【实】`material_board_service.py:20-23`、`qianchuan.py:118-124` |
| 时间格式 | `report/uni_promotion/data/get` 用 `start_time`/`end_time`=`yyyy-MM-dd HH:mm:ss`；标准推广用 `start_date`/`end_date`=`yyyy-MM-dd`；`promshop/product/get` 用 `start_date`/`end_date`=`YYYY-MM-DD` | 【官 D2/D4/D8】 |
| 统计日边界 | 仓库按 `YYYY-MM-DD 00:00:00 ~ 23:59:59`（北京时间）请求，不做时区换算 | 【实】`qianchuan.py:1893-1894` |
| 缺失处理 | 字段缺失 → `None` → 前端「—」+「接口未返回，不可用」；禁止 0 | 【实】`docs/implementation.md:51`、`format.js:57-58` |
| 默认日期 | 页面默认落「最新可取数日」（报表 T+1 体感），不默认今天 | 【实】`dashboard_service.py:95-109` |
| 数据延迟 | 官方 `data/get` 未声明延迟；实测日累计近实时增长（90 秒内 62.21→70.29）；v3 直播分析为次日凌晨产出 | 【实】`live_snapshot_service.py:8-10`；【官 D12】 |

---

## 4. 与仓库现有文档/实现的口径差异清单

> 编号 Dx 供 issue/任务引用。「性质」分：文档过期、文档与代码矛盾、代码与官方不一致、风险待证。

| 编号 | 位置 | 现状 | 依据/对照 | 性质 | 建议 |
|---|---|---|---|---|---|
| D1 | `docs/implementation.md:21`、`qianchuan.py:153-161` | 把 `OVERALL_ROI_LIVE_AWEME`/`OVERALL_ROI_PRODUCT_PROJECT` 称作「直播全域 / 商品全域」 | 官方中文名是「乘方直播间-抖音号 / 乘方商品-计划」；`SITE_PROMOTION_*` 才是全域 | **代码与官方不一致（命名）** | 统一改称「乘方直播间 / 乘方商品（转乘方后含全域期间数据）」；或显式引入 `SITE_PROMOTION_*` 主题 |
| D2 | `qianchuan.py:1886-1895` | 未传 `data_period` | 官方默认 `ALL_DATA`＝整体数据；手册称整体数据不展示 ROI | **风险待证（P0）** | 显式传 `UNI_DATA`/`OVER_ALL_DATA` 或至少记录当前含义；补同日对比实测 |
| D3 | `docs/implementation.md:48` | 「不要传 page/page_size，传了返回 50000」 | 官方 D2 明确 `page/page_size` 为合法可选参数；仓库 `product_catalog_service.py:1080-1081`、`catalog_library_service.py:83-84` 正常传 100/10 | **文档过期/与自身代码矛盾** | 删除该条；改为「`time_granularity`、`filtering` 不是本接口参数，传了报 40000」 |
| D4 | `docs/implementation.md:44` | product 主题「消耗字段是 `stat_cost_for_roi2`（该主题不返回 `stat_cost`）」 | 代码统一用 `stat_cost_for_overall_roi2`（乘方主题）；`stat_cost_for_roi2` 出现在 `promshop`/`ad product` 商品行 | **文档过期（主题迁移后未更新）** | 按主题分列：乘方=`stat_cost_for_overall_roi2`；全域=`stat_cost_for_roi2` |
| D5 | `docs/implementation.md:30` | 「计划/素材维度接口待确认，当前返回 EMPTY」 | 现已实现素材三主题、计划 ad_id、商品计划-商品 | **文档过期** | 更新为「已实现，见 material_board_service / product_catalog_service」 |
| D6 | `docs/implementation.md:131` vs `metric_fields.py:11-13` | 前者：`roi` = 净成交金额 / 消耗；后者：分母为「综合成本（含达人佣金）」 | 两者对同一字段给出不同分母 | **文档与代码矛盾（P1）** | 以实测反算确认分母；确认前不得对外写公式 |
| D7 | `docs/implementation.md:141` | 「全域推广报表没有小时粒度（`supports_hourly=False`）」 | `fetch_hourly_cost()` 用 `range_stat_time_hour` 实测可拿小时消耗（`qianchuan.py:280-316`）；`material_board_service.py:4` 素材小时实测可用 | **文档与代码矛盾（低风险）** | 改为「通用同步不支持小时；专用方法可按小时取，跨度≤7 天」 |
| D8 | `qianchuan.py:1965` + `base.py:38-40` | 注释「全域报表只有日粒度」 | 同 D7 | 同上 | 同上 |
| D9 | `docs/implementation.md:47` | 推荐 `/report/uni_promotion/get/` 不可用于成交类 | 仓库已改 `data/get`；旧接口字段表未取到官方原文 | **文档需补官方依据** | 补一条「官方文档未声明静默空，属实测行为」的标注 |
| D10 | 团队结论「核心报表统一 180 天」 | 计划/账户/素材/列表均有官方 180 天；**场次无官方接口**；`promshop/product/get` 文档**未写** 180 天 | 官方 D2/D4/D5/D6/D7；D8 无时间限制条款 | **结论部分不成立** | 拆成「接口级 180 天（按 topic 由 config/get 声明）」+「场次为本地派生，无 180 天概念」 |
| D11 | 团队结论「标准推广接口不覆盖乘方/全域」 | 官方未写明 | D4 只有 RDS 名「标准投放」作间接证据 | **推断待证** | 用标准推广接口对已迁乘方账户取同窗口数据，全零/报错才可写结论 |
| D12 | 团队结论「uni_promotion/list 不返回全店托管」 | 官方未写明；仓库代码注释为实测 | `product_catalog_service.py:1062-1063` | **实测结论，缺官方依据** | 保留但标注「实测，官方未声明」；补一次列表比对截图/日志 |
| D13 | `docs/implementation.md:99` | 「无账户级 ROI 目标接口，用计划 `roi2_goal` 聚合」 | `uni_promotion/list` 返回计划 `roi2_goal`（官方字段存在） | 一致 | 保留「多计划不一致时不得伪造单值」 |
| D14 | `product_catalog_service.py:60-66` | 推商品报表「单次≤90 天、回溯≤180 天」 | 官方 D8 未写；D2 只给 topic 级跨度（由 config/get 的 `max_day_by_day` 决定） | **实测优于文档** | 保留，但注明「来自实测导出 91 自然日」 |
| D15 | `dashboard_service.py:40` `ROI_AVAILABLE=True` | 全局声明 ROI 可用 | 若某账户某主题不返回 ROI，字段为 None；全局 True 会误导 | **风险** | 改为按账户/视图计算可用性 |
| D16 | 前端 `DATA_STATE` 只有三态（`has_data/no_data/no_permission`） | 后端有 5 态（含 `zero_cost`/`error`） | `base.py:19-24` vs `constants/index.js:97-101` | **映射缺口** | `zero_cost`/`error` 映射到告警区而非 dataState；确保不显示为「无数据」 |
| D17 | `docs/implementation.md:108` | 10 项基准对账一致（账户 1721805372122123，11-05~11-11） | 对账口径含「综合ROI/综合订单成本/1h退款率」 | 可信（实测） | 建议把对账截图/导出附到 `docs/` 作为回归基线 |

| D18 | `docs/implementation.md:47` | 「旧接口对净成交、退款、结算类字段会静默返回空」 | 官方字段表**根本没有这些字段**（只有 9 个整体/预售/补贴指标），根因是"传了未定义 fields" | **原因描述需修正** | 改为「该接口不提供净成交/退款字段，传了会得到 code=0 且 data={}」 |
| D19 | 全仓 | 未接入 `report/live/get` | 该接口金额单位为**千分之一分**，与 `data/get` 的元不同 | **接入前必读** | 若接入，换算 `/100000`；且其「整体ROI」仅直客官方/自运营号可得 |
| D20 | `metric_fields.py` vs 官方 | 仓库 roi 用 `*_overall_roi2_1h`，与乘方"仅净成交"出价目标自洽；但界面同时展示 `pay_roi`（整体支付ROI） | 乘方出价目标不是支付ROI | **展示风险** | `pay_roi` 必须标注「非乘方出价目标，仅作参考」，不得与 roi 并列为同级指标 |
| D21 | `qianchuan.py:48-49` | 新建商品计划用 `uni_aweme/ad/create`（全域写接口） | 乘方主线应走 `overall_video/create`；官方明确 API 不支持乘方放量投放 | **迁移项** | 按 §2.5 迁移；迁移前新建计划仍会在全域下线后失效 |
| D22 | 全仓 | 无「直接/间接」字段引用 | 标准推广 `material/get` 有 `indirect_order_pay_count_7days` 等 7 日字段 | **口径可部分修复** | 若要补间接口径，先验证这些字段对已迁乘方账户是否有值（P1-9），再决定是否引入 |
| D23 | `material_pool_service.py:44-45` | 「报表窗口最多取 180 天」 | `material/get` 页面未写 180 天；180 天只对 `report/*` 有原文 | **表述需限定范围** | 改为「报表接口 180 天；素材清单接口未声明」 |

---

## 5. 待确认项（按优先级）

### P0（影响口径正确性，必须先定）

| 编号 | 问题 | 需要的证据 | 谁能确认 |
|---|---|---|---|
| P0-1 | 「场次成交统一 180 天」在仓库无对应链路：场次为本地派生，官方无场次报表接口；v3 直播分析仅 62 天且无 GMV | ① 千川后台是否存在可导出的「场次/直播场次」报表（截图+导出）；② 该导出字段与时间范围；③ 若来自罗盘，需罗盘侧接口/导出说明 | 业务/运营 + 平台对接 |
| P0-2 | 未传 `data_period` 取 `ALL_DATA`，跨全域→乘方升级的计划会被合并两阶段数据；手册明确合并 ROI 无意义 | 同一计划（有升级记录）同日：`ALL_DATA` / `OVER_ALL_DATA` / `UNI_DATA` 三组 ROI 与消耗数值；后台「乘方数据如何看」三区截图 | 数据口径 + 业务 |
| P0-3 | `roi` 分母到底是「整体消耗」还是「综合成本（含佣金）」 | 同账户同日：`total_prepay_and_pay_settle_overall_roi2_1h` 与 `净成交/stat_cost_for_overall_roi2`、`净成交/stat_cost_for_roi2` 两个反算值比对 | 数据口径 |
| P0-4 | 三视图「合计」的消耗含品牌、ROI 不含品牌，是否接受该不对称 | 产品确认 + 界面标注方案（当前已标注，需确认文案是否够） | 业务产品设计师 |
| P0-5 | 乘方「消耗」到底是 `stat_cost_for_overall_roi2`（综合成本含佣金）还是纯投放消耗；开启 `alliance_commision_switch` 后二者不等 | 同账户同日：分别取 `stat_cost_for_roi2` 与 `stat_cost_for_overall_roi2` 对比；后台「综合成本」字段截图 | 数据口径 + 业务 |

### P1（影响接口可用性判断）

| 编号 | 问题 | 需要的证据 | 谁能确认 |
|---|---|---|---|
| P1-1 | 标准推广 `report/ad/get` 是否覆盖乘方/全域计划 | 对已迁乘方账户跑一次 `report/ad/get`（同窗口）：返回 0 行 / 全零 / 报错，三者择一记录 | 后端 |
| P1-2 | `uni_promotion/list` 是否真的不含全店托管 | 同账户同日：`list`（两种 `adlab_scene`）的 ad_id 集合 vs 报表 ad_id 集合差集，落日志 | 后端 |
| P1-3 | `zero_cost` 与「真实零消耗」如何区分 | `config/get` 对目标 topic 的 metrics 声明 + 后台截图 | 后端 |
| P1-4 | 官方 `total_refund_order_gmv_for_roi2_1h_rate` 恒 0 的适用范围（账户/素材/商品/画面） | 各 topic 同日该字段值 vs 自算值对照表 | 后端 |
| P1-5 | `promshop/product/get` 的时间范围限制（文档未写 180 天） | 用 181 天窗口调用，记录是否报 40000 | 后端 |
| P1-6 | `*_overall_roi2_*` 字段的官方中文定义 | 抓取 `config/get` 返回的 `metrics[].name/description`（这是唯一权威来源） | 后端（一次调用即可） |

| P1-7 | `config/get` 实际返回（各乘方 topic 的 metrics/dimensions/query_limit/unit） | 一次带 Access-Token 的调用（仓库无凭证、本机未登录）——这是本轮唯一被硬阻塞的核实项 | 后端（有 token 的人） |
| P1-8 | `report/live/get` 的「整体ROI / 整体成单率」对非直客账户是否真的不可用（官方写"仅支持直客客户的官方/自运营抖音号"） | 用非直客账户调用，看字段是缺省还是 0 | 后端 |
| P1-9 | 标准推广 `material/get` 的 7 日直接/间接字段，对**已迁乘方**的账户是否仍有值 | 对账户 1721805372122123 取近 7 日 `material/get`，看 `indirect_order_pay_count_7days` 是否非空 | 后端 |

### P2（口径完善，不阻塞）

| 编号 | 问题 | 需要的证据 |
|---|---|---|
| P2-1 | `OVERALL_ROI_PRODUCT_PRODUCT`（乘方商品-商品数据）可否替代 `ad/product/get` 做商品维度 | 同账户同日两接口数值比对 |
| P2-2 | `OVERALL_ROI_LIVE_MATERIAL_LIVE` 的 `*_fork` 字段清单是否完整（展示/点击用了 exclude_video 字段） | `config/get` 该 topic 的 metrics 全量清单 |
| P2-3 | 结算类新字段（结算率）是否可用于「净成交质量」看板 | 字段稳定性观察 7 天 |
| P2-4 | 24h 净成交字段是否已开放 | 用 `_24h` 后缀调用，记录 code/message |

---

## 6. 官方文档索引（本次核实引用）

1. 权限点与接口关系 — https://open.oceanengine.com/labels/12/docs/1699625068225550
2. 获取千川数据报表数据（`report/uni_promotion/data/get`） — https://open.oceanengine.com/docs/1823297941140569
3. 获取千川数据报表-可用维度和指标（`report/uni_promotion/config/get`） — https://open.oceanengine.com/labels/12/docs/1823296280645708
4. 获取投放计划数据（`report/ad/get`） — https://open.oceanengine.com/labels/12/docs/1697466415173644
5. 获取投放账户数据（`report/advertiser/get`） — https://open.oceanengine.com/docs/1697466393573376
6. 获取素材数据（`report/material/get`） — https://open.oceanengine.com/labels/12/docs/1745207002572807
7. 获取千川投放计划列表（`uni_promotion/list`） — https://open.oceanengine.com/labels/12/docs/1771195810853899
8. 获取全店托管计划下商品列表（`promshop/product/get`） — https://open.oceanengine.com/labels/12/docs/1870062108453964
9. 获取全域投放直播间维度数据 — https://open.oceanengine.com/labels/12/docs/1786235355858947
10. 获取全域投放抖音号维度数据 — https://open.oceanengine.com/labels/12/docs/1786236031165513
11. 获取全域投放账户维度数据（旧 `report/uni_promotion/get`） — https://open.oceanengine.com/labels/12/docs/1770675169146947
12. 直播间分析报表【新】（`v3.0/report/live_room/analysis/get`） — https://open.oceanengine.com/labels/7/docs/1844117189152843
13. 获取今日直播数据 — https://open.oceanengine.com/docs/1763406675800128
14. 获取账户余额 — https://open.oceanengine.com/docs/1783322092364800
15. 创建调控任务 — https://open.oceanengine.com/docs/1825827435645963
16. 修改任务调控状态 — https://open.oceanengine.com/docs/1825827367287017
17. 修改调控任务投放时长 — https://open.oceanengine.com/docs/1848754090824768
18. 获取全域投放计划下素材 — https://open.oceanengine.com/labels/12/docs/1804363488115850
19. 获取计划素材（`material/ad/get`） — https://open.oceanengine.com/labels/12/docs/1816411517288523
20. 获取计划（`ad/get`） — https://open.oceanengine.com/labels/12/docs/1697467544882191
21. 获取账户下素材列表和数据 — https://open.oceanengine.com/labels/12/docs/1810701753348235

（v1.1 新增，均已用浏览器取到正文）

22. 新建乘方商品投放计划（`overall_video/create`） — https://open.oceanengine.com/docs/1872485038037385
23. 新建乘方直播投放计划（`overall_live/create`） — https://open.oceanengine.com/docs/1871954016096256
24. 全域计划升级为乘方计划（`ad/overall_marketing/update`） — https://open.oceanengine.com/docs/1866761206705753
25. 获取素材数据（`report/material/get`） — https://open.oceanengine.com/labels/12/docs/1745207002572807
26. 获取计划素材（`material/ad/get`） — https://open.oceanengine.com/labels/12/docs/1816411517288523
27. 获取账户下素材列表和数据（`material/get`） — https://open.oceanengine.com/labels/12/docs/1810701753348235
28. 获取今日直播数据（`report/live/get`） — https://open.oceanengine.com/docs/1763406675800128
29. 获取全域投放数据（旧 `report/uni_promotion/get`） — https://open.oceanengine.com/labels/12/docs/1770675169146947
30. 获取账户余额（新）— https://open.oceanengine.com/docs/1783322092364800（权限点已定位到「查询账户钱包 25101000」）

---

## 7. 维护约定

1. 新增/变更任何指标，先跑 `report/uni_promotion/config/get` 取 `metrics[].field/name/unit/description`，把官方中文名与单位写入 §3.2，再改代码。
2. 任何「平台没有该字段」的结论，必须附 `config/get` 的 metrics 清单或官方字段表链接；禁止用「文档没写」推「平台不支持」。
3. 任何 180 天/62 天/90 天限制，必须写清是「接口声明」「实测」「业务约定」中的哪一种。
4. 业务约定类口径（直接成交、合计含品牌）必须在字段旁标注「业务约定」，不得表述为平台口径。
5. 本文件与 `docs/implementation.md` 冲突时，以本文件的【官】/【实】条目为准；`implementation.md` 待按 §4 修正。
6. **乘方主线约定**：报表取数一律显式传 `data_period`；计划列表一律显式传 `adlab_scene`；新增任何依赖 `SITE_PROMOTION_*` 或 `uni_aweme/*` 写接口的代码，必须在 PR 说明里给出"全域下线后的替代路径"。
7. 文档正文没写的，只能标注「页面未写」，不得写成「平台不支持」；两者之间必须有一次真实调用或后台截图作为证据。
