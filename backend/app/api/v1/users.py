import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_permission
from app.core.permissions import DataScope, Perm, ResourceType
from app.core.security import hash_password
from app.db.session import get_db
from app.models.advertising import Advertiser
from app.models.rbac import Role, User, UserAccountScope
from app.schemas import (
    ResetPasswordRequest,
    UserCreateRequest,
    UserStatusRequest,
    UserUpdateRequest,
)
from app.services.audit_service import write_audit

router = APIRouter(tags=["users"])


def _bindings(db: Session, user_id: int) -> list[str]:
    rows = db.scalars(
        select(UserAccountScope).where(
            UserAccountScope.user_id == user_id,
            UserAccountScope.resource_type == ResourceType.ADVERTISER,
        )
    ).all()
    return [row.resource_id for row in rows]


def _serialize(db: Session, user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "name": user.name,
        "roleCode": user.role.code,
        "roleName": user.role.name,
        "status": user.status,
        "dataScope": user.data_scope,
        "advertiserIds": _bindings(db, user.id),
        "lastLoginAt": user.last_login_at.isoformat() if user.last_login_at else None,
        "createdAt": user.created_at.isoformat() if user.created_at else None,
    }


def _get_role(db: Session, code: str) -> Role:
    role = db.scalars(select(Role).where(Role.code == code)).first()
    if role is None:
        raise HTTPException(status_code=400, detail="角色不存在")
    return role


@router.get("/roles")
def list_roles(
    user: User = Depends(require_permission(Perm.USER_MANAGE)), db: Session = Depends(get_db)
):
    roles = db.scalars(select(Role).order_by(Role.id)).all()
    return [
        {
            "code": role.code,
            "name": role.name,
            "description": role.description,
            "permissions": [item.code for item in role.permissions],
        }
        for role in roles
    ]


@router.get("/users")
def list_users(
    user: User = Depends(require_permission(Perm.USER_MANAGE)), db: Session = Depends(get_db)
):
    users = db.scalars(select(User).order_by(User.id)).all()
    return [_serialize(db, item) for item in users]


@router.post("/users")
def create_user(
    payload: UserCreateRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    if db.scalars(select(User).where(User.username == payload.username)).first():
        raise HTTPException(status_code=400, detail="用户名已存在")
    role = _get_role(db, payload.roleCode)
    if payload.dataScope not in (DataScope.ALL, DataScope.BOUND):
        raise HTTPException(status_code=400, detail="数据范围只能是 all / bound")

    created = User(
        username=payload.username,
        name=payload.name,
        password_hash=hash_password(payload.password),
        role_id=role.id,
        data_scope=payload.dataScope,
        status="active",
        must_change_password=True,
    )
    db.add(created)
    db.flush()
    _replace_bindings(db, created.id, payload.advertiserIds)
    db.commit()
    write_audit(
        db, user, action="user.create", resource_type="user", resource_id=str(created.id),
        detail={"username": created.username, "role": role.code, "dataScope": created.data_scope},
        ip=client_ip(request),
    )
    return _serialize(db, created)


def _replace_bindings(db: Session, user_id: int, advertiser_ids: list[str]) -> None:
    db.execute(delete(UserAccountScope).where(UserAccountScope.user_id == user_id))
    if advertiser_ids:
        valid = set(
            db.scalars(
                select(Advertiser.advertiser_id).where(
                    Advertiser.advertiser_id.in_(advertiser_ids)
                )
            ).all()
        )
        for advertiser_id in valid:
            db.add(
                UserAccountScope(
                    user_id=user_id,
                    resource_type=ResourceType.ADVERTISER,
                    resource_id=advertiser_id,
                )
            )


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target.id == user.id and payload.roleCode and payload.roleCode != target.role.code:
        raise HTTPException(status_code=400, detail="不能修改自己的角色")

    if payload.name:
        target.name = payload.name
    if payload.roleCode:
        target.role_id = _get_role(db, payload.roleCode).id
    if payload.dataScope:
        if payload.dataScope not in (DataScope.ALL, DataScope.BOUND):
            raise HTTPException(status_code=400, detail="数据范围非法")
        target.data_scope = payload.dataScope
    if payload.advertiserIds is not None:
        _replace_bindings(db, target.id, payload.advertiserIds)
    db.commit()
    write_audit(
        db, user, action="user.update", resource_type="user", resource_id=str(target.id),
        detail=payload.model_dump(exclude_none=True), ip=client_ip(request),
    )
    return _serialize(db, target)


@router.post("/users/{user_id}/status")
def change_status(
    user_id: int,
    payload: UserStatusRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if payload.status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="状态非法")
    if target.id == user.id and payload.status == "disabled":
        raise HTTPException(status_code=400, detail="不能停用自己")
    target.status = payload.status
    db.commit()
    write_audit(
        db, user, action="user.status", resource_type="user", resource_id=str(target.id),
        detail={"status": payload.status}, ip=client_ip(request),
    )
    return {"message": "已更新"}


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: int,
    payload: ResetPasswordRequest,
    request: Request,
    user: User = Depends(require_permission(Perm.USER_MANAGE)),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    new_password = payload.password or secrets.token_urlsafe(9)
    target.password_hash = hash_password(new_password)
    target.must_change_password = True
    db.commit()
    write_audit(
        db, user, action="user.reset_password", resource_type="user",
        resource_id=str(target.id), ip=client_ip(request),
    )
    return {"password": new_password}
