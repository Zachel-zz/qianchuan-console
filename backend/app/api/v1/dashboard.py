from datetime import date, datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.core.config import settings
from app.core.permissions import Perm
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.db.session import get_db
from app.models.advertising import AdPlan, Advertiser
from app.models.metrics import MetricPoint
from app.models.rbac import User
from app.services import (
    cover_service,
    dashboard_service,
    material_board_service,
    material_pool_service,
    material_video_service,
    polling_service,
    today_live_service,
)
from app.services.scope_service import get_visible_advertiser_ids
from app.services.read_contract import metrics_as_of, read_meta
from app.services.sync_service import (
    DELIVERY_STATUS_TTL_SECONDS,
    refresh_balances,
    refresh_delivery_status,
)

router = APIRouter(tags=["dashboard"])
logger = logging.getLogger(__name__)

VALID_VIEWS = set(dashboard_service.VIEW_SCOPES)


def _view(value: str | None) -> str:
    return value if value in VALID_VIEWS else dashboard_service.DEFAULT_VIEW


def scoped_ids(db: Session, user: User, requested: str | None) -> list[str]:
    visible = get_visible_advertiser_ids(db, user)
    if not requested or requested == "all":
        return visible
    wanted = [item.strip() for item in requested.split(",") if item.strip()]
    allowed = [item for item in wanted if item in visible]
    if len(allowed) != len(wanted):
        raise HTTPException(status_code=403, detail="包含无权限的账户")
    return allowed


@router.get("/advertisers")
def list_advertisers(
    user: User = Depends(require_permission(Perm.ACCOUNT_VIEW)), db: Session = Depends(get_db)
):
    visible = set(get_visible_advertiser_ids(db, user))
    rows = db.scalars(select(Advertiser).order_by(Advertiser.id)).all()
    return [
        {
            "advertiserId": row.advertiser_id,
            "name": row.name,
            "industry": row.industry,
            "authStatus": row.auth_status,
            "shopId": row.shop_id,
            "dailyBudget": row.daily_budget,
            "budgetUnlimited": bool(row.budget_unlimited),
            "balance": row.balance,
            "roiTarget": row.roi_target,
            "lastSyncStatus": row.last_sync_status,
            "deliveryStatus": row.delivery_status or "",
            "deliveryStatusLabel": dashboard_service.DELIVERY_STATUS_LABELS.get(
                row.delivery_status or "", row.delivery_status or "—"
            ),
            "deliveryPlanId": row.delivery_plan_id or "",
            "deliveryPlanName": row.delivery_plan_name or "",
            "deliveryPlanBudget": row.delivery_plan_budget,
            "deliveryPlanRoiGoal": row.delivery_plan_roi_goal,
            "deliveryAnchorName": row.delivery_anchor_name or "",
            "deliveryAnchorAvatar": row.delivery_anchor_avatar or "",
            # 授权抖音号头像：account 下拉框直接用这个稳定代理地址（签名由后端刷新）
            "awemeId": row.aweme_id or "",
            "awemeName": row.aweme_name or "",
            "awemeAvatar": today_live_service.avatar_proxy_path(row.advertiser_id, row.aweme_id or "")
            if (row.aweme_avatar or row.aweme_id)
            else "",
        }
        for row in rows
        if row.advertiser_id in visible
    ]


@router.get("/advertisers/balances")
def advertiser_balances(
    force: bool = Query(default=False, description="充值后手动强制刷新，跳过 TTL 闸门"),
    user: User = Depends(require_permission(Perm.ACCOUNT_VIEW)),
    db: Session = Depends(get_db),
):
    """只刷账户余额并回传，供前端分钟级轮询。

    闸门按账户直播状态分档：在播 5 分钟一次、未播 10 分钟一次（与 /dashboard/poll
    共用同一套判定），前端每分钟轮询也不会给千川余额接口增加压力；失败保留上次成功值。
    `force=true` 供充值后手动刷新，跳过闸门。
    """
    visible = list(get_visible_advertiser_ids(db, user))
    if visible:
        try:
            refresh_balances(db, visible, force=force)
        except Exception as exc:  # 余额刷新失败不影响页面
            logger.warning("刷新账户余额失败: %s", exc)
            db.rollback()
    rows = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id.in_(visible)).order_by(Advertiser.id)
    ).all()
    return [
        {
            "advertiserId": row.advertiser_id,
            "balance": row.balance,
            "balanceError": row.balance_error or "",
            "balanceSyncedAt": row.balance_synced_at.isoformat() if row.balance_synced_at else "",
        }
        for row in rows
    ]


@router.get("/dashboard/overview")
def overview(
    date_value: date | None = Query(default=None, alias="date"),
    advertiserIds: str | None = None,
    promotionScope: str = "live",
    period: str | None = None,
    startDate: date | None = None,
    endDate: date | None = None,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    ids = scoped_ids(db, user, advertiserIds)
    # 投放状态独立于统计周期：按 5 分钟 TTL 刷新，报表拉取由 /dashboard/poll 统一调度
    try:
        refresh_delivery_status(db, ids, max_age_seconds=DELIVERY_STATUS_TTL_SECONDS)
    except Exception as exc:  # 状态刷新失败不影响指标返回
        logger.warning("刷新投放状态失败: %s", exc)
        db.rollback()
    latest = dashboard_service.latest_stat_date(db, ids)
    try:
        begin, finish, label, notice = dashboard_service.resolve_period(
            period, startDate, endDate, date_value or latest
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    payload = dashboard_service.build_overview(
        db, ids, begin, finish, _view(promotionScope), label, notice
    )
    payload.update(
        read_meta(
            metrics_as_of(db, ids, begin, finish),
            has_data=bool(payload.get("accounts")),
        )
    )
    payload["polling"] = polling_service.snapshot()
    return payload


@router.post("/dashboard/poll")
def poll(
    advertiserIds: str | None = None,
    manual: bool = False,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """轮询调度入口：只对在播（DELIVERY_OK）账户按节奏拉报表。

    - 常规：5 分钟一轮，按在播账户数均分
    - 手动 refresh：1 分钟一轮，每账户至少错峰 12 秒
    - 40100 限流：30s → 60s → 120s 退避，最多 3 次，写日志与 delivery_error
    """
    ids = scoped_ids(db, user, advertiserIds)
    return polling_service.tick(db, ids, manual=manual)


@router.get("/dashboard/materials")
def material_rank(
    advertiserId: str,
    sort: str = "cost",
    limit: int = 50,
    scope: str = "session",
    period: str = "session",
    startDate: str = "",
    endDate: str = "",
    sources: str = "",
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """素材盯盘：按所选统计周期聚合素材级指标。

    period：session=本场、today=今日、yesterday=昨日、last7=近 7 天（含今天）、
    last30=近 30 天（含今天）、custom=自定义日期区间（startDate/endDate，YYYY-MM-DD，按天，最多 90 天）。
    切换周期只重算指标，不改变候选素材范围；排序值 cost/roi/settle。
    """
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    try:
        refresh_delivery_status(db, [advertiserId], max_age_seconds=DELIVERY_STATUS_TTL_SECONDS)
    except Exception as exc:
        logger.warning("刷新投放状态失败: %s", exc)
        db.rollback()
    account = db.scalar(
        select(Advertiser).where(Advertiser.advertiser_id == advertiserId)
    )
    status = account.delivery_status if account else ""
    # 当前小时桶只对在播账户拉取；本场直播口径允许下播后回看本场数据
    if status != "DELIVERY_OK" and scope != "session":
        return {
            "enabled": False,
            "advertiserId": advertiserId,
            "deliveryStatus": status or "",
            "reason": "账户当前未在播，不拉取当前小时素材数据",
            "rows": [],
            "totalMaterials": 0,
            "error": "",
        }
    # sources 显式限定业务域：直播区只允许 live_video / live_screen，商品素材不得混入。
    # 商品素材（product）只有批量调控「商品追投」需要，默认不拉，避免盯盘链路多翻 6 页。
    allowed_keys = {"live_video", "live_screen", "product"}
    source_keys = {item.strip() for item in sources.split(",") if item.strip()} & allowed_keys
    if not source_keys:
        source_keys = {"live_video", "live_screen"}
    payload = material_board_service.get_material_rank(
        db,
        advertiserId,
        sort=sort,
        limit=min(max(limit, 1), 2000),
        scope=scope,
        source_keys=source_keys or None,
        period=period,
        start_date=startDate,
        end_date=endDate,
    )
    # 标注是否已加入全域投放：未加入的素材不可调控（追投），但消耗照常显示
    material_pool_service.decorate(db, advertiserId, payload.get("rows") or [])
    payload["enabled"] = True
    payload["deliveryStatus"] = status
    return payload


@router.get("/dashboard/materials/meta")
def material_meta(
    advertiserId: str,
    materialIds: str = "",
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """素材投放状态 / 封面 / 调控结束：抽屉打开时拉一次，服务端缓存 10 分钟。"""
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    ids = [item.strip() for item in materialIds.split(",") if item.strip()][:300]
    if not ids:
        return {"advertiserId": advertiserId, "items": {}, "error": ""}
    return material_board_service.get_material_meta(db, advertiserId, ids)


@router.get("/dashboard/materials/cover")
def material_cover(
    advertiserId: str,
    materialId: str,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """视频素材封面代理：白名单 CDN + 本地短时缓存，规避签名 URL 约 1 小时过期。"""
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    result = cover_service.get_cover(db, advertiserId, materialId)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error") or "未取到封面")
    return Response(
        content=result["data"],
        media_type=result.get("contentType") or "image/jpeg",
        headers={
            "Cache-Control": f"private, max-age={int(result.get('maxAge') or 0)}",
            "ETag": f'"{result.get("hash") or ""}"',
            "X-Cover-Cache": result.get("cache") or "",
        },
    )


@router.get("/dashboard/materials/video/meta")
def material_video_meta(
    advertiserId: str,
    materialIds: str = "",
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """素材原片本地缓存状态：只读，不触发拉流。"""
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    ids = [item.strip() for item in materialIds.split(",") if item.strip()][:100]
    return material_video_service.video_meta(db, advertiserId, ids)


@router.get("/dashboard/materials/video")
def material_video(
    advertiserId: str,
    materialId: str,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """素材原片：优先返回本地缓存 mp4，未缓存时按直链拉一次并落盘。

    千川素材直链带签名、约 1 小时过期，所以不能把地址直接交给前端；
    本地缓存同时也给诊断线复用，不必每次重下。
    """
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    result = material_video_service.ensure_cached(db, advertiserId, materialId)
    if not result.get("ok"):
        # 抖音主页链接可作兜底：前端弹窗在无权限时提供「打开抖音视频」入口
        try:
            aweme_url = next(
                iter(
                    material_pool_service.aweme_link_map(
                        db, {(str(advertiserId), str(materialId))}
                    ).values()
                ),
                "",
            )
        except Exception:  # noqa: BLE001 - 兜底字段失败不影响错误返回
            aweme_url = ""
        detail = {
            "code": (
                "MATERIAL_VIDEO_NO_PERMISSION"
                if result.get("code") == "no_permission"
                else "MATERIAL_VIDEO_NOT_FOUND"
            ),
            "message": result.get("error") or "未取到原片",
            "hint": result.get("hint") or "",
            "awemeUrl": aweme_url,
        }
        raise HTTPException(
            status_code=424 if result.get("code") == "no_permission" else 404,
            detail=detail,
        )
    path = result["path"]
    return FileResponse(
        path,
        media_type="video/mp4",
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Video-Cache": "hit" if result.get("fromCache") else "miss",
            "X-Video-Bytes": str(result.get("bytes") or 0),
        },
    )


@router.get("/dashboard/trend")
def trend(
    date_value: date | None = Query(default=None, alias="date"),
    advertiserIds: str | None = None,
    granularity: str = "day",
    promotionScope: str = "live",
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    ids = scoped_ids(db, user, advertiserIds)
    target = date_value or dashboard_service.latest_stat_date(db, ids)
    payload = dashboard_service.build_trend(
        db, ids, target, granularity, _view(promotionScope)
    )
    payload.update(
        read_meta(metrics_as_of(db, ids, target, target), has_data=bool(payload.get("points")))
    )
    return payload


@router.get("/dashboard/alerts")
def alerts(
    date_value: date | None = Query(default=None, alias="date"),
    advertiserIds: str | None = None,
    promotionScope: str = "live",
    period: str | None = None,
    startDate: date | None = None,
    endDate: date | None = None,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    ids = scoped_ids(db, user, advertiserIds)
    latest = dashboard_service.latest_stat_date(db, ids)
    try:
        begin, finish, label, notice = dashboard_service.resolve_period(
            period, startDate, endDate, date_value or latest
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    data = dashboard_service.build_overview(
        db, ids, begin, finish, _view(promotionScope), label, notice
    )
    # 与 overview 用同一套节奏口径：只有「今日且单日」按已过小时数折算，历史 / 区间用全天
    is_today = begin == finish == date.today()
    elapsed = max(datetime.now().hour, 1) if is_today else 24
    return {
        "date": finish.isoformat(),
        "startDate": begin.isoformat(),
        "endDate": finish.isoformat(),
        "period": label,
        "items": dashboard_service.build_alerts(
            data["accounts"],
            elapsed,
            is_today,
            finish,
            _view(promotionScope),
        ),
        **read_meta(
            metrics_as_of(db, ids, begin, finish),
            has_data=bool(data.get("accounts")),
        ),
    }


def _real_product_plans(
    advertiser_id: str, keyword: str, status: str, page: int, page_size: int, db: Session
) -> dict:
    """真实商品全域计划列表：一次拉全，再在内存里做搜索/状态过滤与分页。"""
    source = get_metrics_source(db)
    result = source.fetch_product_plans(advertiser_id)
    if result["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
        raise HTTPException(
            status_code=502, detail=result.get("message") or "商品计划拉取失败"
        )

    plans = (result.get("data") or {}).get("plans") or []
    if keyword:
        lowered = keyword.lower()
        plans = [item for item in plans if lowered in (item.get("name") or "").lower()]
    if status == "enable":
        plans = [item for item in plans if item.get("inDelivery")]
    elif status == "disable":
        plans = [item for item in plans if not item.get("inDelivery")]

    total = len(plans)
    size = max(1, min(int(page_size or 20), 200))
    start = max(page - 1, 0) * size
    items = [
        {
            "planPk": item.get("planId"),
            "planId": item.get("planId"),
            "advertiserId": advertiser_id,
            "name": item.get("name"),
            "status": item.get("status"),
            "statusLabel": item.get("statusLabel"),
            "statusType": item.get("statusType"),
            "inDelivery": item.get("inDelivery"),
            "auditStatus": None,
            "bid": None,
            "budget": item.get("budget"),
            "roiGoal": item.get("roiGoal"),
            "optStatus": item.get("optStatus"),
            "productCount": item.get("productCount"),
            "productNames": item.get("productNames") or [],
            "deliveryMode": "全域推广",
            "promotionScope": "product",
            # 计划级消耗/成交暂未接计划报表，返回 null 由前端显示「—」
            "cost": None,
            "revenue": None,
            "settleAmount": None,
            "roi": None,
            "orderCount": 0,
            "createdAt": item.get("createTime"),
            "updatedAt": item.get("modifyTime"),
        }
        for item in plans[start : start + size]
    ]
    return {"total": total, "page": page, "pageSize": size, "items": items}


@router.get("/plans")
def list_plans(
    advertiserId: str,
    keyword: str = "",
    status: str = "",
    promotionScope: str = "",
    page: int = 1,
    pageSize: int = 20,
    user: User = Depends(require_permission(Perm.PLAN_VIEW)),
    db: Session = Depends(get_db),
):
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    # 商品全域计划未落库，真实源下直接查千川计划列表；直播仍走本地计划表
    if settings.data_source.lower() == "qianchuan" and promotionScope == "product":
        return _real_product_plans(advertiserId, keyword, status, page, pageSize, db)
    query = select(AdPlan).where(AdPlan.advertiser_id == advertiserId)
    if keyword:
        query = query.where(AdPlan.name.like(f"%{keyword}%"))
    if status:
        query = query.where(AdPlan.status == status)
    if promotionScope in ("live", "product"):
        query = query.where(AdPlan.promotion_scope == promotionScope)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    plans = db.scalars(
        query.order_by(AdPlan.id).offset((page - 1) * pageSize).limit(pageSize)
    ).all()

    metric_rows = db.execute(
        select(
            MetricPoint.dimension_id,
            func.sum(MetricPoint.cost),
            func.sum(MetricPoint.revenue),
            func.sum(MetricPoint.order_count),
            func.sum(MetricPoint.settle_amount),
        )
        .where(
            MetricPoint.advertiser_id == advertiserId,
            MetricPoint.dimension_type == "plan",
            MetricPoint.granularity == "day",
            MetricPoint.stat_date == dashboard_service.latest_stat_date(db, [advertiserId]),
            MetricPoint.source == "qianchuan",
            MetricPoint.metric_scope == "ad_attributed",
        )
        .group_by(MetricPoint.dimension_id)
    ).all()
    metrics = {
        row[0]: {
            "cost": float(row[1] or 0),
            "revenue": float(row[2]) if row[2] is not None else None,
            "orders": int(row[3] or 0),
            "settle": float(row[4]) if row[4] is not None else None,
        }
        for row in metric_rows
    }
    items = []
    for plan in plans:
        metric = metrics.get(
            plan.plan_id,
            {"cost": 0.0, "revenue": None, "orders": 0, "settle": None},
        )
        revenue = metric["revenue"]
        settle = metric["settle"]
        items.append(
            {
                "planPk": plan.id,
                "planId": plan.plan_id,
                "advertiserId": plan.advertiser_id,
                "name": plan.name,
                "status": plan.status,
                "auditStatus": plan.audit_status,
                "bid": plan.bid,
                "budget": plan.budget,
                "deliveryMode": plan.delivery_mode,
                "promotionScope": plan.promotion_scope,
                "cost": metric["cost"],
                "revenue": revenue,
                "settleAmount": settle,
                "roi": settle / metric["cost"]
                if settle is not None and metric["cost"]
                else None,
                "orderCount": metric["orders"],
                "updatedAt": plan.updated_at.isoformat() if plan.updated_at else None,
            }
        )
    return {"total": int(total), "page": page, "pageSize": pageSize, "items": items}


@router.get("/plans/{plan_pk}")
def plan_detail(
    plan_pk: int,
    user: User = Depends(require_permission(Perm.PLAN_VIEW)),
    db: Session = Depends(get_db),
):
    plan = db.get(AdPlan, plan_pk)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在")
    if plan.advertiser_id not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该计划数据权限")
    stat_date = dashboard_service.latest_stat_date(db, [plan.advertiser_id])
    metric = db.execute(
        select(
            func.sum(MetricPoint.cost),
            func.sum(MetricPoint.revenue),
            func.sum(MetricPoint.order_count),
            func.sum(MetricPoint.settle_amount),
        )
        .where(
            MetricPoint.advertiser_id == plan.advertiser_id,
            MetricPoint.dimension_type == "plan",
            MetricPoint.dimension_id == plan.plan_id,
            MetricPoint.granularity == "day",
            MetricPoint.stat_date == stat_date,
            MetricPoint.source == "qianchuan",
            MetricPoint.metric_scope == "ad_attributed",
        )
    ).first()
    cost = float(metric[0] or 0)
    revenue = float(metric[1]) if metric[1] is not None else None
    settle = float(metric[3]) if metric[3] is not None else None
    return {
        "planPk": plan.id,
        "planId": plan.plan_id,
        "advertiserId": plan.advertiser_id,
        "name": plan.name,
        "status": plan.status,
        "auditStatus": plan.audit_status,
        "bid": plan.bid,
        "budget": plan.budget,
        "deliveryMode": plan.delivery_mode,
        "promotionScope": plan.promotion_scope,
        "cost": cost,
        "revenue": revenue,
        "settleAmount": settle,
        "roi": settle / cost if settle is not None and cost else None,
        "orderCount": int(metric[2] or 0),
        "trend": dashboard_service.build_plan_trend(
            db, plan.advertiser_id, plan.plan_id, stat_date
        ),
    }
