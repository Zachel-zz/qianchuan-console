"""商品计划的只读视图与可调控判定。

数据口径：
- 计划本体（名称/预算/ROI目标/状态）来自 uni_promotion/list，60s 读缓存。
- 计划级 1h 指标与「商品自选 / 全店托管」来源来自本地 fact_plan_product_daily。
- 素材数来自本地 bridge_plan_material。

写操作前统一调用 assert_controllable：只有能确认是「商品自选」的计划才放行，
全店托管与来源未知的计划在接口层直接拒绝，不能只靠前端禁用。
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
    """商品计划可调控校验；不满足时抛 ValueError，由上层转成 400。"""
    source = plan_source(db, advertiser_id, plan_id)
    if source == FULL_SHOP_SOURCE:
        raise ValueError("全店托管计划仅支持只读查看，不提供调控入口")
    if source not in SELF_SOURCES:
        raise ValueError("无法确认该计划属于商品自选，暂不允许调控")
    return None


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
            "全店托管计划仅支持只读查看，不提供调控入口",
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
        plans.append(
            {
                "planId": plan_id,
                "name": fact.get("planName") or (
                    "全店托管计划" if plan_type == "full" else ""
                ),
                "budget": None,
                "roiGoal": None,
                "status": "",
                "statusLabel": "未知",
                "statusType": "info",
                "inDelivery": False,
                "optStatus": "",
                "productCount": fact.get("productCount") or 0,
                "productNames": [],
                "materialCount": material_counts.get(plan_id, 0),
                "materials": plan_materials.get(plan_id, []),
                "source": fact.get("source") or "",
                "sourceLabel": SOURCE_LABELS.get(
                    fact.get("source") or "", "来源未标注"
                ),
                "planType": plan_type,
                "planTypeLabel": type_label,
                "controllable": controllable,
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


def delete_product_plan(db: Session, advertiser_id: str, plan_id: str) -> dict:
    """删除推商品计划：调千川 uni_promotion/ad/status/update（opt_status=DELETE）。

    官方说明 opt_status=DELETE 当且仅当 ad_ids 为推商品计划时支持；全店托管等不可控计划会被拦截。
    """
    from app.datasource.base import SourceStatus
    from app.datasource.factory import get_metrics_source

    assert_controllable(db, advertiser_id, str(plan_id))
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
