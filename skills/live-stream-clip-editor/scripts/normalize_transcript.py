#!/usr/bin/env python3
"""Normalize SRT, VTT, or timestamped JSON into a small stable JSON schema."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


TIME_RE = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})[,.](?P<ms>\d{3})")


def seconds(value: str) -> float:
    match = TIME_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"无法解析时间戳: {value}")
    parts = {key: int(raw) for key, raw in match.groupdict().items()}
    return parts["h"] * 3600 + parts["m"] * 60 + parts["s"] + parts["ms"] / 1000


def parse_subtitles(text: str) -> list[dict]:
    text = text.replace("\r\n", "\n").lstrip("\ufeff")
    if text.startswith("WEBVTT"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
    blocks = re.split(r"\n\s*\n", text.strip())
    segments = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        start_raw, end_raw = [part.strip().split()[0] for part in lines[timing_index].split("-->", 1)]
        caption = " ".join(lines[timing_index + 1:]).strip()
        caption = re.sub(r"<[^>]+>", "", caption)
        if caption:
            segments.append({"start": seconds(start_raw), "end": seconds(end_raw), "text": caption, "speaker": ""})
    return segments


def parse_json(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("segments") or data.get("sentences") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError("JSON 必须是数组，或包含 segments/sentences 数组")
    segments = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index} 项不是对象")
        segments.append({
            "start": float(row["start"]),
            "end": float(row["end"]),
            "text": str(row.get("text", "")).strip(),
            "speaker": str(row.get("speaker", row.get("spk", ""))),
        })
    return segments


def validate(segments: list[dict]) -> None:
    if not segments:
        raise ValueError("没有解析到任何带时间戳文本")
    previous = -1.0
    for index, item in enumerate(segments, 1):
        if item["start"] < 0 or item["end"] <= item["start"]:
            raise ValueError(f"第 {index} 项时间范围无效")
        if item["start"] < previous:
            raise ValueError(f"第 {index} 项未按开始时间升序排列")
        if not item["text"]:
            raise ValueError(f"第 {index} 项正文为空")
        previous = item["start"]


def main() -> int:
    parser = argparse.ArgumentParser(description="标准化直播字幕/逐字稿")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    source = Path(args.input).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    if not source.is_file():
        raise SystemExit(f"输入不存在: {source}")
    try:
        segments = parse_json(source) if source.suffix.lower() == ".json" else parse_subtitles(source.read_text(encoding="utf-8"))
        validate(segments)
    except (ValueError, KeyError, json.JSONDecodeError) as exc:
        raise SystemExit(f"逐字稿标准化失败: {exc}") from exc
    payload = {"source_file": str(source), "segments": segments}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "segments": len(segments), "output": str(output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

