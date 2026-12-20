"""品牌管理接口（v2 简化结构）。

权限：读 `brand:view`；画像写 `brand:profile_edit`；品牌/抖音号/主播绑定写 `brand:manage`。
品牌只挂抖音号；千川账号由「千川账号 ↔ 抖音号」关系派生，品牌详情只读展示。

路由顺序：`/aweme-options`、`/aweme-sync`、`/by-advertiser/...` 必须声明在 `/{brand_id}` 之前，
否则会被当成品牌 ID 做整数校验。
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.services import brand_service as svc

router = APIRouter(prefix="/brands", tags=["brands"])

read_user = require_permission(Perm.BRAND_VIEW)
profile_user = require_permission(Perm.BRAND_PROFILE_EDIT)
manage_user = require_permission(Perm.BRAND_MANAGE)


def _http(exc: svc.BrandError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


# ---------------------------------------------------------------------------
# 抖音号同步 / 下拉 / 账户反查（放在 /{brand_id} 之前）
# ---------------------------------------------------------------------------


@router.get("/aweme-options")
def aweme_options(
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    return svc.aweme_options(db, user)


@router.post("/aweme-sync")
def sync_aweme_accounts(
    payload: dict | None = Body(None),
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    # 前端会带 brandId 表示「在品牌详情页触发」，语义仍是全局同步，忽略该字段
    _ = payload
    try:
        return svc.sync_aweme_accounts(db, user)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.get("/by-advertiser/{advertiser_id}")
def brand_by_advertiser(
    advertiser_id: str,
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    return svc.brand_by_advertiser(db, user, advertiser_id)


@router.get("/awemes/{aweme_id}/avatar", include_in_schema=False)
def aweme_avatar(aweme_id: str, db: Session = Depends(get_db)):
    """头像代理：前端 <img> 直接引用，避免抖音签名直链过期裂图。

    不带鉴权是刻意的：<img> 无法附加 Access-Token；只代理 DB 里登记的头像地址。
    """
    try:
        content, media_type = svc.fetch_aweme_avatar(db, aweme_id)
    except svc.BrandError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=21600"},
    )


# ---------------------------------------------------------------------------
# 品牌
# ---------------------------------------------------------------------------


@router.get("")
def list_brands(
    keyword: str = Query("", description="品牌名/编码/抖音号/千川账户"),
    status: str = Query("active", description="active / archived / all"),
    category: str = Query(""),
    profile_status: str = Query("", alias="profileStatus"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_brands(
            db,
            user,
            keyword=keyword,
            status=status,
            category=category,
            profile_status=profile_status,
            page=page,
            page_size=page_size,
        )
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.get("/{brand_id}")
def get_brand(
    brand_id: int,
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.get_brand_detail(db, user, brand_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.post("")
def create_brand(
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.create_brand(db, user, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.patch("/{brand_id}")
def update_brand(
    brand_id: int,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.update_brand(db, user, brand_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.patch("/{brand_id}/profile")
def update_profile(
    brand_id: int,
    payload: dict,
    user: User = Depends(profile_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.update_profile(db, user, brand_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.post("/{brand_id}/archive")
def archive_brand(
    brand_id: int,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.archive_brand(db, user, brand_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc


# ---------------------------------------------------------------------------
# 品牌 ↔ 抖音号
# ---------------------------------------------------------------------------


@router.post("/{brand_id}/awemes")
def bind_aweme(
    brand_id: int,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.bind_aweme(db, user, brand_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.delete("/{brand_id}/awemes")
def unbind_aweme_by_body(
    brand_id: int,
    payload: dict | None = Body(None),
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    """前端当前调用方式：awemeId 放请求体，路径不带 awemeId。"""
    aweme_id = str((payload or {}).get("awemeId") or "").strip()
    if not aweme_id:
        raise HTTPException(
            status_code=400, detail={"field": "awemeId", "message": "必填"}
        )
    try:
        return svc.unbind_aweme(db, user, brand_id, aweme_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.delete("/{brand_id}/awemes/{aweme_id}")
def unbind_aweme(
    brand_id: int,
    aweme_id: str,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.unbind_aweme(db, user, brand_id, aweme_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc
