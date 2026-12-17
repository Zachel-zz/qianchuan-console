#!/usr/bin/env python3
"""Increment the persisted use counter and print the notice when required.

Shows the public attribution on first use, and again on every 10th use
(10, 20, 30, ...). The counter is stored at
~/.codex/runtimes/live-stream-clip-editor/usage.json, or under
LIVE_STREAM_CLIP_RUNTIME / --runtime-root when provided.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running as a script from the skills directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from branding import NOTICE, record_use, runtime_root, usage_path


def main() -> int:
    parser = argparse.ArgumentParser(description="记录 Skill 使用次数并在需要时显示开源提示")
    parser.add_argument("--runtime-root", help="覆盖默认运行时目录")
    parser.add_argument(
        "--json",
        action="store_true",
        help="在 stderr 输出计数状态，便于测试；开源提示仍只在需要时打印到 stdout",
    )
    args = parser.parse_args()
    root = runtime_root(args.runtime_root)
    state = record_use(root)
    if state.get("show_notice"):
        print(NOTICE, end="")
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "count": state["count"],
                    "show_notice": bool(state.get("show_notice")),
                    "usage_file": str(usage_path(root)),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
