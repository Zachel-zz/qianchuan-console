"""P1 验收契约基线（测试侧拟定，供前后端对齐）。

定位：本文件是 P1 验收用例的唯一契约来源，只放「约定」不放「实现」。
- 前端：`data-testid` 清单（横幅 / 缺数组件 / 四态标签）与四态文案；
- 后端：阻断原因码枚举、缺数四场景的原因字段、`system/contract` 四 topic 字段清单、
  180 天回溯上限、五要素定义与驳回原因码。

状态说明（重要）：
本文件中的约定由测试侧按 P1 派工单拟定，**尚未与前端、后端、数据口径工程师逐条书面确认**。
未确认项在 `CONTRACT_PENDING` 里逐条列出；确认后请只改本文件，用例会跟着变，
避免测试里散落魔法字符串。

原则（与 docs/implementation.md 一致）：
1. 缺数不写 0：不可用一律 None + 原因，前端显示「—」；
2. 缺数必有原因：任何 null 都要能在 missing/reason 里找到人话解释；
3. 不确定不判通过：partial / 截断 / 接口异常一律不得判「通过」；
4. 未知不等于关闭：开关状态取不到时显示「未知」，禁止回落成「关闭」。
"""

# --------------------------------------------------------------------------- #
# 0. 版本与待确认项
# --------------------------------------------------------------------------- #

CONTRACT_VERSION = "p1-acceptance-v1"

CONTRACT_PENDING = (
    "P1-8：五要素与「24h 效果标签」的取值口径需数据口径工程师确认后再落库"
    "（驳回原因码/效果标签回填接口仍未实现，对应用例保持 skip）。",
)

# 已确认（2026-12-19）：
# - P1-1 横幅就绪判定走 GET /api/v1/m0/status 的 readiness + GET /api/v1/health，
#   后端没有 /api/v1/system/readiness 这个端点；
# - P1-5 /api/v1/meta/system 已补 autoBoostRealExecute + autoBoostNotice；
# - P1-REAL-03 /api/v1/system/contract 已实现（需登录 + DB，支持 force）。

# --------------------------------------------------------------------------- #
# 1. P1-1 四页横幅状态矩阵
# --------------------------------------------------------------------------- #

# 页面 key -> 前端页面文件（静态契约扫描用）
P1_PAGES = {
    "dashboard": "frontend/src/views/DashboardView.vue",
    "material-library": "frontend/src/views/MaterialLibraryView.vue",
    "batch": "frontend/src/views/BatchView.vue",
    "live-room": "frontend/src/views/LiveRoomView.vue",
}

# 四态：就绪 / 未就绪 / contract 失败 / 无权限
# degrade 为空表示该状态不降级；非就绪状态必须展示降级文案 + 可读原因。
BANNER_STATES = {
    "ready": {
        "label": "数据就绪",
        "level": "success",
        "degrade": "",
        "must_show_reason": False,
        "reason_code": "",
    },
    "not_ready": {
        "label": "数据未就绪",
        "level": "warning",
        "degrade": "本页指标暂不可用，仅展示最后一次成功数据，不参与判断",
        "must_show_reason": True,
        "reason_code": "NO_SNAPSHOT",
    },
    "contract_failed": {
        "label": "接口契约异常",
        "level": "danger",
        "degrade": "接口返回字段与契约不符，本页按不可用处理，禁止据此决策",
        "must_show_reason": True,
        "reason_code": "CONTRACT_MISMATCH",
    },
    "no_permission": {
        "label": "无数据权限",
        "level": "info",
        "degrade": "当前账号无该账户/该接口权限，数据按不可用处理",
        "must_show_reason": True,
        "reason_code": "PERMISSION_DENIED",
    },
}

BANNER_STATE_KEYS = tuple(BANNER_STATES)

# --------------------------------------------------------------------------- #
# 2. 阻断 / 缺数原因码枚举（后端返回，前端原样展示中文文案）
# --------------------------------------------------------------------------- #

# 新增 P1 原因码：缺数四场景 + 判定三场景 + 契约
P1_REASON_CODES = {
    "NO_SNAPSHOT": "无快照：本地还没有该账户/该页面的成功快照",
    "SNAPSHOT_TIMEOUT": "取数超时：本次刷新超时，已回退上一次成功快照",
    "PERMISSION_DENIED": "权限不足：千川返回无权限（常见 code=40002），需重新授权",
    "ZERO_COST": "零消耗：接口成功但消耗为 0，疑似口径/主题不匹配，需人工确认",
    "PARTIAL_DATA": "部分成功：仅部分账户/日期取到数，缺失部分不得当 0 计算",
    "PAGE_TRUNCATED": "翻页截断：达到翻页上限仍有数据未取回，结论不完整",
    "UPSTREAM_ERROR": "接口异常：上游报错或返回结构异常，本页不可用",
    "CONTRACT_MISMATCH": "契约不符：返回缺字段或字段类型不符，按不可用处理",
}

# 已落地原因码（自动追投判定流水）：枚举必须覆盖，避免前后端文案漂移。
EXISTING_BOOST_REASON_CODES = {
    "ACCOUNT_MISSING": "账户不存在",
    "NOT_LIVE": "当前未开播",
    "ACTIVITY_WINDOW": "命中大场活动窗口，本轮只加素材不追投",
    "ROI_TARGET_MISSING": "直播目标 ROI 取不到，明确阻断不放行",
    "ROI_UNAVAILABLE": "本场 ROI 数据不可用",
    "ROI_NO_MATCH": "本场 ROI 未命中任何一档追投条件",
    "P0_NO_CANDIDATES": "P0 无待追投的新素材",
    "P1_HIGH_DISABLED": "P1 条件一未启用",
    "P1_LOW_DISABLED": "P1 条件二未启用",
    "MATERIAL_NOT_CONTROLLABLE": "素材不可追投（未过审/已删除等）",
    "MATERIAL_ALREADY_CONTROLLED": "素材已在调控任务中，避免重复建单",
    "BOOST_HISTORY_UNAVAILABLE": "调控任务历史回查不完整，不能判定为从未调控",
    "BOOST_DOMAIN_UNAVAILABLE": "调控能力域不可用（接口/权限缺失）",
    "BOOST_BLOCKED": "平台侧阻断建单",
    "BOOST_OK": "追投建单成功",
    "NO_CANDIDATES": "本轮没有命中条件的素材",
    "BOOST_NO_CALL": "未调用写接口（真实执行开关未全开，沙盘记录）",
    "STOP_OK": "自动停投执行成功",
    "STOP_SANDBOX": "自动停投仅沙盘记录，未真实执行",
    "STOP_FAILED": "自动停投执行失败",
    # 手动调控预览的阻断码（boost_service.build_preview 的 blockerCodes）
    "PLAN_NOT_DELIVERING": "计划当前不在投放中，不能创建调控任务",
    "LIVE_ROOM_OFF": "直播间未开播，不能创建放量追投",
    "BUDGET_EXCEEDS_PLAN": "调控预算需低于计划日预算",
    "ACTIVE_TASK_LIMIT": "该计划在投调控任务已达上限（≥40 个）",
    "ACTIVE_TASK_COUNT_PARTIAL": "在投任务数只取到部分（partial/翻页不完整），按「已满/未知」谨慎处理",
    "ACTIVE_TASK_COUNT_UNKNOWN": "在投任务数完全取不到，不能当成 0 个任务放行",
    "BALANCE_INSUFFICIENT": "账户可用余额低于本次调控预算",
    "ROOM_MATERIAL_MISSING": "未取到直播间画面素材 ID",
}

ALL_REASON_CODES = {**P1_REASON_CODES, **EXISTING_BOOST_REASON_CODES}
# 注：五要素缺失码在下方第 5 节定义后追加，见文件末尾 _append_element_codes()

# 缺数四场景 -> 期望原因码（P1-2）
MISSING_DATA_SCENARIOS = {
    "no_snapshot": {
        "reason_code": "NO_SNAPSHOT",
        "expect_value": None,
        "forbid_value": 0,
    },
    "snapshot_timeout": {
        "reason_code": "SNAPSHOT_TIMEOUT",
        "expect_value": None,
        "forbid_value": 0,
    },
    "permission_denied": {
        "reason_code": "PERMISSION_DENIED",
        "expect_value": None,
        "forbid_value": 0,
    },
    "zero_cost": {
        "reason_code": "ZERO_COST",
        "expect_value": None,
        "forbid_value": 0,
    },
}

# --------------------------------------------------------------------------- #
# 3. 四态开关（P1-5）
# --------------------------------------------------------------------------- #

# 开关状态只能是这四态；取值缺失一律 unknown，不得回落 off。
FOUR_STATE_VALUES = {
    "on": "开启",
    "off": "关闭",
    "unknown": "未知",
    "denied": "无权限",
}

# 真实执行开关必须同时看两个后端开关（与 auto_boost_service._real_execute 一致）
REAL_EXECUTE_SWITCH_KEYS = ("auto_boost_real_execute", "boost_real_execute")

# 前端展示真实执行状态时，后端响应里必须能区分「明确关闭」与「取不到」
REAL_EXECUTE_META_FIELDS = {
    "boostRealExecute": "调控真实执行开关（boost_real_execute）",
    "autoBoostRealExecute": "自动追投真实执行开关（auto_boost_real_execute）",
}
# 与 autoBoostRealExecute 同时下发的说明文案，前端四态标签的悬浮提示直接用它
REAL_EXECUTE_NOTICE_FIELD = "autoBoostNotice"

# --------------------------------------------------------------------------- #
# 4. system/contract：四 topic 字段清单 + 180 天回溯上限（P1 真实环境项）
# --------------------------------------------------------------------------- #

# 平台事实：汇总类报表最早支持近 180 天（见 product_catalog_service、material_pool_service）
HISTORY_MAX_DAYS = 180

CONTRACT_TOPICS = {
    "OVERALL_ROI_LIVE_MATERIAL_VIDEO": {
        "label": "直播视频素材",
        "dimensions": [
            "range_stat_time_hour",
            "stat_time_hour",
            "material_id",
            "roi2_material_video_name",
            "material_create_time_v2",
        ],
        "metrics": {
            "stat_cost_for_overall_roi2": "综合成本（消耗，元）",
            "total_prepay_and_pay_settle_overall_roi2_1h": "1h 净成交综合ROI（倍）",
            "total_order_settle_amount_for_roi2_1h": "1h 净成交金额（元）",
            "total_order_settle_count_for_roi2_1h": "1h 净成交单数",
            "total_pay_order_count_for_roi2": "整体成交单数",
            "total_pay_order_gmv_include_coupon_for_roi2": "整体成交金额（含券，元）",
            "total_refund_order_gmv_for_roi2_1h_all": "1h 退款金额（元）",
            "total_refund_order_count_for_roi2_1h": "1h 退款单数",
        },
        "zero_cost_risk": "主题/消耗字段不匹配时接口成功但消耗为 0，必须回 ZERO_COST 而非当成无投放",
    },
    "OVERALL_ROI_PRODUCT_MATERIAL": {
        "label": "商品素材",
        "dimensions": [
            "range_stat_time_hour",
            "material_id",
        ],
        "metrics": {
            "stat_cost_for_overall_roi2": "综合成本（消耗，元）",
            "total_prepay_and_pay_settle_overall_roi2_1h": "1h 净成交综合ROI（倍）",
            "total_order_settle_amount_for_roi2_1h": "1h 净成交金额（元）",
            "total_order_settle_count_for_roi2_1h": "1h 净成交单数",
            "total_pay_order_count_for_roi2": "整体成交单数",
            "total_pay_order_gmv_include_coupon_for_roi2": "整体成交金额（含券，元）",
            "total_refund_order_gmv_for_roi2_1h_all": "1h 退款金额（元）",
            "total_refund_order_count_for_roi2_1h": "1h 退款单数",
        },
        "zero_cost_risk": "商品素材与直播素材同名字段口径不同，混用会让素材消耗串板块",
    },
    "OVERALL_ROI_LIVE_AWEME": {
        "label": "直播账户/计划",
        "dimensions": [
            "stat_time_day",
            "stat_time_hour",
        ],
        "metrics": {
            "stat_cost_for_overall_roi2": "综合成本（消耗，元）",
            "total_prepay_and_pay_settle_overall_roi2_1h": "1h 净成交综合ROI（倍）",
            "total_order_settle_amount_for_roi2_1h": "1h 净成交金额（元）",
            "total_order_settle_count_for_roi2_1h": "1h 净成交单数",
            "total_pay_order_count_for_roi2": "整体成交单数",
            "total_pay_order_gmv_include_coupon_for_roi2": "整体成交金额（含券，元）",
            "total_refund_order_gmv_for_roi2_1h_all": "1h 退款金额（元）",
        },
        "zero_cost_risk": "标准推广接口 report/advertiser/get 对已迁移账户恒返回 0，不得回退使用",
    },
    "OVERALL_ROI_PRODUCT_PROJECT": {
        "label": "商品全域计划",
        "dimensions": [
            "stat_time_day",
            "ad_id",
        ],
        "metrics": {
            "stat_cost_for_overall_roi2": "综合成本（消耗，元）",
            "total_prepay_and_pay_settle_overall_roi2_1h": "1h 净成交综合ROI（倍）",
            "total_order_settle_amount_for_roi2_1h": "1h 净成交金额（元）",
            "total_order_settle_count_for_roi2_1h": "1h 净成交单数",
            "total_pay_order_count_for_roi2": "整体成交单数",
            "total_pay_order_gmv_include_coupon_for_roi2": "整体成交金额（含券，元）",
            "total_refund_order_gmv_for_roi2_1h_all": "1h 退款金额（元）",
        },
        "zero_cost_risk": "商品计划预算尚未接入，日预算字段必须回不可用而不是 0",
    },
}

# 同一份「逻辑指标 -> 平台字段」映射在代码里出现多处；契约要求四处 topic 不得互换
# ROI 口径：roi（1h 净成交综合ROI）与 pay_roi（整体支付ROI）不是同一个数。
ROI_FIELD_SEPARATION = {
    "roi": "total_prepay_and_pay_settle_overall_roi2_1h",
    "pay_roi": "total_pay_order_gmv_include_coupon_for_roi2 / stat_cost_for_overall_roi2",
    "refund_rate": "total_refund_order_gmv_for_roi2_1h_all / total_pay_order_gmv_include_coupon_for_roi2",
}

# --------------------------------------------------------------------------- #
# 4.1 system/contract 响应结构（后端 2026-12-19 确认）
# --------------------------------------------------------------------------- #
# GET /api/v1/system/contract
CONTRACT_ENDPOINT = "/api/v1/system/contract"
# 顶层字段：status(ok|error) / reason / dataPeriod / advertiserId / cached / fetchedAt
CONTRACT_RESPONSE_KEYS = (
    "status",
    "reason",
    "dataPeriod",
    "advertiserId",
    "cached",
    "fetchedAt",
)
CONTRACT_STATUS_VALUES = ("ok", "error")
# topics 是「主题 -> 明细」的对象，不是数组
CONTRACT_TOPICS_VALUE_TYPE = "mapping"
# 每个 topic 明细字段（raw 为平台原始返回，便于对账）
CONTRACT_TOPIC_KEYS = (
    "status",
    "reason",
    "code",
    "metrics",
    "dimensions",
    "max_day",
    "max_day_by_hour",
    "raw",
)

# 调控任务数探测三态（前端口径）：取不全不能当成「0 个任务」
ACTIVE_TASK_COUNT_STATES = ("ok", "degraded", "unavailable")
ACTIVE_TASK_COUNT_STATE_KEY = "activeTaskCountState"
# 阻断阈值：在投调控任务 ≥40 个即阻断（平台单计划上限）
ACTIVE_TASK_LIMIT = 40
# 三态对应的原因码
ACTIVE_TASK_COUNT_REASON_CODES = {
    "ok": "",
    "degraded": "ACTIVE_TASK_COUNT_PARTIAL",
    "unavailable": "ACTIVE_TASK_COUNT_UNKNOWN",
}
ACTIVE_TASK_LIMIT_REASON_CODE = "ACTIVE_TASK_LIMIT"


# --------------------------------------------------------------------------- #
# 5. 五要素 / 驳回 / 24h 效果标签（P1-8，按 action_service 实际口径）
# --------------------------------------------------------------------------- #

# 真实出口：/api/v1/batch/actions（动作台账）。五要素 = 对象/动作/责任人/截止时间/停止条件，
# 依据 docs 5.4 ③；任一为空则创建被拒，接口回 400 并列出缺少哪些要素。
ACTION_LEDGER_ENDPOINT = "/api/v1/batch/actions"
ACTION_STATUS_VALUES = ("pending", "rejected", "completed")
ACTION_STATUS_LABELS = {
    "pending": "待处理",
    "rejected": "已驳回",
    "completed": "已完成",
}

FIVE_ELEMENTS = {
    "targetObject": "对象",
    "actionType": "动作类型",
    "ownerName": "责任人",
    "dueAt": "截止时间",
    "stopCondition": "停止条件",
}

FIVE_ELEMENT_KEYS = tuple(FIVE_ELEMENTS)

# 驳回必须带原因码（原因码 -> 中文文案，与后端 REJECT_REASONS 一致）
REJECT_REASON_CODES = {
    "data_wrong": "数据不对",
    "action_too_aggressive": "动作太激进",
    "action_infeasible": "动作不可行",
    "timing_wrong": "时机不对",
    "manual_done": "已人工处理",
}

# 24h 效果标签：完成满 24h 才允许回填；标签三选一（没有「观察中」这个标签，
# 未到窗口时状态仍是 completed，前端按 effectDueAt 显示「观察中」）。
EFFECT_LABEL_VALUES = {
    "effective": "有效",
    "ineffective": "无效",
    "inconclusive": "无法判断",
}
EFFECT_LABEL_WINDOW_HOURS = 24
# 观察中不是标签而是状态：effectDueAt 之前不得回填
EFFECT_PENDING_LABEL_TEXT = "观察中"
EFFECT_LABEL_REQUIRED_FIELDS = (
    "effectLabel",
    "effectLabelText",
    "effectDueAt",
    "effectAt",
    "effectNote",
)


# --------------------------------------------------------------------------- #
# 6. data-testid 约定（前端 2026-12-19 确认，feat/p1-frontend）
# --------------------------------------------------------------------------- #

DATA_STATE_ATTRIBUTE = "data-state"

# testid 名称：前端已按此清单落地，测试只认这里
DATA_TESTID = {
    # ---- 口径横幅 ----
    "caliber_banner": "qc-caliber-banner",
    "banner_readiness": "qc-banner-readiness",
    "banner_binding": "qc-banner-binding",
    "banner_partition": "qc-banner-partition",
    "banner_cost_scope": "qc-banner-cost-scope",
    "banner_contract": "qc-banner-contract",
    "banner_details_trigger": "qc-banner-details-trigger",
    "banner_details": "qc-banner-details",
    "banner_gap": "qc-banner-gap",
    "banner_contract_topic": "qc-banner-contract-topic",
    "banner_status_error": "qc-banner-status-error",
    # 服务健康（/api/v1/health）
    "banner_health": "qc-banner-health",
    # ---- 缺数组件 ----
    "unavailable": "qc-unavailable",
    "unavailable_text": "qc-unavailable-text",
    # ---- 四态开关区 ----
    "switch_states": "qc-switch-states",
    "state_data_source": "qc-state-data-source",
    "state_executor": "qc-state-executor",
    "state_boost_real_execute": "qc-state-boost-real-execute",
    "state_auto_boost_real_execute": "qc-state-auto-boost-real-execute",
    # ---- 行内待核 ----
    "caliber_pending": "qc-caliber-pending",
    # ---- 批量页商品面板：计划列表 strict 失败 ----
    "product_plan_error": "qc-product-plan-error",
}

# testid -> 必须携带的属性与取值域；None 表示只要求属性存在，不限定取值。
DATA_TESTID_ATTRIBUTES = {
    "caliber_banner": {DATA_STATE_ATTRIBUTE: ("ok", "warn", "danger", "unknown")},
    "banner_readiness": {
        DATA_STATE_ATTRIBUTE: ("loading", "ready", "partial", "not-ready", "error"),
        "data-label": None,
        "data-source": ("m0-status", "error"),
    },
    # 服务健康节点（前端 2026-12-19 源码核对：data-source 为字面量 health，
    # data-state 取 ok / loading / error）
    "banner_health": {
        "data-source": ("health",),
        DATA_STATE_ATTRIBUTE: ("loading", "ok", "error"),
    },
    "banner_binding": {
        DATA_STATE_ATTRIBUTE: ("available", "unavailable"),
        "data-rate": None,
    },
    "banner_partition": {"data-period": None},
    "banner_cost_scope": {DATA_STATE_ATTRIBUTE: ("pending",)},
    "banner_contract": {
        DATA_STATE_ATTRIBUTE: ("loading", "ok", "partial", "unavailable"),
        "data-ok-count": None,
        "data-topic-count": None,
    },
    "banner_contract_topic": {"data-topic": None, DATA_STATE_ATTRIBUTE: ("ok", "error")},
    "banner_gap": {"data-code": None},
    "unavailable": {
        DATA_STATE_ATTRIBUTE: ("available", "unavailable"),
        "data-kind": None,
        "data-format": None,
        "data-reason": None,
    },
    "state_data_source": {
        DATA_STATE_ATTRIBUTE: ("mock", "real", "unknown"),
        "data-field": ("DATA_SOURCE",),
    },
    "state_executor": {
        DATA_STATE_ATTRIBUTE: ("mock", "real", "unknown"),
        "data-field": ("EXECUTOR",),
    },
    "state_boost_real_execute": {
        DATA_STATE_ATTRIBUTE: ("enabled", "disabled", "unknown"),
        "data-field": ("BOOST_REAL_EXECUTE",),
    },
    "state_auto_boost_real_execute": {
        DATA_STATE_ATTRIBUTE: ("enabled", "disabled", "unknown"),
        "data-field": ("AUTO_BOOST_REAL_EXECUTE",),
    },
    "caliber_pending": {
        "data-scope": ("material", "product"),
        DATA_STATE_ATTRIBUTE: ("pending",),
    },
    "product_plan_error": {DATA_STATE_ATTRIBUTE: ("partial", "error")},
}

# 商品面板计划列表失败态口径（前端 2026-12-19 确认，`ProductBoostPanel.vue`）：
# ERROR/partial 时展示错误块并透出 message，计划列表与 total 清空，data.plans 只做诊断不渲染。
PRODUCT_PLAN_ERROR_FILE = "components/batch/ProductBoostPanel.vue"
PRODUCT_PLAN_ERROR_STATE_VALUES = ("partial", "error")
# 四态开关的 data-* 由 v-for 渲染在顶栏模板上，属性断言需同时看渲染文件
SWITCH_RENDER_FILE = "layouts/DefaultLayout.vue"

# 口径就绪横幅的降级链（2026-12-19 裁决：两级）。
# 后端空库 500 已在 a5de4b8/7c985f8 修复，`binding-report` 中间级作废：
# 前端 data-source 正式取值域只有 m0-status | error，不允许再出现第三级。
BANNER_READINESS_SOURCE_ORDER = ("m0-status", "error")
BANNER_READINESS_UNAVAILABLE_STATE = "error"


# --------------------------------------------------------------------------- #
# 6.1 就绪判定口径（后端 2026-12-19 确认：m0/status + health）
# --------------------------------------------------------------------------- #

READINESS_ENDPOINT = "/api/v1/m0/status"
HEALTH_ENDPOINT = "/api/v1/health"
HEALTH_FIELD = "status"
HEALTH_OK_VALUE = "ok"

# readiness 子结构（空库与有数据分支必须同构）
READINESS_FIELDS = ("state", "label", "bindingRate", "thresholds", "message")
READINESS_STATE_VALUES = ("就绪", "部分待核", "未就绪")
# thresholds 的两个档位：alert=0.95（低于即降级观察）、stop=0.80（低于即未就绪）
READINESS_THRESHOLD_KEYS = ("alert", "stop")
READINESS_THRESHOLDS = {"alert": 0.95, "stop": 0.80}

# /m0/status 顶层必须始终存在的键（缺一个前端就会 500 或读到 undefined）
M0_STATUS_KEYS = (
    "generatedAt",
    "window",
    "readiness",
    "binding",
    "registry",
    "mixedScope",
    "tableStats",
    "topGaps",
)
M0_BINDING_KEYS = ("denominator", "allFour", "rate", "elements", "sessionConfidence")


# --------------------------------------------------------------------------- #
# 6.2 partial / 降级响应口径（P1-6，后端 2026-12-19 确认）
# --------------------------------------------------------------------------- #

CONTROL_TASKS_ENDPOINT = "/api/v1/batch/control-tasks"
# 上游失败改为 200 降级：响应体必须始终带这两个字段，前端才能区分「未知」与「没有任务」
PARTIAL_FLAG_FIELDS = ("partial", "messages")
# 直播大屏调控任务在其内部结果里同样必须带 partial/messages
LIVE_BOARD_TASK_PARTIAL_FIELDS = ("partial", "messages")


# --------------------------------------------------------------------------- #
# 7. 验收用例 ID（写进 PR 描述，与测试函数一一对应）
# --------------------------------------------------------------------------- #

CASE_IDS = {
    "P1-1": [
        "P1-1-01 四页横幅状态矩阵契约完整（4 页 × 4 态，非就绪必须有降级文案与原因）",
        "P1-1-02 就绪判定：/m0/status.readiness 五字段齐全 + /health 可用（空库也完整、不伪造）",
        "P1-1-03 无接口权限返回可读原因而非空白页",
        "P1-1-04 行级数据范围越权被拒且原因可读",
        "P1-1-05 前端 data-testid 契约落地（口径横幅全套 11 个）",
        "P1-1-06 口径就绪横幅降级链两级：m0-status → error（binding-report 中间级已作废）",
    ],
    "P1-2": [
        "P1-2-01 无快照：asOf 为空、状态 empty、不给 staleSeconds",
        "P1-2-02 超时：状态 stale 且带过期秒数",
        "P1-2-03 权限不足：dataState=no_permission 且 reason 非空",
        "P1-2-04 零消耗：不冒充有数，出 zero_cost 告警并带原因",
        "P1-2-05 大屏缺数：missing 每个键都有原因，且对应指标为 None 而非 0",
        "P1-2-06 超时回退：用上一次成功快照，不返回全 0 房间",
        "P1-2-07 缺数组件 qc-unavailable / qc-unavailable-text 与取值域",
        "P1-2-08 行内待核 qc-caliber-pending 的 scope/state 取值域",
    ],
    "P1-5": [
        "P1-5-01 四态取值与文案固定（开启/关闭/未知/无权限）",
        "P1-5-02 meta/system 暴露 autoBoostRealExecute（缺失即判失败）",
        "P1-5-03 两个真实执行开关同时为真才算开启",
        "P1-5-04 无权限账号读配置被拒且原因可读",
        "P1-5-05 前端四态标签 data-testid 契约落地",
        "P1-5-06 四态开关区 qc-state-* 四个 testid 与取值域（含未知）",
    ],
    "P1-6": [
        "P1-6-01 partial=true 不得判通过",
        "P1-6-02 翻页截断不得判通过",
        "P1-6-03 接口异常不得判通过：/batch/control-tasks 上游失败降级 200 + partial=true + messages",
        "P1-6-04 刷新汇总的 partial / error 计数必须真实透传",
        "P1-6-05 素材报表翻页截断没有 truncated 标记（遗留风险，xfail）",
        "P1-6-06 control-tasks 分页截断：上游 partial=true 必须原样透传，不得吞成 false",
        "P1-6-07 直播大屏调控任务取数失败：必须标 partial=true 且带原因（不得当成没有任务）",
        "P1-6-08 商品面板计划列表 partial/error：错误块透出 message、列表与 total 清空、data.plans 不渲染",
    ],
    "P1-8": [
        "P1-8-01 五要素口径与 action_service 一致（对象/动作/责任人/截止/停止条件）",
        "P1-8-02 调控预览缺计划/素材/授权：拒绝并给可读原因，不建批次",
        "P1-8-03 驳回必带原因码：空原因/非法原因 400，合法原因归一成原因码，重复驳回 409",
        "P1-8-04 效果标签三选一，未满 24h 不得回填（状态仍是已完成，前端显示观察中）",
        "P1-8-05 效果回填：未满 24h 409、非法标签 400、满 24h 后回填成功且字段齐备",
        "P1-8-06 五要素缺任一项创建被拒（400 并列出缺项），齐全则创建成功（完整率 100%）",
    ],
    "P1-REAL": [
        "P1-REAL-01 A30+B25 追投拦截（真实环境，需凭证）",
        "P1-REAL-02 乘方新建商品计划字段必填 / 权限缺失 / 放量投放被拒",
        "P1-REAL-03 system/contract 四 topic 字段清单与 180 天上限（端点已实现，真实断言）",
        "P1-REAL-04 契约横幅 qc-banner-contract* 的 testid 与取值域（前端未合入仍 skip）",
        "P1-REAL-05 在投任务数三态 → 阻断码：unavailable/degraded/≥40 一律拦截，ok 才放行",
    ],
}


def state_must_degrade(state: str) -> bool:
    """非就绪状态必须降级：四页横幅的判定基准。"""
    return state != "ready"
