"""场次画像 P0：当日场次 × 商品（product_list）+ 直播间人群（room/user）。

官方口径（2026-12 核对，出处见 docs/implementation.md「场次商品与直播间人群」；
字段名以官方应答原文为准，单位未标注的一律原值落库 + unit=unknown）：

1. GET /open_api/v1.0/qianchuan/today_live/room/product_list/get/
   · 入参 advertiser_id、room_id（必填）、fields[]；**没有 date_time**；
   · 文档请求参数表没有 page/page_size，但同页 SDK 示例有 → 文档自相矛盾，
     这里先不带分页参数请求，读到 page_info.total_page>1 再补 page/page_size 试，
     被拒就把分页失败记进 pull_error，绝不截断后当全量；
   · 金额单位文档只标 float、未写单位 → 原值 + unit=unknown，不做换算；
   · `luban_live_pay_order_gmv`（营销 GMV）与 `live_pay_order_gmv_alias`（累积 GMV）
     是两个口径，分列存储，禁止相加。
2. GET /open_api/v1.0/qianchuan/today_live/room/user/get/
   · dimension 仅 CITY / GENDER / AGE，action_event 仅 ENTER / PAY，
     flow_source 仅 ALL / PC；返回人数（value）；
   · 无日期参数 → 只对当日/在播场次调用；占比由服务层按同维度同事件合计现算。

调用约束（用户口径）：
- 只有当日（北京）场次才拉商品与人群，历史场次直接标 unavailable，不能用 0 补；
- 失败重试一次（material_board_service._get 内部 retries=1 已含一次重试），
  仍失败则降级为 error 并保留平台 code / message / request_id；
- 单账户串行 + 轻量间隔，避免与直播大屏按账户刷新抢同一批平台请求。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from app.core.clock import utcnow
from app.datasource.auth import resolve_access_token
from app.datasource.base import SourceStatus, error_code
from app.db.session import run_write
from app.models.live_analysis import DimLiveRoomSession, FactLiveRoomAudience, FactLiveSessionProduct
from app.services import material_board_service, today_live_service

logger = logging.getLogger(__name__)

PRODUCT_LIST_PATH = "/open_api/v1.0/qianchuan/today_live/room/product_list/get/"
# 今日直播大屏：report/today_live/room/data/get（另一族接口，官方参数无 data_period）
REPORT_DATA_PATH = "/open_api/v1.0/qianchuan/report/today_live/room/data/get/"
_REQUEST_ID_PATTERN = re.compile(r"request_id=([0-9A-Za-z_\-]+)")
USER_PORTRAIT_PATH = "/open_api/v1.0/qianchuan/today_live/room/user/get/"

# 官方应答字段（原样请求，字段名不改造）
PRODUCT_FIELDS = [
    "product_id",
    "product_name",
    "product_img",
    "explain_status",
    "explain_count",
    "stat_cost",
    "pay_order_gmv",
    "pay_order_count",
    "direct_pay_roi",
    "product_price",
    "product_stock",
    "refund_amount",
    "settle_amount_7d",
    "settle_count_7d",
    "settle_rate_7d",
    "settle_roi_7d",
    "settle_cost_7d",
    "click_pay_rate",
    "gpm",
    "bind_time",
]
# 官方字段名 → (列名, 类型)。文档里同时出现驼峰与下划线两套写法，这里都认。
PRODUCT_FIELD_MAP = {
    "productId": ("product_id", "str"),
    "product_id": ("product_id", "str"),
    "title": ("title", "str"),
    "product_name": ("title", "str"),
    "img_url": ("img_url", "str"),
    "product_img": ("img_url", "str"),
    "explain_status": ("explain_status", "str"),
    "live_product_explain_cnt": ("explain_count", "num"),
    "explain_count": ("explain_count", "num"),
    "live_cost_per_product": ("cost", "num"),
    "stat_cost": ("cost", "num"),
    "luban_live_pay_order_gmv": ("gmv", "num"),
    "pay_order_gmv": ("gmv", "num"),
    "live_pay_order_gmv_alias": ("gmv_alias", "num"),
    "luban_live_pay_order_count": ("pay_order_count", "num"),
    "pay_order_count": ("pay_order_count", "num"),
    "live_pay_order_count_alias": ("pay_order_count_alias", "num"),
    "live_pay_order_roi_per_product": ("roi", "num"),
    "direct_pay_roi": ("roi", "num"),
    "live_product_price": ("price", "num"),
    "product_price": ("price", "num"),
    "live_product_Inventory": ("inventory", "num"),
    "product_stock": ("inventory", "num"),
    "live_order_refund_amount": ("refund_amount", "num"),
    "refund_amount": ("refund_amount", "num"),
    "live_order_settle_amount_7d": ("settle_amount_7d", "num"),
    "settle_amount_7d": ("settle_amount_7d", "num"),
    "live_order_settle_count_7d": ("settle_count_7d", "num"),
    "settle_count_7d": ("settle_count_7d", "num"),
    "live_order_settle_rate_7d": ("settle_rate_7d", "num"),
    "settle_rate_7d": ("settle_rate_7d", "num"),
    "ad_live_order_settle_roi_per_product_7d": ("settle_roi_7d", "num"),
    "settle_roi_7d": ("settle_roi_7d", "num"),
    "ad_live_order_settle_cost_per_product_7d": ("settle_cost_7d", "num"),
    "settle_cost_7d": ("settle_cost_7d", "num"),
    "product_click_pay_ucnt_ratio": ("click_pay_rate", "num"),
    "click_pay_rate": ("click_pay_rate", "num"),
    "total_live_pay_order_gpm_ecom": ("gpm", "num"),
    "gpm": ("gpm", "num"),
    "live_product_bind_time": ("bind_time", "str"),
    "bind_time": ("bind_time", "str"),
}

AUDIENCE_DIMENSIONS = ("CITY", "GENDER", "AGE")
AUDIENCE_EVENTS = ("ENTER", "PAY")
AUDIENCE_FLOW_SOURCE = "ALL"
# dimension 参数形状：官方只写 CITY/GENDER/AGE。运行机 2026-12-20 实测：
#   dimension=CITY            → code=40000 dimensions: error unmarshaling parameter "dimension"
#   dimension=["CITY"]        → code=0（接受）
#   dimensions=["CITY"]       → code=40000 dimension: parameter "dimension" is required, but missing
# 因此数组形状放第一位直接命中，标量只作兜底，不再每次都先打一次必然失败的标量请求。
AUDIENCE_DIMENSION_SHAPES = (
    ("dimension_json_array", "dimension", lambda value: json.dumps([value])),
    ("dimension_scalar", "dimension", lambda value: value),
    ("dimensions_json_array", "dimensions", lambda value: json.dumps([value])),
    ("dimensions_scalar", "dimensions", lambda value: value),
    ("dimension_object_array", "dimension", lambda value: json.dumps([{"dimension": value}])),
)
# 同一场次商品/人群快照的最小重拉间隔：详情页按需补齐时用
EXTRAS_TTL_SECONDS = 300
PRODUCT_PAGE_SIZE = 100
PRODUCT_MAX_PAGES = 10
# 单账户内商品→人群交替请求之间的轻微间隔，避免与其它账户同时打满
CALL_GAP_SECONDS = 0.2

_EXTRAS_LOCKS: dict[str, threading.Lock] = {}
_EXTRAS_GUARD = threading.Lock()


def bj_today() -> date:
    return (utcnow() + timedelta(hours=8)).date()


def _lock_for(key: str) -> threading.Lock:
    with _EXTRAS_GUARD:
        lock = _EXTRAS_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _EXTRAS_LOCKS[key] = lock
        return lock


def _num(value) -> float | None:
    if isinstance(value, dict):
        value = value.get("ValueStr") if value.get("ValueStr") not in (None, "") else value.get("Value")
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _text(value) -> str:
    if isinstance(value, dict):
        value = value.get("ValueStr") or value.get("Value") or ""
    return str(value or "").strip()


def _platform_error(message: str) -> dict:
    payload = today_live_service._error_payload(message or "接口未返回错误原文")
    return {
        "status": payload.get("status"),
        "platformCode": payload.get("platformCode"),
        "platformMessage": payload.get("platformMessage") or "",
        "requestId": payload.get("requestId") or "",
        "errors": list(payload.get("errors") or []),
    }


# ---------------------------------------------------------------------------
# 平台读取
# ---------------------------------------------------------------------------


def fetch_room_products(advertiser_id: str, room_id: str, token: str) -> dict:
    """today_live/room/product_list/get：当日场次的商品明细。

    运行机 2026-12-20 实测：`fields` 必填（不带 fields 报
    `code=40000 fields: parameter "fields" is required, but missing`），
    所以这里始终带 fields，不再做「去掉 fields 重试」——那只会多打一次 40000。
    0 行的含义由调用方按场次状态区分（直播中 / 已下播）。
    2026-12-20 20:55 实测 4 场 LIVING 也返回 0 行，因此「仅直播中可采」只是
    保守说明，不能当作直播中一定有数据。
    """
    rows: list[dict] = []
    pagination_error = ""
    fields = list(PRODUCT_FIELDS)
    page = 1
    while page <= PRODUCT_MAX_PAGES:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "fields": json.dumps(fields),
        }
        if page > 1:
            # 文档请求参数表没有分页，只有 SDK 示例有；第 2 页起才带，被拒就记录
            params["page"] = page
            params["page_size"] = PRODUCT_PAGE_SIZE
        body, error = material_board_service._get(
            PRODUCT_LIST_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            message = error or "product_list 调用失败"
            if page > 1:
                # 分页参数被拒：保留第 1 页数据，明确记「可能不完整」
                pagination_error = f"分页请求被拒（page={page}）：{message}"
                break
            payload = _platform_error(message)
            payload.update({"rows": [], "paginationError": ""})
            return payload
        data = body.get("data") or {}
        batch = (
            data.get("product_list")
            or data.get("products")
            or data.get("list")
            or data.get("rows")
            or []
        )
        batch = [item for item in batch if isinstance(item, dict)]
        rows.extend(batch)
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if len(batch) < PRODUCT_PAGE_SIZE or page >= total_page:
            break
        page += 1
    return {
        "status": SourceStatus.OK if rows else SourceStatus.EMPTY,
        "rows": rows,
        "paginationError": pagination_error,
        "platformCode": 0,
        "platformMessage": pagination_error,
        "requestId": "",
    }


def fetch_room_audience(
    advertiser_id: str,
    room_id: str,
    dimension: str,
    action_event: str,
    token: str,
    *,
    shape: str = "",
) -> dict:
    """today_live/room/user/get：单维度单事件的人群分布（人数）。

    平台对 `dimension` 的参数形状敏感：运行机实测传标量 CITY 返回
    `code=40000 dimensions: error unmarshaling parameter "dimension"`。
    这里按 `AUDIENCE_DIMENSION_SHAPES` 逐个试，第一个 code=0 的形状返回给调用方，
    本次同步后续请求优先复用它；所有形状都失败时保留首个错误原文与每次尝试的 code。
    """
    attempts: list[dict] = []
    ordered = list(AUDIENCE_DIMENSION_SHAPES)
    if shape:
        ordered.sort(key=lambda item: item[0] != shape)
    primary_error = ""
    for name, key, encode in ordered:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "action_event": action_event,
            "flow_source": AUDIENCE_FLOW_SOURCE,
            key: encode(dimension),
        }
        body, error = material_board_service._get(
            USER_PORTRAIT_PATH, params, token, retries=1, ttl=0
        )
        if body is None:
            message = error or "room/user 调用失败"
            attempts.append(
                {
                    "shape": name,
                    "param": key,
                    "value": params[key],
                    "code": error_code(message),
                    "message": message,
                    "requestId": _request_id(message),
                }
            )
            if not primary_error:
                primary_error = message
            continue
        data = body.get("data") or {}
        rows = _audience_rows(data, dimension)
        return {
            "status": SourceStatus.OK if rows else SourceStatus.EMPTY,
            "rows": rows,
            "dimension": dimension,
            "actionEvent": action_event,
            "platformCode": 0,
            "platformMessage": "",
            "requestId": "",
            "dimensionShape": name,
            "attempts": attempts,
        }
    payload = _platform_error(primary_error or "room/user 调用失败")
    shapes = "、".join(item["shape"] for item in attempts)
    payload.update(
        {
            "rows": [],
            "dimension": dimension,
            "actionEvent": action_event,
            "dimensionShape": "",
            "attempts": attempts,
        }
    )
    payload["platformMessage"] = (
        f"{payload.get('platformMessage') or ''}（已尝试 dimension 形状：{shapes}）"
    )
    payload["errors"] = [payload["platformMessage"]]
    return payload


def _request_id(text: str) -> str:
    found = _REQUEST_ID_PATTERN.search(str(text or ""))
    return found.group(1) if found else ""


def probe_audience_shapes(
    advertiser_id: str,
    room_id: str,
    token: str,
    dimension: str = "CITY",
    action_event: str = "ENTER",
) -> list[dict]:
    """只读探针：逐个 dimension 形状打 room/user，返回哪一形状被接受及原文。

    不改库、不写状态；供 `探测直播场次.bat` 在运行机确认参数形状。
    """
    attempts: list[dict] = []
    for name, key, encode in AUDIENCE_DIMENSION_SHAPES:
        params = {
            "advertiser_id": advertiser_id,
            "room_id": room_id,
            "action_event": action_event,
            "flow_source": AUDIENCE_FLOW_SOURCE,
            key: encode(dimension),
        }
        body, error = material_board_service._get(
            USER_PORTRAIT_PATH, params, token, retries=0, ttl=0
        )
        if body is None:
            attempts.append(
                {
                    "shape": name,
                    "param": key,
                    "params": params,
                    "value": params[key],
                    "accepted": False,
                    "code": error_code(error),
                    "message": str(error or ""),
                    "requestId": _request_id(error),
                    "rows": 0,
                }
            )
            continue
        data = body.get("data") or {}
        attempts.append(
            {
                "shape": name,
                "param": key,
                "params": params,
                "value": params[key],
                "accepted": True,
                "code": int(body.get("code") or 0),
                "message": str(body.get("message") or ""),
                "requestId": _request_id(str(body.get("request_id") or "")),
                "rows": len(_audience_rows(data, dimension)),
                "dataKeys": sorted(str(key) for key in data.keys())[:10],
            }
        )
    return attempts


def probe_product_list(advertiser_id: str, room_id: str, token: str) -> list[dict]:
    """只读探针：product_list 带 fields / 不带 fields 各打一次，保留 code 与计数。"""
    probe: list[dict] = []
    for label, with_fields in (("with_fields", True), ("without_fields", False)):
        params = {"advertiser_id": advertiser_id, "room_id": room_id}
        if with_fields:
            params["fields"] = json.dumps(PRODUCT_FIELDS)
        body, error = material_board_service._get(
            PRODUCT_LIST_PATH, params, token, retries=0, ttl=0
        )
        if body is None:
            probe.append(
                {
                    "variant": label,
                    "params": params,
                    "accepted": False,
                    "code": error_code(error),
                    "message": str(error or ""),
                    "requestId": _request_id(error),
                    "count": 0,
                    "dataKeys": [],
                    "sample": "",
                }
            )
            continue
        data = body.get("data") or {}
        batch = (
            data.get("product_list")
            or data.get("products")
            or data.get("list")
            or data.get("rows")
            or []
        )
        items = [item for item in batch if isinstance(item, dict)]
        probe.append(
            {
                "variant": label,
                "params": params,
                "accepted": int(body.get("code") or 0) == 0,
                "code": int(body.get("code") or 0),
                "message": str(body.get("message") or ""),
                "requestId": _request_id(str(body.get("request_id") or "")),
                "count": len(items),
                "dataKeys": sorted(str(key) for key in data.keys())[:10],
                "pageInfo": data.get("page_info") or {},
                # 原始首条（截断）用于核对字段名，不落库
                "sample": json.dumps(items[0], ensure_ascii=False)[:500] if items else "",
            }
        )
    return probe


def probe_room_board(
    advertiser_id: str,
    room_id: str,
    token: str,
    start_time: str,
    end_time: str,
) -> list[dict]:
    """只读探针：直播大屏 `report/today_live/room/data/get` 的参数形状。

    运行机 2026-12-20 实测：
    - ROOM_FLOW_PERFORMANCE：`order_by` 传字段名字符串被 40000 拒绝
      （order_by: error unmarshaling parameter "order_by"），且原请求的 metrics
      不是声明里的字段；
    - ROOM_PRODUCT_LIST：维度里传 room_id 被拒（该主题禁止 room_id）。
    这里用 config 声明的维度/指标，并分别试 order_by 省略 / 字符串数组 / 对象数组。
    """
    cases = [
        (
            "flow",
            "ROOM_FLOW_PERFORMANCE",
            ["combined_third_flow_category_expand_ecom_nature"],
            ["total_live_watch_cnt_flow_ecom", "total_live_pay_order_gmv_flow_ecom"],
        ),
        (
            "product",
            "ROOM_PRODUCT_LIST",
            ["product_id"],
            [
                "live_cost_per_product",
                "luban_live_pay_order_gmv",
                "live_pay_order_roi_per_product",
            ],
        ),
    ]
    results: list[dict] = []
    for case_name, topic, dimensions, metrics in cases:
        # order_by 排序字段必须出现在本次 metrics/dimensions 里（平台实测：
        # 传 stat_cost 会报「排序字段(stat_cost)未在指标或维度中传入」），
        # 所以用该主题声明的第一个指标。
        order_field = metrics[0]
        shapes = [
            ("omitted", None),
            ("string_array", json.dumps([order_field])),
            # 2026-12-20 21:10 实测 type=2 + 声明字段报 40000「参数错误」，
            # 没有说明 type 取值/字段限制，补 type=1 与不带 type 两种再判断。
            ("object_type2", json.dumps([{"type": 2, "field": order_field}])),
            ("object_type1", json.dumps([{"type": 1, "field": order_field}])),
            ("object_field_only", json.dumps([{"field": order_field}])),
        ]
        for shape_name, order_by in shapes:
            params = {
                "advertiser_id": advertiser_id,
                "room_id": room_id,
                "data_topic": topic,
                "dimensions": json.dumps(dimensions),
                "metrics": json.dumps(metrics),
                "filters": json.dumps([]),
                "start_time": start_time,
                "end_time": end_time,
                "page": 1,
                "page_size": 10,
            }
            if order_by is not None:
                params["order_by"] = order_by
            body, error = material_board_service._get(
                REPORT_DATA_PATH, params, token, retries=0, ttl=0
            )
            if body is None:
                results.append(
                    {
                        "case": case_name,
                        "dataTopic": topic,
                        "orderByShape": shape_name,
                        "params": params,
                        "accepted": False,
                        "code": error_code(error),
                        "message": str(error or "")[:400],
                        "requestId": _request_id(error),
                        "count": 0,
                        "sample": "",
                    }
                )
                continue
            data = body.get("data") or {}
            rows = data.get("rows") or data.get("list") or []
            rows = [item for item in rows if isinstance(item, dict)]
            results.append(
                {
                    "case": case_name,
                    "dataTopic": topic,
                    "orderByShape": shape_name,
                    "params": params,
                    "accepted": int(body.get("code") or 0) == 0,
                    "code": int(body.get("code") or 0),
                    "message": str(body.get("message") or ""),
                    "requestId": _request_id(str(body.get("request_id") or "")),
                    "count": len(rows),
                    "dataKeys": sorted(str(key) for key in data.keys())[:10],
                    "sample": json.dumps(rows[0], ensure_ascii=False)[:500] if rows else "",
                }
            )
    return results


def _audience_rows(data: dict, dimension: str) -> list[dict]:
    """从应答里取该维度的分布；字段名官方未给样例，按常见三种形态兼容。"""
    key = dimension.lower()
    bucket = (
        data.get(key)
        or data.get(f"{key}_list")
        or data.get(f"{key}_distribution")
        or data.get("list")
        or []
    )
    if isinstance(bucket, dict):
        bucket = [{"label": label, "value": value} for label, value in bucket.items()]
    rows: list[dict] = []
    for item in bucket if isinstance(bucket, list) else []:
        if not isinstance(item, dict):
            continue
        label = (
            _text(item.get("city_name"))
            or _text(item.get("city"))
            or _text(item.get("gender_type"))
            or _text(item.get("gender"))
            or _text(item.get("age_type"))
            or _text(item.get("age"))
            or _text(item.get("name"))
            or _text(item.get("label"))
        )
        count = _num(
            item.get("value")
            if item.get("value") is not None
            else item.get("count", item.get("uv", item.get("num")))
        )
        if not label or count is None:
            continue
        rows.append({"label": label, "value": count, "raw": item})
    return rows


# ---------------------------------------------------------------------------
# 落库
# ---------------------------------------------------------------------------


def _product_values(item: dict) -> dict:
    values: dict = {
        "product_id": "",
        "title": "",
        "img_url": "",
        "explain_status": "",
        "bind_time": "",
    }
    for source, (column, kind) in PRODUCT_FIELD_MAP.items():
        if source not in item:
            continue
        if kind == "str":
            text = _text(item.get(source))
            if text and not values.get(column):
                values[column] = text
        else:
            number = _num(item.get(source))
            if number is not None and values.get(column) is None:
                values[column] = number
    for column in (
        "explain_count",
        "cost",
        "gmv",
        "gmv_alias",
        "pay_order_count",
        "pay_order_count_alias",
        "roi",
        "price",
        "inventory",
        "refund_amount",
        "settle_amount_7d",
        "settle_count_7d",
        "settle_rate_7d",
        "settle_roi_7d",
        "settle_cost_7d",
        "click_pay_rate",
        "gpm",
    ):
        values.setdefault(column, None)
    return values


def _apply_products(db, advertiser_id: str, session: DimLiveRoomSession, rows: list[dict]) -> int:
    existing = {
        row.product_id: row
        for row in db.scalars(
            select(FactLiveSessionProduct).where(
                FactLiveSessionProduct.advertiser_id == advertiser_id,
                FactLiveSessionProduct.room_id == session.room_id,
                FactLiveSessionProduct.stat_date == session.stat_date,
            )
        ).all()
    }
    written = 0
    for item in rows:
        values = _product_values(item)
        product_id = values["product_id"]
        if not product_id:
            continue
        row = existing.get(product_id)
        if row is None:
            row = FactLiveSessionProduct(
                advertiser_id=advertiser_id,
                room_id=session.room_id,
                stat_date=session.stat_date,
                product_id=product_id,
            )
            db.add(row)
            existing[product_id] = row
        for column, value in values.items():
            if column == "product_id":
                continue
            setattr(row, column, value)
        row.unit = "unknown"
        row.raw_json = json.dumps(item, ensure_ascii=False)[:4000]
        row.pull_status = "ok"
        row.pull_error = ""
        row.fetched_at = utcnow()
        written += 1
    return written


def _apply_audience(
    db,
    advertiser_id: str,
    session: DimLiveRoomSession,
    dimension: str,
    action_event: str,
    rows: list[dict],
) -> int:
    scope = (
        FactLiveRoomAudience.advertiser_id == advertiser_id,
        FactLiveRoomAudience.room_id == session.room_id,
        FactLiveRoomAudience.stat_date == session.stat_date,
        FactLiveRoomAudience.dimension == dimension,
        FactLiveRoomAudience.action_event == action_event,
    )
    existing = {row.value_label: row for row in db.scalars(select(FactLiveRoomAudience).where(*scope)).all()}
    written = 0
    for item in rows:
        label = item["label"]
        row = existing.get(label)
        if row is None:
            row = FactLiveRoomAudience(
                advertiser_id=advertiser_id,
                room_id=session.room_id,
                stat_date=session.stat_date,
                dimension=dimension,
                action_event=action_event,
                value_label=label,
            )
            db.add(row)
            existing[label] = row
        row.value_count = float(item["value"])
        row.flow_source = AUDIENCE_FLOW_SOURCE
        row.raw_json = json.dumps(item.get("raw") or {}, ensure_ascii=False)[:2000]
        row.captured_at = utcnow()
        row.pull_status = "ok"
        row.pull_error = ""
        written += 1
    return written


def _session_is_today(session: DimLiveRoomSession) -> bool:
    return session.stat_date == bj_today()


RETAINED_MESSAGE = "已下播，保留最后一次直播中快照"


def _is_ended(session: DimLiveRoomSession) -> bool:
    return str(session.room_status or "").upper() in ("FINISH", "END", "PAUSE")


def _snapshot_rows(db, session: DimLiveRoomSession, kind: str) -> int:
    """该场次已落库的商品/人群行数（用于下播后保留最后一次快照）。"""
    if kind == "products":
        model = FactLiveSessionProduct
        scope = (
            model.advertiser_id == session.advertiser_id,
            model.room_id == session.room_id,
            model.stat_date == session.stat_date,
        )
    else:
        model = FactLiveRoomAudience
        scope = (
            model.advertiser_id == session.advertiser_id,
            model.room_id == session.room_id,
            model.stat_date == session.stat_date,
        )
    return int(db.scalar(select(func.count()).select_from(model).where(*scope)) or 0)


# ---------------------------------------------------------------------------
# 同步入口
# ---------------------------------------------------------------------------


def sync_session_products(db, session: DimLiveRoomSession, token: str = "") -> dict:
    """拉单场商品并落库；历史场次直接 unavailable（接口无 date_time）。

    网络请求先做完，再在一个写事务里 upsert + 落状态，失败也不会写出半截数据。

    下播保留：已结束场次只要库里有商品行，就不再打平台、不改状态为 empty，
    直接返回最后一次直播中快照（调度每 5 分钟抓一次 LIVING 场次）。
    """
    advertiser_id = session.advertiser_id
    if not _session_is_today(session):
        retained = _snapshot_rows(db, session, "products")
        if retained:
            _write(
                db,
                lambda: _mark(session, "products", "ok", "", note=RETAINED_MESSAGE),
            )
            return {
                "status": "ok",
                "rows": retained,
                "message": RETAINED_MESSAGE,
                "retained": True,
            }
        # 历史场次：按用户要求「也试一次并记录是否返回」——只在首次（not_pulled）探测，
        # 之后一律按结论复用，不再每次详情都打平台。
        if session.products_status != "not_pulled":
            _write(db, lambda: _mark(session, "products", "unavailable", LOCAL_ONLY_PRODUCTS))
            return {"status": "unavailable", "rows": 0, "message": LOCAL_ONLY_PRODUCTS}
        token = token or resolve_access_token(db)
        if not token:
            _write(db, lambda: _mark(session, "products", "unavailable", "缺少 access_token"))
            return {"status": "unavailable", "rows": 0, "message": "缺少 access_token"}
        probed = fetch_room_products(advertiser_id, session.room_id, token)
        probed_rows = probed.get("rows") or []
        if probed.get("status") != SourceStatus.OK or not probed_rows:
            message = (
                probed.get("platformMessage")
                or LOCAL_ONLY_PRODUCTS
                + "（已实测一次：本次未返回商品）"
            )
            _write(
                db,
                lambda: _mark(
                    session,
                    "products",
                    "unavailable",
                    message,
                    note="历史场次已实测一次：product_list 未返回商品",
                ),
            )
            return {"status": "unavailable", "rows": 0, "message": message}
        note = "历史场次实测可返回商品（文档无 date_time，实测存在例外，已按实测入库）"
        outcome = {"status": "ok", "rows": 0, "message": note}

        def apply_history() -> None:
            written = _apply_products(db, advertiser_id, session, probed_rows)
            outcome["rows"] = written
            _mark(session, "products", "ok" if written else "unavailable", "", note=note)

        _write(db, apply_history)
        return outcome
    ended = _is_ended(session)
    retained = _snapshot_rows(db, session, "products") if ended else 0
    if retained:
        # 下播后不再请求：product_list 只返回场中/当日数据，重拉只会把状态改成 empty
        _write(db, lambda: _mark(session, "products", "ok", "", note=RETAINED_MESSAGE))
        return {
            "status": "ok",
            "rows": retained,
            "message": RETAINED_MESSAGE,
            "retained": True,
        }
    token = token or resolve_access_token(db)
    if not token:
        _write(db, lambda: _mark(session, "products", "unavailable", "缺少 access_token"))
        return {"status": "unavailable", "rows": 0, "message": "缺少 access_token"}
    fetched = fetch_room_products(advertiser_id, session.room_id, token)
    failed = fetched.get("status") in (SourceStatus.ERROR, SourceStatus.PERMISSION_DENIED)
    rows = [] if failed else (fetched.get("rows") or [])
    empty_message = _empty_products_message(ended)
    message = fetched.get("platformMessage") or (
        "product_list 调用失败" if failed else ""
    )
    if not failed and not rows:
        message = empty_message
    outcome = {
        "status": "error" if failed else ("ok" if rows else "empty"),
        "rows": 0,
        "message": message,
    }

    def apply() -> None:
        if failed:
            _mark(session, "products", "error", message)
            return
        written = _apply_products(db, advertiser_id, session, rows)
        outcome["rows"] = written
        outcome["status"] = "ok" if written else "empty"
        _mark(
            session,
            "products",
            outcome["status"],
            fetched.get("paginationError") or ("" if written else empty_message),
        )

    if not _write(db, apply):
        outcome.update({"status": "error", "rows": 0, "message": "写库失败"})
    return outcome


def _empty_products_message(ended: bool) -> str:
    """商品 0 行的说明：区分「本场已结束」与「直播中确实 0 个商品」。

    `product_list` 属于 today_live 族、没有 date_time，运行机 2026-12-20 实测
    已下播场次（18:42 结束，19:02 查询）返回 0 行；20:55 复测的 4 场 LIVING
    同样返回 0 行，所以「仅直播中可采」只是保守提示，不保证直播中有数据。
    """
    if ended:
        return (
            "平台返回 0 行；该场已结束，商品明细可能仅直播中可采"
            "（product_list 无 date_time，历史不可回补），不计为 0 条商品记录"
        )
    return "平台返回 0 个商品（直播中）"


def _empty_audience_message(ended: bool) -> str:
    """人群 0 行的说明：不显示成 0 人，明确可能是「仅直播中可采」。"""
    if ended:
        return (
            "平台返回 0 行；该场已结束，人群明细可能仅直播中可采"
            "（room/user 无日期参数），不计为 0 人"
        )
    return "平台返回 0 行（直播中），暂无可展示的人群分布，不计为 0 人"


def sync_session_audience(db, session: DimLiveRoomSession, token: str = "") -> dict:
    """拉单场人群（CITY/GENDER/AGE × ENTER/PAY），覆盖成最新快照。

    运行机 2026-12-20 实测：`dimension=["CITY"]` 被接受（标量被 40000 拒绝），
    但已下播场次返回 0 行。已结束场次只要库里有快照就保留最后一次，不再重拉。
    """
    advertiser_id = session.advertiser_id
    if not _session_is_today(session):
        retained = _snapshot_rows(db, session, "audience")
        if retained:
            _write(db, lambda: _mark(session, "audience", "ok", "", note=RETAINED_MESSAGE))
            return {
                "status": "ok",
                "rows": retained,
                "message": RETAINED_MESSAGE,
                "retained": True,
            }
        _write(db, lambda: _mark(session, "audience", "unavailable", LOCAL_ONLY_AUDIENCE))
        return {"status": "unavailable", "rows": 0, "message": LOCAL_ONLY_AUDIENCE}
    ended = _is_ended(session)
    retained = _snapshot_rows(db, session, "audience") if ended else 0
    if retained:
        _write(db, lambda: _mark(session, "audience", "ok", "", note=RETAINED_MESSAGE))
        return {
            "status": "ok",
            "rows": retained,
            "message": RETAINED_MESSAGE,
            "retained": True,
        }
    token = token or resolve_access_token(db)
    if not token:
        _write(db, lambda: _mark(session, "audience", "unavailable", "缺少 access_token"))
        return {"status": "unavailable", "rows": 0, "message": "缺少 access_token"}
    results: list[tuple[str, str, list[dict]]] = []
    errors: list[str] = []
    accepted_shape = ""
    for dimension in AUDIENCE_DIMENSIONS:
        for action_event in AUDIENCE_EVENTS:
            fetched = fetch_room_audience(
                advertiser_id,
                session.room_id,
                dimension,
                action_event,
                token,
                shape=accepted_shape,
            )
            if fetched.get("status") in (SourceStatus.ERROR, SourceStatus.PERMISSION_DENIED):
                message = fetched.get("platformMessage") or "room/user 调用失败"
                errors.append(f"{dimension}/{action_event}: {message}")
                continue
            if fetched.get("dimensionShape"):
                accepted_shape = fetched["dimensionShape"]
            results.append((dimension, action_event, fetched.get("rows") or []))
            time.sleep(CALL_GAP_SECONDS)
    outcome = {
        "status": "error" if errors and not results else "ok",
        "rows": 0,
        "message": "；".join(errors)[:400],
        # 被平台接受的 dimension 参数形状（运行机核对/探针用）
        "dimensionShape": accepted_shape,
    }
    if accepted_shape and accepted_shape != "dimension_scalar":
        # 标量形状被平台拒绝时用日志留痕，便于运行机确认实际生效的形状
        logger.info(
            "room/user 使用非标量 dimension 形状 room_id=%s shape=%s",
            session.room_id,
            accepted_shape,
        )

    def apply() -> None:
        written = 0
        for dimension, action_event, rows in results:
            written += _apply_audience(db, advertiser_id, session, dimension, action_event, rows)
        outcome["rows"] = written
        if written == 0:
            outcome["status"] = "error" if errors else "empty"
            if not errors:
                outcome["message"] = _empty_audience_message(ended)
            _mark(
                session,
                "audience",
                outcome["status"],
                outcome["message"] or _empty_audience_message(ended),
            )
        else:
            outcome["status"] = "ok"
            _mark(session, "audience", "ok", outcome["message"])

    if not _write(db, apply):
        outcome.update({"status": "error", "rows": 0, "message": "写库失败"})
    return outcome


def _write(db, apply) -> bool:
    """场次画像写入统一走 run_write：SQLite 锁冲突回滚重试，失败只记日志。"""
    return run_write(db, apply, label="场次画像")


def _mark(
    session: DimLiveRoomSession, kind: str, status: str, message: str, note: str = ""
) -> None:
    if kind == "products":
        session.products_status = status
        session.products_error = str(message or "")[:400]
        session.products_note = str(note or "")[:400]
        session.products_fetched_at = utcnow()
    else:
        session.audience_status = status
        session.audience_error = str(message or "")[:400]
        session.audience_fetched_at = utcnow()


LOCAL_ONLY_PRODUCTS = (
    "历史场次商品维度不可得：product_list 无 date_time，只能查当日场次"
)
LOCAL_ONLY_AUDIENCE = (
    "历史场次人群不可得：room/user 无日期参数，只返回当日快照"
)


def sync_extras_for_sessions(
    db, sessions: list[DimLiveRoomSession], token: str = "", *, force: bool = False
) -> dict:
    """批量补齐当日场次的商品与人群（串行 + 轻量间隔，单账户内不并发）。"""
    token = token or resolve_access_token(db)
    done = 0
    skipped = 0
    for index, session in enumerate(sessions):
        if not _session_is_today(session):
            skipped += 1
            continue
        if not force and _fresh(session):
            skipped += 1
            continue
        if index:
            time.sleep(CALL_GAP_SECONDS)
        products = sync_session_products(db, session, token)
        audience = sync_session_audience(db, session, token)
        logger.info(
            "场次画像同步 advertiser_id=%s room_id=%s products=%s(%s) audience=%s(%s)",
            session.advertiser_id,
            session.room_id,
            products.get("status"),
            products.get("rows"),
            audience.get("status"),
            audience.get("rows"),
        )
        done += 1
    return {"done": done, "skipped": skipped}


def capture_living_extras(db, token: str = "") -> dict:
    """调度用：只抓当前直播中场次的商品/人群快照（每 5 分钟一次）。

    平台的 product_list / room/user 只对当天、尤其直播中的场次有数据；
    历史场次无法回补，所以必须在直播期间周期抓取，下播后保留最后一次快照。
    """
    token = token or resolve_access_token(db)
    if not token:
        return {"done": 0, "skipped": 0, "message": "缺少 access_token"}
    sessions = list(
        db.scalars(
            select(DimLiveRoomSession).where(
                DimLiveRoomSession.stat_date == bj_today(),
                DimLiveRoomSession.room_status.in_(["LIVING", "living"]),
            )
        ).all()
    )
    done = 0
    for index, session in enumerate(sessions):
        if index:
            time.sleep(CALL_GAP_SECONDS)
        try:
            sync_session_products(db, session, token)
            sync_session_audience(db, session, token)
            done += 1
        except Exception:  # noqa: BLE001 - 单场失败不能阻断其它场次快照
            logger.exception(
                "直播中快照失败 advertiser_id=%s room_id=%s",
                session.advertiser_id,
                session.room_id,
            )
    return {"done": done, "skipped": 0, "sessions": len(sessions)}


def _fresh(session: DimLiveRoomSession) -> bool:
    """两个来源都在 TTL 内且不是 error 才算新鲜，避免一次失败被永久跳过。"""
    now = utcnow()
    for status, fetched_at in (
        (session.products_status, session.products_fetched_at),
        (session.audience_status, session.audience_fetched_at),
    ):
        if fetched_at is None or status in ("not_pulled", "error"):
            return False
        if (now - fetched_at).total_seconds() > EXTRAS_TTL_SECONDS:
            return False
    return True


def ensure_session_extras(db, session: DimLiveRoomSession, token: str = "") -> None:
    """详情页按需补齐：同一场次 single-flight + TTL，历史场次直接标 unavailable。"""
    key = f"{session.advertiser_id}|{session.room_id}|{session.stat_date}"
    lock = _lock_for(key)
    if not lock.acquire(blocking=False):
        return
    try:
        if not force_recheck_needed(session):
            return
        token = token or resolve_access_token(db)
        if not token:
            return
        sync_session_products(db, session, token)
        sync_session_audience(db, session, token)
    finally:
        lock.release()


def force_recheck_needed(session: DimLiveRoomSession) -> bool:
    return not _fresh(session)


# ---------------------------------------------------------------------------
# 读取（DTO）
# ---------------------------------------------------------------------------


def products_payload(db, session: DimLiveRoomSession) -> dict:
    """场次商品 DTO：历史场次 available=false，绝不用空列表冒充 0 个商品。"""
    rows = list(
        db.scalars(
            select(FactLiveSessionProduct)
            .where(
                FactLiveSessionProduct.advertiser_id == session.advertiser_id,
                FactLiveSessionProduct.room_id == session.room_id,
                FactLiveSessionProduct.stat_date == session.stat_date,
            )
            .order_by(FactLiveSessionProduct.cost.desc(), FactLiveSessionProduct.id.asc())
        ).all()
    )
    status = session.products_status or ("ok" if rows else "not_pulled")
    available = status == "ok" and bool(rows)
    message = session.products_error or session.products_note or ""
    # 平台原文里的 code / request_id 单独透出，前端红条要能显示具体原因（不吞）
    request_match = _REQUEST_ID_PATTERN.search(message)
    return {
        "available": available,
        "unavailable": not available,
        "status": status,
        "message": message,
        "platformCode": error_code(message),
        "requestId": request_match.group(1) if request_match else "",
        "note": session.products_note or "",
        "fetchedAt": _iso(session.products_fetched_at),
        "unit": "unknown",
        "count": len(rows),
        "items": [
            {
                "productId": row.product_id,
                "title": row.title,
                "imgUrl": row.img_url,
                "explainStatus": row.explain_status,
                "explainCount": row.explain_count,
                "cost": row.cost,
                "gmv": row.gmv,
                "gmvAlias": row.gmv_alias,
                "payOrderCount": row.pay_order_count,
                "payOrderCountAlias": row.pay_order_count_alias,
                "roi": row.roi,
                "price": row.price,
                "inventory": row.inventory,
                "refundAmount": row.refund_amount,
                "settleAmount7d": row.settle_amount_7d,
                "settleCount7d": row.settle_count_7d,
                "settleRate7d": row.settle_rate_7d,
                "settleRoi7d": row.settle_roi_7d,
                "settleCost7d": row.settle_cost_7d,
                "clickPayRate": row.click_pay_rate,
                "gpm": row.gpm,
                "bindTime": row.bind_time,
                "unavailable": False,
            }
            for row in rows
        ],
    }


def audience_payload(db, session: DimLiveRoomSession) -> dict:
    """人群 DTO：city/gender/age 各带 ENTER/PAY 人数与占比（占比按同维度同事件现算）。"""
    rows = list(
        db.scalars(
            select(FactLiveRoomAudience).where(
                FactLiveRoomAudience.advertiser_id == session.advertiser_id,
                FactLiveRoomAudience.room_id == session.room_id,
                FactLiveRoomAudience.stat_date == session.stat_date,
            )
        ).all()
    )
    status = session.audience_status or ("ok" if rows else "not_pulled")
    available = status == "ok" and bool(rows)
    totals: dict[tuple[str, str], float] = {}
    for row in rows:
        key = (row.dimension, row.action_event)
        totals[key] = totals.get(key, 0.0) + float(row.value_count or 0)
    buckets: dict[str, list[dict]] = {"city": [], "gender": [], "age": []}
    for row in sorted(rows, key=lambda item: (item.dimension, item.action_event, -float(item.value_count or 0))):
        dimension = row.dimension.lower()
        bucket = buckets.get(dimension)
        if bucket is None:
            continue
        total = totals.get((row.dimension, row.action_event)) or 0.0
        entry = next(
            (item for item in bucket if item["label"] == row.value_label), None
        )
        if entry is None:
            entry = {"label": row.value_label, "enter": None, "pay": None, "enterShare": None, "payShare": None}
            bucket.append(entry)
        if row.action_event == "PAY":
            entry["pay"] = float(row.value_count or 0)
            entry["payShare"] = round(float(row.value_count or 0) / total, 4) if total else None
        else:
            entry["enter"] = float(row.value_count or 0)
            entry["enterShare"] = round(float(row.value_count or 0) / total, 4) if total else None
    return {
        "available": available,
        "unavailable": not available,
        "status": status,
        "message": session.audience_error or "",
        "capturedAt": _iso(session.audience_fetched_at),
        "flowSource": AUDIENCE_FLOW_SOURCE,
        "dimensions": list(AUDIENCE_DIMENSIONS),
        "totals": {
            f"{dimension.lower()}": {
                "enter": totals.get((dimension, "ENTER"), 0.0) or None,
                "pay": totals.get((dimension, "PAY"), 0.0) or None,
            }
            for dimension in AUDIENCE_DIMENSIONS
        },
        "city": buckets["city"],
        "gender": buckets["gender"],
        "age": buckets["age"],
    }


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def session_extras_status(db, sessions: list[DimLiveRoomSession]) -> dict[str, dict]:
    """列表用：批量取每场商品数与人群可用性（一次查询，不额外打接口）。"""
    if not sessions:
        return {}
    keys = {(item.advertiser_id, item.room_id, item.stat_date) for item in sessions}
    counts: dict[tuple[str, str, date], int] = {}
    for advertiser_id, room_id, stat_date, total in db.execute(
        select(
            FactLiveSessionProduct.advertiser_id,
            FactLiveSessionProduct.room_id,
            FactLiveSessionProduct.stat_date,
            func.count(),
        )
        .where(
            FactLiveSessionProduct.advertiser_id.in_({key[0] for key in keys}),
            FactLiveSessionProduct.room_id.in_({key[1] for key in keys}),
        )
        .group_by(
            FactLiveSessionProduct.advertiser_id,
            FactLiveSessionProduct.room_id,
            FactLiveSessionProduct.stat_date,
        )
    ).all():
        counts[(advertiser_id, room_id, stat_date)] = int(total or 0)
    result: dict[str, dict] = {}
    for session in sessions:
        key = (session.advertiser_id, session.room_id, session.stat_date)
        status = session.products_status or "not_pulled"
        result[f"{session.advertiser_id}|{session.room_id}|{session.stat_date}"] = {
            "productCount": counts.get(key, 0),
            "productsStatus": status,
            "productsAvailable": status == "ok" and counts.get(key, 0) > 0,
            "audienceAvailable": (session.audience_status or "") == "ok",
            "audienceStatus": session.audience_status or "not_pulled",
        }
    return result


__all__ = [
    "PRODUCT_LIST_PATH",
    "USER_PORTRAIT_PATH",
    "PRODUCT_FIELDS",
    "AUDIENCE_DIMENSIONS",
    "AUDIENCE_EVENTS",
    "fetch_room_products",
    "fetch_room_audience",
    "sync_session_products",
    "sync_session_audience",
    "sync_extras_for_sessions",
    "ensure_session_extras",
    "products_payload",
    "audience_payload",
    "session_extras_status",
    "LOCAL_ONLY_PRODUCTS",
    "LOCAL_ONLY_AUDIENCE",
]
