#!/usr/bin/env python3
"""Test double for the isolated ASR Python; never packaged with the Skill."""

import json
import sys
from pathlib import Path


if len(sys.argv) > 1 and sys.argv[1] == "-c":
    print(json.dumps({"funasr": "test", "modelscope": "test", "torch": "test", "soundfile": "test"}))
    raise SystemExit(0)

if "--output" not in sys.argv:
    raise SystemExit(2)
target = Path(sys.argv[sys.argv.index("--output") + 1])
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(
    json.dumps({"source_file": "test.wav", "engine": "FunASR", "segments": [{"start": 0.1, "end": 1.2, "text": "直播切片测试", "speaker": "0"}]}, ensure_ascii=False),
    encoding="utf-8",
)
