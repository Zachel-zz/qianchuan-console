"""直播盯盘的实时数据模型：计划状态变更历史 + 素材消耗快照。

为什么要这两张表（实测结论，2026-11-14）：
1. 千川开放接口没有「开播时间」字段，报表也**没有** 5 分钟/分钟粒度
   （report/uni_promotion/data/get 传 range_stat_time_5min 等 13 个候选维度全部 40000，
   其它 report 接口全 404）。唯一的分钟级信号是计划 status 的变更：
   直播计划在开播时转 DELIVERY_OK、下播时转 LIVE_ROOM_OFF，因此状态变更时间就是
   开播/下播时间。这里把每次探测到的状态变化只追加地记下来，作为本场起止的事实口径。
2. 报表数据本身是近实时的（实测同一账户日累计 stat_cost 90 秒内 62.21 → 70.29，
   当前小时桶在整点前就已在累积），所以「每 5 分钟拉一次累计值、相邻快照做差」
   可以得到 5 分钟级增量，用来近似后台大屏的「近 5 分钟消耗」。
"""
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import utcnow
from app.db.base import Base


class LivePlanStatusEvent(Base):
    """直播计划投放状态变更历史（只追加，不更新不删除）。

    - observed_at：服务观测到该状态的时间（UTC，探测间隔 60 秒，故精度 ±1 分钟），
      这是本场开播/下播时间的事实口径。
    - plan_modify_time：接口 ad_info.modify_time 原值（北京时间字符串）。
      实测语义是「计划最后修改时间」，不是状态变更专用时间：账户 1772821825448963
      转 LIVE_ROOM_OFF 时它正好等于变更时刻，但账户 1721805372122123 的 modify_time
      19:43:19 与千川后台「开播时间 19:44:18」相差 59 秒。因此只用于交叉校准展示，
      绝不拿来覆盖 observed_at。
    - is_baseline：服务首次看到该账户时写入的基线，不是一次状态变更，
      不能当作开播时间使用。
    """

    __tablename__ = "live_plan_status_events"
    __table_args__ = (
        Index("ix_live_status_adv_time", "advertiser_id", "observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    plan_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(32), default="")
    opt_status: Mapped[str] = mapped_column(String(16), default="")
    prev_status: Mapped[str] = mapped_column(String(32), default="")
    observed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    plan_modify_time: Mapped[str] = mapped_column(String(32), default="")
    probe_interval_seconds: Mapped[int] = mapped_column(Integer, default=60)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    # 本次探测命中 40100 重试的次数，便于排查精度损失
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    # 本轮探测距上次成功探测的间隔；>0 且超过阈值表示停机造成的观测缺口，
    # 缺口期间的下播→开播无法被观测，本场起点改由平台 modify_time 兜底
    observation_gap_seconds: Mapped[int] = mapped_column(Integer, default=0)


class LiveCostSnapshot(Base):
    """素材/账户消耗累计快照（每 5 分钟一张），差分得到区间增量。

    scope=material 时 dimension_id 是素材 id（直播间画面用 LIVE_SCREEN）；
    scope=account 时 dimension_id 为空、值为账户级当日累计。
    所有值为「统计日 00:00 至 captured_at」的累计值，同一天内单调递增，
    因此相邻快照相减即区间增量；跨零点会重置，差分时必须校验 stat_date 一致。
    """

    __tablename__ = "live_cost_snapshots"
    __table_args__ = (
        Index("ix_live_snapshot_adv_scope_time", "advertiser_id", "scope", "captured_at"),
        Index("ix_live_snapshot_adv_date", "advertiser_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(16), default="material")  # account|material
    dimension_id: Mapped[str] = mapped_column(String(64), default="")
    material_name: Mapped[str] = mapped_column(String(255), default="")
    source_key: Mapped[str] = mapped_column(String(24), default="")  # live_video|product_video|live_screen
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    cost: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    settle_amount: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    settle_order_count: Mapped[float] = mapped_column(Float, default=0)
    pay_order_count: Mapped[float] = mapped_column(Float, default=0)
    gmv: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    refund_amount: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    refund_order_count: Mapped[float] = mapped_column(Float, default=0)


class LiveMaterialPoolItem(Base):
    """全域素材池：账户下全域抓取到的全部素材（含未加入投放）。

    业务事实（用户确认 + 接口实测）：素材有两个来源——本地上传到千川素材库、
    抖音号主页发布的视频；全域会自动抓取进来。抓到的素材要手动加入全域投放
    才能被调控（追投），未加入的素材全域也会拿去测并可能产生消耗，但不可调控。

    接口侧能拿到的三份清单（实测账户 1866351496458307 / 1772821825448963）：
    - uni_promotion/ad/material/get：已加入投放的素材，material_status 区分
      DELIVERY_OK（投放中）/ DELIVERY_NOT（不可投）/ DELETED（已删除）；
    - file/video/aweme/get：抖音号主页视频全量（含未加入投放），
      字段有 material_id / aweme_item_id / title / duration / url，**没有创建时间**；
    - video/get：千川素材库本地上传视频（含未加入投放），有 create_time 与 source。

    因此「是否已加入投放」= material_id 是否出现在上面第一份清单里；
    「入池时间」记 pool_joined_at，写入一次后固定：「当天新增」按它判定，
    「视频」页的「创建时间」列也显示它。老素材取素材报表创建时间
    （material_create_time_v2 / 素材库 create_time）；部署后首次观测到 in_plan=1
    的新素材取当时的观测时间（LiveMaterialPoolDeploy 提供部署基线用于区分历史行）。
    历史行绝不用部署后的时间重新标记，拿不到时间就保持 NULL。
    """

    __tablename__ = "live_material_pool_items"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "material_id", name="uq_material_pool_item"),
        Index("ix_material_pool_adv_seen", "advertiser_id", "seen"),
        # 大屏「当天新增」按 pool_joined_at 过滤；明细按 in_plan + 未回填过滤。
        # 600MB+ 的库上不带索引会全表扫，直接拖慢大屏与明细接口。
        Index("ix_material_pool_adv_joined", "advertiser_id", "pool_joined_at"),
        Index("ix_material_pool_adv_inplan", "advertiser_id", "in_plan"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="unknown")  # aweme|local|unknown
    in_plan: Mapped[bool] = mapped_column(Boolean, default=False)
    material_status: Mapped[str] = mapped_column(String(24), default="")
    # 平台审核状态（material/get 的 audit_status）：PASS / REJECT / 空
    audit_status: Mapped[str] = mapped_column(String(24), default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    cover_url: Mapped[str] = mapped_column(String(500), default="")
    duration: Mapped[int] = mapped_column(Integer, default=0)
    cost_today: Mapped[float] = mapped_column(Float, default=0)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    # 素材首次加入本直播计划的时刻（本地观测，UTC）。仅作参考展示，
    # 不再用于「当天新增」判定；历史存量不回填。
    plan_joined_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 平台素材创建时间（报表 material_create_time_v2 / 素材库 create_time），UTC。
    # 用于「视频素材」表的「创建时间」列展示，观测时间不参与。
    material_created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 素材入池时间（UTC），固定值：写入一次后不再回写。
    # - 历史存量：由素材报表创建时间（material_create_time_v2 / 素材库 create_time）回填；
    # - 部署后首次观测到 in_plan=1 的素材：写首次观测时间（pool_joined_source=local_observed）；
    # - 平台与本地都拿不到时保持 NULL（未知），绝不用部署前的时间冒充。
    # 与 first_seen_at（首次观测）分开存，互不覆盖。
    pool_joined_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pool_joined_source: Mapped[str] = mapped_column(String(24), default="")
    # 首次采集（服务第一次看到该账户）写入的存量素材，不算「新增」
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    # 最近一次采集是否仍在池里（素材会被删除/下架）
    seen: Mapped[bool] = mapped_column(Boolean, default=True)


class LiveMaterialPoolDeploy(Base):
    """素材池「入池时间」口径的部署基线（单行，id=1）。

    用来区分「历史行」和「部署后新入池」：只有 first_seen_at >= deployed_at 的素材，
    才允许把首次观测到 in_plan=1 的时刻写成入池时间；历史行只能用素材报表创建时间回填，
    拿不到就保持 NULL。部署时间一旦写入不再变化，保证迁移可重复执行且结果一致。
    """

    __tablename__ = "live_material_pool_deploy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    deployed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    note: Mapped[str] = mapped_column(String(200), default="")


class LiveMaterialAddRecord(Base):
    """自动加素材（uni_promotion/ad/material/add）的尝试记录。

    口径（用户 2026-11-15 确认）：
    - 每轮只处理抖音主页第 1 页的前 20 条，未入池的调 add；
    - 已入池 = material_select_type=CUSTOM 且 material_status=DELIVERY_OK；
    - 「当日新增」= 当天本服务 add 成功的条数，同事手工加的不计入。

    唯一键 (advertiser_id, plan_id, aweme_item_id) 保证同一条素材只会有一条记录：
    失败重试是更新同一行（累加 attempts），不会重复 add、也不会把统计撑大。
    added_at / stat_date 只在成功时写，stat_date 是成功当天的北京日期，
    直接用于「当日新增」计数，避免查询时再做时区换算。
    """

    __tablename__ = "live_material_add_records"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "plan_id", "aweme_item_id", name="uq_material_add_record"
        ),
        Index("ix_material_add_adv_date", "advertiser_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plan_id: Mapped[str] = mapped_column(String(32), nullable=False)
    aweme_item_id: Mapped[str] = mapped_column(String(64), nullable=False)
    material_id: Mapped[str] = mapped_column(String(64), default="")
    video_id: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    image_mode: Mapped[str] = mapped_column(String(32), default="")
    first_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    added_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stat_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    message: Mapped[str] = mapped_column(String(500), default="")


class LiveAutoBoostEvent(Base):
    """自动追投的每一次判断 / 追投 / 停投记录（用户要求可解释「为什么没追投」）。

    action：
      - judge：只做了判断，没建任务（ROI 未到阈值、无候选素材、参数校验失败等）
      - boost：为一批素材创建追投任务（沙盘下 decision=boost_sandbox，不建任务）
      - stop ：任务预算消耗过半仍无成交，自动停投
    decision 与 reason_code 给前端做枚举展示，reason 是给人看的中文说明。
    同一场次里连续相同的 judge 结论只在首轮落库，避免每 5 分钟刷一行。
    """

    __tablename__ = "live_auto_boost_events"
    __table_args__ = (
        Index("ix_auto_boost_adv_date", "advertiser_id", "stat_date"),
        Index("ix_auto_boost_task", "task_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # 场景标识（NEW_MATERIAL / SESSION_START / 后续新场景），老数据迁移时补 NEW_MATERIAL
    scenario: Mapped[str] = mapped_column(String(32), default="NEW_MATERIAL", index=True)
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    stat_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    session_start_at: Mapped[str] = mapped_column(String(32), default="")
    action: Mapped[str] = mapped_column(String(16), default="judge")
    decision: Mapped[str] = mapped_column(String(24), default="")
    reason_code: Mapped[str] = mapped_column(String(40), default="")
    reason: Mapped[str] = mapped_column(String(500), default="")
    # 本轮命中的优先级与条件：P0 / P1；条件见 auto_boost_service.RULE_CONDITIONS
    rule_tier: Mapped[str] = mapped_column(String(8), default="")
    rule_condition: Mapped[str] = mapped_column(String(32), default="")
    session_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    roi_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    roi_source: Mapped[str] = mapped_column(String(32), default="")
    material_ids: Mapped[str] = mapped_column(Text, default="[]")
    material_count: Mapped[int] = mapped_column(Integer, default=0)
    task_id: Mapped[str] = mapped_column(String(32), default="")
    budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    order_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    real_execute: Mapped[bool] = mapped_column(Boolean, default=False)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveAutoBoostSetting(Base):
    """「新素材自动追投」规则参数（单行，id=1），前端可读可改，重启后仍生效。

    规则参数不再写死在代码常量里：阈值系数、按直播间覆盖、追投方式、预算、时长、
    停投比例、每轮素材上限都从这张表读。默认值只在首次建行时写入。
    """

    __tablename__ = "live_auto_boost_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    default_roi_ratio: Mapped[float] = mapped_column(Float, default=0.9)
    # JSON 数组：[{"keyword": "KEIGAN", "ratio": 1.125}, ...]，按直播间名/账号名关键词匹配
    room_ratios: Mapped[str] = mapped_column(Text, default='[{"keyword":"KEIGAN","ratio":1.125}]')
    # scale=放量追投，cost=控成本追投
    boost_mode: Mapped[str] = mapped_column(String(16), default="scale")
    default_budget: Mapped[float] = mapped_column(Float, default=100)
    default_duration_hours: Mapped[float] = mapped_column(Float, default=4)
    # 预算消耗到该比例仍无成交就自动停（0~1）
    stop_cost_ratio: Mapped[float] = mapped_column(Float, default=0.5)
    max_materials_per_round: Mapped[int] = mapped_column(Integer, default=20)
    # 本场直播时长低于该小时数时不做 ROI 门槛判定，直接按规则追投（默认 2 小时）
    min_session_hours: Mapped[float] = mapped_column(Float, default=2.0)
    # 控成本追投的目标成交成本；仅 boost_mode=cost 时使用
    cost_target: Mapped[float | None] = mapped_column(Float, nullable=True)
    # ↓ 存量素材筛选追投（开播后第一轮判定一次，按本场幂等）
    stock_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 单素材 ROI ≥ 计划整体 ROI × 该比例
    stock_roi_ratio: Mapped[float] = mapped_column(Float, default=0.8)
    # 单素材消耗 ≥ 计划整体消耗 × 该比例
    stock_cost_ratio: Mapped[float] = mapped_column(Float, default=0.02)
    stock_pack_size: Mapped[int] = mapped_column(Integer, default=10)
    stock_budget: Mapped[float] = mapped_column(Float, default=200)
    stock_duration_hours: Mapped[float] = mapped_column(Float, default=5)
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveAutomationRule(Base):
    """按「账户 + 场景/规则」存自动化规则（JSON）。

    为什么用 JSON 而不是每个场景加一堆列：场景会持续增加（NEW_MATERIAL /
    SESSION_START / 停投规则 / 大场 ...），新增场景只需加一个场景定义 + 规则 schema，
    这张表结构不用动。advertiser_id 为空串表示全局默认，账户行优先。
    """

    __tablename__ = "live_automation_rules"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "scenario", name="uq_automation_rule_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    scenario: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    rules: Mapped[str] = mapped_column(Text, default="{}")
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveAutoStopRun(Base):
    """停投执行流水：一个 账户+计划+本场+规则+判定节点 一条。"""

    __tablename__ = "live_auto_stop_runs"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id",
            "plan_id",
            "session_start_at",
            "rule",
            "hour_index",
            name="uq_auto_stop_node",
        ),
        Index("ix_auto_stop_adv", "advertiser_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    scenario: Mapped[str] = mapped_column(String(32), default="STOP_SESSION_LOW_ROI")
    rule: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    session_start_at: Mapped[str] = mapped_column(String(32), default="")
    # 第几个判定节点：1=刚过起判时长的第一次判定，之后每 30 分钟 +1
    hour_index: Mapped[int] = mapped_column(Integer, default=1)
    session_hours: Mapped[float | None] = mapped_column(Float, nullable=True)
    session_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    session_settle: Mapped[float | None] = mapped_column(Float, nullable=True)
    session_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    roi_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    # triggered=命中并执行；not_hit=未命中；skipped/failed=跳过或失败
    status: Mapped[str] = mapped_column(String(16), default="running")
    reason_code: Mapped[str] = mapped_column(String(48), default="")
    reason: Mapped[str] = mapped_column(String(500), default="")
    task_total: Mapped[int] = mapped_column(Integer, default=0)
    stopped_tasks: Mapped[str] = mapped_column(Text, default="[]")
    paused_tasks: Mapped[str] = mapped_column(Text, default="[]")
    task_results: Mapped[str] = mapped_column(Text, default="[]")
    real_execute: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveAutoBoostSettingAudit(Base):
    """自动追投规则的修改审计：谁改的、改前改后。"""

    __tablename__ = "live_auto_boost_setting_audits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 审计也带场景/账户维度，新增场景天然可查
    advertiser_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    scenario: Mapped[str] = mapped_column(String(32), default="NEW_MATERIAL", index=True)
    operator: Mapped[str] = mapped_column(String(64), default="")
    before: Mapped[str] = mapped_column(Text, default="{}")
    after: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveBigEventWindow(Base):
    """大场活动日期窗口：命中窗口的日期不自动追投（只 add）。

    用户口径（2026-11-15）：在「批量调控」板块维护日期区间，填了就算大场；
    没填就按日常处理。`advertiser_id` 为空表示全部账户生效。
    暂未拿到更细的判定依据，因此只按日期 + 可选账户做排除，不做其它猜测。
    """

    __tablename__ = "live_big_event_windows"
    __table_args__ = (Index("ix_big_event_window_date", "start_date", "end_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    remark: Mapped[str] = mapped_column(String(200), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class MaterialTag(Base):
    """本地素材标签库（按账户隔离）。

    千川开放平台没有自定义素材标签的读写接口（实测 8 个候选路径全部 404），
    只有只读的素材评估标签，因此这里自建标签库，**与千川后台「标签管理」互不同步**。
    标签只支持新建 / 删除：不提供改名，要改只能删了重建（语义上避免历史绑定失真）。
    """

    __tablename__ = "material_tags"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "name", name="uq_material_tag_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class MaterialTagLink(Base):
    """素材与标签的绑定关系（只增删，不做修改）。

    唯一键 (advertiser_id, material_id, tag_id) 保证重复绑定幂等；
    删除标签时同步删除其绑定行，避免残留孤儿关系。
    """

    __tablename__ = "material_tag_links"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "material_id", "tag_id", name="uq_material_tag_link"
        ),
        Index("ix_material_tag_link_material", "advertiser_id", "material_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    material_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tag_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveSpeedControl(Base):
    """直播全域「一键调速」本地记账（起量 / 控量）。

    为什么要本地记账：平台只提供起量任务的状态查询（control_task/list scene=SMART_BOOST），
    一键控量的查询接口（control_task/smart_control/list|get）实测全部 404，
    客户在千川后台发起的控量在本系统里读不到任何状态。因此：
    - 本表只记录「通过本系统发起」的起量 / 控量，用于互斥判断与「正在一键控量」按钮；
    - 客户后台发起的控量不在本表，本系统无法感知、也无法暂停；
    - 起量行仅作审计，状态以平台 control_task/list 为准（本表 status 只做兜底）。

    kind=boost（一键起量）/ control（一键控量）；
    status=running / stopped / expired / failed；
    duration_hours：控量固定 0.5，起量按用户所选（0.5~24，0.5 步进）。
    """

    __tablename__ = "live_speed_controls"
    __table_args__ = (
        Index("ix_live_speed_adv_plan", "advertiser_id", "plan_id"),
        Index("ix_live_speed_adv_status", "advertiser_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plan_id: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_name: Mapped[str] = mapped_column(String(200), default="")
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # boost|control
    status: Mapped[str] = mapped_column(String(16), default="running")
    budget: Mapped[float] = mapped_column(Float, default=0)
    duration_hours: Mapped[float] = mapped_column(Float, default=0.5)
    external_action: Mapped[str] = mapped_column(String(64), default="")
    task_id: Mapped[str] = mapped_column(String(32), default="")
    platform_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    platform_message: Mapped[str] = mapped_column(String(500), default="")
    source: Mapped[str] = mapped_column(String(16), default="local")  # local|platform
    created_by: Mapped[str] = mapped_column(String(64), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveAwemeMaterial(Base):
    """抖音主页素材（按 aweme_item_id 归集），用于「当天新增且未入池」判定。

    为什么单独建表：
    - 主页接口不返回发布时间，`file/video/aweme/get` 的 page_info.cursor 是毫秒时间戳，
      列表按发布时间倒序，可用来判断某页是否落在今天；
    - 部分主页视频 `material_id` 为空（全域还没分配素材 ID），素材池表以 material_id
      为主键存不进去，只能按 aweme_item_id 记录；
    - 判定口径：每天 00:05 做一次全量抓取并标记 is_day_baseline=True，
      当天增量抓到的记 False；「当天新增」= is_day_baseline=False 的记录。
    """

    __tablename__ = "live_aweme_materials"
    __table_args__ = (
        UniqueConstraint("advertiser_id", "aweme_item_id", name="uq_aweme_material"),
        Index("ix_aweme_material_adv_day", "advertiser_id", "is_day_baseline"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    aweme_item_id: Mapped[str] = mapped_column(String(64), nullable=False)
    material_id: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    in_plan: Mapped[bool] = mapped_column(Boolean, default=False)
    # 当天 00:05 全量抓取时已存在 → True；当天后来才出现 → False
    is_day_baseline: Mapped[bool] = mapped_column(Boolean, default=True)
    baseline_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class LiveStockBoostRun(Base):
    """「存量素材筛选追投」每场的执行记录（按 账户+计划+本场起点 唯一）。

    用户口径（2026-11-15）：只在本场开播后的第一轮判定一次，执行完即视为本场已执行，
    后续轮次不再跑；下播后新一场重新开始。因此这张表同时承担幂等与审计。
    """

    __tablename__ = "live_stock_boost_runs"
    __table_args__ = (
        UniqueConstraint(
            "advertiser_id", "plan_id", "session_start_at", name="uq_stock_boost_session"
        ),
        Index("ix_stock_boost_adv", "advertiser_id", "plan_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # 场景标识，当前固定 SESSION_START；保留列以便后续场景复用本表
    scenario: Mapped[str] = mapped_column(String(32), default="SESSION_START", index=True)
    plan_id: Mapped[str] = mapped_column(String(32), default="")
    session_start_at: Mapped[str] = mapped_column(String(32), default="")
    stat_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # running / done / skipped / failed
    status: Mapped[str] = mapped_column(String(16), default="running")
    reason_code: Mapped[str] = mapped_column(String(40), default="")
    reason: Mapped[str] = mapped_column(String(500), default="")
    lookback_days: Mapped[int] = mapped_column(Integer, default=3)
    plan_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    plan_roi: Mapped[float | None] = mapped_column(Float, nullable=True)
    roi_floor: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_floor: Mapped[float | None] = mapped_column(Float, nullable=True)
    material_count: Mapped[int] = mapped_column(Integer, default=0)
    package_count: Mapped[int] = mapped_column(Integer, default=0)
    # [{"taskId","ok","code","message","budget","durationHours","materialIds"}]
    packages: Mapped[str] = mapped_column(Text, default="[]")
    real_execute: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
