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
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.permissions import DataScope
from app.models.advertising import Advertiser
from app.models.brand import (
    BRAND_STATUSES,
    HOST_BINDING_STATUSES,
    PROFILE_KEYS,
    PROFILE_STATUSES,
    BridgeAdvertiserAweme,
    BridgeAwemeHost,
    DimAwemeAccount,
    DimBrand,
)
from app.models.live_recording import LiveHost
from app.services import live_recording_service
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


def _host_dto(binding: BridgeAwemeHost, host: LiveHost | None) -> dict:
    return {
        "hostId": binding.host_id,
        "name": (host.name if host else "") or "",
        "aliases": [item for item in ((host.aliases if host else "") or "").split(",") if item],
        "enabled": bool(host.enabled) if host else False,
        "isPrimary": bool(binding.is_primary),
        "effectiveFrom": _iso_date(binding.effective_from),
        "effectiveTo": _iso_date(binding.effective_to),
        "status": binding.status,
        "note": binding.note,
    }


def _host_map(db: Session, host_ids: set[str]) -> dict[str, LiveHost]:
    if not host_ids:
        return {}
    rows = db.scalars(select(LiveHost).where(LiveHost.host_id.in_(host_ids))).all()
    return {row.host_id: row for row in rows}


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
        brand_id: {"awemeIds": set(), "hostIds": set(), "advertiserIds": set()}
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

    host_rows = db.execute(
        select(DimAwemeAccount.brand_id, BridgeAwemeHost.host_id)
        .join(BridgeAwemeHost, BridgeAwemeHost.aweme_id == DimAwemeAccount.aweme_id)
        .where(DimAwemeAccount.brand_id.in_(brand_ids))
        .distinct()
    ).all()
    for brand_id, host_id in host_rows:
        if brand_id in result:
            result[brand_id]["hostIds"].add(host_id)
    return result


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
    metrics = _brand_metrics(db, [item.id for item in brands])

    items = []
    for brand in brands:
        counts = metrics.get(brand.id, {"awemeIds": set(), "hostIds": set(), "advertiserIds": set()})
        host_count = len(counts["hostIds"])
        if has_host is True and host_count == 0:
            continue
        if has_host is False and host_count > 0:
            continue
        row = brand_dto(brand)
        row["awemeCount"] = len(counts["awemeIds"])
        row["hostCount"] = host_count
        row["advertiserCount"] = len(counts["advertiserIds"])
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
    bindings = (
        db.scalars(
            select(BridgeAwemeHost)
            .where(BridgeAwemeHost.aweme_id.in_(aweme_ids))
            .order_by(BridgeAwemeHost.id)
        ).all()
        if aweme_ids
        else []
    )
    advertisers = _advertiser_map(db, {item.advertiser_id for item in bridges})
    hosts = _host_map(db, {item.host_id for item in bindings})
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
        host_payloads = [
            _host_dto(item, hosts.get(item.host_id))
            for item in bindings
            if item.aweme_id == aweme.aweme_id
        ]
        aweme_payloads.append(
            {
                "id": aweme.id,
                "awemeId": aweme.aweme_id,
                "awemeName": aweme.aweme_name,
                "avatar": aweme.avatar,
                "brandId": aweme.brand_id,
                "lastSeenAt": _iso(aweme.last_seen_at),
                "hostCount": len(host_payloads),
                "advertisers": adv_payloads,
                "hosts": host_payloads,
            }
        )

    return {
        "brand": brand_dto(brand, with_profile=True),
        "summary": {
            "awemeCount": len(awemes),
            "hostCount": len({item.host_id for item in bindings}),
            "advertiserCount": len({item.advertiser_id for item in bridges}),
        },
        "awemeAccounts": aweme_payloads,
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
# 抖音号 ↔ 主播
# ---------------------------------------------------------------------------


def _get_binding(db: Session, aweme: DimAwemeAccount, host_id: str) -> BridgeAwemeHost:
    binding = db.scalars(
        select(BridgeAwemeHost).where(
            BridgeAwemeHost.aweme_id == aweme.aweme_id,
            BridgeAwemeHost.host_id == host_id,
        )
    ).first()
    if binding is None:
        raise BrandError("主播绑定关系不存在", status_code=404)
    return binding


def _clear_primary(db: Session, aweme: DimAwemeAccount, keep_id: int | None = None) -> None:
    rows = db.scalars(
        select(BridgeAwemeHost).where(
            BridgeAwemeHost.aweme_id == aweme.aweme_id,
            BridgeAwemeHost.is_primary.is_(True),
        )
    ).all()
    for row in rows:
        if keep_id is not None and row.id == keep_id:
            continue
        row.is_primary = False


def bind_aweme_host(db: Session, user, brand_id: int, aweme_id: str, payload: dict) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    aweme = _get_brand_aweme(db, brand, aweme_id)

    host_payload = payload.get("host")
    if isinstance(host_payload, dict):
        host_id = _text(host_payload.get("hostId"), 64) or _text(host_payload.get("host_id"), 64)
        if not host_id:
            raise _bad("host.hostId", "新建主播时必须提供 hostId")
        if db.get(LiveHost, host_id) is None:
            # 复用主播台账写入（live_host 是唯一主数据），不复制主播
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
        select(BridgeAwemeHost).where(
            BridgeAwemeHost.aweme_id == aweme.aweme_id,
            BridgeAwemeHost.host_id == host_id,
        )
    ).first()
    already_bound = binding is not None
    if binding is None:
        binding = BridgeAwemeHost(aweme_id=aweme.aweme_id, host_id=host_id)
        db.add(binding)
        db.flush()

    if is_primary:
        _clear_primary(db, aweme, keep_id=binding.id)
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
        raise _conflict("HOST_BOUND", "该主播已绑定此抖音号") from exc
    db.refresh(binding)
    write_audit(
        db,
        user,
        action="brand:aweme_host_bind",
        resource_type="brand",
        resource_id=str(brand.id),
        detail={"awemeId": aweme.aweme_id, "hostId": host_id, "isPrimary": bool(binding.is_primary)},
    )
    dto = _host_dto(binding, host)
    dto["alreadyBound"] = already_bound
    return dto


def unbind_aweme_host(db: Session, user, brand_id: int, aweme_id: str, host_id: str) -> dict:
    brand = _get_brand(db, brand_id)
    _ensure_brand_visible(db, user, brand)
    aweme = _get_brand_aweme(db, brand, aweme_id)
    binding = _get_binding(db, aweme, host_id)
    db.delete(binding)
    db.commit()
    write_audit(
        db,
        user,
        action="brand:aweme_host_unbind",
        resource_type="brand",
        resource_id=str(brand.id),
        detail={"awemeId": aweme.aweme_id, "hostId": host_id},
    )
    return {"awemeId": aweme.aweme_id, "hostId": host_id, "removed": True}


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
) -> tuple[list[dict], str]:
    """授权抖音号接口：返回 [{awemeId,name,avatar}]；失败只回错误文本，不中断整轮同步。"""
    from app.datasource.base import SourceStatus
    from app.datasource.qianchuan import QianchuanSource

    try:
        source = QianchuanSource(db, access_token=token)
        result = source.fetch_aweme_authorized(advertiser_id)
    except Exception as exc:  # 单个账户异常不能拖垮整轮
        logger.warning("授权抖音号拉取异常 advertiser=%s：%s", advertiser_id, exc)
        return [], f"拉取异常：{exc}"
    if result.get("status") != SourceStatus.OK:
        return [], str(result.get("message") or "授权抖音号拉取失败")
    awemes = [
        item
        for item in ((result.get("data") or {}).get("awemes") or [])
        if isinstance(item, dict) and item.get("awemeId")
    ]
    return awemes, ""


def sync_aweme_accounts(db: Session, user) -> dict:
    """识别所有千川账号授权的抖音号并落库；接口失败时用 advertisers.aweme_id 兜底。"""
    from app.datasource.auth import resolve_access_token

    advertisers = db.scalars(select(Advertiser).order_by(Advertiser.id)).all()
    token = ""
    try:
        token = resolve_access_token(db) or ""
    except Exception as exc:
        logger.warning("读取千川 access_token 失败：%s", exc)

    seen_at = utcnow()
    errors: list[str] = []
    if not token:
        errors.append("缺少千川 access_token，仅使用 advertisers.aweme_id 兜底")

    linked = 0
    fallback = 0
    aweme_ids: set[str] = set()
    for advertiser in advertisers:
        api_ids: set[str] = set()
        if token:
            awemes, error = _fetch_authorized_awemes(db, advertiser.advertiser_id, token)
            if error:
                errors.append(f"{advertiser.advertiser_id}: {error}")
            for item in awemes:
                aweme_id = str(item.get("awemeId") or "").strip()
                if not aweme_id:
                    continue
                api_ids.add(aweme_id)
                aweme_ids.add(aweme_id)
                _upsert_aweme(
                    db,
                    aweme_id=aweme_id,
                    name=str(item.get("name") or ""),
                    avatar=str(item.get("avatar") or ""),
                    source=AWEME_SOURCE_AUTHORIZED,
                    advertiser_id=advertiser.advertiser_id,
                    seen_at=seen_at,
                )
                linked += 1
        # 兜底：advertisers 上已落库的 aweme_id 覆盖接口失败/未返回的账户
        if advertiser.aweme_id and advertiser.aweme_id not in api_ids:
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

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.error("抖音号同步写库失败：%s", exc)
        raise BrandError("抖音号同步写库失败，请稍后重试", status_code=409) from exc

    result = {
        "advertiserCount": len(advertisers),
        "awemeCount": len(aweme_ids),
        "linked": linked,
        "fallback": fallback,
        "errors": errors,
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


def aweme_options(db: Session, user) -> dict:
    """所有已识别抖音号 + 关联千川账号 + 已绑定品牌，供页面选择绑定。"""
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
    visible_brands = _visible_brand_ids(db, user)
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
        # bound 用户：只列出「已属可见品牌」或「有可见千川账号」的抖音号
        if not all_scope:
            brand_visible = aweme.brand_id is not None and (
                visible_brands is None or aweme.brand_id in visible_brands
            )
            if not brand_visible and not any(item["visible"] for item in adv_payloads):
                continue
        brand = brands.get(aweme.brand_id) if aweme.brand_id else None
        items.append(
            {
                "id": aweme.id,
                "awemeId": aweme.aweme_id,
                "awemeName": aweme.aweme_name,
                "avatar": aweme.avatar,
                "brandId": aweme.brand_id,
                "brandName": brand.name if brand else None,
                "lastSeenAt": _iso(aweme.last_seen_at),
                "advertisers": adv_payloads,
            }
        )
    return {"items": items, "total": len(items)}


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
