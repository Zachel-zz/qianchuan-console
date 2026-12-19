from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)


class ChangePasswordRequest(BaseModel):
    oldPassword: str
    newPassword: str = Field(min_length=6, max_length=128)


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    roleCode: str
    dataScope: str = "all"
    advertiserIds: list[str] = Field(default_factory=list)


class UserUpdateRequest(BaseModel):
    name: str | None = None
    roleCode: str | None = None
    dataScope: str | None = None
    advertiserIds: list[str] | None = None


class UserStatusRequest(BaseModel):
    status: str


class ResetPasswordRequest(BaseModel):
    password: str | None = Field(default=None, min_length=6, max_length=128)


class BatchPreviewRequest(BaseModel):
    advertiserId: str
    planIds: list[str]
    actionType: str
    value: str | float


class BatchExecuteRequest(BatchPreviewRequest):
    autoRollback: bool = False


class BoostPreviewRequest(BaseModel):
    """调控任务预览。

    直播：controlType=live_boost，mode=scale 放量 / cost 控成交成本 / roi 控净成交ROI，
    targetType=video（短视频，可多条）或 live_screen（直播间画面）。
    商品：controlType=product_boost（素材追投，等同放量）/ product_oneclick（一键起量）/
    product_search_first（搜索抢首屏），均需 planId。
    """

    advertiserId: str
    materialIds: list[str] = Field(default_factory=list)
    mode: str = "scale"
    budget: float = 0
    duration: float = 1
    targetValue: float | None = None
    controlType: str = "live_boost"
    targetType: str = "video"
    planId: str = ""
    planName: str = ""
    # 直播画面追投：uni_promotion/ad/material/get(material_type=LIVE_ROOM) 的 room_material_id
    roomMaterialId: str = ""
    # 一键起量探索目标，官方仅支持直播间成交/直播间人气
    externalAction: str = "AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY"
    # 控成本追投的人群定向：gender/age/地域/达人，不传则不限
    audience: dict | None = None
    # 控成本追投的优化目标：roi=综合营销ROI（净成交ROI），bid=直播间成交（成交出价）。
    # 与官方后台一致：追投方式仍是「控成本追投」，优化目标在其下切换。
    costTarget: Literal["roi", "bid"] = "bid"
    # 任务名前缀（账户内唯一后缀由后端追加）；仅自动追投等场景显式指定
    namePrefix: str = ""
    # 快速激活素材弹窗里用户可见的任务名；传了就按原名提交（≤50 字符）
    taskName: str = ""


class BoostExecuteRequest(BoostPreviewRequest):
    autoRollback: bool = False
    # 真实执行二次确认：后端强制要求，防止绕过前端直接下单
    confirmed: bool = False
    # 前端幂等键：同一次提交（含超时后的重试）复用同一值，后端只建一批
    requestId: str = ""


class ControlTaskEditRequest(BaseModel):
    """盯盘面板直接编辑调控任务：一次只改一条任务，至少传一个变更字段。"""

    advertiserId: str
    adId: str
    taskId: str
    budget: float | None = None
    duration: float | None = None
    bid: float | None = None
    roi2Goal: float | None = None
    # 追投素材清单（整份替换）；仅 MATERIAL_ADD_BUDGET 场景生效，至少 1 个、最多 20 个
    materialIds: list[str] | None = None
    # 写前回源校验：前端回传打开面板时看到的值（可能来自缓存），
    # 与平台实时值不一致时拒绝本次提交并提示以平台值为准，避免用旧值覆盖别人的修改。
    expectedBudget: float | None = None
    expectedDuration: float | None = None
    expectedStatus: str | None = None
    # 二次确认：后端强制要求，防止绕过前端直接改线上任务
    confirmed: bool = False


class LivePlanUpdateRequest(BaseModel):
    """直播主计划本体编辑：日预算 / ROI 目标，一次只改一个字段。"""

    advertiserId: str
    planId: str
    field: Literal["budget", "roi_goal"]
    value: float
    # 二次确认：后端强制要求，防止绕过前端直接改线上计划
    confirmed: bool = False


class ProductPlanUpdateRequest(BaseModel):
    """商品计划（含全店托管）本体编辑：日预算 / 支付ROI目标 / 投放开关。

    一次可改多项；confirmed 由后端强制要求，防止绕过前端直接改线上计划。
    """

    advertiserId: str
    planId: str
    budget: float | None = None
    roi2Goal: float | None = None
    optStatus: Literal["", "ENABLE", "DISABLE"] = ""
    confirmed: bool = False


class ControlTaskStatusRequest(BaseModel):
    """批量改调控状态，一次最多 10 条。"""

    advertiserId: str
    adId: str
    taskIds: list[str] = Field(default_factory=list)
    optType: str
    # 写前回源校验：taskId -> 前端看到的当前状态；与平台实时状态不一致时拒绝操作
    expectedStatuses: dict[str, str] = Field(default_factory=dict)
    confirmed: bool = False


class ControlTaskPoolRestoreRequest(BaseModel):
    """可恢复池：恢复前实时校验平台状态，再决定是否恢复。"""

    advertiserId: str
    adId: str = ""
    taskId: str
    confirmed: bool = False


class LiveSpeedBoostRequest(BaseModel):
    """直播全域一键起量：探索目标固定直播间购买，预算 100 起（≥100）且低于计划日预算。"""

    advertiserId: str
    planId: str = ""
    budget: float
    duration: float = 0.5
    name: str = ""
    confirmed: bool = False


class LiveSpeedControlRequest(BaseModel):
    """直播全域一键控量：只有预算，时长平台固定 0.5 小时。"""

    advertiserId: str
    planId: str = ""
    budget: float = 0
    confirmed: bool = False


class LiveSpeedStopRequest(BaseModel):
    """暂停该计划的一键控量（状态读不到，但暂停接口不限控量发起方）。"""

    advertiserId: str
    planId: str = ""


class BigEventWindowRequest(BaseModel):
    """大场活动日期窗口：窗口内不自动追投（只 add）。

    advertiserId 留空表示全部账户生效；时间按北京日期，含首尾两天。
    """

    advertiserId: str = ""
    startDate: date
    endDate: date
    remark: str = Field(default="", max_length=200)
    enabled: bool = True


class MaterialTagCreateRequest(BaseModel):
    """新建本地素材标签（无改名接口：要改只能删了重建）。"""

    advertiserId: str
    name: str = Field(min_length=1, max_length=16)


class MaterialTagBindRequest(BaseModel):
    """素材与标签的绑定 / 解绑：只增删，不做「修改」。"""

    advertiserId: str
    materialIds: list[str] = Field(min_length=1)
    tagIds: list[int] = Field(min_length=1)


class BoostAudienceRules(BaseModel):
    """控成本追投人群定向（对应 control_task/create 的 audience）。

    所有字段留空则不下发 audience（不限人群）。
    """

    gender: Literal["GENDER_FEMALE", "GENDER_MALE", "NONE"] | None = None
    age: list[
        Literal[
            "AGE_BETWEEN_18_23",
            "AGE_BETWEEN_24_30",
            "AGE_BETWEEN_31_40",
            "AGE_BETWEEN_41_49",
            "AGE_ABOVE_50",
        ]
    ] = Field(default_factory=list)
    awemeFanBehaviors: list[
        Literal[
            "COMMENTED_USER",
            "FOLLOWED_USER",
            "GOODS_CARTS_CLICK",
            "GOODS_CARTS_ORDER",
            "LIKED_USER",
            "LIVE_COMMENT",
            "LIVE_EFFECTIVE_WATCH",
            "LIVE_EXCEPTIONAL",
            "LIVE_GOODS_CLICK",
            "LIVE_GOODS_ORDER",
            "LIVE_WATCH",
            "SHARED_USER",
        ]
    ] = Field(default_factory=list)
    awemeFanBehaviorsDays: Literal["DAYS_15", "DAYS_30", "DAYS_60"] | None = None
    awemeFanCategories: list[int] = Field(default_factory=list)
    awemeFanAccounts: list[int] = Field(default_factory=list)
    locationType: Literal["ALL", "CURRENT", "HOME", "TRAVEL"] | None = None
    district: Literal["CITY", "COUNTY", "NONE"] | None = None
    city: list[int] = Field(default_factory=list)
    # true=排除该地域，false=定向该地域
    districtType: bool = False


class NewMaterialTierRules(BaseModel):
    """单个优先级的追投方式与可调控项：P0 / P1-条件一 / P1-条件二 各存一份。

    每个块独立保存，互不覆盖；判定命中哪一级就用哪一块的参数建单。
    """

    enabled: bool = True
    # scale=放量追投，cost=控成本追投
    boostMode: Literal["scale", "cost"] = "scale"
    # 与千川 control_task/create 对齐：预算允许 100 元起，放量追投时长 0.5~24 小时
    budget: float = Field(default=100, ge=100, le=1000000)
    durationHours: float = Field(default=4, ge=0.5, le=24)
    # 预算消耗到该比例仍无成交就自动停
    stopCostRatio: float = Field(default=0.5, gt=0, le=1)
    # 每轮最多处理的素材数（平台单任务上限 20）
    maxMaterialsPerRound: int = Field(default=20, ge=1, le=20)
    # 控成本追投优化目标：净成交ROI目标 / 成交出价，二选一
    costRoiTarget: float | None = Field(default=None, gt=0, le=100)
    costBid: float | None = Field(default=None, gt=0, le=10000)
    # 控成本追投人群定向；空对象/null 表示不限人群
    audience: BoostAudienceRules | None = None

    @model_validator(mode="after")
    def _check_cost_target(self):
        if self.boostMode == "cost":
            if self.costRoiTarget is not None and self.costBid is not None:
                raise ValueError("控成本追投优化目标只能选一个：净成交ROI目标 或 成交出价")
            if self.costRoiTarget is None and self.costBid is None:
                raise ValueError("控成本追投需填写优化目标：净成交ROI目标 或 成交出价")
        return self


class NewMaterialP0Rules(NewMaterialTierRules):
    """P0（第一优先级）：本场已播不足该时长，不做 ROI 判定，直接追投。"""

    # 本场直播时长低于该小时数直接命中 P0
    minSessionHours: float = Field(default=2, gt=0, le=24)


class NewMaterialP1HighRules(NewMaterialTierRules):
    """P1 条件一：本场 1h 净 ROI ≥ 目标 ROI × 该系数才追投。"""

    roiRatio: float = Field(default=0.9, gt=0, le=100)


class NewMaterialP1LowRules(NewMaterialTierRules):
    """P1 条件二：本场 1h 净 ROI < 目标 ROI × 该系数才追投。"""

    roiRatio: float = Field(default=0.9, gt=0, le=100)


class NewMaterialRules(BaseModel):
    """场景 NEW_MATERIAL：新素材 add 成功后的自动追投规则（优先级分层）。

    判定顺序：先判 P0（时长不足直接追投）；P0 未命中再进 P1，
    P1 的两个条件并列且互斥，同一轮最多命中一个。
    三块参数各自独立保存，互不覆盖。
    """

    enabled: bool = True
    p0: NewMaterialP0Rules = Field(default_factory=NewMaterialP0Rules)
    p1High: NewMaterialP1HighRules = Field(default_factory=NewMaterialP1HighRules)
    p1Low: NewMaterialP1LowRules = Field(default_factory=NewMaterialP1LowRules)

    @model_validator(mode="after")
    def _sync_p1_boundary(self):
        """P1 两条条件必须首尾相接：共用同一个 ROI 系数，避免中间出现空档。

        这样任意本场 ROI 落下来必然命中「≥ 阈值」或「< 阈值」其中之一；
        P1 的判定起点就是 P0 的时长门槛（P0 未命中才进 P1），时间轴同样无缝。
        """
        self.p1Low.roiRatio = self.p1High.roiRatio
        return self


class SessionStartRules(BaseModel):
    """场景 SESSION_START：开播后存量素材筛选追投（本场只判定一次）。

    数据窗口固定近 3 天（不可配）。基准 = 该计划下全部直播视频素材的合计口径：
    整体消耗为计划素材消耗合计，整体综合 ROI = 计划素材成交金额合计 / 消耗合计。
    命中条件：近 3 天单素材 ROI ≥ 计划整体 ROI × roiRatio，
    且单素材消耗 ≥ 计划整体消耗 × costRatio；每 packSize 条打一包。
    """

    enabled: bool = True
    roiRatio: float = Field(default=0.8, gt=0, le=10)
    costRatio: float = Field(default=0.02, gt=0, le=1)
    packSize: int = Field(default=10, ge=1, le=20)
    # 开播时长门槛（分钟）：只在本场开播 ≤ 该时长时做这一次判定；超窗不再补做
    sessionWindowMinutes: int = Field(default=30, ge=0, le=240)
    # 与千川 control_task/create 对齐：预算允许 100 元起，放量追投时长 0.5~24 小时
    budget: float = Field(default=200, ge=100, le=1000000)
    durationHours: float = Field(default=5, ge=0.5, le=24)
    # 存量追投固定为放量，保留字段便于前端展示
    boostMode: Literal["scale"] = "scale"


class SessionLowRoiStopRules(BaseModel):
    """停投规则 SESSION_LOW_ROI：本场净 ROI 低于目标 × 系数时处理调控任务。

    判定节奏固定「超过起判时长判第一次，之后每 30 分钟判一次」，不做成可配。
    命中后按任务是否已产生成交分流：无 ROI → 结束（DISABLE），有 ROI → 暂停（PAUSE）。
    """

    enabled: bool = True
    # 命中阈值系数：本场净 ROI ≤ 目标 ROI × 0.65
    roiRatio: float = Field(default=0.65, gt=0, le=1.5)
    # 本场直播时长达到该小时数后才开始第一次判定，此后每 30 分钟判一次
    minSessionHours: float = Field(default=1, gt=0, le=24)


class AutoBoostSettingsUpdate(BaseModel):
    """PUT /batch/auto-boost/settings 的入参。

    advertiserId 留空表示写全局默认；scenario 见场景枚举。
    规则字段既可直接平铺在 body 顶层，也可放 settings 对象里（二者等价）。
    """

    model_config = ConfigDict(extra="allow")

    advertiserId: str = ""
    scenario: str = "NEW_MATERIAL"
    settings: dict[str, Any] | None = None


class SyncRequest(BaseModel):
    targetDate: date | None = None
    days: int = 1


class ActionCreateRequest(BaseModel):
    """动作台账新建：五要素（对象/动作/责任人/截止/停止条件）缺一不可。

    字段留空由服务端统一报「缺少哪些要素」，避免前端各自拼错误文案。
    """

    advertiserId: str = ""
    targetObject: str = ""
    actionType: str = ""
    ownerName: str = ""
    dueAt: datetime | None = None
    stopCondition: str = ""
    level: str = "L3"
    sourceConclusionId: str = ""


class ActionRejectRequest(BaseModel):
    reason: str = ""
    note: str = ""


class ActionCompleteRequest(BaseModel):
    result: str = ""


class ActionEffectRequest(BaseModel):
    label: str = ""
    note: str = ""


class ReportPeriodSyncRequest(BaseModel):
    """历史全域分区冷备同步（P1-4）。

    C-2 未定，不提供默认区间：startDate / endDate 必须显式传入；
    advertiserIds 留空表示当前用户可见的全部账户。
    """

    advertiserIds: list[str] = Field(default_factory=list)
    startDate: date
    endDate: date

