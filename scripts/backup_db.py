#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SQLite 数据库每日备份（可独立运行，也可被任务计划程序调用）。

示例：
  backend\\.venv\\Scripts\\python.exe scripts\\backup_db.py
  backend\\.venv\\Scripts\\python.exe scripts\\backup_db.py --out D:\\backup\\qc --keep 14

说明：
  - 用 SQLite 官方 backup API 在线备份，服务运行中也能拿到一致的副本。
  - 备份成功后自动清理旧文件，只保留最近 --keep 份。
  - 失败时退出码为 1，并写入 backups\\备份失败.txt 与 logs\\备份.log，便于发现。
"""

import argparse
import datetime
import json
import os
import re
import sqlite3
import sys


def _utf8_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def project_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_env_value(env_path, key):
    if not os.path.exists(env_path):
        return None
    try:
        with open(env_path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip().upper() == key.upper():
                    return value.strip().strip('"').strip("'")
    except Exception:
        return None
    return None


def resolve_db_path(root, explicit):
    """优先用命令行参数；否则读 backend/.env 的 DATABASE_URL（仅支持 sqlite）。"""
    backend_dir = os.path.join(root, "backend")
    default_db = os.path.join(backend_dir, "data", "qianchuan_ops.db")
    if explicit:
        return os.path.abspath(explicit), "命令行参数"

    url = read_env_value(os.path.join(backend_dir, ".env"), "DATABASE_URL")
    if url and url.lower().startswith("sqlite"):
        raw = url.split("///", 1)[-1] if "///" in url else url.split("//", 1)[-1]
        raw = raw.split("?", 1)[0]
        if raw and raw != ":memory:":
            if not os.path.isabs(raw):
                raw = os.path.join(backend_dir, raw)
            return os.path.abspath(raw), "backend/.env"
    if url:
        return os.path.abspath(default_db), "默认路径（.env 不是 sqlite，已忽略）"
    return os.path.abspath(default_db), "默认路径"


def append_log(log_path, lines):
    try:
        folder = os.path.dirname(log_path)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        with open(log_path, "a", encoding="utf-8") as fh:
            for line in lines:
                fh.write(line + "\n")
    except Exception:
        pass


def prune(out_dir, keep, current_file):
    """只保留最近 keep 份备份，返回被删除的文件名列表。"""
    pattern = re.compile(r"^qianchuan_ops_\d{8}_\d{6}\.db$")
    files = []
    for name in os.listdir(out_dir):
        full = os.path.join(out_dir, name)
        if pattern.match(name) and os.path.isfile(full) and os.path.abspath(full) != os.path.abspath(current_file):
            files.append(full)
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    removed = []
    for old in files[max(keep - 1, 0):]:
        try:
            os.remove(old)
            removed.append(os.path.basename(old))
        except Exception:
            pass
    return removed


def write_status(out_dir, payload):
    latest = os.path.join(out_dir, "_最新备份.json")
    with open(latest, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def fail(out_dir, log_path, reason, extra=None):
    now = datetime.datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    message = "[{0}] 备份失败：{1}".format(stamp, reason)
    print("  [X] " + message)
    if extra:
        print("      " + str(extra))
    append_log(log_path, [message] + (["      " + str(extra)] if extra else []))
    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        with open(os.path.join(out_dir, "备份失败.txt"), "w", encoding="utf-8") as fh:
            fh.write(message + "\n")
            if extra:
                fh.write(str(extra) + "\n")
            fh.write("处理办法见 docs\\局域网部署与运维.md 的「备份与恢复」一节。\n")
        write_status(out_dir, {
            "status": "failed",
            "time": stamp,
            "reason": reason,
            "detail": str(extra) if extra else "",
        })
    except Exception:
        pass
    return 1


def main():
    _utf8_stdout()
    root = project_root()
    parser = argparse.ArgumentParser(description="SQLite 数据库备份")
    parser.add_argument("--db", default=None, help="数据库文件路径，默认取 backend/.env 的 DATABASE_URL")
    parser.add_argument("--out", default=None, help="备份目录，默认 <项目>\\backups")
    parser.add_argument("--keep", type=int, default=30, help="保留份数，默认 30")
    parser.add_argument("--log", default=None, help="日志文件，默认 <项目>\\logs\\备份.log")
    args = parser.parse_args()

    db_path, source = resolve_db_path(root, args.db)
    out_dir = os.path.abspath(args.out) if args.out else os.path.join(root, "backups")
    log_path = os.path.abspath(args.log) if args.log else os.path.join(root, "logs", "备份.log")
    keep = args.keep if args.keep and args.keep > 0 else 30

    print("  数据库：{0}".format(db_path))
    print("  来源：{0}".format(source))
    print("  备份到：{0}（保留最近 {1} 份）".format(out_dir, keep))

    if not os.path.isfile(db_path):
        return fail(out_dir, log_path, "数据库文件不存在：" + db_path)

    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
    except Exception as exc:
        return fail(out_dir, log_path, "无法创建备份目录：" + out_dir, exc)

    now = datetime.datetime.now()
    name = "qianchuan_ops_{0}.db".format(now.strftime("%Y%m%d_%H%M%S"))
    target = os.path.join(out_dir, name)
    tmp_target = target + ".tmp"

    src = None
    dst = None
    try:
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(tmp_target)
        src.backup(dst)
        check = dst.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise RuntimeError("备份文件完整性检查未通过：" + str(check))
        dst.close()
        dst = None
        src.close()
        src = None
        os.replace(tmp_target, target)
    except Exception as exc:
        for conn in (dst, src):
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
        try:
            if os.path.exists(tmp_target):
                os.remove(tmp_target)
        except Exception:
            pass
        return fail(out_dir, log_path, "复制数据库失败", exc)

    size_mb = round(os.path.getsize(target) / 1024.0 / 1024.0, 2)
    removed = prune(out_dir, keep, target)
    kept = len([n for n in os.listdir(out_dir)
                if re.match(r"^qianchuan_ops_\d{8}_\d{6}\.db$", n)])

    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    payload = {
        "status": "ok",
        "time": stamp,
        "file": target,
        "size_mb": size_mb,
        "keep": keep,
        "kept": kept,
    }
    try:
        write_status(out_dir, payload)
        marker = os.path.join(out_dir, "备份失败.txt")
        if os.path.exists(marker):
            os.remove(marker)
    except Exception:
        pass

    line = "[{0}] 备份成功：{1}（{2} MB），当前保留 {3} 份".format(stamp, name, size_mb, kept)
    print("  [OK] " + line)
    append_log(log_path, [line])
    if removed:
        append_log(log_path, ["      已清理旧备份：" + "、".join(removed)])
    return 0


if __name__ == "__main__":
    sys.exit(main())
