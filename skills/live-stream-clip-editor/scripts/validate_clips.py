#!/usr/bin/env python3
"""Validate a clip plan against a source video's duration and identity."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path


ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
STATUSES = {"pending", "approved", "rejected"}
MODES = {"套切", "组合切"}


def video_duration(video: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("找不到 ffprobe")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def inspect(plan_path: Path, video: Path) -> dict:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    errors, warnings = [], []
    planned_source = Path(str(plan.get("source_video", ""))).expanduser().resolve()
    if planned_source != video:
        errors.append(f"source_video 与命令行视频不一致: {planned_source} != {video}")
    duration = video_duration(video)
    seen = set()
    approved = 0
    for index, clip in enumerate(plan.get("clips", []), 1):
        prefix = f"clips[{index}]"
        clip_id = str(clip.get("id", ""))
        if not ID_RE.fullmatch(clip_id):
            errors.append(f"{prefix}.id 非法")
        elif clip_id in seen:
            errors.append(f"{prefix}.id 重复: {clip_id}")
        seen.add(clip_id)
        mode = clip.get("mode")
        if mode not in MODES:
            errors.append(f"{prefix}.mode 必须是套切或组合切")
        status = clip.get("approval_status")
        if status not in STATUSES:
            errors.append(f"{prefix}.approval_status 非法")
        if status == "approved":
            approved += 1
        segments = clip.get("segments")
        if not isinstance(segments, list) or not segments:
            errors.append(f"{prefix}.segments 不能为空")
            continue
        if mode == "套切" and len(segments) != 1:
            errors.append(f"{prefix} 套切必须只有一个连续片段")
        if mode == "组合切" and len(segments) < 2:
            errors.append(f"{prefix} 组合切至少需要两个片段")
        for part_index, segment in enumerate(segments, 1):
            try:
                start, end = float(segment["start"]), float(segment["end"])
            except (KeyError, TypeError, ValueError):
                errors.append(f"{prefix}.segments[{part_index}] 时间戳无效")
                continue
            if start < 0 or end <= start or end > duration + 0.05:
                errors.append(f"{prefix}.segments[{part_index}] 超出视频范围或起止无效")
        if not str(clip.get("original_quote", "")).strip():
            warnings.append(f"{prefix} 缺少 original_quote，无法追溯原话")
        if mode == "组合切" and not clip.get("risk_flags"):
            warnings.append(f"{prefix} 是组合切但未记录风险检查")
    if not plan.get("clips"):
        errors.append("clips 不能为空")
    return {"ok": not errors, "video": str(video), "duration": duration, "clip_count": len(plan.get("clips", [])), "approved_count": approved, "errors": errors, "warnings": warnings}


def main() -> int:
    parser = argparse.ArgumentParser(description="校验直播切片计划")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--video", required=True)
    parser.add_argument("--report")
    args = parser.parse_args()
    plan = Path(args.plan).expanduser().resolve()
    video = Path(args.video).expanduser().resolve()
    if not plan.is_file() or not video.is_file():
        raise SystemExit("计划文件或视频不存在")
    try:
        report = inspect(plan, video)
    except (json.JSONDecodeError, RuntimeError, subprocess.CalledProcessError, ValueError) as exc:
        raise SystemExit(f"校验失败: {exc}") from exc
    if args.report:
        target = Path(args.report).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

