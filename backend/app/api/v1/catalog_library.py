"""商品库 / 素材库接口：按日期口径聚合投放数据并打通归因链路。

两个库共用既有日期口径控件（DateRangePicker）下发：
- period：today / yesterday / last3 / last7 / last15 / last30 / lastWeek / thisMonth / lastMonth / custom
- custom 时同时传 startDate / endDate（YYYY-MM-DD）

口径与 M0 归因一致：
- 素材 → 计划 → 商品：bridge_plan_material 商品绑定；
- 素材 → 直播间场次：bridge_material_session；
- 商品计划（plan_type=product）素材的消耗/成交即直接成交。
"""
from datetime import date
import json
from pathlib import Path
import tempfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.clock import utcnow
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.catalog import BaselineDiffAlert, BaselineFreezeState
from app.models.rbac import User
from app.services import baseline_service
from app.services.catalog_library_service import (
    build_material_library,
    build_product_library,
    create_product_plan,
)
from app.services.read_contract import catalog_as_of, read_meta

from app.services.manual_backend_service import (
    delete_entry,
    list_entries,
    upsert_entry,
)
from app.services.scope_service import get_visible_advertiser_ids

router = APIRouter(prefix="/catalog-library", tags=["catalog-library"])


class BackendOverallPayload(BaseModel):
    advertiserId: str
    startDate: date
    endDate: date
    overallGmv: float = Field(ge=0)
    note: str = ""


class AlertReadPayload(BaseModel):
    ids: list[int] = Field(default_factory=list)
    all: bool = False


def _resolve(db: Session, user: User, advertiser_ids: str | None) -> list[str]:
    visible = get_visible_advertiser_ids(db, user)
    if not advertiser_ids or advertiser_ids == "all":
        return visible
    wanted = [item.strip() for item in advertiser_ids.split(",") if item.strip()]
    if any(item not in visible for item in wanted):
        raise HTTPException(status_code=403, detail="包含无权限的账户")
    return wanted


def _with_freshness(
    db: Session, advertiser_ids: list[str], payload: dict, domain: str
) -> dict:
    """给本地库响应补 asOf / dataStatus，不参与指标计算。"""
    window = payload.get("window") or {}
    try:
        begin = date.fromisoformat(window.get("startDate") or "")
        finish = date.fromisoformat(window.get("endDate") or "")
    except ValueError:
        return payload
    payload.update(
        read_meta(
            catalog_as_of(db, advertiser_ids, begin, finish, domain),
            has_data=bool(payload.get("total")),
        )
    )
    return payload


@router.get("/materials")
def material_library(
    advertiserIds: str | None = None,
    period: str | None = None,
    startDate: date | None = None,
    endDate: date | None = None,
    keyword: str = "",
    sortBy: str = "cost",
    attached: str = "all",
    page: int = 1,
    pageSize: int = 20,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """素材库：以素材为主体，按所选时间范围聚合投放指标，并匹配直播间场次与商品计划投放数据。"""
    ids = _resolve(db, user, advertiserIds)
    try:
        payload = build_material_library(
            db,
            ids,
            period=period,
            start_date=startDate,
            end_date=endDate,
            keyword=keyword.strip(),
            sort_by=sortBy if sortBy in ("cost", "gmv", "settle", "roi") else "cost",
            attached=attached if attached in ("all", "attached", "unattached") else "all",
            page=page,
            page_size=pageSize,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _with_freshness(db, ids, payload, "material")


@router.get("/products")
def product_library(
    advertiserIds: str | None = None,
    period: str | None = None,
    startDate: date | None = None,
    endDate: date | None = None,
    keyword: str = "",
    sortBy: str = "cost",
    sortOrder: str = "desc",
    onlyWithData: bool = False,
    planType: str = "all",
    hasCost: str = "all",
    availableOnly: bool = False,
    runGoodOnly: bool = False,
    includeExcluded: bool = False,
    tag: str = "",
    page: int = 1,
    pageSize: int = 20,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """商品库：以商品为主体，展示商品信息与时间段内投放数据，并下钻到对应素材。

    planType：all=全部 / self=商品自选 / full=全店托管；hasCost：all / has_cost / no_cost；
    availableOnly：只看可投商品（在 product/available/get 可售列表内）；runGoodOnly：只看跑量优选商品；
    tag：按商品标签精确筛选（店铺新品/猜喜入选/破圈尖货等）；sortOrder：desc/asc。
    """
    ids = _resolve(db, user, advertiserIds)
    try:
        payload = build_product_library(
            db,
            ids,
            period=period,
            start_date=startDate,
            end_date=endDate,
            keyword=keyword.strip(),
            sort_by=sortBy if sortBy in ("cost", "gmv", "settle", "roi", "sell_num", "stock_num", "sale_time") else "cost",
            sort_order=sortOrder if sortOrder in ("asc", "desc") else "desc",
            only_with_data=onlyWithData,
            plan_type=planType if planType in ("self", "full") else "all",
            has_cost=hasCost if hasCost in ("has_cost", "no_cost") else "all",
            available_only=availableOnly,
            run_good_only=runGoodOnly,
            include_excluded=includeExcluded,
            tag=tag.strip(),
            page=page,
            page_size=pageSize,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _with_freshness(db, ids, payload, "product")


class CreateProductPlanRequest(BaseModel):
    """新建商品全域推广计划：productIds 一次 1~30 个，预留批量选品能力。"""

    advertiserId: str
    productIds: list[str] = Field(min_length=1, max_length=30)
    awemeId: str = ""
    name: str = ""
    deliverySetting: dict = Field(default_factory=dict)


@router.post("/product-plan")
def create_product_plan_route(
    payload: CreateProductPlanRequest,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """新建商品全域推广计划（marketing_goal=VIDEO_PROM_GOODS，productIds 预留批量）。"""
    if payload.advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无权操作该账户")
    try:
        return create_product_plan(
            db,
            user,
            payload.advertiserId,
            payload.productIds,
            aweme_id=payload.awemeId,
            name=payload.name,
            delivery_setting=payload.deliverySetting or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/baseline-import")
async def import_baseline(
    file: UploadFile = File(...),
    advertiserId: str = Form(...),
    source: str = Form(default="chengfang"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """导入千川后台导出（商品级或计划级 xlsx），写入后台基准。

    同账户 + 日期 + 层级覆盖旧基准，幂等；接口重刷不会覆盖本基准。
    商品级导出不含计划ID，直接按传入账户入库；计划级导出不含商品ID。
    """
    ids = _resolve(db, user, advertiserId)
    if len(ids) != 1:
        raise HTTPException(status_code=400, detail="导入时请指定单个账户")
    suffix = Path(file.filename or "baseline.xlsx").suffix or ".xlsx"
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(content)
            tmp_path = handle.name
        return baseline_service.import_workbook(
            db, tmp_path, advertiser_id=ids[0], original_name=file.filename, source=source
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)


@router.get("/baseline-diff")
def baseline_diff(
    advertiserId: str | None = None,
    startDate: date = Query(...),
    endDate: date = Query(...),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """后台导出基准 vs 接口的逐日差额；差额 = 接口 − 后台导出（仅 11~50 天档）。"""
    if endDate < startDate:
        raise HTTPException(status_code=400, detail="结束日期不能早于开始日期")
    ids = _resolve(db, user, advertiserId)
    return baseline_service.diff_for_range(db, ids, startDate, endDate)


@router.get("/baseline-alerts")
def baseline_alerts(
    advertiserId: str | None = None,
    startDate: date | None = None,
    endDate: date | None = None,
    unreadOnly: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """商品库页面内的差额变化提醒（仅 11~50 天档，不推送飞书）。"""
    ids = _resolve(db, user, advertiserId)
    if not ids:
        return {"items": [], "unreadCount": 0, "total": 0}
    base = select(BaselineDiffAlert).where(BaselineDiffAlert.advertiser_id.in_(ids))
    if startDate:
        base = base.where(BaselineDiffAlert.stat_date >= startDate)
    if endDate:
        base = base.where(BaselineDiffAlert.stat_date <= endDate)
    if unreadOnly:
        base = base.where(BaselineDiffAlert.read_at.is_(None))
    alerts = db.scalars(
        base.order_by(BaselineDiffAlert.created_at.desc()).limit(limit)
    ).all()
    unread = db.scalar(
        select(func.count())
        .select_from(BaselineDiffAlert)
        .where(
            BaselineDiffAlert.advertiser_id.in_(ids),
            BaselineDiffAlert.read_at.is_(None),
        )
    )
    return {
        "items": [_alert_payload(alert) for alert in alerts],
        "unreadCount": int(unread or 0),
        "total": len(alerts),
    }


@router.post("/baseline-alerts/read")
def mark_baseline_alerts_read(
    payload: AlertReadPayload,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """标记差额提醒为已读：传 ids 标记指定记录，all=true 标记当前可见账户全部未读。"""
    ids = _resolve(db, user, None)
    if not ids:
        return {"updated": 0}
    if not payload.all and not payload.ids:
        raise HTTPException(status_code=400, detail="请指定要标记的提醒，或传 all=true")
    statement = (
        update(BaselineDiffAlert)
        .where(
            BaselineDiffAlert.advertiser_id.in_(ids),
            BaselineDiffAlert.read_at.is_(None),
        )
        .values(read_at=utcnow())
    )
    if not payload.all:
        statement = statement.where(BaselineDiffAlert.id.in_(payload.ids))
    result = db.execute(statement)
    db.commit()
    return {"updated": int(result.rowcount or 0)}


@router.get("/baseline-freeze")
def baseline_freeze(
    advertiserId: str | None = None,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """第 50 天确认与冻结状态：verifying / verified / frozen。"""
    ids = _resolve(db, user, advertiserId)
    if not ids:
        return {"items": []}
    states = db.scalars(
        select(BaselineFreezeState)
        .where(BaselineFreezeState.advertiser_id.in_(ids))
        .order_by(BaselineFreezeState.stat_date.desc())
    ).all()
    return {
        "items": [
            {
                "advertiserId": str(state.advertiser_id),
                "date": state.stat_date.isoformat(),
                "status": state.status,
                "verifiedDays": int(state.verified_days or 0),
                "lastCheckedAt": state.last_checked_at.isoformat()
                if state.last_checked_at
                else None,
                "frozenAt": state.frozen_at.isoformat() if state.frozen_at else None,
                "lastDiff": _loads(state.last_diff_json),
                "note": state.note or "",
            }
            for state in states
        ]
    }


def _loads(value: str) -> dict:
    try:
        data = json.loads(value or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _alert_payload(alert: BaselineDiffAlert) -> dict:
    try:
        rows = json.loads(alert.detail_json or "[]")
    except ValueError:
        rows = []
    return {
        "id": alert.id,
        "advertiserId": str(alert.advertiser_id),
        "date": alert.stat_date.isoformat(),
        "kind": alert.kind,
        "message": alert.message or "",
        "prevDiff": _loads(alert.prev_diff_json),
        "currDiff": _loads(alert.curr_diff_json),
        "prevBackend": _loads(alert.prev_backend_json),
        "currBackend": _loads(alert.curr_backend_json),
        "prevInterface": _loads(alert.prev_interface_json),
        "currInterface": _loads(alert.curr_interface_json),
        "rows": rows if isinstance(rows, list) else [],
        "createdAt": alert.created_at.isoformat() if alert.created_at else None,
        "read": alert.read_at is not None,
        "readAt": alert.read_at.isoformat() if alert.read_at else None,
    }


@router.get("/backend-overall")
def backend_overall_entries(
    advertiserIds: str | None = None,
    startDate: date = Query(...),
    endDate: date = Query(...),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """按账户 + 起止日期读取已录入的后台「整体成交金额」。"""
    ids = _resolve(db, user, advertiserIds)
    entries = list_entries(db, ids, startDate, endDate)
    saved = {str(entry.advertiser_id) for entry in entries}
    return {
        "entries": [
            {
                "id": entry.id,
                "advertiserId": str(entry.advertiser_id),
                "startDate": entry.start_date.isoformat(),
                "endDate": entry.end_date.isoformat(),
                "overallGmv": round(float(entry.overall_gmv), 2),
                "note": entry.note or "",
                "updatedAt": entry.updated_at.isoformat() if entry.updated_at else None,
            }
            for entry in entries
        ],
        "missingAdvertiserIds": [adv for adv in ids if adv not in saved],
    }


@router.put("/backend-overall")
def save_backend_overall(
    payload: BackendOverallPayload,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """人工录入/更新后台整体成交金额，按账户 + 起止日期唯一。"""
    visible = get_visible_advertiser_ids(db, user)
    if payload.advertiserId not in visible:
        raise HTTPException(status_code=403, detail="无该账户权限")
    if payload.startDate > payload.endDate:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")
    entry = upsert_entry(
        db,
        payload.advertiserId,
        payload.startDate,
        payload.endDate,
        float(payload.overallGmv),
        payload.note.strip(),
    )
    return {
        "id": entry.id,
        "advertiserId": str(entry.advertiser_id),
        "startDate": entry.start_date.isoformat(),
        "endDate": entry.end_date.isoformat(),
        "overallGmv": round(float(entry.overall_gmv), 2),
        "note": entry.note or "",
        "updatedAt": entry.updated_at.isoformat() if entry.updated_at else None,
    }


@router.delete("/backend-overall/{entry_id}")
def remove_backend_overall(
    entry_id: int,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    visible = get_visible_advertiser_ids(db, user)
    if not delete_entry(db, entry_id, visible):
        raise HTTPException(status_code=404, detail="记录不存在或无权限")
    return {"ok": True}
