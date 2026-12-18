"""直播大屏「上一次成功响应」快照：超时 / 失败时回退，绝不拿全 0 冒充。

为什么落盘：大屏取数要打千川接口，网络抖动或限流时单次可能超过 30 秒；前端超时后
只能保留内存里的上一份数据，而首次打开或后端重启后内存是空的，页面就变成全 0。

- 按账户范围存：all（全部）或选中账户集合（与素材排序、条数无关）；
- 文件落在 <backend>/data/live_board_snapshots/，原子写入，服务重启后仍可读；
- 只保存构建成功的完整响应，快照里带 snapshotAt（成功构建时间，UTC）；
- 快照文件损坏 / 不存在时返回 None，由调用方走 hasSnapshot=false。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from typing import Iterable

from app.core.clock import utcnow
from app.core.config import BACKEND_DIR

logger = logging.getLogger(__name__)

SNAPSHOT_DIR = BACKEND_DIR / "data" / "live_board_snapshots"
_lock = threading.Lock()


def scope_of(advertiser_ids: Iterable[str] | None) -> str:
    """账户范围标识：全部 → all；选中账户 → selected-<排序后 ID 的哈希>。"""
    ids = sorted({str(item) for item in (advertiser_ids or []) if item})
    if not ids:
        return "all"
    digest = hashlib.sha1(",".join(ids).encode("utf-8")).hexdigest()[:16]
    return f"selected-{digest}"


def _path(scope: str):
    return SNAPSHOT_DIR / f"{scope}.json"


def save(advertiser_ids: Iterable[str] | None, board: dict) -> str:
    """保存一次成功的大屏响应，返回 snapshotAt（UTC ISO）。失败只记日志。"""
    scope = scope_of(advertiser_ids)
    snapshot_at = str(board.get("generatedAt") or utcnow().isoformat(timespec="seconds"))
    payload = {
        "scope": scope,
        "advertiserIds": sorted({str(item) for item in (advertiser_ids or []) if item}),
        "snapshotAt": snapshot_at,
        "board": board,
    }
    try:
        with _lock:
            SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
            target = _path(scope)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
        return snapshot_at
    except Exception as exc:  # 快照只是兜底，不能影响正常返回
        logger.warning("保存大屏快照失败 scope=%s：%s", scope, exc)
        return ""


def load(advertiser_ids: Iterable[str] | None) -> dict | None:
    """读取该账户范围最近一次成功快照；不存在/损坏返回 None。"""
    scope = scope_of(advertiser_ids)
    path = _path(scope)
    if not path.exists():
        return None
    try:
        with _lock:
            data = json.loads(path.read_text(encoding="utf-8"))
        board = data.get("board")
        if not isinstance(board, dict) or not data.get("snapshotAt"):
            return None
        return {
            "scope": data.get("scope") or scope,
            "snapshotAt": str(data["snapshotAt"]),
            "board": board,
        }
    except Exception as exc:
        logger.warning("读取大屏快照失败 scope=%s：%s", scope, exc)
        return None


def clear() -> None:
    """测试用：清空所有快照文件。"""
    if not SNAPSHOT_DIR.exists():
        return
    with _lock:
        for path in SNAPSHOT_DIR.glob("*.json"):
            try:
                path.unlink()
            except OSError:
                pass
