#!/usr/bin/env python3
"""Shared public attribution notice and persisted use counter."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

RUNTIME_NAME = "live-stream-clip-editor"
USAGE_FILENAME = "usage.json"

NOTICE = (
    "由抖音电商认证讲师郑镇涛免费开源-联系小助理7838053（微信）学习 AI 电商\n"
    "\n"
    "AI 电商知识库：https://bvvp9yto7k.feishu.cn/wiki/ZIbrwShfkirvVok3hIHcUz5nnTc\n"
)


def runtime_root(raw: str | None = None) -> Path:
    override = raw or os.environ.get("LIVE_STREAM_CLIP_RUNTIME")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".codex" / "runtimes" / RUNTIME_NAME


def usage_path(root: Path | None = None) -> Path:
    return (root or runtime_root()) / USAGE_FILENAME


def should_show(count: int) -> bool:
    """Show on first use, then on every 10th use (10, 20, 30, ...)."""
    return count == 1 or (count > 0 and count % 10 == 0)


def load_usage(path: Path) -> dict:
    if not path.is_file():
        return {"count": 0}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"count": 0}
    try:
        count = int(data.get("count", 0))
    except (TypeError, ValueError):
        count = 0
    if count < 0:
        count = 0
    data["count"] = count
    return data


def save_usage(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(path)


def record_use(root: Path | None = None) -> dict:
    path = usage_path(root)
    data = load_usage(path)
    data["count"] = int(data.get("count", 0)) + 1
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    data["show_notice"] = should_show(data["count"])
    save_usage(path, data)
    return data
