"""权限码、角色定义与数据范围枚举。

服务端是唯一安全边界：所有接口通过 require_permission 做接口级鉴权，
前端隐藏按钮只是体验优化。
"""


class Perm:
    DASHBOARD_VIEW = "dashboard:view"
    ACCOUNT_VIEW = "account:view"
    PLAN_VIEW = "plan:view"
    CREATIVE_VIEW = "creative:view"
    BATCH_PREVIEW = "batch:preview"
    BATCH_EXECUTE = "batch:execute"
    AUDIT_VIEW = "audit:view"
    USER_MANAGE = "user:manage"
    SYNC_RUN = "sync:run"
    # 品牌管理：读 / 画像写 / 品牌与账号维护
    BRAND_VIEW = "brand:view"
    BRAND_PROFILE_EDIT = "brand:profile_edit"
    BRAND_MANAGE = "brand:manage"
    # 二期占位：直播运营端，本期不实现，仅保留权限位
    LIVE_VIEW = "live:view"
    LIVE_REVIEW = "live:review"
    LIVE_TASK_EDIT = "live:task_edit"
    SCRIPT_DIAGNOSE = "script:diagnose"


PERMISSION_CATALOG = [
    {"code": Perm.DASHBOARD_VIEW, "name": "查看盯盘面板", "module": "盯盘", "phase": 1},
    {"code": Perm.ACCOUNT_VIEW, "name": "查看账户", "module": "盯盘", "phase": 1},
    {"code": Perm.PLAN_VIEW, "name": "查看计划与明细", "module": "盯盘", "phase": 1},
    {"code": Perm.CREATIVE_VIEW, "name": "查看素材排行", "module": "素材", "phase": 1},
    {"code": Perm.BATCH_PREVIEW, "name": "批量操作-预览", "module": "批量操作", "phase": 1},
    {"code": Perm.BATCH_EXECUTE, "name": "批量操作-执行", "module": "批量操作", "phase": 1},
    {"code": Perm.AUDIT_VIEW, "name": "查看操作审计", "module": "审计", "phase": 1},
    {"code": Perm.USER_MANAGE, "name": "员工与角色管理", "module": "系统", "phase": 1},
    {"code": Perm.SYNC_RUN, "name": "手动触发数据同步", "module": "系统", "phase": 1},
    {"code": Perm.BRAND_VIEW, "name": "查看品牌管理", "module": "品牌", "phase": 1},
    {"code": Perm.BRAND_PROFILE_EDIT, "name": "编辑品牌画像", "module": "品牌", "phase": 1},
    {"code": Perm.BRAND_MANAGE, "name": "品牌与账号维护", "module": "品牌", "phase": 1},
    {"code": Perm.LIVE_VIEW, "name": "直播运营面板（二期占位）", "module": "直播运营", "phase": 2},
    {"code": Perm.LIVE_REVIEW, "name": "场后复盘（二期占位）", "module": "直播运营", "phase": 2},
    {"code": Perm.LIVE_TASK_EDIT, "name": "直播盯盘-调控任务编辑", "module": "直播运营", "phase": 1},
    {"code": Perm.SCRIPT_DIAGNOSE, "name": "话术诊断（二期占位）", "module": "直播运营", "phase": 2},
]

# 角色 -> 权限码；投手默认数据范围 all，运营默认 bound
ROLE_DEFINITIONS = [
    {
        "code": "admin",
        "name": "管理员",
        "description": "员工录入、角色分配、全量数据与批量操作、审计查看",
        "default_data_scope": "all",
        "permissions": [item["code"] for item in PERMISSION_CATALOG],
    },
    {
        "code": "buyer",
        "name": "投手",
        "description": "全部投放账户盯盘与批量操作",
        "default_data_scope": "all",
        "permissions": [
            Perm.DASHBOARD_VIEW,
            Perm.ACCOUNT_VIEW,
            Perm.PLAN_VIEW,
            Perm.CREATIVE_VIEW,
            Perm.BATCH_PREVIEW,
            Perm.BATCH_EXECUTE,
            Perm.AUDIT_VIEW,
            Perm.LIVE_TASK_EDIT,
            Perm.BRAND_VIEW,
            Perm.BRAND_PROFILE_EDIT,
            Perm.BRAND_MANAGE,
        ],
    },
    {
        "code": "operator",
        "name": "运营",
        "description": "仅看绑定直播间/账户的数据（二期接入直播运营端）",
        "default_data_scope": "bound",
        "permissions": [
            Perm.DASHBOARD_VIEW,
            Perm.ACCOUNT_VIEW,
            Perm.PLAN_VIEW,
            Perm.CREATIVE_VIEW,
            Perm.LIVE_VIEW,
            Perm.BRAND_VIEW,
            Perm.BRAND_PROFILE_EDIT,
        ],
    },
    {
        "code": "editor",
        "name": "剪辑",
        "description": "素材维度只读（二期接入素材协作）",
        "default_data_scope": "bound",
        "permissions": [Perm.CREATIVE_VIEW, Perm.BRAND_VIEW],
    },
]


class ResourceType:
    """行级数据范围可容纳的资源类型，预留店铺维度。"""
    ADVERTISER = "advertiser"
    SHOP = "shop"
    LIVE_ROOM = "live_room"


class DataScope:
    ALL = "all"
    BOUND = "bound"
