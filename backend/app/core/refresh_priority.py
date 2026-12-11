"""手动刷新优先级的进程内共享标记。

用户点「刷新」后，商品/素材/账户计划会进入等待或执行状态；其他后台任务
（定时商品同步、存量素材追投基线）在账户/计划边界主动让位，避免用户被
整批后台任务和 40100 全局退避堵住几分钟。
"""
import threading

_LOCK = threading.Lock()
_COUNT = 0


def enter() -> None:
    global _COUNT
    with _LOCK:
        _COUNT += 1


def exit() -> None:
    global _COUNT
    with _LOCK:
        _COUNT = max(0, _COUNT - 1)


def waiting() -> bool:
    with _LOCK:
        return _COUNT > 0
