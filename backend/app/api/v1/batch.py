import json
import time
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_current_user, require_permission
from app.core.config import settings
from app.core.permissions import Perm
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.db.session import get_db
from app.models.live import LiveAutoBoostEvent, LiveBigEventWindow
from app.models.rbac import User
from app.schemas import (
    AutoBoostSettingsUpdate,
    BatchExecuteRequest,
    BatchPreviewRequest,
    BigEventWindowRequest,
    BoostExecuteRequest,
    BoostPreviewRequest,
    LivePlanUpdateRequest,
    LiveSpeedBoostRequest,
    LiveSpeedControlRequest,
    LiveSpeedStopRequest,
    MaterialTagBindRequest,
    MaterialTagCreateRequest,
    ProductPlanUpdateRequest,
)
from app.services import (
    auto_boost_service,
    auto_stop_service,
    batch_service,
    boost_config_service,
    boost_service,
    control_task_edit_service,
    control_task_snapshot_service,
    live_plan_edit_service,
    live_speed_service,
    live_status_service,
    material_board_service,
    material_pool_service,
    material_tag_service,
    product_control_service,
    screen_material_service,
    stock_boost_service,
)
from app.services.scope_service import get_visible_advertiser_ids
from app.services.read_contract import catalog_as_of, read_meta

router = APIRouter(prefix="/batch", tags=["batch"])

_LIVE_PLAN_CACHE: dict[str, dict] = {}
_ROOM_MATERIAL_CACHE: dict[str, dict] = {}


def _live_state(db: Session, advertiser_id: str) -> dict:
    """与直播间盯盘同口径的在播判定：状态事件 resolve_session，不看计划 status 原文。"""
    try:
        session = live_status_service.resolve_session(db, advertiser_id)
    except Exception:  # noqa: BLE001 - 状态异常时按未开播展示，避免计划头接口整体失败
        return {"isLive": False, "startAt": "", "lastStatus": "", "lastEventAt": ""}
    return {
        "isLive": bool(session.get("isLive")),
        "startAt": session.get("startAt") or "",
        "lastStatus": session.get("lastStatus") or "",
        "lastEventAt": session.get("lastEventAt") or "",
    }


def _with_live(data: dict, live: dict) -> dict:
    """计划头展示口径：真正在播 → 投放中，其余统一 → 已暂停。"""
    plan = data.get("plan")
    if plan:
        plan = {
            **plan,
            "inDelivery": live["isLive"],
            "statusLabel": "投放中" if live["isLive"] else "已暂停",
            "statusType": "success" if live["isLive"] else "info",
            "platformStatus": plan.get("platformStatus") or plan.get("status") or "",
            "platformStatusLabel": plan.get("platformStatusLabel") or "",
        }
    return {**data, "plan": plan, "live": live}


def _assert_scope(db: Session, user: User, advertiser_id: str) -> None:
    if advertiser_id not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")


def _utc_window(start_date: str, end_date: str) -> tuple[datetime | None, datetime | None]:
    """北京日期字符串（含端点）→ 库内 UTC naive 的 [start, end) 区间。

    空值表示该端不限；非法日期直接 400，避免静默返回全量把口径搞错。
    """
    def _parse(value: str) -> datetime | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            return datetime.strptime(raw, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"日期格式应为 YYYY-MM-DD：{raw}") from exc

    start_cn = _parse(start_date)
    end_cn = _parse(end_date)
    start_utc = start_cn - timedelta(hours=8) if start_cn else None
    end_utc = end_cn + timedelta(days=1) - timedelta(hours=8) if end_cn else None
    return start_utc, end_utc


@router.get("/product-boost/candidates")
def product_boost_candidates(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    planId: str = Query(..., description="商品自选计划 ID"),
    keyword: str = "",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """商品素材追投候选：仅商品自选计划，CUSTOM + DELIVERY_OK + 非 REJECT。"""
    _assert_scope(db, user, advertiserId)
    try:
        product_control_service.assert_controllable(db, advertiserId, planId)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    items, error = material_board_service.product_plan_candidates(
        db, advertiserId, planId
    )
    text = (keyword or "").strip().lower()
    if text:
        items = [
            item
            for item in items
            if text in item["materialId"].lower() or text in item["title"].lower()
        ]
    return {
        "advertiserId": advertiserId,
        "planId": planId,
        "items": items,
        "total": len(items),
        "error": error,
    }


@router.get("/product-plans")
def product_plans(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    startDate: date = Query(..., description="计划指标起始日期"),
    endDate: date = Query(..., description="计划指标结束日期"),
    refresh: bool = Query(False, description="true 时跳过 60s 读缓存"),
    keyword: str = Query("", description="计划名称/ID 搜索"),
    havingCost: str = Query("", description="有无消耗筛选：ALL/YES/NO"),
    status: str = Query("", description="计划状态筛选（AdStatus 枚举）"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """商品计划视图：计划本体读 uni_promotion/list（60s 缓存），
    1h 指标与自选/托管来源读本地 fact_plan_product_daily，素材数读关系表。
    """
    _assert_scope(db, user, advertiserId)
    payload = product_control_service.build_plan_view(
        db, advertiserId, startDate, endDate, refresh=refresh,
        keyword=keyword, having_cost=havingCost, status=status,
    )
    payload.update(
        read_meta(
            catalog_as_of(db, [advertiserId], startDate, endDate, "product"),
            has_data=bool(payload.get("plans")),
        )
    )
    return payload


@router.get("/product-plans/{plan_id}/products")
def product_plan_products(
    plan_id: str,
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    startDate: date = Query(..., description="计划指标起始日期"),
    endDate: date = Query(..., description="计划指标结束日期"),
    page: int = Query(1, ge=1, description="页码"),
    pageSize: int = Query(50, ge=1, le=200, description="每页条数"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """计划下钻：计划 → 商品（与商品视图同一行结构）→ 挂车短视频。"""
    _assert_scope(db, user, advertiserId)
    return product_control_service.build_plan_products(
        db, advertiserId, plan_id, startDate, endDate, page=page, page_size=pageSize
    )


@router.post("/product-plans/update")
def update_product_plan(
    payload: ProductPlanUpdateRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """编辑商品计划本体：日预算 / 支付ROI目标 / 投放开关（全店托管同样支持）。"""
    _assert_scope(db, user, payload.advertiserId)
    try:
        return product_control_service.update_product_plan(
            db,
            payload.advertiserId,
            payload.planId,
            budget=payload.budget,
            roi2_goal=payload.roi2Goal,
            opt_status=payload.optStatus or None,
            confirmed=payload.confirmed,
            user=user,
            ip=client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/product-plans/delete")
def delete_product_plan(
    payload: dict,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除推商品计划：调千川 uni_promotion/ad/status/update（opt_status=DELETE）。"""
    advertiser_id = str(payload.get("advertiserId") or "")
    plan_id = str(payload.get("planId") or "")
    if not advertiser_id or not plan_id:
        raise HTTPException(status_code=400, detail="缺少账户或计划 ID")
    _assert_scope(db, user, advertiser_id)
    try:
        return product_control_service.delete_product_plan(db, advertiser_id, plan_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/awemes")
def awemes(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """千川账户下授权抖音号列表（本店 + 达人），新建商品计划选择投放抖音号。"""
    _assert_scope(db, user, advertiserId)
    source = get_metrics_source(db)
    result = source.fetch_aweme_authorized(advertiserId)
    if result.get("status") == SourceStatus.OK:
        return result.get("data") or {"awemes": []}
    return {"awemes": [], "error": result.get("message") or "授权抖音号拉取失败"}


@router.get("/existing-plan-products")
def existing_plan_products(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """已投商品计划的商品 ID，新建计划选本店抖音号时提示「已存在计划内」。"""
    _assert_scope(db, user, advertiserId)
    return product_control_service.existing_plan_product_ids(db, advertiserId)


@router.get("/live-plan")
def live_plan(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    refresh: bool = Query(False, description="true 时跳过 60s 进程缓存"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """直播追投页签计划头：直连 uni_promotion/list，60s 进程内缓存。

    计划状态展示不采用 ad_info.status 映射，统一由 live_status_service.resolve_session
    的在播判定决定：真正在播 → 投放中，其余 → 已暂停。
    """
    _assert_scope(db, user, advertiserId)
    live = _live_state(db, advertiserId)
    cached = _LIVE_PLAN_CACHE.get(advertiserId)
    if not refresh and cached and time.time() - cached["ts"] < 60:
        return _with_live(cached["data"], live)

    source = get_metrics_source(db)
    try:
        plans, plans_ts = live_plan_edit_service.load_plans(
            db, advertiserId, refresh=refresh
        )
    except live_plan_edit_service.LivePlanEditError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    if not plans:
        data = {
            "plan": None,
            "message": "当前无直播全域计划",
            **read_meta(None, has_data=False),
        }
        _LIVE_PLAN_CACHE[advertiserId] = {"ts": time.time(), "data": data}
        return _with_live(data, live)

    plan = next((item for item in plans if item.get("status") == "DELIVERY_OK"), plans[0])

    room = {"roomMaterialId": "", "anchorName": "", "avatar": ""}
    room_cached = _ROOM_MATERIAL_CACHE.get(advertiserId)
    if room_cached and time.time() - room_cached["ts"] < 300:
        room = room_cached["data"]
    elif plan.get("planId"):
        room_result = source.fetch_room_material(advertiserId, plan["planId"])
        if room_result.get("status") == SourceStatus.OK:
            room = room_result.get("data") or room
            _ROOM_MATERIAL_CACHE[advertiserId] = {"ts": time.time(), "data": room}
    # 画面素材 ID 以人工核对映射为准：接口返回与映射不一致时覆盖并记录差异。
    room = {
        **room,
        "roomMaterialId": screen_material_service.apply_mapping(
            advertiserId, room.get("roomMaterialId")
        ),
    }

    data = {
        "plan": {
            "planId": plan.get("planId") or "",
            "name": plan.get("name") or "",
            "budget": plan.get("budget"),
            "roiGoal": plan.get("roiGoal"),
            "status": plan.get("status") or "",
            "statusLabel": plan.get("statusLabel") or "",
            "statusType": plan.get("statusType") or "info",
            "inDelivery": plan.get("status") == "DELIVERY_OK",
            "platformStatus": plan.get("status") or "",
            "platformStatusLabel": plan.get("statusLabel") or "",
            "modifyTime": plan.get("modifyTime") or "",
        },
        "room": room,
        "fetchedAt": int(time.time() * 1000),
        **read_meta(
            datetime.fromtimestamp(plans_ts, timezone.utc).replace(tzinfo=None),
            has_data=True,
        ),
        # 预算/ROI 编辑约束来自官方接口字段说明，前端不硬编码
        "editable": live_plan_edit_service.EDIT_CONSTRAINTS,
    }
    _LIVE_PLAN_CACHE[advertiserId] = {"ts": time.time(), "data": data}
    return _with_live(data, live)


@router.post("/live-plan/update")
def update_live_plan(
    payload: LivePlanUpdateRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """修改直播主计划的日预算 / ROI 目标（真写平台，失败原样透出平台信息）。"""
    _assert_scope(db, user, payload.advertiserId)
    try:
        result = live_plan_edit_service.update_plan(db, user, payload, ip=client_ip(request))
    except live_plan_edit_service.LivePlanEditError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    # 计划头缓存立即失效，避免页面继续显示修改前的值
    _LIVE_PLAN_CACHE.pop(payload.advertiserId, None)
    return result


@router.get("/live-plan/speed-state")
def live_plan_speed_state(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    planId: str = Query(default="", description="直播主计划 ID，留空取当前在投计划"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """一键调速状态：起量读平台，控量读本地记账（平台无控量查询接口）。"""
    try:
        return live_speed_service.get_state(db, user, advertiserId, planId)
    except live_speed_service.LiveSpeedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())


@router.post("/live-plan/smart-boost")
def live_plan_smart_boost(
    payload: LiveSpeedBoostRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """一键起量：探索目标固定直播间购买，预算 >100 且低于计划预算，时长 0.5~24h。"""
    try:
        result = live_speed_service.create_boost(db, user, payload, ip=client_ip(request))
    except live_speed_service.LiveSpeedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    control_task_snapshot_service.invalidate(payload.advertiserId)
    return result


@router.post("/live-plan/smart-boost/stop")
def live_plan_smart_boost_stop(
    payload: LiveSpeedStopRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """结束该计划进行中的一键起量任务（平台真实状态为准）。"""
    try:
        result = live_speed_service.end_boost(db, user, payload, ip=client_ip(request))
    except live_speed_service.LiveSpeedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    control_task_snapshot_service.invalidate(payload.advertiserId)
    return result


@router.post("/live-plan/smart-control")
def live_plan_smart_control(
    payload: LiveSpeedControlRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """一键控量：只有预算，时长平台固定 0.5 小时；与起量互斥。"""
    try:
        result = live_speed_service.create_control(db, user, payload, ip=client_ip(request))
    except live_speed_service.LiveSpeedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    control_task_snapshot_service.invalidate(payload.advertiserId)
    return result


@router.post("/live-plan/smart-control/mark")
def live_plan_smart_control_mark(
    payload: LiveSpeedControlRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """手动标记「正在控量」：平台没有控量查询接口，只能本地 0.5 小时记账。"""
    try:
        result = live_speed_service.mark_control(db, user, payload, ip=client_ip(request))
    except live_speed_service.LiveSpeedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    control_task_snapshot_service.invalidate(payload.advertiserId)
    return result


@router.post("/live-plan/smart-control/stop")
def live_plan_smart_control_stop(
    payload: LiveSpeedStopRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """暂停该计划进行中的一键控量：直连平台，本地记录只用于状态展示。"""
    try:
        result = live_speed_service.stop_control(db, user, payload, ip=client_ip(request))
    except live_speed_service.LiveSpeedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())
    control_task_snapshot_service.invalidate(payload.advertiserId)
    return result


@router.post("/preview")
def preview(
    payload: BatchPreviewRequest,
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    _assert_scope(db, user, payload.advertiserId)
    try:
        return batch_service.build_preview(
            db, payload.advertiserId, payload.planIds, payload.actionType, payload.value
        )
    except batch_service.BatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/execute")
def execute(
    payload: BatchExecuteRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    _assert_scope(db, user, payload.advertiserId)
    try:
        job = batch_service.create_job(
            db,
            user,
            payload.advertiserId,
            payload.planIds,
            payload.actionType,
            payload.value,
            payload.autoRollback,
            client_ip(request),
        )
    except batch_service.BatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    background_tasks.add_task(batch_service.run_job, job.id)
    return batch_service.serialize_job(job)


@router.post("/boost/preview")
def boost_preview(
    payload: BoostPreviewRequest,
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    _assert_scope(db, user, payload.advertiserId)
    try:
        return boost_service.build_preview(db, payload)
    except batch_service.BatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/boost/execute")
def boost_execute(
    payload: BoostExecuteRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    _assert_scope(db, user, payload.advertiserId)
    try:
        job, created = boost_service.create_job(
            db, user, payload, payload.autoRollback, client_ip(request)
        )
    except batch_service.BatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    # 幂等命中已有批次时不再重排执行，避免千川侧建出第二条任务
    if created:
        background_tasks.add_task(batch_service.run_job, job.id)
        control_task_snapshot_service.invalidate(payload.advertiserId)
    return batch_service.serialize_job(job)


@router.get("/boost/requests/{request_id}")
def boost_request_status(
    request_id: str,
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """按提交幂等键回查：前端超时后用它可以区分「已受理」和「失败」。"""
    job = boost_service.find_job_by_request(db, request_id)
    return {"job": batch_service.serialize_job(job) if job else None}


@router.get("/big-event-windows")
def list_big_event_windows(
    advertiserId: str = Query(default=""),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """大场活动日期窗口列表：命中窗口的日期自动追投只 add、不建任务。"""
    stmt = select(LiveBigEventWindow).order_by(LiveBigEventWindow.start_date.desc())
    if advertiserId:
        _assert_scope(db, user, advertiserId)
        stmt = stmt.where(
            (LiveBigEventWindow.advertiser_id == "")
            | (LiveBigEventWindow.advertiser_id == advertiserId)
        )
    rows = db.scalars(stmt).all()
    return {"items": [auto_boost_service.serialize_window(row) for row in rows]}


@router.post("/big-event-windows")
def create_big_event_window(
    payload: BigEventWindowRequest,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    if payload.startDate > payload.endDate:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")
    if payload.advertiserId:
        _assert_scope(db, user, payload.advertiserId)
    row = LiveBigEventWindow(
        advertiser_id=payload.advertiserId,
        start_date=payload.startDate,
        end_date=payload.endDate,
        remark=payload.remark,
        enabled=payload.enabled,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return auto_boost_service.serialize_window(row)


@router.put("/big-event-windows/{window_id}")
def update_big_event_window(
    window_id: int,
    payload: BigEventWindowRequest,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    row = db.get(LiveBigEventWindow, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="大场活动窗口不存在")
    if payload.startDate > payload.endDate:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")
    if payload.advertiserId:
        _assert_scope(db, user, payload.advertiserId)
    row.advertiser_id = payload.advertiserId
    row.start_date = payload.startDate
    row.end_date = payload.endDate
    row.remark = payload.remark
    row.enabled = payload.enabled
    db.commit()
    db.refresh(row)
    return auto_boost_service.serialize_window(row)


@router.delete("/big-event-windows/{window_id}")
def delete_big_event_window(
    window_id: int,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    row = db.get(LiveBigEventWindow, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="大场活动窗口不存在")
    db.delete(row)
    db.commit()
    return {"ok": True, "id": window_id}


@router.get("/boost/candidates")
def list_boost_candidates(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    keyword: str = Query("", description="素材名称 / 素材 ID"),
    startDate: str = Query("", description="首次观测日期起（YYYY-MM-DD）"),
    endDate: str = Query("", description="首次观测日期止（YYYY-MM-DD）"),
    tagId: str = Query("", description="本地标签 ID"),
    sort: str = Query("settle_desc", description="settle_desc / settle_asc"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=50),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """追投候选：只返回「直播计划 + 自提 + 审核通过 + 全域在投」的视频素材。"""
    _assert_scope(db, user, advertiserId)
    return material_pool_service.boost_candidates(
        db,
        advertiserId,
        keyword=keyword,
        start_date=startDate,
        end_date=endDate,
        tag_id=tagId,
        sort=sort,
        page=page,
        page_size=pageSize,
    )


@router.get("/live-library")
def live_material_library(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    keyword: str = Query("", description="素材 ID / 素材名（精确命中 ID 时只返回该条）"),
    tagId: str = Query("", description="本地标签 ID，多个用英文逗号分隔（命中任一即保留）"),
    sort: str = Query("", description="排序字段：create_time 按创建时间，空=按今日消耗"),
    order: str = Query("desc", description="create_time 的排序方向：asc / desc"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=50),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """直播计划全量可追投素材库（非本场报表）：自提 + 全域在投 + 排除审核未通过。

    排序在服务端完成：create_time 按「创建时间」固定值（pool_joined_at，回退平台创建时间）
    全量排序后再分页，不会只排当前页；空值固定排在最后。
    """
    _assert_scope(db, user, advertiserId)
    if sort and sort not in ("create_time",):
        raise HTTPException(status_code=400, detail=f"不支持的排序字段：{sort}")
    if str(order or "").lower() not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail=f"不支持的排序方向：{order}")
    return material_pool_service.live_library_page(
        db,
        advertiserId,
        keyword=keyword,
        tag_id=tagId,
        sort=sort,
        order=order,
        page=page,
        page_size=pageSize,
    )


@router.get("/material-tags")
def list_material_tags(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """本地素材标签库：千川无自定义标签接口，这里是唯一事实源（不与后台标签同步）。"""
    _assert_scope(db, user, advertiserId)
    return {"items": material_tag_service.list_tags(db, advertiserId)}


@router.get("/material-tags/by-material")
def list_material_tags_by_material(
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    materialIds: str = Query("", description="素材 ID，多个用英文逗号分隔"),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """按素材批量回读本地标签，供素材表「标签」列展示当前绑定结果。"""
    _assert_scope(db, user, advertiserId)
    ids = [part.strip() for part in str(materialIds or "").split(",") if part.strip()]
    return {"items": material_tag_service.tags_by_material(db, advertiserId, ids)}


@router.post("/material-tags")
def create_material_tag(
    payload: MaterialTagCreateRequest,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """新建标签。刻意不提供改名接口：标签确定后只能删除重建。"""
    _assert_scope(db, user, payload.advertiserId)
    try:
        return material_tag_service.create_tag(
            db, payload.advertiserId, payload.name, user.username or str(user.id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/material-tags/{tag_id}")
def delete_material_tag(
    tag_id: int,
    advertiserId: str = Query(..., description="千川投放账户 ID"),
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """删除标签并清除全部绑定（改标签名的唯一方式：删了重建）。"""
    _assert_scope(db, user, advertiserId)
    try:
        material_tag_service.delete_tag(db, advertiserId, tag_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "id": tag_id}


@router.post("/material-tags/bind")
def bind_material_tags(
    payload: MaterialTagBindRequest,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """给素材添加标签（幂等）。素材与标签只有添加/移除，没有修改语义。"""
    _assert_scope(db, user, payload.advertiserId)
    try:
        return material_tag_service.bind(
            db, payload.advertiserId, payload.materialIds, payload.tagIds
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/material-tags/unbind")
def unbind_material_tags(
    payload: MaterialTagBindRequest,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """移除素材上的标签。"""
    _assert_scope(db, user, payload.advertiserId)
    return material_tag_service.unbind(
        db, payload.advertiserId, payload.materialIds, payload.tagIds
    )


@router.get("/auto-boost/settings")
def get_auto_boost_settings(
    advertiserId: str = "",
    scenario: str = "NEW_MATERIAL",
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """某账户某场景的生效自动追投规则。

    source 说明当前用的是哪一层：
      account        该账户自己的配置
      custom         该账户没配，用的是改过的全局配置
      global_default 该账户没配，全局也是出厂默认
    """
    if advertiserId:
        _assert_scope(db, user, advertiserId)
    try:
        data = boost_config_service.effective(db, advertiserId, scenario)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data["scenarios"] = boost_config_service.list_scenarios()
    return data


@router.put("/auto-boost/settings")
def update_auto_boost_settings(
    payload: AutoBoostSettingsUpdate,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """改某账户（advertiserId 留空=全局）某场景的规则；落审计并返回 changed。"""
    advertiser_id = str(payload.advertiserId or "")
    if advertiser_id:
        _assert_scope(db, user, advertiser_id)
    body = payload.model_dump(exclude={"advertiserId", "scenario"})
    try:
        data = boost_config_service.update(
            db, advertiser_id, payload.scenario, body, user.username or str(user.id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "advertiserId": data["advertiserId"],
        "scenario": data["scenario"],
        "source": data["source"],
        "settings": data["settings"],
        "changed": data["changed"],
    }


@router.get("/auto-boost/stock-runs")
def list_stock_boost_runs(
    advertiserId: str = "",
    scenario: str = "",
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """存量素材筛选追投的执行流水（按 账户+计划+本场起点 一场一条）。"""
    if advertiserId:
        _assert_scope(db, user, advertiserId)
    return {
        "items": stock_boost_service.runs(
            db, limit, advertiser_id=advertiserId or None, scenario=scenario or None
        )
    }


@router.get("/auto-boost/audits")
def list_auto_boost_audits(
    advertiserId: str | None = None,
    scenario: str = "",
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """规则变更审计（带场景/账户维度，倒序）。"""
    if advertiserId:
        _assert_scope(db, user, advertiserId)
    return {
        "items": boost_config_service.list_audits(
            db, limit, scenario=scenario or None, advertiser_id=advertiserId
        )
    }


@router.get("/auto-boost/events")
def list_auto_boost_events(
    advertiserId: str = "",
    planId: str = "",
    scenario: str = "",
    action: str = "",
    startDate: str = "",
    endDate: str = "",
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=10, ge=1, le=200),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """判定流水（按场景区分），用于前端解释「为什么没追投」。

    支持北京时间日期区间筛选与分页（默认每页 10 条，与素材库一致）。
    """
    if advertiserId:
        _assert_scope(db, user, advertiserId)
    start_utc, end_utc = _utc_window(startDate, endDate)
    conditions = []
    if advertiserId:
        conditions.append(LiveAutoBoostEvent.advertiser_id == advertiserId)
    if planId:
        conditions.append(LiveAutoBoostEvent.plan_id == planId)
    if scenario:
        conditions.append(LiveAutoBoostEvent.scenario == scenario)
    if action:
        conditions.append(LiveAutoBoostEvent.action == action)
    if start_utc is not None:
        conditions.append(LiveAutoBoostEvent.created_at >= start_utc)
    if end_utc is not None:
        conditions.append(LiveAutoBoostEvent.created_at < end_utc)
    total = int(
        db.scalar(select(func.count(LiveAutoBoostEvent.id)).where(*conditions)) or 0
    )
    stmt = (
        select(LiveAutoBoostEvent)
        .where(*conditions)
        .order_by(LiveAutoBoostEvent.id.desc())
        .offset((page - 1) * pageSize)
        .limit(pageSize)
    )
    rows = db.scalars(stmt).all()
    return {
        "total": total,
        "page": page,
        "pageSize": pageSize,
        "items": [
            {
                "id": row.id,
                "advertiserId": row.advertiser_id,
                "scenario": row.scenario,
                "planId": row.plan_id,
                "statDate": row.stat_date.isoformat() if row.stat_date else None,
                "sessionStartAt": row.session_start_at or "",
                "action": row.action,
                "decision": row.decision,
                "reasonCode": row.reason_code,
                "reason": row.reason or "",
                "ruleTier": row.rule_tier or "",
                "ruleCondition": row.rule_condition or "",
                "sessionRoi": row.session_roi,
                "targetRoi": row.target_roi,
                "roiRatio": row.roi_ratio,
                "thresholdRoi": row.threshold_roi,
                "roiSource": row.roi_source or "",
                "materialIds": json.loads(row.material_ids or "[]"),
                "materialCount": row.material_count,
                "taskId": row.task_id or "",
                "budget": row.budget,
                "durationHours": row.duration_hours,
                "cost": row.cost,
                "orderCount": row.order_count,
                "realExecute": bool(row.real_execute),
                "ok": bool(row.ok),
                "code": row.code,
                "message": row.message or "",
                "createdAt": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/auto-stop/settings")
def get_auto_stop_settings(
    advertiserId: str = "",
    rule: str = boost_config_service.STOP_SESSION_LOW_ROI,
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """自动停投规则（与自动追投并列的能力域，按规则条目组织）。"""
    if advertiserId:
        _assert_scope(db, user, advertiserId)
    try:
        data = boost_config_service.effective(db, advertiserId, rule)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data["scenarios"] = boost_config_service.list_scenarios(domain="STOP")
    return data


@router.put("/auto-stop/settings")
def update_auto_stop_settings(
    payload: AutoBoostSettingsUpdate,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """改某账户（advertiserId 留空=全局）的停投规则；落审计并返回 changed。"""
    advertiser_id = str(payload.advertiserId or "")
    if advertiser_id:
        _assert_scope(db, user, advertiser_id)
    rule = str(getattr(payload, "rule", "") or "").strip()
    if not rule:
        scenario = str(payload.scenario or "")
        rule = scenario if scenario.startswith("STOP_") else boost_config_service.STOP_SESSION_LOW_ROI
    body = payload.model_dump(exclude={"advertiserId", "scenario", "rule"})
    try:
        data = boost_config_service.update(
            db, advertiser_id, rule, body, user.username or str(user.id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "advertiserId": data["advertiserId"],
        "scenario": data["scenario"],
        "source": data["source"],
        "settings": data["settings"],
        "changed": data["changed"],
    }


@router.get("/auto-stop/runs")
def list_auto_stop_runs(
    advertiserId: str = "",
    rule: str = "",
    status: str = "",
    startDate: str = "",
    endDate: str = "",
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=10, ge=1, le=200),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """停投执行流水：一个 账户+计划+本场+规则+判定节点 一条，逐任务记结果。

    支持北京时间日期区间筛选与分页（默认每页 10 条，与素材库一致）。
    """
    if advertiserId:
        _assert_scope(db, user, advertiserId)
    start_utc, end_utc = _utc_window(startDate, endDate)
    return auto_stop_service.runs(
        db,
        advertiser_id=advertiserId or None,
        rule=rule or None,
        status=status or None,
        start=start_utc,
        end=end_utc,
        page=page,
        page_size=pageSize,
    )


class _ControlTasksUnavailable(Exception):
    """调控任务上游取数失败：接口降级返回（partial=true），不抛 5xx。

    为什么不再 502：上游失败时返回的是「未知」而不是「没有任务」，
    抛 5xx 会让响应体丢掉 partial/messages，前端只能把未知当空列表处理。
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _degraded_control_tasks(reason: str) -> dict:
    """取数失败时的降级载荷：字段与正常响应同构，partial 恒为 True。"""
    return {
        "enabled": False,
        "reason": reason,
        "total": 0,
        "activeCount": 0,
        "items": [],
        "pausedTaskIds": [],
        "removedMaterialIds": [],
        "partial": True,
        "messages": [reason] if reason else [],
        "cached": False,
        "stale": False,
    }


def _load_control_tasks_payload(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    marketing_goal: str,
    scene: str,
    active_only: bool,
) -> dict:
    """从千川拉调控任务并整理成接口载荷（同步/后台刷新共用）。"""
    source = get_metrics_source(db)
    result = source.fetch_control_tasks(
        advertiser_id,
        plan_id,
        marketing_goal or "LIVE_PROM_GOODS",
        scene or "",
        include_inactive=not active_only,
    )
    if result["status"] not in (SourceStatus.OK, SourceStatus.EMPTY):
        raise _ControlTasksUnavailable(
            result.get("message") or "调控任务拉取失败"
        )
    data = result.get("data") or {}
    items = data.get("items") or []
    # 仅「近 7 天 + 全部调控中」的全量口径才能判断暂停来源与「已从任务移除」；
    # 只查在投任务时会把暂停/结束任务里的素材误判成已移除。
    paused_ids: list[str] = []
    removed_ids: list[str] = []
    if not active_only:
        task_ids = {str(item.get("taskId") or "") for item in items}
        paused_ids = sorted(
            control_task_edit_service.paused_task_ids(db, advertiser_id) & task_ids
        )
        removed_ids = control_task_edit_service.sync_material_snapshots(
            db, advertiser_id, plan_id, items
        )
    return {
        "enabled": True,
        "total": len(items),
        "activeCount": data.get("activeCount") or 0,
        "items": items,
        "pausedTaskIds": paused_ids,
        "removedMaterialIds": removed_ids,
        "message": result.get("message") or "",
        # 分页/单场景拉取失败时 items 不完整：前端必须按 partial=true 提示「结果可能不全」，
        # 不能据此判断任务已消失（用于「已从任务移除」判定时也一样）
        "partial": bool(data.get("partial")),
        "messages": data.get("messages") or [],
    }


def _load_control_tasks_payload_bg(
    advertiser_id: str, plan_id: str, marketing_goal: str, scene: str, active_only: bool
) -> dict:
    """后台刷新用：独立 Session，避免复用已关闭的请求会话。"""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        return _load_control_tasks_payload(
            db, advertiser_id, plan_id, marketing_goal, scene, active_only
        )
    finally:
        db.close()


@router.get("/control-tasks")
def control_tasks(
    advertiserId: str,
    planId: str,
    marketingGoal: str = Query(default=""),
    scene: str = "",
    activeOnly: bool = False,
    refresh: bool = Query(default=False, description="true=跳过快照强制回源（手动刷新）"),
    user: User = Depends(require_permission(Perm.PLAN_VIEW)),
    db: Session = Depends(get_db),
):
    """计划下已创建的调控任务（近 7 天 + 全部调控中）。

    scene 官方仅支持 MATERIAL_ADD_BUDGET / SMART_BOOST，不传则两类都查。
    保留近 7 天：本接口被素材榜/批量页用于识别「已调控结束」，需要非在投任务。

    读快照（TTL 60 秒）：切页先拿到上次结果（cached=true），过期时仍先返回旧快照
    （stale=true）并后台刷新；refresh=true 绕过快照同步回源。

    上游取数失败不抛 5xx：降级返回 enabled=false + partial=true + messages，
    保证响应体始终带 partial，前端才能区分「未知」与「没有任务」（D27）。
    """
    _assert_scope(db, user, advertiserId)
    if not planId:
        raise HTTPException(status_code=400, detail="缺少计划 ID")
    if settings.data_source.lower() != "qianchuan":
        return {
            "enabled": False,
            "reason": "当前为 mock 数据源，没有真实调控任务",
            "total": 0,
            "activeCount": 0,
            "items": [],
            "pausedTaskIds": [],
            "removedMaterialIds": [],
            "partial": False,
            "messages": [],
            "cached": False,
            "stale": False,
        }

    cache_key = control_task_snapshot_service.cache_key(
        advertiserId, planId, marketingGoal, scene, activeOnly
    )
    if not refresh:
        entry = control_task_snapshot_service.get(cache_key)
        if entry is not None:
            if control_task_snapshot_service.is_stale(entry):
                control_task_snapshot_service.refresh_async(
                    cache_key,
                    lambda: _load_control_tasks_payload_bg(
                        advertiserId, planId, marketingGoal, scene, activeOnly
                    ),
                )
            # 老快照可能没有 partial/messages：补默认值，保证响应字段恒在
            return {
                "partial": False,
                "messages": [],
                **entry["payload"],
                **control_task_snapshot_service.meta(entry),
            }

    try:
        payload = _load_control_tasks_payload(
            db, advertiserId, planId, marketingGoal, scene, activeOnly
        )
    except _ControlTasksUnavailable as exc:
        # 上游失败降级为 200：响应里始终带 partial/messages，前端能区分「未知」与「没有任务」
        return _degraded_control_tasks(exc.message)
    control_task_snapshot_service.put(cache_key, payload)
    return {
        **payload,
        "cached": False,
        "stale": False,
        "cachedAt": datetime.now(timezone.utc)
        .replace(tzinfo=None)
        .isoformat(timespec="seconds"),
        "cacheAgeSeconds": 0,
        "cacheTtlSeconds": int(control_task_snapshot_service.CACHE_TTL_SECONDS),
    }


@router.get("/jobs")
def jobs(
    page: int = 1,
    pageSize: int = 20,
    user: User = Depends(require_permission(Perm.AUDIT_VIEW)),
    db: Session = Depends(get_db),
):
    ids = get_visible_advertiser_ids(db, user)
    if not ids:
        return {"total": 0, "page": page, "pageSize": pageSize, "items": []}
    return batch_service.list_jobs(db, ids, page, pageSize)


@router.get("/jobs/{job_no}")
def job_detail(
    job_no: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    job = batch_service.get_job(db, job_no)
    if job is None:
        raise HTTPException(status_code=404, detail="批次不存在")
    _assert_scope(db, user, job.advertiser_id)
    return batch_service.serialize_job(job)


@router.post("/jobs/{job_no}/abort")
def abort(
    job_no: str,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    try:
        job = batch_service.request_abort(db, job_no, user, client_ip(request))
    except batch_service.BatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return batch_service.serialize_job(job)


@router.post("/jobs/{job_no}/rollback")
def rollback(
    job_no: str,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    try:
        job = batch_service.rollback_job(db, job_no, user, client_ip(request))
    except batch_service.BatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return batch_service.serialize_job(job)
