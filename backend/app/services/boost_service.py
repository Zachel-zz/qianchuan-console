"""调控任务（直播追投 / 商品三种调控）：预览 → 二次确认 → 执行 → 审计 → 回滚。

对应千川开放平台：
- 创建调控任务 POST /open_api/v1.0/qianchuan/uni_promotion/ad/control_task/create/
- 修改任务调控状态 POST .../control_task/status/update/
- 权限点：工具-全域计划调控工具

业务模型（以官方手册 + 后台截图为准）：
- 直播：一个抖音号仅一条主计划；人在计划下对短视频（1~20 条）或直播间画面发起追投。
  放量追投 = 时长 + 独立预算；控成本追投 = 净成交ROI 或 成交成本 + 日预算（成交目标须 ≥5×目标成本）。
- 商品：一个账户可有多条商品计划；每条计划有三种调控 —— 一键起量、素材追投（等同放量追投）、
  搜索抢首屏。后两者参数项目前只有后台截图，标注「待真实后台确认」，不做臆造。

接口硬约束（服务端强制校验，前端只做提示）：
- 单次素材 1~20 个，且仅支持视频素材（material_ids 只收视频）
- 追投预算独立于主计划，不占主计划日预算；单次上限 1,000,000 元
- 放量追投时长 0.5~24 小时，步进 0.5
- 控成交成本目标 0.01~10000；控净成交ROI目标 0.01~100

当前 DATA_SOURCE=mock / executor=mock，执行器为模拟，不会真的调用千川写接口。
"""
from datetime import date

import json
import threading

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import Advertiser, Creative
from app.models.metrics import MetricPoint
from app.models.ops import BatchJob, BatchJobItem
from app.models.rbac import User
from app.services import (
    batch_service,
    material_board_service,
    material_pool_service,
    product_control_service,
)
from app.services.audit_service import write_audit
from app.services.task_name import build_task_name

MODE_LABELS = {"scale": "放量追投", "cost": "控成本追投（成交成本）", "roi": "控成本追投（净成交ROI）"}
CONTROL_LABELS = {
    "live_boost": "直播 · 素材/画面追投",
    "product_boost": "商品 · 素材追投（等同放量追投）",
    "product_oneclick": "商品 · 一键起量",
    "product_search_first": "商品 · 搜索抢首屏",
}
MAX_MATERIALS = 20
MIN_DURATION = 0.5
MAX_DURATION = 24
MAX_BUDGET = 1000000
# 官方文案写「大于100元」，但千川后台可填 100；本地只挡低于 100，
# 等于 100 时交给接口判定，避免误挡合法值
MIN_BOOST_BUDGET = 100
# 在投调控任务本地保守阈值：按「同抖音号下全部计划」客户端求和后与它比较。
# 注意：平台 control_task/list 的 ad_id 必填、没有账户维度列表，「同一抖音号 40 个」
# 的平台语义与超限错误码均未实测（C-8），这里只作为本系统自己的拦截阈值，文案不得写成平台结论。
ACTIVE_TASK_LIMIT = 40
# 在投任务数三态 → 阻断原因码（前端提示、测试断言、审计排查共用一份口径）
ACTIVE_TASK_STATE_BLOCKERS = {
    "degraded": "ACTIVE_TASK_COUNT_PARTIAL",
    "unavailable": "ACTIVE_TASK_COUNT_UNKNOWN",
}
ACTIVE_TASK_STATUS = "PROCESSING"
EXTERNAL_ACTIONS = {
    "AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY": "直播间成交",
    "AD_CONVERT_TYPE_LIVE_HEAT": "直播间人气",
}
CONTROL_API_PATHS = {
    "live_boost": "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/create/",
    "product_boost": "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/create/",
    "product_oneclick": "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/create/",
    "product_search_first": "",
}
# create 文档明确仅这两个 scene；搜索抢首屏无开放接口
SCENE_BY_CONTROL = {
    "live_boost": "MATERIAL_ADD_BUDGET",
    "product_boost": "MATERIAL_ADD_BUDGET",
    "product_oneclick": "SMART_BOOST",
}


def _real_source() -> bool:
    return settings.data_source.lower() == "qianchuan"


AUDIENCE_GENDERS = {"GENDER_FEMALE", "GENDER_MALE", "NONE"}
AUDIENCE_AGES = {
    "AGE_BETWEEN_18_23",
    "AGE_BETWEEN_24_30",
    "AGE_BETWEEN_31_40",
    "AGE_BETWEEN_41_49",
    "AGE_ABOVE_50",
}
AUDIENCE_BEHAVIORS = {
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
}
AUDIENCE_BEHAVIOR_DAYS = {"DAYS_15", "DAYS_30", "DAYS_60"}
AUDIENCE_LOCATION_TYPES = {"ALL", "CURRENT", "HOME", "TRAVEL"}
AUDIENCE_DISTRICTS = {"CITY", "COUNTY", "NONE"}


def clean_audience(raw) -> dict | None:
    """把人群定向归一化成 create 接口的 audience 结构；全部为空返回 None（不传）。"""
    if not isinstance(raw, dict):
        return None
    cleaned: dict = {}

    gender = str(raw.get("gender") or "")
    if gender in AUDIENCE_GENDERS:
        cleaned["gender"] = gender

    ages = [item for item in (raw.get("age") or []) if item in AUDIENCE_AGES]
    if ages:
        cleaned["age"] = ages

    behaviors = [
        item
        for item in (raw.get("awemeFanBehaviors") or raw.get("aweme_fan_behaviors") or [])
        if item in AUDIENCE_BEHAVIORS
    ]
    if behaviors:
        cleaned["aweme_fan_behaviors"] = behaviors
        days = str(raw.get("awemeFanBehaviorsDays") or raw.get("aweme_fan_behaviors_days") or "")
        if days in AUDIENCE_BEHAVIOR_DAYS:
            cleaned["aweme_fan_behaviors_days"] = days

    for key, api_key in (
        ("awemeFanCategories", "aweme_fan_categories"),
        ("aweme_fan_categories", "aweme_fan_categories"),
        ("awemeFanAccounts", "aweme_fan_accounts"),
        ("aweme_fan_accounts", "aweme_fan_accounts"),
        ("city", "city"),
    ):
        values = raw.get(key)
        if values:
            cleaned[api_key] = [int(item) for item in values if str(item).isdigit()]
            if not cleaned[api_key]:
                cleaned.pop(api_key)

    location_type = str(raw.get("locationType") or raw.get("location_type") or "")
    if location_type in AUDIENCE_LOCATION_TYPES:
        cleaned["location_type"] = location_type

    district = str(raw.get("district") or "")
    if district in AUDIENCE_DISTRICTS:
        cleaned["district"] = district

    if isinstance(raw.get("districtType"), bool):
        cleaned["district_type"] = raw["districtType"]
    elif isinstance(raw.get("district_type"), bool):
        cleaned["district_type"] = raw["district_type"]

    return cleaned or None


def validate_audience_fields(audience: dict | None) -> str:
    """人群定向的平台强校验，返回错误文案（空串=通过）。

    实测约束（control_task/create 的 audience）：
    - 达人定向必须「行为 + 行为天数 + 达人分类或账号」同时传，否则 40000；
    - 省市/区县定向必须同时给地域类型与具体城市/区县；
    - 排除地域仅支持「该地区内的所有用户」（location_type=ALL）。
    预览、建单、自动规则保存共用这一份校验，保证两处行为一致。
    """
    if not audience:
        return ""
    behaviors = audience.get("aweme_fan_behaviors") or []
    days = audience.get("aweme_fan_behaviors_days")
    has_author = audience.get("aweme_fan_accounts") or audience.get("aweme_fan_categories")
    if has_author and not behaviors:
        return "达人定向需同时选择达人行为"
    if has_author and not days:
        return "达人定向需同时选择行为天数（15/30/60天）"
    if behaviors and not has_author:
        return "达人行为定向需同时提供达人账号或达人分类"
    if days and not behaviors:
        return "达人行为天数需配合达人行为使用"
    district = audience.get("district")
    if district in ("CITY", "COUNTY"):
        if not audience.get("city"):
            return "选择省市/区县定向时需选择具体城市或区县"
        if not audience.get("location_type"):
            return "选择省市/区县定向时需选择地域类型"
    if audience.get("district_type") is True and audience.get("location_type") != "ALL":
        return "排除地域仅支持「该地区内的所有用户」"
    return ""


def _validate(
    db: Session, payload, allowed_material_ids: set[str] | None = None
) -> tuple[Advertiser, list[str], dict, str]:
    """校验并返回（账户, 去重素材ID, 归一化参数, 错误信息）。

    allowed_material_ids：调用方已按「当轮新鲜」口径拿到的可调控素材集合（自动追投用），
    传入后直接用它做业务域校验，不再读 5 分钟滞后的素材池，避免误杀刚 add 的素材。
    """
    account = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id == payload.advertiserId)
    ).first()
    if account is None:
        return None, [], {}, "账户不存在"
    if account.auth_status != "authorized":
        return account, [], {}, "该账户未授权，不能创建调控任务"

    control_type = (
        payload.controlType if payload.controlType in CONTROL_LABELS else "live_boost"
    )
    target_type = payload.targetType if payload.targetType in ("video", "live_screen") else "video"
    plan_id = (payload.planId or "").strip()
    plan_name = (payload.planName or "").strip()

    if control_type.startswith("product_") and not plan_id:
        return account, [], {}, "商品侧调控必须指定计划"
    if control_type == "live_boost" and not plan_id:
        return account, [], {}, "未取到直播主计划 ID，不能创建追投任务"
    if control_type == "product_search_first":
        return account, [], {}, "搜索抢首屏暂无千川开放平台创建接口，不能真实执行"
    # 接口层兜底：全店托管/来源未知的商品计划不允许创建任何商品调控任务
    if control_type.startswith("product_"):
        try:
            product_control_service.assert_controllable(db, payload.advertiserId, plan_id)
        except ValueError as exc:
            return account, [], {}, str(exc)
    # 商品素材追投等同直播的放量追投，不开放控成本/控ROI 目标
    mode = "scale" if control_type == "product_boost" else (
        payload.mode if payload.mode in MODE_LABELS else "scale"
    )
    # 「控成本追投」下的优化目标切换：综合营销ROI 走 roi2_goal + deep_external_action，
    # 直播间成交走 bid。两者共用同一个 create 接口，仅参数不同（已实测回读通过）。
    if (
        mode == "cost"
        and control_type == "live_boost"
        and getattr(payload, "costTarget", "bid") == "roi"
    ):
        mode = "roi"

    material_ids = list(dict.fromkeys(payload.materialIds))
    room_material_id = str(getattr(payload, "roomMaterialId", "") or "").strip()
    if room_material_id and not room_material_id.isdigit():
        return account, [], {}, "直播间画面素材 ID 非法，请重新获取计划画面信息"
    bad_ids = [item for item in material_ids if not str(item).isdigit()]
    if bad_ids:
        return account, [], {}, f"素材 ID 非法：{bad_ids[0]}，请选择具体视频素材"
    # 一键起量 / 搜索抢首屏 / 直播间画面都不按素材维度执行
    needs_material = control_type == "product_boost" or (
        control_type == "live_boost" and target_type == "video"
    )
    if needs_material:
        if not material_ids:
            return account, [], {}, "请至少选择 1 个素材"
        if len(material_ids) > MAX_MATERIALS:
            return account, [], {}, f"单次最多 {MAX_MATERIALS} 个素材，请分批追投"
    else:
        material_ids = []

    # 跨业务域拦截：素材必须仍在当前计划的 CUSTOM（自提）可调控素材里。
    # 不能只看素材 ID 是否存在——同一 ID 可能同时出现在直播与商品计划两侧。
    if needs_material:
        if control_type == "live_boost":
            if allowed_material_ids is not None:
                allowed, domain_error = {str(item) for item in allowed_material_ids}, ""
            else:
                allowed, domain_error = material_board_service.live_plan_material_ids(
                    db, payload.advertiserId
                )
            domain_label = "直播计划"
        else:
            allowed, domain_error = material_board_service.product_plan_material_ids(
                db, payload.advertiserId, plan_id
            )
            domain_label = "商品计划"
        if domain_error:
            return account, [], {}, f"无法校验素材所属业务域：{domain_error}"
        invalid = [item for item in material_ids if item not in allowed]
        if invalid:
            return account, [], {}, (
                f"素材 {invalid[0]} 不在当前{domain_label}的可调控素材中"
                "（智选商品/跨业务域素材不能追投），请重新选择"
            )

    budget = round(float(payload.budget or 0), 2)
    if budget <= 0:
        return account, [], {}, "请填写调控预算"
    if budget < MIN_BOOST_BUDGET:
        return account, [], {}, (
            f"调控预算不能低于 {MIN_BOOST_BUDGET} 元（当前 {budget:g} 元，平台允许 100 元起）"
        )
    if budget > MAX_BUDGET:
        return account, [], {}, f"单次调控预算不能超过 {MAX_BUDGET:,} 元"

    raw_duration = float(payload.duration or 0)
    duration = 0.0
    needs_duration = mode == "scale" and control_type in ("live_boost", "product_boost", "product_oneclick")
    # 控成本/控ROI 为长期投放，平台不接受 duration，直接不下发
    if mode == "scale" and (needs_duration or raw_duration > 0):
        if abs(raw_duration * 2 - round(raw_duration * 2)) > 1e-6:
            return account, [], {}, (
                f"调控时长需为 0.5 小时的整数倍（当前 {raw_duration:g} 小时）"
            )
        duration = round(raw_duration, 1)
        if duration < MIN_DURATION or duration > MAX_DURATION:
            return account, [], {}, (
                f"调控时长需在 {MIN_DURATION:g}~{MAX_DURATION:g} 小时之间（当前 {duration:g} 小时）"
            )

    target = None
    if mode == "cost":
        target = round(float(payload.targetValue or 0), 2)
        if target <= 0:
            return account, [], {}, "控成本追投请填写目标成交成本"
        if target < 0.01 or target > 10000:
            return account, [], {}, "目标成交成本需在 0.01 ~ 10000 元之间"
    elif mode == "roi":
        target = round(float(payload.targetValue or 0), 2)
        if target <= 0:
            return account, [], {}, "控ROI追投请填写目标净成交ROI"
        if target < 0.01 or target > 100:
            return account, [], {}, "目标净成交ROI需在 0.01 ~ 100 之间"

    # 一键起量：千川后台只填预算+时长，探索目标由接口默认（直播间成交），不再要求用户选择
    external_action = (payload.externalAction or "").strip()
    if control_type == "product_oneclick":
        external_action = "AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY"
    elif control_type == "live_boost" and mode in ("cost", "roi"):
        # 实测：控成本素材追投 external_action 必填，且 create 只接受直播间成交
        external_action = "AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY"
    else:
        # 放量追投传 EA/DEA 会被平台拒：40000 全域直播素材追投放量的场景不能传 EA 或 DEA
        external_action = ""

    # 直播控成本追投的人群定向：只透传官方支持字段，避免臆造
    audience = None
    if control_type == "live_boost" and mode in ("cost", "roi"):
        audience = clean_audience(payload.audience)
        if audience:
            error = validate_audience_fields(audience)
            if error:
                return account, [], {}, error

    smart_bid_type = ""
    if control_type == "live_boost":
        smart_bid_type = "SMART_BID_CUSTOM" if mode in ("cost", "roi") else "SMART_BID_CONSERVATIVE"

    return (
        account,
        material_ids,
        {
            "mode": mode,
            "controlType": control_type,
            "targetType": target_type,
            "planId": plan_id,
            "planName": plan_name,
            "budget": budget,
            "duration": duration,
            "target": target,
            "externalAction": external_action,
            "audience": audience,
            "smartBidType": smart_bid_type,
            "namePrefix": (getattr(payload, "namePrefix", "") or "").strip(),
            "taskName": (getattr(payload, "taskName", "") or "").strip()[:50],
            "roomMaterialId": room_material_id,
        },
        "",
    )


def _plan_context(db: Session, advertiser_id: str, plan_id: str, control_type: str) -> dict:
    """真实源下取计划状态/预算、在投任务数、账户余额，供硬校验使用。"""
    ctx = {
        "planStatus": "",
        "planBudget": None,
        "balance": None,
        "balanceState": "unknown",  # ok | unavailable | unknown
        "balanceError": "",
        "balanceSource": "",
        "activeTaskCount": None,
        # 只允许 ok / degraded / unavailable 三态：
        # ok=计数完整可信；degraded=只拿到部分计数（翻页/单场景不完整）；
        # unavailable=完全取不到。degraded 与 unavailable 一律不放行。
        "activeTaskCountState": "unavailable",
        "activeTaskCountError": "",
        "error": "",
    }
    if not _real_source() or not plan_id:
        if not _real_source():
            ctx["activeTaskCountError"] = "当前为 mock 数据源，未统计本账户（同一抖音号）在投任务数"
        else:
            ctx["activeTaskCountError"] = "未取到计划 ID，未统计本账户（同一抖音号）在投任务数"
        return ctx
    source = get_metrics_source(db)
    try:
        # 同抖音号（=本千川账户）下的计划集合：用于客户端逐计划汇总在投任务数
        control_plan_ids: list[str] | None = None
        if control_type == "live_boost":
            # 展示仍是单条代表计划；在投任务数要按该抖音号下全部直播计划汇总（D37），
            # 所以不在这里传计划集合，交给适配层分页取全量计划后再逐计划求和。
            result = source.fetch_delivery_status(advertiser_id)
            if result["status"] == SourceStatus.OK:
                data = result.get("data") or {}
                ctx["planStatus"] = data.get("status") or ""
                ctx["planBudget"] = data.get("budget")
            control_plan_ids = None
        else:
            result = source.fetch_product_plans(advertiser_id, refresh=True)
            plans = (result.get("data") or {}).get("plans") or []
            list_ok = result.get("status") in (SourceStatus.OK, SourceStatus.EMPTY)
            # 计划列表取数失败/翻页不完整时不能传空数组（会被当成「没有计划」而放行）：
            # 传 None 让适配层自行解析，解析失败按 unavailable 阻断。
            control_plan_ids = (
                [str(item.get("planId")) for item in plans if item.get("planId")]
                if list_ok
                else None
            )
            plan = next(
                (item for item in plans if str(item.get("planId")) == str(plan_id)), None
            )
            if plan:
                ctx["planStatus"] = plan.get("status") or ""
                ctx["planBudget"] = plan.get("budget")
            elif list_ok:
                # 只有列表取全才可以说「没找到」；取数不完整时不能下这个结论
                ctx["error"] = "今日商品计划列表中未找到该计划，可能已删除或未在投"
        goal = "LIVE_PROM_GOODS" if control_type == "live_boost" else "VIDEO_PROM_GOODS"
        # 上限按抖音号聚合，但 control_task/list 的 ad_id 必填（P0-5 前提已否证），
        # 平台没有账户维度任务列表，只能客户端遍历该抖音号下的计划集合逐条求和后累加。
        # 单计划预检（本条计划自身）仍保留在前面：计划状态/余额等校验不受影响。
        if not hasattr(source, "count_active_control_tasks"):
            ctx["activeTaskCountState"] = "unavailable"
            ctx["activeTaskCountError"] = "当前数据源不支持按抖音号统计在投任务数"
        else:
            try:
                count, partial, count_message = source.count_active_control_tasks(
                    advertiser_id, goal, plan_ids=control_plan_ids
                )
            except Exception as exc:  # noqa: BLE001 - 取数异常同样不能当成 0 个放行
                count, partial, count_message = None, True, f"取数异常：{exc}"
            if partial or count is None:
                # 取数失败 / 翻页不完整都不能当成「0 个」放行。
                # 有计数但明确不完整 → degraded；完全没有计数 → unavailable。
                ctx["activeTaskCountState"] = "degraded" if count is not None else "unavailable"
                ctx["activeTaskCount"] = None if count is None else int(count)
                ctx["activeTaskCountError"] = count_message or "本账户（同一抖音号）在投任务数取数失败"
            else:
                ctx["activeTaskCount"] = int(count)
                ctx["activeTaskCountState"] = "ok"
        balance = source.fetch_balance(advertiser_id)
        if balance["status"] == SourceStatus.OK:
            ctx["balance"] = (balance.get("data") or {}).get("balance")
            ctx["balanceState"] = "ok"
            ctx["balanceSource"] = str((balance.get("data") or {}).get("source") or "")
        else:
            # 取数失败 ≠ 没钱：记下原因，交给上层按 BALANCE_UNAVAILABLE 提示，不阻断
            ctx["balanceState"] = "unavailable"
            ctx["balanceError"] = str(balance.get("message") or "余额取数失败")
    except Exception as exc:  # 探测失败不阻断预览，转为提示
        ctx["error"] = f"计划状态探测失败：{exc}"
    return ctx


def _build_call(normalized: dict, advertiser_id: str, material_ids: list[str]) -> dict:
    """按官方 create 接口拼装一次真实请求。"""
    control_type = normalized["controlType"]
    scene = SCENE_BY_CONTROL[control_type]
    params: dict = {
        "advertiser_id": int(advertiser_id),
        "ad_id": int(normalized["planId"]),
        "scene": scene,
    }
    base_name = normalized["planName"] or "全域计划"
    # 千川要求调控任务名账户内唯一（同名报 40000「计划名称不能重复」）。
    # 无论用户任务名、自动追投前缀还是计划名，统一追加高熵唯一后缀。
    label = CONTROL_LABELS[control_type].split("·")[-1].strip()
    prefix = (normalized.get("namePrefix") or "").strip()
    if normalized.get("taskName"):
        # 快速激活素材：用户可见的任务名 + 唯一后缀（同名重试也不会撞）
        params["name"] = build_task_name(normalized["taskName"])
    elif prefix:
        # 自动追投等场景：固定前缀 + 唯一后缀，不再拼计划名
        params["name"] = build_task_name(prefix.rstrip("-"))
    else:
        params["name"] = build_task_name(f"{base_name}-{label}")
    if scene == "MATERIAL_ADD_BUDGET" and material_ids:
        params["material_ids"] = [int(item) for item in material_ids]
    # 直播间画面追投：官方用 material_type=LIVE_ROOM + room_material_id，而非 material_ids
    if control_type == "live_boost" and normalized["targetType"] == "live_screen":
        params["material_type"] = "LIVE_ROOM"
        if normalized.get("roomMaterialId"):
            params["room_material_id"] = int(normalized["roomMaterialId"])
    params["budget"] = normalized["budget"]
    if normalized["duration"]:
        params["duration"] = normalized["duration"]
    if normalized["smartBidType"]:
        params["smart_bid_type"] = normalized["smartBidType"]
    if normalized["externalAction"]:
        params["external_action"] = normalized["externalAction"]
    if normalized["mode"] == "roi" and normalized["target"]:
        # 净成交 ROI 目标必须同时带 deep_external_action，否则平台按成交出价口径处理
        params["roi2_goal"] = normalized["target"]
        params["deep_external_action"] = "AD_CONVERT_TYPE_LIVE_PURE_PAY_ROI"
    elif normalized["mode"] == "cost" and normalized["target"]:
        params["bid"] = normalized["target"]
    if normalized["audience"]:
        params["audience"] = normalized["audience"]
    return {
        "callType": "create",
        "api": CONTROL_API_PATHS[control_type],
        "advertiserId": advertiser_id,
        "planId": normalized["planId"],
        "planName": normalized["planName"],
        "scene": scene,
        "materialIds": [str(item) for item in material_ids],
        "materialCount": len(material_ids),
        "params": params,
    }


def build_preview(
    db: Session,
    payload,
    light: bool = False,
    allowed_material_ids: set[str] | None = None,
) -> dict:
    """light=True 用于执行提交：跳过素材榜/素材元数据的逐计划翻页（限流时单次可等 30 秒），
    只做账户、计划、素材池等本地校验，保证点「提交」能尽快返回。

    allowed_material_ids：自动追投传入当轮新鲜的可调控集合，校验不再读滞后的素材池。
    """
    account, material_ids, normalized, error = _validate(
        db, payload, allowed_material_ids=allowed_material_ids
    )
    if error:
        raise batch_service.BatchError(error, 404 if account is None else 400)

    control_type = normalized["controlType"]
    is_live_screen = normalized["targetType"] == "live_screen"
    needs_material = control_type == "product_boost" or (
        control_type == "live_boost" and not is_live_screen
    )
    base_response = {
        "advertiserId": payload.advertiserId,
        "advertiserName": account.name,
        "mode": normalized["mode"],
        "modeLabel": MODE_LABELS[normalized["mode"]],
        "controlType": control_type,
        "controlTypeLabel": CONTROL_LABELS[control_type],
        "targetType": normalized["targetType"],
        "planId": normalized["planId"],
        "planName": normalized["planName"],
        "budget": normalized["budget"],
        "duration": normalized["duration"],
        "targetValue": normalized["target"],
        "limits": {
            "maxMaterials": MAX_MATERIALS,
            "minDuration": MIN_DURATION,
            "maxDuration": MAX_DURATION,
            "durationStep": 0.5,
            "maxBudget": MAX_BUDGET,
            # 手册：追投预算独立于主计划，不占用主计划日预算
            "budgetIndependent": True,
            "videoOnly": control_type in ("live_boost", "product_boost"),
        },
        "executor": settings.executor,
        "executorNotice": (
            "当前为模拟执行器，确认后只写审计与批次记录，不会调用千川写接口"
            if not settings.boost_real_execute
            else "真实执行已开启：确认后将调用千川 control_task/create 并产生实际消耗"
        ),
    }

    real_execute = settings.boost_real_execute
    ctx = _plan_context(db, payload.advertiserId, normalized["planId"], control_type)
    blockers: list[str] = []
    blocker_codes: list[str] = []
    warnings: list[str] = []

    def _block(message: str, code: str) -> None:
        blockers.append(message)
        blocker_codes.append(code)

    if not real_execute:
        warnings.append("真实执行开关关闭：本次只写审计与批次记录，不调用千川写接口")
    if not _real_source():
        warnings.append("当前为 mock 数据源，无法校验真实计划状态、在投任务数与余额")
    else:
        if ctx["error"]:
            warnings.append(ctx["error"])
        if ctx["planStatus"] and ctx["planStatus"] != "DELIVERY_OK":
            _block(f"计划当前状态 {ctx['planStatus']}，仅在投放中可创建调控任务", "PLAN_NOT_DELIVERING")
        if (
            control_type == "live_boost"
            and normalized["mode"] == "scale"
            and ctx["planStatus"] == "LIVE_ROOM_OFF"
        ):
            _block("直播间未开播，不能创建放量追投", "LIVE_ROOM_OFF")
        if ctx["planBudget"] is not None and normalized["budget"] >= float(ctx["planBudget"]):
            _block(
                f"调控预算 {normalized['budget']:g} 元需低于计划日预算 {float(ctx['planBudget']):g} 元",
                "BUDGET_EXCEEDS_PLAN",
            )
        if ctx["activeTaskCountState"] == "unavailable":
            # 取数失败/不完整不能当成「0 个」放行：宁可拦一次让用户重试
            _block(
                f"无法确认本账户（同一抖音号）在投任务数，请稍后重试（{ctx['activeTaskCountError']}）",
                ACTIVE_TASK_STATE_BLOCKERS["unavailable"],
            )
        elif ctx["activeTaskCountState"] == "degraded":
            # 翻页/部分计划取数不完整：那一刻的计数只会偏小，可能其实已达阈值，
            # 实测结论出来前不做「部分计数够用」的推断，一律阻断。
            _block(
                f"本账户（同一抖音号）在投任务数取数不完整，无法确认是否已达本地保守阈值 "
                f"{ACTIVE_TASK_LIMIT} 个，请稍后重试（{ctx['activeTaskCountError']}）",
                ACTIVE_TASK_STATE_BLOCKERS["degraded"],
            )
        elif ctx["activeTaskCount"] is not None:
            if ctx["activeTaskCount"] >= ACTIVE_TASK_LIMIT:
                # 40 个是本地保守阈值：平台是否按「同一抖音号 40 个」限制尚未实测（C-8），
                # 文案只陈述本地口径，不写成平台结论。
                _block(
                    f"本账户（同一抖音号）在投调控任务 {ctx['activeTaskCount']} 个，"
                    f"已达本地保守阈值 {ACTIVE_TASK_LIMIT} 个（含其它计划；"
                    f"平台是否按同一抖音号限制 40 个尚未实测，先按此阈值拦截）",
                    "ACTIVE_TASK_LIMIT",
                )
            elif ctx["activeTaskCount"] >= ACTIVE_TASK_LIMIT - 4:
                warnings.append(
                    f"本账户（同一抖音号）在投调控任务已有 {ctx['activeTaskCount']} 个，"
                    f"接近本地保守阈值 {ACTIVE_TASK_LIMIT} 个（平台语义待实测）"
                )
        if ctx["balance"] is not None:
            if ctx["balance"] < normalized["budget"]:
                _block(
                    f"账户可用余额 {ctx['balance']:.2f} 元，低于本次调控预算",
                    "BALANCE_INSUFFICIENT",
                )
            elif ctx["balance"] < normalized["budget"] * 3:
                warnings.append(
                    f"账户可用余额仅 {ctx['balance']:.2f} 元，低于本次预算的 3 倍"
                )
        elif ctx["balanceState"] == "unavailable":
            # 余额取数失败不能当成「没钱」：不阻断，只提示，由流水记 BALANCE_UNAVAILABLE
            warnings.append(
                f"账户余额取数失败（{ctx['balanceError']}），本次跳过余额校验 [BALANCE_UNAVAILABLE]"
            )
    if control_type == "live_boost" and is_live_screen:
        # 实测已确认：material_type=LIVE_ROOM + room_material_id 建单可成功，也能立即暂停
        if not normalized.get("roomMaterialId"):
            _block("未取到直播间画面素材 ID，请刷新计划信息后重试", "ROOM_MATERIAL_MISSING")

    execution = {
        "realExecute": real_execute,
        "executionMode": "real" if real_execute else "mock",
        "blockers": blockers,
        "blockerCodes": blocker_codes,
        "warnings": warnings,
        "apiPath": CONTROL_API_PATHS.get(control_type, ""),
        "planStatus": ctx["planStatus"],
        "planBudget": ctx["planBudget"],
        "balance": ctx["balance"],
        "balanceState": ctx["balanceState"],
        "balanceError": ctx["balanceError"],
        "balanceSource": ctx["balanceSource"],
        "activeTaskCount": ctx["activeTaskCount"],
        "activeTaskCountState": ctx["activeTaskCountState"],
        # 取数失败/不完整的原始原因，供前端在 state != ok 时展示
        "activeTaskCountError": ctx["activeTaskCountError"],
        "activeTaskLimit": ACTIVE_TASK_LIMIT,
    }

    # 直播间画面 / 一键起量 / 搜索抢首屏不按素材维度执行，直接生成 1 条计划级条目
    if not needs_material:
        is_product_control = control_type.startswith("product_")
        label = "直播间画面" if is_live_screen else (normalized["planName"] or "计划级调控")
        reason = ""
        if control_type in ("product_oneclick", "product_search_first"):
            reason = "该调控参数项尚未在官方文档中明确，按后台截图可见字段建模，待真实后台确认"
        return {
            **base_response,
            **execution,
            "calls": [_build_call(normalized, payload.advertiserId, [])],
            "metricDate": date.today().isoformat(),
            "metricWindow": "计划级调控，不按素材统计",
            "materialCount": 1,
            "validCount": 1,
            "blockedCount": 0,
            "items": [
                {
                    "creativeId": normalized["planId"] if is_product_control else "live_screen",
                    "name": label,
                    "materialType": "plan" if is_product_control else "live_screen",
                    "promotionScope": "product" if is_product_control else "live",
                    "tags": "",
                    "cost": None,
                    "revenue": None,
                    "roi": None,
                    "status": "valid",
                    "reason": reason,
                }
            ],
        }

    creatives = db.scalars(
        select(Creative).where(
            Creative.advertiser_id == payload.advertiserId,
            Creative.creative_id.in_(material_ids),
        )
    ).all()
    creative_map = {item.creative_id: item for item in creatives}

    # 真实源：素材来自「素材实时榜」，本地 Creative 表没有这些 id，
    # 用当前小时素材榜 + 素材元数据做存在性/状态校验与展示取数。
    real_source = settings.data_source.lower() == "qianchuan"
    board_rows: dict[str, dict] = {}
    board_meta: dict[str, dict] = {}
    board_error = ""
    missing_ids = [item for item in material_ids if item not in creative_map]
    if real_source and missing_ids and not light:
        board = material_board_service.get_material_rank(
            db, payload.advertiserId, sort="cost", limit=200
        )
        board_error = board.get("error") or ""
        board_rows = {row["materialId"]: row for row in board.get("rows") or []}
        meta = material_board_service.get_material_meta(db, payload.advertiserId, missing_ids)
        board_meta = meta.get("items") or {}

    # 按最新可取数日取素材消耗/成交，用于展示筛选依据
    latest = db.scalar(
        select(func.max(MetricPoint.stat_date)).where(
            MetricPoint.advertiser_id == payload.advertiserId,
            MetricPoint.dimension_type == "creative",
            MetricPoint.granularity == "day",
        )
    )
    metrics: dict[str, dict] = {}
    if latest:
        rows = db.execute(
            select(
                MetricPoint.dimension_id,
                func.sum(MetricPoint.cost),
                func.sum(MetricPoint.revenue),
                func.sum(MetricPoint.settle_amount),
            )
            .where(
                MetricPoint.advertiser_id == payload.advertiserId,
                MetricPoint.dimension_type == "creative",
                MetricPoint.granularity == "day",
                MetricPoint.stat_date == latest,
            )
            .group_by(MetricPoint.dimension_id)
        ).all()
        for row in rows:
            cost = float(row[1] or 0)
            settle = float(row[3]) if row[3] is not None else None
            metrics[row[0]] = {
                "cost": cost,
                "revenue": float(row[2]) if row[2] is not None else None,
                "roi": settle / cost if settle is not None and cost > 0 else None,
            }

    items = []
    # 素材池校验：不在全域计划素材清单里的素材 = 未加入投放，全域会测但不可调控，
    # 在预览阶段就阻断，不等调接口才失败。
    pool_flags = material_pool_service.flags(db, payload.advertiserId) if material_ids else {}
    for creative_id in material_ids:
        creative = creative_map.get(creative_id)
        metric = metrics.get(creative_id, {})
        if creative is None and real_source:
            board_row = board_rows.get(creative_id) or {}
            meta_item = board_meta.get(creative_id) or {}
            pool_info = pool_flags.get(creative_id) or {}
            if light:
                # 执行路径不拉素材榜/元数据：以本地素材池状态为准，池子没采到不阻断，
                # 真正能不能建单交给千川写接口判定（写接口失败会在批次明细原样回传）。
                status_label = str(pool_info.get("materialStatus") or "")
                in_plan = True
            else:
                status_label = str(meta_item.get("materialStatus") or "")
                # get_material_meta 会为每个请求的 id 回一条（可能只有 adjustment），必须用状态判断是否存在
                in_plan = bool(status_label)
            item_status, reason = "valid", ""
            if pool_info and not pool_info.get("inPlan"):
                item_status = "blocked"
                reason = (
                    "该素材尚未加入全域投放，不可调控；请先在千川「我的视频」里"
                    "手动加入全域投放后再追投（未加入期间全域仍会自动测并消耗）"
                )
            elif not light and not board_row and not in_plan:
                item_status = "blocked"
                reason = "不在当前小时素材榜，也未在今日计划素材列表中找到该素材"
            elif status_label in ("DELETED", "EXCLUDE", "DELIVERY_NOT"):
                item_status = "blocked"
                reason = f"官方素材状态：{meta_item.get('materialStatusLabel') or status_label}"
            items.append(
                {
                    "creativeId": creative_id,
                    "name": board_row.get("name") or meta_item.get("title") or "(未命名素材)",
                    "materialType": "video",
                    "promotionScope": "live",
                    "tags": "",
                    # 实时榜指标为当前小时桶，未结算
                    "cost": board_row.get("cost"),
                    "revenue": board_row.get("gmv"),
                    "roi": board_row.get("roi"),
                    "status": item_status,
                    "reason": reason,
                }
            )
            continue
        if creative is None:
            items.append(
                {
                    "creativeId": creative_id,
                    "name": "(素材不存在)",
                    "materialType": "",
                    "promotionScope": "",
                    "tags": "",
                    "cost": metric.get("cost"),
                    "revenue": metric.get("revenue"),
                    "roi": metric.get("roi"),
                    "status": "blocked",
                    "reason": "素材不存在或不属于该账户",
                }
            )
            continue
        status, reason = "valid", ""
        if creative.material_type != "video":
            status, reason = "blocked", "素材追投仅支持视频素材"
        items.append(
            {
                "creativeId": creative.creative_id,
                "name": creative.name,
                "materialType": creative.material_type,
                "promotionScope": creative.promotion_scope,
                "tags": creative.tags or "",
                "cost": metric.get("cost"),
                "revenue": metric.get("revenue"),
                "roi": metric.get("roi"),
                "status": status,
                "reason": reason,
            }
        )

    valid_count = sum(1 for item in items if item["status"] == "valid")
    valid_ids = [item["creativeId"] for item in items if item["status"] == "valid"]
    return {
        **base_response,
        **execution,
        "calls": (
            [_build_call(normalized, payload.advertiserId, valid_ids)] if valid_ids else []
        ),
        "metricDate": (
            date.today().isoformat()
            if real_source
            else (latest.isoformat() if latest else None)
        ),
        "metricWindow": "当前小时（未结算）" if real_source else "按日（已结算）",
        "materialCount": len(material_ids),
        "validCount": valid_count,
        "blockedCount": len(material_ids) - valid_count,
        "items": items,
    }


# 同一 requestId 的并发提交串行化：第二个请求等第一个写完批次后直接复用，不重复调平台
_REQUEST_LOCKS: dict[str, threading.Lock] = {}
_REQUEST_LOCKS_GUARD = threading.Lock()


def _request_lock(request_id: str) -> threading.Lock:
    with _REQUEST_LOCKS_GUARD:
        lock = _REQUEST_LOCKS.get(request_id)
        if lock is None:
            lock = threading.Lock()
            _REQUEST_LOCKS[request_id] = lock
        return lock


def find_job_by_request(db: Session, request_id: str) -> BatchJob | None:
    """按前端幂等键回查批次：存在即代表这次提交已被受理。"""
    request_id = (request_id or "").strip()
    if not request_id:
        return None
    return db.scalars(
        select(BatchJob)
        .where(BatchJob.request_id == request_id)
        .order_by(BatchJob.id)
    ).first()


def create_job(
    db: Session,
    user: User,
    payload,
    auto_rollback: bool,
    ip: str = "",
) -> tuple[BatchJob, bool]:
    """创建追投批次，返回 (批次, 是否新建)。

    幂等：同一 requestId 重复提交（前端超时后重试 / 用户连点）只建一批，
    第二次直接回原有批次，且不会再排一次后台执行，避免千川侧建出第二条任务。
    """
    request_id = (getattr(payload, "requestId", "") or "").strip()[:64]
    if request_id:
        existing = find_job_by_request(db, request_id)
        if existing:
            return existing, False

    lock = _request_lock(request_id) if request_id else None
    if lock:
        lock.acquire()
    try:
        if request_id:
            # 等锁期间前一次提交可能已提交事务，先结束当前只读事务再回查，避免读到旧快照
            db.rollback()
            existing = find_job_by_request(db, request_id)
            if existing:
                return existing, False

        # 执行路径只做本地校验：素材榜/元数据的逐计划翻页在限流时会让提交卡住数分钟
        preview = build_preview(db, payload, light=True)
        if preview["blockers"]:
            raise batch_service.BatchError(
                "硬校验未通过：" + "；".join(preview["blockers"]), 400
            )
        calls = preview.get("calls") or []
        if not calls:
            raise batch_service.BatchError("没有可执行的调控请求，请查看预览中的阻断原因")
        if settings.boost_real_execute and not getattr(payload, "confirmed", False):
            raise batch_service.BatchError("真实执行必须二次确认：请勾选确认后再提交", 400)

        value_label = f"{preview['controlTypeLabel']}|{preview['modeLabel']}|{preview['budget']:.2f}"
        if preview["duration"]:
            value_label += f"|{preview['duration']:g}h"
        if preview["targetValue"] is not None:
            value_label += f"|目标{preview['targetValue']:g}"

        job = BatchJob(
            job_no=batch_service._job_no(),
            request_id=request_id,
            operator_id=user.id,
            operator_name=user.name,
            advertiser_id=payload.advertiserId,
            action_type="boost",
            action_value=value_label[:64],
            status="pending",
            total=len(calls),
            auto_rollback=auto_rollback,
        )
        db.add(job)
        db.flush()
        for call in calls:
            summary = f"{call['scene']}|{preview['modeLabel']}|{preview['budget']:.2f}"
            if preview["duration"]:
                summary += f"|{preview['duration']:g}h"
            db.add(
                BatchJobItem(
                    job_id=job.id,
                    plan_pk=0,
                    plan_id=call["planId"],
                    plan_name=call["planName"] or call["planId"],
                    field="boost",
                    old_value="",
                    new_value=summary[:64],
                    status="pending",
                    message=f"{call['materialCount']} 个素材",
                    api_path=call["api"],
                    params_json=json.dumps(call["params"], ensure_ascii=False),
                )
            )
        job.skipped_count = 0
        batch_service.reserve_quota(db, payload.advertiserId, len(calls))
        db.commit()

        write_audit(
            db,
            user,
            action="batch.boost",
            resource_type="batch_job",
            resource_id=job.job_no,
            detail={
                "advertiserId": payload.advertiserId,
                "controlType": preview["controlType"],
                "targetType": preview["targetType"],
                "planId": preview["planId"],
                "mode": preview["mode"],
                "budget": preview["budget"],
                "duration": preview["duration"],
                "targetValue": preview["targetValue"],
                "materialIds": [item["creativeId"] for item in preview["items"]],
                "calls": calls,
                "realExecute": preview["realExecute"],
                "validCount": preview["validCount"],
                "blockedCount": preview["blockedCount"],
                "autoRollback": auto_rollback,
                "requestId": request_id,
            },
            ip=ip,
        )
        return job, True
    finally:
        if lock:
            lock.release()
