"""品牌管理服务：品牌 / 抖音号 / 千川账号↔抖音号 / 抖音号↔主播。

口径与边界（v2 简化结构）：
- 品牌只挂抖音号；千川账号由「千川账号 ↔ 抖音号」关系派生，只读展示，不手工建档；
- 抖音号来源：`aweme/authorized/get` 同步优先，`advertisers.aweme_id/aweme_name/aweme_avatar` 兜底；
- 主播主数据仍在 `live_host`，本服务只维护「抖音号 × 主播」绑定关系；
- 行级范围：品牌可见 = 该品牌抖音号下至少有一个可见千川账号（bound 用户）；
  品牌内不可见千川账号返回 `visible=false`，不整行隐藏；
- 冲突统一抛 `BrandError`，接口层转 400/403/409，`detail` 带 code 便于前端提示。
"""
from __future__ import annotations

import json
import logging
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.core.permissions import DataScope
from app.models.advertising import Advertiser
from app.models.brand import (
    BRAND_STATUSES,
    PROFILE_KEYS,
    PROFILE_STATUSES,
    BridgeAdvertiserAweme,
    DimAwemeAccount,
    DimBrand,
)
from app.services.audit_service import write_audit
from app.services.scope_service import get_visible_advertiser_ids

logger = logging.getLogger(__name__)

# 品类沿用现有行业词表（advertisers.industry）
INDUSTRY_CATEGORIES = ("女装", "男装", "其他服装配饰")

# 千川账号↔抖音号关系的来源，落库可追溯
AWEME_SOURCE_AUTHORIZED = "aweme_authorized_get"
AWEME_SOURCE_ADVERTISER = "advertiser_fallback"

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


def _int_or(value, field: str, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise _bad(field, "必须是整数") from exc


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
    """all 范围返回 None；bound 返回至少有一个可见千川账号的品牌。"""
    if _all_scope(user):
        return None
    visible = _visible_adv_ids(db, user)
    if not visible:
        return set()
    rows = db.scalars(
        select(DimAwemeAccount.brand_id)
        .join(BridgeAdvertiserAweme, BridgeAdvertiserAweme.aweme_id == DimAwemeAccount.aweme_id)
        .where(
            BridgeAdvertiserAweme.advertiser_id.in_(visible),
            DimAwemeAccount.brand_id.is_not(None),
        )
        .distinct()
    ).all()
    return {item for item in rows if item is not None}


def _ensure_brand_visible(db: Session, user, brand: DimBrand) -> None:
    allowed = _visible_brand_ids(db, user)
    if allowed is not None and brand.id not in allowed:
        raise _forbidden("无权访问该品牌")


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


def _advertiser_ref(advertiser_id: str, advertiser: Advertiser | None, visible: bool) -> dict:
    return {
        "advertiserId": advertiser_id,
        # 名称/授权状态实时读 advertisers；取不到为 null，不造数
        "name": advertiser.name if advertiser else None,
        "authStatus": advertiser.auth_status if advertiser else None,
        "visible": visible,
    }


def _advertiser_map(db: Session, advertiser_ids: set[str]) -> dict[str, Advertiser]:
    if not advertiser_ids:
        return {}
    rows = db.scalars(
        select(Advertiser).where(Advertiser.advertiser_id.in_(advertiser_ids))
    ).all()
    return {row.advertiser_id: row for row in rows}


def _brand_awemes(db: Session, brand_id: int) -> list[DimAwemeAccount]:
    return list(
        db.scalars(
            select(DimAwemeAccount)
            .where(DimAwemeAccount.brand_id == brand_id)
            .order_by(DimAwemeAccount.aweme_id)
        ).all()
    )


# ---------------------------------------------------------------------------
# 品牌：列表 / 详情 / 新建 / 编辑 / 归档 / 画像
# ---------------------------------------------------------------------------


def _brand_metrics(db: Session, brand_ids: list[int]) -> dict[int, dict]:
    """品牌维度计数：抖音号数、主播去重数、千川账号去重数。"""
    result = {
        brand_id: {"awemeIds": set(), "advertiserIds": set()}
        for brand_id in brand_ids
    }
    if not brand_ids:
        return result

    aweme_rows = db.execute(
        select(DimAwemeAccount.brand_id, DimAwemeAccount.aweme_id).where(
            DimAwemeAccount.brand_id.in_(brand_ids)
        )
    ).all()
    for brand_id, aweme_id in aweme_rows:
        if brand_id in result:
            result[brand_id]["awemeIds"].add(aweme_id)

    adv_rows = db.execute(
        select(DimAwemeAccount.brand_id, BridgeAdvertiserAweme.advertiser_id)
        .join(BridgeAdvertiserAweme, BridgeAdvertiserAweme.aweme_id == DimAwemeAccount.aweme_id)
        .where(DimAwemeAccount.brand_id.in_(brand_ids))
        .distinct()
    ).all()
    for brand_id, advertiser_id in adv_rows:
        if brand_id in result:
            result[brand_id]["advertiserIds"].add(advertiser_id)
    return result


def _brand_aweme_map(db: Session, brand_ids: list[int]) -> dict[int, list[dict]]:
    """列表卡片用：每个品牌已绑定抖音号（按 aweme_id 稳定排序，第一个取头像）。"""
    result: dict[int, list[dict]] = {brand_id: [] for brand_id in brand_ids}
    if not brand_ids:
        return result
    rows = db.scalars(
        select(DimAwemeAccount)
        .where(DimAwemeAccount.brand_id.in_(brand_ids))
        .order_by(DimAwemeAccount.aweme_id)
    ).all()
    for row in rows:
        if row.brand_id not in result:
            continue
        result[row.brand_id].append(
            {
                "id": row.id,
                "awemeId": row.aweme_id,
                "awemeName": row.aweme_name,
                "nickname": row.aweme_name,
                "avatar": row.avatar,
                "avatarUrl": row.avatar,
                "avatarProxyUrl": _avatar_proxy_url(row.aweme_id),
            }
        )
    return result


def list_brands(
    db: Session,
    user,
    *,
    keyword: str = "",
    status: str = "active",
    category: str = "",
    profile_status: str = "",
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
        # 品牌基础字段 / 抖音号 / 千川账户（ID 或名称）都可搜
        adv_ids = select(Advertiser.advertiser_id).where(
            or_(Advertiser.advertiser_id.like(like), Advertiser.name.like(like))
        )
        aweme_ids_by_adv = select(BridgeAdvertiserAweme.aweme_id).where(
            BridgeAdvertiserAweme.advertiser_id.in_(adv_ids)
        )
        brand_ids_by_aweme = select(DimAwemeAccount.brand_id).where(
            or_(
                DimAwemeAccount.aweme_id.like(like),
                DimAwemeAccount.aweme_name.like(like),
                DimAwemeAccount.aweme_id.in_(aweme_ids_by_adv),
            )
        )
        query = query.where(
            or_(
                DimBrand.name.like(like),
                DimBrand.code.like(like),
                DimBrand.subtitle.like(like),
                DimBrand.id.in_(brand_ids_by_aweme),
            )
        )

    allowed = _visible_brand_ids(db, user)
    if allowed is not None:
        query = query.where(DimBrand.id.in_(allowed))

    brands = db.scalars(query.order_by(DimBrand.sort_order, DimBrand.id)).all()
    brand_ids = [item.id for item in brands]
    metrics = _brand_metrics(db, brand_ids)
    aweme_map = _brand_aweme_map(db, brand_ids)

    items = []
    for brand in brands:
        counts = metrics.get(brand.id, {"awemeIds": set(), "advertiserIds": set()})
        row = brand_dto(brand)
        row["awemeCount"] = len(counts["awemeIds"])
        row["advertiserCount"] = len(counts["advertiserIds"])
        # 前端品牌卡片：awemes[] 取第一个已绑定抖音号头像；qianchuanCount 与 advertiserCount 同口径
        row["awemes"] = aweme_map.get(brand.id, [])
        row["qianchuanCount"] = row["advertiserCount"]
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

    awemes = _brand_awemes(db, brand.id)
    aweme_ids = [item.aweme_id for item in awemes]
    bridges = (
        db.scalars(
            select(BridgeAdvertiserAweme)
            .where(BridgeAdvertiserAweme.aweme_id.in_(aweme_ids))
            .order_by(BridgeAdvertiserAweme.advertiser_id)
        ).all()
        if aweme_ids
        else []
    )
    advertisers = _advertiser_map(db, {item.advertiser_id for item in bridges})
    visible_adv = _visible_adv_ids(db, user)
    all_scope = _all_scope(user)

    aweme_payloads = []
    for aweme in awemes:
        adv_payloads = [
            _advertiser_ref(
                item.advertiser_id,
                advertisers.get(item.advertiser_id),
                all_scope or item.advertiser_id in visible_adv,
            )
            for item in bridges
            if item.aweme_id == aweme.aweme_id
        ]
        aweme_payloads.append(
            {
                "id": aweme.id,
                "awemeId": aweme.aweme_id,
                "awemeName": aweme.aweme_name,
                "avatar": aweme.avatar,
                # 前端兼容别名：nickname/avatarUrl/qianchuanAccounts
                "nickname": aweme.aweme_name,
                "avatarUrl": aweme.avatar,
                "brandId": aweme.brand_id,
                "lastSeenAt": _iso(aweme.last_seen_at),
                "advertisers": adv_payloads,
                "qianchuanAccounts": adv_payloads,
            }
        )

    return {
        "brand": brand_dto(brand, with_profile=True),
        "summary": {
            "awemeCount": len(awemes),
            "advertiserCount": len({item.advertiser_id for item in bridges}),
        },
        # awemes 为前端当前读取的键；awemeAccounts 保留给已接入的调用方
        "awemeAccounts": aweme_payloads,
        "awemes": aweme_payloads,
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

    brand = DimBrand(
        code=code,
        name=name,
        subtitle=_text(payload.get("subtitle"), 160),
        category=category,
        logo_url=_text(payload.get("logoUrl"), 512) or None,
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
            _ensure_no_awemes(db, brand)

    category = brand.category
    if "category" in payload:
        category = _text(payload.get("category"), 32)
        if category and category not in INDUSTRY_CATEGORIES:
            raise _bad("category", f"品类只支持 {'/'.join(INDUSTRY_CATEGORIES)}")

    changes = {}
    for field, value in (("name", name), ("status", status), ("category", category)):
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


def _ensure_no_awemes(db: Session, brand: DimBrand) -> None:
    count = db.scalar(
        select(func.count(DimAwemeAccount.id)).where(DimAwemeAccount.brand_id == brand.id)
    )
    if count:
        raise _conflict(
            "BRAND_HAS_AWEMES",
            f"请先解绑 {int(count)} 个抖音号",
            awemeCount=int(count),
        )


def archive_brand(db: Session, user, brand_id: int) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    if brand.status != "archived":
        _ensure_no_awemes(db, brand)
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
# 品牌 ↔ 抖音号
# ---------------------------------------------------------------------------


def _get_aweme(db: Session, aweme_id: str) -> DimAwemeAccount:
    row = db.scalars(
        select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == aweme_id)
    ).first()
    if row is None:
        raise BrandError("抖音号不存在，请先同步授权抖音号", status_code=404)
    return row


def _get_brand_aweme(db: Session, brand: DimBrand, aweme_id: str) -> DimAwemeAccount:
    aweme = _get_aweme(db, aweme_id)
    if aweme.brand_id != brand.id:
        raise BrandError("该抖音号未绑定当前品牌", status_code=404)
    return aweme


def bind_aweme(db: Session, user, brand_id: int, payload: dict) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)

    aweme_id = _text(payload.get("awemeId"), 64)
    if not aweme_id:
        raise _bad("awemeId", "必填")
    aweme = _get_aweme(db, aweme_id)

    if aweme.brand_id == brand.id:
        raise _conflict("AWEME_ALREADY_BOUND", "该抖音号已绑定本品牌", brandId=brand.id)
    if aweme.brand_id is not None:
        other = db.get(DimBrand, aweme.brand_id)
        raise _conflict(
            "AWEME_IN_OTHER_BRAND",
            f"该抖音号已归属品牌：{other.name if other else aweme.brand_id}",
            brandId=aweme.brand_id,
        )

    aweme.brand_id = brand.id
    aweme.updated_at = utcnow()
    db.commit()
    db.refresh(aweme)
    write_audit(
        db,
        user,
        action="brand:aweme_bind",
        resource_type="brand",
        resource_id=str(brand.id),
        detail={"awemeId": aweme_id},
    )
    return {
        "id": aweme.id,
        "awemeId": aweme.aweme_id,
        "awemeName": aweme.aweme_name,
        "avatar": aweme.avatar,
        "brandId": aweme.brand_id,
        "lastSeenAt": _iso(aweme.last_seen_at),
    }


def unbind_aweme(db: Session, user, brand_id: int, aweme_id: str) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    aweme = _get_brand_aweme(db, brand, aweme_id)

    aweme.brand_id = None
    aweme.updated_at = utcnow()
    db.commit()
    write_audit(
        db,
        user,
        action="brand:aweme_unbind",
        resource_type="brand",
        resource_id=str(brand.id),
        detail={"awemeId": aweme_id},
    )
    return {"awemeId": aweme_id, "removed": True}


# ---------------------------------------------------------------------------
# 抖音号同步 / 下拉 / 账户反查
# ---------------------------------------------------------------------------


def _upsert_aweme(
    db: Session,
    *,
    aweme_id: str,
    name: str,
    avatar: str,
    source: str,
    advertiser_id: str,
    seen_at: datetime,
) -> None:
    """抖音号与「千川账号↔抖音号」关系幂等 upsert，不动 brand_id（绑定由人工完成）。"""
    aweme = db.scalars(
        select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == aweme_id)
    ).first()
    if aweme is None:
        aweme = DimAwemeAccount(aweme_id=aweme_id)
        db.add(aweme)
        db.flush()
    if name:
        aweme.aweme_name = str(name).strip()[:128]
    if avatar:
        aweme.avatar = str(avatar).strip()[:512]
    aweme.last_seen_at = seen_at
    aweme.updated_at = seen_at

    bridge = db.scalars(
        select(BridgeAdvertiserAweme).where(
            BridgeAdvertiserAweme.advertiser_id == advertiser_id,
            BridgeAdvertiserAweme.aweme_id == aweme_id,
        )
    ).first()
    if bridge is None:
        db.add(
            BridgeAdvertiserAweme(
                advertiser_id=advertiser_id,
                aweme_id=aweme_id,
                source=source,
                last_seen_at=seen_at,
            )
        )
    else:
        bridge.source = source or bridge.source
        bridge.last_seen_at = seen_at
        bridge.updated_at = seen_at


def _fetch_authorized_awemes(
    db: Session, advertiser_id: str, token: str
) -> tuple[list[dict], dict | None]:
    """授权抖音号接口：返回 (抖音号列表, 错误{code,message,requestId})。

    单账户失败只回结构错误，不抛异常、不中断整轮同步。
    """
    from app.datasource.base import SourceStatus
    from app.datasource.qianchuan import QianchuanSource

    if not token:
        return [], {"code": None, "message": "缺少千川 access_token", "requestId": ""}
    try:
        source = QianchuanSource(db, access_token=token)
        result = source.fetch_aweme_authorized(advertiser_id)
    except Exception as exc:  # 单个账户异常不能拖垮整轮
        logger.warning("授权抖音号拉取异常 advertiser=%s：%s", advertiser_id, exc)
        return [], {"code": None, "message": f"拉取异常：{exc}", "requestId": ""}
    status = result.get("status")
    if status == SourceStatus.EMPTY:
        # 接口成功但没有授权抖音号：不算错误，交给 advertisers 兜底
        return [], None
    if status != SourceStatus.OK:
        return [], {
            "code": result.get("code"),
            "message": str(result.get("message") or "授权抖音号拉取失败"),
            "requestId": str(result.get("requestId") or ""),
        }
    awemes = [
        item
        for item in ((result.get("data") or {}).get("awemes") or [])
        if isinstance(item, dict) and item.get("awemeId")
    ]
    return awemes, None


def sync_aweme_accounts(db: Session, user) -> dict:
    """遍历当前用户可见的全部千川账号，逐个识别授权抖音号并落库。

    - 每个账户独立调用 `aweme/authorized/get`，单账户失败继续下一个；
    - 接口失败/无数据时用 advertisers.aweme_id/aweme_name/aweme_avatar 兜底；
    - 两者都没有的账户进 missing，不编造；
    - 返回逐账户 ok/count/source/error(code/message/requestId) 汇总。
    """
    from app.datasource.auth import resolve_access_token

    all_advertisers = db.scalars(select(Advertiser).order_by(Advertiser.id)).all()
    visible = _visible_adv_ids(db, user)
    advertisers = [item for item in all_advertisers if item.advertiser_id in visible]
    token = ""
    try:
        token = resolve_access_token(db) or ""
    except Exception as exc:
        logger.warning("读取千川 access_token 失败：%s", exc)

    seen_at = utcnow()
    errors: list[str] = []
    if not token:
        errors.append("缺少千川 access_token，仅使用 advertisers.aweme_id/aweme_name/aweme_avatar 兜底")

    linked = 0
    fallback = 0
    aweme_ids: set[str] = set()
    per_account: list[dict] = []

    for advertiser in advertisers:
        api_ids: set[str] = set()
        fallback_ids: set[str] = set()
        error: dict | None = None
        awemes: list[dict] = []
        if token:
            awemes, error = _fetch_authorized_awemes(db, advertiser.advertiser_id, token)
            if error:
                suffix = f" request_id={error['requestId']}" if error.get("requestId") else ""
                errors.append(f"{advertiser.advertiser_id}: {error['message']}{suffix}")
        else:
            error = {"code": None, "message": "缺少千川 access_token", "requestId": ""}

        for item in awemes:
            aweme_id = str(item.get("awemeId") or "").strip()
            if not aweme_id:
                continue
            api_ids.add(aweme_id)
            aweme_ids.add(aweme_id)
            name = str(item.get("name") or "")
            avatar = str(item.get("avatar") or "")
            # 接口没给名称/头像时，用同 aweme_id 的账户兜底字段补齐
            if advertiser.aweme_id == aweme_id:
                name = name or advertiser.aweme_name
                avatar = avatar or advertiser.aweme_avatar
            _upsert_aweme(
                db,
                aweme_id=aweme_id,
                name=name,
                avatar=avatar,
                source=AWEME_SOURCE_AUTHORIZED,
                advertiser_id=advertiser.advertiser_id,
                seen_at=seen_at,
            )
            linked += 1

        # 兜底：接口失败、无数据或漏返回时，用 advertisers 已落库的抖音号补齐
        if advertiser.aweme_id and advertiser.aweme_id not in api_ids:
            fallback_ids.add(advertiser.aweme_id)
            aweme_ids.add(advertiser.aweme_id)
            _upsert_aweme(
                db,
                aweme_id=advertiser.aweme_id,
                name=advertiser.aweme_name,
                avatar=advertiser.aweme_avatar,
                source=AWEME_SOURCE_ADVERTISER,
                advertiser_id=advertiser.advertiser_id,
                seen_at=seen_at,
            )
            fallback += 1

        count = len(api_ids | fallback_ids)
        if api_ids and fallback_ids:
            source = "mixed"
        elif api_ids:
            source = "authorized"
        elif fallback_ids:
            source = "fallback"
        else:
            source = ""
        # 前端同步明细表直接读扁平的 code/message/requestId；error 保留结构化版本
        code = error.get("code") if error else 0
        message = str(error.get("message") or "") if error else ""
        if not count and not error:
            message = "未识别到授权抖音号：接口无数据且 advertisers.aweme_id 为空"
        per_account.append(
            {
                "advertiserId": advertiser.advertiser_id,
                "name": advertiser.name,
                "ok": count > 0,
                "count": count,
                "source": source,
                "error": error,
                "code": code,
                "message": message,
                "requestId": str(error.get("requestId") or "") if error else "",
            }
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.error("抖音号同步写库失败：%s", exc)
        raise BrandError("抖音号同步写库失败，请稍后重试", status_code=409) from exc

    missing = [item["advertiserId"] for item in per_account if not item["count"]]
    failed_accounts = [item for item in per_account if not item["ok"]]
    result = {
        "advertiserCount": len(advertisers),
        "awemeCount": len(aweme_ids),
        "linked": linked,
        "fallback": fallback,
        "errors": errors,
        # advertisers/results 同内容：前端历史上两个键都读过
        "advertisers": per_account,
        "results": per_account,
        "failedAccounts": failed_accounts,
        "missing": missing,
    }
    write_audit(
        db,
        user,
        action="brand:aweme_sync",
        resource_type="brand",
        resource_id="",
        detail=result,
    )
    return result


def _avatar_proxy_url(aweme_id: str) -> str:
    """后端头像代理地址：抖音签名直链会过期，前端 <img> 用这个。"""
    prefix = (settings.api_prefix or "/api/v1").rstrip("/")
    return f"{prefix}/brands/awemes/{urllib.parse.quote(aweme_id, safe='')}/avatar"


def aweme_options(db: Session, user) -> dict:
    """返回池子里全部已识别抖音号（含已绑定其他品牌），供页面勾选绑定。

    每个抖音号带：昵称/头像/头像代理地址/关联千川账户（含可见标记）/
    已绑定品牌 boundBrandId、boundBrandName。
    """
    awemes = db.scalars(select(DimAwemeAccount).order_by(DimAwemeAccount.aweme_id)).all()
    aweme_ids = [item.aweme_id for item in awemes]
    bridges = (
        db.scalars(
            select(BridgeAdvertiserAweme).where(BridgeAdvertiserAweme.aweme_id.in_(aweme_ids))
        ).all()
        if aweme_ids
        else []
    )
    advertisers = _advertiser_map(db, {item.advertiser_id for item in bridges})
    brands = {item.id: item for item in db.scalars(select(DimBrand)).all()}
    visible_adv = _visible_adv_ids(db, user)
    all_scope = _all_scope(user)

    items = []
    for aweme in awemes:
        adv_payloads = [
            _advertiser_ref(
                item.advertiser_id,
                advertisers.get(item.advertiser_id),
                all_scope or item.advertiser_id in visible_adv,
            )
            for item in bridges
            if item.aweme_id == aweme.aweme_id
        ]
        brand = brands.get(aweme.brand_id) if aweme.brand_id else None
        items.append(
            {
                "id": aweme.id,
                "awemeId": aweme.aweme_id,
                "awemeName": aweme.aweme_name,
                # 前端当前读取字段
                "nickname": aweme.aweme_name,
                "avatar": aweme.avatar,
                "avatarUrl": aweme.avatar,
                "avatarProxyUrl": _avatar_proxy_url(aweme.aweme_id),
                "advertiserIds": [item["advertiserId"] for item in adv_payloads],
                "advertisers": adv_payloads,
                "qianchuanAccounts": adv_payloads,
                "brandId": aweme.brand_id,
                "brandName": brand.name if brand else None,
                "boundBrandId": aweme.brand_id,
                "boundBrandName": brand.name if brand else None,
                "lastSeenAt": _iso(aweme.last_seen_at),
            }
        )
    return {"items": items, "total": len(items)}


# 头像代理：只在服务端拉取 DB 里登记的头像地址，不做任意 URL 转发
_AVATAR_CACHE: dict[str, tuple[float, bytes, str]] = {}
_AVATAR_TTL_SECONDS = 6 * 3600
_MAX_AVATAR_BYTES = 5 * 1024 * 1024


def fetch_aweme_avatar(db: Session, aweme_id: str) -> tuple[bytes, str]:
    """代理抖音号头像，避免签名直链过期导致裂图。失败/无头像一律 404。"""
    row = db.scalars(
        select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == aweme_id)
    ).first()
    url = (row.avatar or "").strip() if row else ""
    if not url:
        raise BrandError("该抖音号暂无可用头像", status_code=404)

    cached = _AVATAR_CACHE.get(url)
    now = time.time()
    if cached and now - cached[0] < _AVATAR_TTL_SECONDS:
        return cached[1], cached[2]

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise BrandError("头像地址不可用", status_code=404)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=8) as response:
            data = response.read(_MAX_AVATAR_BYTES + 1)
            content_type = str(response.headers.get("Content-Type") or "image/jpeg")
    except Exception as exc:
        logger.warning("抖音号头像拉取失败 aweme_id=%s：%s", aweme_id, exc)
        raise BrandError("头像拉取失败或已过期", status_code=404) from exc
    if len(data) > _MAX_AVATAR_BYTES:
        raise BrandError("头像文件过大", status_code=404)
    if not content_type.startswith("image/"):
        content_type = "image/jpeg"
    _AVATAR_CACHE[url] = (now, data, content_type)
    return data, content_type


def brand_by_advertiser(db: Session, user, advertiser_id: str) -> dict:
    """千川账户 → 所属品牌（经抖音号关系反查）；无归属返回 brand: null。"""
    rows = db.scalars(
        select(DimAwemeAccount)
        .join(BridgeAdvertiserAweme, BridgeAdvertiserAweme.aweme_id == DimAwemeAccount.aweme_id)
        .where(
            BridgeAdvertiserAweme.advertiser_id == advertiser_id,
            DimAwemeAccount.brand_id.is_not(None),
        )
    ).all()
    if not rows:
        return {"brand": None}
    if not _all_scope(user) and advertiser_id not in _visible_adv_ids(db, user):
        # 无权限账户不泄露所属品牌
        return {"brand": None}
    brand_ids = [item.brand_id for item in rows if item.brand_id]
    brand = db.scalars(
        select(DimBrand)
        .where(DimBrand.id.in_(set(brand_ids)))
        .order_by(DimBrand.sort_order, DimBrand.id)
    ).first()
    if brand is None:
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
    - seed 的 accounts/hosts 均为空数组，不编造抖音号/千川账号/主播。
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
