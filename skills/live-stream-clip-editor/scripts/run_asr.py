#!/usr/bin/env python3
"""Launch transcription through the verified isolated ASR runtime."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="使用已验收 ASR 环境转写直播录屏")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--runtime-root")
    args = parser.parse_args()
    root = Path(args.runtime_root or os.environ.get("LIVE_STREAM_CLIP_RUNTIME", Path.home() / ".codex" / "runtimes" / "live-stream-clip-editor")).expanduser().resolve()
    manifest_path = root / "runtime-manifest.json"
    if not manifest_path.is_file():
        raise SystemExit("ASR 尚未安装并验收；先运行 setup_asr.py --check")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit("ASR 运行清单损坏，请重新执行 setup_asr.py --verify") from exc
    python = Path(str(manifest.get("venv_python", "")))
    if not manifest.get("verified") or not python.is_file():
        raise SystemExit("ASR 运行时未通过验收；先执行 setup_asr.py --verify")
    worker = Path(__file__).with_name("transcribe_with_asr.py")
    command = [
        str(python), str(worker),
        "--input", str(Path(args.input).expanduser().resolve()),
        "--output", str(Path(args.output).expanduser().resolve()),
        "--runtime-root", str(root),
    ]
    result = subprocess.run(command, env={**os.environ, "MODELSCOPE_CACHE": str(root / "models")})
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())

