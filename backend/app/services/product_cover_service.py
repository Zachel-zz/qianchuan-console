"""商品主图代理：规整地址 + 白名单下载 + 本地永久缓存。

背景：商品库 / 商品追投的商品缩略图此前直接把接口落库的 image_url 塞给
前端 <img>。千川商品图字段（uni_promotion/product/get 的 `img`、
uni_promotion/ad/product/get 的 product_info.product_image）在部分账户
返回的不是完整可直连地址：可能是 `//host/obj/...`、`host/obj/...`、
`/obj/...` 这类缺协议/域名的相对地址，也可能被包在 dict / list 里。
浏览器按相对地址请求本机 5173 必然 404，于是整列缩略图都是灰块（破图）。
素材封面早已通过 cover_service 代理规避同类问题，商品图缺少这条链路。

策略（与 cover_service 一致）：
- 只代理白名单图片 CDN 的 https 地址，避免变成开放代理；
- 地址先规整成绝对 URL（补协议/域名、兼容 dict/list），再下载；
- 图片字节按「账户 + 商品」落盘缓存，缓存命中直接返回，不回源；
- 回源失败但本地有旧图时降级返回旧图，不让表格裂图。
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import BridgePlanProduct, DimProduct
from app.services import cover_service

logger = logging.getLogger(__name__)

CACHE_DIR = Path("data/product_cover_cache")
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
# 抖店/千川商品图缺域名时的固定前缀（抖店开放平台文档给出的三选一）
DEFAULT_CDN_HOST = "https://p3-aio.ecombdimg.com"
IMAGE_TYPE_BY_SUFFIX = (
    (".png", "image/png"),
    (".webp", "image/webp"),
    (".gif", "image/gif"),
    (".jpeg", "image/jpeg"),
    (".jpg", "image/jpeg"),
)
_SAFE_ID = re.compile(r"^\d{1,25}$")
_BARE_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+/", re.IGNORECASE)


def _first_url(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("url_list", "urls", "url", "uri", "image_url"):
            if value.get(key):
                return _first_url(value[key])
        return ""
    if isinstance(value, (list, tuple)):
        for item in value:
            url = _first_url(item)
            if url:
                return url
        return ""
    return ""


def normalize_image_url(raw) -> str:
    """把千川/抖店返回的商品图字段规整成浏览器可直接访问的 https 绝对地址。"""
    url = _first_url(raw)
    if not url:
        return ""
    # 协议相对地址：//p3-aio.ecombdimg.com/obj/xxx
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("https://") or url.startswith("http://"):
        return url
    # 缺域名的桶内路径：/obj/xxx、tos-cn-i-xxx/xxx
    if url.startswith("/"):
        return DEFAULT_CDN_HOST + url
    # 缺协议但有域名：p3-aio.ecombdimg.com/obj/xxx
    if _BARE_HOST.match(url):
        return "https://" + url
    return f"{DEFAULT_CDN_HOST}/{url}"


def _cache_paths(advertiser_id: str, product_id: str) -> tuple[Path, Path]:
    base = CACHE_DIR / f"{advertiser_id}_{product_id}"
    return base.with_suffix(".bin"), base.with_suffix(".json")


def _read_cache(advertiser_id: str, product_id: str) -> tuple[bytes, str, dict] | None:
    bin_path, meta_path = _cache_paths(advertiser_id, product_id)
    if not bin_path.exists():
        return None
    meta: dict = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    try:
        return bin_path.read_bytes(), meta.get("contentType") or "image/jpeg", meta
    except OSError:
        return None


def _write_cache(
    advertiser_id: str, product_id: str, data: bytes, content_type: str, source: str
) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    bin_path, meta_path = _cache_paths(advertiser_id, product_id)
    tmp = bin_path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, bin_path)
    meta_tmp = meta_path.with_suffix(".tmp")
    meta_tmp.write_text(
        json.dumps({"source": source, "contentType": content_type}, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(meta_tmp, meta_path)


def _candidate_urls(db: Session, advertiser_id: str, product_id: str) -> list[str]:
    """商品维度表为主；为空时兜底到计划-商品关系表里同步到的预览图。"""
    urls: list[str] = []
    row = db.scalar(
        select(DimProduct).where(
            DimProduct.advertiser_id == advertiser_id,
            DimProduct.product_id == product_id,
        )
    )
    if row is not None:
        url = normalize_image_url(row.image_url)
        if url:
            urls.append(url)
    bridges = db.scalars(
        select(BridgePlanProduct)
        .where(
            BridgePlanProduct.advertiser_id == advertiser_id,
            BridgePlanProduct.product_id == product_id,
        )
        .order_by(BridgePlanProduct.last_seen_at.desc())
    ).all()
    for item in bridges:
        url = normalize_image_url(item.product_image)
        if url and url not in urls:
            urls.append(url)
    return [url for url in urls if url.startswith("https://")]


def _guess_content_type(url: str) -> str:
    lowered = url.split("?", 1)[0].lower()
    for suffix, content_type in IMAGE_TYPE_BY_SUFFIX:
        if lowered.endswith(suffix):
            return content_type
    return "image/jpeg"


def get_cover(db: Session, advertiser_id: str, product_id: str) -> dict:
    """返回 {ok, data, contentType, source, cache}；取不到图时 ok=False。"""
    advertiser_id = str(advertiser_id or "")
    product_id = str(product_id or "")
    if not _SAFE_ID.match(advertiser_id) or not _SAFE_ID.match(product_id):
        return {"ok": False, "error": "商品参数不合法"}

    cached = _read_cache(advertiser_id, product_id)
    urls = _candidate_urls(db, advertiser_id, product_id)
    # 存库地址没变且已有缓存：直接返回，避免每次翻页都回源
    if cached is not None and (not urls or cached[2].get("source") in urls):
        return {
            "ok": True,
            "data": cached[0],
            "contentType": cached[1],
            "source": cached[2].get("source") or "",
            "cache": "hit",
        }

    for url in urls:
        try:
            data, content_type = cover_service._download(url)
        except Exception as exc:  # noqa: BLE001 - 单个地址失败继续试下一个
            logger.info("商品图下载失败 %s：%s", url[:120], exc)
            continue
        if not content_type.startswith("image/"):
            content_type = _guess_content_type(url)
        _write_cache(advertiser_id, product_id, data, content_type, url)
        return {
            "ok": True,
            "data": data,
            "contentType": content_type,
            "source": url,
            "cache": "miss",
        }

    if cached is not None:
        # 回源失败但有旧图：降级返回，避免线上已缓存的缩略图消失
        return {
            "ok": True,
            "data": cached[0],
            "contentType": cached[1],
            "source": cached[2].get("source") or "",
            "cache": "stale",
        }
    return {"ok": False, "error": "商品图不可用"}
