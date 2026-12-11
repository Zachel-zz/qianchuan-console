from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.services.dashboard_service import (
    build_creative_ranking,
    build_creative_trend,
    latest_stat_date,
)
from app.services.scope_service import get_visible_advertiser_ids

router = APIRouter(prefix="/creatives", tags=["creatives"])


def _resolve(db: Session, user: User, advertiser_ids: str | None) -> list[str]:
    visible = get_visible_advertiser_ids(db, user)
    if not advertiser_ids or advertiser_ids == "all":
        return visible
    wanted = [item.strip() for item in advertiser_ids.split(",") if item.strip()]
    if any(item not in visible for item in wanted):
        raise HTTPException(status_code=403, detail="包含无权限的账户")
    return wanted


@router.get("/ranking")
def ranking(
    advertiserIds: str | None = None,
    sortBy: str = "cost",
    promotionScope: str = "live",
    date_value: date | None = Query(default=None, alias="date"),
    limit: int = 20,
    tag: str | None = None,
    user: User = Depends(require_permission(Perm.CREATIVE_VIEW)),
    db: Session = Depends(get_db),
):
    if sortBy not in ("cost", "roi"):
        raise HTTPException(status_code=400, detail="排序字段只支持 cost / roi")
    ids = _resolve(db, user, advertiserIds)
    view = promotionScope if promotionScope in ("live", "product", "total") else "live"
    target = date_value or latest_stat_date(db, ids)
    items = build_creative_ranking(db, ids, target, sortBy, limit, view)
    if tag:
        items = [item for item in items if tag in (item.get("tags") or "").split(",")]
    return {
        "date": target.isoformat(),
        "sortBy": sortBy,
        "promotionScope": view,
        "roiAvailable": True,
        "items": items,
    }


@router.get("/trend")
def trend(
    advertiserId: str,
    creativeId: str,
    days: int = 7,
    user: User = Depends(require_permission(Perm.CREATIVE_VIEW)),
    db: Session = Depends(get_db),
):
    if advertiserId not in get_visible_advertiser_ids(db, user):
        raise HTTPException(status_code=403, detail="无该账户数据权限")
    return {
        "advertiserId": advertiserId,
        "creativeId": creativeId,
        "points": build_creative_trend(db, advertiserId, creativeId, max(1, min(days, 30))),
    }
