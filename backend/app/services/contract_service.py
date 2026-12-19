"""乘方报表契约自检：report/uni_promotion/config/get。

用途：
- 按 data_topic 拉取官方字段声明（metrics / dimensions / query_limit.max_day），
  供前端把「不可获取/待确认」的指标置灰，也供后端校验日期窗口；
- 只反映上游真实返回：token 缺失或接口失败时返回 status=error + reason，
  不猜字段、不造假数据。

缓存：进程内 1 小时。配置型接口几乎不变，每次打开面板都回源会白烧配额；
失败结果不缓存，下一次调用会重新尝试。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from sqlalchemy import select

from app.core.config import settings
from app.datasource.auth import resolve_access_token
from app.datasource.base import SourceStatus
from app.datasource.qianchuan import QianchuanSource
from app.models.advertising import Advertiser

logger = logging.getLogger(__name__)

# 应用实际使用的 4 个乘方 topic（直播/商品 × 账户级/素材级）
CONTRACT_TOPICS = (
    "OVERALL_ROI_LIVE_AWEME",
    "OVERALL_ROI_PRODUCT_PROJECT",
    "OVERALL_ROI_LIVE_MATERIAL_VIDEO",
    "OVERALL_ROI_PRODUCT_MATERIAL",
)
CACHE_TTL_SECONDS = 3600

_CACHE_LOCK = threading.Lock()
_CACHE: dict = {"at": 0.0, "payload": None}


def _field_names(items) -> list[str]:
    """metrics / dimensions 可能是字符串数组，也可能是 {field, name} 对象数组。"""
    names: list[str] = []
    for item in items or []:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = str(item.get("field") or item.get("name") or item.get("key") or "")
        else:
            name = ""
        name = name.strip()
        if name:
            names.append(name)
    return names


def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _topic_block(raw: dict, topic: str) -> dict | None:
    """从 config/get 返回里取出该 topic 的配置块。

    官方返回是 data.custom_config_datas[]（每条 data_topic + metrics/dimensions/query_limit）；
    历史上也兼容直接平铺 metrics 的形态（老测试桩），两者都不认识时返回 None。
    """
    blocks = raw.get("custom_config_datas")
    if isinstance(blocks, list):
        items = [item for item in blocks if isinstance(item, dict)]
        if topic:
            return next(
                (item for item in items if str(item.get("data_topic") or "") == topic), None
            )
        return items[0] if items else None
    if "metrics" in raw or "dimensions" in raw or "query_limit" in raw:
        return raw
    return None


def _error_topic(code, reason: str, raw: dict | None = None) -> dict:
    """失败项只带「请求失败原因」，干净地清空字段声明，避免被读成「未绑定」。"""
    return {
        "status": SourceStatus.ERROR,
        "reason": reason,
        "code": code,
        "metrics": [],
        "dimensions": [],
        "max_day": None,
        "max_day_by_hour": None,
        "raw": raw or {},
    }


def _normalize_topic(result: dict, topic: str = "") -> dict:
    """把适配器返回的 SourceStatus 结果归一化成「声明 + 错误原因」。"""
    if result.get("status") != SourceStatus.OK:
        return _error_topic(
            result.get("code"),
            result.get("message") or "config/get 调用失败",
        )
    raw = result.get("data") or {}
    block = _topic_block(raw, topic)
    if block is None:
        # 平台返回 code=0 但没有该 topic 的配置块：属于响应不完整，同样按失败处理
        return _error_topic(
            0,
            f"响应缺少 data_topic={topic or '未知'} 的配置" if topic else "响应缺少字段声明",
            raw,
        )
    limit = block.get("query_limit")
    if not isinstance(limit, dict):
        limit = {}
    return {
        "status": SourceStatus.OK,
        "reason": "",
        "code": 0,
        "metrics": _field_names(block.get("metrics")),
        "dimensions": _field_names(block.get("dimensions")),
        "max_day": _int_or_none(limit.get("max_day")),
        "max_day_by_hour": _int_or_none(limit.get("max_day_by_hour")),
        "raw": block,
    }


def _contract_advertiser_id(db) -> str:
    """config/get 需要 advertiser_id：优先已登记账户，其次配置里的已知账户。"""
    if db is not None:
        row = db.scalars(select(Advertiser).order_by(Advertiser.id)).first()
        if row is not None and row.advertiser_id:
            return str(row.advertiser_id)
    known = [item.strip() for item in (settings.qc_known_advertiser_ids or "").split(",")]
    return next((item for item in known if item), "")


def _cache_get() -> dict | None:
    with _CACHE_LOCK:
        payload, at = _CACHE["payload"], _CACHE["at"]
    if payload is None or time.time() - at >= CACHE_TTL_SECONDS:
        return None
    result = dict(payload)
    result["cached"] = True
    return result


def _cache_set(payload: dict) -> None:
    with _CACHE_LOCK:
        _CACHE["payload"] = payload
        _CACHE["at"] = time.time()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE["payload"] = None
        _CACHE["at"] = 0.0


def _build(db) -> dict:
    advertiser_id = _contract_advertiser_id(db)
    payload = {
        "status": SourceStatus.OK,
        "reason": "",
        "dataPeriod": settings.report_data_period,
        "advertiserId": advertiser_id,
        "cached": False,
        "fetchedAt": datetime.now().isoformat(timespec="seconds"),
        "topicCount": len(CONTRACT_TOPICS),
        "okCount": 0,
        "failedCount": 0,
        "topics": {},
    }
    token = resolve_access_token(db) if db is not None else (settings.qc_access_token or "")
    if not token:
        payload["status"] = SourceStatus.ERROR
        payload["reason"] = "缺少千川 access_token：请先完成授权，自检暂不可用"
    elif not advertiser_id:
        payload["status"] = SourceStatus.ERROR
        payload["reason"] = "没有可用的 advertiser_id：账户表为空且未配置已知账户"
    if payload["status"] != SourceStatus.OK:
        for topic in CONTRACT_TOPICS:
            payload["topics"][topic] = _error_topic(None, payload["reason"])
        payload["failedCount"] = len(CONTRACT_TOPICS)
        return payload

    source = QianchuanSource(db, access_token=token)
    errors: list[str] = []
    for topic in CONTRACT_TOPICS:
        detail = _normalize_topic(source.fetch_report_config(advertiser_id, topic), topic)
        payload["topics"][topic] = detail
        if detail["status"] != SourceStatus.OK:
            # 带上平台 code：参数错误（40000）不能被读成「账号没有这项能力」
            code_text = f"code={detail['code']} " if detail.get("code") is not None else ""
            errors.append(f"{topic}: {code_text}{detail['reason']}")
    ok_count = sum(
        1 for topic in CONTRACT_TOPICS if payload["topics"][topic]["status"] == SourceStatus.OK
    )
    payload["okCount"] = ok_count
    payload["failedCount"] = len(CONTRACT_TOPICS) - ok_count
    if ok_count == len(CONTRACT_TOPICS):
        _cache_set(payload)
        return payload

    # 部分成功按实际成功数统计（okCount/topicCount），不把整块自检判成 0；
    # 失败项保留 code + message 供定位，且不缓存，下一次打开会重新尝试。
    payload["status"] = "partial" if ok_count else SourceStatus.ERROR
    payload["reason"] = "；".join(errors)
    return payload


def fetch_contract(db, force: bool = False) -> dict:
    """4 个 topic 的契约自检结果。任何失败都以 status=error/partial + reason 返回，不抛异常。"""
    if not force:
        cached = _cache_get()
        if cached is not None:
            return cached
    try:
        return _build(db)
    except Exception as exc:  # noqa: BLE001 自检面板不能把异常抛给前端
        logger.exception("报表契约自检失败")
        return {
            "status": SourceStatus.ERROR,
            "reason": f"契约自检异常：{exc}",
            "dataPeriod": settings.report_data_period,
            "advertiserId": "",
            "cached": False,
            "fetchedAt": datetime.now().isoformat(timespec="seconds"),
            "topicCount": len(CONTRACT_TOPICS),
            "okCount": 0,
            "failedCount": len(CONTRACT_TOPICS),
            "topics": {
                topic: _error_topic(None, str(exc)) for topic in CONTRACT_TOPICS
            },
        }
