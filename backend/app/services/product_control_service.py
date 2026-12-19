"""商品计划的只读视图、计划编辑与调控判定。

数据口径：
- 计划本体（名称/预算/ROI目标/状态）来自 uni_promotion/list，60s 读缓存；
  全店托管不在 list 返回里，按 ad_id 走 uni_promotion/ad/detail 补名称/预算/ROI/状态，
  素材数走 uni_promotion/ad/material/get 的 page_info.total_number（VIDEO）。
- 计划级 1h 指标与「商品自选 / 全店托管」来源来自本地 fact_plan_product_daily。
- 商品自选的素材数来自本地 bridge_plan_material。

写操作分两类：
- 调控任务（一键起量 / 素材追投）前调用 assert_controllable，只有「商品自选」放行；
- 计划本体编辑（预算 / ROI目标 / 开关）对商品自选与全店托管都放行，
  删除仍只对商品自选开放（平台 DELETE 仅支持推商品计划）。
"""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import AdPlan
from app.models.catalog import BridgePlanMaterial, FactPlanProductDaily

SELF_SOURCES = {"ad_product_get", "bridge_plan_material"}
FULL_SHOP_SOURCE = "promshop_product_get"
SOURCE_LABELS = {
    "ad_product_get": "商品自选计划",
    "promshop_product_get": "全店托管计划",
    "bridge_plan_material": "商品自选计划",
}


def plan_source(db: Session, advertiser_id: str, plan_id: str) -> str:
    """取计划来源：优先事实表，其次关系表（有关系表说明是商品自选计划）。"""
    source = db.scalars(
        select(FactPlanProductDaily.source)
        .where(
            FactPlanProductDaily.advertiser_id == str(advertiser_id),
            FactPlanProductDaily.plan_id == str(plan_id),
        )
        .order_by(FactPlanProductDaily.stat_date.desc())
        .limit(1)
    ).first()
    if source:
        return str(source)
    has_binding = db.scalars(
        select(BridgePlanMaterial.id)
        .where(
            BridgePlanMaterial.advertiser_id == str(advertiser_id),
            BridgePlanMaterial.plan_id == str(plan_id),
            BridgePlanMaterial.plan_type == "product",
        )
        .limit(1)
    ).first()
    return "bridge_plan_material" if has_binding else ""


def assert_controllable(db: Session, advertiser_id: str, plan_id: str) -> None:
    """商品计划可调控校验（一键起量/素材追投）；不满足时抛 ValueError。"""
    source = plan_source(db, advertiser_id, plan_id)
    if source == FULL_SHOP_SOURCE:
        raise ValueError("全店托管计划仅支持只读查看，不提供调控入口")
    if source not in SELF_SOURCES:
        raise ValueError("无法确认该计划属于商品自选，暂不允许调控")
    return None


def assert_product_plan(db: Session, advertiser_id: str, plan_id: str) -> str:
    """计划本体可写校验（删除/开关/预算/ROI）。

    千川 status/update 文档：opt_status=DELETE「当且仅当 ad_ids 为推商品计划时支持」，
    商品全域下的「商品自选」和「全店托管」都属于推商品计划，千川后台也提供删除与
    开启/关闭开关，因此这里对两类计划都放行；来源无法确认的计划才拒绝。
    """
    source = plan_source(db, advertiser_id, plan_id)
    if source in SELF_SOURCES or source == FULL_SHOP_SOURCE:
        return source
    raise ValueError("无法确认该计划属于商品计划，暂不允许操作")


def ensure_plan_cache(
    db: Session, advertiser_id: str, plan_id: str, live_plan: dict | None, source: str
) -> None:
    """把平台实时商品计划补进本地 ad_plans 缓存，供批量预览/执行使用。

    只补缺失行，不覆盖已有行，避免刷新时改动 updated_at 触发计划冷却。
    """
    if source not in SELF_SOURCES and source != FULL_SHOP_SOURCE and not live_plan:
        return
    existing = db.scalars(
        select(AdPlan).where(
            AdPlan.advertiser_id == str(advertiser_id),
            AdPlan.plan_id == str(plan_id),
        )
    ).first()
    if existing is not None:
        return
    live = live_plan or {}
    name = str(live.get("name") or "").strip() or f"商品计划 {plan_id}"
    db.add(
        AdPlan(
            advertiser_id=str(advertiser_id),
            plan_id=str(plan_id),
            name=name,
            status="enable" if live.get("inDelivery") else "disable",
            bid=0,
            budget=float(live.get("budget") or 0),
            roi_goal=live.get("roiGoal"),
            promotion_scope="product",
            # 缓存补行不是真实修改，跳过计划冷却，避免刚打开就提示冷却中
            updated_at=utcnow()
            - timedelta(seconds=int(settings.plan_cooldown_seconds or 0) + 1),
        )
    )
    db.flush()


def _fact_rows(
    db: Session, advertiser_id: str, start_date: date, end_date: date
) -> dict[str, dict]:
    rows = db.execute(
        select(
            FactPlanProductDaily.plan_id,
            func.max(FactPlanProductDaily.plan_name),
            func.max(FactPlanProductDaily.source),
            func.sum(FactPlanProductDaily.cost),
            func.sum(FactPlanProductDaily.settle_amount),
            func.sum(FactPlanProductDaily.settle_order_count),
            func.sum(FactPlanProductDaily.gmv),
            func.sum(FactPlanProductDaily.order_count),
            func.sum(FactPlanProductDaily.refund_amount),
            func.count(func.distinct(FactPlanProductDaily.product_id)),
        )
        .where(
            FactPlanProductDaily.advertiser_id == str(advertiser_id),
            FactPlanProductDaily.stat_date >= start_date,
            FactPlanProductDaily.stat_date <= end_date,
        )
        .group_by(FactPlanProductDaily.plan_id)
    ).all()

    result: dict[str, dict] = {}
    for plan_id, plan_name, source, cost, settle, settle_orders, gmv, orders, refund, product_count in rows:
        cost = float(cost or 0)
        settle = float(settle or 0)
        gmv_val = float(gmv or 0)
        result[str(plan_id)] = {
            "planName": str(plan_name or ""),
            "source": str(source or ""),
            "productCount": int(product_count or 0),
            "metrics": {
                "cost": round(cost, 2),
                "settleAmount": round(settle, 2),
                "settleOrderCount": int(settle_orders or 0),
                "gmv": round(gmv_val, 2),
                "orderCount": int(orders or 0),
                "roi": round(settle / cost, 4) if cost else None,
                "refundRate": round(float(refund or 0) / gmv_val, 4) if gmv_val else None,
            },
        }
    return result


def _material_counts(db: Session, advertiser_id: str) -> dict[str, int]:
    rows = db.execute(
        select(
            BridgePlanMaterial.plan_id,
            func.count(func.distinct(BridgePlanMaterial.material_id)),
        )
        .where(
            BridgePlanMaterial.advertiser_id == str(advertiser_id),
            BridgePlanMaterial.plan_type == "product",
        )
        .group_by(BridgePlanMaterial.plan_id)
    ).all()
    return {str(plan_id): int(count or 0) for plan_id, count in rows}


def _plan_materials(db: Session, advertiser_id: str) -> dict[str, list[dict]]:
    """计划下已挂车视频，供第③批弹窗先选；第④批再换计划域候选接口。"""
    rows = db.execute(
        select(
            BridgePlanMaterial.plan_id,
            BridgePlanMaterial.material_id,
            BridgePlanMaterial.material_name,
            BridgePlanMaterial.stats_cost,
        )
        .where(
            BridgePlanMaterial.advertiser_id == str(advertiser_id),
            BridgePlanMaterial.plan_type == "product",
        )
        .order_by(BridgePlanMaterial.stats_cost.desc())
    ).all()
    result: dict[str, list[dict]] = {}
    for plan_id, material_id, material_name, _cost in rows:
        items = result.setdefault(str(plan_id), [])
        if len(items) >= 200:
            continue
        items.append(
            {
                "materialId": str(material_id),
                "title": str(material_name or ""),
                "coverUrl": "",
            }
        )
    return result


def _plan_type(source: str) -> tuple[str, str, bool, str]:
    """返回 planType / 展示标签 / 是否可调控 / 不可调控原因。"""
    if source == FULL_SHOP_SOURCE:
        return (
            "full",
            "全店托管",
            False,
            "全店托管计划不提供一键起量 / 素材追投（预算 / ROI / 开关可在编辑中修改）",
        )
    if source in SELF_SOURCES:
        return "self", "商品自选", True, ""
    return "unknown", "来源未知", False, "无法确认该计划属于商品自选，暂不可调控"


def build_plan_view(
    db: Session,
    advertiser_id: str,
    start_date: date,
    end_date: date,
    refresh: bool = False,
    keyword: str = "",
    having_cost: str = "",
    status: str = "",
) -> dict:
    facts = _fact_rows(db, advertiser_id, start_date, end_date)
    material_counts = _material_counts(db, advertiser_id)
    plan_materials = _plan_materials(db, advertiser_id)

    live_plans: list[dict] = []
    plan_list_error = ""
    source = None
    try:
        source = get_metrics_source(db)
        result = source.fetch_product_plans(
            advertiser_id, stat_date=end_date, refresh=refresh
        )
        if result.get("status") == SourceStatus.OK:
            live_plans = (result.get("data") or {}).get("plans") or []
        else:
            plan_list_error = str(result.get("message") or "计划列表取数失败")
    except Exception as exc:  # noqa: BLE001 - 计划列表失败时仍返回本地事实
        plan_list_error = f"计划列表取数失败：{exc}"

    plans: list[dict] = []
    seen: set[str] = set()
    for item in live_plans:
        plan_id = str(item.get("planId") or "")
        if not plan_id or plan_id in seen:
            continue
        seen.add(plan_id)
        fact = facts.get(plan_id) or {}
        plan_type, type_label, controllable, blocked_reason = _plan_type(
            fact.get("source") or ""
        )
        plans.append(
            {
                "planId": plan_id,
                "name": item.get("name") or fact.get("planName") or "",
                "budget": item.get("budget"),
                "roiGoal": item.get("roiGoal"),
                "status": item.get("status") or "",
                "statusLabel": item.get("statusLabel") or "—",
                "statusType": item.get("statusType") or "info",
                "inDelivery": bool(item.get("inDelivery")),
                "optStatus": item.get("optStatus") or "",
                "productCount": fact.get("productCount") or item.get("productCount") or 0,
                "productNames": item.get("productNames") or [],
                "materialCount": material_counts.get(plan_id, 0),
                "materials": plan_materials.get(plan_id, []),
                "source": fact.get("source") or "",
                "sourceLabel": SOURCE_LABELS.get(
                    fact.get("source") or "", "来源未标注"
                ),
                "planType": plan_type,
                "planTypeLabel": type_label,
                "controllable": controllable,
                "editable": True,
                # 商品自选与全店托管都属于推商品计划，删除接口对两者开放
                "deletable": plan_type in ("self", "full"),
                "blockedReason": blocked_reason,
                "metrics": fact.get("metrics"),
                # 接口未返回的字段显式给 None，前端展示未知，不猜
                "freeShipping": None,
                "douyinAccount": "",
                "optimizationPeriod": None,
                "marketingServices": {
                    "oneClick": controllable,
                    "materialBoost": controllable,
                    "searchFirst": None,
                },
            }
        )

    for plan_id, fact in facts.items():
        if plan_id in seen:
            continue
        seen.add(plan_id)
        plan_type, type_label, controllable, blocked_reason = _plan_type(
            fact.get("source") or ""
        )
        # 全店托管计划不在 uni_promotion/list 里：名称/预算/ROI目标/状态/素材数
        # 只能按 ad_id 查详情与素材总数补齐，否则这几列恒为「未知 / 0」。
        detail: dict = {}
        if source is not None and hasattr(source, "fetch_plan_detail"):
            detail_result = source.fetch_plan_detail(
                advertiser_id, plan_id, refresh=refresh
            )
            if detail_result.get("status") == SourceStatus.OK:
                detail = detail_result.get("data") or {}
        status_code = str(detail.get("status") or "")
        from app.datasource.qianchuan import PRODUCT_PLAN_STATUS

        status_label, status_type = PRODUCT_PLAN_STATUS.get(
            status_code, ("未知", "info")
        )
        material_count = material_counts.get(plan_id, 0)
        if not material_count and detail and source is not None and hasattr(
            source, "fetch_plan_material_total"
        ):
            material_result = source.fetch_plan_material_total(
                advertiser_id, plan_id, refresh=refresh
            )
            if material_result.get("status") == SourceStatus.OK:
                material_count = int((material_result.get("data") or {}).get("total") or 0)
        plans.append(
            {
                "planId": plan_id,
                "name": detail.get("name")
                or fact.get("planName")
                or ("全店托管计划" if plan_type == "full" else ""),
                "budget": detail.get("budget"),
                "roiGoal": detail.get("roiGoal"),
                "status": status_code,
                "statusLabel": status_label,
                "statusType": status_type,
                "inDelivery": status_code == "DELIVERY_OK",
                "optStatus": detail.get("optStatus") or "",
                "productCount": fact.get("productCount") or 0,
                "productNames": [],
                "materialCount": material_count,
                "materials": plan_materials.get(plan_id, []),
                "source": fact.get("source") or "",
                "sourceLabel": SOURCE_LABELS.get(
                    fact.get("source") or "", "来源未标注"
                ),
                "planType": plan_type,
                "planTypeLabel": type_label,
                "controllable": controllable,
                # 全店托管支持改预算/ROI/开关，但不支持一键起量/素材追投
                "editable": True,
                # 商品自选与全店托管都属于推商品计划，删除接口对两者开放
                "deletable": plan_type in ("self", "full"),
                "blockedReason": blocked_reason,
                "metrics": fact.get("metrics"),
                "freeShipping": None,
                "douyinAccount": "",
                "optimizationPeriod": None,
                "marketingServices": {
                    "oneClick": controllable,
                    "materialBoost": controllable,
                    "searchFirst": None,
                },
            }
        )

    # 计划视图筛选：关键词（计划名称/ID）、有无消耗、计划状态
    if keyword:
        kw = keyword.strip().lower()
        plans = [
            p for p in plans
            if kw in str(p.get("planId") or "").lower()
            or kw in str(p.get("name") or "").lower()
        ]
    if having_cost == "YES":
        plans = [
            p for p in plans
            if float((p.get("metrics") or {}).get("cost") or 0) > 0
        ]
    elif having_cost == "NO":
        plans = [
            p for p in plans
            if not float((p.get("metrics") or {}).get("cost") or 0) > 0
        ]
    if status and status != "ALL":
        plans = [p for p in plans if str(p.get("status") or "") == status]

    plans.sort(key=lambda item: (not item["inDelivery"], item["planId"]))
    return {
        "advertiserId": str(advertiser_id),
        "window": {
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
        },
        "plans": plans,
        "total": len(plans),
        "planListError": plan_list_error,
    }


def existing_plan_product_ids(db: Session, advertiser_id: str) -> dict:
    """已投商品计划的商品 ID（商品自选 ad_product_get），新建计划选本店抖音号时提示冲突。"""
    rows = db.execute(
        select(FactPlanProductDaily.product_id)
        .where(
            FactPlanProductDaily.advertiser_id == str(advertiser_id),
            FactPlanProductDaily.source == "ad_product_get",
        )
        .distinct()
    ).all()
    return {"productIds": [str(r[0]) for r in rows if r[0]]}


def build_plan_products(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    start_date: date,
    end_date: date,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """计划下钻：计划 → 商品（与商品视图同一行结构，可继续下钻挂车短视频）。

    收起行指标按「本计划」口径重算（fact_plan_product_daily 该计划该商品），
    其余字段（标签/销量/库存/首次上架时间/计划归属/素材下钻）复用商品库行，
    前端因此可以直接复用商品视图同一张表。
    """
    from app.services.catalog_library_service import MAX_PAGE_SIZE, build_product_library

    result = build_product_library(
        db,
        [str(advertiser_id)],
        period=None,
        start_date=start_date,
        end_date=end_date,
        plan_id=str(plan_id),
        page=page,
        page_size=min(max(1, page_size), MAX_PAGE_SIZE),
    )
    return {
        "planId": str(plan_id),
        "total": result.get("total") or 0,
        "page": result.get("page") or page,
        "pageSize": result.get("pageSize") or page_size,
        "products": result.get("items") or [],
    }


def _plan_state_before(source, advertiser_id: str, plan_id: str) -> dict:
    """审计用 old 值：优先平台计划详情（detail 自带 60s 复用），取不到留 None，不猜。"""
    empty = {"budget": None, "roi2Goal": None, "optStatus": None}
    if not hasattr(source, "fetch_plan_detail"):
        return empty
    try:
        result = source.fetch_plan_detail(advertiser_id, plan_id)
        if result.get("status") != SourceStatus.OK:
            return empty
        data = result.get("data") or {}
        return {
            "budget": data.get("budget"),
            "roi2Goal": data.get("roiGoal"),
            "optStatus": data.get("optStatus"),
        }
    except Exception:  # noqa: BLE001 - 取旧值失败不影响修改本身，audit 里 before 留 None
        return empty


def update_product_plan(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    *,
    budget: float | None = None,
    roi2_goal: float | None = None,
    opt_status: str | None = None,
    confirmed: bool = False,
    user=None,
    ip: str = "",
) -> dict:
    """商品/全店托管计划本体编辑：日预算、支付ROI目标、投放开关。

    与调控任务不同，全店托管计划允许改预算/ROI/开关（千川后台同样可改），
    只是不支持一键起量与素材追投；删除仍只对商品自选开放。
    """
    if not confirmed:
        raise ValueError("该操作会直接修改线上计划，请二次确认后再提交")
    if budget is None and roi2_goal is None and not opt_status:
        raise ValueError("没有需要修改的字段")
    source_name = plan_source(db, advertiser_id, plan_id)
    if not source_name:
        raise ValueError("该计划不属于商品计划，无法在此编辑")
    if opt_status and opt_status not in ("ENABLE", "DISABLE"):
        raise ValueError("投放状态只支持 ENABLE / DISABLE")

    def _normalize(label: str, value: float) -> float:
        if value is None:
            raise ValueError(f"请填写{label}")
        number = float(value)
        if number <= 0:
            raise ValueError(f"{label}必须大于 0")
        if round(number, 2) != number:
            raise ValueError(f"{label}最多支持两位小数")
        return number

    from app.datasource.base import SourceStatus
    from app.datasource.factory import get_metrics_source

    source = get_metrics_source(db)
    results: list[dict] = []
    changes: dict = {}
    # 审计要能回答「改前是什么」，因此先取一份平台旧值（detail 有 60s 复用，通常零额外请求）
    before = _plan_state_before(source, advertiser_id, plan_id)

    if budget is not None:
        value = _normalize("日预算", budget)
        result = source.update_plan_budget(advertiser_id, plan_id, value)
        results.append({"field": "budget", "value": value, **result})
        changes["budget"] = value
    if roi2_goal is not None:
        value = _normalize("支付ROI目标", roi2_goal)
        result = source.update_plan_roi2_goal(advertiser_id, plan_id, value)
        results.append({"field": "roi2Goal", "value": value, **result})
        changes["roi2Goal"] = value
    if opt_status:
        if not hasattr(source, "update_plan_status"):
            raise ValueError("当前数据源不支持修改计划状态")
        result = source.update_plan_status(advertiser_id, plan_id, opt_status)
        results.append({"field": "optStatus", "value": opt_status, **result})
        changes["optStatus"] = opt_status

    failed = [item for item in results if item.get("status") != SourceStatus.OK]
    failed_fields = {item.get("field") for item in failed}
    # old/new 只记改动字段；失败字段的 new 留空，避免把未生效的值写成已生效
    before_changed = {key: before.get(key) for key in changes}
    after_changed = {
        key: (None if key in failed_fields else changes[key]) for key in changes
    }
    try:
        from app.services.audit_service import write_audit

        write_audit(
            db,
            user,
            action="product_plan.update",
            resource_type="product_plan",
            resource_id=str(plan_id),
            detail={
                "advertiserId": str(advertiser_id),
                "planId": str(plan_id),
                "before": before_changed,
                "after": after_changed,
                "changes": changes,
                "results": [
                    {"field": item.get("field"), "code": item.get("code"), "status": item.get("status")}
                    for item in results
                ],
            },
            result="failed" if failed else "success",
            ip=ip,
        )
    except Exception:  # noqa: BLE001 - 审计失败不影响已生效的平台修改
        pass

    if failed:
        first = failed[0]
        raise ValueError(str(first.get("message") or "平台更新失败"))
    return {
        "advertiserId": str(advertiser_id),
        "planId": str(plan_id),
        "updated": changes,
        "message": "计划已更新",
    }


def delete_product_plan(db: Session, advertiser_id: str, plan_id: str) -> dict:
    """删除推商品计划：调千川 uni_promotion/ad/status/update（opt_status=DELETE）。

    商品自选与全店托管都属于推商品计划，官方文档明确 DELETE 对该类计划开放；
    千川后台全店托管计划同样提供删除入口，因此这里不再拦截全店托管。
    """
    from app.datasource.base import SourceStatus
    from app.datasource.factory import get_metrics_source

    assert_product_plan(db, advertiser_id, str(plan_id))
    source = get_metrics_source(db)
    if not hasattr(source, "delete_product_plan"):
        raise ValueError("当前数据源（mock）不支持删除计划")
    result = source.delete_product_plan(advertiser_id, [str(plan_id)])
    if result.get("status") != SourceStatus.OK:
        raise ValueError(result.get("message") or "删除计划失败")
    return {
        "advertiserId": str(advertiser_id),
        "planId": str(plan_id),
        "deleted": True,
        "requestId": result.get("requestId", ""),
    }
