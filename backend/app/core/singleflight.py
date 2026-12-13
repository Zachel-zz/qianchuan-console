"""按 key 的进程内互斥：同一账户/计划的并发回源合并为一次。

只做「同 key 串行」，不做跨 key 排队；拿到锁后调用方必须重新检查缓存，
这样第二个并发请求可以直接复用第一个刚写好的结果，零上游请求。
"""
from __future__ import annotations

import threading

_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()


def lock_for(key: str) -> threading.Lock:
    with _GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock
