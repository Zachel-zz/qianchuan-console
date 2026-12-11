import json

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.ops import AuditLog
from app.models.rbac import User

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("/logs")
def logs(
    page: int = 1,
    pageSize: int = 20,
    action: str = "",
    username: str = "",
    user: User = Depends(require_permission(Perm.AUDIT_VIEW)),
    db: Session = Depends(get_db),
):
    query = select(AuditLog)
    if user.role.code != "admin":
        query = query.where(AuditLog.user_id == user.id)
    if action:
        query = query.where(AuditLog.action.like(f"%{action}%"))
    if username:
        query = query.where(AuditLog.username.like(f"%{username}%"))

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(AuditLog.id.desc()).offset((page - 1) * pageSize).limit(pageSize)
    ).all()
    items = []
    for row in rows:
        try:
            detail = json.loads(row.detail_json or "{}")
        except json.JSONDecodeError:
            detail = {"raw": row.detail_json}
        items.append(
            {
                "id": row.id,
                "username": row.username,
                "action": row.action,
                "resourceType": row.resource_type,
                "resourceId": row.resource_id,
                "detail": detail,
                "result": row.result,
                "ip": row.ip,
                "createdAt": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return {"total": int(total), "page": page, "pageSize": pageSize, "items": items}
