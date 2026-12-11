"""标签关键字映射：源表是飞书在线表格（每店一个 sheet），本地 xlsx 兜底。

表格约定：
- 每个店铺一个 sheet，sheet 名就是店铺关键字（一店/二店/独束/小花/男装），
  以后新增店铺按同样方式加 sheet；
- 列固定：A 店铺关键字、B 店铺、C 标签名、D 标签关键词；
- 「说明」sheet 跳过。

运行时：
- 缓存文件 backend/data/tag_keywords.json，按 mtime 热加载；
- 指令里关键字查不到时，重读在线表格对应 sheet（只读一页）再判断一次，
  仍然没有才回未找到；
- 在线表格读取失败时回落本地 backend/data/tag_list_source.xlsx。
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.models.advertising import Advertiser
from app.services import material_tag_service

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
SOURCE_PATH = DATA_DIR / "tag_list_source.xlsx"
CACHE_PATH = DATA_DIR / "tag_keywords.json"
SKIP_SHEETS = {"说明"}

# 飞书在线表格（陈自强的云空间，lark-cli 用户身份创建并读取）
ONLINE_TOKEN = "VQQdsbOVYhcLF2tdeGicD29fn2d"
ONLINE_TITLE = "五个店铺标签清单（在线）"
ONLINE_URL = f"https://my.feishu.cn/sheets/{ONLINE_TOKEN}"
ONLINE_RANGE = "A1:D500"

_CACHE: dict = {"mtime": None, "data": {}}
_ROW_RE = re.compile(r"^\[row=(\d+)\]\s?(.*)$")

_TENANT_TOKEN_CACHE: dict = {"token": "", "expiresAt": 0.0}
_SHEET_IDS_CACHE: dict = {"at": 0.0, "map": {}}


def _tenant_token() -> str:
    now = time.time()
    if _TENANT_TOKEN_CACHE["token"] and now < _TENANT_TOKEN_CACHE["expiresAt"]:
        return _TENANT_TOKEN_CACHE["token"]
    from app.core.config import settings

    payload = json.dumps(
        {"app_id": settings.feishu_app_id, "app_secret": settings.feishu_app_secret}
    ).encode()
    request = urllib.request.Request(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        data = json.loads(response.read().decode("utf-8"))
    token = data.get("tenant_access_token") or ""
    if not token:
        raise RuntimeError(f"获取 tenant token 失败：{data.get('msg')}")
    _TENANT_TOKEN_CACHE.update(
        {"token": token, "expiresAt": now + int(data.get("expire") or 7200) - 120}
    )
    return token


def _tenant_get(path: str) -> dict:
    request = urllib.request.Request(
        f"https://open.feishu.cn/open-apis{path}",
        headers={"Authorization": f"Bearer {_tenant_token()}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode("utf-8") or "{}")
    if int(body.get("code", -1)) != 0:
        raise RuntimeError(f"code={body.get('code')} msg={body.get('msg')}")
    return body.get("data") or {}


def _tenant_sheet_ids() -> dict[str, str]:
    now = time.time()
    if _SHEET_IDS_CACHE["map"] and now < _SHEET_IDS_CACHE["at"]:
        return _SHEET_IDS_CACHE["map"]
    data = _tenant_get(f"/sheets/v3/spreadsheets/{ONLINE_TOKEN}/sheets/query")
    mapping = {
        item.get("title") or "": item.get("sheet_id") or ""
        for item in data.get("sheets") or []
    }
    _SHEET_IDS_CACHE.update({"at": now + 300, "map": mapping})
    return mapping


def _fetch_online_sheet_tenant(key: str) -> list[tuple[int, str, str]]:
    """应用 tenant token 读在线表（表格已共享给应用为可阅读时可用）。"""
    sheet_id = _tenant_sheet_ids().get(key)
    if not sheet_id:
        raise RuntimeError(f"在线表缺少 sheet：{key}")
    data = _tenant_get(
        f"/sheets/v2/spreadsheets/{ONLINE_TOKEN}/values/{sheet_id}!A1:D500"
    )
    rows = (data.get("valueRange") or {}).get("values") or []
    return [
        (
            index,
            norm(row[2] if len(row) > 2 else ""),
            norm(row[3] if len(row) > 3 else ""),
        )
        for index, row in enumerate(rows, start=1)
    ]


def _stores() -> tuple[dict[str, str], dict[str, str], tuple[str, ...]]:
    # 延迟导入：店铺关键字定义在 feishu_command_service，避免循环导入
    from app.services.feishu_command_service import STORE_ACCOUNT_IDS, STORE_KEYWORDS, STORE_ORDER

    return STORE_KEYWORDS, STORE_ACCOUNT_IDS, STORE_ORDER


def _resolve_store(db, key: str) -> tuple[str, str]:
    store_keywords, account_ids, _ = _stores()
    target = store_keywords[key]
    explicit_id = account_ids.get(key)
    if explicit_id:
        row = db.scalar(select(Advertiser).where(Advertiser.advertiser_id == explicit_id))
        return (explicit_id, target) if row else ("", target)
    rows = db.scalars(select(Advertiser).where(Advertiser.status == "active")).all()
    for row in rows:
        name = row.name or ""
        if target in name or name in target:
            return str(row.advertiser_id), name
    for row in rows:
        if target[:4] and target[:4] in (row.name or ""):
            return str(row.advertiser_id), row.name or target
    return "", target


def norm(value) -> str:
    """单元格值转文本：数字 899 转 "899"，空值为 ""。"""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def load_mapping() -> dict:
    try:
        mtime = CACHE_PATH.stat().st_mtime
    except OSError:
        return {}
    if _CACHE["mtime"] != mtime:
        try:
            _CACHE["data"] = json.loads(CACHE_PATH.read_text("utf-8"))
            _CACHE["mtime"] = mtime
        except (OSError, ValueError):
            return _CACHE["data"] or {}
    return _CACHE["data"]


def save_mapping(payload: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def lookup(store_key: str, keyword: str, tags: list[dict]) -> dict | None:
    """关键字映射优先匹配：一个关键字固定对应一个标签。

    标签 id 与名字双保险：标签被删了重建时 id 会变，按名字兜底。
    """
    entry = (
        ((load_mapping().get("stores") or {}).get(store_key) or {})
        .get("keywords", {})
        .get(keyword)
    )
    if not isinstance(entry, dict):
        return None
    tag_id = str(entry.get("tagId") or "")
    tag_name = str(entry.get("tagName") or "")
    for tag in tags:
        if tag_id and str(tag.get("id")) == tag_id:
            return tag
    for tag in tags:
        if tag_name and str(tag.get("name") or "") == tag_name:
            return tag
    return None


# ---------------- 表格解析 ----------------


def _assemble_store(db, key: str, rows: list[tuple[int, str, str]]) -> tuple[dict, dict]:
    """把单个店铺的 (行号, 标签名, 关键字) 行解析成映射与统计。"""
    advertiser_id, store_name = _resolve_store(db, key)
    stat = {
        "storeName": store_name,
        "advertiserId": advertiser_id,
        "sheet": key,
        "total": 0,
        "mapped": 0,
        "empty": [],
        "conflicts": [],
        "missingTags": [],
    }
    store = {"advertiserId": advertiser_id, "storeName": store_name, "keywords": {}}
    if not advertiser_id:
        return store, stat
    tags = material_tag_service.list_tags(db, advertiser_id)
    hits_by_keyword: dict[str, list[dict]] = {}
    for row_number, tag_name, keyword in rows:
        if not tag_name and not keyword:
            continue
        stat["total"] += 1
        if not keyword:
            stat["empty"].append(f"第{row_number}行 {tag_name}")
            continue
        tag = next((item for item in tags if str(item.get("name") or "") == tag_name), None)
        if tag is None:
            stat["missingTags"].append(f"第{row_number}行 {tag_name}")
            continue
        hits_by_keyword.setdefault(keyword, []).append(
            {"tagId": tag["id"], "tagName": tag["name"]}
        )

    for keyword, hits in hits_by_keyword.items():
        names: list[str] = []
        for hit in hits:
            if hit["tagName"] not in names:
                names.append(hit["tagName"])
        if len(names) > 1:
            # 同一店铺同一关键字对应多个标签：冲突，不写入映射
            stat["conflicts"].append({"keyword": keyword, "tags": names})
            continue
        store["keywords"][keyword] = {"tagId": hits[0]["tagId"], "tagName": hits[0]["tagName"]}
    stat["mapped"] = len(store["keywords"])
    return store, stat


def _workbook_rows(path: Path) -> tuple[dict[str, list[tuple[int, str, str]]], list[str]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, data_only=True)
    rows_by_store: dict[str, list[tuple[int, str, str]]] = {}
    unknown: list[str] = []
    _, _, order = _stores()
    for sheet in workbook.worksheets:
        key = sheet.title.strip()
        if key in SKIP_SHEETS:
            continue
        if key not in order:
            unknown.append(key)
            continue
        rows: list[tuple[int, str, str]] = []
        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            tag_name = norm(row[2] if len(row) > 2 else "")
            keyword = norm(row[3] if len(row) > 3 else "")
            rows.append((row_number, tag_name, keyword))
        rows_by_store[key] = rows
    return rows_by_store, unknown


def build_mapping(db, path: Path) -> tuple[dict, dict, list[str]]:
    """解析本地 xlsx，返回 (映射 payload, 各店统计, 未识别 sheet 列表)。"""
    _, _, order = _stores()
    rows_by_store, unknown = _workbook_rows(path)
    stats: dict[str, dict] = {}
    stores: dict[str, dict] = {}
    for key in order:
        store, stat = _assemble_store(db, key, rows_by_store.get(key, []))
        stores[key] = store
        stats[key] = stat
    payload = {
        "updatedAt": _now(),
        "source": "local",
        "sourceName": path.name,
        "sourceMtime": path.stat().st_mtime,
        "stores": stores,
    }
    return payload, stats, unknown


# ---------------- 在线表格 ----------------


def _cli_path() -> str:
    found = shutil.which("lark-cli")
    if found:
        return found
    base = Path.home() / ".trae-cn" / "plugins" / "trae-remote-official" / "lark"
    for candidate in sorted(base.glob("*/bin/lark-cli.exe"), reverse=True):
        return str(candidate)
    return "lark-cli"


def _run_cli(args: list[str], timeout: int = 40) -> dict:
    proc = subprocess.run(
        [_cli_path(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "").strip()[:300])
    payload = json.loads(proc.stdout or "{}")
    if not payload.get("ok"):
        error = payload.get("error") or payload.get("msg") or "lark-cli 返回失败"
        raise RuntimeError(str(error)[:300])
    return payload.get("data") or {}


def _parse_csv(text: str) -> list[tuple[int, str, str]]:
    rows: list[tuple[int, str, str]] = []
    for line in (text or "").splitlines():
        match = _ROW_RE.match(line)
        if not match:
            continue
        cells = next(csv.reader(io.StringIO(match.group(2))), [])
        tag_name = norm(cells[2] if len(cells) > 2 else "")
        keyword = norm(cells[3] if len(cells) > 3 else "")
        rows.append((int(match.group(1)), tag_name, keyword))
    return rows


def fetch_online_sheet(key: str) -> list[tuple[int, str, str]]:
    """读在线表格的单个店铺 sheet：应用 tenant token 优先，失败再走 lark-cli。"""
    try:
        return _fetch_online_sheet_tenant(key)
    except Exception as exc:
        logger.warning("应用读取在线标签表失败，改用 lark-cli：%s", exc)
    data = _run_cli(
        [
            "sheets",
            "+csv-get",
            "--spreadsheet-token",
            ONLINE_TOKEN,
            "--sheet-name",
            key,
            "--range",
            ONLINE_RANGE,
            "--json",
        ]
    )
    return _parse_csv(data.get("annotated_csv") or "")


def refresh_online(db, store_key: str = "") -> bool:
    """重读在线表格：指定店铺只读该 sheet，否则全量；失败回落本地 xlsx。"""
    _, _, order = _stores()
    try:
        if store_key:
            store, stat = _assemble_store(db, store_key, fetch_online_sheet(store_key))
            data = load_mapping() or {"stores": {}}
            data.setdefault("stores", {})[store_key] = store
            data.update({"updatedAt": _now(), "source": "online", "onlineToken": ONLINE_TOKEN})
            save_mapping(data)
            logger.info("已重读在线标签表 %s：映射 %s 条", store_key, stat["mapped"])
            return True

        stats: dict[str, dict] = {}
        stores: dict[str, dict] = {}
        for key in order:
            store, stat = _assemble_store(db, key, fetch_online_sheet(key))
            stores[key] = store
            stats[key] = stat
        save_mapping(
            {
                "updatedAt": _now(),
                "source": "online",
                "onlineToken": ONLINE_TOKEN,
                "stores": stores,
            }
        )
        logger.info("已重读在线标签表全量：%s", {k: v["mapped"] for k, v in stats.items()})
        return True
    except Exception as exc:
        logger.warning("在线标签表读取失败，回落本地 xlsx：%s", exc)

    if not SOURCE_PATH.exists():
        return False
    payload, _, _ = build_mapping(db, SOURCE_PATH)
    if store_key and payload["stores"].get(store_key):
        data = load_mapping() or {"stores": {}}
        data.setdefault("stores", {})[store_key] = payload["stores"][store_key]
        data.update({"updatedAt": _now(), "source": "local", "sourceName": SOURCE_PATH.name})
        save_mapping(data)
        return True
    save_mapping(payload)
    return True


def import_file(db, path: Path) -> tuple[dict, dict, list[str]]:
    """导入指定 xlsx：复制成稳定源表（本地兜底），再解析并写入缓存。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if path.resolve() != SOURCE_PATH.resolve():
        shutil.copy2(path, SOURCE_PATH)
    payload, stats, unknown_sheets = build_mapping(db, SOURCE_PATH)
    save_mapping(payload)
    return payload, stats, unknown_sheets


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
