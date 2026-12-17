#!/usr/bin/env python3
"""Plan, install, and verify an isolated FunASR runtime after explicit approval."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


RUNTIME_NAME = "live-stream-clip-editor"
PACKAGES = [
    "torch",
    "torchaudio",
    "funasr==1.3.26",
    "modelscope==1.38.1",
    "soundfile",
]
CHINA_INDEX = "https://mirrors.aliyun.com/pypi/simple/"
OFFICIAL_INDEX = "https://pypi.org/simple/"
MIN_FREE_BYTES = 8 * 1024 * 1024 * 1024


def runtime_root(raw: str | None) -> Path:
    override = raw or os.environ.get("LIVE_STREAM_CLIP_RUNTIME")
    return Path(override).expanduser().resolve() if override else Path.home() / ".codex" / "runtimes" / RUNTIME_NAME


def run(command: list[str], *, check: bool = True, capture: bool = False, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, check=check, text=True, capture_output=capture, env=env)


def python_version(binary: str) -> tuple[int, int] | None:
    try:
        result = run([binary, "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"], capture=True)
        major, minor = result.stdout.strip().split(".")
        return int(major), int(minor)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return None


def find_python() -> str | None:
    candidates = [
        os.environ.get("LIVE_STREAM_CLIP_PYTHON"),
        shutil.which("python3.11"),
        shutil.which("python3.12"),
        shutil.which("python3.10"),
        "/opt/homebrew/bin/python3.11",
        "/usr/local/bin/python3.11",
        str(Path.home() / ".local" / "bin" / "python3.11"),
        sys.executable,
    ]
    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        version = python_version(candidate)
        if version and (3, 10) <= version <= (3, 12):
            return str(Path(candidate).expanduser().resolve())
    return None


def manifest_path(root: Path) -> Path:
    return root / "runtime-manifest.json"


def load_manifest(root: Path) -> dict:
    path = manifest_path(root)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def venv_python(root: Path) -> Path | None:
    manifest = load_manifest(root)
    raw = manifest.get("venv_python")
    if raw and Path(raw).is_file():
        return Path(raw)
    default = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return default if default.is_file() else None


def check_state(root: Path) -> dict:
    manifest = load_manifest(root)
    runtime_python = venv_python(root)
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    import_ok = False
    versions = {}
    if runtime_python:
        probe = (
            "import json, funasr, modelscope, torch, soundfile; "
            "print(json.dumps({'funasr':getattr(funasr,'__version__','unknown'),"
            "'modelscope':getattr(modelscope,'__version__','unknown'),"
            "'torch':getattr(torch,'__version__','unknown'),"
            "'soundfile':getattr(soundfile,'__version__','unknown')}))"
        )
        result = run([str(runtime_python), "-c", probe], check=False, capture=True)
        if result.returncode == 0:
            import_ok = True
            try:
                versions = json.loads(result.stdout.strip().splitlines()[-1])
            except (json.JSONDecodeError, IndexError):
                versions = {}
    verified = bool(manifest.get("verified")) and bool(manifest.get("open_box_verified")) and import_ok and bool(ffmpeg) and bool(ffprobe)
    return {
        "ready": verified,
        "runtime_root": str(root),
        "venv_python": str(runtime_python) if runtime_python else None,
        "ffmpeg": ffmpeg,
        "ffprobe": ffprobe,
        "imports_ok": import_ok,
        "versions": versions,
        "verified_at": manifest.get("verified_at"),
        "verification_text": manifest.get("verification_text"),
        "open_box_verified": bool(manifest.get("open_box_verified")),
    }


def plan(root: Path) -> dict:
    free_bytes = shutil.disk_usage(root.parent if root.parent.exists() else Path.home()).free
    return {
        "action": "install_asr_runtime",
        "requires_explicit_authorization": True,
        "runtime_root": str(root),
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "python_candidate": find_python(),
        "ffmpeg_present": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
        "packages": PACKAGES,
        "models": ["paraformer-zh", "fsmn-vad", "ct-punc", "cam++"],
        "estimated_additional_space": "约 3—6 GB；安装前要求至少 8 GB 可用空间",
        "free_bytes": free_bytes,
        "python_indexes": [CHINA_INDEX, OFFICIAL_INDEX],
        "model_source": "ModelScope",
        "uploads_user_media": False,
    }


def ensure_ffmpeg() -> None:
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return
    system = platform.system()
    if system == "Darwin" and shutil.which("brew"):
        run([shutil.which("brew") or "brew", "install", "ffmpeg"])
    elif system == "Linux" and os.geteuid() == 0 and shutil.which("apt-get"):
        run(["apt-get", "update"])
        run(["apt-get", "install", "-y", "ffmpeg"])
    else:
        raise RuntimeError("缺少 FFmpeg，且当前环境不能无交互安装；请用户完成系统授权后继续")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("FFmpeg 安装命令结束，但 ffmpeg/ffprobe 仍不可用")


def ensure_python() -> str:
    selected = find_python()
    if selected:
        return selected
    if platform.system() == "Darwin" and shutil.which("brew"):
        run([shutil.which("brew") or "brew", "install", "python@3.11"])
        selected = find_python()
    if not selected:
        raise RuntimeError("找不到兼容的 Python 3.10—3.12；请先完成 Python 3.11 的系统安装授权")
    return selected


def create_venv(root: Path, base_python: str) -> Path:
    current = venv_python(root)
    if current:
        return current
    root.mkdir(parents=True, exist_ok=True)
    target = root / "venv"
    if target.exists():
        target = root / f"venv-repair-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    uv = shutil.which("uv")
    if uv:
        run([uv, "venv", "--python", base_python, str(target)])
    else:
        run([base_python, "-m", "venv", str(target)])
    python = target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise RuntimeError("独立 Python 环境创建后未找到解释器")
    return python


def install_packages(python: Path) -> str:
    uv = shutil.which("uv")
    attempts = [CHINA_INDEX, OFFICIAL_INDEX]
    errors = []
    for index in attempts:
        if uv:
            command = [uv, "pip", "install", "--python", str(python), "--index-url", index, *PACKAGES]
        else:
            command = [str(python), "-m", "pip", "install", "--index-url", index, *PACKAGES]
        result = run(command, check=False)
        if result.returncode == 0:
            return index
        errors.append(f"{index} exit={result.returncode}")
    raise RuntimeError("Python 依赖安装失败：" + "; ".join(errors))


def verify_models(root: Path, python: Path) -> dict:
    verifier = Path(__file__).with_name("asr_verify.py")
    result = run(
        [str(python), str(verifier), "--runtime-root", str(root), "--download"],
        capture=True,
        env={**os.environ, "MODELSCOPE_CACHE": str(root / "models")},
    )
    try:
        return json.loads(result.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError) as exc:
        raise RuntimeError("ASR 验收未返回有效 JSON") from exc


def verify_user_entrypoint(root: Path) -> dict:
    manifest = load_manifest(root)
    audio = Path(str(manifest.get("verification", {}).get("test_audio", "")))
    if not audio.is_file():
        raise RuntimeError("模型验收未保留测试音频，无法验证用户转写入口")
    output = root / "verification-transcript.json"
    launcher = Path(__file__).with_name("run_asr.py")
    result = run(
        [sys.executable, str(launcher), "--input", str(audio), "--output", str(output), "--runtime-root", str(root)],
        check=False,
    )
    if result.returncode != 0 or not output.is_file():
        raise RuntimeError("run_asr.py 用户入口未能生成标准逐字稿 JSON")
    try:
        payload = json.loads(output.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError("用户入口生成的逐字稿 JSON 无法解析") from exc
    segments = payload.get("segments") or []
    if not segments or not all(row.get("text") and float(row.get("end", 0)) > float(row.get("start", 0)) for row in segments):
        raise RuntimeError("用户入口生成的逐字稿缺少非空文本或有效时间戳")
    return {"output": str(output), "segments": len(segments)}


def install(root: Path) -> dict:
    root.parent.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(root.parent).free
    if free_bytes < MIN_FREE_BYTES:
        raise RuntimeError(f"磁盘空间不足：至少需要 8 GB，当前可用 {free_bytes / 1024**3:.1f} GB")
    ensure_ffmpeg()
    base_python = ensure_python()
    python = create_venv(root, base_python)
    used_index = install_packages(python)
    verification = verify_models(root, python)
    if not verification.get("verified"):
        raise RuntimeError("中文 ASR 测试没有同时得到非空文本和有效时间戳")
    manifest = {
        "schema_version": "1.0",
        "runtime_root": str(root),
        "venv_python": str(python),
        "base_python": base_python,
        "package_index": used_index,
        "models": ["paraformer-zh", "fsmn-vad", "ct-punc", "cam++"],
        "model_cache": str(root / "models"),
        "verified": True,
        "open_box_verified": False,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "verification_text": verification.get("text"),
        "verification": verification,
    }
    manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        manifest["entrypoint_verification"] = verify_user_entrypoint(root)
        manifest["open_box_verified"] = True
    except RuntimeError:
        manifest["verified"] = False
        manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return check_state(root)


def verify_existing(root: Path) -> dict:
    python = venv_python(root)
    if not python:
        raise RuntimeError("ASR 独立运行时尚未安装")
    verification = verify_models(root, python)
    if not verification.get("verified"):
        raise RuntimeError("ASR 中文测试未通过")
    manifest = load_manifest(root)
    manifest.update({
        "venv_python": str(python),
        "verified": True,
        "open_box_verified": False,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "verification_text": verification.get("text"),
        "verification": verification,
    })
    manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        manifest["entrypoint_verification"] = verify_user_entrypoint(root)
        manifest["open_box_verified"] = True
    except RuntimeError:
        manifest["verified"] = False
        manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    manifest_path(root).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return check_state(root)


def main() -> int:
    parser = argparse.ArgumentParser(description="直播切片 Skill 的 ASR 安装向导")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--plan", action="store_true")
    action.add_argument("--install", action="store_true")
    action.add_argument("--verify", action="store_true")
    parser.add_argument("--authorized", action="store_true", help="确认用户已明确授权联网安装与模型下载")
    parser.add_argument("--runtime-root")
    args = parser.parse_args()
    root = runtime_root(args.runtime_root)
    try:
        if args.check:
            payload = check_state(root)
        elif args.plan:
            payload = plan(root)
        elif args.install:
            if not args.authorized:
                raise RuntimeError("缺少 --authorized；请先展示安装计划并取得用户明确授权")
            payload = install(root)
        else:
            payload = verify_existing(root)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "runtime_root": str(root)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **payload}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
