# -*- coding: utf-8 -*-
"""按周/素材清单批量下载抖音原片，一条素材一个独立进程。

为什么要一条一进程（2026-12-15 实测结论）：
`brandbai-douyin-download` 的批量模式（一次传多个 `--video`）在同一个浏览器会话里
连续导航多个作品时，只有第 1 条能取到作品元数据，其余全部 `not_available`；
单条重跑则 100% 成功。因此这里把每一条素材拆成一次独立调用，串行执行。

产物与幂等：
- 落盘 `backend/data/video_cache/{advertiser_id}/{material_id}.mp4`（与
  material_video_service 的缓存路径一致），文件已存在且非空即跳过；
- 失败项把原因（工具 status / stderr 片段）写进结果 JSON 与同批日志，便于重跑。

用法：
  # 上周（最近一个完整自然周），只跑前 5 条样本
  backend\\.venv\\Scripts\\python.exe backend\\scripts\\download_week_videos.py --week 2026-12-07 --limit 5

  # 指定账户 + 指定周
  backend\\.venv\\Scripts\\python.exe backend\\scripts\\download_week_videos.py --week 2026-12-07 --advertiser 1866351496458307

  # 整周全部（超过 50 条必须显式 --yes）
  backend\\.venv\\Scripts\\python.exe backend\\scripts\\download_week_videos.py --week 2026-12-07 --yes

  # 用 export_week_video_links.py 产出的表
  backend\\.venv\\Scripts\\python.exe backend\\scripts\\download_week_videos.py --links-xlsx exports\\有消耗视频直链_20261207-20261213.xlsx

结果：backend/data/video_fetch_runs/{时间戳}.json + .log
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
CACHE_DIR = BACKEND_DIR / "data" / "video_cache"
RESULT_DIR = BACKEND_DIR / "data" / "video_fetch_runs"
BRANDBAI_DIR = PROJECT_DIR / "brandbai-douyin-download_v0.6.0"
BRANDBAI_PYTHON = BRANDBAI_DIR / ".venv" / "Scripts" / "python.exe"
BRANDBAI_ENTRY = BRANDBAI_DIR / "scripts" / "run_foundation.py"
DEFAULT_PROFILE = Path.home() / ".brandbai_login_profile"

LINK_SHEET = "有消耗视频直链"


def _fail(message: str) -> None:
    print(f"[ERROR] {message}", file=sys.stderr)
    raise SystemExit(2)


# --------------------------------------------------------------------------- 清单


def load_from_week(week: str, advertiser: str) -> list[dict]:
    """直接读库生成清单（复用 export_week_video_links 的取数与直链解析）。"""
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))
    import export_week_video_links as export  # noqa: PLC0415

    anchor = date.fromisoformat(week)
    week_start = anchor - timedelta(days=anchor.weekday())
    con = export.connect_ro()
    try:
        rows, _advertisers, _gaps = export.build_rows(con, [week_start])
    finally:
        con.close()
    if advertiser:
        rows = [row for row in rows if row["advertiserId"] == advertiser]
    return rows


def load_from_xlsx(path: Path) -> list[dict]:
    """读取 export_week_video_links.py 产出的表（按表头中文名映射回字段）。"""
    from openpyxl import load_workbook  # noqa: PLC0415

    sys.path.insert(0, str(BACKEND_DIR / "scripts"))
    import export_week_video_links as export  # noqa: PLC0415

    wb = load_workbook(path, read_only=True, data_only=True)
    if LINK_SHEET not in wb.sheetnames:
        _fail(f"{path} 里没有「{LINK_SHEET}」工作表")
    ws = wb[LINK_SHEET]
    header = [str(cell.value or "").strip() for cell in next(ws.iter_rows(min_row=1, max_row=1))]
    key_by_label = {label: key for key, label, _ in export.COLUMNS}
    index = {key_by_label[label]: pos for pos, label in enumerate(header) if label in key_by_label}
    missing = [key for key, _, _ in export.COLUMNS if key in ("advertiserId", "materialId", "douyinUrl")
               and key not in index]
    if missing:
        _fail(f"{path} 缺少必需列：{missing}")
    rows: list[dict] = []
    for values in ws.iter_rows(min_row=2, values_only=True):
        row = {
            key: (values[pos] if pos < len(values) else None)
            for key, pos in index.items()
        }
        row["advertiserId"] = str(row.get("advertiserId") or "")
        row["materialId"] = str(row.get("materialId") or "")
        row["douyinUrl"] = str(row.get("douyinUrl") or "")
        row["cost"] = float(row.get("cost") or 0)
        rows.append(row)
    wb.close()
    return rows


def select_items(rows: list[dict], limit: int, materials: list[str]) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    picked: list[dict] = []
    for row in sorted(rows, key=lambda r: -float(r.get("cost") or 0)):
        key = (str(row.get("advertiserId") or ""), str(row.get("materialId") or ""))
        if not key[0] or not key[1] or key in seen:
            continue
        if materials and key[1] not in materials:
            continue
        if not str(row.get("douyinUrl") or ""):
            continue
        seen.add(key)
        picked.append(row)
        if limit and len(picked) >= limit:
            break
    return picked


# --------------------------------------------------------------------------- 取片


def target_path(advertiser_id: str, material_id: str) -> Path:
    return CACHE_DIR / advertiser_id / f"{material_id}.mp4"


def _existing(path: Path) -> bool:
    return path.exists() and path.stat().st_size > 0


def _read_manifest_reason(out_dir: Path, aweme_id: str) -> str:
    """从 download_manifest.json 里取出这一条的失败原因（拿不到就返回空串）。"""
    path = out_dir / "download_manifest.json"
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    head = str(data.get("status") or "")
    detail = ""
    for work in data.get("works") or []:
        if str(work.get("aweme_id") or "") != aweme_id:
            continue
        video = (work.get("downloads") or {}).get("video") or {}
        detail = str(video.get("status") or "")
        if video.get("error"):
            detail += f"：{video.get('error')}"
        break
    parts = [f"manifest={head}"] if head else []
    if detail:
        parts.append(f"video={detail}")
    return " ".join(parts)


def download_one(item: dict, args: argparse.Namespace) -> dict:
    """一条素材一次独立进程；成功即复制到 video_cache，失败返回原因。"""
    advertiser_id = str(item["advertiserId"])
    material_id = str(item["materialId"])
    url = str(item["douyinUrl"])
    target = target_path(advertiser_id, material_id)
    aweme_id = str(item.get("awemeItemId") or url.rstrip("/").rsplit("/", 1)[-1])

    if _existing(target):
        return {
            "status": "exists",
            "advertiserId": advertiser_id,
            "materialId": material_id,
            "awemeItemId": aweme_id,
            "url": url,
            "file": str(target),
            "bytes": target.stat().st_size,
        }

    out_dir = Path(tempfile.gettempdir()) / "qianchuan_video_fetch" / f"{advertiser_id}_{material_id}_{int(time.time())}"
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)

    cmd = [
        str(BRANDBAI_PYTHON),
        str(BRANDBAI_ENTRY),
        "works",
        "--video", url,
        "--assets", "primary",
        "--profile-dir", str(args.profile_dir),
        "--out", str(out_dir),
        "--download-timeout", str(args.download_timeout),
        "--login-wait", str(args.login_wait),
    ]
    if args.dry_run:
        return {"status": "dry_run", "cmd": cmd}

    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BRANDBAI_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=args.download_timeout + args.extra_timeout,
        )
        stdout, stderr, code = proc.stdout or "", proc.stderr or "", proc.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = (exc.stderr or b"").decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        code = -1
        stderr += f"\n[wrapper] 进程超时（{args.download_timeout + args.extra_timeout:.0f}s）"
    elapsed = round(time.time() - started, 1)

    mp4s = sorted(out_dir.rglob("*.mp4"), key=lambda path: path.stat().st_size, reverse=True)
    video = next((path for path in mp4s if path.name == "视频.mp4"), mp4s[0] if mp4s else None)

    result = {
        "advertiserId": advertiser_id,
        "materialId": material_id,
        "awemeItemId": aweme_id,
        "url": url,
        "cost": round(float(item.get("cost") or 0), 2),
        "exitCode": code,
        "elapsedSeconds": elapsed,
    }

    if video is not None and video.stat().st_size > 0:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_target = target.with_suffix(".mp4.part")
        shutil.copyfile(video, tmp_target)
        tmp_target.replace(target)
        result.update({"status": "ok", "file": str(target), "bytes": target.stat().st_size})
        shutil.rmtree(out_dir, ignore_errors=True)
        return result

    reason = _read_manifest_reason(out_dir, aweme_id)
    tail = [line for line in (stderr or stdout).strip().splitlines() if line.strip()][-3:]
    result.update(
        {
            "status": "failed",
            "reason": reason or (tail[-1] if tail else f"exit={code} 且未找到 mp4"),
            "stderrTail": "\n".join(tail),
            "workDir": str(out_dir),
        }
    )
    return result


# --------------------------------------------------------------------------- 主流程


def main() -> None:
    parser = argparse.ArgumentParser(description="按周/素材清单批量下载抖音原片（一条一进程）")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--week", help="任一周内日期 YYYY-MM-DD，自动归到该周周一（读库生成清单）")
    source.add_argument("--links-xlsx", help="export_week_video_links.py 产出的 xlsx")
    parser.add_argument("--advertiser", default="", help="只跑指定账户ID（--week 模式）")
    parser.add_argument("--material", action="append", default=[], help="只跑指定素材ID，可重复")
    parser.add_argument("--limit", type=int, default=0, help="最多跑 N 条（0=不限制）")
    parser.add_argument("--profile-dir", default=str(DEFAULT_PROFILE), help="抖音登录态 Chrome 资料夹")
    parser.add_argument("--download-timeout", type=float, default=180.0, help="单条下载超时（秒）")
    parser.add_argument("--login-wait", type=float, default=30.0, help="等待登录超时（秒）")
    parser.add_argument("--extra-timeout", type=float, default=180.0, help="进程级超时冗余（秒）")
    parser.add_argument("--pause", type=float, default=1.5, help="两条之间停顿（秒），避免连续导航过快")
    parser.add_argument("--yes", action="store_true", help="超过 50 条时确认执行（防止误跑整周全量）")
    parser.add_argument("--dry-run", action="store_true", help="只打印将要执行的命令，不下载")
    args = parser.parse_args()

    if not args.dry_run:
        if not BRANDBAI_PYTHON.exists():
            _fail(f"找不到取片器解释器：{BRANDBAI_PYTHON}")
        if not Path(args.profile_dir).exists():
            _fail(f"找不到抖音登录态资料夹：{args.profile_dir}")

    if args.week:
        rows = load_from_week(args.week, args.advertiser)
    else:
        rows = load_from_xlsx(Path(args.links_xlsx))

    items = select_items(rows, args.limit, args.material)
    if not items:
        _fail("清单里没有「有直链且未排除」的素材，检查周口径或素材ID过滤条件")
    if len(items) > 50 and not (args.yes or args.dry_run):
        _fail(f"本次将跑 {len(items)} 条（一条一进程，浏览器串行），确认无误请加 --yes；先抽样可加 --limit 5")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    result_path = RESULT_DIR / f"download_{stamp}.json"
    log_path = RESULT_DIR / f"download_{stamp}.log"
    log = log_path.open("w", encoding="utf-8")

    def write(line: str) -> None:
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    write(f"清单 {len(items)} 条｜取片器 {BRANDBAI_PYTHON}｜登录态 {args.profile_dir}")
    results: list[dict] = []
    try:
        for index, item in enumerate(items, 1):
            adv, mid = str(item["advertiserId"]), str(item["materialId"])
            write(f"[{index}/{len(items)}] {adv}/{mid} cost={float(item.get('cost') or 0):.2f} {item.get('douyinUrl')}")
            if index > 1 and args.pause > 0 and not args.dry_run:
                time.sleep(args.pause)
            result = download_one(item, args)
            results.append(result)
            if result["status"] == "ok":
                write(f"    ok  {result['bytes']:,} bytes -> {result['file']}（{result['elapsedSeconds']}s）")
            elif result["status"] == "exists":
                write(f"    skip 已存在（{result['bytes']:,} bytes）")
            elif result["status"] == "dry_run":
                write("    dry-run " + " ".join(result["cmd"]))
            else:
                write(f"    FAIL {result.get('reason')}  workDir={result.get('workDir')}")
    finally:
        log.close()

    ok = [r for r in results if r["status"] in ("ok", "exists")]
    failed = [r for r in results if r["status"] == "failed"]
    summary = {
        "startedAt": stamp,
        "source": {"week": args.week, "xlsx": args.links_xlsx},
        "profileDir": args.profile_dir,
        "total": len(results),
        "ok": len([r for r in results if r["status"] == "ok"]),
        "exists": len([r for r in results if r["status"] == "exists"]),
        "failed": len(failed),
        "successRate": round(len(ok) / len(results), 4) if results else 0,
        "items": results,
    }
    result_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n结果：成功 {summary['ok']} / 已存在 {summary['exists']} / 失败 {summary['failed']} / 共 {summary['total']}")
    print(f"明细：{result_path}")
    print(f"日志：{log_path}")
    raise SystemExit(0 if not failed else 1)


if __name__ == "__main__":
    main()
