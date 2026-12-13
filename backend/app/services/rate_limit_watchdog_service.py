"""千川限流巡检：每分钟评估接口冷却/连续撞线/峰值，只在状态变化时写日志。

不主动回源、不修改闸门参数，纯观察者：日志进入 logs/app.log，供事后定位
「哪个接口、在什么时间、因为冷却还是峰值被打满」。
"""
from __future__ import annotations

import logging
import threading

from app.datasource import limiter

logger = logging.getLogger("app.limiter")

_INTERVAL_SECONDS = 60
_stop = threading.Event()
_thread: threading.Thread | None = None
_last_keys: set[tuple[str, str, str]] = set()


def _loop() -> None:
    global _last_keys
    while not _stop.wait(_INTERVAL_SECONDS):
        try:
            alerts = limiter.alerts()
        except Exception:  # noqa: BLE001 - 巡检失败不能影响主进程
            logger.exception("限流巡检失败")
            continue
        keys = {
            (item.get("level") or "", item.get("kind") or "", item.get("interface") or "")
            for item in alerts
        }
        # 只在新出现的告警上写日志，避免每分钟重复刷屏
        for item in alerts:
            key = (
                item.get("level") or "",
                item.get("kind") or "",
                item.get("interface") or "",
            )
            if key in _last_keys:
                continue
            logger.warning("千川限流告警[%s] %s", item.get("level"), item.get("message"))
        _last_keys = keys


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="limiter-watchdog", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
