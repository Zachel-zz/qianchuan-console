"""品牌管理服务：品牌 / 账号 / 矩阵号绑定 / 主播绑定 / 画像乐观锁 / 行级可见性 / 审计。

口径与边界（设计稿 v1.1）：
- 品牌是共用基础信息的主实体；千川账号只存 advertiser_id 指针，
  名称与授权状态实时读 `advertisers`，不复制预算/余额/ROI；
- 主播主数据仍在 `live_host`，本服务只维护「矩阵号 × 主播」绑定关系；
- 行级范围：品牌可见 = 该品牌至少有一个可见千川账号（bound 用户）；
  品牌内不可见千川账号返回 `visible=false`，不整行隐藏；抖店/矩阵号跟随品牌可见性；
- 冲突统一抛 `BrandError`，接口层转 400/403/409，`detail` 带 code 便于前端提示。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.permissions import DataScope
from app.models.advertising import Advertiser
from app.models.brand import (
    ACCOUNT_STATUSES,
    ACCOUNT_TYPES,
    BRAND_STATUSES,
    HOST_BINDING_STATUSES,
    MATRIX_ROLES,
    PROFILE_KEYS,
    PROFILE_STATUSES,
    BridgeBrandMatrixAccount,
    BridgeBrandMatrixHost,
    DimBrand,
    DimBrandAccount,
)
from app.models.live_recording import LiveHost
from app.services import live_recording_service
from app.services.audit_service import write_audit
from app.services.scope_service import get_visible_advertiser_ids

logger = logging.getLogger(__name__)

# 品类沿用现有行业词表（advertisers.industry）
INDUSTRY_CATEGORIES = ("女装", "男装", "其他服装配饰")

SEED_PATH = Path(__file__).resolve().parents[1] / "db" / "seed_data" / "brands-seed.json"


class BrandError(ValueError):
    """品牌域业务错误：接口层按 status_code 转 HTTP，detail 保留 code/field。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        field: str = "",
        status_code: int = 409,
        extra: dict | None = None,
    ):
        self.message = message
        self.code = code
        self.field = field
        self.status_code = status_code
        self.extra = extra or {}
        super().__init__(message)

    def to_detail(self) -> dict | str:
        if self.field:
            return {"field": self.field, "message": self.message}
        if self.code:
            return {"code": self.code, "message": self.message, **self.extra}
        return self.message


def _bad(field: str, message: str) -> BrandError:
    return BrandError(message, field=field, status_code=400)


def _conflict(code: str, message: str, **extra) -> BrandError:
    return BrandError(message, code=code, extra=extra)


def _forbidden(message: str) -> BrandError:
    return BrandError(message, status_code=403)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _iso_date(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _text(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _parse_dt(value) -> datetime | None:
    """ISO 时间解析：支持 Z 后缀与带时区输入，统一成无时区 UTC。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.replace(microsecond=0)


def _parse_date(value, field: str) -> date | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise _bad(field, "日期格式应为 YYYY-MM-DD") from exc


def _int_or(value, field: str, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise _bad(field, "必须是整数") from exc


def _bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _load_profile(brand: DimBrand) -> dict:
    try:
        data = json.loads(brand.profile_json or "{}")
    except (TypeError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def _has_profile(brand: DimBrand) -> bool:
    profile = _load_profile(brand)
    return any(bool(profile.get(key)) for key in PROFILE_KEYS)


# ---------------------------------------------------------------------------
# 行级可见性
# ---------------------------------------------------------------------------


def _all_scope(user) -> bool:
    return getattr(user, "data_scope", DataScope.ALL) == DataScope.ALL


def _visible_adv_ids(db: Session, user) -> set[str]:
    return set(get_visible_advertiser_ids(db, user))


def _visible_brand_ids(db: Session, user) -> set[int] | None:
    """all 范围返回 None（不做过滤）；bound 返回至少有一个可见千川账号的品牌。"""
    if _all_scope(user):
        return None
    visible = _visible_adv_ids(db, user)
    if not visible:
        return set()
    rows = db.scalars(
        select(DimBrandAccount.brand_id).where(
            DimBrandAccount.account_type == "qianchuan",
            DimBrandAccount.advertiser_id.in_(visible),
        )
    ).all()
    return set(rows)


def _ensure_brand_visible(db: Session, user, brand: DimBrand) -> None:
    allowed = _visible_brand_ids(db, user)
    if allowed is not None and brand.id not in allowed:
        raise _forbidden("无权访问该品牌")


def _account_visible(account: DimBrandAccount, visible_adv: set[str]) -> bool:
    if account.account_type == "qianchuan":
        return bool(account.advertiser_id) and account.advertiser_id in visible_adv
    # 抖店账号 / 矩阵号 V1 跟随品牌可见性（设计稿 Q4）
    return True


# ---------------------------------------------------------------------------
# DTO
# ---------------------------------------------------------------------------


def brand_dto(brand: DimBrand, *, with_profile: bool = False) -> dict:
    payload = {
        "id": brand.id,
        "code": brand.code,
        "name": brand.name,
        "subtitle": brand.subtitle,
        "category": brand.category,
        "logoUrl": brand.logo_url,
        "sourceUrl": brand.source_url,
        "sortOrder": brand.sort_order,
        "status": brand.status,
        "profileStatus": brand.profile_status,
        "profileUpdatedAt": _iso(brand.profile_updated_at),
        "note": brand.note,
        "createdAt": _iso(brand.created_at),
        "updatedAt": _iso(brand.updated_at),
    }
    if with_profile:
        payload["profile"] = _load_profile(brand)
    return payload


def _account_dto(
    account: DimBrandAccount,
    *,
    visible: bool,
    advertiser: Advertiser | None = None,
) -> dict:
    return {
        "id": account.id,
        "brandId": account.brand_id,
        "accountType": account.account_type,
        "externalId": account.external_id,
        "displayName": account.display_name,
        "shopId": account.shop_id,
        "advertiserId": account.advertiser_id,
        "awemeId": account.aweme_id,
        "status": account.status,
        "note": account.note,
        "visible": visible,
        # 千川账号的名称/授权状态实时读 advertisers，取不到为 null（不造数）
        "advertiserName": advertiser.name if advertiser else None,
        "authStatus": advertiser.auth_status if advertiser else None,
        "createdAt": _iso(account.created_at),
        "updatedAt": _iso(account.updated_at),
    }


def _advertiser_map(db: Session, accounts: list[DimBrandAccount]) -> dict[str, Advertiser]:
    ids = {
        item.advertiser_id
        for item in accounts
        if item.account_type == "qianchuan" and item.advertiser_id
    }
    if not ids:
        return {}
    rows = db.scalars(select(Advertiser).where(Advertiser.advertiser_id.in_(ids))).all()
    return {row.advertiser_id: row for row in rows}


def _host_dto(host: LiveHost | None, host_id: str) -> dict:
    return {
        "hostId": host_id,
        "name": (host.name if host else "") or "",
        "aliases": [item for item in ((host.aliases if host else "") or "").split(",") if item],
        "enabled": bool(host.enabled) if host else False,
    }


def _matrix_host_dto(binding: BridgeBrandMatrixHost, host: LiveHost | None) -> dict:
    payload = _host_dto(host, binding.host_id)
    payload.update(
        {
            "isPrimary": bool(binding.is_primary),
            "effectiveFrom": _iso_date(binding.effective_from),
            "effectiveTo": _iso_date(binding.effective_to),
            "status": binding.status,
            "note": binding.note,
        }
    )
    return payload


def _account_counts(db: Session, brand_ids: list[int]) -> dict[int, dict[str, int]]:
    result = {
        brand_id: {key: 0 for key in ACCOUNT_TYPES}
        for brand_id in brand_ids
    }
    if not brand_ids:
        return result
    rows = db.execute(
        select(
            DimBrandAccount.brand_id,
            DimBrandAccount.account_type,
            func.count(DimBrandAccount.id),
        )
        .where(
            DimBrandAccount.brand_id.in_(brand_ids),
            DimBrandAccount.status != "archived",
        )
        .group_by(DimBrandAccount.brand_id, DimBrandAccount.account_type)
    ).all()
    for brand_id, account_type, count in rows:
        if brand_id in result and account_type in result[brand_id]:
            result[brand_id][account_type] = int(count)
    return result


def _host_counts(db: Session, brand_ids: list[int]) -> dict[int, set[str]]:
    """品牌下主播去重集合：跨矩阵号同一主播只算一次。"""
    result: dict[int, set[str]] = {brand_id: set() for brand_id in brand_ids}
    if not brand_ids:
        return result
    rows = db.execute(
        select(DimBrandAccount.brand_id, BridgeBrandMatrixHost.host_id)
        .join(
            BridgeBrandMatrixHost,
            BridgeBrandMatrixHost.matrix_account_id == DimBrandAccount.id,
        )
        .where(
            DimBrandAccount.brand_id.in_(brand_ids),
            DimBrandAccount.status != "archived",
        )
        .distinct()
    ).all()
    for brand_id, host_id in rows:
        if brand_id in result:
            result[brand_id].add(host_id)
    return result


# ---------------------------------------------------------------------------
# 品牌：列表 / 详情 / 新建 / 编辑 / 归档 / 画像
# ---------------------------------------------------------------------------


def list_brands(
    db: Session,
    user,
    *,
    keyword: str = "",
    status: str = "active",
    category: str = "",
    profile_status: str = "",
    has_host: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    query = select(DimBrand)
    if status and status != "all":
        if status not in BRAND_STATUSES:
            raise _bad("status", "只支持 active / archived / all")
        query = query.where(DimBrand.status == status)
    if category:
        query = query.where(DimBrand.category == category)
    if profile_status:
        if profile_status not in PROFILE_STATUSES:
            raise _bad("profileStatus", "只支持 empty / draft / confirmed")
        query = query.where(DimBrand.profile_status == profile_status)
    if keyword:
        like = f"%{keyword.strip()}%"
        matched_ids = select(DimBrandAccount.brand_id).where(
            or_(
                DimBrandAccount.external_id.like(like),
                DimBrandAccount.display_name.like(like),
                DimBrandAccount.advertiser_id.like(like),
                DimBrandAccount.aweme_id.like(like),
            )
        )
        query = query.where(
            or_(
                DimBrand.name.like(like),
                DimBrand.code.like(like),
                DimBrand.subtitle.like(like),
                DimBrand.id.in_(matched_ids),
            )
        )

    allowed = _visible_brand_ids(db, user)
    if allowed is not None:
        query = query.where(DimBrand.id.in_(allowed))

    brands = db.scalars(query.order_by(DimBrand.sort_order, DimBrand.id)).all()
    brand_ids = [item.id for item in brands]
    counts = _account_counts(db, brand_ids)
    hosts = _host_counts(db, brand_ids)

    items = []
    for brand in brands:
        host_count = len(hosts.get(brand.id, set()))
        # hasHost 只保留有主播的品牌
        if has_host is True and host_count == 0:
            continue
        if has_host is False and host_count > 0:
            continue
        row = brand_dto(brand)
        row["accountCounts"] = counts.get(brand.id, {key: 0 for key in ACCOUNT_TYPES})
        row["hostCount"] = host_count
        items.append(row)

    total = len(items)
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 20), 1), 100)
    start = (page - 1) * page_size
    return {
        "items": items[start : start + page_size],
        "total": total,
        "page": page,
        "pageSize": page_size,
    }


def _get_brand(db: Session, brand_id: int) -> DimBrand:
    brand = db.get(DimBrand, brand_id)
    if brand is None:
        raise BrandError("品牌不存在", status_code=404)
    return brand


def get_brand_detail(db: Session, user, brand_id: int) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    accounts = db.scalars(
        select(DimBrandAccount)
        .where(
            DimBrandAccount.brand_id == brand.id,
            DimBrandAccount.status != "archived",
        )
        .order_by(DimBrandAccount.id)
    ).all()
    advertiser_map = _advertiser_map(db, accounts)

    matrices = [item for item in accounts if item.account_type == "matrix"]
    others = [item for item in accounts if item.account_type != "matrix"]
    matrix_ids = [item.id for item in matrices]

    bridge_rows = (
        db.scalars(
            select(BridgeBrandMatrixAccount).where(
                BridgeBrandMatrixAccount.matrix_account_id.in_(matrix_ids)
            )
        ).all()
        if matrix_ids
        else []
    )
    host_rows = (
        db.scalars(
            select(BridgeBrandMatrixHost)
            .where(BridgeBrandMatrixHost.matrix_account_id.in_(matrix_ids))
            .order_by(BridgeBrandMatrixHost.id)
        ).all()
        if matrix_ids
        else []
    )
    host_ids = {item.host_id for item in host_rows}
    host_map = (
        {
            row.host_id: row
            for row in db.scalars(select(LiveHost).where(LiveHost.host_id.in_(host_ids))).all()
        }
        if host_ids
        else {}
    )

    other_map = {item.id: item for item in others}
    visible_adv = _visible_adv_ids(db, user)
    all_scope = _all_scope(user)

    def account_payload(item: DimBrandAccount) -> dict:
        return _account_dto(
            item,
            visible=all_scope or _account_visible(item, visible_adv),
            advertiser=advertiser_map.get(item.advertiser_id or ""),
        )

    grouped_ids: set[int] = set()
    matrices_payload = []
    for matrix in matrices:
        members = [
            account_payload(other_map[row.account_id])
            for row in bridge_rows
            if row.matrix_account_id == matrix.id and row.account_id in other_map
        ]
        grouped_ids.update(
            row.account_id for row in bridge_rows if row.matrix_account_id == matrix.id
        )
        matrices_payload.append(
            {
                **account_payload(matrix),
                "accounts": members,
                "hosts": [
                    _matrix_host_dto(row, host_map.get(row.host_id))
                    for row in host_rows
                    if row.matrix_account_id == matrix.id
                ],
            }
        )

    ungrouped = [account_payload(item) for item in others if item.id not in grouped_ids]
    counts = {key: 0 for key in ACCOUNT_TYPES}
    for item in accounts:
        counts[item.account_type] = counts.get(item.account_type, 0) + 1

    return {
        "brand": brand_dto(brand, with_profile=True),
        "summary": {
            "accountCounts": counts,
            "hostCount": len({row.host_id for row in host_rows}),
        },
        "matrices": matrices_payload,
        "ungroupedAccounts": ungrouped,
    }


def create_brand(db: Session, user, payload: dict) -> dict:
    code = _text(payload.get("code"), 32)
    name = _text(payload.get("name"), 128)
    if not code:
        raise _bad("code", "品牌编码必填")
    if not name:
        raise _bad("name", "品牌名称必填")

    existed = db.scalars(select(DimBrand).where(DimBrand.code == code)).first()
    if existed is not None:
        raise _conflict("BRAND_EXISTS", "品牌编码已存在", brandId=existed.id)
    same_name = db.scalars(select(DimBrand).where(DimBrand.name == name)).first()
    if same_name is not None:
        raise _conflict("BRAND_EXISTS", "品牌名称已存在", brandId=same_name.id)

    category = _text(payload.get("category"), 32)
    if category and category not in INDUSTRY_CATEGORIES:
        raise _bad("category", f"品类只支持 {'/'.join(INDUSTRY_CATEGORIES)}")
    logo_url = _text(payload.get("logoUrl"), 512) or None

    brand = DimBrand(
        code=code,
        name=name,
        subtitle=_text(payload.get("subtitle"), 160),
        category=category,
        logo_url=logo_url,
        source_url=_text(payload.get("sourceUrl"), 512),
        sort_order=_int_or(payload.get("sortOrder"), "sortOrder", 0),
        status="active",
        profile_json="{}",
        profile_status="empty",
        note=_text(payload.get("note"), 400),
    )
    db.add(brand)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _conflict("BRAND_EXISTS", "品牌编码或名称已存在") from exc
    db.refresh(brand)
    write_audit(
        db,
        user,
        action="brand:create",
        resource_type="brand",
        resource_id=str(brand.id),
        detail={"code": brand.code, "name": brand.name},
    )
    return brand_dto(brand, with_profile=True)


def update_brand(db: Session, user, brand_id: int, payload: dict) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    if "code" in payload and _text(payload.get("code"), 32) != brand.code:
        raise _bad("code", "品牌编码不可修改")

    name = brand.name
    if "name" in payload:
        name = _text(payload.get("name"), 128)
        if not name:
            raise _bad("name", "品牌名称必填")
        same_name = db.scalars(
            select(DimBrand).where(DimBrand.name == name, DimBrand.id != brand.id)
        ).first()
        if same_name is not None:
            raise _conflict("BRAND_EXISTS", "品牌名称已存在", brandId=same_name.id)

    status = brand.status
    if "status" in payload:
        status = _text(payload.get("status"), 16)
        if status not in BRAND_STATUSES:
            raise _bad("status", "只支持 active / archived")
        if status == "archived" and brand.status != "archived":
            _ensure_no_accounts(db, brand)

    category = brand.category
    if "category" in payload:
        category = _text(payload.get("category"), 32)
        if category and category not in INDUSTRY_CATEGORIES:
            raise _bad("category", f"品类只支持 {'/'.join(INDUSTRY_CATEGORIES)}")

    changes = {}
    for field, value in (
        ("name", name),
        ("status", status),
        ("category", category),
    ):
        if getattr(brand, field) != value:
            changes[field] = [getattr(brand, field), value]
            setattr(brand, field, value)
    for field, key, limit in (
        ("subtitle", "subtitle", 160),
        ("source_url", "sourceUrl", 512),
        ("note", "note", 400),
    ):
        if key in payload:
            value = _text(payload.get(key), limit)
            if getattr(brand, field) != value:
                changes[field] = [getattr(brand, field), value]
                setattr(brand, field, value)
    if "logoUrl" in payload:
        value = _text(payload.get("logoUrl"), 512) or None
        if brand.logo_url != value:
            changes["logo_url"] = [brand.logo_url, value]
            brand.logo_url = value
    if "sortOrder" in payload:
        value = _int_or(payload.get("sortOrder"), "sortOrder", brand.sort_order)
        if brand.sort_order != value:
            changes["sort_order"] = [brand.sort_order, value]
            brand.sort_order = value

    if changes:
        brand.updated_at = utcnow()
    db.commit()
    db.refresh(brand)
    if changes:
        write_audit(
            db,
            user,
            action="brand:update",
            resource_type="brand",
            resource_id=str(brand.id),
            detail={"changes": changes},
        )
    return brand_dto(brand, with_profile=True)


def _ensure_no_accounts(db: Session, brand: DimBrand) -> None:
    count = db.scalar(
        select(func.count(DimBrandAccount.id)).where(
            DimBrandAccount.brand_id == brand.id,
            DimBrandAccount.status != "archived",
        )
    )
    if count:
        raise _conflict(
            "BRAND_HAS_ACCOUNTS",
            f"请先解绑 {int(count)} 个账号",
            accountCount=int(count),
        )


def archive_brand(db: Session, user, brand_id: int) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    if brand.status != "archived":
        _ensure_no_accounts(db, brand)
        brand.status = "archived"
        brand.updated_at = utcnow()
        db.commit()
        write_audit(
            db,
            user,
            action="brand:archive",
            resource_type="brand",
            resource_id=str(brand.id),
            detail={"code": brand.code},
        )
    db.refresh(brand)
    return brand_dto(brand, with_profile=True)


def update_profile(db: Session, user, brand_id: int, payload: dict) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    profile = payload.get("profile")
    if not isinstance(profile, dict):
        raise _bad("profile", "profile 必填，且必须是四段对象")

    status = _text(payload.get("profileStatus"), 16) or brand.profile_status
    if status not in PROFILE_STATUSES:
        raise _bad("profileStatus", "只支持 empty / draft / confirmed")

    normalized: dict[str, dict[str, str]] = {}
    for key in PROFILE_KEYS:
        segment = profile.get(key)
        if not isinstance(segment, dict):
            raise _bad(key, "画像缺少该段")
        title = str(segment.get("title") or "").strip()
        content = str(segment.get("content") or "").strip()
        if not title:
            raise _bad(f"{key}.title", "标题不能为空")
        if status == "confirmed" and not content:
            raise _bad(f"{key}.content", "标记已确认时正文不能为空")
        # 只 trim 首尾空白，不改写正文措辞
        normalized[key] = {"title": title, "content": content}

    provided_raw = payload.get("profileUpdatedAt")
    provided = _parse_dt(provided_raw)
    if str(provided_raw or "").strip() and provided is None:
        raise _bad("profileUpdatedAt", "时间格式应为 ISO 字符串")
    current = (
        brand.profile_updated_at.replace(microsecond=0)
        if brand.profile_updated_at
        else None
    )
    if current != provided:
        raise _conflict("PROFILE_VERSION_CONFLICT", "画像已被他人修改，请刷新后重试")

    brand.profile_json = json.dumps(normalized, ensure_ascii=False)
    brand.profile_status = status
    brand.profile_updated_at = utcnow()
    if not brand.subtitle and normalized["positioning"]["content"]:
        brand.subtitle = normalized["positioning"]["content"][:160]
    db.commit()
    db.refresh(brand)
    write_audit(
        db,
        user,
        action="brand:profile_update",
        resource_type="brand",
        resource_id=str(brand.id),
        detail={"profileStatus": status},
    )
    return brand_dto(brand, with_profile=True)


# ---------------------------------------------------------------------------
# 账号
# ---------------------------------------------------------------------------


def _get_account(db: Session, brand: DimBrand, account_id: int) -> DimBrandAccount:
    account = db.get(DimBrandAccount, account_id)
    if account is None or account.brand_id != brand.id:
        raise BrandError("账号不存在", status_code=404)
    return account


def _get_matrix(db: Session, brand: DimBrand, matrix_account_id: int) -> DimBrandAccount:
    matrix = _get_account(db, brand, matrix_account_id)
    if matrix.account_type != "matrix":
        raise _bad("matrixAccountId", "该账号不是矩阵号")
    return matrix


def list_accounts(
    db: Session,
    user,
    brand_id: int,
    *,
    account_type: str = "",
    matrix_account_id: str = "",
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    query = select(DimBrandAccount).where(
        DimBrandAccount.brand_id == brand.id,
        DimBrandAccount.status != "archived",
    )
    if account_type:
        if account_type not in ACCOUNT_TYPES:
            raise _bad("accountType", "只支持 doudian / qianchuan / matrix")
        query = query.where(DimBrandAccount.account_type == account_type)

    scope = str(matrix_account_id or "").strip()
    if scope == "ungrouped":
        grouped = select(BridgeBrandMatrixAccount.account_id)
        query = query.where(
            DimBrandAccount.account_type != "matrix",
            DimBrandAccount.id.not_in(grouped),
        )
    elif scope:
        try:
            matrix_id = int(scope)
        except ValueError as exc:
            raise _bad("matrixAccountId", "应为矩阵号 ID 或 ungrouped") from exc
        matrix = _get_matrix(db, brand, matrix_id)
        members = select(BridgeBrandMatrixAccount.account_id).where(
            BridgeBrandMatrixAccount.matrix_account_id == matrix.id
        )
        query = query.where(DimBrandAccount.id.in_(members))

    accounts = db.scalars(query.order_by(DimBrandAccount.id)).all()
    advertiser_map = _advertiser_map(db, accounts)
    visible_adv = _visible_adv_ids(db, user)
    all_scope = _all_scope(user)
    items = [
        _account_dto(
            item,
            visible=all_scope or _account_visible(item, visible_adv),
            advertiser=advertiser_map.get(item.advertiser_id or ""),
        )
        for item in accounts
    ]
    return {"items": items, "total": len(items)}


def create_account(db: Session, user, brand_id: int, payload: dict) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    account_type = _text(payload.get("accountType"), 16)
    if account_type not in ACCOUNT_TYPES:
        raise _bad("accountType", "只支持 doudian / qianchuan / matrix")
    external_id = _text(payload.get("externalId"), 64)
    if not external_id:
        raise _bad("externalId", "必填")

    advertiser: Advertiser | None = None
    if account_type == "qianchuan":
        advertiser = db.scalars(
            select(Advertiser).where(Advertiser.advertiser_id == external_id)
        ).first()
        if advertiser is None:
            raise _bad("externalId", "千川账号不存在，请先同步账户后再绑定")

    existed = db.scalars(
        select(DimBrandAccount).where(
            DimBrandAccount.account_type == account_type,
            DimBrandAccount.external_id == external_id,
        )
    ).first()
    if existed is not None:
        if existed.brand_id != brand.id:
            other = db.get(DimBrand, existed.brand_id)
            raise _conflict(
                "ACCOUNT_IN_OTHER_BRAND",
                f"该账号已归属品牌：{other.name if other else existed.brand_id}",
                brandId=existed.brand_id,
            )
        if existed.status != "archived":
            raise _conflict(
                "ACCOUNT_EXISTS",
                "该账号已存在于本品牌",
                accountId=existed.id,
            )
        # 同品牌软删过的账号：恢复并更新展示信息，避免与唯一键冲突
        existed.status = "active"
        existed.display_name = _text(payload.get("displayName"), 128)
        existed.note = _text(payload.get("note"), 400)
        existed.updated_at = utcnow()
        db.commit()
        db.refresh(existed)
        write_audit(
            db,
            user,
            action="brand:account_restore",
            resource_type="brand_account",
            resource_id=str(existed.id),
            detail={"brandId": brand.id, "accountType": account_type, "externalId": external_id},
        )
        return _account_dto(
            existed,
            visible=_all_scope(user) or _account_visible(existed, _visible_adv_ids(db, user)),
            advertiser=advertiser,
        )

    account = DimBrandAccount(
        brand_id=brand.id,
        account_type=account_type,
        external_id=external_id,
        display_name=_text(payload.get("displayName"), 128),
        shop_id=external_id if account_type == "doudian" else "",
        advertiser_id=external_id if account_type == "qianchuan" else None,
        aweme_id=external_id if account_type == "matrix" else "",
        status="active",
        note=_text(payload.get("note"), 400),
    )
    db.add(account)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _conflict("ACCOUNT_EXISTS", "该账号已存在") from exc
    db.refresh(account)
    write_audit(
        db,
        user,
        action="brand:account_create",
        resource_type="brand_account",
        resource_id=str(account.id),
        detail={"brandId": brand.id, "accountType": account_type, "externalId": external_id},
    )
    return _account_dto(
        account,
        visible=_all_scope(user) or _account_visible(account, _visible_adv_ids(db, user)),
        advertiser=advertiser,
    )


def update_account(
    db: Session, user, brand_id: int, account_id: int, payload: dict
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    account = _get_account(db, brand, account_id)

    if "accountType" in payload and _text(payload.get("accountType"), 16) != account.account_type:
        raise _bad("accountType", "账号类型不可修改，如需变更请解绑后新建")
    if "externalId" in payload and _text(payload.get("externalId"), 64) != account.external_id:
        raise _bad("externalId", "外部账号 ID 不可修改，如需变更请解绑后新建")

    changes = {}
    if "displayName" in payload:
        value = _text(payload.get("displayName"), 128)
        if account.display_name != value:
            changes["display_name"] = [account.display_name, value]
            account.display_name = value
    if "note" in payload:
        value = _text(payload.get("note"), 400)
        if account.note != value:
            changes["note"] = [account.note, value]
            account.note = value
    if "status" in payload:
        value = _text(payload.get("status"), 16)
        if value not in ACCOUNT_STATUSES:
            raise _bad("status", "只支持 active / disabled / archived")
        if value == "archived" and account.status != "archived" and account.account_type == "matrix":
            _ensure_matrix_empty(db, account)
        if account.status != value:
            changes["status"] = [account.status, value]
            account.status = value

    if changes:
        account.updated_at = utcnow()
    db.commit()
    db.refresh(account)
    if changes:
        write_audit(
            db,
            user,
            action="brand:account_update",
            resource_type="brand_account",
            resource_id=str(account.id),
            detail={"brandId": brand.id, "changes": changes},
        )
    return _account_dto(
        account,
        visible=_all_scope(user) or _account_visible(account, _visible_adv_ids(db, user)),
        advertiser=_advertiser_map(db, [account]).get(account.advertiser_id or ""),
    )


def _ensure_matrix_empty(db: Session, matrix: DimBrandAccount) -> None:
    host_count = db.scalar(
        select(func.count(BridgeBrandMatrixHost.id)).where(
            BridgeBrandMatrixHost.matrix_account_id == matrix.id
        )
    )
    if host_count:
        raise _conflict(
            "MATRIX_HAS_HOSTS",
            f"请先解绑 {int(host_count)} 个主播",
            hostCount=int(host_count),
        )
    member_count = db.scalar(
        select(func.count(BridgeBrandMatrixAccount.id)).where(
            BridgeBrandMatrixAccount.matrix_account_id == matrix.id
        )
    )
    if member_count:
        raise _conflict(
            "MATRIX_HAS_ACCOUNTS",
            f"请先将 {int(member_count)} 个账号移出矩阵号",
            accountCount=int(member_count),
        )


def delete_account(db: Session, user, brand_id: int, account_id: int) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    account = _get_account(db, brand, account_id)

    if account.account_type == "matrix":
        _ensure_matrix_empty(db, account)
    else:
        member_count = db.scalar(
            select(func.count(BridgeBrandMatrixAccount.id)).where(
                BridgeBrandMatrixAccount.account_id == account.id
            )
        )
        if member_count:
            raise _conflict(
                "ACCOUNT_IN_MATRIX",
                "请先将账号从矩阵号移出",
                matrixCount=int(member_count),
            )

    if account.status != "archived":
        account.status = "archived"
        account.updated_at = utcnow()
        db.commit()
        write_audit(
            db,
            user,
            action="brand:account_archive",
            resource_type="brand_account",
            resource_id=str(account.id),
            detail={
                "brandId": brand.id,
                "accountType": account.account_type,
                "externalId": account.external_id,
            },
        )
    db.refresh(account)
    return {
        "id": account.id,
        "accountType": account.account_type,
        "externalId": account.external_id,
        "status": account.status,
    }


# ---------------------------------------------------------------------------
# 矩阵号 ↔ 账号
# ---------------------------------------------------------------------------


def bind_matrix_account(
    db: Session, user, brand_id: int, matrix_account_id: int, payload: dict
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    matrix = _get_matrix(db, brand, matrix_account_id)

    account_id = _int_or(payload.get("accountId"), "accountId", 0)
    if not account_id:
        raise _bad("accountId", "必填")
    account = db.get(DimBrandAccount, account_id)
    if account is None:
        raise BrandError("账号不存在", status_code=404)
    if account.brand_id != brand.id:
        raise _conflict("CROSS_BRAND", "账号与矩阵号不属于同一品牌")
    if account.account_type == "matrix":
        raise _bad("accountId", "矩阵号不能挂矩阵号")
    if account.status == "archived":
        raise _bad("accountId", "账号已解绑，请先恢复后再绑定")

    existed = db.scalars(
        select(BridgeBrandMatrixAccount).where(
            BridgeBrandMatrixAccount.matrix_account_id == matrix.id,
            BridgeBrandMatrixAccount.account_id == account.id,
        )
    ).first()
    if existed is not None:
        return _matrix_account_binding_dto(existed, account, matrix, already_bound=True)

    if account.account_type == "qianchuan":
        other = db.scalars(
            select(BridgeBrandMatrixAccount).where(
                BridgeBrandMatrixAccount.account_id == account.id,
                BridgeBrandMatrixAccount.matrix_account_id != matrix.id,
            )
        ).first()
        if other is not None:
            other_matrix = db.get(DimBrandAccount, other.matrix_account_id)
            label = ""
            if other_matrix is not None:
                label = other_matrix.display_name or other_matrix.aweme_id or str(other_matrix.id)
            raise _conflict(
                "ADVERTISER_BOUND",
                f"该千川账号已绑定矩阵号：{label or other.matrix_account_id}",
                matrixAccountId=other.matrix_account_id,
            )

    role = _text(payload.get("role"), 16) or "member"
    if role not in MATRIX_ROLES:
        raise _bad("role", f"只支持 {'/'.join(MATRIX_ROLES)}")

    binding = BridgeBrandMatrixAccount(
        matrix_account_id=matrix.id, account_id=account.id, role=role
    )
    db.add(binding)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _conflict("MATRIX_MEMBER_EXISTS", "该账号已绑定该矩阵号") from exc
    db.refresh(binding)
    write_audit(
        db,
        user,
        action="brand:matrix_bind_account",
        resource_type="brand_matrix",
        resource_id=str(matrix.id),
        detail={"brandId": brand.id, "accountId": account.id, "role": role},
    )
    return _matrix_account_binding_dto(binding, account, matrix)


def _matrix_account_binding_dto(
    binding: BridgeBrandMatrixAccount,
    account: DimBrandAccount,
    matrix: DimBrandAccount,
    *,
    already_bound: bool = False,
) -> dict:
    return {
        "id": binding.id,
        "matrixAccountId": matrix.id,
        "matrixName": matrix.display_name or matrix.aweme_id or "",
        "accountId": account.id,
        "accountType": account.account_type,
        "externalId": account.external_id,
        "displayName": account.display_name,
        "role": binding.role,
        "alreadyBound": already_bound,
        "createdAt": _iso(binding.created_at),
    }


def unbind_matrix_account(
    db: Session, user, brand_id: int, matrix_account_id: int, account_id: int
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    matrix = _get_matrix(db, brand, matrix_account_id)
    account = _get_account(db, brand, account_id)

    binding = db.scalars(
        select(BridgeBrandMatrixAccount).where(
            BridgeBrandMatrixAccount.matrix_account_id == matrix.id,
            BridgeBrandMatrixAccount.account_id == account.id,
        )
    ).first()
    if binding is None:
        raise BrandError("绑定关系不存在", status_code=404)
    db.delete(binding)
    db.commit()
    write_audit(
        db,
        user,
        action="brand:matrix_unbind_account",
        resource_type="brand_matrix",
        resource_id=str(matrix.id),
        detail={"brandId": brand.id, "accountId": account.id},
    )
    return {"matrixAccountId": matrix.id, "accountId": account.id, "removed": True}


# ---------------------------------------------------------------------------
# 矩阵号 ↔ 主播
# ---------------------------------------------------------------------------


def _get_binding(
    db: Session, matrix: DimBrandAccount, host_id: str
) -> BridgeBrandMatrixHost:
    binding = db.scalars(
        select(BridgeBrandMatrixHost).where(
            BridgeBrandMatrixHost.matrix_account_id == matrix.id,
            BridgeBrandMatrixHost.host_id == host_id,
        )
    ).first()
    if binding is None:
        raise BrandError("主播绑定关系不存在", status_code=404)
    return binding


def _clear_primary(db: Session, matrix: DimBrandAccount, keep_id: int | None = None) -> None:
    rows = db.scalars(
        select(BridgeBrandMatrixHost).where(
            BridgeBrandMatrixHost.matrix_account_id == matrix.id,
            BridgeBrandMatrixHost.is_primary.is_(True),
        )
    ).all()
    for row in rows:
        if keep_id is not None and row.id == keep_id:
            continue
        row.is_primary = False


def bind_matrix_host(
    db: Session, user, brand_id: int, matrix_account_id: int, payload: dict
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    matrix = _get_matrix(db, brand, matrix_account_id)

    host_payload = payload.get("host")
    if isinstance(host_payload, dict):
        host_id = _text(host_payload.get("hostId"), 64) or _text(host_payload.get("host_id"), 64)
        if not host_id:
            raise _bad("host.hostId", "新建主播时必须提供 hostId")
        if db.get(LiveHost, host_id) is None:
            # 复用主播台账写入，不复制主播主数据
            try:
                live_recording_service.upsert_host(
                    db,
                    {
                        "hostId": host_id,
                        "name": host_payload.get("name") or "",
                        "aliases": host_payload.get("aliases") or [],
                        "advertiserIds": host_payload.get("advertiserIds") or [],
                        "note": host_payload.get("note") or "",
                    },
                )
            except live_recording_service.ManifestError as exc:
                raise BrandError(exc.message, field=exc.field, status_code=400) from exc
    else:
        host_id = _text(payload.get("hostId"), 64)
        if not host_id:
            raise _bad("hostId", "必填")
        if db.get(LiveHost, host_id) is None:
            raise BrandError("主播台账不存在，请先在主播台账中新建", status_code=404)

    host = db.get(LiveHost, host_id)
    is_primary = _bool(payload.get("isPrimary"), False)
    status = _text(payload.get("status"), 16) or "active"
    if status not in HOST_BINDING_STATUSES:
        raise _bad("status", "只支持 active / ended")
    effective_from = _parse_date(payload.get("effectiveFrom"), "effectiveFrom")
    effective_to = _parse_date(payload.get("effectiveTo"), "effectiveTo")
    if effective_from and effective_to and effective_to < effective_from:
        raise _bad("effectiveTo", "结束日期不能早于开始日期")

    binding = db.scalars(
        select(BridgeBrandMatrixHost).where(
            BridgeBrandMatrixHost.matrix_account_id == matrix.id,
            BridgeBrandMatrixHost.host_id == host_id,
        )
    ).first()
    already_bound = binding is not None
    if binding is None:
        binding = BridgeBrandMatrixHost(matrix_account_id=matrix.id, host_id=host_id)
        db.add(binding)
        db.flush()

    if is_primary:
        _clear_primary(db, matrix, keep_id=binding.id)
    binding.is_primary = is_primary or binding.is_primary
    binding.status = status
    binding.note = _text(payload.get("note"), 400)
    if "effectiveFrom" in payload:
        binding.effective_from = effective_from
    if "effectiveTo" in payload:
        binding.effective_to = effective_to
    binding.updated_at = utcnow()
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise _conflict("HOST_BOUND", "该主播已绑定此矩阵号") from exc
    db.refresh(binding)
    write_audit(
        db,
        user,
        action="brand:matrix_bind_host",
        resource_type="brand_matrix",
        resource_id=str(matrix.id),
        detail={"brandId": brand.id, "hostId": host_id, "isPrimary": bool(binding.is_primary)},
    )
    dto = _matrix_host_dto(binding, host)
    dto["alreadyBound"] = already_bound
    return dto


def update_matrix_host(
    db: Session,
    user,
    brand_id: int,
    matrix_account_id: int,
    host_id: str,
    payload: dict,
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    matrix = _get_matrix(db, brand, matrix_account_id)
    binding = _get_binding(db, matrix, host_id)

    changes = {}
    if "isPrimary" in payload:
        value = _bool(payload.get("isPrimary"), False)
        if value and not binding.is_primary:
            _clear_primary(db, matrix, keep_id=binding.id)
        binding.is_primary = value
        changes["is_primary"] = value
    if "status" in payload:
        value = _text(payload.get("status"), 16)
        if value not in HOST_BINDING_STATUSES:
            raise _bad("status", "只支持 active / ended")
        binding.status = value
        changes["status"] = value
    if "note" in payload:
        binding.note = _text(payload.get("note"), 400)
        changes["note"] = binding.note
    if "effectiveFrom" in payload:
        binding.effective_from = _parse_date(payload.get("effectiveFrom"), "effectiveFrom")
        changes["effective_from"] = _iso_date(binding.effective_from)
    if "effectiveTo" in payload:
        binding.effective_to = _parse_date(payload.get("effectiveTo"), "effectiveTo")
        changes["effective_to"] = _iso_date(binding.effective_to)
    if (
        binding.effective_from
        and binding.effective_to
        and binding.effective_to < binding.effective_from
    ):
        raise _bad("effectiveTo", "结束日期不能早于开始日期")

    binding.updated_at = utcnow()
    db.commit()
    db.refresh(binding)
    write_audit(
        db,
        user,
        action="brand:matrix_host_update",
        resource_type="brand_matrix",
        resource_id=str(matrix.id),
        detail={"brandId": brand.id, "hostId": host_id, "changes": changes},
    )
    return _matrix_host_dto(binding, db.get(LiveHost, host_id))


def unbind_matrix_host(
    db: Session, user, brand_id: int, matrix_account_id: int, host_id: str
) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    matrix = _get_matrix(db, brand, matrix_account_id)
    binding = _get_binding(db, matrix, host_id)
    db.delete(binding)
    db.commit()
    write_audit(
        db,
        user,
        action="brand:matrix_unbind_host",
        resource_type="brand_matrix",
        resource_id=str(matrix.id),
        detail={"brandId": brand.id, "hostId": host_id},
    )
    return {"matrixAccountId": matrix.id, "hostId": host_id, "removed": True}


def list_brand_hosts(db: Session, user, brand_id: int) -> dict:
    """品牌主播列表：按 host_id 去重，矩阵号列全部列出，不重复计数。"""
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    matrices = db.scalars(
        select(DimBrandAccount).where(
            DimBrandAccount.brand_id == brand.id,
            DimBrandAccount.account_type == "matrix",
            DimBrandAccount.status != "archived",
        )
    ).all()
    matrix_map = {item.id: item for item in matrices}
    if not matrices:
        return {"items": [], "total": 0}

    bindings = db.scalars(
        select(BridgeBrandMatrixHost)
        .where(BridgeBrandMatrixHost.matrix_account_id.in_(list(matrix_map)))
        .order_by(BridgeBrandMatrixHost.id)
    ).all()
    host_ids = {item.host_id for item in bindings}
    host_map = (
        {
            row.host_id: row
            for row in db.scalars(select(LiveHost).where(LiveHost.host_id.in_(host_ids))).all()
        }
        if host_ids
        else {}
    )

    aggregated: dict[str, dict] = {}
    for binding in bindings:
        matrix = matrix_map.get(binding.matrix_account_id)
        if matrix is None:
            continue
        row = aggregated.get(binding.host_id)
        if row is None:
            row = _host_dto(host_map.get(binding.host_id), binding.host_id)
            row.update(
                {
                    "matrixAccounts": [],
                    "isPrimary": False,
                    "status": "ended",
                }
            )
            aggregated[binding.host_id] = row
        row["matrixAccounts"].append(
            {
                "id": matrix.id,
                "name": matrix.display_name or matrix.aweme_id or "",
                "isPrimary": bool(binding.is_primary),
            }
        )
        row["isPrimary"] = row["isPrimary"] or bool(binding.is_primary)
        if binding.status == "active":
            row["status"] = "active"

    items = sorted(aggregated.values(), key=lambda item: item["hostId"])
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# 下拉数据 / 账户反查
# ---------------------------------------------------------------------------


def brand_options(db: Session, user) -> dict:
    visible = _visible_adv_ids(db, user)
    advertisers = [
        row
        for row in db.scalars(select(Advertiser).order_by(Advertiser.id)).all()
        if row.advertiser_id in visible
    ]
    bound = {
        row.advertiser_id: row.brand_id
        for row in db.scalars(
            select(DimBrandAccount).where(
                DimBrandAccount.account_type == "qianchuan",
                DimBrandAccount.status != "archived",
            )
        ).all()
        if row.advertiser_id
    }
    shops = db.scalars(
        select(DimBrandAccount).where(
            DimBrandAccount.account_type == "doudian",
            DimBrandAccount.status != "archived",
        )
    ).all()
    doudian_shops = [
        {"shopId": row.shop_id or row.external_id, "brandId": row.brand_id} for row in shops
    ]
    return {
        "advertisers": [
            {
                "advertiserId": row.advertiser_id,
                "name": row.name,
                "authStatus": row.auth_status,
                "boundBrandId": bound.get(row.advertiser_id),
            }
            for row in advertisers
        ],
        "hosts": live_recording_service.list_hosts(db),
        "doudianShops": doudian_shops,
    }


def brand_by_advertiser(db: Session, user, advertiser_id: str) -> dict:
    account = db.scalars(
        select(DimBrandAccount).where(
            DimBrandAccount.account_type == "qianchuan",
            DimBrandAccount.external_id == advertiser_id,
        )
    ).first()
    if account is None:
        return {"brand": None}
    brand = db.get(DimBrand, account.brand_id)
    if brand is None:
        return {"brand": None}
    if not _all_scope(user) and advertiser_id not in _visible_adv_ids(db, user):
        # 无权限账户不泄露所属品牌
        return {"brand": None}
    return {"brand": brand_dto(brand)}


# ---------------------------------------------------------------------------
# seed：幂等写入四个品牌与四段画像（不覆盖用户改过的画像）
# ---------------------------------------------------------------------------


def seed_brands(db: Session, path: Path | str | None = None) -> dict:
    """按 code 幂等写入 seed 品牌。

    - 不存在 → 新建（profile_status 取 seed 的 draft）；
    - 已存在且 profile_status=empty 且四段为空 → 补写画像与基础信息空字段；
    - 其余情况跳过并记录，绝不覆盖用户改过的画像/基础信息；
    - seed 的 accounts/hosts 均为空数组，不编造账号与主播。
    """
    source = Path(path) if path else SEED_PATH
    result = {"created": 0, "filled": 0, "skipped": 0, "file": source.name}
    if not source.is_file():
        logger.warning("品牌 seed 文件不存在，跳过：%s", source)
        result["missing"] = True
        return result

    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.error("品牌 seed 读取失败：%s", exc)
        result["error"] = str(exc)
        return result

    for item in data.get("brands") or []:
        code = _text(item.get("code"), 32)
        name = _text(item.get("name"), 128)
        if not code or not name:
            result["skipped"] += 1
            logger.warning("品牌 seed 跳过：code/name 为空")
            continue
        profile = item.get("profile")
        if not isinstance(profile, dict):
            profile = {}
        profile_status = _text(item.get("profile_status"), 16) or "draft"

        brand = db.scalars(select(DimBrand).where(DimBrand.code == code)).first()
        if brand is None:
            same_name = db.scalars(select(DimBrand).where(DimBrand.name == name)).first()
            if same_name is not None:
                result["skipped"] += 1
                logger.warning("品牌 seed 跳过：名称已被其他编码占用 %s / %s", code, name)
                continue
            brand = DimBrand(
                code=code,
                name=name,
                subtitle=_text(item.get("subtitle"), 160),
                category=_text(item.get("category"), 32),
                logo_url=_text(item.get("logo_url"), 512) or None,
                source_url=_text(item.get("source_url"), 512),
                sort_order=_int_or(item.get("sort_order"), "sort_order", 0),
                status="active",
                profile_json=json.dumps(profile, ensure_ascii=False),
                profile_status=profile_status,
                profile_updated_at=None,
                note=_text(item.get("note"), 400),
            )
            db.add(brand)
            result["created"] += 1
            continue

        if (brand.profile_status or "empty") == "empty" and not _has_profile(brand):
            brand.profile_json = json.dumps(profile, ensure_ascii=False)
            brand.profile_status = profile_status
            if not brand.subtitle:
                brand.subtitle = _text(item.get("subtitle"), 160)
            if not brand.category:
                brand.category = _text(item.get("category"), 32)
            if not brand.source_url:
                brand.source_url = _text(item.get("source_url"), 512)
            result["filled"] += 1
        else:
            result["skipped"] += 1
            logger.info("品牌 seed 跳过已导入画像的品牌：%s", code)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.error("品牌 seed 写入失败：%s", exc)
        result["error"] = str(exc)
        return result

    if result["created"] or result["filled"]:
        write_audit(
            db,
            None,
            action="brand_seed_import",
            resource_type="brand",
            resource_id="",
            detail={
                "file": result["file"],
                "created": result["created"],
                "filled": result["filled"],
                "skipped": result["skipped"],
            },
        )
    return result
