"""全站统一刷新接口：账户 + 日期区间 + 数据域 → 后台回源任务。

数据域：
- product：商品库（计划商品整体）
- material：素材库（推直播 / 推商品视频素材）
- plan / account：账户与计划指标（dashboard / 计划分析共用一次 sync_date）
"""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.services.product_catalog_service import (
    REFRESH_DOMAINS,
    cancel_catalog_refresh,
    get_catalog_refresh,
    start_catalog_refresh,
)
from app.services.scope_service import get_visible_advertiser_ids

router = APIRouter(prefix="/refresh", tags=["refresh"])


class RefreshPayload(BaseModel):
    advertiserIds: str | None = None
    startDate: date
    endDate: date
    domains: list[str] = Field(default_factory=list)


def _resolve(db: Session, user: User, advertiser_ids: str | None) -> list[str]:
    visible = get_visible_advertiser_ids(db, user)
    if not advertiser_ids or advertiser_ids == "all":
        return visible
    wanted = [item.strip() for item in advertiser_ids.split(",") if item.strip()]
    if any(item not in visible for item in wanted):
        raise HTTPException(status_code=403, detail="包含无权限的账户")
    return wanted


@router.post("")
def start_refresh(
    payload: RefreshPayload,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
    db: Session = Depends(get_db),
):
    ids = _resolve(db, user, payload.advertiserIds)
    domains = [item for item in payload.domains if item in REFRESH_DOMAINS]
    try:
        return start_catalog_refresh(ids, payload.startDate, payload.endDate, domains)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{task_id}")
def refresh_status(
    task_id: str,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
):
    task = get_catalog_refresh(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="刷新任务不存在或已过期")
    return task


@router.post("/{task_id}/cancel")
def refresh_cancel(
    task_id: str,
    user: User = Depends(require_permission(Perm.DASHBOARD_VIEW)),
):
    task = cancel_catalog_refresh(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="刷新任务不存在或已过期")
    return task
