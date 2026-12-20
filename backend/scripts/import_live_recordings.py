"""录屏目录扫描导入（运行机计划任务用）。

用法（Windows 运行机）：
    cd backend
    python scripts/import_live_recordings.py --dir D:\\qianchuan\\recordings
    python scripts/import_live_recordings.py --json          # 给脚本/计划任务解析
    python scripts/import_live_recordings.py --dry-run       # 只看会导入什么，不写库

约定：
- 每个子目录放一个 manifest.json（结构见 docs/live-recording-foundation.md）；
- 根目录下散落的 BrandBAI_*.zip 也会被识别（文件名解析只给主体线索，没有 room_id 时进 unmatched）；
- 幂等：同账户+场次+checksum 重复运行不会新增行。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services import live_recording_service as svc  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="扫描录屏目录并幂等导入")
    parser.add_argument(
        "--dir",
        default=(settings.recording_import_dir or ""),
        help="录屏根目录，默认取 RECORDING_IMPORT_DIR",
    )
    parser.add_argument("--dry-run", action="store_true", help="只列出将要导入的内容")
    parser.add_argument("--json", action="store_true", help="输出 JSON（给计划任务解析）")
    args = parser.parse_args(argv)

    root = Path(args.dir).expanduser() if args.dir else None
    if root is None:
        print("缺少 --dir，且未配置 RECORDING_IMPORT_DIR", file=sys.stderr)
        return 2
    if not root.is_dir():
        print(f"目录不存在：{root}", file=sys.stderr)
        return 2

    if args.dry_run:
        manifests = sorted(root.glob(f"*/{svc.MANIFEST_NAME}"))
        zips = sorted(root.glob("*.zip"))
        payload = {
            "root": str(root),
            "manifests": [str(item) for item in manifests],
            "pluginZips": [
                {"path": str(item), "parsed": svc.parse_plugin_filename(item.name)}
                for item in zips
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else payload)
        return 0

    db = SessionLocal()
    try:
        result = svc.scan_import_dir(db, root)
    finally:
        db.close()

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"导入完成：imported={result['imported']} exists={result['exists']} "
            f"unmatched={result['unmatched']} errors={len(result['errors'])}"
        )
        for item in result["items"]:
            print(
                f"  - {item.get('status'):9s} id={item.get('recordingId')} "
                f"match={item.get('matchStatus', '')} {item.get('path')}"
            )
        for error in result["errors"]:
            print(f"  ! {error.get('path')} {error.get('field', '')} {error.get('message')}")
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
