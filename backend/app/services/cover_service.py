"""素材封面代理：白名单域名 + 本地短时缓存。

背景：千川素材接口返回的 cover_image.image_url 是带 `x-expires` 的签名 URL，
实测有效期约 1 小时，直接丢给前端 <img> 会在过期后必然裂图。

策略：
- 只代理白名单图片 CDN 的 https 地址，避免被当成开放代理；
- 缓存文件按「素材 ID + 内容 sha1」命名，元数据记录过期时间；
- 缓存有效期取 min(45 分钟, 签名过期 - 5 分钟)，保证短于签名有效期；
- 缓存失效时先复用素材池里尚未过期的 cover_url，再退回平台重新取签名；
- 取不到新地址但本地有旧图时降级返回旧图（stale），不让表格裂图。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import urllib.request

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import BridgePlanMaterial
from app.models.live import LiveMaterialPoolItem
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)

# 只允许千川/抖音图片 CDN；子域名按后缀匹配
ALLOWED_IMAGE_DOMAINS = (
    "douyinpic.com",
    "creativityeco.com",
    "douyincdn.com",
    "byteimg.com",
    "pstatp.com",
    "snssdk.com",
    # 商品主图（抖店/千川商品库）所在 CDN，商品图代理复用同一份白名单
    "ecombdimg.com",
)
MAX_IMAGE_BYTES = 8 * 1024 * 1024
CACHE_DIR = Path("data/cover_cache")
CACHE_TTL_SECONDS = 45 * 60
EXPIRY_GUARD_SECONDS = 5 * 60
MIN_TTL_SECONDS = 60
REFRESH_MAX_PAGES = 20
DOWNLOAD_TIMEOUT = 20
_SAFE_ID = re.compile(r"^\d{1,25}$")
_LOCK = threading.Lock()


def _meta_path(material_id: str) -> Path:
    return CACHE_DIR / f"{material_id}.json"


def _bin_path(material_id: str, digest: str) -> Path:
    return CACHE_DIR / f"{material_id}_{digest[:16]}.bin"


def _allowed_url(url: str) -> bool:
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(host == domain or host.endswith("." + domain) for domain in ALLOWED_IMAGE_DOMAINS)


def _url_expires_at(url: str) -> int:
    try:
        values = parse_qs(urlparse(url).query).get("x-expires") or []
        return int(values[0]) if values else 0
    except (TypeError, ValueError):
        return 0


def _read_meta(material_id: str) -> dict:
    path = _meta_path(material_id)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_meta(material_id: str, meta: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _meta_path(material_id)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _load_cached(material_id: str) -> tuple[bytes, dict] | None:
    meta = _read_meta(material_id)
    digest = str(meta.get("hash") or "")
    if not digest:
        return None
    path = _bin_path(material_id, digest)
    if not path.exists():
        return None
    try:
        return path.read_bytes(), meta
    except OSError:
        return None


def _download(url: str) -> tuple[bytes, str]:
    if not _allowed_url(url):
        raise ValueError("封面地址不在白名单")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
        content_type = (response.headers.get("Content-Type") or "").lower()
        if content_type and not content_type.startswith("image/"):
            raise ValueError(f"非图片内容：{content_type}")
        data = response.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("封面超过 8MB 上限")
    return data, content_type or "image/jpeg"


def _pool_cover_url(db: Session, advertiser_id: str, material_id: str) -> str:
    row = db.scalar(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.material_id == str(material_id),
        )
    )
    return (row.cover_url or "") if row else ""


def _bind_rows(db: Session, advertiser_id: str, material_id: str) -> list[BridgePlanMaterial]:
    return list(
        db.scalars(
            select(BridgePlanMaterial)
            .where(
                BridgePlanMaterial.advertiser_id == str(advertiser_id),
                BridgePlanMaterial.material_id == str(material_id),
            )
            .order_by(BridgePlanMaterial.last_seen_at.desc())
        ).all()
    )


def _bridge_cover_url(db: Session, advertiser_id: str, material_id: str) -> str:
    """商品库素材的封面：bridge_plan_material 里同步时记录的签名地址。"""
    for row in _bind_rows(db, advertiser_id, material_id):
        if row.cover_url:
            return row.cover_url
    return ""


def _best_cover_url(db: Session, advertiser_id: str, material_id: str) -> str:
    """素材池与计划关系表都可能有封面，取签名过期时间最晚的一条。"""
    urls = [
        url
        for url in (
            _pool_cover_url(db, advertiser_id, material_id),
            _bridge_cover_url(db, advertiser_id, material_id),
        )
        if url
    ]
    return max(urls, key=_url_expires_at) if urls else ""


def _save_cover_url(db: Session, advertiser_id: str, material_id: str, cover: str) -> None:
    """回写所有持有点：直播素材池 + 计划-素材关系（商品库素材）。"""
    changed = False
    pool = db.scalar(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.material_id == str(material_id),
        )
    )
    if pool is not None and pool.cover_url != cover[:500]:
        pool.cover_url = cover[:500]
        changed = True
    for row in _bind_rows(db, advertiser_id, material_id):
        if row.cover_url != cover[:512]:
            row.cover_url = cover[:512]
            changed = True
    if not changed:
        return
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - 回写失败不影响本次返回
        db.rollback()


def _refresh_cover_url(db: Session, advertiser_id: str, material_id: str) -> str:
    """缓存失效时回平台重取签名地址。

    商品库素材只出现在计划-素材关系表里，必须按它所属计划（商品计划 /
    直播计划）去 ad/material/get 找；找不到再退回扫账户下的直播计划。
    """
    token = mbs._access_token(db)
    if not token:
        return ""
    candidates: list[tuple[str, str]] = []
    for row in _bind_rows(db, advertiser_id, material_id):
        if row.plan_id:
            goal = (
                "VIDEO_PROM_GOODS"
                if row.plan_type == "product"
                else "LIVE_PROM_GOODS"
            )
            candidates.append((row.plan_id, goal))
    ads, _error = mbs._ad_ids(str(advertiser_id), token)
    for ad_id in ads[: mbs.MAX_AD_IDS]:
        candidates.append((ad_id, "LIVE_PROM_GOODS"))

    seen: set[tuple[str, str]] = set()
    for ad_id, goal in candidates:
        if (ad_id, goal) in seen:
            continue
        seen.add((ad_id, goal))
        for page in range(1, REFRESH_MAX_PAGES + 1):
            body, _err = mbs._get(
                mbs.MATERIAL_PATH,
                {
                    "advertiser_id": str(advertiser_id),
                    "ad_id": ad_id,
                    "marketing_goal": goal,
                    "filtering": json.dumps({"material_type": "VIDEO"}),
                    "page": page,
                    "page_size": 100,
                },
                token,
            )
            if body is None:
                break
            data = body.get("data") or {}
            for info in data.get("ad_material_infos") or []:
                video = (info.get("material_info") or {}).get("video_material") or {}
                if str(video.get("material_id") or "") != str(material_id):
                    continue
                cover = (video.get("cover_image") or {}).get("image_url") or ""
                if not cover:
                    continue
                _save_cover_url(db, advertiser_id, material_id, cover)
                return cover
            page_info = data.get("page_info") or {}
            total_page = int(page_info.get("total_page") or 1)
            if page >= total_page:
                break
            time.sleep(0.2)
    return ""


def get_cover(db: Session, advertiser_id: str, material_id: str) -> dict:
    """返回 {ok, data, contentType, hash, cache, maxAge, error}。"""
    advertiser_id = str(advertiser_id or "")
    material_id = str(material_id or "")
    if not advertiser_id.isdigit() or not _SAFE_ID.match(material_id):
        return {"ok": False, "error": "素材 ID 非法"}

    now = int(time.time())
    cached = _load_cached(material_id)
    if cached and int((cached[1] or {}).get("expiresAt") or 0) > now:
        data, meta = cached
        return {
            "ok": True,
            "data": data,
            "contentType": meta.get("contentType") or "image/jpeg",
            "hash": meta.get("hash") or "",
            "cache": "hit",
            "maxAge": max(int(meta["expiresAt"]) - now, 0),
        }

    with _LOCK:
        # 等锁期间可能已被别的请求刷新
        cached = _load_cached(material_id)
        if cached and int((cached[1] or {}).get("expiresAt") or 0) > now:
            data, meta = cached
            return {
                "ok": True,
                "data": data,
                "contentType": meta.get("contentType") or "image/jpeg",
                "hash": meta.get("hash") or "",
                "cache": "hit",
                "maxAge": max(int(meta["expiresAt"]) - now, 0),
            }

        url = _best_cover_url(db, advertiser_id, material_id)
        expires_at = _url_expires_at(url)
        if not _allowed_url(url) or expires_at <= now + EXPIRY_GUARD_SECONDS:
            refreshed = _refresh_cover_url(db, advertiser_id, material_id)
            if refreshed:
                url = refreshed
                expires_at = _url_expires_at(url)

        error = ""
        if _allowed_url(url) and expires_at > now + MIN_TTL_SECONDS:
            try:
                data, content_type = _download(url)
                digest = hashlib.sha1(data).hexdigest()
                ttl = min(
                    CACHE_TTL_SECONDS,
                    max(expires_at - EXPIRY_GUARD_SECONDS - now, MIN_TTL_SECONDS),
                )
                meta = {
                    "hash": digest,
                    "contentType": content_type,
                    "savedAt": now,
                    "expiresAt": now + ttl,
                    "sourceUrl": url[:500],
                }
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                target = _bin_path(material_id, digest)
                tmp = target.with_suffix(".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, target)
                _write_meta(material_id, meta)
                return {
                    "ok": True,
                    "data": data,
                    "contentType": content_type,
                    "hash": digest,
                    "cache": "miss",
                    "maxAge": ttl,
                }
            except Exception as exc:  # noqa: BLE001 - 上游不稳定，统一降级
                error = str(exc)
                logger.debug("cover download failed material=%s: %s", material_id, exc)

        if cached:
            data, meta = cached
            return {
                "ok": True,
                "data": data,
                "contentType": meta.get("contentType") or "image/jpeg",
                "hash": meta.get("hash") or "",
                "cache": "stale",
                "maxAge": 60,
            }
        return {"ok": False, "error": error or "未取到封面地址"}
