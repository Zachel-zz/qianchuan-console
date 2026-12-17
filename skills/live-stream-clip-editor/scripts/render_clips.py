#!/usr/bin/env python3
"""Render only approved clips with FFmpeg and write a verifiable manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from validate_clips import inspect


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def duration(path: Path, ffprobe: str) -> float:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def render_part(ffmpeg: str, video: Path, start: float, end: float, target: Path) -> None:
    subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(video),
        "-map", "0:v:0", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(target),
    ], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="渲染已确认的直播切片")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--video", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--approved-by", required=True)
    args = parser.parse_args()
    if not args.approved_by.strip():
        raise SystemExit("--approved-by 不能为空")
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise SystemExit("找不到 ffmpeg 或 ffprobe")
    plan_path = Path(args.plan).expanduser().resolve()
    video = Path(args.video).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    if not plan_path.is_file() or not video.is_file():
        raise SystemExit("计划文件或视频不存在")
    validation = inspect(plan_path, video)
    if not validation["ok"]:
        raise SystemExit("切片计划未通过校验: " + "; ".join(validation["errors"]))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    approved = [item for item in plan["clips"] if item.get("approval_status") == "approved"]
    if not approved:
        raise SystemExit("没有 approval_status=approved 的片段，未执行渲染")
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "rendered_at": datetime.now(timezone.utc).isoformat(),
        "approved_by": args.approved_by.strip(),
        "source_video": str(video),
        "source_sha256": sha256_file(video),
        "plan": str(plan_path),
        "clips": [],
    }
    with tempfile.TemporaryDirectory(prefix="live-clip-") as temporary:
        temp_dir = Path(temporary)
        for clip in approved:
            parts = []
            for index, segment in enumerate(clip["segments"], 1):
                part = temp_dir / f"{clip['id']}-{index:02d}.mp4"
                render_part(ffmpeg, video, float(segment["start"]), float(segment["end"]), part)
                parts.append(part)
            target = output_dir / f"{clip['id']}.mp4"
            if len(parts) == 1:
                shutil.copy2(parts[0], target)
            else:
                concat_file = temp_dir / f"{clip['id']}-concat.txt"
                concat_file.write_text("".join(f"file '{part.as_posix()}'\n" for part in parts), encoding="utf-8")
                subprocess.run([
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "concat", "-safe", "0", "-i", str(concat_file),
                    "-c", "copy", "-movflags", "+faststart", str(target),
                ], check=True)
            manifest["clips"].append({
                "id": clip["id"],
                "mode": clip["mode"],
                "segments": clip["segments"],
                "output": str(target),
                "duration": duration(target, ffprobe),
                "bytes": target.stat().st_size,
                "sha256": sha256_file(target),
            })
    manifest_path = output_dir / "render_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "rendered": len(manifest["clips"]), "manifest": str(manifest_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

