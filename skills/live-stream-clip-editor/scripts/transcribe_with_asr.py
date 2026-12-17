#!/usr/bin/env python3
"""Transcribe media with the verified FunASR runtime into the skill's standard JSON."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def normalize_result(result: object, source: Path) -> dict:
    items = result if isinstance(result, list) else [result]
    segments = []
    for item in items:
        if not isinstance(item, dict):
            continue
        sentences = item.get("sentence_info") or []
        if isinstance(sentences, list) and sentences:
            for row in sentences:
                text = str(row.get("text", "")).strip()
                start = float(row.get("start", 0)) / 1000
                end = float(row.get("end", 0)) / 1000
                if text and end > start:
                    segments.append({"start": round(start, 3), "end": round(end, 3), "text": text, "speaker": str(row.get("spk", ""))})
            continue
        text = str(item.get("text", "")).strip()
        timestamps = item.get("timestamp") or []
        if text and isinstance(timestamps, list) and timestamps:
            start = float(timestamps[0][0]) / 1000
            end = float(timestamps[-1][1]) / 1000
            if end > start:
                segments.append({"start": round(start, 3), "end": round(end, 3), "text": text, "speaker": ""})
    segments.sort(key=lambda row: row["start"])
    if not segments:
        raise RuntimeError("ASR 返回结果中没有可用的非空文本与时间戳")
    return {"source_file": str(source), "engine": "FunASR", "segments": segments}


def main() -> int:
    parser = argparse.ArgumentParser(description="直播录屏本地 ASR 转写")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--runtime-root", required=True)
    args = parser.parse_args()
    source = Path(args.input).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    root = Path(args.runtime_root).expanduser().resolve()
    if not source.is_file():
        raise SystemExit(f"输入文件不存在: {source}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("找不到 ffmpeg")
    os.environ["MODELSCOPE_CACHE"] = str(root / "models")
    from funasr import AutoModel

    model = AutoModel(
        model="paraformer-zh",
        vad_model="fsmn-vad",
        vad_kwargs={"max_single_segment_time": 60000},
        punc_model="ct-punc",
        spk_model="cam++",
        hub="ms",
        device="cpu",
        disable_update=True,
    )
    with tempfile.TemporaryDirectory(prefix="live-asr-") as temporary:
        wav = Path(temporary) / "audio-16k.wav"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-vn", "-ar", "16000", "-ac", "1", str(wav)],
            check=True,
        )
        result = model.generate(input=str(wav), batch_size_s=300)
    payload = normalize_result(result, source)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "segments": len(payload["segments"]), "output": str(output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

