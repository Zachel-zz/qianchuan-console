from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_current_user, permission_codes
from app.core.clock import utcnow
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.rbac import User
from app.schemas import ChangePasswordRequest, LoginRequest
from app.services.audit_service import write_audit

router = APIRouter(prefix="/auth", tags=["auth"])


def serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "name": user.name,
        "roleCode": user.role.code,
        "roleName": user.role.name,
        "dataScope": user.data_scope,
        "mustChangePassword": user.must_change_password,
        "permissions": permission_codes(user),
    }


@router.post("/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    user = db.scalars(select(User).where(User.username == payload.username)).first()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    if user.status != "active":
        raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")

    user.last_login_at = utcnow()
    db.commit()
    write_audit(
        db, user, action="auth.login", resource_type="user", resource_id=str(user.id),
        detail={"username": user.username}, ip=client_ip(request),
    )
    token = create_access_token(str(user.id), {"role": user.role.code})
    return {"token": token, "user": serialize_user(user)}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return serialize_user(user)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.oldPassword, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    user.password_hash = hash_password(payload.newPassword)
    user.must_change_password = False
    db.commit()
    write_audit(
        db, user, action="auth.change_password", resource_type="user",
        resource_id=str(user.id), ip=client_ip(request),
    )
    return {"message": "密码已更新"}
