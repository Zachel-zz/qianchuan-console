#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""全域历史冷备：冻结快照 / 校验行数 / 恢复读取（P1-4）。

背景：
  - 千川计划升级乘方是「剪切」不是「复制」，原全域历史数据在平台侧不再可查；
  - 本地库没有 report_data_period 分区列（P0 的分区是接口参数，不是库字段），
    因此冷备采用「整库一致性快照」，不做行级裁剪，避免误删跨表关联；
  - 快照落盘后设为只读，并生成 manifest（每表行数、全域历史行数、字节、sha256）。

子命令：
  freeze       用 SQLite 在线备份 API 生成冷备，校验完整性并写 manifest；
  verify       按 manifest 复核 sha256、每表行数、全域历史行数与金额汇总；
  restore-read 把冷备复制到 _restore 临时目录，只读打开做恢复读取演练（不覆盖生产库）；
  list         列出已有冷备；
  prune        按保留份数清理旧冷备（至少保留 2 份）；
  estimate     按单份大小估算保留期容量（写入发布单）。

用法：
  python scripts/archive_db.py freeze
  python scripts/archive_db.py freeze --cutover 2026-08-01 --archive-root D:\\backup\\qc-archive
  python scripts/archive_db.py verify --archive backups\\archive\\2026-08-01
  python scripts/archive_db.py restore-read --archive backups\\archive\\2026-08-01
  python scripts/archive_db.py list
  python scripts/archive_db.py prune --keep 8
  python scripts/archive_db.py estimate --archive backups\\archive\\2026-08-01 --copies 8

退出码：0 成功；1 校验/执行失败；2 参数或环境错误。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import stat
import subprocess
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(PROJECT_ROOT, "backend", "data", "qianchuan_ops.db")
DEFAULT_ARCHIVE_ROOT = os.path.join(PROJECT_ROOT, "backups", "archive")
DEFAULT_CUTOVER = "2026-08-01"  # 2026-08-01 起电商技术服务费不再纳入综合营销 ROI，也是全域/乘方分区断点

# 全域历史核心表：manifest 会单独记录这些表在切换日之前的行数与金额。
CORE_DATE_COLUMNS = [
    "stat_date",
    "start_date",
    "created_at",
    "run_at",
    "updated_at",
]
CORE_AGGREGATES = [
    ("metric_points", "cost"),
    ("fact_material_daily", "cost"),
    ("fact_plan_product_daily", "cost"),
    ("fact_material_baseline", "cost"),
    ("fact_product_baseline", "cost"),
]


def _utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def now_text() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def stamp_text() -> str:
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def open_readonly(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=30)
    conn.execute("PRAGMA query_only = ON")
    return conn


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(r[0]) for r in rows]


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute("PRAGMA table_info({0})".format(quote_ident(table))).fetchall()
    return [str(r[1]) for r in rows]


def pick_date_column(columns: list[str]) -> str:
    for candidate in CORE_DATE_COLUMNS:
        if candidate in columns:
            return candidate
    return ""


def count_rows(conn: sqlite3.Connection, table: str) -> int:
    try:
        return int(conn.execute("SELECT COUNT(*) FROM {0}".format(quote_ident(table))).fetchone()[0])
    except sqlite3.Error:
        return 0


def count_before(
    conn: sqlite3.Connection, table: str, date_column: str, cutover: str
) -> int | None:
    if not date_column:
        return None
    sql = 'SELECT COUNT(*) FROM {0} WHERE {1} < ?'.format(
        quote_ident(table), quote_ident(date_column)
    )
    try:
        return int(conn.execute(sql, (cutover,)).fetchone()[0])
    except sqlite3.Error:
        return None


def table_bytes(conn: sqlite3.Connection, table: str) -> int | None:
    """dbstat 的 name 同时包含表与索引名；通过 sqlite_master.tbl_name 归组。"""
    sql = (
        "SELECT COALESCE(SUM(d.pgsize), 0) FROM dbstat d "
        "WHERE d.name IN (SELECT name FROM sqlite_master WHERE tbl_name = ?)"
    )
    try:
        row = conn.execute(sql, (table,)).fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return None


def aggregate_value(
    conn: sqlite3.Connection, table: str, column: str, date_column: str, cutover: str
) -> float | None:
    if not date_column:
        return None
    sql = "SELECT COALESCE(SUM({0}), 0) FROM {1} WHERE {2} < ?".format(
        quote_ident(column), quote_ident(table), quote_ident(date_column)
    )
    try:
        return round(float(conn.execute(sql, (cutover,)).fetchone()[0] or 0), 2)
    except sqlite3.Error:
        return None


def collect_tables(conn: sqlite3.Connection, cutover: str) -> tuple[list[dict], dict]:
    tables: list[dict] = []
    total_rows = 0
    total_bytes = 0
    historical_rows = 0
    bytes_known = True
    for name in table_names(conn):
        columns = table_columns(conn, name)
        date_column = pick_date_column(columns)
        rows = count_rows(conn, name)
        before = count_before(conn, name, date_column, cutover)
        size = table_bytes(conn, name)
        if size is None:
            bytes_known = False
            size = 0
        total_rows += rows
        total_bytes += size
        if before:
            historical_rows += before
        tables.append(
            {
                "name": name,
                "rows": rows,
                "cutoverColumn": date_column,
                "rowsBeforeCutover": before,
                "bytes": size,
            }
        )
    aggregates: dict[str, float | None] = {}
    for table, column in CORE_AGGREGATES:
        if table not in [t["name"] for t in tables]:
            continue
        columns = table_columns(conn, table)
        if column not in columns:
            aggregates[table + "." + column] = None
            continue
        aggregates[table + "." + column] = aggregate_value(
            conn, table, column, pick_date_column(columns), cutover
        )
    summary = {
        "tableCount": len(tables),
        "rowCount": total_rows,
        "bytes": total_bytes if bytes_known else None,
        "rowsBeforeCutover": historical_rows,
    }
    return tables, {"summary": summary, "aggregates": aggregates}


def git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "-C", PROJECT_ROOT, "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return (out.stdout or "").strip()
    except Exception:
        return ""


def normalize_cutover(value: str) -> str:
    text = (value or "").strip()
    if len(text) == 8 and text.isdigit():
        return "{0}-{1}-{2}".format(text[:4], text[4:6], text[6:8])
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        raise SystemExit("cutover 日期格式应为 YYYY-MM-DD 或 YYYYMMDD：{0}".format(value))
    return text


def archive_name(cutover: str) -> str:
    return "qianchuan_ops_UNI_{0}_{1}.db".format(cutover.replace("-", ""), stamp_text())


def set_readonly(path: str) -> None:
    try:
        os.chmod(path, stat.S_IREAD)
    except Exception:
        pass


def make_writable(path: str) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except Exception:
        pass


def force_remove(path: str) -> None:
    make_writable(path)
    try:
        os.remove(path)
    except Exception:
        pass


def resolve_manifest(path: str) -> tuple[str, str]:
    """返回 (db_path, manifest_path)；path 可以是 db、manifest 或目录。"""
    target = os.path.abspath(path)
    if os.path.isdir(target):
        candidates: list[str] = []
        for dirpath, _dirnames, filenames in os.walk(target):
            if os.path.basename(dirpath) == "_restore":
                continue
            candidates.extend(
                os.path.join(dirpath, name)
                for name in filenames
                if name.endswith(".manifest.json")
            )
        candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        if not candidates:
            raise SystemExit("目录里没有 manifest：{0}".format(target))
        target = candidates[0]
    if target.endswith(".manifest.json"):
        manifest = target
        db_path = target[: -len(".manifest.json")] + ".db"
    elif target.endswith(".db"):
        db_path = target
        manifest = target[: -len(".db")] + ".manifest.json"
    else:
        raise SystemExit("无法识别的归档路径：{0}".format(path))
    return db_path, manifest


def write_json(path: str, payload: dict) -> None:
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def cmd_freeze(args: argparse.Namespace) -> int:
    cutover = normalize_cutover(args.cutover)
    db_path = os.path.abspath(args.db)
    archive_root = os.path.abspath(args.archive_root)
    if not os.path.isfile(db_path):
        print("  [X] 数据库不存在：{0}".format(db_path))
        return 1
    out_dir = os.path.join(archive_root, cutover)
    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
    except Exception as exc:  # noqa: BLE001
        print("  [X] 无法创建归档目录：{0}（{1}）".format(out_dir, exc))
        return 1

    target = os.path.join(out_dir, archive_name(cutover))
    suffix = 1
    while os.path.exists(target):
        # 同一秒内重复冻结时追加序号，绝不覆盖已有冷备
        target = os.path.join(out_dir, archive_name(cutover)[: -len(".db")] + "_{0}.db".format(suffix))
        suffix += 1
    tmp_target = target + ".tmp"
    source_size = file_size(db_path)
    print("  源库：{0}（{1:.1f} MB）".format(db_path, source_size / 1024.0 / 1024.0))
    print("  归档：{0}".format(target))
    print("  切换日：{0}（此日期之前的行计为全域历史）".format(cutover))

    src = None
    dst = None
    try:
        src = open_readonly(db_path)
        dst = sqlite3.connect(tmp_target)
        src.backup(dst)
        check = dst.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise RuntimeError("归档完整性检查未通过：{0}".format(check))
        dst.close()
        dst = None
        src.close()
        src = None
        os.replace(tmp_target, target)
    except Exception as exc:  # noqa: BLE001
        for conn in (dst, src):
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
        if os.path.exists(tmp_target):
            force_remove(tmp_target)
        print("  [X] 冻结失败：{0}".format(exc))
        return 1

    conn = open_readonly(target)
    try:
        tables, extra = collect_tables(conn, cutover)
    finally:
        conn.close()

    archive_size = file_size(target)
    manifest = {
        "format": "qianchuan-cold-archive/1",
        "status": "frozen",
        "createdAt": now_text(),
        "host": platform.node(),
        "appCommit": git_commit(),
        "cutoverDate": cutover,
        "source": {
            "path": db_path,
            "sizeBytes": source_size,
            "sizeMB": round(source_size / 1024.0 / 1024.0, 2),
        },
        "archive": {
            "path": target,
            "sizeBytes": archive_size,
            "sizeMB": round(archive_size / 1024.0 / 1024.0, 2),
            "sha256": file_sha256(target),
        },
        "integrity": "ok",
        "tables": tables,
        "summary": extra["summary"],
        "coreAggregates": extra["aggregates"],
        "retention": {
            "policy": "冷备不随每日备份 30 份轮转；至少保留切换日快照 1 份 + 最近复核副本 1 份，建议 36 个月",
            "minCopies": 2,
            "recommendedMonths": 36,
        },
        "notes": [
            "整库一致性快照，不做行级裁剪：本地库没有 report_data_period 分区列，跨表关联无法安全拆分。",
            "rowsBeforeCutover 仅统计有日期列的表；无日期列的表按整表保留。",
            "归档文件已设为只读；恢复读取请使用 restore-read，不要直接覆盖生产库。",
        ],
    }
    manifest_path = target[: -len(".db")] + ".manifest.json"
    write_json(manifest_path, manifest)
    set_readonly(target)

    summary = extra["summary"]
    print("  [OK] 冻结完成：{0}（{1:.1f} MB）".format(os.path.basename(target), archive_size / 1024.0 / 1024.0))
    print("       表 {0} 张，总行数 {1:,}，切换日前行数 {2:,}".format(
        summary["tableCount"], summary["rowCount"], summary["rowsBeforeCutover"]))
    top = sorted(
        [t for t in tables if t["bytes"]],
        key=lambda t: t["bytes"],
        reverse=True,
    )[:8]
    if top:
        print("       占用最大的表：")
        for item in top:
            print("         - {0}: {1:,} 行 / {2:.1f} MB / 切换日前 {3}".format(
                item["name"], item["rows"], item["bytes"] / 1024.0 / 1024.0,
                "—" if item["rowsBeforeCutover"] is None else "{0:,}".format(item["rowsBeforeCutover"])))
    print("       manifest：{0}".format(manifest_path))
    return 0


def compare_manifest(conn: sqlite3.Connection, manifest: dict) -> list[str]:
    problems: list[str] = []
    cutover = str(manifest.get("cutoverDate") or DEFAULT_CUTOVER)
    current_tables, current_extra = collect_tables(conn, cutover)
    current_map = {t["name"]: t for t in current_tables}
    for expected in manifest.get("tables") or []:
        name = expected.get("name")
        actual = current_map.get(name)
        if not actual:
            problems.append("缺表：{0}".format(name))
            continue
        if int(actual["rows"]) != int(expected.get("rows") or 0):
            problems.append("行数不一致：{0} manifest={1} archive={2}".format(
                name, expected.get("rows"), actual["rows"]))
        expected_before = expected.get("rowsBeforeCutover")
        if expected_before is not None and actual.get("rowsBeforeCutover") != expected_before:
            problems.append("切换日前行数不一致：{0} manifest={1} archive={2}".format(
                name, expected_before, actual.get("rowsBeforeCutover")))
    for key, expected_value in (manifest.get("coreAggregates") or {}).items():
        actual_value = current_extra["aggregates"].get(key)
        if expected_value is None and actual_value is None:
            continue
        if expected_value is None or actual_value is None:
            problems.append("金额汇总不可比：{0} manifest={1} archive={2}".format(
                key, expected_value, actual_value))
            continue
        if abs(float(actual_value) - float(expected_value)) > 0.01:
            problems.append("金额汇总不一致：{0} manifest={1} archive={2}".format(
                key, expected_value, actual_value))
    return problems


def cmd_verify(args: argparse.Namespace) -> int:
    db_path, manifest_path = resolve_manifest(args.archive)
    if not os.path.isfile(db_path):
        print("  [X] 归档不存在：{0}".format(db_path))
        return 1
    if not os.path.isfile(manifest_path):
        print("  [X] manifest 不存在：{0}".format(manifest_path))
        return 1
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    expected_hash = str((manifest.get("archive") or {}).get("sha256") or "")
    actual_hash = file_sha256(db_path)
    problems: list[str] = []
    if expected_hash and expected_hash != actual_hash:
        problems.append("sha256 不一致：manifest={0} archive={1}".format(expected_hash, actual_hash))

    conn = open_readonly(db_path)
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        integrity = str(check[0]).lower() if check else "unknown"
        if integrity != "ok":
            problems.append("integrity_check={0}".format(integrity))
        problems.extend(compare_manifest(conn, manifest))
        sample = {}
        for table in ("metric_points", "fact_material_daily", "fact_plan_product_daily"):
            try:
                row = conn.execute(
                    "SELECT * FROM {0} LIMIT 1".format(quote_ident(table))
                ).fetchone()
                sample[table] = row is not None
            except sqlite3.Error:
                sample[table] = False
    finally:
        conn.close()

    payload = {
        "verifiedAt": now_text(),
        "archive": db_path,
        "manifest": manifest_path,
        "sha256": actual_hash,
        "integrity": "ok" if not problems else "failed",
        "problems": problems,
        "sampleReadable": sample,
        "result": "pass" if not problems else "fail",
    }
    verify_path = db_path[: -len(".db")] + ".verify.json"
    write_json(verify_path, payload)

    print("  归档：{0}".format(db_path))
    print("  manifest：{0}".format(manifest_path))
    if problems:
        print("  [X] 校验失败：")
        for item in problems:
            print("        - {0}".format(item))
        print("       详情：{0}".format(verify_path))
        return 1
    summary = manifest.get("summary") or {}
    print("  [OK] 校验通过：sha256 一致、完整性 ok、{0} 张表行数与金额汇总全部一致".format(
        summary.get("tableCount", "?")))
    print("       总行数 {0:,}，切换日前行数 {1:,}".format(
        int(summary.get("rowCount") or 0), int(summary.get("rowsBeforeCutover") or 0)))
    print("       详情：{0}".format(verify_path))
    return 0


def cmd_restore_read(args: argparse.Namespace) -> int:
    db_path, manifest_path = resolve_manifest(args.archive)
    if not os.path.isfile(db_path) or not os.path.isfile(manifest_path):
        print("  [X] 归档或 manifest 不存在：{0}".format(db_path))
        return 1
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    scratch_dir = os.path.abspath(
        args.scratch_dir or os.path.join(os.path.dirname(db_path), "_restore")
    )
    if not os.path.isdir(scratch_dir):
        os.makedirs(scratch_dir)
    scratch = os.path.join(
        scratch_dir,
        os.path.basename(db_path)[: -len(".db")] + "_readonly_" + stamp_text() + ".db",
    )
    if os.path.abspath(scratch) == os.path.abspath(manifest.get("source", {}).get("path", "")):
        print("  [X] 拒绝写入生产库路径：{0}".format(scratch))
        return 1
    shutil.copy2(db_path, scratch)
    make_writable(scratch)

    conn = open_readonly(scratch)
    problems: list[str] = []
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            problems.append("integrity_check 未通过")
        problems.extend(compare_manifest(conn, manifest))
        counts = {}
        for name in ("metric_points", "fact_material_daily", "fact_plan_product_daily"):
            try:
                counts[name] = int(
                    conn.execute("SELECT COUNT(*) FROM {0}".format(quote_ident(name))).fetchone()[0]
                )
            except sqlite3.Error:
                counts[name] = None
        sample = conn.execute("SELECT * FROM metric_points LIMIT 1").fetchone()
    finally:
        conn.close()

    if problems:
        print("  [X] 恢复读取失败：")
        for item in problems:
            print("        - {0}".format(item))
        return 1

    print("  [OK] 恢复读取通过（只读副本，生产库未被覆盖）")
    print("       副本：{0}".format(scratch))
    print("       核心表行数：{0}".format(
        "，".join("{0}={1}".format(k, "—" if v is None else "{0:,}".format(v)) for k, v in counts.items())))
    print("       样本行可读：{0}".format("是" if sample is not None else "否（表为空）"))
    print("       演练结束后可删除副本：{0}".format(scratch))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    root = os.path.abspath(args.archive_root)
    if not os.path.isdir(root):
        print("  归档目录不存在：{0}".format(root))
        return 0
    manifests: list[str] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        if os.path.basename(dirpath) == "_restore":
            continue
        for name in filenames:
            if name.endswith(".manifest.json"):
                manifests.append(os.path.join(dirpath, name))
    if not manifests:
        print("  没有冷备记录：{0}".format(root))
        return 0
    manifests.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    print("  冷备目录：{0}".format(root))
    print("  {0:<20} {1:<20} {2:>10} {3:>12} {4}".format("切换日", "冻结时间", "大小", "总行数", "状态"))
    for path in manifests:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        archive = (data.get("archive") or {}).get("path", "")
        verify_path = path[: -len(".manifest.json")] + ".verify.json"
        status = data.get("status", "?")
        if os.path.isfile(verify_path):
            try:
                with open(verify_path, "r", encoding="utf-8") as fh:
                    status = "{0}/{1}".format(status, json.load(fh).get("result", "?"))
            except Exception:
                pass
        print("  {0:<20} {1:<20} {2:>9.1f}M {3:>12,} {4}".format(
            str(data.get("cutoverDate", "?")),
            str(data.get("createdAt", "?")),
            float((data.get("archive") or {}).get("sizeMB") or 0),
            int((data.get("summary") or {}).get("rowCount") or 0),
            status,
        ))
        print("       {0}".format(archive))
    print("  共 {0} 份".format(len(manifests)))
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    keep = int(args.keep or 0)
    if keep < 2:
        print("  [X] 保留份数至少为 2（切换日快照 + 最近复核副本），拒绝执行")
        return 2
    root = os.path.abspath(args.archive_root)
    if not os.path.isdir(root):
        print("  归档目录不存在：{0}".format(root))
        return 0
    files: list[str] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        if os.path.basename(dirpath) == "_restore":
            continue
        for name in filenames:
            if name.startswith("qianchuan_ops_UNI_") and name.endswith(".db"):
                files.append(os.path.join(dirpath, name))
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    # 切换日快照永久保留：始终保护最早的一份，其余按 keep 份滚动清理。
    protected = files[-1] if files else ""
    keep_set = set(files[:keep])
    if protected:
        keep_set.add(protected)
    removed = [path for path in files if path not in keep_set]
    for path in removed:
        force_remove(path)
        force_remove(path[: -len(".db")] + ".manifest.json")
        force_remove(path[: -len(".db")] + ".verify.json")
        print("  已清理：{0}".format(path))
    print("  [OK] 保留 {0} 份（含永久保护的切换日快照），清理 {1} 份".format(len(keep_set), len(removed)))
    return 0


def cmd_estimate(args: argparse.Namespace) -> int:
    db_path, manifest_path = resolve_manifest(args.archive)
    if not os.path.isfile(manifest_path):
        print("  [X] manifest 不存在：{0}".format(manifest_path))
        return 1
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    single_mb = float((manifest.get("archive") or {}).get("sizeMB") or 0)
    copies = max(int(args.copies or 1), 1)
    growth = max(float(args.yearly_growth or 0), 0)
    years = max(float(args.years or 0), 0)
    grown_mb = single_mb * ((1 + growth) ** years)
    total_mb = grown_mb * copies
    print("  单份冷备（当前库快照）：{0:.1f} MB".format(single_mb))
    print("  保留份数：{0}；按年增长 {1:.0%}、{2:.1f} 年计算".format(copies, growth, years))
    print("  单份预估：{0:.1f} MB；保留上限：{1:.1f} MB（{2:.2f} GB）".format(
        grown_mb, total_mb, total_mb / 1024.0))
    print("  说明：容量 = 单份整库快照 × 保留份数；明细见 manifest 的 tables[].bytes。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="全域历史冷备：冻结 / 校验 / 恢复读取")
    sub = parser.add_subparsers(dest="action", required=True)

    freeze = sub.add_parser("freeze", help="生成冷备并写 manifest")
    freeze.add_argument("--db", default=DEFAULT_DB, help="生产库路径，默认 backend/data/qianchuan_ops.db")
    freeze.add_argument("--archive-root", default=DEFAULT_ARCHIVE_ROOT, help="归档根目录，默认 backups/archive")
    freeze.add_argument("--cutover", default=DEFAULT_CUTOVER, help="切换日，默认 2026-08-01")
    freeze.set_defaults(func=cmd_freeze)

    verify = sub.add_parser("verify", help="按 manifest 校验归档")
    verify.add_argument("--archive", required=True, help="归档 db / manifest / 目录")
    verify.set_defaults(func=cmd_verify)

    restore = sub.add_parser("restore-read", help="恢复读取演练（只读副本）")
    restore.add_argument("--archive", required=True, help="归档 db / manifest / 目录")
    restore.add_argument("--scratch-dir", default="", help="临时副本目录，默认 <归档目录>/_restore")
    restore.set_defaults(func=cmd_restore_read)

    listing = sub.add_parser("list", help="列出冷备")
    listing.add_argument("--archive-root", default=DEFAULT_ARCHIVE_ROOT, help="归档根目录")
    listing.set_defaults(func=cmd_list)

    prune = sub.add_parser("prune", help="按保留份数清理旧冷备")
    prune.add_argument("--archive-root", default=DEFAULT_ARCHIVE_ROOT, help="归档根目录")
    prune.add_argument("--keep", type=int, default=8, help="保留份数，至少 2")
    prune.set_defaults(func=cmd_prune)

    estimate = sub.add_parser("estimate", help="估算保留期容量")
    estimate.add_argument("--archive", required=True, help="归档 db / manifest / 目录")
    estimate.add_argument("--copies", type=int, default=8, help="保留份数")
    estimate.add_argument("--years", type=float, default=3, help="按几年增长")
    estimate.add_argument("--yearly-growth", type=float, default=0.5, help="年增长率，0.5=50%%")
    estimate.set_defaults(func=cmd_estimate)

    return parser


def main() -> int:
    _utf8_stdout()
    parser = build_parser()
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except SystemExit as exc:
        print("  [X] {0}".format(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
