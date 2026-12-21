# 项目记忆：千川盯盘台

最后更新：2026-12-21，对应 master HEAD cbdf5d3

## 业务硬约束（来自千川官方手册，2026-12）
参考文档：`docs/千川乘方与全店托管业务规则.md`（拆解自《巨量千川商品全店托管产品手册》《千川乘方产品手册》）

- 全店托管：同一投放账户有且只有一条托管计划（与直播计划同性质），开启后系统自动优选全店商品（含新品）投放，无需手动选品。
- 互斥关系：同一投放账户内，全店托管与商品自选可同时使用；但**同一商品不能同时投自选和托管**。在商品自选中选中托管内商品并成功建计划后，该商品自动从全店托管计划排除。
- 商品自选：同一抖音号、同一商品只能建一条自选计划。因此无多抖音号授权时，**一个商品有且只有一条计划归属**（自选或托管）。
- 全店托管不能同时在乘方和全域下开启。
- 手册口径冲突：托管手册称可投「全部授权+新增抖音号」，乘方手册称仅「可投商城」抖音号，未定论。

## 结论依据规则（2026-12-06 用户明确要求）
- 口径类结论必须同时给出**官方文档原文/链接**或**接口字段名 + 实测值**作为依据，禁止用「非视频差额」等间接指标反推归因后再当结论输出。
- 无字段支撑的判断要显式标注为「推断，无接口字段支撑」，并说明需要什么数据才能证实。
- 归因规则以《千川乘方/全域的核心归因基础规则》为准：https://my.feishu.cn/docx/TQmJdD2aqo1AinxnNLicTpj4nuh
- 对比数值时必须先确认本地快照时间与页面显示是否同源同刻，避免把「旧快照」当成「口径差异」解释。

- 文档未写 ≠ 平台不支持；某字段/主题是否可用，以 `report/uni_promotion/config/get` 运行时返回的 metrics 声明为准。

## 平台数据边界（2026-12-19 核实修正，v1.1 乘方主线）
- 180 天不是全局常量，按接口/主题声明：全域取数由 `report/uni_promotion/config/get` 的 `query_limit.max_day` 运行时返回（另有 `max_day_by_day`/`max_day_by_hour`/`earliest_day`）；标准推广为「起始日≥今日−180」+ 跨度≤180（无粒度）/≤30（日）/≤7（小时）；`uni_promotion/list` 近 180 天。
- 场次无官方报表接口，仓库场次为本地派生（状态事件 + 5 分钟快照）；`v3.0/report/live_room/analysis/get` 最大 62 天、只有消耗与互动、无 GMV/ROI，不能回补更早场次 GMV。
- 乘方/全域接口为 `report/uni_promotion/*` 与 `uni_promotion/*`；标准推广（`report/ad/*`、`ad/material/get`、`material/ad/get`）「不覆盖乘方/全域」官方未写明，属待实测（P1-1）。
- `uni_promotion/list` 不返回全店托管计划为**实测结论**（官方未写明）；托管计划需通过报表 `ad_id` + `promshop/product/get` 获取，该接口不返回计划名。
- 全链路只有 product_id（SPU），没有 SKU（官方字段清单与仓库 M0 双重确认）。
- 乘方/全域无直接/间接成交拆分字段（官方字段只有整体/净成交）；「推商品计划素材产生的消耗与成交即直接成交」为业务约定，界面必须标注，不得表述为平台口径。标准推广素材 `material/get` 才有 7 日间接字段（`indirect_order_pay_count_7days` 等），不能直接用于乘方。
- `OVERALL_ROI_*` 官方中文名是「乘方」，`SITE_PROMOTION_*` 才是「全域」。仓库把 `OVERALL_ROI_LIVE_AWEME`/`OVERALL_ROI_PRODUCT_PROJECT` 称作「直播全域/商品全域」属命名错误，需统一修正。
- 所有账户已切乘方，全域后续下线：报表取数一律显式传 `data_period`，计划列表一律显式传 `adlab_scene=OVERALL_PROJECT`。

## 千川接口与指标口径契约（2026-12-19 核实 v1.1）
> 依据：30 篇官方文档（open.oceanengine.com/labels/12）+ 仓库代码/实测（文件:行）+ 现有 docs 交叉核对。
> 证据：【官】官方原文/链接；【实】仓库实测；【档】文档存在未实测；【推】推断无字段支撑（需写明还缺什么证据）；【不】明确不可获取。
> 完整版 622 行（逐接口参数、字段字典、23 条差异、P0/P1/P2 待确认）见本次交付文档 `qianchuan-api-metrics-contract.md`；本节为可直接执行的结论层（已覆盖全部接口与口径结论）。

### 0. 乘方主线（所有账户已切乘方）
1. 乘方出价只支持净成交：`overall_live/create` 的 `deep_external_action` 默认 `AD_CONVERT_TYPE_LIVE_PURE_PAY_ROI`，官方原文「乘方仅支持净成交」。乘方主指标必须是净成交族（`total_prepay_and_pay_settle_overall_roi2_1h` / `total_order_settle_amount_for_roi2_1h`），不得用整体支付ROI替代或并列同名。
2. 乘方主题官方中文名：`OVERALL_ROI_LIVE_AWEME`=乘方直播间-抖音号、`OVERALL_ROI_PRODUCT_PROJECT`=乘方商品-计划、`OVERALL_ROI_PRODUCT_PRODUCT`=乘方商品-商品、`OVERALL_ROI_LIVE_MATERIAL_VIDEO`=乘方直播间-素材、`OVERALL_ROI_LIVE_MATERIAL_LIVE`=乘方直播间-直播间画面。
3. `data_period`：`ALL_DATA`（整体，默认）/`OVER_ALL_DATA`（乘方期间）/`UNI_DATA`（全域期间），仅乘方主题可传。仓库当前不传=整体数据，必须显式化并落库（P0-2）。
4. 乘方创编权限点 `200000064`，覆盖 `overall_video/*`、`overall_live/*`、`overall/suggest/roi/get`、`overall_aweme/list`、`overall_star_product/get`；升级接口 `ad/overall_marketing/update` 例外走 `21010000`。
5. 乘方创编硬限制：API 不支持创建乘方放量投放计划；达人ADV 不支持乘方操作；有号商家 `aweme_uid` 必填，无号商家用 `no_aweme_id=true` 投商城。
6. 成本项开关会改变「消耗」外延：`star_task_material_switch`（星选素材）、`alliance_commision_switch`（达人佣金优化）、`enable_aigc_creative`（AIGC）。开启佣金优化后 `stat_cost_for_overall_roi2`（综合成本含佣金）≠ 纯投放消耗，展示「消耗」必须标明是否含佣金（P0-5）。
7. 仓库现状：账户级、素材小时、商品计划三个维度已按乘方主题取数；账户 1721805372122123 在 11-05~11-11 的 10 项基准与后台对账一致。

### 1. 全域兼容与下线影响（SITE_PROMOTION_* / UNI_PROJECT）
1. 报表层零依赖 `SITE_PROMOTION_*`（全仓 grep 确认），现有取数不受影响。
2. 真正依赖全域的只有三处：`uni_promotion/list` 默认 `UNI_PROJECT`（必须显式传 `OVERALL_PROJECT`）；新建商品计划走 `uni_aweme/ad/create`（需迁移 `overall_video/create`）；计划升级 `ad/overall_marketing/update`（下线后改为直接新建乘方计划）。
3. 全域历史数据不会随下线消失（升级是剪切迁移，数据在乘方计划下），但 `data_period=UNI_DATA` 分区可能先停止返回 → 监控 + 冻结快照。
4. 11 项逐条影响清单见契约 §2.8；唯一需要改代码的写路径是「新建商品计划」。
5. 新代码禁止依赖默认值：列表显式 `adlab_scene`，报表显式 `data_period`；新增依赖 `SITE_PROMOTION_*` 或 `uni_aweme/*` 写接口的代码，PR 必须说明全域下线后的替代路径。

### 2. 接口总表
> 路径前缀省略：`/open_api/v1.0/qianchuan/`；`v3.0/`、`brand/`、`/account/fund/get` 已单独标注。状态：✅仓库实测可获取／📄文档存在未实测／⛔不可获取。权限点为官方代表值。

| 接口 | 用途 | 权限点 | 状态 |
|---|---|---|---|
| `report/uni_promotion/data/get` | 乘方/全域报表统一取数 | 22100600 | ✅ |
| `report/uni_promotion/config/get` | 可用维度/指标/单位/时限（字段闸门） | 22100600 | 📄 仓库未接入，建议作为接真第一道校验 |
| `report/uni_promotion/get` | 旧全域账户维度（9 字段，无净成交/退款/分页） | 22100600 | ✅ 成交类不可用，已弃用 |
| `report/uni_promotion/dimension_data/author/get` | 抖音号维度 | 22100600 | 📄 |
| `report/uni_promotion/dimension_data/room/get` | 直播间维度 | 22100600 | 📄 |
| `report/ad/get` | 标准推广计划报表（直接成交体系） | 22101100 | 📄 |
| `report/advertiser/get` | 标准推广账户报表 | 22101000 | ✅ 迁乘方账户返回全零 |
| `report/material/get` | 标准推广素材报表（180 天双限制） | 22100100 | 📄 正文已核实，仓库未调用 |
| `report/ad/material/get` | 计划下素材报表 | 22100100 | 📄 正文未核实 |
| `report/live/get` | 今日直播单日数据（金额单位千分之一分） | 22100400 | 📄 正文已核实 |
| `report/today_live/*`、`today_live/room/*` | 直播大屏 | 22100400 | 📄 字段未核实 |
| `v3.0/report/live_room/analysis/get` | 直播分析（最大 62 天，无 GMV/ROI） | 电商直播数据 | 📄 |
| `report/custom/get` | 自定义报表 | 300000001 | 📄 |
| `report/all_promotion/get` | 投放账户维度 | - | 📄 |
| `brand/report/ad/get` | 品牌广告计划（只读） | 200000043 | ✅ 仅 stat_cost 实测 |
| `brand/report/advertiser/get` | 品牌广告账户 | 200000043 | 📄 |
| `uni_promotion/ad/material/get` | 乘方/全域计划素材 | 21010000 | ✅ |
| `file/video/aweme/get` | 抖音号主页视频（无创建时间） | - | ✅ |
| `video/get` | 千川素材库视频（含 create_time） | - | ✅ |
| `ad/material/get` | 计划素材（标准推广） | 300000013 | ✅ |
| `material/get` | 账户素材列表+数据（含 7 日直接/间接） | 300000013 | 📄 正文已核实 |
| `material/ad/get` | 素材→计划反查（一次一个素材） | 300000013 | 📄 正文已核实 |
| `ad/material/delete` | 删除计划素材 | 300000012 | 📄 |
| `uni_promotion/ad/material/add`、`delete` | 全域计划增删素材（画面素材不可改） | 21010000 | ✅ |
| `file/video/ad`、`file/image/ad`、`file/video/delete` 等 | 上传/删除素材 | 23101000 | 📄 |
| `image/get`、`carousel/get`、`carousel/aweme/get` | 图片/图文素材获取 | 23101100 | 📄 |
| `uni_promotion/list` | 计划列表+状态（显式 `adlab_scene`） | 21010000 | ✅ |
| `uni_promotion/ad/detail` | 计划详情 | 21010000 | ✅ |
| `uni_promotion/ad/status/update` | 计划状态 | 21010000 | ✅ |
| `uni_promotion/ad/budget/update` | 计划预算 | 21010000 | ✅ |
| `uni_promotion/ad/roi2_goal/update` | 计划 ROI 目标（1h 内调会使成本保障失效） | 21010000 | ✅ |
| `uni_promotion/promshop/product/get` | 全店托管计划商品（无计划名/无 SKU） | 21010000 | ✅ |
| `uni_promotion/ad/product/get` | 全域计划商品（fields 只收指标） | 21010000 | ✅ |
| `uni_promotion/product/get` | 商家可投全域商品 | 21010000 | ✅ |
| `uni_promotion/product/aweme/get` | 达人可投全域商品 | 21010000 | 📄 |
| `product/available/get` | 可投商品（标准推广） | 21121000 | ✅ |
| `shop/authorized/get` | 客户绑定店铺 | 21121000 | 📄 |
| `aweme/authorized/get`、`uni_aweme/authorized/get` | 已授权抖音号 / 可投全域抖音号 | 21121000 | ✅ |
| `shop/get` | 店铺账户信息 | 20121000 | 📄 |
| `shop/advertiser/list` | 店铺关联千川账户 | 20121100 | 📄 |
| `uni_promotion/authorizable_shop/list` | 商品全域可授权店铺 | 21010000 | 📄 |
| `uni_promotion/authorization/apply` | 全域投放授权申请 | 21010000 | 📄 |
| `uni_aweme/ad/create`、`update` | 新建/编辑全域商品计划（需迁移） | 21010000 | ✅ 多品结构待补 |
| `overall_video/create`、`update` | 新建/编辑乘方商品计划 | 200000064 | 📄 仓库未接入 |
| `overall_live/create`、`update` | 新建/编辑乘方直播计划（仅净成交） | 200000064 | 📄 仓库未接入 |
| `overall/suggest/roi/get` | 乘方建议支付ROI | 200000064 | 📄 字段未核实 |
| `overall_aweme/list` | 乘方创编抖音号列表 | 200000064 | 📄 字段未核实 |
| `overall_star_product/get` | 乘方星选素材可投商品 | 200000064 | 📄 字段未核实 |
| `ad/overall_marketing/update` | 全域计划升级乘方（剪切迁移） | 21010000 | 📄 |
| `uni_promotion/ad/control_task/create|list|update|budget/update|duration/update|status/update` | 调控任务（素材追投/一键起量） | 200000037 | ✅ list 不传 fields 时 metrics=null |
| `uni_promotion/ad/control_task/smart_control/create|status/update` | 一键控量 | 200000037 | ✅ 写；查询 404 ⛔ |
| `roi/goal/update`、`ad/budget/update`、`ad/status/update` | 标准推广改 ROI/预算/状态 | 21101000 | 📄 |
| `account/budget/get`、`update` | 账户日预算（不限返回 0，看 unlimited） | 200000001 | 📄 |
| `account/balance/get` | 账户余额（单位 1/100000 元，共享钱包全 0） | 25101000 | ✅ |
| `v3.0/account/fund/get` | 账户钱包（分，含共享子钱包） | 25101000 | ✅ |
| `advertiser/type/get` | 客户角色 | - | 📄 |
| `advertiser/info` | 客户信息 | 20101000 | 📄 |
| `ad/quota/get` | 客户 quota | 20121101 | 📄 |
| 搜索抢首屏 | 无开放接口 | - | ⛔ |
| 人群包级追投 | 仅素材级追投 | - | ⛔（部分） |
| SKU 级任何指标 | 无字段（仅 product_id） | - | ⛔ |
| 乘方/全域直接/间接成交拆分 | 无字段（只有整体/净成交） | - | ⛔ |
| 分钟级（1/5 分钟）消耗 | 无接口（自建快照差分近似） | - | ⛔ |
| 24 小时净成交 | 未验证，仓库仅 1h | - | ⛔ |
| 超 180 天报表 / 超 62 天直播分析 | 接口限制 | - | ⛔ |
| 品牌竞价建改计划 / 素材标签 / 托管计划名 | 只读或无接口 | - | ⛔ |

### 3. 指标口径硬规则
1. **三视图不可混算**：直播=`OVERALL_ROI_LIVE_AWEME`（promotion_scope=live）、商品=`OVERALL_ROI_PRODUCT_PROJECT`（product），“合计”只在查询期相加、不落库（唯一键含 promotion_scope，相加必双计）；合计消耗含品牌、ROI 分母不含品牌，界面必须标注不对称。
2. **roi / pay_roi / refund_rate 不可互换**：`roi`=`total_prepay_and_pay_settle_overall_roi2_1h`（净成交综合ROI，倍）；`pay_roi`=`total_prepay_and_pay_order_roi2`（整体支付ROI，倍，非乘方出价目标，必须标注“仅参考”）；`refund_rate`=1h 退款金额 ÷ 整体成交金额 ×100（自算）。
3. **官方退款率字段恒 0**：`total_refund_order_gmv_for_roi2_1h_rate` 在素材/账户维度实测恒 0，一律自算；不得把“字段为 0”读成“零退款”，也不得用退款金额 ÷ 净成交金额。
4. **只有 1h 净成交**：净成交金额/订单/ROI 均为 `*_1h` 口径，界面不得出现“24 小时净成交”；24h 字段未实测（P2-4）。
5. **单位**：`unit=10` → 24.98 表示 24.98%；ROI 97.68=97.68 倍；`OVERALL_ROI_LIVE_MATERIAL_LIVE` 非 fork 字段为分（必须用 `*_fork`）；账户余额 v1 为 1/100000 元、v3 为分、`report/live/get` 为千分之一分。
6. **三态互不替代**：`permission_denied`（code=40002）、`empty`（code=0 且 rows 空）、`zero_cost`（code=0、rows 非空但消耗合计 0）、`error`（其它码/网络）。`zero_cost`/`error` 走告警区，不得显示成“无数据”或“没投”；字段缺失一律 NULL + 前端「—」，禁止 0 顶替。
7. **直接/间接成交**：乘方/全域无此拆分字段；“推商品计划素材消耗与成交=直接成交”是业务约定，必须标注“非平台字段”；标准推广 `material/get` 的 7 日直接/间接字段对已迁乘方账户是否有值未验证（P1-9），未证实前不得引用。
8. **data_period 是长期参数**：乘方期间/全域期间两个分区都挂在乘方计划下；不显式传会让两阶段混算（P0-2）。

### 4. 与仓库差异（23 条，编号供 issue 引用）
D1 命名：`OVERALL_ROI_*` 被称“直播全域/商品全域”，官方是“乘方”，需改。
D2 未传 `data_period`，默认整体数据，跨阶段计划会混算（P0）。
D3 `implementation.md` 说“不要传 page/page_size”，与官方及仓库代码矛盾，删除。
D4 product 主题消耗字段文档写 `stat_cost_for_roi2`，代码用 `stat_cost_for_overall_roi2`，按主题分列。
D5 “计划/素材维度待确认”已过期，现均已实现。
D6 `roi` 分母文档写“消耗”、代码写“综合成本（含佣金）”，两者矛盾（P1）。
D7/D8 “全域报表只有日粒度”与代码小时取数矛盾（低风险）。
D9 旧接口“静默空”应改为“字段未定义，传了得到 code=0 + data={}”。
D10 “核心报表统一 180 天”部分不成立：拆为接口级 180 天 + 场次本地派生。
D11 “标准推广不覆盖乘方/全域”官方未写明，待实测（P1-1）。
D12 “list 不返回全店托管”为实测结论，官方未声明（P1-2）。
D13 账户级 ROI 目标靠计划 roi2_goal 聚合，保持一致。
D14 推商品报表“90 天/回溯 180 天”为实测，注明来源。
D15 `ROI_AVAILABLE=True` 全局声明会误导，应按账户/视图计算。
D16 前端 DATA_STATE 三态缺 zero_cost/error 映射。
D17 10 项基准对账可信，建议附截图作回归基线。
D18 旧接口净成交空的原因描述需修正（未定义字段）。
D19 `report/live/get` 单位千分之一分，接入需 /100000。
D20 `pay_roi` 与乘方净成交出价目标错位，展示需降级。
D21 新建商品计划仍用 `uni_aweme/ad/create`，全域下线后失效，需迁 `overall_video/create`。
D22 若要补间接口径，先验证标准推广 `material/get` 字段对乘方账户有值（P1-9）。
D23 “报表窗口最多 180 天”需限定为 `report/*`，`material/get` 页面未写。

### 5. 待确认（按优先级）
- P0-1 场次成交 180 天无对应链路：场次本地派生，官方无场次报表，v3 仅 62 天且无 GMV。需后台是否存在场次报表的截图/导出。
- P0-2 未传 `data_period` 会合并两阶段：需同计划（有升级记录）同日 ALL/OVER_ALL/UNI 三组 ROI 与消耗。
- P0-3 `roi` 分母是整体消耗还是综合成本（含佣金）：需同日 `*_overall_roi2_1h` 与两个反算值比对。
- P0-4 合计视图消耗含品牌、ROI 不含品牌是否接受：需业务产品设计师确认文案。
- P0-5 乘方“消耗”是 `stat_cost_for_overall_roi2` 还是纯投放消耗：需两字段同日对比 + 后台截图。
- P1-1 标准推广 `report/ad/get` 是否覆盖乘方计划：对已迁乘方账户跑同窗口，记录 0 行/全零/报错。
- P1-2 `uni_promotion/list` 是否真不含全店托管：两种 adlab_scene 的 ad_id 集合 vs 报表差集。
- P1-3 zero_cost 与真实零消耗如何区分：config/get 声明 + 后台截图。
- P1-4 官方退款率恒 0 的适用范围：各 topic 同日字段值 vs 自算值。
- P1-5 `promshop/product/get` 是否 180 天：用 181 天窗口调用记录报错。
- P1-6 `*_overall_roi2_*` 官方中文名：抓 config/get 的 metrics name/description。
- P1-7 config/get 实际返回（各乘方 topic 的 metrics/dimensions/query_limit/unit）：需一次带 Access-Token 调用（当前唯一硬阻塞）。
- P1-8 `report/live/get` 整体ROI 对非直客账户是否可用：非直客账户调用看缺省还是 0。
- P1-9 标准推广 `material/get` 7 日直接/间接字段对已迁乘方账户是否有值：账户 1721805372122123 近 7 日调用。
- P1-10 调控任务在投上限计数键：代码按 `plan_id` 单计划预检，界面写「同一抖音号 40 个」；多计划合计超 40 会半途失败（`boost_service.py:60-61/411-413`、`qianchuan.py:922-929/986`、`BatchView.vue:308`）。待实测：不传 `ad_id` 的 `control_task/list` 汇总 PROCESSING 数、`partial` 分页、时间窗口径。
- P2-1 `OVERALL_ROI_PRODUCT_PRODUCT` 能否替代 `ad/product/get`；P2-2 画面 `*_fork` 字段清单；P2-3 结算率字段稳定性；P2-4 24h 净成交是否开放。

### 5.1 P1 核实结果（2026-12-19，三基线）
产出（共享盘）：`（团队共享盘）/qianchuan-p1/`
- `c-conclusions.md`（478 行）、`field-dictionary.md`（216 行）、`frontend-json-samples.md`（451 行）、`test-baseline.md`（159 行）、`qianchuan-api-metrics-contract-v1.2.md`（836 行，v1.1 全文 + §8.8/§8.9 增补）、`evidence/`（新增 5 条，README 69 行）。
- 仓库零改动；复核分支 `p1-review-p0-migration` @ `d0c2ac8`、`p1-review-a5de4b8` @ `a5de4b8`，未 commit/push。

基线差异：
- master `de6ca3e`：`/api/v1/system/contract` 404，实际为 `/meta/system`。
- P0 `d0c2ac8`：`/system/contract` 200；无 token 时 `status=error`、4 topic 全 error、`metrics=[]`、`max_day=null`，不抛 5xx；`/m0/status` 空库仍 500（`KeyError: 'binding'`，`api/v1/m0.py:23` / `m0_service.py:1178-1190`，D24 未修；基线 C `a5de4b8` 已关闭，见下）。
  - `/system/contract` topic 子字段 8 个（status/reason/code/metrics/dimensions/max_day/max_day_by_hour/raw）；`/api/v1/system/readiness` 不存在，readiness 用 `GET /api/v1/m0/status` 的 `readiness{state,label,bindingRate,thresholds,message}` + `GET /health`。
- `d0c2ac8` 已显式 `data_period`：`config.py:70` 默认 `OVER_ALL_DATA`，`/meta/system.reportDataPeriod`，`tests/test_p0_report_contract.py:53-99` 守门；P0-1 参数部分落地，C-2 展示口径仍未确认。
- `d0c2ac8` 新增 `count_active_control_tasks`（`qianchuan.py:1019-1064`）：按账户聚合两 scene 的 PROCESSING 去重求和；取数失败/不完整 → `ACTIVE_TASK_COUNT_UNKNOWN`。
- 基线 C `feat/p1-backend` `a5de4b8`（远端 HEAD 任务看到 `5a1f910`，设计师报 `959b003`，待对齐）：
  - D24 已关闭：`/m0/status` 空库 **200**；`window=null`、`binding.denominator/allFour/rate=0`、`readiness.state=未就绪`、`mixedScope=0`、`tableStats` 全 0、`topGaps[0].code=snapshot`；证据 `evidence/p1-a5de4b8-m0-status-200-empty.json`。
  - D34 已关闭：`fetch_control_tasks` 的 `plan_id` 必填（`qianchuan.py:981-986`）；`count_active_control_tasks` 逐计划带 `ad_id`、双 scene、task_id 去重、`strict=True` 翻页（`qianchuan.py:1111-1182`）；`30+25=55`；失败 degraded/unavailable 且阻断（`boost_service.py:614-627`）；40 降为「本地保守阈值」，文案写明平台未实测。平台 40 语义仍缺 token；账户=抖音号仍是业务假设。
  - D27 已闭环：`/batch/control-tasks` 200 恒带 `partial/messages`（`batch.py:1090-1092,1131-1178`）。
  - 新 D36 前端 `BatchView.vue:308` 仍写「合计上限 40 个」，跨分支未同步；D37【推】直播 `list_control_task_plan_ids` 只取 1 条主计划，多直播计划可能漏计；D38 `qianchuan.py:1008` 死注释仍称 `ad_id` 可选。

关键结论：
1. C-8：平台「同一抖音号 40 个」仍待确认——官方 `control_task/list`/`create` 均无「40」或上限条款，超限 `code`/`message`、不带 `ad_id` 的平台行为都缺 token 实测。基线 A 代码按单 `plan_id` 比 40，业务规则成立时系统性低估；基线 B 改账户级聚合但去掉官方必填 `ad_id`，并以「一账户=一抖音号」为前提（仓库有 `aweme/authorized/get`，前提未证）；`test_live_auto_boost_guard.py:821-835` 把该假设固化成期望，不能作 P0-5 验收证据（D34；a5de4b8 已关闭：逐计划带 `ad_id` 求和，`30+25=55`；平台 40 仍未实测）。
2. C-3：代码落库 `MetricPoint.roi` 取 `*_overall_roi2_1h`，看板用 `settle / cost` 重算，`cost=stat_cost_for_overall_roi2`（综合成本，`dashboard_service.py:245,271,649`），与 `docs/implementation.md:131`「净成交金额/消耗」冲突；平台层反算仍缺 token。
3. `/batch/control-tasks` 曾丢 `partial`（D27），a5de4b8 已闭环：200 恒带 `partial/messages`。
4. C-1 接口侧结论成立：场次本地派生，官方无场次报表，v3 直播分析仅 62 天且无 GMV/ROI；后台是否有场次报表导出未实测。
5. C-4 为业务产品确认项；C-6 阈值不替业务定；C-2/C-5/C-6/C-7 与 P1-7 `config/get` 仍缺证据。缺口均已写「怎么取」，拿到 token/导出样例后回填契约 v1.2。

### 5.2 P1-8 台账与 24h 标签定义（2026-12-19）
- 产出：`（团队共享盘）/qianchuan-p1/p1-8-action-ledger-and-24h-label.md`（v1.1，352 行）、`p1-8-test-baseline.md`（270 行，24 条用例）。
- v0 决策回填 10 条 + 顺带覆盖 2 条（Q14/Q15）；仍待 Q2/Q6/Q7/Q8/Q9/Q16；Q13 派生 N1 ΔROI 用哪个字段、N2 +20% 是相对变化率还是绝对百分点、N3「订单≥3」是整体还是净成交订单，均未定。
- 设计师口径（2026-12-19）：Q2/Q6/Q7/Q8/Q9/Q16 与 N1-N3 不单独拍，等业务对 v0 统一确认；保持待确认、不进验收。实现骨架可先做，涉及 Q10/计划级小时数据/Q5 调度的用例维持 skip/预期失败。
- Q10 是总闸门：Q10 关闭前对外 `label` 只能 `pending_confirm`，内部另记 `candidate_label`；P1-8「24h 后自动效果标签」只能交付「自动生成 + 待确认」。
- `_1h` 是「1 小时退款剔除」的净成交口径，可按 `range_stat_time_hour` 分小时取（素材级已实现 `material_board_service.py:60-84`）；真正缺口是**计划级小时数据无通路**（账户级 `fetch_hourly_cost` 只有消耗），计划类动作效果评估需后端补管道。
- Q5 站内提醒无调度基础设施：仓库只有 `live_scheduler.py` 两条直播线程，无到期扫描；需补定时器，用例 T-P18-19 用注入时钟。
- 工作区副本被环境自动提交为 v1.0 旧版（`feat: update workspace`），权威版本以共享目录 v1.1 为准；未改仓库、未 commit。

### 6. 维护约定
1. 新增/变更指标先跑 `config/get`，把官方 field/name/unit/description 写入字段字典再改代码。
2. “平台没有该字段”必须附 config/get metrics 清单或官方字段表链接；禁止用“文档没写”推“平台不支持”。
3. 180/62/90 天限制必须写清是“接口声明 / 实测 / 业务约定”。
4. 业务约定口径（直接成交、合计含品牌）必须标注“业务约定”，不得写成平台口径。
5. 与 `docs/implementation.md` 冲突时，以本契约的【官】/【实】条目为准；implementation.md 按 §4 修正。
6. 乘方主线：报表显式 `data_period`；列表显式 `adlab_scene`；新增依赖 `SITE_PROMOTION_*` 或 `uni_aweme/*` 写接口的代码，PR 必须给全域下线后的替代路径。

## 盯盘台实现要点
- 商品库/素材库共用 `DateRangePicker` 日期口径控件；口径表集中在 `catalog_library_service.py`。
- 商品整体口径表 `fact_plan_product_daily`，素材日表 `fact_material_daily`（仅视频素材 `roi2_material_type_v3=3`），关系表 `bridge_plan_material`、`bridge_plan_product`、`bridge_material_session`。
- 同步节奏：`PRODUCT_CATALOG_INTERVAL_SECONDS=1800`（30 分钟一轮），当天快照每轮重刷，商品基础库与计划关系每天一次。
- 后端是 Windows 服务 `QianchuanConsole`（SYSTEM 运行），重启需提权：`backend/scripts/restart_service.ps1`；新接口/新字段必须重启才生效。
- 历史日补采：「有成功记录就跳过」是坑，必须校验「结算完成 + 库内计划覆盖报表计划」才算成功。

## 2026-12-20/21 直播链路与视频学习层改动

### 直播大屏调控计数（c8761c5）
- `ControlTaskInlineTable.vue` 状态变更成功后 emit `changed`（advertiserId/action/taskIds/materialCount）；`LiveControlTaskDialog.vue` 透传。
- `LiveBoardPanel.vue`：`onTaskChanged` 对 DISABLE/DELETE/PAUSE 本地扣减并记 `_endedTaskIds/_endedMaterials`，随即 `fetchCard(card,{force:true})` 带 `refresh=true` 重拉；`pendingTaskCountOf/pendingMaterialCountOf` 显示服务端值减已结束，文案「已结束 N 个 · 平台处理中」；`reconcileEndedTasks` 重拉后对账清除本地标记；`fetchCard` 支持 force 绕过 45/60s 缓存。

### 素材入池未知明细（e0f48d2 + 2cd0da0）
- 删除素材统一过滤：`DELETE*` 前缀（含 DELETED），`DELIVERY_OK/DELIVERY_NOT` 不受影响；`material_pool_service.is_deleted_status/not_deleted_filter`、`unknownJoinCount`、`live_board_service.unknown_join_materials`、`live.py` 同口径。
- 明细范围与卡片一致：单账户传 `advertiserId`，多账户传具体 `advertiser_ids`，不再用 `all`；`advertiserId` 优先于 `advertiser_ids`，无权限 403。
- `LiveRoomView.vue` 移除「平台创建时间」列。该列必然为空：计划素材/抖音主页视频接口无 `create_time`，`video/get` 只有上传日期且仅覆盖本地上传，`material_create_time_v2` 只覆盖有报表行素材；且明细定义 `pool_joined_at IS NULL`，回填后即离开列表。
- 测试 `test_unknown_join_deleted_filter.py`，全量 321 passed。

### 直播探针 / B 口径（HEAD 70d34dc，311 passed）
- B `report/uni_promotion/dimension_data/room/get` 定案不可用：AWEME 单 topic 对照全 0、`stat_cost` 不返回、36/36 场全 0；生产不依赖 B，探针不再跑 B。
- `report/today_live/room/config|data` 平台返回 `board_traffic_source`/`board_product_list` 别名，不是 SDK 枚举；代码已归一为 `ROOM_*`。
- `today_live/room/product_list/get`、`room/user/get` 对 LIVING 场次 0 行 → 标 `empty`，不得推断 0 商品/0 人。
- 探针版本 `2026-12-21-b-aweme-control-v1`。

### 直播场次小时桶回填（0a2e91b，已 push master）
- 接口 `GET /open_api/v1.0/qianchuan/report/uni_promotion/data/get/`：`data_topic=OVERALL_ROI_LIVE_AWEME`（只含直播计划，不含商品计划）；`dimensions=["range_stat_time_hour"]`（该 topic 无 `ad_id`，返回该小时全部直播计划合计）；`metrics=["stat_cost","total_pay_order_gmv_for_roi2","total_pay_order_count_for_roi2","total_prepay_and_pay_order_roi2"]`；`data_period=settings.report_data_period`（默认 `OVER_ALL_DATA`）；`order_by=[{"type":2,"field":"stat_cost"}]`（必填，字段须在 metrics 内）；跨零点按北京自然日各请求一次。
- 不用标准推广 `report/ad/get`：那是标准推广计划报表，全域链路不接；`today_live` 标准口径 `stat_cost` 对全域账户实测全 0。
- 归因：开播小时→下播小时闭区间，下播整点归上一小时；跨零点带出次日 0 点桶；同小时多场按直播分钟占比拆分；同小时重复行只计一次（维度无 ad_id/material_id，本身不跨计划重复相加）。
- **业务已确认（2026-12-21）：不设滑翔，按下播所在整点截断**；`session_hour_keys` 不新增滑翔分钟数。
- 指标：`cost`、`gmv`、`payOrderCount` 已填；`roi=gmv÷cost` 现算（逐小时比率相加无意义）；净成交额/单数/ROI、退款额/单数 = `null`（AWEME 小时行无对应字段，不用 0 补）。
- DTO：`metrics.metricsStatus="live_plan_hour"`、`metrics.source/sourceLabel="直播计划小时归因"`、`estimate=false`、`platformMetricsStatus` 保留 B 原状态、B 原值在 `platformRaw` 作证据；列表 `metricsSource/metricsSourceLabel`；详情 `sessionCostSource="live_plan_hour"`、`sessionCostIsEstimate=false`、`notes` 注明「直播计划口径，不是平台场次级原值」。
- 回退：请求失败/0 行/缺 `stat_cost`/消耗为 0 → 本地小时快照（视频素材+直播间画面），`estimate=true`、`estimateSource=hour_bucket_sum`、`estimate.planHourReason` 写原因，不填 0。
- 代码：`live_analysis_service.py` 新增 `live_plan_hour_attribution`/`session_metrics_fallback`，`_fetch_report_rows` 支持 `order_field`，`_metrics_payload` 支持 overlay；7 个新用例（小时桶求和、跨零点两日、重叠分钟拆分、同小时重复行去重、缺字段 null、全 0 不回填、报表为空回退）；全量 329 passed。顺带修了跨零点日期脆弱用例 `test_scheduler_sessions_phase_stops_calling_v3_analysis`（改为相对今天窗口，只改测试）。
- 文档：`implementation.md:144-145` 已写「业务已确认：不设滑翔，按下播所在整点截断」（777d0c9）。

### 视频学习层 P0 设计（docs/video-learning-p0.md）
- 3 张新表：`video_analysis_run`（录屏×版本、状态机、失败原因、尝试次数、设备、模型版本）、`video_learning_item`（学习层条目，linked/unlinked、质量分、降级说明、软删）、`video_learning_frame`（证据帧，`learning_item_id+segment_index+frame_sec` 唯一，不 FK 到会被整版本替换的 segment 行）；`live_recording_segment` 只加 `detail_json`（画面质量/推断标记/模型版本），`sceneTags` 复用 `tags_json`；`live_recording`、`live_recording_asset`、`live_host`、`dim_persona_profile`、`dim_live_room_session`、商品事实表只读复用。
- 字段三分类：可算（时长、镜头切换、黑帧/静帧、锐度、静音、ASR 文本与时间戳、商品命中）；只能模型推断（场景标签限 8 个封闭标签、主播归属、商品对应、语义标签、主观质量、置信度）；不可得（秒级成交/GMV、逐秒观众反应、未入画内容、精确主播身份、缺快照的商品规格库存）。不可得一律 `null`+原因，禁止 0 冒充。
- 队列：`queued → running(probe/asr/frames/vision/merge/persist) → succeeded/failed/timeout/canceled`；单并发默认；配置类错误不重试；分段超时；OOM 自动降档并标 `degraded`；merge 后一次事务落库，失败不落半成品。
- sidecar 契约：全部走 `VIDEO_LEARNING_*` 环境变量（URL/模型名/device/超时/抽帧上限）；console 不读盘符、不校验模型目录；产物 `data/video_learning/` 与模型不进 Git；页面五态（未配置/未启动/显存不足/无视频/未绑场次）。
- 页面：录屏列表多选 → 成本确认弹窗（只读分析也确认，说明不存原片）→ 浮层进度+任务 tab；学习层 8 个筛选；场次详情「录屏与内容」新增只读「视频学习」子块；读沿用 `dashboard:view`/`live:view`，写新增 `video:analyze`。
- 待定：运行机 GPU 型号显存；sidecar 提供方与 `/health` 形状；Qwen3.5-4B 授权与模型目录；存量录屏回补范围与可跑时段。
- 评估后需修订：文档设想的 5 个 sidecar 接口源码里一个都没有；vision 45s 超时需改 180–300s 并按调用次数限额；「ffmpeg scdet 切镜头」两边都不成立。

### ClipDirector 源码评估（docs/clipdirector-source-assessment.md，601 行，cbdf5d3）
- 架构：`http.server` 手写 if/elif 路由（server.py:917/1036/1265/2002），端口 8200，**零鉴权**；前端 3 个原生 JS 文件、无构建无框架。
- VLM：`subprocess.Popen` 拉起常驻 `llama-server`（vlm.py:169-184），再走 HTTP `/v1/chat/completions`（:236-245），不是 llama-mtmd-cli。写死：模型目录（:20-21）、运行时目录（:22）、exe 名（:66）、ASR 模型路径（asr.py:22）、学习库目录（learning.py:19-23）；可注入 port/threads/ctx/gpu_layers/prefer_cpu（server.py:94-121 + config/settings.json:11-17）。全部环境变量化约 60-80 行。
- 拆解链路：全包无 ffmpeg，PyAV 解码；镜头切分 HSV 12×4 直方图差分 + 局部峰 + 0.55s 间隔（replica.py:615-644）；运镜 Farneback 光流 + lstsq 相似变换 + 硬编码阈值（:394-534）；转场规则树（:537-612）；模型参与度 0。OCR RapidOCR（ocr.py，57 行）；ASR faster-whisper large-v3-turbo CPU int8（asr.py:14-27）。
- 可复用：约 250 行算法 + OCR；不适合：planner/bgm/exporter/renderer/effects/presets。
- 接入：推荐 B 模块移植（设授权闸门），授权未定则 C clean-room；A sidecar 不合适（`max_frames=1800`≈300 秒、每条片只调 1 次视觉，改这两点等于 fork）。
- 配置：Q6_K 3.46GB + mmproj 676MB = 4.14GB > GTX 970 实际可用 3.5GB → 跑不了全量 GPU（自身配置 `prefer_cpu:true`）；Q4_K_M 约 2.5GB 仍紧张；Q3_K_M + mmproj Q8 才稳；CPU 单张 1024px 图+JSON 约 2 分钟（DDR3 有效带宽 20GB/s → 3-4 tok/s）；1 小时录屏逐段视觉 4 小时以上；`ctx=4096` 配 4 张图有超上下文截断风险（vlm.py:277 + learning.py:468）。
- 授权：包内无 LICENSE、无版权头、无 README → **技术可行 ✅ / 授权可用 ❌**；`presets.py:58` 自述转场清单参考 Concat（AGPL-3.0），绝对不能搬。依赖：FFmpeg 构建选项 LGPL/GPL、Qwen 权重许可需单独核对。
- P0 修订：8 条必改 + 7 条建议 + 6 条确认成立 + 5 条工程坑（禁止 per-frame `av.open`、量化档位写死 Q6_K 等）。
- **决策（2026-12-21）**：视频拆解走云端 VLM；本地 Qwen3.5-4B 只做解释层/离线兜底（字段解释、摘要、文案草稿），不承担视觉拆解；暂不采购本地推理机；云端拆解需定上传策略（整段 vs 关键帧、哪些账户允许上传）。

### 品牌管理（2026-12-20，master 269cb7c + 05c03ab + 7e3cae6）
- 表：`dim_brand`、`dim_aweme_account`、`bridge_advertiser_aweme`；`live_host` 加 `avatar_url/bio/tags_json/status`；无 `dim_brand_account`/矩阵号桥表。
- 接口：`/brands`、`/brands/{id}`、`/brands/aweme-options`、`/brands/aweme-sync`、`/brands/{id}/awemes`、`/brands/awemes/{awemeId}/avatar`、`/live-hosts`。
- 前端 bundle `576bb32`；品牌卡片阴影、详情顺序、头像代理已修。

## 外部 Agent 直接改本地代码的约束

- **最新 master HEAD：`cbdf5d3`（2026-12-21）**，依次包含 `0a2e91b` 小时桶回填、`777d0c9` 滑翔标注、`cbdf5d3` 源码评估。
- 必读文档：`docs/implementation.md`（口径）、`docs/video-learning-p0.md`（视频学习层设计）、`docs/clipdirector-source-assessment.md`（源码评估）、`docs/live-recording-foundation.md`（录屏底座）、`docs/千川乘方与全店托管业务规则.md`。
- 口径红线：
  1. 报表显式 `data_period`；计划列表显式 `adlab_scene=OVERALL_PROJECT`。
  2. 三态/不可用不混用：`permission_denied`/`empty`/`zero_cost`/`error`；字段缺失一律 `null` + 前端「—」，禁止 0 顶替。
  3. 乘方净成交是 `*_1h`，不得写 24h；官方退款率字段恒 0，退款率自算；`roi`/`pay_roi`/`refund_rate` 不互换。
  4. 合计视图消耗含品牌、ROI 不含品牌，界面必须标注不对称。
  5. 场次指标 `metricsStatus=live_plan_hour` 是「直播计划口径」，不是平台场次级原值，界面必须标注；回退本地快照时 `estimate=true`。
  6. 不设滑翔，按下播所在整点截断。
  7. B（`dimension_data/room`）不可用，不要回接。
  8. ClipDirector 源码无 LICENSE，不得复制进仓库；clean-room 或取得书面许可后再移植。
- 验证：后端 `pytest`（当前 329 passed）；前端 `npm run build`；后端是 Windows 服务 `QianchuanConsole`，新接口/字段需 `backend/scripts/restart_service.ps1` 重启；可选跑 `探测直播场次.bat --advertiser-id 1721805372122123`。
- **仓库是 depth-1 浅快照**：`git fetch` 后不要假设有共同祖先；合并前先 `git diff origin/master HEAD` 确认差异，优先「对齐 master 再叠加改动」，不要用 `--allow-unrelated-histories` 硬合并。
- 提交约定：提交信息用规范中文（`docs(...)`/`feat(...)`/`fix(...)`）；工作区可能自动提交成 `feat: update workspace`，遇重复提交先核对 `git diff origin/master HEAD` 再决定 reset。
