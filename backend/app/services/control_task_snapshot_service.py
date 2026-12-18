"""调控任务（素材追投状态）读快照：切页先返回上次快照，过期后台再刷新。

为什么需要：`/batch/control-tasks` 每次都要向千川拉「近 7 天 + 全部调控中」的调控任务，
一次请求要几十秒；批量页每次切回来都会重新挂载并请求，导致「素材追投」列一直停在
「未追投」，用户体感是状态更新慢。

策略（用户 2026-12-18 确认）：
- 进程内 TTL 快照缓存，TTL = 60 秒：命中直接返回，切页零等待；
- 过期后仍先返回旧快照（stale=True），同时后台线程回源刷新，下一次请求即可拿到新值；
- `refresh=true`（手动点「刷新」）绕过快照，同步回源；
- 调控任务写操作（追投 / 停投 / 编辑 / 起量）成功后按账户失效，避免最多 60 秒滞后；
- 单 worker 进程内缓存，随进程重启自动清空，不写库、不引入新表。

失效条件：TTL 到期（转为后台刷新）、写操作主动失效、进程重启。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Callable

logger = logging.getLogger(__name__)

# 快照有效期：用户在千川后台改完任务，最迟 1 分钟内能在本系统看到
CACHE_TTL_SECONDS = 60.0

_lock = threading.Lock()
# key -> {"payload": dict, "at": float}
_cache: dict[tuple, dict] = {}
# 正在后台刷新的 key，避免同一 key 重复打接口
_refreshing: set[tuple] = set()


def cache_key(
    advertiser_id: str,
    plan_id: str,
    marketing_goal: str,
    scene: str,
    active_only: bool,
) -> tuple:
    return (
        str(advertiser_id or ""),
        str(plan_id or ""),
        str(marketing_goal or ""),
        str(scene or ""),
        bool(active_only),
    )


def get(key: tuple) -> dict | None:
    with _lock:
        entry = _cache.get(key)
        return dict(entry) if entry else None


def put(key: tuple, payload: dict) -> None:
    with _lock:
        _cache[key] = {"payload": payload, "at": time.time()}


def age_of(entry: dict) -> float:
    return max(time.time() - float(entry.get("at") or 0), 0.0)


def is_stale(entry: dict) -> bool:
    return age_of(entry) > CACHE_TTL_SECONDS


def invalidate(advertiser_id: str = "") -> int:
    """失效快照：传账户只清该账户，不传清全部。返回清理条数。"""
    target = str(advertiser_id or "")
    with _lock:
        keys = [key for key in _cache if not target or key[0] == target]
        for key in keys:
            _cache.pop(key, None)
        return len(keys)


def refresh_async(key: tuple, loader: Callable[[], dict]) -> bool:
    """后台刷新（stale-while-revalidate）：同一 key 同时只跑一个刷新线程。"""
    with _lock:
        if key in _refreshing:
            return False
        _refreshing.add(key)

    def _run() -> None:
        try:
            payload = loader()
            put(key, payload)
        except Exception as exc:  # 刷新失败保留旧快照，等下次再试
            logger.warning("调控任务快照后台刷新失败 %s：%s", key, exc)
        finally:
            with _lock:
                _refreshing.discard(key)

    threading.Thread(target=_run, name="control-task-snapshot", daemon=True).start()
    return True


def meta(entry: dict) -> dict:
    """附加给接口的缓存元信息：前端据此决定是否再来拉一次。"""
    fetched_at = datetime.fromtimestamp(float(entry.get("at") or 0), tz=timezone.utc)
    return {
        "cached": True,
        "stale": is_stale(entry),
        "cachedAt": fetched_at.replace(tzinfo=None).isoformat(timespec="seconds"),
        "cacheAgeSeconds": int(age_of(entry)),
        "cacheTtlSeconds": int(CACHE_TTL_SECONDS),
    }


def clear_all() -> None:
    """测试用：清空缓存。"""
    with _lock:
        _cache.clear()
        _refreshing.clear()
