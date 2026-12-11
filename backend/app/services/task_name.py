"""调控任务命名：账户内唯一。

千川 `control_task/create` 要求调控任务名在账户内唯一，重名会直接返回
code=40000「计划名称不能重复」。所有会创建调控任务（素材追投 / 一键起量 /
自动追投 / 飞书指令）的路径都必须经 `build_task_name` 生成名称，避免：

- 默认名只由预算/时长拼出，重复发起必然撞名；
- 用户任务名、计划名原样下发，历史任务已占用同名；
- 重试 / 批量 / 重新提交复用同一名字。
"""
from __future__ import annotations

import secrets
import threading
from datetime import datetime, timedelta, timezone

TZ_CN = timezone(timedelta(hours=8))
MAX_TASK_NAME_LENGTH = 50
# 千川业务错误码：任务名重复也复用 40000，必须结合文案判断
DUPLICATE_NAME_CODE = 40000
_DUPLICATE_HINTS = (
    "计划名称不能重复",
    "任务名称不能重复",
    "名称不能重复",
    "名称重复",
)

_seq_lock = threading.Lock()
_seq = 0
_SEQ_MOD = 1 << 8  # 2 位十六进制


def _next_seq() -> int:
    """进程内自增序号，保证同一秒内的多次创建也能拿到不同后缀。"""
    global _seq
    with _seq_lock:
        _seq = (_seq + 1) % _SEQ_MOD
        return _seq


def unique_suffix() -> str:
    """高熵短后缀：秒级时间戳 + 进程内序号 + 随机串，跨进程也几乎不会重复。"""
    stamp = format(int(datetime.now(TZ_CN).timestamp()), "x")
    # 时间戳十六进制 + 2 位进程内序号 + 6 位随机串
    return f"{stamp}{_next_seq():02x}{secrets.token_hex(3)}"


def build_task_name(base: str, limit: int = MAX_TASK_NAME_LENGTH) -> str:
    """给任意可读名称追加唯一后缀，并保证不超过平台 50 字符上限。

    名称被截断时优先保留前缀（通常含计划名/店铺名），后缀始终完整保留。
    """
    suffix = f"-{unique_suffix()}"
    keep = max(limit - len(suffix), 1)
    cleaned = (base or "").strip()[:keep].rstrip("-_ ·")
    if not cleaned:
        cleaned = "调控任务"[:keep]
    return f"{cleaned}{suffix}"[:limit]


def is_duplicate_name_error(code, message) -> bool:
    """判断平台返回的是否为「任务名重复」。"""
    text = str(message or "")
    if any(hint in text for hint in _DUPLICATE_HINTS):
        return True
    try:
        return int(code or 0) == DUPLICATE_NAME_CODE and "名称" in text and "重复" in text
    except (TypeError, ValueError):
        return False
