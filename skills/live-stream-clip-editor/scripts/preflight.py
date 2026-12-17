#!/usr/bin/env python3
"""Inspect one source video without modifying it."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="直播录屏只读预检")
    parser.add_argument("--video", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    video = Path(args.video).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    if not video.is_file():
        raise SystemExit(f"视频不存在或不是文件: {video}")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise SystemExit("找不到 ffprobe；请先安装 FFmpeg，再重新预检")

    command = [
        ffprobe,
        "-v", "error",
        "-show_entries", "format=duration,size,format_name:stream=index,codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels",
        "-of", "json",
        str(video),
    ]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    probe = json.loads(result.stdout)
    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "source_video": str(video),
        "source_name": video.name,
        "bytes": video.stat().st_size,
        "sha256": sha256_file(video),
        "ffprobe": probe,
        "checks": {
            "has_video_stream": any(item.get("codec_type") == "video" for item in probe.get("streams", [])),
            "has_audio_stream": any(item.get("codec_type") == "audio" for item in probe.get("streams", [])),
            "duration_positive": float(probe.get("format", {}).get("duration", 0) or 0) > 0,
        },
    }
    report["ok"] = all(report["checks"].values())
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "output": str(output), "checks": report["checks"]}, ensure_ascii=False))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

