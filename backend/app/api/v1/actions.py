"""动作台账接口（P1-8）：批量调控页「动作台账」tab 的数据接口。

挂在 /api/v1/batch/actions 下，与批量调控同页同权限：
- 列表/字典：batch:preview
- 创建/驳回/完成/效果回填：batch:execute

权限模型（谁能关闭一条动作）当前为「创建人本人 + 管理员」，产品确认后可能调整，
具体判定在 services/action_service._can_close 内，接口层只做透传。
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.schemas import (
    ActionCompleteRequest,
    ActionCreateRequest,
    ActionEffectRequest,
    ActionRejectRequest,
)
from app.services import action_service
from app.services.action_service import ActionError

router = APIRouter(prefix="/batch/actions", tags=["batch-actions"])


def _fail(exc: ActionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("")
def list_actions(
    status: str = Query(default="", description="pending|rejected|completed，留空=全部"),
    advertiserId: str = Query(default="", description="按账户筛选，留空=全部"),
    keyword: str = Query(default="", description="对象/动作/责任人/编号模糊搜索"),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=200),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
    db: Session = Depends(get_db),
):
    """动作台账列表：返回 items + 各状态计数 + 枚举字典（前端不硬编码）。"""
    try:
        return action_service.list_actions(
            db,
            user,
            status=status,
            advertiser_id=advertiserId,
            keyword=keyword,
            page=page,
            page_size=pageSize,
        )
    except ActionError as exc:
        raise _fail(exc)


@router.post("", status_code=201)
def create_action(
    payload: ActionCreateRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """新建动作：五要素缺一不可，缺项直接 400 并列出缺少的要素。"""
    try:
        action = action_service.create_action(db, user, payload, ip=client_ip(request))
    except ActionError as exc:
        raise _fail(exc)
    return action_service.serialize(action, user)


@router.post("/{action_id}/reject")
def reject_action(
    action_id: int,
    payload: ActionRejectRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """驳回动作：必须选原因码，进入负样本。"""
    try:
        action = action_service.reject_action(
            db, user, action_id, reason=payload.reason, note=payload.note, ip=client_ip(request)
        )
    except ActionError as exc:
        raise _fail(exc)
    return action_service.serialize(action, user)


@router.post("/{action_id}/complete")
def complete_action(
    action_id: int,
    payload: ActionCompleteRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """完成动作：记录完成人/时间，并开启 24h 效果观察窗口。"""
    try:
        action = action_service.complete_action(
            db, user, action_id, result=payload.result, ip=client_ip(request)
        )
    except ActionError as exc:
        raise _fail(exc)
    return action_service.serialize(action, user)


@router.post("/{action_id}/effect")
def fill_effect(
    action_id: int,
    payload: ActionEffectRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.BATCH_EXECUTE)),
    db: Session = Depends(get_db),
):
    """效果回填：完成满 24h 才允许，标签为 有效/无效/无法判断。"""
    try:
        action = action_service.fill_effect(
            db, user, action_id, label=payload.label, note=payload.note, ip=client_ip(request)
        )
    except ActionError as exc:
        raise _fail(exc)
    return action_service.serialize(action, user)
