"""品牌管理接口（设计稿 v1.1 §4）。

权限：读 `brand:view`；画像写 `brand:profile_edit`；品牌/账号/绑定写 `brand:manage`。
服务端是唯一安全边界；行级范围由 brand_service 按可见千川账号反查品牌。

路由顺序：`/options`、`/by-advertiser/...` 必须声明在 `/{brand_id}` 之前，
否则 "options" 会被当成品牌 ID 做整数校验。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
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
# 品牌列表 / 下拉 / 账户反查（放在 /{brand_id} 之前）
# ---------------------------------------------------------------------------


@router.get("")
def list_brands(
    keyword: str = Query("", description="品牌名/编码/抖音号/千川账户"),
    status: str = Query("active", description="active / archived / all"),
    category: str = Query(""),
    profile_status: str = Query("", alias="profileStatus"),
    has_host: bool | None = Query(None, alias="hasHost"),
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
            has_host=has_host,
            page=page,
            page_size=page_size,
        )
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.get("/options")
def brand_options(
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    return svc.brand_options(db, user)


@router.get("/by-advertiser/{advertiser_id}")
def brand_by_advertiser(
    advertiser_id: str,
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    return svc.brand_by_advertiser(db, user, advertiser_id)


# ---------------------------------------------------------------------------
# 品牌
# ---------------------------------------------------------------------------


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
# 账号
# ---------------------------------------------------------------------------


@router.get("/{brand_id}/accounts")
def list_accounts(
    brand_id: int,
    account_type: str = Query("", alias="accountType"),
    matrix_account_id: str = Query("", alias="matrixAccountId"),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_accounts(
            db,
            user,
            brand_id,
            account_type=account_type,
            matrix_account_id=matrix_account_id,
        )
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.post("/{brand_id}/accounts")
def create_account(
    brand_id: int,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.create_account(db, user, brand_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.patch("/{brand_id}/accounts/{account_id}")
def update_account(
    brand_id: int,
    account_id: int,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.update_account(db, user, brand_id, account_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.delete("/{brand_id}/accounts/{account_id}")
def delete_account(
    brand_id: int,
    account_id: int,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.delete_account(db, user, brand_id, account_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc


# ---------------------------------------------------------------------------
# 矩阵号 ↔ 账号
# ---------------------------------------------------------------------------


@router.post("/{brand_id}/matrices/{matrix_account_id}/accounts")
def bind_matrix_account(
    brand_id: int,
    matrix_account_id: int,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.bind_matrix_account(db, user, brand_id, matrix_account_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.delete("/{brand_id}/matrices/{matrix_account_id}/accounts/{account_id}")
def unbind_matrix_account(
    brand_id: int,
    matrix_account_id: int,
    account_id: int,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.unbind_matrix_account(db, user, brand_id, matrix_account_id, account_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc


# ---------------------------------------------------------------------------
# 主播
# ---------------------------------------------------------------------------


@router.get("/{brand_id}/hosts")
def list_brand_hosts(
    brand_id: int,
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_brand_hosts(db, user, brand_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.post("/{brand_id}/matrices/{matrix_account_id}/hosts")
def bind_matrix_host(
    brand_id: int,
    matrix_account_id: int,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.bind_matrix_host(db, user, brand_id, matrix_account_id, payload)
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.patch("/{brand_id}/matrices/{matrix_account_id}/hosts/{host_id}")
def update_matrix_host(
    brand_id: int,
    matrix_account_id: int,
    host_id: str,
    payload: dict,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.update_matrix_host(
            db, user, brand_id, matrix_account_id, host_id, payload
        )
    except svc.BrandError as exc:
        raise _http(exc) from exc


@router.delete("/{brand_id}/matrices/{matrix_account_id}/hosts/{host_id}")
def unbind_matrix_host(
    brand_id: int,
    matrix_account_id: int,
    host_id: str,
    user: User = Depends(manage_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.unbind_matrix_host(db, user, brand_id, matrix_account_id, host_id)
    except svc.BrandError as exc:
        raise _http(exc) from exc
