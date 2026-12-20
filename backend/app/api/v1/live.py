"""直播盯盘相关接口（多直播间大屏）。

本轮只落后端数据结构，页面下一轮做。
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.v1.dashboard import scoped_ids
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.advertising import Advertiser
from app.models.rbac import User
from app.schemas import (
    ControlTaskEditRequest,
    ControlTaskPoolRestoreRequest,
    ControlTaskStatusRequest,
)
from app.services import (
    control_task_edit_service,
    control_task_snapshot_service,
    live_board_service,
    live_scheduler,
    live_snapshot_service,
    live_status_service,
    today_live_service,
)

router = APIRouter(tags=["dashboard"])
logger = logging.getLogger(__name__)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _raise_edit_error(exc: "control_task_edit_service.ControlTaskEditError") -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.to_detail())


@router.get("/dashboard/live-board")
def get_live_board(
    advertiser_ids: str | None = Query(None, description="all 或逗号分隔的账户 ID"),
    material_sort: str = Query("cost", description="素材排序：cost / roi / settle"),
    material_limit: int = Query(20, ge=1, le=50, description="素材排行条数"),
    refresh: bool = Query(
        False, description="跳过 45 秒整份响应缓存强制重算；10 秒内重复传只回缓存（防叠刷）"
    ),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """一次返回当前所有在播账户的大屏数据。

    口径与千川直播大屏「整场直播」一致（账户级直播全域），缺数据返回 null 并在 missing 里给原因。
    """
    ids = scoped_ids(db, user, advertiser_ids)
    if not ids:
        return {
            "generatedAt": None,
            "liveCount": 0,
            "rooms": [],
            "skipped": [],
            # 与正常返回保持同一组刷新字段，前端不用分支处理
            "refreshedAt": None,
            "nextRefreshAt": None,
            "refreshIntervalSeconds": live_board_service.BOARD_REFRESH_INTERVAL_SECONDS,
            "cooldowns": [],
            "notes": {"reason": "当前账号没有可见的投放账户"},
        }
    return live_board_service.build_board(db, ids, material_sort, material_limit, refresh)


@router.get("/dashboard/live-board/accounts")
def get_live_board_accounts(
    advertiser_ids: str | None = Query(None, description="all 或逗号分隔的账户 ID"),
    refresh: bool = Query(
        False, description="跳过 30 秒缓存；10 秒内重复传只回缓存（防叠刷）"
    ),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """在播账户轻量列表：只查 today_live/room/get + room/detail/get，不建大屏卡片。

    大屏改为「按账户独立刷新」后的入口：先拿账户列表，再按 startAt 顺序逐个请求
    /dashboard/live-board/room，谁先抓完谁先显示。平台失败时保留上次成功列表并标
    stale=true，errors 里带平台 code / message / request_id。
    """
    ids = scoped_ids(db, user, advertiser_ids)
    return today_live_service.live_board_accounts(db, ids, refresh)


@router.get("/dashboard/live-board/room")
def get_live_board_room(
    advertiser_id: str | None = Query(None, description="账户 ID"),
    advertiserId: str | None = Query(None, description="兼容前端驼峰参数名"),
    refresh: bool = Query(
        False, description="跳过 45 秒缓存强制重算；10 秒内重复传只回缓存（防叠刷）"
    ),
    material_sort: str = Query("cost", description="素材排序：cost / roi / settle"),
    material_limit: int = Query(20, ge=1, le=50, description="素材排行条数"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """单账户大屏卡片：与 /live-board 的 rooms[] 同结构，只等待这一个账户。

    每账户 45 秒缓存、10 秒手动刷新节流、画面冷却按账户独立；同一账户并发请求合并为
    一次构建（single-flight），不同账户互不阻塞。非在播账户返回 room=null + reason。

    兼容 `advertiser_id` 与 `advertiserId` 两种参数名：此前前端传驼峰导致 422
    `Field required`，卡片一直「尚未更新」。
    """
    resolved = (advertiser_id or advertiserId or "").strip()
    if not resolved:
        raise HTTPException(status_code=422, detail="缺少账户参数 advertiser_id")
    allowed = scoped_ids(db, user, resolved)
    if resolved not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该账户")
    try:
        return live_board_service.build_room_card(
            db, resolved, material_sort, material_limit, refresh
        )
    except live_board_service.BoardBusyError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/dashboard/live-materials")
def get_live_material_ranking(
    advertiser_ids: str | None = Query(None, description="all 或逗号分隔的账户 ID"),
    material_sort: str = Query("cost", description="素材排序：cost / roi / settle"),
    material_limit: int = Query(30, ge=20, le=100, description="素材排行条数，至少 20 条"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """经营分析内嵌的素材排行：与直播大屏同口径（直播视频素材 + 直播间画面）。"""
    ids = scoped_ids(db, user, advertiser_ids)
    if not ids:
        return {"generatedAt": None, "items": [], "errors": [], "liveAccountCount": 0}
    return live_board_service.build_material_ranking(db, ids, material_sort, material_limit)


@router.get("/dashboard/live-board/new-materials/unknown")
def get_unknown_join_materials(
    advertiser_ids: str | None = Query(None, description="all 或逗号分隔的账户 ID"),
    advertiserId: str | None = Query(
        None,
        description="只统计该账户（优先于 advertiser_ids，传了明细 total 与该账户卡片 unknownJoinCount 同口径）",
    ),
    advertiser_id: str | None = Query(None, description="兼容前端蛇形参数名，等同 advertiserId"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=200),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """「另有 N 条入池时间未知」明细：账户范围内 in_plan 且未拿到入池时间的素材。

    原因按字段判定（不推测）：seen=0 → MATERIAL_GONE；素材状态 DELETED/REJECT/
    AUDIT_FAIL → MATERIAL_INVALID；其余 → REPORT_NO_CREATE_TIME；状态缺失 → UNKNOWN。

    可选 `advertiserId`：传了只统计该账户（无权限返回 403），不传沿用
    `advertiser_ids` 全部可见账户；两参数同时传时以 `advertiserId` 为准。
    """
    target = (advertiserId or advertiser_id or "").strip()
    # advertiserId=all 视为不指定单账户，避免拿 "all" 去等值匹配导致 total 变 0
    single = "" if target.lower() == "all" else target
    ids = scoped_ids(db, user, single or advertiser_ids)
    if not ids:
        return {"total": 0, "page": page, "pageSize": pageSize, "items": []}
    return live_board_service.unknown_join_materials(
        db,
        ids,
        page,
        pageSize,
        # 只有解析出唯一账户时才走单账户等值口径；逗号多值按范围统计
        advertiser_id=single if len(ids) == 1 else None,
    )


@router.get("/dashboard/live-board/tasks")
def get_live_board_tasks(
    advertiser_id: str = Query(..., description="账户 ID"),
    refresh: bool = Query(False, description="true 时跳过 5 分钟缓存强制回源"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """直播大屏二级页：在投调控任务（任务级精确指标 + 素材级近似归属）。"""
    allowed = scoped_ids(db, user, advertiser_id)
    if advertiser_id not in allowed:
        raise HTTPException(status_code=403, detail="无权访问该账户")
    try:
        return live_board_service.build_control_tasks(db, advertiser_id, force=refresh)
    except Exception as exc:  # noqa: BLE001 - 刷新是只读操作，任何异常都不应变成 500
        logger.exception("刷新调控任务面板失败 advertiser_id=%s", advertiser_id)
        return {
            "available": False,
            "reason": f"刷新失败：{exc}",
            "generatedAt": None,
            "cacheHit": False,
            "cacheAgeSeconds": 0,
            "activeCount": 0,
            "materialCount": 0,
            "stats": {},
            "items": [],
            "costWindow": None,
            "costAttribution": {
                "available": False,
                "reason": f"刷新失败：{exc}",
                "checks": {},
                "cells": {},
            },
            "notes": {},
        }


@router.get("/dashboard/live-board/tasks/recoverable")
def get_recoverable_tasks(
    advertiser_id: str = Query(..., description="账户 ID"),
    refresh: bool = Query(False, description="true 时回源平台清理已删除任务"),
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """本系统手动暂停的任务池：默认纯读本地；refresh=true 时回源平台清理已删除任务。"""
    try:
        return control_task_edit_service.get_recoverable_tasks(
            db, user, advertiser_id, refresh
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)


@router.post("/dashboard/live-board/tasks/recoverable/restore")
def restore_recoverable_task(
    payload: ControlTaskPoolRestoreRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """恢复前实时校验；平台已删除/已恢复时移出池并返回说明，不报错。"""
    try:
        result = control_task_edit_service.restore_recoverable_task(
            db,
            user,
            payload.advertiserId,
            payload.adId,
            payload.taskId,
            payload.confirmed,
            _client_ip(request),
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)
    control_task_snapshot_service.invalidate(str(payload.advertiserId))
    return result


@router.delete("/dashboard/live-board/tasks/recoverable/{task_id}")
def delete_recoverable_task(
    task_id: str,
    request: Request,
    advertiser_id: str = Query(..., description="账户 ID"),
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """只删除本地池记录，不对平台任务做任何操作。"""
    try:
        result = control_task_edit_service.delete_recoverable_task(
            db, user, advertiser_id, task_id, _client_ip(request)
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)
    control_task_snapshot_service.invalidate(str(advertiser_id))
    return result


@router.get("/dashboard/live-board/tasks/recoverable/{task_id}/platform-status")
def get_recoverable_task_platform_status(
    task_id: str,
    advertiser_id: str = Query(..., description="账户 ID"),
    ad_id: str = Query("", description="计划 ID（缺省时用池内记录的 plan_id）"),
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """查询可恢复池内任务在平台的实时状态（点击按钮前校验）。"""
    try:
        return control_task_edit_service.get_recoverable_task_platform_status(
            db, user, advertiser_id, task_id, ad_id
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)


@router.get("/dashboard/live-board/session")
def get_live_session(
    advertiser_id: str = Query(..., description="账户 ID"),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """单账户本场起止诊断：状态变更口径 + modify_time 交叉校准 + 最近事件。"""
    allowed = scoped_ids(db, user, advertiser_id)
    if not allowed:
        raise HTTPException(status_code=403, detail="无权访问该账户")
    account = db.query(Advertiser).filter(Advertiser.advertiser_id == advertiser_id).first()
    session = live_status_service.resolve_session(db, advertiser_id)
    return {
        **session,
        "advertiserName": account.name if account else "",
        "deliveryStatus": account.delivery_status if account else "",
        "deliveryStatusLabel": live_status_service.status_label(
            account.delivery_status if account else ""
        ),
        "planModifyTime": account.delivery_modify_time if account else "",
        "probeIntervalSeconds": live_status_service.STATUS_PROBE_INTERVAL_SECONDS,
        # 今日本场消耗/GMV/ROI：平台 today_live 报表拿不到时 available=false，
        # 页面按本地小时快照估算并标注，不用 0 冒充
        "todayPlatformMetrics": today_live_service.metric_status(str(advertiser_id)),
    }


@router.post("/dashboard/live-board/sample")
def trigger_sample(
    advertiser_ids: str | None = Query(None),
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """手动触发一轮 5 分钟快照（调试/补数用，默认也有 300 秒定时采样）。"""
    ids = scoped_ids(db, user, advertiser_ids)
    if not ids:
        raise HTTPException(status_code=400, detail="没有可见账户")
    return live_snapshot_service.capture(db, ids, force=True)


@router.get("/dashboard/live-board/status")
def get_monitor_status(
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    """调度与采样状态 + 在播直播间数。

    liveCount 只读库里 60 秒探测写入的 delivery_status，不触发任何上游请求，
    因此导航上的「正在直播 N 个」不会把探测 / 快照频率改高。
    """
    ids = scoped_ids(db, user, None)
    live_count = 0
    live_ids: set[str] = set()
    if ids:
        live_ids = live_status_service.live_account_ids(db, ids)
        live_count = int(
            db.query(func.count(Advertiser.id))
            .filter(
                Advertiser.status == "active",
                Advertiser.delivery_status == "DELIVERY_OK",
                Advertiser.advertiser_id.in_(ids),
            )
            .scalar()
            or 0
        )
    # 与批量调控计划头同一份在播判定：店铺下拉头像按这份 ID 集合红圈呼吸
    return {
        **live_scheduler.snapshot(),
        "liveCount": live_count,
        "liveAdvertiserIds": sorted(live_ids),
    }


@router.get("/dashboard/live-board/tasks/edit-options")
def get_task_edit_options(
    advertiser_id: str = Query(..., description="账户 ID"),
    ad_id: str = Query(..., description="全域计划 ID"),
    task_id: str = Query(..., description="调控任务 ID"),
    scene: str = Query("", description="任务所属 scene，展开时用于窄查（只查该 scene 的在投任务）"),
    active_only: bool = Query(False, description="已知任务是调控中，只查 PROCESSING"),
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """返回任务当前值、可改字段与约束，供弹窗直接渲染。"""
    try:
        return control_task_edit_service.get_edit_options(
            db, user, advertiser_id, ad_id, task_id, scene=scene, active_only=active_only
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)


@router.patch("/dashboard/live-board/tasks/{task_id}")
def patch_control_task(
    task_id: str,
    payload: ControlTaskEditRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """直接修改调控任务预算/时长/出价/ROI，需 confirmed=true。"""
    if str(payload.taskId) != str(task_id):
        raise HTTPException(status_code=400, detail={"message": "路径与请求体中的任务 ID 不一致"})
    try:
        result = control_task_edit_service.update_task(
            db, user, payload, ip=_client_ip(request)
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)
    live_board_service.invalidate_task_cache(str(payload.advertiserId))
    control_task_snapshot_service.invalidate(str(payload.advertiserId))
    return result


@router.post("/dashboard/live-board/tasks/status")
def post_control_task_status(
    payload: ControlTaskStatusRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.LIVE_TASK_EDIT)),
    db: Session = Depends(get_db),
):
    """批量暂停/恢复/结束/删除调控任务，一次最多 10 条，需 confirmed=true。"""
    try:
        result = control_task_edit_service.update_status(
            db, user, payload, ip=_client_ip(request)
        )
    except control_task_edit_service.ControlTaskEditError as exc:
        _raise_edit_error(exc)
    live_board_service.invalidate_task_cache(str(payload.advertiserId))
    control_task_snapshot_service.invalidate(str(payload.advertiserId))
    return result

