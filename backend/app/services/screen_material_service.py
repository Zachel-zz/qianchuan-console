"""账户级直播间画面素材 ID 映射（人工核对，优先于接口返回值）。

数据文件：backend/data/live_screen_materials.json

- 键为千川投放账户 ID，值为该账户直播计划的直播间画面素材 ID（LIVE_ROOM，唯一）；
- 判定「画面追投」时任务素材 ID 命中本表 ID 即成立，不依赖 control_task/list
  的 room_info.material_id（实测不是同一个 ID）或接口偶发取空；
- 接口返回与本表不一致时，以本表为准并写 warning 日志（同一差异每进程只记一次），
  便于排查平台字段变化。账户增减时直接维护 JSON，无需重启（按 mtime 自动重载）。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

MAPPING_PATH = Path(__file__).resolve().parents[2] / "data" / "live_screen_materials.json"
_CACHE: dict = {"mtime": None, "accounts": {}}
_LOGGED_MISMATCH: set[tuple[str, str, str]] = set()


def _load() -> dict:
    try:
        mtime = MAPPING_PATH.stat().st_mtime
    except OSError:
        return {}
    if _CACHE["mtime"] != mtime:
        try:
            raw = json.loads(MAPPING_PATH.read_text("utf-8"))
            accounts = raw.get("accounts") if isinstance(raw, dict) else {}
            _CACHE["accounts"] = accounts if isinstance(accounts, dict) else {}
        except (OSError, ValueError):
            logger.warning("直播间画面素材 ID 映射读取失败：%s", MAPPING_PATH)
            _CACHE["accounts"] = {}
        _CACHE["mtime"] = mtime
    return _CACHE["accounts"]


def mapped_screen_material_id(advertiser_id: str) -> str:
    item = _load().get(str(advertiser_id)) or {}
    return str(item.get("screenMaterialId") or "").strip()


def mapped_account_name(advertiser_id: str) -> str:
    item = _load().get(str(advertiser_id)) or {}
    return str(item.get("name") or "").strip()


def apply_mapping(advertiser_id: str, api_value: str) -> str:
    """返回最终使用的画面素材 ID：有映射以映射为准，并记录与接口的差异。"""
    mapped = mapped_screen_material_id(advertiser_id)
    api_value = str(api_value or "").strip()
    if not mapped:
        return api_value
    if api_value and api_value != mapped:
        key = (str(advertiser_id), mapped, api_value)
        if key not in _LOGGED_MISMATCH:
            _LOGGED_MISMATCH.add(key)
            logger.warning(
                "直播间画面素材 ID 与接口不一致（以映射为准）：账户=%s 映射=%s 接口=%s",
                advertiser_id,
                mapped,
                api_value,
            )
    return mapped
