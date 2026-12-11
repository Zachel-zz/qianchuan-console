"""人群定向候选数据代理：前端只调这些接口，不直连平台。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.advertising import Advertiser
from app.models.rbac import User
from app.services import audience_option_service
from app.services.scope_service import get_visible_advertiser_ids

router = APIRouter(prefix="/audience", tags=["audience"])


def _resolve_advertiser(db: Session, user: User, advertiser_id: str | None) -> str:
    visible = get_visible_advertiser_ids(db, user)
    if advertiser_id:
        if advertiser_id not in visible:
            raise HTTPException(status_code=403, detail="无该账户数据权限")
        return advertiser_id
    row = db.scalars(
        select(Advertiser)
        .where(Advertiser.advertiser_id.in_(visible), Advertiser.auth_status == "authorized")
        .order_by(Advertiser.id)
    ).first()
    if not row:
        raise HTTPException(status_code=400, detail="没有可用的已授权账户")
    return row.advertiser_id


@router.get("/regions/cities")
def region_cities(
    advertiserId: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
):
    """全部城市（含所属省份 code/name），供前端城市等级映射落到具体 code。"""
    adv = _resolve_advertiser(db, user, advertiserId)
    try:
        return audience_option_service.list_cities(db, adv)
    except audience_option_service.AudienceOptionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/regions")
def regions(
    parentCode: str = Query("CN", description="父级行政编码，CN 为根，逐级传上一级的 code"),
    advertiserId: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
):
    """按父级 code 拉下一级行政区划，返回平台原始 code/name/level。"""
    adv = _resolve_advertiser(db, user, advertiserId)
    try:
        return audience_option_service.list_regions(db, parentCode, adv)
    except audience_option_service.AudienceOptionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/aweme-categories")
def aweme_categories(
    advertiserId: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
):
    """抖音达人三级类目树，节点为 id/name/children。"""
    adv = _resolve_advertiser(db, user, advertiserId)
    try:
        return audience_option_service.get_categories(db, adv)
    except audience_option_service.AudienceOptionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/aweme-authors/search")
def aweme_authors_search(
    keyword: str = Query(..., min_length=1, description="达人搜索词"),
    advertiserId: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
):
    """按关键词搜索抖音达人，返回 labelId/authorName/avatar/categoryName/fansCount。"""
    adv = _resolve_advertiser(db, user, advertiserId)
    try:
        return audience_option_service.search_authors(db, adv, keyword)
    except audience_option_service.AudienceOptionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/aweme-authors/recommend")
def aweme_authors_recommend(
    categoryId: int = Query(..., description="抖音类目 id，一/二/三级均可"),
    advertiserId: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(Perm.BATCH_PREVIEW)),
):
    """按类目取推荐达人。"""
    adv = _resolve_advertiser(db, user, advertiserId)
    try:
        return audience_option_service.recommend_authors(db, adv, categoryId)
    except audience_option_service.AudienceOptionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
