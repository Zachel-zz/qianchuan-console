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


def _normalize_topic(result: dict) -> dict:
    """把适配器返回的 SourceStatus 结果归一化成「声明 + 错误原因」。"""
    if result.get("status") != SourceStatus.OK:
        return {
            "status": result.get("status") or SourceStatus.ERROR,
            "reason": result.get("message") or "config/get 调用失败",
            "code": result.get("code"),
            "metrics": [],
            "dimensions": [],
            "max_day": None,
            "max_day_by_hour": None,
            "raw": {},
        }
    raw = result.get("data") or {}
    limit = raw.get("query_limit")
    if not isinstance(limit, dict):
        limit = {}
    return {
        "status": SourceStatus.OK,
        "reason": "",
        "code": 0,
        "metrics": _field_names(raw.get("metrics")),
        "dimensions": _field_names(raw.get("dimensions")),
        "max_day": _int_or_none(limit.get("max_day")),
        "max_day_by_hour": _int_or_none(limit.get("max_day_by_hour")),
        "raw": raw,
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
            payload["topics"][topic] = _normalize_topic(
                {"status": SourceStatus.ERROR, "message": payload["reason"]}
            )
        return payload

    source = QianchuanSource(db, access_token=token)
    errors: list[str] = []
    for topic in CONTRACT_TOPICS:
        detail = _normalize_topic(source.fetch_report_config(advertiser_id, topic))
        payload["topics"][topic] = detail
        if detail["status"] != SourceStatus.OK:
            errors.append(f"{topic}: {detail['reason']}")
    if errors:
        payload["status"] = SourceStatus.ERROR
        payload["reason"] = "；".join(errors)
        return payload

    _cache_set(payload)
    return payload


def fetch_contract(db, force: bool = False) -> dict:
    """4 个 topic 的契约自检结果。任何失败都以 status=error + reason 返回，不抛异常。"""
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
            "topics": {
                topic: _normalize_topic({"status": SourceStatus.ERROR, "message": str(exc)})
                for topic in CONTRACT_TOPICS
            },
        }
