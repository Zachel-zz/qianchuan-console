"""操作审计：只追加，不修改。"""
import json

from sqlalchemy.orm import Session

from app.models.ops import AuditLog
from app.models.rbac import User


def write_audit(
    db: Session,
    user: User | None,
    action: str,
    resource_type: str = "",
    resource_id: str = "",
    detail: dict | None = None,
    result: str = "success",
    ip: str = "",
    commit: bool = True,
) -> AuditLog:
    log = AuditLog(
        user_id=user.id if user else None,
        username=user.username if user else "system",
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        detail_json=json.dumps(detail or {}, ensure_ascii=False, default=str),
        result=result,
        ip=ip,
    )
    db.add(log)
    if commit:
        db.commit()
    return log
