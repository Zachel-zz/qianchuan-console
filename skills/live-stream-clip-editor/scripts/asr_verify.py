#!/usr/bin/env python3
"""Download/load the configured FunASR models and perform a real speech test."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def make_test_audio(folder: Path, model_path: Path) -> tuple[Path, str]:
    say = shutil.which("say")
    ffmpeg = shutil.which("ffmpeg")
    if say and ffmpeg:
        aiff = folder / "asr-test.aiff"
        wav = folder / "asr-test.wav"
        result = subprocess.run(
            [say, "-v", "Ting-Ting", "直播切片语音识别测试，现在开始检查时间戳。", "-o", str(aiff)],
            check=False,
        )
        if result.returncode == 0 and aiff.is_file():
            subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", str(wav)],
                check=True,
            )
            return wav, "macOS say 中文测试音频"
    examples = list(model_path.rglob("asr_example*.wav")) + list(model_path.rglob("*.wav"))
    if examples:
        return examples[0], "模型自带示例音频"
    raise RuntimeError("找不到可用于真实验收的语音测试音频")


def extract_result(result: object) -> tuple[str, bool, int]:
    items = result if isinstance(result, list) else [result]
    texts, timestamp_ok, sentence_count = [], False, 0
    for item in items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        if text:
            texts.append(text)
        sentences = item.get("sentence_info") or []
        if isinstance(sentences, list) and sentences:
            sentence_count += len(sentences)
            timestamp_ok = timestamp_ok or all(
                isinstance(row, dict) and row.get("start") is not None and row.get("end") is not None
                for row in sentences
            )
        timestamps = item.get("timestamp") or []
        if isinstance(timestamps, list) and timestamps:
            timestamp_ok = True
    return "".join(texts), timestamp_ok, sentence_count


def main() -> int:
    parser = argparse.ArgumentParser(description="FunASR 模型下载与真实验收")
    parser.add_argument("--runtime-root", required=True)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    root = Path(args.runtime_root).expanduser().resolve()
    cache = root / "models"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["MODELSCOPE_CACHE"] = str(cache)
    from funasr import AutoModel

    model = AutoModel(
        model="paraformer-zh",
        vad_model="fsmn-vad",
        punc_model="ct-punc",
        spk_model="cam++",
        hub="ms",
        device="cpu",
        disable_update=True,
    )
    with tempfile.TemporaryDirectory(prefix="live-asr-verify-") as temporary:
        audio, source = make_test_audio(Path(temporary), Path(model.model_path))
        result = model.generate(input=str(audio), batch_size_s=60)
        saved_audio = root / "verification-audio.wav"
        shutil.copy2(audio, saved_audio)
    text, timestamp_ok, sentence_count = extract_result(result)
    payload = {
        "verified": bool(text) and timestamp_ok,
        "text": text,
        "timestamp_ok": timestamp_ok,
        "sentence_count": sentence_count,
        "audio_source": source,
        "test_audio": str(saved_audio),
        "model_path": str(model.model_path),
        "model_cache": str(cache),
    }
    (root / "verification.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["verified"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
