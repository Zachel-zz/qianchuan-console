"""素材原片直链解析与本地缓存。

背景：千川 `uni_promotion/ad/material/get` 返回的 `video_material` 里除封面外还带
视频地址字段（不同账户/素材类型字段名不完全一致：video_url / url / play_url 等），
且与封面一样是带签名、约 1 小时过期的 URL，直接丢给前端必然播不了。

策略与 cover_service 保持一致，但产物是 mp4：
- 只解析白名单 CDN 的 https 地址，避免变成开放代理；
- 按「账户 + 素材 ID」落盘 `data/video_cache/{advertiser}/{material}.mp4`，
  元数据记录签名过期时间、下载时间、文件大小与命中字段名；
- 直链过期先复用未过期的缓存直链，再回平台按素材所属计划重取签名；
- 本地已有 mp4 时优先用文件，既省一次 CDN 请求，也让诊断线可以离线重跑。

对外只暴露三个动作：resolve_url / ensure_cached / video_meta。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs

import urllib.request

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, settings
from app.models.catalog import BridgePlanMaterial
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)

CACHE_DIR = BACKEND_DIR / "data" / "video_cache"
URL_TTL_SECONDS = 45 * 60
EXPIRY_GUARD_SECONDS = 5 * 60
REFETCH_MIN_SECONDS = 60
REFRESH_MAX_PAGES = 20
DOWNLOAD_TIMEOUT = 180
MAX_VIDEO_BYTES = 300 * 1024 * 1024
_SAFE_ID = re.compile(r"^\d{1,32}$")

# 视频 CDN：douyinvod / bytecdn 家族 + 抖音图片域名兜底
ALLOWED_VIDEO_DOMAINS = (
    "douyinvod.com",
    "douyinstatic.com",
    "bytecdn.com",
    "byteicdn.com",
    "byteimg.com",
    "zjcdn.com",
    "snssdk.com",
    "amemv.com",
    "pstatp.com",
    "ixigua.com",
)

# video_material 里可能承载直链的字段名，按优先级排列
VIDEO_URL_KEYS = (
    "video_url",
    "video_download_url",
    "download_url",
    "play_url",
    "main_url",
    "backup_url",
    "url",
)

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()

# 千川「获取视频素材」：带视频播放地址的接口。
# 注意：账户需在开放平台被授予 /file/video/ad/get 权限，否则返回 code=40002。
FILE_VIDEO_PATH = "/open_api/2/file/video/ad/get/"
# 权限缺失是账户级状态：命中 40002 后 10 分钟内直接回明确原因，不反复回源
PERMISSION_BLOCKED_TTL_SECONDS = 600
_PERMISSION_BLOCKED: dict[str, float] = {}
PERMISSION_MESSAGE = (
    "该账户授权里没有「素材管理 /file/video/ad/get」权限（千川返回 40002），"
    "原片直链取不到，无法在线播放或下载。"
)
PERMISSION_HINT = (
    "到巨量引擎开放平台 → 千川账户/应用授权页，重新授权时勾选「素材管理」"
    "相关权限（五个店铺账号都要），授权完成后重新点原片即可，无需改代码。"
)


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _dir_for(advertiser_id: str) -> Path:
    return CACHE_DIR / str(advertiser_id)


def _file_path(advertiser_id: str, material_id: str) -> Path:
    return _dir_for(advertiser_id) / f"{material_id}.mp4"


def _meta_path(advertiser_id: str, material_id: str) -> Path:
    return _dir_for(advertiser_id) / f"{material_id}.json"


def _load_meta(advertiser_id: str, material_id: str) -> dict:
    path = _meta_path(advertiser_id, material_id)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def _save_meta(advertiser_id: str, material_id: str, meta: dict) -> None:
    path = _meta_path(advertiser_id, material_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        logger.warning("写视频元数据失败 %s: %s", material_id, exc)


def _host_allowed(url: str) -> bool:
    try:
        host = (url.split("/")[2] or "").lower()
    except IndexError:
        return False
    return any(host == item or host.endswith("." + item) for item in ALLOWED_VIDEO_DOMAINS)


def _url_expiry(url: str) -> int:
    """从签名参数推断过期秒级时间戳；取不到按当前时间 + 45 分钟保守估。"""
    try:
        query = parse_qs(url.split("?", 1)[1]) if "?" in url else {}
    except IndexError:
        query = {}
    for key in ("x-expires", "expires", "Expires", "x-expire", "expire"):
        raw = (query.get(key) or [""])[0]
        if raw.isdigit():
            value = int(raw)
            # 有的字段给毫秒
            return value // 1000 if value > 10_000_000_000 else value
    return int(time.time()) + URL_TTL_SECONDS


def _pick_video_url(node, depth: int = 0, allow_any: bool = False) -> str:
    """在返回结构里找第一个可信视频地址（字段名不唯一，做宽匹配）。

    allow_any=True 用于用户自有代理：域名不可预知，只校验协议。
    """
    if depth > 5:
        return ""
    if isinstance(node, dict):
        for key in VIDEO_URL_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.startswith("http") and (allow_any or _host_allowed(value)):
                return value
            if isinstance(value, dict):
                nested = _pick_video_url(value, depth + 1, allow_any)
                if nested:
                    return nested
        for value in node.values():
            if isinstance(value, (dict, list)):
                found = _pick_video_url(value, depth + 1, allow_any)
                if found:
                    return found
    elif isinstance(node, list):
        for item in node:
            found = _pick_video_url(item, depth + 1, allow_any)
            if found:
                return found
    return ""


def _candidate_plans(db: Session, advertiser_id: str, material_id: str) -> list[tuple[str, str]]:
    """素材可能挂在多个计划下，商品计划与直播计划的 marketing_goal 不同。"""
    candidates: list[tuple[str, str]] = []
    rows = db.scalars(
        select(BridgePlanMaterial).where(
            BridgePlanMaterial.advertiser_id == str(advertiser_id),
            BridgePlanMaterial.material_id == str(material_id),
        )
    ).all()
    for row in rows:
        if not row.plan_id:
            continue
        goal = "VIDEO_PROM_GOODS" if row.plan_type == "product" else "LIVE_PROM_GOODS"
        candidates.append((row.plan_id, goal))
    return candidates


def _mark_permission_blocked(advertiser_id: str) -> None:
    _PERMISSION_BLOCKED[str(advertiser_id)] = time.time() + PERMISSION_BLOCKED_TTL_SECONDS


def _permission_blocked(advertiser_id: str) -> bool:
    until = _PERMISSION_BLOCKED.get(str(advertiser_id), 0.0)
    if until <= time.time():
        _PERMISSION_BLOCKED.pop(str(advertiser_id), None)
        return False
    return True


def _fetch_from_file_api(db: Session, advertiser_id: str, video_id: str) -> dict:
    """走「获取视频素材」接口要播放地址。

    实测 `uni_promotion/ad/material/get` 的 video_material 只有 video_id/aweme_item_id，
    不含直链；带直链的是 file/video/ad/get，但账户未授权时该接口返回 40002，
    这里把原因原样带出去，便于排查是权限问题还是素材问题。
    """
    if not video_id:
        return {"ok": False, "error": "素材没有 video_id，无法走视频素材接口"}
    if _permission_blocked(advertiser_id):
        return {
            "ok": False,
            "code": "no_permission",
            "error": PERMISSION_MESSAGE,
            "hint": PERMISSION_HINT,
        }
    token = mbs._access_token(db)
    if not token:
        return {"ok": False, "error": "缺少千川 access_token"}
    body, error = mbs._get(
        FILE_VIDEO_PATH,
        {
            "advertiser_id": str(advertiser_id),
            "filtering": json.dumps({"video_ids": [video_id]}),
            "page": 1,
            "page_size": 10,
        },
        token,
        ttl=0,
    )
    if body is None:
        raw = str(error or "")
        if "40002" in raw or "permission" in raw.lower():
            _mark_permission_blocked(advertiser_id)
            return {
                "ok": False,
                "code": "no_permission",
                "error": PERMISSION_MESSAGE,
                "hint": PERMISSION_HINT,
                "detail": raw[:300],
            }
        return {
            "ok": False,
            "error": f"视频素材接口不可用：{raw}" if raw else "视频素材接口不可用",
        }
    data = body.get("data") or {}
    items = data.get("list") or data.get("video_list") or []
    for item in items:
        if str(item.get("video_id") or "") not in ("", str(video_id)):
            continue
        url = _pick_video_url(item)
        if url:
            return {"ok": True, "url": url, "expiresAt": _url_expiry(url), "from": "file_api"}
    return {"ok": False, "error": "视频素材接口返回里没有可用地址"}


def _fetch_from_proxy(advertiser_id: str, material_id: str, video_id: str = "") -> dict:
    """用户自有直链代理：URL 里支持 {advertiserId}/{materialId}/{videoId} 占位。

    代理直接回视频流时把自身地址当直链用；回 JSON 时递归找 http 视频地址。
    """
    template = (settings.material_video_proxy_url or "").strip()
    if not template:
        return {"ok": False, "skip": True, "error": ""}
    target = (
        template.replace("{advertiserId}", str(advertiser_id))
        .replace("{materialId}", str(material_id))
        .replace("{videoId}", str(video_id or ""))
    )
    headers = {"User-Agent": "Mozilla/5.0"}
    for item in (settings.material_video_proxy_headers or "").split("|"):
        key, _, value = item.partition(":")
        if key.strip() and value.strip():
            headers[key.strip()] = value.strip()
    try:
        request = urllib.request.Request(target, headers=headers)
        with urllib.request.urlopen(
            request, timeout=float(settings.material_video_proxy_timeout or 15)
        ) as response:
            content_type = (response.headers.get("Content-Type") or "").lower()
            raw = response.read(4 * 1024 * 1024)
    except Exception as exc:  # noqa: BLE001 - 代理异常要能降级到官方接口
        logger.warning("直链代理调用失败 %s: %s", material_id, exc)
        return {"ok": False, "error": f"直链代理调用失败：{exc}"}

    if content_type.startswith("video/"):
        return {"ok": True, "url": target, "expiresAt": 0, "from": "proxy_stream"}

    try:
        payload = json.loads(raw.decode("utf-8", "ignore"))
    except ValueError:
        return {"ok": False, "error": "直链代理返回的不是 JSON，也不是视频流"}
    url = _pick_video_url(payload, allow_any=True)
    if not url:
        return {"ok": False, "error": "直链代理返回里没有可用视频地址"}
    return {"ok": True, "url": url, "expiresAt": _url_expiry(url), "from": "proxy"}


def _fetch_url_from_platform(db: Session, advertiser_id: str, material_id: str) -> dict:
    token = mbs._access_token(db)
    if not token:
        return {"ok": False, "error": "缺少千川 access_token"}

    candidates = _candidate_plans(db, advertiser_id, material_id)
    if not candidates:
        try:
            ads, _error = mbs._ad_ids(str(advertiser_id), token)
        except Exception as exc:  # noqa: BLE001 - 账户级兜底失败不影响主流程
            logger.warning("取计划列表失败 %s: %s", advertiser_id, exc)
            ads = []
        candidates = [(ad_id, "LIVE_PROM_GOODS") for ad_id in ads[: mbs.MAX_AD_IDS]]

    seen: set[tuple[str, str]] = set()
    for ad_id, goal in candidates:
        if (ad_id, goal) in seen:
            continue
        seen.add((ad_id, goal))
        for page in range(1, REFRESH_MAX_PAGES + 1):
            body, error = mbs._get(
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
                logger.info("拉计划素材失败 ad=%s goal=%s: %s", ad_id, goal, error)
                break
            data = body.get("data") or {}
            for info in data.get("ad_material_infos") or []:
                video = (info.get("material_info") or {}).get("video_material") or {}
                if str(video.get("material_id") or "") != str(material_id):
                    continue
                url = _pick_video_url(video)
                if not url:
                    # 计划素材接口只给 video_id，直链要从视频素材接口另取一次
                    video_id = str(video.get("video_id") or "")
                    logger.info(
                        "素材 %s 计划接口未带直链，转视频素材接口 video_id=%s，字段：%s",
                        material_id,
                        video_id,
                        sorted(video.keys()),
                    )
                    fallback = _fetch_from_proxy(advertiser_id, material_id, video_id)
                    if not fallback.get("ok"):
                        fallback = _fetch_from_file_api(db, advertiser_id, video_id)
                    if fallback.get("ok"):
                        return {
                            "ok": True,
                            "url": fallback["url"],
                            "expiresAt": fallback["expiresAt"],
                            "adId": ad_id,
                            "goal": goal,
                        }
                    return {
                        "ok": False,
                        "code": fallback.get("code") or "",
                        "error": fallback.get("error") or "未取到直链",
                        "hint": fallback.get("hint") or "",
                    }
                return {
                    "ok": True,
                    "url": url,
                    "expiresAt": _url_expiry(url),
                    "adId": ad_id,
                    "goal": goal,
                }
            page_info = data.get("page_info") or {}
            total_page = int(page_info.get("total_page") or 1)
            if page >= total_page:
                break
            time.sleep(0.2)
    return {"ok": False, "error": "计划素材接口未命中该素材（可能已停投或已删除）"}


def resolve_url(
    db: Session,
    advertiser_id: str,
    material_id: str,
    force: bool = False,
) -> dict:
    """拿到可播放的视频地址：优先未过期缓存，其次回平台重取签名。"""
    advertiser_id = str(advertiser_id or "")
    material_id = str(material_id or "")
    if not advertiser_id or not _SAFE_ID.match(material_id):
        return {"ok": False, "error": "素材 ID 非法"}

    meta = _load_meta(advertiser_id, material_id)
    now = int(time.time())
    url = str(meta.get("url") or "")
    expires_at = int(meta.get("expiresAt") or 0)
    if (
        not force
        and url
        and _host_allowed(url)
        and expires_at - EXPIRY_GUARD_SECONDS > now
    ):
        return {"ok": True, "url": url, "expiresAt": expires_at, "cache": "url"}

    # 1) 用户自有代理优先（若配置）：最省一次千川调用，也不受官方接口权限限制
    proxy = _fetch_from_proxy(advertiser_id, material_id)
    if proxy.get("ok"):
        meta.update(
            {
                "url": proxy["url"],
                "expiresAt": proxy["expiresAt"],
                "resolvedAt": now,
                "from": proxy.get("from") or "proxy",
            }
        )
        _save_meta(advertiser_id, material_id, meta)
        return {"ok": True, "url": proxy["url"], "expiresAt": proxy["expiresAt"], "cache": "proxy"}

    result = _fetch_url_from_platform(db, advertiser_id, material_id)
    if not result.get("ok"):
        # 回平台失败但旧直链还没过期太多：先用旧地址兜一次
        if url and expires_at > now:
            return {"ok": True, "url": url, "expiresAt": expires_at, "cache": "stale"}
        return result

    meta.update(
        {
            "url": result["url"],
            "expiresAt": result["expiresAt"],
            "adId": result.get("adId") or "",
            "goal": result.get("goal") or "",
            "resolvedAt": now,
        }
    )
    _save_meta(advertiser_id, material_id, meta)
    return {"ok": True, "url": result["url"], "expiresAt": result["expiresAt"], "cache": "api"}


def ensure_cached(
    db: Session,
    advertiser_id: str,
    material_id: str,
    force: bool = False,
) -> dict:
    """把 mp4 落到本地缓存，返回 {ok, path, bytes, fromCache, url, error}。"""
    advertiser_id = str(advertiser_id or "")
    material_id = str(material_id or "")
    if not advertiser_id or not _SAFE_ID.match(material_id):
        return {"ok": False, "error": "素材 ID 非法"}

    path = _file_path(advertiser_id, material_id)
    lock = _lock_for(f"{advertiser_id}:{material_id}")
    with lock:
        if path.exists() and path.stat().st_size > 0 and not force:
            return {
                "ok": True,
                "path": path,
                "bytes": path.stat().st_size,
                "fromCache": True,
            }

        resolved = resolve_url(db, advertiser_id, material_id, force=force)
        if not resolved.get("ok"):
            return {
                "ok": False,
                "code": resolved.get("code") or "",
                "error": resolved.get("error") or "取直链失败",
                "hint": resolved.get("hint") or "",
            }

        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".part")
        try:
            request = urllib.request.Request(
                resolved["url"],
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://www.douyin.com/",
                },
            )
            written = 0
            with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                content_length = int(response.headers.get("Content-Length") or 0)
                if content_length and content_length > MAX_VIDEO_BYTES:
                    return {"ok": False, "error": "视频体积超过上限，拒绝缓存"}
                with temp.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 256)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > MAX_VIDEO_BYTES:
                            handle.close()
                            temp.unlink(missing_ok=True)
                            return {"ok": False, "error": "视频体积超过上限，拒绝缓存"}
                        handle.write(chunk)
            if written <= 0:
                temp.unlink(missing_ok=True)
                return {"ok": False, "error": "下载到 0 字节，直链可能已失效"}
            temp.replace(path)
        except Exception as exc:  # noqa: BLE001 - 网络异常统一转成可读错误
            temp.unlink(missing_ok=True)
            logger.warning("下载素材 %s 失败: %s", material_id, exc)
            return {"ok": False, "error": f"下载失败：{exc}"}

        meta = _load_meta(advertiser_id, material_id)
        meta.update({"bytes": path.stat().st_size, "cachedAt": int(time.time())})
        _save_meta(advertiser_id, material_id, meta)
        return {"ok": True, "path": path, "bytes": path.stat().st_size, "fromCache": False}


def video_meta(db: Session, advertiser_id: str, material_ids: list[str]) -> dict:
    """给列表用：只读本地状态，不触发拉流。"""
    items: dict[str, dict] = {}
    for material_id in material_ids:
        material_id = str(material_id or "")
        if not _SAFE_ID.match(material_id):
            continue
        path = _file_path(advertiser_id, material_id)
        meta = _load_meta(advertiser_id, material_id)
        items[material_id] = {
            "cached": path.exists() and path.stat().st_size > 0,
            "bytes": path.stat().st_size if path.exists() else 0,
            "urlExpiresAt": int(meta.get("expiresAt") or 0),
            "cachedAt": int(meta.get("cachedAt") or 0),
        }
    return {"advertiserId": str(advertiser_id), "items": items}
