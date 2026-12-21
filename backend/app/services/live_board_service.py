"""多直播间大屏：一次返回当前所有在播账户（抖音号）的大屏数据。

口径与 /dashboard/materials 完全一致（同一套 material_board_service 聚合）：
- 消耗 = stat_cost_for_overall_roi2
- 净成交 = total_order_settle_amount_for_roi2_1h（只有「1 小时净成交」口径）
- 净成交 ROI = 净成交 / 消耗
- 退款率自算 = 1h 退款额 / 整体成交金额（官方素材维度退款率字段恒为 0）
- 本场 = 计划状态首次转 DELIVERY_OK 的观测时间 → 现在（精度 ±1 分钟）；
  状态历史不足时回落到小时桶推定，并在 liveStartBasis / liveStartNote 里标明。

缺数据一律返回 null + missing[字段] 原因，绝不用 0 冒充。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from app.core.clock import utcnow
from app.core import singleflight
from app.core.config import settings
from app.datasource import limiter
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.datasource.qianchuan import CONTROL_TASK_PATH
from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.models.ops import ControlTaskMaterialSnapshot
from app.services import (
    live_board_snapshot_service,
    live_snapshot_service,
    live_status_service,
    material_board_service,
    material_pool_service,
    screen_material_service,
    today_live_service,
)

logger = logging.getLogger(__name__)

WINDOW_MINUTES = 5
DEFAULT_MATERIAL_LIMIT = 20
MAX_MATERIAL_LIMIT = 50
ROI_MIN_COST = 1.0  # 按 ROI 排序时，消耗不足 1 元的素材排到末尾并标注
# 直播大屏只认直播侧来源：直播视频素材 + 直播间画面；商品素材（OVERALL_ROI_PRODUCT_MATERIAL）
# 属于商品全域，混进直播口径会重复计算且来源不可靠。
LIVE_MATERIAL_SOURCES = {"live_video", "live_screen"}
# 大屏收录的投放状态：预算耗尽的账户不隐藏卡片，保留并标注「日预算已耗尽」，
# 否则运营看不到「还在播、但已经跑不出量」的店。
BUDGET_EXHAUSTED = "ADVERTISER_OFFLINE_BUDGET"
BOARD_STATUSES = ("DELIVERY_OK", BUDGET_EXHAUSTED)
BUDGET_EXHAUSTED_LABEL = "日预算已耗尽"
MAX_BOARD_ACCOUNTS = 5
TASK_CACHE_TTL_SECONDS = 300
# 任务列表失败负缓存：一次 40100 只压 30 秒，随后重试；不能沿用 5 分钟成功 TTL，
# 否则大屏会「限流已恢复但任务数还挂着 40100」。
TASK_CACHE_FAILURE_TTL_SECONDS = 30
# 本场汇总 TTL 必须 ≥ 大屏轮询间隔（60s），否则每轮轮询都必然过期去打 data/get。
# 90s 让「隔轮刷新」：60s 轮询时命中缓存，第二轮再回源。
SESSION_TOTALS_TTL_SECONDS = 90
# 失败负缓存：账户暂无数据（接口正常但当天无汇总行）90 秒内不再打上游；
# 接口报错/超时 30 秒后重试（原 180s 会把一次 40100 放大成 3 分钟「汇总不可用」）。
SESSION_TOTALS_EMPTY_TTL_SECONDS = 90
SESSION_TOTALS_ERROR_TTL_SECONDS = 30
# 整份大屏响应短缓存：多标签页 / 多人同时看盘时同一参数只算一次
BOARD_CACHE_TTL_SECONDS = 45
# 在播账户取数并发：前端 30 秒轮询一次大屏，一轮里同时打 5 个账户会把素材/任务/汇总
# 接口堆在同一秒（平台会回 40000「下游依赖服务相关错误」）。限制 2 并发 + 每路错峰，
# 让一轮请求在时间上摊开，而不是所有在播账户一起刷新。
BOARD_ACCOUNT_WORKERS = 2
BOARD_ACCOUNT_STAGGER_SECONDS = 0.25
# 前端建议轮询间隔与手动刷新最短间隔：refresh=true 在 10 秒内重复点只回缓存，不再叠刷
BOARD_REFRESH_INTERVAL_SECONDS = 30
BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS = 10
# 单账户卡片：按账户独立 45 秒缓存，谁先抓完谁先显示（不再等整屏一起返回）
ROOM_CARD_CACHE_TTL_SECONDS = 45
# 全局账户构建并发上限：整屏构建与单卡构建共用，防止前端异常刷屏把平台打满
BOARD_GLOBAL_CONCURRENCY = 4
ACCOUNT_WORK_WAIT_SECONDS = 3.0
BOARD_ACCOUNT_WORK_WAIT_SECONDS = 10.0
NEW_MATERIAL_NOTE = (
    "当天新增素材 = 各账户今天新入池素材数之和（按素材 ID 去重），分「已加入投放」与「未加入投放」两档。"
    "入池时间（pool_joined_at）是写入一次后固定的值：老素材取素材报表创建时间"
    "（material_create_time_v2 / 素材库 create_time），部署后首次观测到加入投放的新素材取当时的观测时间，"
    "两者都不依赖反复回写。历史行绝不用部署后的时间重新标记，平台与本地都拿不到时间的素材记为"
    "「入池时间未知」，不计入当天新增并单独提示。未加入投放档反映的是「抓到了但还没加入全域投放」的素材——"
    "它们全域也会自动测并消耗，但不可调控（不能追投）。"
)
MATERIAL_COUNT_NOTE = (
    "「共 N 条」= 本场（开播所在整点→现在）在直播视频素材与直播间画面两个 data_topic 的"
    "小时桶里出现过的素材去重行数：同一 material_id 跨小时桶合并为 1 行；含 1 行"
    "「直播间画面」；material_id 为「-」的未知素材单独占 1 行；不含商品素材。"
    "只统计有过消耗（报表里出现过）的素材行——已抓取但本场零消耗的素材不会出现在这里，"
    "它们只在「新增素材数」里体现。"
)
READ_FAILURE_NOTE = (
    "读取失败数只统计接口报错 / 超时导致读不到数据的账户：完全失败（大屏无该直播间）"
    "与部分失败（直播间数据可用但素材接口报错）各算 1 个；接口正常返回但没有素材、"
    "没有消耗不计入；单次最多 5 个直播间造成的截断也不计入。"
)

CONTROL_TASK_DETAIL_TTL_SECONDS = 300
# 手动刷新最小回源间隔：20 秒内重复点「刷新」直接复用快照，避免连点打爆接口
CONTROL_TASK_FORCE_MIN_INTERVAL_SECONDS = 20
# 在投调控任务是「点开就看」的交互页：给上游等待设硬预算，超过就先出上次结果，
# 不允许为了等 40100 的 45 秒接口暂停把前端 30 秒超时打满。
CONTROL_TASK_PANEL_WAIT_BUDGET_SECONDS = 15
# 冷却中最多展示多久之前的缓存；超过则宁可明确报「接口冷却中」，不展示过旧状态。
CONTROL_TASK_STALE_MAX_AGE_SECONDS = 900
CONTROL_TASK_METRIC_MAP = {
    "cost": "stat_cost_for_roi2_assist",
    "payOrderCount": "total_pay_order_count_for_roi2_assist",
    "gmv": "total_pay_order_gmv_include_coupon_for_roi2_assist",
    "settleAmount": "total_order_settle_amount_for_roi2_1h_assist",
    "settleOrderCount": "total_order_settle_count_for_roi2_1h_assist",
    "roi": "total_prepay_and_pay_settle_roi2_1h_assist",
    "refundAmount": "total_refund_order_gmv_for_roi2_1h_all_assist",
}

_TASK_CACHE: dict[str, dict] = {}
_TASK_DETAIL_CACHE: dict[str, dict] = {}
_SESSION_TOTALS_CACHE: dict[str, dict] = {}
# 整份大屏响应短缓存（45s）：多标签页/多人同参数看盘只算一次
_BOARD_CACHE: dict[str, dict] = {}
# 后台构建线程池与同 key 在途任务：慢请求不重复打接口，超时直接回退快照
_BOARD_BUILD_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="live-board-build")
_BOARD_INFLIGHT: dict[str, object] = {}
_BOARD_INFLIGHT_LOCK = threading.Lock()
# 单账户卡片：缓存 + 同账户同参数在途任务（single-flight），不同账户互不阻塞
_ROOM_CARD_CACHE: dict[str, dict] = {}
_ROOM_CARD_INFLIGHT: dict[str, object] = {}
_ROOM_CARD_LOCK = threading.Lock()
_ROOM_CARD_POOL = ThreadPoolExecutor(
    max_workers=BOARD_GLOBAL_CONCURRENCY, thread_name_prefix="live-room-card"
)
_ACCOUNT_WORK_SEMAPHORE = threading.BoundedSemaphore(BOARD_GLOBAL_CONCURRENCY)


class BoardBusyError(RuntimeError):
    """后端同时构建的账户数达到全局上限（前端刷得太猛时返回 429）。"""


# 分段耗时：单个直播间超过该秒数就按 WARNING 打日志，方便定位卡在哪一步
BOARD_SLOW_ROOM_SECONDS = 8.0
# 计划级直播画面素材 ID 缓存：control_task/list 里的 room_info.material_id 不是
# 任务实际使用的 LIVE_ROOM 素材 ID（实测两者不同），必须按计划查 /ad/material/get。
_ROOM_MATERIAL_CACHE: dict[str, dict] = {}
ROOM_MATERIAL_TTL_SECONDS = 600
ROOM_MATERIAL_RETRY_SECONDS = 30


def plan_screen_material_id(
    db, advertiser_id: str, ad_id: str, source=None, max_wait: float | None = None
) -> str:
    """取计划绑定的直播画面素材 ID（material_type=LIVE_ROOM，唯一）。

    调控任务素材列表里存的就是这个 ID；room_info.material_id 是另一个标识，
    两者不相等，不能用来判定画面追投。查失败时短缓存 30 秒后重试。
    """
    if not ad_id:
        return ""
    key = f"{advertiser_id}:{ad_id}"
    now = time.time()
    cached = _ROOM_MATERIAL_CACHE.get(key)
    if cached and now - cached["at"] < cached["ttl"]:
        return cached["value"]
    source = source or get_metrics_source(db)
    value = ""
    if hasattr(source, "fetch_room_material"):
        result = source.fetch_room_material(advertiser_id, ad_id, max_wait=max_wait)
        if result.get("status") == SourceStatus.OK:
            value = str((result.get("data") or {}).get("roomMaterialId") or "")
    # 人工核对映射优先：接口取空或取错字段时仍能判定正确，差异写日志便于排查。
    value = screen_material_service.apply_mapping(advertiser_id, value)
    _ROOM_MATERIAL_CACHE[key] = {
        "at": now,
        "ttl": ROOM_MATERIAL_TTL_SECONDS if value else ROOM_MATERIAL_RETRY_SECONDS,
        "value": value,
    }
    return value


def invalidate_task_cache(advertiser_id: str) -> None:
    """编辑调控任务后立即失效缓存，避免大屏继续展示旧预算/状态。"""
    _TASK_DETAIL_CACHE.pop(advertiser_id, None)
    for key in [item for item in _TASK_CACHE if item.startswith(f"{advertiser_id}:")]:
        _TASK_CACHE.pop(key, None)
    # 整份大屏响应缓存一并清掉：写操作后下一轮轮询必须重新算，不能拿 45 秒前的旧卡片
    _BOARD_CACHE.clear()


def cached_task_items(
    cache_key: str, max_age: float = TASK_CACHE_TTL_SECONDS
) -> dict | None:
    """编辑面板读路径：取任务明细快照。

    默认只取 300 秒内的新数据；显式放宽 max_age 时可用于冷却降级（stale=True），
    调用方必须把数据时间和降级原因透传给前端。
    """
    entry = _TASK_CACHE.get(cache_key)
    if not entry or "items" not in entry:
        return None
    now = time.time()
    age = int(now - entry["at"])
    if age >= max_age:
        return None
    return {
        "items": [dict(item) for item in entry["items"]],
        "generatedAt": entry["generatedAt"],
        "cacheAgeSeconds": age,
        "stale": age >= TASK_CACHE_TTL_SECONDS,
    }


def task_items_cache_key(
    advertiser_id: str, ad_id: str, include_inactive: bool = True, only_disabled: bool = False
) -> str:
    """编辑面板任务快照的缓存 key（key 定义放这里，面板与编辑共用一份）。"""
    return f"{advertiser_id}:{ad_id}:tasks:{int(include_inactive)}:{int(only_disabled)}"


def cache_task_items(cache_key: str, items: list[dict], generated_at: str) -> None:
    """保存任务明细快照（只存平台原始字段，画面素材 ID 由调用方按需注入）。"""
    _TASK_CACHE[cache_key] = {
        "at": time.time(),
        "items": [dict(item) for item in items],
        "generatedAt": generated_at,
    }


def _panel_cooldown_remaining() -> float:
    """在投调控任务必用的 control_task/list 还剩多少秒 40100 冷却。

    计划列表有 60 秒复用缓存，不参与预判：真的取不到时会在预算内快速失败，
    不会把请求线程卡到冷却结束。
    """
    return limiter.interface_cooldown_remaining(CONTROL_TASK_PATH)


def _stale_task_detail(advertiser_id: str, reason: str) -> dict | None:
    """冷却兜底：返回上次成功结果，并带上缓存年龄与 stale 标记。

    页面据此显示「数据更新于 xx:xx」，不会把旧状态当成刚刚回源的新数据。
    """
    cached = _TASK_DETAIL_CACHE.get(advertiser_id)
    if not cached or not (cached.get("value") or {}).get("available"):
        return None
    age = int(time.time() - cached["at"])
    if age > CONTROL_TASK_STALE_MAX_AGE_SECONDS:
        return None
    value = dict(cached["value"])
    value["cacheHit"] = True
    value["cacheAgeSeconds"] = age
    value["stale"] = True
    value["staleReason"] = reason
    return value


_COOLDOWN_ERROR_HINTS = ("冷却", "等待预算", "40100", "限流", "频率超限")


def _is_cooldown_error(message: str) -> bool:
    return any(hint in str(message or "") for hint in _COOLDOWN_ERROR_HINTS)

# 人工核对的开播时间（千川大屏精确到秒，我们的状态探测只有 ±1 分钟）。
# 只用于展示校正，不参与本场数据窗口计算（窗口仍按整点对齐）。
CALIBRATION_PATH = Path(__file__).resolve().parents[2] / "data" / "live_start_calibration.json"
_CALIBRATION_CACHE: dict = {"mtime": None, "data": {}}
# 人工校对值只用于把 ±1 分钟修正到秒级；与状态观测差超过 10 分钟说明填错了
# （实测 1721805372122123 把上一场的下播时间填成了开播时间，差 5.9 小时），
# 这种值一律丢弃，避免同一排卡片里一家精确到秒、其它家整点，反而误导。
CALIBRATION_MAX_DELTA_SECONDS = 600


def _confirmed_start(advertiser_id: str, date_key: str) -> dict | None:
    if not date_key:
        return None
    try:
        mtime = CALIBRATION_PATH.stat().st_mtime
    except OSError:
        return None
    if _CALIBRATION_CACHE["mtime"] != mtime:
        try:
            _CALIBRATION_CACHE["data"] = json.loads(CALIBRATION_PATH.read_text("utf-8"))
        except (OSError, ValueError):
            _CALIBRATION_CACHE["data"] = {}
        _CALIBRATION_CACHE["mtime"] = mtime
    item = ((_CALIBRATION_CACHE["data"] or {}).get(advertiser_id) or {}).get(date_key)
    if not item or not item.get("at"):
        return None
    return item


def _beijing_text(utc_iso: str | None) -> str | None:
    """UTC ISO → 北京时间文本（UTC+8），供大屏直接展示。"""
    if not utc_iso:
        return None
    try:
        return (datetime.fromisoformat(utc_iso) + timedelta(hours=8)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except ValueError:
        return None


def _local_to_utc_iso(local_text: str | None) -> str | None:
    """北京时间文本 → 库内统一的无时区 UTC ISO（推定的开播时间也要能机器读取）。"""
    if not local_text:
        return None
    try:
        return (datetime.strptime(local_text, "%Y-%m-%d %H:%M:%S") - timedelta(hours=8)).isoformat(
            timespec="seconds"
        )
    except ValueError:
        return None


def _control_tasks(db, advertiser_id: str, plan_id: str) -> dict:
    """复用 datasource 的 fetch_control_tasks（与 /batch/control-tasks 同一份取数）。

    缓存 5 分钟：参数 2 scene × 仅调控中 ≈ 2 次请求/账户/轮（不再按创建时间回查）。
    """
    if str(settings.data_source).lower() != "qianchuan":
        return {
            "available": False,
            "reason": "当前为 mock 数据源，没有真实调控任务",
            "items": [],
            "activeCount": None,
            "activeMaterialIds": [],
            "partial": False,
            "messages": [],
        }
    if not plan_id:
        return {
            "available": False,
            "reason": "账户没有在投计划 ID，无法查调控任务",
            "items": [],
            "activeCount": None,
            "activeMaterialIds": [],
            "partial": False,
            "messages": [],
        }
    cache_key = f"{advertiser_id}:{plan_id}"
    now = time.time()
    cached = _TASK_CACHE.get(cache_key)
    if cached:
        ttl = float(cached.get("ttl") or TASK_CACHE_TTL_SECONDS)
        if now - cached["at"] < ttl:
            return cached["value"]
        # 成功快照过期后仍留作 stale 兜底（最多 30 分钟），供失败时回退展示
        if now - cached["at"] > TASK_CACHE_TTL_SECONDS * 6:
            _TASK_CACHE.pop(cache_key, None)

    source = get_metrics_source(db)
    if not hasattr(source, "fetch_control_tasks"):
        return {
            "available": False,
            "reason": "当前数据源不支持调控任务",
            "items": [],
            "activeCount": None,
            "activeMaterialIds": [],
            "partial": False,
            "messages": [],
        }
    result = source.fetch_control_tasks(advertiser_id, plan_id, "LIVE_PROM_GOODS")
    data = result.get("data") or {}
    if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
        reason = result.get("message") or "调控任务拉取失败"
        last_ok = cached.get("value") if cached and cached.get("value", {}).get("available") else None
        if last_ok:
            # 失败不把大屏打成「任务不可用」：先展示上次成功快照并标明陈旧与原因，
            # 只压 30 秒就重试，接口一恢复任务数立刻刷新。
            value = {
                **last_ok,
                "stale": True,
                "staleReason": reason,
                "cacheAgeSeconds": int(now - cached["at"]),
                "staleNote": f"调控任务暂用 {int(now - cached['at'])} 秒前快照：{reason}",
                # 失败回退旧快照：结果不完整，必须标 partial 而不是当作最新全量
                "partial": True,
                "messages": [reason],
            }
            _TASK_CACHE[cache_key] = {
                "at": now,
                "ttl": TASK_CACHE_FAILURE_TTL_SECONDS,
                "value": value,
            }
            return value
        value = {
            "available": False,
            "reason": reason,
            "items": [],
            "activeCount": None,
            "activeMaterialIds": [],
            "stale": False,
            "partial": True,
            "messages": [reason],
        }
        _TASK_CACHE[cache_key] = {
            "at": now,
            "ttl": TASK_CACHE_FAILURE_TTL_SECONDS,
            "value": value,
        }
        return value
    items = data.get("items") or []
    active_ids: set[str] = set()
    for item in items:
        if item.get("active"):
            active_ids.update(item.get("materialIds") or [])
    value = {
        "available": True,
        "reason": "",
        "items": items,
        "activeCount": sum(1 for item in items if item.get("active")),
        "activeMaterialIds": sorted(active_ids),
        "stale": False,
        # 分页/单场景失败时 items 不完整：大屏与批量页共用这份 partial，避免误判「已结束」
        "partial": bool(data.get("partial")),
        "messages": data.get("messages") or [],
    }
    _TASK_CACHE[cache_key] = {"at": now, "ttl": TASK_CACHE_TTL_SECONDS, "value": value}
    # 同一批任务顺手写成编辑面板的「在投任务」快照（include_inactive=False 语义一致），
    # 大屏点开「在投调控任务」弹窗时直接命中，不再重复打 control_task/list。
    if not data.get("partial"):
        cache_task_items(
            task_items_cache_key(advertiser_id, plan_id, False, False),
            items,
            utcnow().isoformat(timespec="seconds"),
        )
    return value


def _boost_state(material_id: str, tasks: dict) -> tuple[str, str]:
    if not tasks.get("available"):
        return "UNKNOWN", "未知"
    if material_id in set(tasks.get("activeMaterialIds") or []):
        return "PROCESSING", "追投中"
    ended = False
    for item in tasks.get("items") or []:
        if material_id in (item.get("materialIds") or []):
            if item.get("status") == "FROZEN":
                ended = True
            elif item.get("active"):
                return "PROCESSING", "追投中"
    return ("FROZEN", "调控结束") if ended else ("NONE", "未追投")


def _task_metric(metrics: dict, key: str) -> float | None:
    """调控指标可能是数字 / 字符串 / null，null 表示未返回，不当成 0。"""
    value = (metrics or {}).get(CONTROL_TASK_METRIC_MAP[key])
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


ATTRIBUTION_TOLERANCE = 0.02
# 实时报表两侧取数有时间差：允许千分之五的相对漂移，超出才判失败。
ATTRIBUTION_DRIFT_RATIO = 0.005
DRIFT_NOTE = "实时漂移，已对齐"


class CostAttributionError(RuntimeError):
    """小时二部图闭合校验不通过 / 取数不完整：不输出任何估算值。"""


class AttributionDriftError(CostAttributionError):
    """两侧差额超出容差，允许调用方做一次有界重试。"""


def _pair_diff(left: float, right: float) -> tuple[str, float, float]:
    """返回 (状态, 差额, 容差)。状态：ok / drift / exceeded。"""
    diff = left - right
    tolerance = max(
        ATTRIBUTION_TOLERANCE,
        abs(left) * ATTRIBUTION_DRIFT_RATIO,
        abs(right) * ATTRIBUTION_DRIFT_RATIO,
    )
    if abs(diff) <= ATTRIBUTION_TOLERANCE:
        return "ok", diff, tolerance
    if abs(diff) <= tolerance:
        return "drift", diff, tolerance
    return "exceeded", diff, tolerance


def _hour_add(costs: dict[str, float], key: str, value: float) -> None:
    costs[key] = costs.get(key, 0.0) + value


def _strip_transport(
    row_sums: dict[str, float],
    col_sums: dict[str, float],
    edges: dict[str, set[str]],
) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], tuple[float, float]], list[dict]]:
    """对单个小时的运输矩阵做叶子剥离。

    返回 (exact, core, components)：
    - exact：叶子剥离出的精确单元格；
    - core：剩余 2-core 单元格的可行区间 (low, high)；
    - components：2-core 连通分量及其消耗总额（用于计算环占比）。
    """
    r = {key: float(value) for key, value in row_sums.items()}
    c = {key: float(value) for key, value in col_sums.items()}
    adj_r = {key: set(values) for key, values in edges.items() if values}
    adj_c: dict[str, set[str]] = {}
    for row_id, col_ids in adj_r.items():
        for col_id in col_ids:
            adj_c.setdefault(col_id, set()).add(row_id)

    exact: dict[tuple[str, str], float] = {}
    eps = 1e-6

    def _remove(row_id: str, col_id: str) -> None:
        adj_r.get(row_id, set()).discard(col_id)
        adj_c.get(col_id, set()).discard(row_id)
        if not adj_r.get(row_id):
            adj_r.pop(row_id, None)
        if not adj_c.get(col_id):
            adj_c.pop(col_id, None)

    changed = True
    while changed:
        changed = False
        # 残差为 0 的行 / 列：所有连边必为 0，属于精确值
        for row_id in list(adj_r):
            if abs(r.get(row_id, 0.0)) < eps:
                for col_id in list(adj_r[row_id]):
                    exact[(row_id, col_id)] = 0.0
                    _remove(row_id, col_id)
                changed = True
        for col_id in list(adj_c):
            if abs(c.get(col_id, 0.0)) < eps:
                for row_id in list(adj_c[col_id]):
                    exact[(row_id, col_id)] = 0.0
                    _remove(row_id, col_id)
                changed = True
        # 度数为 1 的行 / 列：该单元格只能等于整行 / 整列的残差
        for row_id in list(adj_r):
            if len(adj_r[row_id]) == 1:
                col_id = next(iter(adj_r[row_id]))
                value = max(0.0, r.get(row_id, 0.0))
                exact[(row_id, col_id)] = value
                r[row_id] = 0.0
                c[col_id] = c.get(col_id, 0.0) - value
                _remove(row_id, col_id)
                changed = True
        for col_id in list(adj_c):
            if len(adj_c[col_id]) == 1:
                row_id = next(iter(adj_c[col_id]))
                value = max(0.0, c.get(col_id, 0.0))
                exact[(row_id, col_id)] = value
                c[col_id] = 0.0
                r[row_id] = r.get(row_id, 0.0) - value
                _remove(row_id, col_id)
                changed = True

    # 剩余边构成 2-core：逐个连通分量给单元格区间
    core: dict[tuple[str, str], tuple[float, float]] = {}
    components: list[dict] = []
    seen_rows: set[str] = set()
    for start in list(adj_r):
        if start in seen_rows:
            continue
        stack = [("r", start)]
        rows: set[str] = set()
        cols: set[str] = set()
        comp_edges: list[tuple[str, str]] = []
        while stack:
            side, node = stack.pop()
            if side == "r":
                if node in rows:
                    continue
                rows.add(node)
                for col_id in adj_r.get(node, set()):
                    comp_edges.append((node, col_id))
                    if col_id not in cols:
                        stack.append(("c", col_id))
            else:
                if node in cols:
                    continue
                cols.add(node)
                for row_id in adj_c.get(node, set()):
                    if row_id not in rows:
                        stack.append(("r", row_id))
        seen_rows.update(rows)
        total = sum(max(0.0, r.get(row_id, 0.0)) for row_id in rows)
        if total <= 0:
            continue
        for row_id, col_id in comp_edges:
            rv = max(0.0, r.get(row_id, 0.0))
            cv = max(0.0, c.get(col_id, 0.0))
            low = max(0.0, rv + cv - total)
            high = min(rv, cv)
            core[(row_id, col_id)] = (low, high)
        components.append({"rows": sorted(rows), "cols": sorted(cols), "cost": total})
    return exact, core, components


def _strip_columns(
    edges: dict[str, set[str]], col_sums: dict[str, float]
) -> tuple[dict[tuple[str, str], float], int]:
    """只依赖列和（素材小时消耗）做叶子剥离。

    列度=1 时该单元格必等于整列；列消耗为 0 时其所有连边必为 0。
    这类单元格无需反查 control_task/list，可显著降低接口频控压力。
    返回 (exact, 未解析边数)；未解析边只可能落在列度≥2 且列和>0 的子图里。
    """
    adj_c: dict[str, set[str]] = {}
    for row_id, col_ids in edges.items():
        for col_id in col_ids:
            adj_c.setdefault(col_id, set()).add(row_id)
    exact: dict[tuple[str, str], float] = {}
    eps = 1e-6
    changed = True
    while changed:
        changed = False
        for col_id in list(adj_c):
            rows = adj_c[col_id]
            value = col_sums.get(col_id, 0.0)
            if abs(value) < eps:
                for row_id in list(rows):
                    exact[(row_id, col_id)] = 0.0
                    rows.discard(row_id)
                adj_c.pop(col_id, None)
                changed = True
            elif len(rows) == 1:
                row_id = next(iter(rows))
                exact[(row_id, col_id)] = value
                rows.clear()
                adj_c.pop(col_id, None)
                changed = True
    unresolved = sum(len(rows) for rows in adj_c.values())
    return exact, unresolved


def _daily_interval_attribution(
    tasks: list[dict],
    empty_tasks: list[dict],
    video_tasks: list[dict],
    screen_tasks: list[dict],
    video_ids: list[str],
    video_costs: dict[tuple[str, str], float],
    screen_costs: dict[str, float],
    hour_keys: list[str],
    window_start: str,
    window_end: str,
    reason: str,
) -> dict:
    """小时任务接口频控时的日级可行区间兜底。

    行和=任务日值，列和=素材日值；仍用叶子剥离，剩余 2-core 只给可行区间。
    区间比逐小时口径更宽，但不是点估计，也不冒充精确值。
    """
    daily_col_sums = {
        material_id: sum(video_costs.get((material_id, hour), 0.0) for hour in hour_keys)
        for material_id in video_ids
    }
    row_sums = {task["taskId"]: task["dailyCost"] for task in video_tasks}
    edges = {
        task["taskId"]: {
            material_id
            for material_id in task["videoIds"]
            if daily_col_sums.get(material_id, 0.0) > 0
        }
        for task in video_tasks
    }
    exact, core, components = _strip_transport(row_sums, daily_col_sums, edges)
    component_by_edge: dict[tuple[str, str], dict] = {}
    for component in components:
        component["hour"] = "daily"
        component["shareOfHour"] = (
            component["cost"] / sum(row_sums.values()) if row_sums else 0.0
        )
        for row_id in component["rows"]:
            for col_id in component["cols"]:
                if col_id in edges.get(row_id, set()):
                    component_by_edge[(row_id, col_id)] = component

    cells: dict[str, dict[str, dict]] = {}
    for task in video_tasks:
        for material_id in task["videoIds"]:
            key = (task["taskId"], material_id)
            cell = {
                "exact": 0.0,
                "low": 0.0,
                "high": 0.0,
                "cycleCost": 0.0,
                "cycleHours": [],
            }
            if key in exact:
                cell["exact"] = exact[key]
                cell["low"] = exact[key]
                cell["high"] = exact[key]
            elif key in core:
                cell["low"], cell["high"] = core[key]
                component = component_by_edge.get(key)
                if component:
                    cell["cycleCost"] = component["cost"]
                    cell["cycleHours"] = ["daily"]
            cells.setdefault(task["taskId"], {})[material_id] = cell
    for task in screen_tasks:
        cells.setdefault(task["taskId"], {})["LIVE_SCREEN"] = {
            "exact": task["dailyCost"],
            "low": task["dailyCost"],
            "high": task["dailyCost"],
            "cycleCost": 0.0,
            "cycleHours": [],
        }

    drift_aligned = False
    target_by_material = {
        row_id: row_sums.get(row_id, 0.0) for row_id in row_sums
    }
    normalized_cells: dict[str, dict[str, dict]] = {}
    for task in tasks:
        task_id = task["taskId"]
        task_total = target_by_material.get(task_id, task["dailyCost"])
        out_cells = {}
        for material_id, cell in (cells.get(task_id) or {}).items():
            low = round(cell["low"], 2)
            high = round(cell["high"], 2)
            is_exact = abs(high - low) <= 0.01
            out_cells[material_id] = {
                "exact": is_exact,
                "cost": low if is_exact else None,
                "low": low,
                "high": high,
                "cycleCost": round(cell["cycleCost"], 2),
                "cycleShare": (
                    round(cell["cycleCost"] / task_total, 4) if task_total else 0.0
                ),
                "cycleHours": cell["cycleHours"],
            }
        normalized_cells[task_id] = out_cells

    video_task_total = sum(task["dailyCost"] for task in video_tasks)
    video_material_total = sum(daily_col_sums.values())
    status, diff, tolerance = _pair_diff(video_task_total, video_material_total)
    video_check = {
        "taskCost": round(video_task_total, 2),
        "materialCost": round(video_material_total, 2),
        "diff": round(diff, 2),
        "tolerance": round(tolerance, 2),
        "status": status,
    }
    if status == "drift":
        video_check["note"] = DRIFT_NOTE
        drift_aligned = True
    if status == "exceeded":
        raise AttributionDriftError(
            f"{window_start[:10]} 19 位视频素材 Σ任务 {video_task_total:.2f} "
            f"≠ Σ素材 {video_material_total:.2f}"
            f"（差额 {diff:.2f}，容差 {tolerance:.2f}）"
        )

    screen_task_total = sum(task["dailyCost"] for task in screen_tasks)
    screen_report_total = sum(screen_costs.values())
    screen_plan_count = len({task["adId"] for task in screen_tasks if task["adId"]})
    screen_status, screen_diff, screen_tolerance = _pair_diff(
        screen_task_total, screen_report_total
    )
    screen_check = {
        "scope": "account",
        "planCount": screen_plan_count,
        "taskCost": round(screen_task_total, 2),
        "screenReportCost": round(screen_report_total, 2),
        "diff": round(screen_diff, 2),
        "tolerance": round(screen_tolerance, 2),
        "status": screen_status,
    }
    if screen_status == "drift":
        screen_check["note"] = DRIFT_NOTE
        drift_aligned = True
    if screen_status == "exceeded":
        raise AttributionDriftError(
            f"{window_start[:10]} 账户内画面类任务消耗 {screen_task_total:.2f} "
            f"≠ 账户级直播间画面主题 {screen_report_total:.2f}"
            f"（差额 {screen_diff:.2f}，容差 {screen_tolerance:.2f}；"
            f"覆盖 {screen_plan_count} 个计划）"
        )

    return {
        "available": True,
        "windowStart": window_start,
        "windowEnd": window_end,
        "driftAligned": drift_aligned,
        "dailyFallback": True,
        "warnings": [],
        "tasks": {
            task["taskId"]: {
                "dailyCost": round(task["dailyCost"], 2),
                "screen": task["screen"],
                "noMaterial": task in empty_tasks,
                "unattributable": task in empty_tasks
                and task["dailyCost"] > ATTRIBUTION_TOLERANCE,
            }
            for task in tasks
        },
        "cells": normalized_cells,
        "checks": {
            "taskHourDaily": [
                {
                    "taskId": task["taskId"],
                    "dailyCost": round(task["dailyCost"], 2),
                    "hourSum": None,
                    "diff": None,
                    "skipped": reason,
                }
                for task in video_tasks + screen_tasks
            ],
            "videoClosed": [video_check],
            "screenClosed": [screen_check],
        },
        "cycles": [
            {
                "hour": "daily",
                "cost": round(component["cost"], 2),
                "shareOfHour": round(component["shareOfHour"], 4),
                "rowCount": len(component["rows"]),
                "colCount": len(component["cols"]),
            }
            for component in components
        ],
        "totals": {
            "videoTaskCost": round(video_task_total, 2),
            "cycleCost": round(sum(item["cost"] for item in components), 2),
        },
        "note": (
            f"{reason}；行和=任务日值，列和=素材日值，剩余 2-core 只给日级可行区间，"
            "不做点估计。"
        ),
    }


def _cost_attribution(
    db,
    advertiser_id: str,
    plan_id: str,
    raw_items: list[dict],
    window_start: str,
    window_end: str,
    max_wait: float | None,
) -> dict:
    """按小时二部图拆「任务 × 素材」的调控消耗。

    行和 = 任务该小时追投消耗（control_task/list 的小时窗口增量）；
    列和 = 素材该小时追投消耗（OVERALL_ROI_LIVE_MATERIAL_VIDEO）。
    无环部分叶子剥离得精确值；2-core 只给可行区间，不做点估计。
    """
    tasks = []
    for raw in raw_items:
        material_ids = [str(mid) for mid in (raw.get("materialIds") or []) if str(mid)]
        screen = any(len(mid) == 16 for mid in material_ids)
        daily = _task_metric(raw.get("metrics") or {}, "cost") or 0.0
        tasks.append(
            {
                "taskId": str(raw.get("taskId") or ""),
                "adId": str(raw.get("adId") or ""),
                "scene": str(raw.get("scene") or ""),
                "createTime": str(raw.get("createTime") or ""),
                "dailyCost": daily,
                "materialIds": material_ids,
                "videoIds": [mid for mid in material_ids if len(mid) == 19],
                "screen": screen,
            }
        )
    video_tasks = [task for task in tasks if not task["screen"] and task["videoIds"]]
    screen_tasks = [task for task in tasks if task["screen"]]
    empty_tasks = [task for task in tasks if not task["screen"] and not task["videoIds"]]
    video_ids = sorted({mid for task in video_tasks for mid in task["videoIds"]})

    video_rows = material_board_service.video_assist_hourly(
        db, advertiser_id, video_ids, window_start, window_end, max_wait=max_wait
    )
    # 没有画面类任务就不拉画面主题：少一次报表请求，降低 40100 频控风险
    if screen_tasks:
        screen_rows = material_board_service.screen_assist_hourly(
            db, advertiser_id, window_start, window_end, max_wait=max_wait
        )
    else:
        screen_rows = {"costs": {}, "hours": [], "error": ""}
    errors = [item for item in (video_rows.get("error"), screen_rows.get("error")) if item]
    if errors:
        raise CostAttributionError("；".join(errors))

    video_costs: dict[tuple[str, str], float] = video_rows.get("costs") or {}
    screen_costs: dict[str, float] = screen_rows.get("costs") or {}
    hour_keys = sorted(
        set(video_rows.get("hours") or []) | set(screen_rows.get("hours") or [])
    )
    if not hour_keys:
        nonzero = [task for task in tasks if task["dailyCost"] > ATTRIBUTION_TOLERANCE]
        if nonzero:
            raise CostAttributionError(
                f"{window_start[:10]} 任务日消耗非 0，但素材/画面小时行全为空，无法做任务内拆分"
            )
        return {
            "available": True,
            "windowStart": window_start,
            "windowEnd": window_end,
            "driftAligned": False,
            "warnings": [],
            "tasks": {},
            "cells": {},
            "checks": {},
            "cycles": [],
            "note": "窗口内没有追投消耗，所有任务内素材消耗为 0（精确）。",
        }

    # 先做只依赖列和的叶子剥离：真实账户里绝大多数任务为单素材，或一个多素材任务
    # 独占它的素材，此时列度=1，全部单元格都能精确确定，无需逐小时反查任务接口。
    per_hour_exact: dict[str, dict[tuple[str, str], float]] = {}
    unresolved_hours: list[str] = []
    hour_col_sums: dict[str, dict[str, float]] = {}
    for hour in hour_keys:
        col_sums = {
            material_id: video_costs.get((material_id, hour), 0.0)
            for material_id in video_ids
        }
        edges = {
            task["taskId"]: {
                material_id
                for material_id in task["videoIds"]
                if col_sums.get(material_id, 0.0) > 0
            }
            for task in video_tasks
        }
        exact, unresolved = _strip_columns(edges, col_sums)
        per_hour_exact[hour] = exact
        hour_col_sums[hour] = col_sums
        if unresolved:
            unresolved_hours.append(hour)

    if not unresolved_hours:
        cell_values: dict[tuple[str, str], float] = {}
        for exact in per_hour_exact.values():
            for key, value in exact.items():
                cell_values[key] = cell_values.get(key, 0.0) + value
        task_checks = []
        drift_aligned = False
        for task in video_tasks + screen_tasks:
            total = (
                task["dailyCost"]
                if task["screen"]
                else sum(
                    cell_values.get((task["taskId"], material_id), 0.0)
                    for material_id in task["videoIds"]
                )
            )
            status, diff, tolerance = _pair_diff(total, task["dailyCost"])
            check = {
                "taskId": task["taskId"],
                "dailyCost": round(task["dailyCost"], 2),
                "hourSum": round(total, 2),
                "diff": round(diff, 2),
                "tolerance": round(tolerance, 2),
                "status": status,
            }
            if status == "drift":
                check["note"] = DRIFT_NOTE
                drift_aligned = True
            task_checks.append(check)
            if status == "exceeded":
                raise AttributionDriftError(
                    f"{window_start[:10]} 任务 {task['taskId']} 小时值合计 {total:.2f} "
                    f"≠ 日值 {task['dailyCost']:.2f}"
                    f"（差额 {diff:.2f}，容差 {tolerance:.2f}）"
                )
        video_checks = []
        for hour in hour_keys:
            task_cost = sum(
                value
                for (task_id, _), value in per_hour_exact[hour].items()
                if task_id in {task["taskId"] for task in video_tasks}
            )
            material_cost = sum(hour_col_sums[hour].values())
            status, diff, tolerance = _pair_diff(task_cost, material_cost)
            check = {
                "hour": hour,
                "taskCost": round(task_cost, 2),
                "materialCost": round(material_cost, 2),
                "diff": round(diff, 2),
                "tolerance": round(tolerance, 2),
                "status": status,
            }
            if status == "drift":
                check["note"] = DRIFT_NOTE
                drift_aligned = True
            video_checks.append(check)
            if status == "exceeded":
                raise AttributionDriftError(
                    f"{window_start[:10]} {hour} 19 位视频素材 Σ任务 {task_cost:.2f} "
                    f"≠ Σ素材 {material_cost:.2f}"
                    f"（差额 {diff:.2f}，容差 {tolerance:.2f}）"
                )
        screen_task_total = sum(task["dailyCost"] for task in screen_tasks)
        screen_report_total = sum(screen_costs.values())
        screen_plan_count = len(
            {task["adId"] for task in screen_tasks if task["adId"]}
        )
        screen_status, screen_diff, screen_tolerance = _pair_diff(
            screen_task_total, screen_report_total
        )
        screen_check = {
            "scope": "account",
            "planCount": screen_plan_count,
            "taskCost": round(screen_task_total, 2),
            "screenReportCost": round(screen_report_total, 2),
            "diff": round(screen_diff, 2),
            "tolerance": round(screen_tolerance, 2),
            "status": screen_status,
        }
        if screen_status == "drift":
            screen_check["note"] = DRIFT_NOTE
            drift_aligned = True
        if screen_status == "exceeded":
            raise AttributionDriftError(
                f"{window_start[:10]} 账户内画面类任务消耗 {screen_task_total:.2f} "
                f"≠ 账户级直播间画面主题 {screen_report_total:.2f}"
                f"（差额 {screen_diff:.2f}，容差 {screen_tolerance:.2f}；"
                f"覆盖 {screen_plan_count} 个计划）"
            )
        cells: dict[str, dict[str, dict]] = {}
        for task in video_tasks:
            for material_id in task["videoIds"]:
                value = round(
                    cell_values.get((task["taskId"], material_id), 0.0), 2
                )
                cells.setdefault(task["taskId"], {})[material_id] = {
                    "exact": True,
                    "cost": value,
                    "low": value,
                    "high": value,
                    "cycleCost": 0.0,
                    "cycleShare": 0.0,
                    "cycleHours": [],
                }
        for task in screen_tasks:
            cells.setdefault(task["taskId"], {})["LIVE_SCREEN"] = {
                "exact": True,
                "cost": round(task["dailyCost"], 2),
                "low": round(task["dailyCost"], 2),
                "high": round(task["dailyCost"], 2),
                "cycleCost": 0.0,
                "cycleShare": 0.0,
                "cycleHours": [],
            }
        return {
            "available": True,
            "windowStart": window_start,
            "windowEnd": window_end,
            "tasks": {
                task["taskId"]: {
                    "dailyCost": round(task["dailyCost"], 2),
                    "screen": task["screen"],
                    "noMaterial": task in empty_tasks,
                    "unattributable": task in empty_tasks
                    and task["dailyCost"] > ATTRIBUTION_TOLERANCE,
                }
                for task in tasks
            },
            "cells": cells,
            "checks": {
                "taskHourDaily": task_checks,
                "videoClosed": video_checks,
                "screenClosed": [screen_check],
            },
            "driftAligned": drift_aligned,
            "warnings": [],
            "cycles": [],
            "totals": {
                "videoTaskCost": round(
                    sum(task["dailyCost"] for task in video_tasks), 2
                ),
                "cycleCost": 0.0,
            },
            "note": (
                "列叶子剥离（列度=1）已精确确定所有单元格；"
                "任务小时合计=日值、19 位视频 Σ任务=Σ素材、画面合计均已闭合校验。"
            ),
        }

    # 只有存在列度≥2 的残余子图时才需要逐小时反查任务消耗（频控很紧）。
    # 所有视频任务都只有 1 个素材时，任务消耗 100% 归属该素材，不需要逐小时
    # 反查 control_task/list（该接口频控很紧，逐小时查询会把面板打断）。
    multi_video_tasks = [
        task for task in video_tasks if len(task["videoIds"]) > 1
    ]
    if not multi_video_tasks:
        drift_aligned = False
        video_task_total = sum(task["dailyCost"] for task in video_tasks)
        video_material_total = sum(video_costs.values())
        video_status, video_diff, video_tolerance = _pair_diff(
            video_task_total, video_material_total
        )
        video_check = {
            "taskCost": round(video_task_total, 2),
            "materialCost": round(video_material_total, 2),
            "diff": round(video_diff, 2),
            "tolerance": round(video_tolerance, 2),
            "status": video_status,
        }
        if video_status == "drift":
            video_check["note"] = DRIFT_NOTE
            drift_aligned = True
        if video_status == "exceeded":
            raise AttributionDriftError(
                f"{window_start[:10]} 19 位视频素材 Σ任务 {video_task_total:.2f} "
                f"≠ Σ素材 {video_material_total:.2f}"
                f"（差额 {video_diff:.2f}，容差 {video_tolerance:.2f}）"
            )
        screen_task_total = sum(task["dailyCost"] for task in screen_tasks)
        screen_report_total = sum(screen_costs.values())
        screen_plan_count = len(
            {task["adId"] for task in screen_tasks if task["adId"]}
        )
        screen_status, screen_diff, screen_tolerance = _pair_diff(
            screen_task_total, screen_report_total
        )
        screen_check = {
            "scope": "account",
            "planCount": screen_plan_count,
            "taskCost": round(screen_task_total, 2),
            "screenReportCost": round(screen_report_total, 2),
            "diff": round(screen_diff, 2),
            "tolerance": round(screen_tolerance, 2),
            "status": screen_status,
        }
        if screen_status == "drift":
            screen_check["note"] = DRIFT_NOTE
            drift_aligned = True
        if screen_status == "exceeded":
            raise AttributionDriftError(
                f"{window_start[:10]} 账户内画面类任务消耗 {screen_task_total:.2f} "
                f"≠ 账户级直播间画面主题 {screen_report_total:.2f}"
                f"（差额 {screen_diff:.2f}，容差 {screen_tolerance:.2f}；"
                f"覆盖 {screen_plan_count} 个计划）"
            )
        cells: dict[str, dict[str, dict]] = {}
        for task in video_tasks:
            material_id = task["videoIds"][0]
            cells.setdefault(task["taskId"], {})[material_id] = {
                "exact": True,
                "cost": round(task["dailyCost"], 2),
                "low": round(task["dailyCost"], 2),
                "high": round(task["dailyCost"], 2),
                "cycleCost": 0.0,
                "cycleShare": 0.0,
                "cycleHours": [],
            }
        for task in screen_tasks:
            cells.setdefault(task["taskId"], {})["LIVE_SCREEN"] = {
                "exact": True,
                "cost": round(task["dailyCost"], 2),
                "low": round(task["dailyCost"], 2),
                "high": round(task["dailyCost"], 2),
                "cycleCost": 0.0,
                "cycleShare": 0.0,
                "cycleHours": [],
            }
        return {
            "available": True,
            "windowStart": window_start,
            "windowEnd": window_end,
            "tasks": {
                task["taskId"]: {
                    "dailyCost": round(task["dailyCost"], 2),
                    "screen": task["screen"],
                    "noMaterial": task in empty_tasks,
                    "unattributable": task in empty_tasks
                    and task["dailyCost"] > ATTRIBUTION_TOLERANCE,
                }
                for task in tasks
            },
            "cells": cells,
            "checks": {
                "taskHourDaily": [],
                "taskHourDailyNote": "所有视频任务均为单素材，任务消耗 100% 归属该素材，无需逐小时反查。",
                "videoClosed": [video_check],
                "screenClosed": [screen_check],
            },
            "driftAligned": drift_aligned,
            "warnings": [],
            "cycles": [],
            "totals": {
                "videoTaskCost": round(video_task_total, 2),
                "cycleCost": 0.0,
            },
            "note": (
                "任务均为单素材：任务日值 100% 精确归属到唯一素材；"
                "仍执行 19 位视频 Σ任务=Σ素材 与画面合计交叉校验。"
            ),
        }

    source = get_metrics_source(db)
    if not hasattr(source, "fetch_control_task_hour_costs"):
        raise CostAttributionError("当前数据源不支持按小时查调控任务消耗")

    create_dates = sorted(
        task["createTime"][:10] for task in tasks if task["createTime"][:10]
    )
    window_end_date = window_end[:10]
    minute_texts = []
    for key in unresolved_hours:
        start = datetime.strptime(key, "%Y-%m-%d %H:00")
        end = start + timedelta(hours=1) - timedelta(seconds=1)
        minute_texts.append(
            (
                key,
                start.strftime("%Y-%m-%d %H:%M:%S"),
                end.strftime("%Y-%m-%d %H:%M:%S"),
            )
        )
    result = source.fetch_control_task_hour_costs(
        advertiser_id,
        plan_id,
        "LIVE_PROM_GOODS",
        minute_texts,
        create_start_time=create_dates[0] if create_dates else window_end_date,
        create_end_time=window_end_date,
        max_wait=max_wait,
    )
    if result.get("status") != SourceStatus.OK:
        message = result.get("message") or "按小时查调控任务消耗失败"
        if _is_cooldown_error(message):
            # 小时任务接口被总频控打断：退回日级可行区间，不把整块判不可用。
            return _daily_interval_attribution(
                tasks,
                empty_tasks,
                video_tasks,
                screen_tasks,
                video_ids,
                video_costs,
                screen_costs,
                hour_keys,
                window_start,
                window_end,
                "control_task/list 小时查询频控，改用日级可行区间",
            )
        raise CostAttributionError(message)
    hourly: dict[str, dict[str, float]] = (result.get("data") or {}).get("costs") or {}
    unresolved_set = set(unresolved_hours)

    def _task_hour_total(task: dict) -> float:
        if task["screen"]:
            return task["dailyCost"]
        total = 0.0
        for hour in hour_keys:
            if hour in unresolved_set:
                total += hourly.get(hour, {}).get(task["taskId"], 0.0)
            else:
                total += sum(
                    value
                    for (task_id, _), value in per_hour_exact[hour].items()
                    if task_id == task["taskId"]
                )
        return total

    # 校验 1：每个任务 Σ小时值 = 日值（已解析小时用列叶子精确值，残余小时用回源值）
    drift_aligned = False
    task_checks = []
    for task in tasks:
        if task in empty_tasks:
            task_checks.append(
                {
                    "taskId": task["taskId"],
                    "dailyCost": round(task["dailyCost"], 2),
                    "hourSum": None,
                    "diff": None,
                    "skipped": "无素材明细（一键起量），不参与任务内拆分",
                }
            )
            continue
        total = _task_hour_total(task)
        status, diff, tolerance = _pair_diff(total, task["dailyCost"])
        check = {
            "taskId": task["taskId"],
            "dailyCost": round(task["dailyCost"], 2),
            "hourSum": round(total, 2),
            "diff": round(diff, 2),
            "tolerance": round(tolerance, 2),
            "status": status,
        }
        if status == "drift":
            check["note"] = DRIFT_NOTE
            drift_aligned = True
        task_checks.append(check)
        if status == "exceeded":
            raise AttributionDriftError(
                f"{window_start[:10]} 任务 {task['taskId']} 小时值合计 {total:.2f} "
                f"≠ 日值 {task['dailyCost']:.2f}"
                f"（差额 {diff:.2f}，容差 {tolerance:.2f}）"
            )

    # 校验 2：账户内画面类任务合计 = OVERALL_ROI_LIVE_MATERIAL_LIVE 合计。
    # 实测该主题不接受 ad_id / ad_id_v2 过滤（40000 禁止传入未标注 filter），
    # 因此只能做账户级校验，不能按计划对齐；响应里显式标 scope=account。
    screen_task_total = sum(task["dailyCost"] for task in screen_tasks)
    screen_report_total = sum(screen_costs.values())
    screen_plan_count = len({task["adId"] for task in screen_tasks if task["adId"]})
    screen_status, screen_diff, screen_tolerance = _pair_diff(
        screen_task_total, screen_report_total
    )
    screen_check = {
        "scope": "account",
        "planCount": screen_plan_count,
        "taskCost": round(screen_task_total, 2),
        "screenReportCost": round(screen_report_total, 2),
        "diff": round(screen_diff, 2),
        "tolerance": round(screen_tolerance, 2),
        "status": screen_status,
    }
    if screen_status == "drift":
        screen_check["note"] = DRIFT_NOTE
        drift_aligned = True
    if screen_status == "exceeded":
        raise AttributionDriftError(
            f"{window_start[:10]} 账户内画面类任务消耗 {screen_task_total:.2f} "
            f"≠ 账户级直播间画面主题 {screen_report_total:.2f}"
            f"（差额 {screen_diff:.2f}，容差 {screen_tolerance:.2f}；"
            f"覆盖 {screen_plan_count} 个计划）"
        )
    screen_checks = [screen_check]

    # 校验 3：19 位视频素材部分 Σ任务 = Σ素材（逐小时）
    video_task_ids = {task["taskId"] for task in video_tasks}
    video_checks = []
    for hour in hour_keys:
        if hour in unresolved_set:
            row_by_task = {
                task["taskId"]: hourly.get(hour, {}).get(task["taskId"], 0.0)
                for task in video_tasks
            }
        else:
            row_by_task = {task["taskId"]: 0.0 for task in video_tasks}
            for (task_id, _), value in per_hour_exact[hour].items():
                if task_id in video_task_ids:
                    row_by_task[task_id] = row_by_task.get(task_id, 0.0) + value
        active_task_ids = {
            task_id
            for task_id, value in row_by_task.items()
            if value > ATTRIBUTION_TOLERANCE
        }
        active_material_ids = {
            material_id
            for task in video_tasks
            if task["taskId"] in active_task_ids
            for material_id in task["videoIds"]
        }
        row_sum = sum(row_by_task.get(task_id, 0.0) for task_id in active_task_ids)
        col_sum = sum(
            video_costs.get((material_id, hour), 0.0)
            for material_id in active_material_ids
        )
        if not active_task_ids:
            orphan_cost = sum(
                video_costs.get((material_id, hour), 0.0)
                for material_id in video_ids
            )
            if orphan_cost > ATTRIBUTION_TOLERANCE:
                video_checks.append(
                    {
                        "hour": hour,
                        "taskCost": 0.0,
                        "materialCost": round(orphan_cost, 2),
                        "diff": round(-orphan_cost, 2),
                        "status": "skipped",
                        "note": "该小时无面板内视频任务消耗，素材消耗来自非面板任务，未计入归属",
                    }
                )
            continue
        status, diff, tolerance = _pair_diff(row_sum, col_sum)
        check = {
            "hour": hour,
            "taskCost": round(row_sum, 2),
            "materialCost": round(col_sum, 2),
            "diff": round(diff, 2),
            "tolerance": round(tolerance, 2),
            "status": status,
        }
        if status == "drift":
            check["note"] = DRIFT_NOTE
            drift_aligned = True
        video_checks.append(check)
        if status == "exceeded":
            raise AttributionDriftError(
                f"{window_start[:10]} {hour} 19 位视频素材 Σ任务 {row_sum:.2f} "
                f"≠ Σ素材 {col_sum:.2f}"
                f"（差额 {diff:.2f}，容差 {tolerance:.2f}）"
            )

    # 已解析小时直接用列叶子精确值；残余小时用任务行和做完整叶子剥离 + 2-core 区间
    cells: dict[str, dict[str, dict]] = {}
    for task in video_tasks:
        for material_id in task["videoIds"]:
            cells.setdefault(task["taskId"], {})[material_id] = {
                "exact": 0.0,
                "low": 0.0,
                "high": 0.0,
                "cycleCost": 0.0,
                "cycleHours": [],
            }
    cycles: list[dict] = []
    for hour in hour_keys:
        if hour in unresolved_set:
            continue
        for (task_id, material_id), value in per_hour_exact[hour].items():
            cell = cells.get(task_id, {}).get(material_id)
            if cell is None:
                continue
            cell["exact"] += value
            cell["low"] += value
            cell["high"] += value
    for hour in unresolved_hours:
        row_sums = {
            task["taskId"]: hourly.get(hour, {}).get(task["taskId"], 0.0)
            for task in video_tasks
        }
        active_task_ids = {
            task_id
            for task_id, value in row_sums.items()
            if value > ATTRIBUTION_TOLERANCE
        }
        if not active_task_ids:
            # 该小时面板内没有任务消耗：素材消耗属于非面板任务，不参与本页归属。
            continue
        active_material_ids = {
            material_id
            for task in video_tasks
            if task["taskId"] in active_task_ids
            for material_id in task["videoIds"]
        }
        row_sums = {
            task_id: value
            for task_id, value in row_sums.items()
            if task_id in active_task_ids
        }
        col_sums = {
            material_id: hour_col_sums[hour].get(material_id, 0.0)
            for material_id in active_material_ids
            if hour_col_sums[hour].get(material_id, 0.0) > 0
        }
        edges = {
            task["taskId"]: {
                material_id
                for material_id in task["videoIds"]
                if material_id in col_sums
            }
            for task in video_tasks
            if task["taskId"] in active_task_ids
        }
        exact, core, components = _strip_transport(row_sums, col_sums, edges)
        hour_task_total = sum(row_sums.values())
        component_by_edge: dict[tuple[str, str], dict] = {}
        for component in components:
            component["hour"] = hour
            component["shareOfHour"] = (
                component["cost"] / hour_task_total if hour_task_total else 0.0
            )
            for row_id in component["rows"]:
                for col_id in component["cols"]:
                    if col_id in edges.get(row_id, set()):
                        component_by_edge[(row_id, col_id)] = component
            cycles.append(component)
        for task in video_tasks:
            task_id = task["taskId"]
            for material_id in task["videoIds"]:
                key = (task_id, material_id)
                cell = cells[task_id][material_id]
                if key in exact:
                    value = exact[key]
                    cell["exact"] += value
                    cell["low"] += value
                    cell["high"] += value
                elif key in core:
                    low, high = core[key]
                    cell["low"] += low
                    cell["high"] += high
                    component = component_by_edge.get(key)
                    if component:
                        cell["cycleCost"] += component["cost"]
                        cell["cycleHours"].append(hour)

    # 画面类任务：全部消耗精确落到「直播间画面」
    for task in screen_tasks:
        cells.setdefault(task["taskId"], {})["LIVE_SCREEN"] = {
            "exact": task["dailyCost"],
            "low": task["dailyCost"],
            "high": task["dailyCost"],
            "cycleCost": 0.0,
            "cycleHours": [],
        }
    # 无素材任务（一键起量）无法按素材拆分，明确标不可归属，不估算
    for task in empty_tasks:
        task["unattributable"] = task["dailyCost"] > ATTRIBUTION_TOLERANCE

    total_video_task_cost = sum(task["dailyCost"] for task in video_tasks)

    normalized_cells: dict[str, dict[str, dict]] = {}
    for task in tasks:
        task_id = task["taskId"]
        task_total = next(
            (item["hourSum"] for item in task_checks if item["taskId"] == task_id), 0.0
        )
        task_cells = cells.get(task_id, {})
        out_cells = {}
        for material_id, cell in task_cells.items():
            low = round(cell["low"], 2)
            high = round(cell["high"], 2)
            exact = abs(high - low) <= 0.01
            cycle_share = (
                round(cell["cycleCost"] / task_total, 4) if task_total else 0.0
            )
            out_cells[material_id] = {
                "exact": exact,
                "cost": low if exact else None,
                "low": low,
                "high": high,
                "cycleCost": round(cell["cycleCost"], 2),
                "cycleShare": cycle_share,
                "cycleHours": cell["cycleHours"],
            }
        normalized_cells[task_id] = out_cells

    return {
        "available": True,
        "windowStart": window_start,
        "windowEnd": window_end,
        "driftAligned": drift_aligned,
        "warnings": [],
        "tasks": {
            task["taskId"]: {
                "dailyCost": round(task["dailyCost"], 2),
                "screen": task["screen"],
                "noMaterial": task in empty_tasks,
                "unattributable": bool(task.get("unattributable")),
            }
            for task in tasks
        },
        "cells": normalized_cells,
        "checks": {
            "taskHourDaily": task_checks,
            "videoClosed": video_checks,
            "screenClosed": screen_checks,
        },
        "cycles": [
            {
                "hour": component["hour"],
                "cost": round(component["cost"], 2),
                "shareOfHour": round(component["shareOfHour"], 4),
                "rowCount": len(component["rows"]),
                "colCount": len(component["cols"]),
            }
            for component in cycles
        ],
        "totals": {
            "videoTaskCost": round(total_video_task_cost, 2),
            "cycleCost": round(sum(item["cost"] for item in cycles), 2),
        },
        "note": (
            "行和=任务小时追投消耗，列和=素材小时追投消耗；"
            "叶子剥离为精确值，剩余 2-core 只给区间，不做点估计。"
            "画面闭合为账户级校验（主题不支持 ad_id 过滤，无法按计划对齐）。"
        ),
    }


def _attach_attribution(materials: list[dict], attribution: dict | None, task_id: str) -> None:
    """把任务内调控消耗字段附加到素材行；取不到就明确标不可用，不用估算值冒充。"""
    if not attribution or not attribution.get("available"):
        reason = (attribution or {}).get("reason") or "未取得任务内调控消耗归属数据"
        for material in materials:
            material["taskCostUnavailableReason"] = reason
        return
    task_cells = (attribution.get("cells") or {}).get(str(task_id)) or {}
    for material in materials:
        key = "LIVE_SCREEN" if material.get("kind") == "live_screen" else str(
            material.get("materialId") or ""
        )
        cell = task_cells.get(key)
        if not cell:
            material["taskCostUnavailableReason"] = (
                "该素材不在此任务的小时二部图内（任务删除/新增或报表小时行缺失）"
            )
            continue
        if cell.get("unavailable"):
            material["taskCostUnavailableReason"] = (
                cell.get("unavailableReason") or "该单元格无法精确拆分"
            )
            continue
        material["taskCost"] = cell["cost"]
        material["taskCostLow"] = cell["low"]
        material["taskCostHigh"] = cell["high"]
        material["taskCostExact"] = bool(cell["exact"])
        material["taskCostCycleCost"] = cell["cycleCost"]
        material["taskCostCycleShare"] = cell["cycleShare"]
        material["taskCostCycleHours"] = cell["cycleHours"]
        if cell.get("note"):
            material["taskCostNote"] = cell["note"]


def _needs_material_rows(raw: dict) -> bool:
    """是否需要素材报表行做素材级近似。

    单素材任务会把素材数值直接对齐任务级指标，0 素材（一键起量）没有素材明细，
    两者都不必为一个任务板块去翻整份素材日报；只有多素材任务才需要。
    单素材但任务级消耗缺失时仍需报表兜底。
    """
    material_ids = {str(x) for x in (raw.get("materialIds") or []) if str(x)}
    if len(material_ids) > 1:
        return True
    return len(material_ids) == 1 and _task_metric(raw.get("metrics") or {}, "cost") is None


def _task_window(
    item: dict, long_term: bool = False
) -> tuple[datetime | None, datetime | None]:
    """任务时间窗：create_time → 当前时刻（固定时长任务不超过 create_time + duration）。

    long_term=True（控成本/控ROI 追投）时 duration 是占位值，窗口取「创建时间 → 当前」，
    否则创建于多天前的长期任务会因窗口早已过期而匹配不到任何素材小时桶。
    """
    try:
        start = datetime.strptime(str(item.get("createTime") or ""), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None, None
    # createTime 是北京时间，当前时间同样换算到北京时间再比较
    now = utcnow() + timedelta(hours=8)
    if long_term:
        return start, now
    hours = item.get("durationHours")
    if hours:
        # 调控时长未走完时，终点即当前时刻；已走完则截到 create_time + duration
        return start, min(start + timedelta(hours=float(hours)), now)
    return start, now


def _task_materials_approx(
    rows_by_source: dict[str, list[dict]],
    item: dict,
    start: datetime | None,
    end: datetime | None,
    titles: dict[str, str] | None = None,
    screen_material_id: str = "",
) -> list[dict]:
    """素材级「任务内」归属接口拿不到：用任务时间窗内整条素材的数据近似。

    统一口径（批量调控「调控中任务」与直播大屏明细弹窗共用本函数，前端只展示）：
    1. 任务级数值来自 control_task/list 的 *_assist 指标（平台按任务归因，今日 00:00-23:59）；
    2. 素材级数值来自素材报表小时桶的 stat_cost_for_overall_roi2（素材整体消耗，
       包含它在主计划和其他任务里的贡献），按「与时间窗有交集的小时桶整桶计入」；
    3. 因此多素材任务里「素材合计」通常大于任务消耗：差额 = 窗口首尾整桶多算的时间
       + 素材在主计划/其他任务的消耗。单素材任务不适用该近似，直接对齐任务级数值。
    4. 素材名优先用 control_task/list 的 material_list[].title（任务自带，和平台一致），
       报表 roi2_material_video_name 只作为兜底：新加素材报表还没回传时也有名字。
    """
    titles = titles or {}
    wanted = {str(x) for x in (item.get("materialIds") or []) if str(x)}
    # 画面素材 ID 来自计划级 LIVE_ROOM 素材查询，不能用 room_info.material_id 代替
    room_id = str(screen_material_id or "")
    include_screen = bool(room_id and room_id in wanted)
    agg: dict[str, dict] = {}

    for source_key, rows in rows_by_source.items():
        if source_key not in LIVE_MATERIAL_SOURCES:
            continue
        screen = source_key == "live_screen"
        if screen and not include_screen:
            continue
        fields = material_board_service.source_metric_fields(source_key)
        for raw in rows:
            dims = raw.get("dimensions") or {}
            metrics = raw.get("metrics") or {}
            material_id = str(material_board_service._gv(dims.get("material_id")) or "")
            key = "LIVE_SCREEN" if screen else material_id
            if not screen and key not in wanted:
                continue
            hour = material_board_service._row_hour(raw)
            if hour is not None and start and end:
                # 与任务时间窗有交集的小时桶整桶计入
                if hour + timedelta(hours=1) <= start or hour >= end:
                    continue
            row = agg.setdefault(
                key,
                {
                    "materialId": key,
                    "name": "直播间画面"
                    if screen
                    else (
                        titles.get(material_id)
                        or str(material_board_service._gv(dims.get("roi2_material_video_name")) or "")
                    ),
                    "kind": source_key,
                    "kindLabel": "直播间画面" if screen else "直播视频素材",
                    "cost": 0.0,
                    "payOrderCount": 0.0,
                    "settleOrderCount": 0.0,
                    "settleAmount": 0.0,
                    "gmv": 0.0,
                    "reportMatched": True,
                },
            )
            row["cost"] += material_board_service._num(
                material_board_service._gv(metrics.get(fields["cost"]))
            )
            row["payOrderCount"] += material_board_service._num(
                material_board_service._gv(metrics.get(fields["payOrderCount"]))
            )
            row["settleOrderCount"] += material_board_service._num(
                material_board_service._gv(metrics.get(fields["settleOrderCount"]))
            )
            row["settleAmount"] += material_board_service._num(
                material_board_service._gv(metrics.get(fields["settleAmount"]))
            )
            row["gmv"] += material_board_service._num(
                material_board_service._gv(metrics.get(fields["gmv"]))
            )
            if not row["name"] and not screen:
                row["name"] = str(
                    material_board_service._gv(dims.get("roi2_material_video_name")) or ""
                )

    # 任务里挂的素材即使今日没有报表行也要列出来，明确「0 消耗 / 无成交」。
    # 画面素材 ID 只由下面的 LIVE_SCREEN 行代表，不再重复补成一条视频素材。
    for material_id in sorted(wanted):
        if include_screen and material_id == room_id:
            continue
        agg.setdefault(
            material_id,
            {
                "materialId": material_id,
                "name": titles.get(material_id, ""),
                "kind": "live_video",
                "kindLabel": "直播视频素材",
                "cost": 0.0,
                "payOrderCount": 0.0,
                "settleOrderCount": 0.0,
                "settleAmount": 0.0,
                "gmv": 0.0,
                "reportMatched": False,
            },
        )
    if include_screen:
        agg.setdefault(
            "LIVE_SCREEN",
            {
                "materialId": "LIVE_SCREEN",
                "name": "直播间画面",
                "kind": "live_screen",
                "kindLabel": "直播间画面",
                "cost": 0.0,
                "payOrderCount": 0.0,
                "settleOrderCount": 0.0,
                "settleAmount": 0.0,
                "gmv": 0.0,
                "reportMatched": False,
            },
        )

    out = []
    for row in agg.values():
        settle_amount = round(row["settleAmount"], 2)
        out.append(
            {
                "materialId": row["materialId"],
                "name": row["name"] or ("直播间画面" if row["kind"] == "live_screen" else ""),
                "kind": row["kind"],
                "kindLabel": row["kindLabel"],
                "cost": round(row["cost"], 2),
                "payOrderCount": int(row["payOrderCount"]),
                "settleOrderCount": int(row["settleOrderCount"]),
                "settleAmount": settle_amount,
                "gmv": round(row["gmv"], 2),
                "roi": _ratio(settle_amount, row["cost"]),
                "hasDeal": int(row["settleOrderCount"]) > 0 or settle_amount > 0,
                "reportMatched": row["reportMatched"],
                "materialApproximate": True,
            }
        )
    return sorted(out, key=lambda x: (-x["cost"], -x["settleAmount"]))


def _task_item(
    raw: dict,
    rows_by_source: dict[str, list[dict]],
    screen_material_id: str = "",
    attribution: dict | None = None,
) -> dict:
    """单个调控任务的统一视图（任务级指标 + 素材级口径）。

    「调控中任务」与「可恢复任务」共用本函数，保证同一任务在两个入口字段与数值一致。
    screen_material_id = 该计划唯一的直播画面素材 ID（LIVE_ROOM），由调用方按计划查询后传入。
    """
    metrics = raw.get("metrics") or {}
    cost = _task_metric(metrics, "cost")
    settle_amount = _task_metric(metrics, "settleAmount")
    settle_orders = _task_metric(metrics, "settleOrderCount")
    roi = _task_metric(metrics, "roi")
    # 控成本/控ROI 追投（直播侧）创建时不传时长，属于长期投放：
    # control_task/list 返回的 duration 只是固定占位值，不能用 create_time + duration 推算结束时间
    is_long_term = (
        raw.get("scene") == "MATERIAL_ADD_BUDGET"
        and raw.get("smartBidType") == "SMART_BID_CUSTOM"
    )
    start, end = _task_window(raw, long_term=is_long_term)
    screen_material_id = str(screen_material_id or "")
    materials = _task_materials_approx(
        rows_by_source,
        raw,
        start,
        end,
        raw.get("materialTitles"),
        screen_material_id=screen_material_id,
    )
    # 单素材任务：任务消耗 100% 只能归到这个素材，直接对齐任务级数值，
    # 不再用「素材整体消耗」近似（素材可能同时在主计划里跑，必然大于任务消耗）。
    task_material_ids = sorted(
        {str(item) for item in (raw.get("materialIds") or []) if str(item)}
    )
    # 每个直播计划的直播画面素材 ID 有且只有一个（LIVE_ROOM 素材，plan_screen_material_id）。
    # 画面追投只认 ID：任务素材里包含该 ID 才算，不靠任务名/素材名猜测；
    # 取不到计划画面素材 ID 时，回退素材来源标记 live_screen（报表 data_topic，不是名称推断）。
    is_room_material = (
        screen_material_id in task_material_ids
        if screen_material_id
        else any(material["kind"] == "live_screen" for material in materials)
    )
    if len(task_material_ids) == 1 and cost is not None:
        target_id = (
            "LIVE_SCREEN"
            if screen_material_id and screen_material_id == task_material_ids[0]
            else task_material_ids[0]
        )
        for material in materials:
            if material["materialId"] != target_id:
                continue
            material.update(
                {
                    "cost": round(cost, 2),
                    "payOrderCount": int(_task_metric(metrics, "payOrderCount") or 0),
                    "gmv": round(_task_metric(metrics, "gmv") or 0, 2),
                    "settleOrderCount": int(settle_orders or 0),
                    "settleAmount": round(settle_amount or 0, 2),
                    "roi": round(roi, 4)
                    if roi is not None
                    else _ratio(settle_amount or 0, cost or 0),
                    "hasDeal": (settle_orders or 0) > 0 or (settle_amount or 0) > 0,
                    "reportMatched": True,
                    "materialApproximate": False,
                    "alignedToTask": True,
                }
            )
            break
    _attach_attribution(materials, attribution, str(raw.get("taskId") or ""))
    has_deal = (settle_orders or 0) > 0 or (settle_amount or 0) > 0
    return {
        "taskId": raw.get("taskId"),
        "name": raw.get("name") or "",
        "adId": raw.get("adId") or "",
        "scene": raw.get("scene"),
        "sceneLabel": raw.get("sceneLabel"),
        "status": raw.get("status"),
        "statusLabel": raw.get("statusLabel"),
        "statusType": raw.get("statusType"),
        "active": raw.get("active"),
        "budget": raw.get("budget"),
        "bid": raw.get("bid"),
        "roi2Goal": raw.get("roi2Goal"),
        "smartBidType": raw.get("smartBidType"),
        # 编辑面板靠这两个字段判断控成本目标是「净成交ROI」还是「成交出价」，
        # 面板快照被编辑面板复用时必须带上，否则会判错目标类型
        "externalActionName": raw.get("externalActionName") or "",
        "deepExternalActionName": raw.get("deepExternalActionName") or "",
        "isLongTerm": is_long_term,
        "durationHours": raw.get("durationHours"),
        "createTime": raw.get("createTime"),
        "windowStart": start.strftime("%Y-%m-%d %H:%M:%S") if start else None,
        "windowEnd": None
        if is_long_term
        else (end.strftime("%Y-%m-%d %H:%M:%S") if end else None),
        "cost": round(cost, 2) if cost is not None else None,
        "payOrderCount": int(_task_metric(metrics, "payOrderCount") or 0),
        "gmv": round(_task_metric(metrics, "gmv") or 0, 2),
        "settleOrderCount": int(settle_orders or 0),
        "settleAmount": round(settle_amount or 0, 2),
        "refundAmount": round(_task_metric(metrics, "refundAmount") or 0, 2),
        "roi": round(roi, 4)
        if roi is not None
        else _ratio(settle_amount or 0, cost or 0),
        "hasDeal": has_deal,
        "materialCount": len(materials),
        # 编辑面板的素材清单以 materialIds 为准；面板快照被复用时必须一并带上
        "materialIds": task_material_ids,
        "materials": materials,
        # 素材类型为直播间画面的追投任务：前端据此显示头像 +「直播间画面追投」。
        # screenMaterialId = 该计划唯一的直播画面素材 ID，前端用它识别编辑态素材行。
        "screenMaterialId": screen_material_id,
        "isRoomMaterial": is_room_material,
        "materialApproximate": not (
            len(materials) == 1 and materials[0].get("alignedToTask")
        ),
    }


def _control_task_details(
    db, advertiser_id: str, plan_id: str = "", force: bool = False
) -> dict:
    """面板读路径：同账户并发合并为一次回源（single-flight）。

    第二个并发请求拿到锁后会重读 5 分钟快照，直接复用第一个刚写好的结果，
    不再各打一轮 control_task/list。
    """
    lock = singleflight.lock_for(f"live-board:tasks:{advertiser_id}")
    if not lock.acquire(timeout=CONTROL_TASK_PANEL_WAIT_BUDGET_SECONDS):
        # 等锁超预算：再给 5 秒轮询快照，等第一个请求把结果写进来，避免并发直接报错
        deadline = time.time() + 5
        while time.time() < deadline:
            entry = _TASK_DETAIL_CACHE.get(advertiser_id)
            if entry and entry.get("value"):
                value = dict(entry["value"])
                value["cacheHit"] = True
                value["cacheAgeSeconds"] = int(time.time() - entry["at"])
                return value
            time.sleep(0.25)
        stale = _stale_task_detail(
            advertiser_id, "同一账户的面板请求正在回源，先展示上次成功结果"
        )
        if stale is not None:
            return stale
        return {
            "available": False,
            "reason": "同一账户的面板请求正在回源，请稍后重试",
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }
    try:
        return _build_control_task_details(db, advertiser_id, plan_id, force)
    finally:
        lock.release()


def _build_control_task_details(
    db, advertiser_id: str, plan_id: str = "", force: bool = False
) -> dict:
    """在投调控任务 + 任务级调控指标 + 素材级近似归属（缓存 5 分钟）。

    force=True 时跳过缓存读取强制回源（页面「刷新」按钮用），拉取成功后仍写回缓存。
    """
    now = time.time()
    cached = _TASK_DETAIL_CACHE.get(advertiser_id)
    # 连点「刷新」：距上次回源不足 20 秒直接复用快照，不去打 control_task/list
    if force and cached and 0 <= now - cached["at"] < CONTROL_TASK_FORCE_MIN_INTERVAL_SECONDS:
        value = dict(cached["value"])
        value["cacheHit"] = True
        value["cacheAgeSeconds"] = int(now - cached["at"])
        value["refreshThrottled"] = True
        value["refreshNotice"] = (
            f"距上次回源仅 {int(now - cached['at'])} 秒，本次直接复用快照"
        )
        return value
    if not force and cached and now - cached["at"] < CONTROL_TASK_DETAIL_TTL_SECONDS:
        # 缓存命中时保留原始 generatedAt，并把命中状态与缓存年龄带给前端
        value = dict(cached["value"])
        value["cacheHit"] = True
        value["cacheAgeSeconds"] = int(now - cached["at"])
        return value

    if str(settings.data_source).lower() != "qianchuan":
        value = {
            "available": False,
            "reason": "当前为 mock 数据源，没有真实调控任务",
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }
        _TASK_DETAIL_CACHE[advertiser_id] = {"at": now, "value": value}
        return value

    token = material_board_service._access_token(db)
    if not token:
        return {
            "available": False,
            "reason": "缺少千川 access_token，无法查调控任务",
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }

    # control_task/list 只能按 ad_id 查：先取该账户今日全部直播全域计划，再逐个聚合。
    # 账户主计划已知时并行发起它的任务请求（与计划列表并行），
    # 「一个抖音号一条直播主计划」的常见场景省掉一次串行往返。
    source = get_metrics_source(db)
    if not hasattr(source, "fetch_control_tasks_with_metrics"):
        return {
            "available": False,
            "reason": "当前数据源不支持带指标调控任务",
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }

    budget = CONTROL_TASK_PANEL_WAIT_BUDGET_SECONDS
    # 上游已经在 40100 长冷却里时不要发起回源：直接出上次结果（标明时间），
    # 否则请求线程会一直等到冷却结束，把前端 30 秒超时打满。
    cooling = _panel_cooldown_remaining()
    if cooling > budget:
        stale = _stale_task_detail(
            advertiser_id, f"千川接口冷却中（约 {int(cooling)} 秒），展示上次成功结果"
        )
        if stale is not None:
            return stale
        return {
            "available": False,
            "reason": f"千川接口限流冷却中（约 {int(cooling)} 秒），请稍后重试",
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }
    # 预算是「整轮面板请求」的总预算：既有阶段共用剩余时间，避免每段各自等 15 秒
    deadline = time.monotonic() + budget

    def _remaining_budget() -> float:
        return max(0.0, deadline - time.monotonic())

    # 统计窗口显式写死并随结果返回：任务级 *_assist 与素材小时行都按这个窗口查，
    # 禁止依赖接口默认的「今日」，否则和后台对不上时无法定位。
    window_start_dt = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    window_end_dt = window_start_dt + timedelta(days=1) - timedelta(seconds=1)
    cost_window_start = window_start_dt.strftime("%Y-%m-%d %H:%M:%S")
    cost_window_end = window_end_dt.strftime("%Y-%m-%d %H:%M:%S")

    def _pull_tasks(ad_id: str) -> tuple[list[dict], str]:
        result = source.fetch_control_tasks_with_metrics(
            advertiser_id,
            ad_id,
            "LIVE_PROM_GOODS",
            max_wait=_remaining_budget(),
            start_time=cost_window_start,
            end_time=cost_window_end,
        )
        if result.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
            return [], result.get("message") or f"计划 {ad_id} 调控任务拉取失败"
        # EMPTY 也可能是「冷却中查不了」：不能当成「该计划没有任务」静默吞掉
        if result.get("status") == SourceStatus.EMPTY and _is_cooldown_error(
            result.get("message")
        ):
            return [], result.get("message")
        items = []
        for item in (result.get("data") or {}).get("items") or []:
            item["adId"] = ad_id
            items.append(item)
        return items, ""

    started = time.perf_counter()
    timings: dict[str, int] = {}

    # 素材行的收敛起点只依赖本场开播时间 / 自然日，先算好：
    # 后续与大屏本场、5 分钟快照共用同一个起点，缓存命中率最高。
    day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    base_since = day_start
    session = live_status_service.resolve_session(db, advertiser_id)
    session_start = material_board_service._utc_iso_to_local(session.get("startAt"))
    if session_start is not None:
        # min()：非跨天时本场起点晚于今日 00:00，保持原收敛点不变
        base_since = min(day_start, session_start.replace(minute=0, second=0, microsecond=0))

    plan_result: tuple[list[dict], str] | None = None
    with ThreadPoolExecutor(max_workers=2) as pool:
        ad_future = pool.submit(
            material_board_service._ad_ids,
            advertiser_id,
            token,
            max_wait=_remaining_budget(),
        )
        plan_future = pool.submit(_pull_tasks, plan_id) if plan_id else None
        ads, ad_error = ad_future.result()
        if plan_future is not None:
            plan_result = plan_future.result()

    if not ads and plan_id:
        # 计划列表没取到（冷却中）时，不要只查主计划就当作完整结果：
        # 有上次成功结果就先出上次结果，避免面板悄悄漏掉其它计划的任务。
        if _is_cooldown_error(ad_error):
            stale = _stale_task_detail(advertiser_id, "千川接口冷却中，展示上次成功结果")
            if stale is not None:
                return stale
        ads = [plan_id]
    if not ads:
        if _is_cooldown_error(ad_error):
            stale = _stale_task_detail(
                advertiser_id, "千川接口冷却中，展示上次成功结果"
            )
            if stale is not None:
                return stale
        value = {
            "available": False,
            "reason": ad_error or "账户没有今日直播全域计划",
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }
        # 冷却/限流是暂时状态，不能写进 5 分钟缓存，否则恢复后页面还要再等一轮
        if not _is_cooldown_error(value["reason"]):
            _TASK_DETAIL_CACHE[advertiser_id] = {"at": now, "value": value}
        return value

    raw_items: list[dict] = []
    errors: list[str] = []
    fetched: set[str] = set()
    # 并行结果只在主计划确实属于今日直播计划时采用，否则丢弃，
    # 保持原来「以计划列表为准、列表为空才回退主计划」的口径。
    if plan_result is not None and plan_id in ads:
        items, error = plan_result
        fetched.add(plan_id)
        if error:
            errors.append(error)
        raw_items.extend(items)
    pending = [ad_id for ad_id in ads if ad_id not in fetched]
    if pending:
        # 多计划账户并行拉取（最多 2 路，避免瞬时并发过大触发 40100）
        with ThreadPoolExecutor(max_workers=min(2, len(pending))) as pool:
            for pulled_items, error in pool.map(_pull_tasks, pending):
                if error:
                    errors.append(error)
                    continue
                raw_items.extend(pulled_items)
    if not raw_items and errors:
        if any(_is_cooldown_error(item) for item in errors):
            stale = _stale_task_detail(
                advertiser_id, "千川接口冷却中，展示上次成功结果"
            )
            if stale is not None:
                return stale
        return {
            "available": False,
            "reason": "；".join(dict.fromkeys(errors)),
            "items": [],
            "activeCount": 0,
            "materialCount": 0,
        }

    timings["planAndTasksMs"] = int((time.perf_counter() - started) * 1000)
    rows_started = time.perf_counter()
    # 素材行只取直播来源（任务素材近似只用 live_video / live_screen），
    # 起点取「任务最早创建时间所在整点」，并按自然日 00:00 / 本场起点收敛。
    # 只有多素材任务需要素材级近似：单素材任务直接对齐任务级指标，
    # 一键起量没有素材明细，都不必为一个板块去翻整份素材日报。
    rows_by_source: dict[str, list[dict]] = {}
    rows_since = None
    for raw in raw_items:
        try:
            created = datetime.strptime(
                str(raw.get("createTime") or ""), "%Y-%m-%d %H:%M:%S"
            ).replace(minute=0, second=0, microsecond=0)
        except ValueError:
            continue
        if rows_since is None or created < rows_since:
            rows_since = created
    if rows_since is None or rows_since < base_since:
        rows_since = base_since
    # 平台时间与本地时钟偶有偏差，起点不晚于当前整点，避免 start > end 拉空
    rows_since = min(rows_since, datetime.now().replace(minute=0, second=0, microsecond=0))
    needs_material_rows = any(_needs_material_rows(raw) for raw in raw_items)
    if needs_material_rows:
        rows_by_source = material_board_service.day_rows(
            db,
            advertiser_id,
            sources=material_board_service.LIVE_DAY_SOURCES,
            since=rows_since,
            max_wait=_remaining_budget(),
        )
    timings["materialRowsMs"] = int((time.perf_counter() - rows_started) * 1000)
    # 口径：只按 task_status=PROCESSING 筛，不再限制创建时间。
    # 控成本追投是长期投放（duration 为 87672 这类占位值），创建时间可能很多天前，
    # 按创建时间截断会把仍在投的任务漏掉。

    material_ids: set[str] = set()
    items = []
    # 画面追投判定必须用计划级 LIVE_ROOM 素材 ID（room_info.material_id 不是它）。
    # 按计划缓存 10 分钟；多计划时并行查询（最多 2 路）。
    screen_started = time.perf_counter()
    screen_by_ad: dict[str, str] = {}
    screen_ads = sorted({str(raw.get("adId") or "") for raw in raw_items if raw.get("adId")})
    if screen_ads:
        with ThreadPoolExecutor(max_workers=min(2, len(screen_ads))) as pool:
            screen_values = list(
                pool.map(
                    lambda ad: plan_screen_material_id(
                        db, advertiser_id, ad, source=source, max_wait=_remaining_budget()
                    ),
                    screen_ads,
                )
            )
        screen_by_ad = dict(zip(screen_ads, screen_values))
    timings["screenMaterialMs"] = int((time.perf_counter() - screen_started) * 1000)

    attribution: dict
    if raw_items:
        attribution_started = time.perf_counter()
        try:
            try:
                attribution = _cost_attribution(
                    db,
                    advertiser_id,
                    plan_id,
                    raw_items,
                    cost_window_start,
                    cost_window_end,
                    _remaining_budget(),
                )
            except AttributionDriftError as drift_exc:
                # 超出千分之五容差：只重试一次，且必须有剩余预算。
                if _remaining_budget() > 1:
                    refreshed: list[dict] = []
                    refresh_errors: list[str] = []
                    with ThreadPoolExecutor(max_workers=min(2, len(ads))) as pool:
                        for pulled_items, error in pool.map(_pull_tasks, ads):
                            if error:
                                refresh_errors.append(error)
                            else:
                                refreshed.extend(pulled_items)
                    if not refresh_errors and refreshed:
                        raw_items = refreshed
                        attribution = _cost_attribution(
                            db,
                            advertiser_id,
                            plan_id,
                            raw_items,
                            cost_window_start,
                            cost_window_end,
                            _remaining_budget(),
                        )
                    else:
                        raise drift_exc
                else:
                    raise drift_exc
        except AttributionDriftError as exc:
            # 重试后仍超容差：不抛错、不整块不可用，保留任务级指标并明确标注差额。
            attribution = {
                "available": True,
                "degraded": True,
                "windowStart": cost_window_start,
                "windowEnd": cost_window_end,
                "collectedAt": utcnow().isoformat(timespec="seconds") + "Z",
                "reason": str(exc),
                "warnings": [{"type": "drift_exceeded", "message": str(exc)}],
                "checks": {},
                "cells": {},
                "cycles": [],
                "totals": {},
                "note": (
                    "两侧消耗差额超出千分之五容差，任务内素材消耗暂不展示，"
                    "避免用未闭合数据误导；任务级指标仍为实时值，请以千川后台为准。"
                ),
            }
        except CostAttributionError as exc:
            # 结构性取数问题：明确标不可用，不用近似值冒充任务内消耗
            attribution = {
                "available": False,
                "windowStart": cost_window_start,
                "windowEnd": cost_window_end,
                "collectedAt": utcnow().isoformat(timespec="seconds") + "Z",
                "reason": str(exc),
                "checks": {},
                "cells": {},
            }
        timings["costAttributionMs"] = int(
            (time.perf_counter() - attribution_started) * 1000
        )
    else:
        attribution = {
            "available": True,
            "windowStart": cost_window_start,
            "windowEnd": cost_window_end,
            "cells": {},
            "checks": {},
            "note": "窗口内没有在投调控任务。",
        }

    if not attribution.get("collectedAt"):
        attribution["collectedAt"] = utcnow().isoformat(timespec="seconds") + "Z"

    items = []
    for raw in raw_items:
        item = _task_item(
            raw,
            rows_by_source,
            screen_by_ad.get(str(raw.get("adId") or ""), ""),
            attribution=attribution,
        )
        material_ids.update(material["materialId"] for material in item["materials"])
        items.append(item)

    items.sort(key=lambda x: (not x.get("hasDeal", False), -(x.get("cost") or 0)))
    timings["totalMs"] = int((time.perf_counter() - started) * 1000)
    value = {
        "available": True,
        "reason": "；".join(dict.fromkeys(errors)),
        "generatedAt": utcnow().isoformat(timespec="seconds"),
        "cacheHit": False,
        "cacheAgeSeconds": 0,
        "activeCount": len(items),
        "materialCount": len(material_ids),
        "stats": {
            "planCount": len(ads),
            "sceneCount": 2,
            "requestCount": 1 + len(ads) * 2,
            "materialRowsFetched": needs_material_rows,
            "cacheTtlSeconds": CONTROL_TASK_DETAIL_TTL_SECONDS,
            "timingsMs": dict(timings),
        },
        "items": items,
        "costWindow": {
            "start": cost_window_start,
            "end": cost_window_end,
            "date": cost_window_start[:10],
            "timezone": "Asia/Shanghai",
        },
        "costAttribution": attribution,
        "notes": {
            "scope": "只列 task_status=PROCESSING（调控中）的任务，不限创建时间：长期在投的控成本追投同样会列出。两个 scene（素材追投 / 一键起量）都查，暂停/结束/删除等非投放态不展开。",
            "requestBudget": f"一轮请求 ≈ 1 次计划列表 + 计划数 × 2 个 scene（只查 PROCESSING，通常每个 scene 1 页）= 本账户 {1 + len(ads) * 2} 次；两个 scene 并发查询。素材级明细只在存在多素材任务时额外拉取，并复用当日行缓存；任务内消耗归属额外按窗口内出现消耗的小时逐小时查 control_task/list，并复用当日行缓存；结果缓存 {CONTROL_TASK_DETAIL_TTL_SECONDS // 60} 分钟，仅点开二级页时触发，不参与 60 秒状态探测和 5 分钟快照轮询。撞到 40100 限流按 3 秒退避重试（最多 3 次）。",
            "taskMetrics": f"任务级指标来自 control_task/list 的 *_assist 字段，查询窗口显式写死为 {cost_window_start} ~ {cost_window_end}（随响应 costWindow 返回）：消耗=stat_cost_for_roi2_assist（调控消耗）；成交单数=total_pay_order_count_for_roi2_assist（调控成交订单数，支付口径、未去退）；成交金额=total_pay_order_gmv_include_coupon_for_roi2_assist（调控整体成交金额，含优惠券、未去退）；ROI=total_prepay_and_pay_settle_roi2_1h_assist（调控净成交ROI，1h 归因、去退）；退款金额=total_refund_order_gmv_for_roi2_1h_all_assist（调控1小时内退款金额）。",
            "caliber": "列口径：任务行「净成交ROI」为 1h 去退口径，「整体成交单数/整体成交金额」为支付口径（未去退、金额含券）。展开素材行「净成交单数/净成交金额/净成交ROI」均为 1h 去退口径；「本任务调控消耗」按小时二部图拆分，精确值来自叶子剥离，2-core 环内只给区间，不做点估计。",
            "costAttribution": "任务内调控消耗：以小时为单位建「调控任务 × 素材」二部图，行和=该任务该小时的追投消耗（control_task/list 的 stat_cost_for_roi2_assist 按显式小时窗口查，逐小时相加=日值），列和=该素材该小时的追投消耗（OVERALL_ROI_LIVE_MATERIAL_VIDEO 的 additional_delivery_stat_cost_for_roi2_assist，按 material_id in (...) 过滤）。无环部分用叶子剥离得精确值；剩余 2-core 只给可行区间并标注不可唯一拆分及环消耗占比。16 位直播间画面素材归为画面类，消耗落到「直播间画面」一行，用 OVERALL_ROI_LIVE_MATERIAL_LIVE 合计做账户级交叉校验（该主题不支持 ad_id 过滤，不能按计划对齐）。两侧闭合校验不通过时整块标不可用并返回原因和日期，不用估算值冒充。",
            "roiGoal": "「综合营销ROI目标」取 control_task/list 的 roi2_goal：仅控ROI追投任务返回数值；控成本追投只返回 bid、放量追投与一键起量的 roi2_goal 为 null，均显示「—」。不使用支付ROI目标字段。",
            "boostType": "「追投方式」按 scene + smart_bid_type 细分：scene=SMART_BOOST 为一键起量；scene=MATERIAL_ADD_BUDGET 且 smart_bid_type=SMART_BID_CUSTOM（有 bid 或 roi2_goal）为控本追投，其余为放量追投。",
            "bid": "「出价」取 control_task/list 的 bid：仅控成本追投返回，放量追投与一键起量为 null，显示「—」。",
            "materialApprox": "素材级「任务内」归属开放接口不提供（control_task/list 的 material_list 只有素材 ID，没有指标）。这里按任务创建（开始调控）→ 当前时刻的任务时间窗，把该素材在直播视频素材/直播间画面报表里与窗口有交集的小时桶整桶汇总：整体消耗=stat_cost_for_overall_roi2；净成交单数=total_order_settle_count_for_roi2_1h；净成交金额=total_order_settle_amount_for_roi2_1h；净成交ROI=净成交金额÷整体消耗。接口同时返回的整体成交单数/金额（total_pay_order_count_for_roi2 / total_pay_order_gmv_include_coupon_for_roi2）本板块未展示。得到的是「整条素材在该时间窗内的数据」，包含它同时在主计划、其他任务里的投放，不是任务专属归属，属于近似口径；批量调控与直播大屏共用本口径。",
            "window": "任务时间窗 = 任务创建时间 → 当前时刻（固定时长任务不超过创建时间 + 调控时长）；控成本 / 控ROI 追投（smart_bid_type=SMART_BID_CUSTOM）为长期投放，创建时不传时长，接口返回的 duration 是固定占位值，不推算也不展示预计结束时间。小时桶只有整点边界，与窗口有交集即整桶计入，因此首尾小时会偏大。",
            "zero": "「无成交」判定 = 任务/素材的 1h 净成交单数为 0 且 1h 净成交金额为 0（ROI 为 0 或空同样标注）。",
        },
    }
    # 面板结果与「展开任务」共用同一份数据：按 ad 摊平写入编辑面板任务快照缓存，
    # 这样 5 分钟内展开任意任务都是缓存命中，不再重复 control_task/list 六连查。
    # 只在没有分段失败时写入，避免把不完整列表当成完整快照（会把任务误判成不存在）。
    if not errors:
        items_by_ad: dict[str, list[dict]] = {}
        for item in items:
            item_ad = str(item.get("adId") or "")
            if item_ad:
                items_by_ad.setdefault(item_ad, []).append(item)
        for item_ad, ad_items in items_by_ad.items():
            cache_task_items(
                task_items_cache_key(advertiser_id, item_ad, True, False),
                ad_items,
                value["generatedAt"],
            )

    _TASK_DETAIL_CACHE[advertiser_id] = {"at": now, "value": value}
    return value


def _sum_rows(rows: list[dict]) -> dict:
    return {
        "cost": round(sum(item["cost"] for item in rows), 2),
        "settleAmount": round(sum(item["settleAmount"] for item in rows), 2),
        "settleOrderCount": sum(item["settleOrderCount"] for item in rows),
        "gmv": round(sum(item["gmv"] for item in rows), 2),
        "refundAmount": round(sum(item["refundAmount"] for item in rows), 2),
        "refundOrderCount": sum(item["refundOrderCount"] for item in rows),
        "payOrderCount": sum(item["payOrderCount"] for item in rows),
    }


def _ratio(numerator: float, denominator: float) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def _rank_materials(rows: list[dict], sort: str) -> list[dict]:
    """素材排序：按 ROI 时把「消耗过低」的行放到末尾，避免 0.1 元消耗的偶发成交冒充高 ROI。"""
    if sort != "roi":
        return material_board_service._sort_rows(rows, sort)
    qualified = [item for item in rows if item["cost"] >= ROI_MIN_COST]
    low_sample = [item for item in rows if item["cost"] < ROI_MIN_COST]
    return material_board_service._sort_rows(qualified, "roi") + material_board_service._sort_rows(
        low_sample, "cost"
    )


def _session_totals(db, advertiser_id: str, window_start: datetime | None) -> dict | None:
    """本场账户级汇总：直播全域 OVERALL_ROI_LIVE_AWEME，时间窗 = 开播所在整点 → 现在。

    千川直播大屏「整场直播」的消耗 / 1 小时净成交 / 整体成交都按整点小时桶累计，
    所以这里也把本场起点向下取整到小时；素材行求和会漏掉开播所在的小时桶，
    且「直播间画面」行的整体成交金额会被放大，不能作为本场总量。
    """
    if window_start is None:
        return None
    now = datetime.now()
    key = f"{advertiser_id}:{window_start:%Y-%m-%d %H}"
    cached = _SESSION_TOTALS_CACHE.get(key)
    if cached and (now - cached["at"]).total_seconds() < cached["ttl"]:
        return cached["value"]
    token = material_board_service._access_token(db)
    if not token:
        return None
    totals, error = live_snapshot_service.account_totals_since(
        advertiser_id, token, window_start, now
    )
    if totals is None:
        # 失败也缓存：无数据用短 TTL，接口报错用长 TTL，避免每个页面轮询都重打上游
        if error == live_snapshot_service.ACCOUNT_TOTALS_EMPTY:
            ttl = SESSION_TOTALS_EMPTY_TTL_SECONDS
            logger.info("账户 %s 本场暂无汇总数据，%s 秒内不重复拉取", advertiser_id, ttl)
        else:
            ttl = SESSION_TOTALS_ERROR_TTL_SECONDS
            logger.warning(
                "账户 %s 本场汇总拉取失败：%s（%s 秒内不重复拉取）", advertiser_id, error, ttl
            )
        _SESSION_TOTALS_CACHE[key] = {"at": now, "ttl": ttl, "value": None}
        return None
    value = {"totals": totals, "error": error, "fetchedAt": now}
    _SESSION_TOTALS_CACHE[key] = {
        "at": now,
        "ttl": SESSION_TOTALS_TTL_SECONDS,
        "value": value,
    }
    return value


def _session_new_materials(
    db,
    advertiser_id: str,
    window_start: datetime | None,
    status_flags: dict[str, dict] | None = None,
) -> dict:
    """当天新增素材：全域素材池口径（含未加入投放），按入池时间统计。

    入池时间 pool_joined_at 只采信平台可核对的时间（报表 material_create_time_v2 /
    素材库 create_time），不用本地观测时间兜底；窗口为北京时间当天 00:00 起。
    平台未给创建时间的素材保持未知，不计入并单独提示。
    """
    return material_pool_service.new_materials(db, advertiser_id, window_start, status_flags)


STATUS_START_BASES = (
    "status_change",
    "platform_detail",
    "platform_modify_time",
    "gap_fallback_day_start",
)


def _live_start_basis_label(live_start_basis: str, basis: str) -> str:
    """开播时间来源标签：平台 detail 优先，其余沿用原口径名称。"""
    if live_start_basis == "screen_confirmed":
        return "大屏核对值"
    if live_start_basis == "platform_detail":
        return "平台实际开播"
    if basis == "status_change":
        return "状态变更为准"
    if basis == "platform_modify_time":
        return "观测缺口·平台时间近似"
    if basis == "gap_fallback_day_start":
        return "观测缺口·今日00:00兜底"
    if basis == "estimated_hour_bucket":
        return "小时桶推定"
    return "未知"


def _status_window_start(session: dict) -> datetime | None:
    """状态口径能直接确定本场窗口起点时，提前算出来给并发任务用。

    与 get_material_rank 内部的 since 同口径：startAt 已按北京日切裁剪，
    这里只做 UTC→本地与向下取整到小时。
    """
    if session.get("startBasis") not in STATUS_START_BASES:
        return None
    start_local = material_board_service._utc_iso_to_local(session.get("startAt"))
    if start_local is None:
        return None
    return start_local.replace(minute=0, second=0, microsecond=0)


def _screen_status(rank: dict) -> dict:
    """素材 payload → 画面来源状态（大屏卡片与刷新提示共用）。

    available=False 表示平台本次没有返回画面数据（如 code=40000 下游依赖错误），
    前端必须按「—/无数据」展示；rowCount=0 且 available=True 表示本场没有画面消耗行。
    冷却中时 degraded=True + cooldownUntil，前端可提示「降级中，稍后自动恢复」。
    """
    available = rank.get("screenAvailable", True) is not False
    cooldown_until = str(rank.get("screenCooldownUntil") or "")
    return {
        "available": available,
        "error": rank.get("screenError") or "",
        "rowCount": rank.get("screenRowCount") or 0,
        # 降级标记：画面来源被冷却跳过，不是「本场没有画面」
        "degraded": bool(cooldown_until) and not available,
        "cooldownUntil": cooldown_until,
        "nextRetryAt": cooldown_until,
    }


def _build_room(
    db,
    account: Advertiser,
    material_sort: str = "cost",
    material_limit: int = DEFAULT_MATERIAL_LIMIT,
    stagger_seconds: float = 0.0,
) -> dict:
    """构建单个直播间卡片；stagger_seconds 用于多房间冷启动错峰发车。"""
    if stagger_seconds > 0:
        time.sleep(stagger_seconds)
    room_started = time.perf_counter()
    # 分段耗时：状态解析 / 素材报表 / 任务 / 账户汇总 / 素材池 / 聚合
    stage_seconds: dict[str, float] = {}
    missing: dict[str, str] = {}
    errors: list[str] = []

    status_started = time.perf_counter()
    session = live_status_service.resolve_session(db, account.advertiser_id)
    stage_seconds["status"] = time.perf_counter() - status_started
    advertiser_id = account.advertiser_id
    plan_id = str(account.delivery_plan_id or "")
    # 素材报表 / 本场账户汇总 / 调控任务三者互不依赖，并发执行（各自独立 DB 会话）。
    # 状态口径可用时账户汇总的时间窗可提前确定；否则等素材结果回来后再串行补一次。
    prelim_window_start = _status_window_start(session)

    def _load_materials():
        started = time.perf_counter()
        thread_db = SessionLocal()
        try:
            return material_board_service.get_session_payload(
                thread_db, advertiser_id, LIVE_MATERIAL_SOURCES
            )
        finally:
            stage_seconds["materials"] = time.perf_counter() - started
            thread_db.close()

    def _load_tasks():
        started = time.perf_counter()
        thread_db = SessionLocal()
        try:
            return _control_tasks(thread_db, advertiser_id, plan_id)
        finally:
            stage_seconds["tasks"] = time.perf_counter() - started
            thread_db.close()

    def _load_totals(window_start):
        started = time.perf_counter()
        thread_db = SessionLocal()
        try:
            return _session_totals(thread_db, advertiser_id, window_start)
        finally:
            stage_seconds["totals"] = time.perf_counter() - started
            thread_db.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        future_materials = pool.submit(_load_materials)
        future_tasks = pool.submit(_load_tasks)
        future_totals = (
            pool.submit(_load_totals, prelim_window_start)
            if prelim_window_start is not None
            else None
        )
        all_rows, rank = future_materials.result()
        tasks = future_tasks.result()
        prefetched_totals = future_totals.result() if future_totals else None

    if rank.get("error"):
        errors.append(rank["error"])

    # 本场起点：状态变更为事实口径，历史不足用小时桶推定（rank 内部已判定）
    basis = rank.get("sessionStartBasis") or session.get("startBasis") or "none"
    # start_local 是本场统计窗口起点（跨天时即昨日真实开播整点，不再按自然日裁剪），
    # 展示用的“开播时间”另取 sessionStartOriginalAt，不能用窗口起点冒充开播时间。
    start_local = rank.get("sessionStartTime") or ""
    cross_day = bool(session.get("crossDay") or rank.get("sessionCrossDay"))
    start_utc = None
    if basis in (
        "status_change",
        "platform_detail",
        "platform_modify_time",
        "gap_fallback_day_start",
    ) and session.get("startAt"):
        live_start_at = (
            session.get("sessionStartOriginalAt") or session["startAt"]
            if cross_day
            else session["startAt"]
        )
        start_utc = session["startAt"]
        live_start_note = session.get(
            "note", "本场起点取状态首次转 DELIVERY_OK 的观测时间（精度 ±1 分钟）"
        )
    elif start_local:
        # 推定口径也给出机器可读时间，但 liveStartIsEstimate=true + basisLabel 标明是推定
        live_start_at = _local_to_utc_iso(start_local)
        live_start_note = rank.get("sessionNote") or "本场起点为小时桶推定"
    else:
        live_start_at = None
        live_start_note = rank.get("sessionNote") or "当日无消耗，无法确定本场起点"
        missing["liveStartAt"] = live_start_note

    # 开播时间展示校正：大屏值精确到秒（人工核对），优先展示；观测值保留在
    # liveStartObservedAtBeijing，并在说明里写清两者差异，不静默丢弃观测口径。
    observed_beijing = _beijing_text(live_start_at) if live_start_at else (start_local or None)
    # 跨天后 start_local 是真实开播日（昨日），人工核对值的日期键与此一致，可正常校正
    confirmed = _confirmed_start(account.advertiser_id, (start_local or "")[:10])
    delta_seconds = None
    if confirmed:
        confirmed_at = confirmed["at"]
        if observed_beijing:
            try:
                delta_seconds = int(
                    (
                        datetime.strptime(confirmed_at, "%Y-%m-%d %H:%M:%S")
                        - datetime.strptime(observed_beijing, "%Y-%m-%d %H:%M:%S")
                    ).total_seconds()
                )
            except ValueError:
                delta_seconds = None
        if delta_seconds is None or abs(delta_seconds) > CALIBRATION_MAX_DELTA_SECONDS:
            # 人工校对值不可信（多半填成了上一场的下播时间），丢弃，回到状态变更口径
            confirmed = None
            delta_seconds = None
    if confirmed:
        confirmed_at = confirmed["at"]
        live_start_at = _local_to_utc_iso(confirmed_at)
        live_start_source = confirmed.get("source") or "千川直播大屏开播时间"
        live_start_precision = "second"
        live_start_basis = "screen_confirmed"
        live_start_note = (
            f"开播时间按{live_start_source}校正为 {confirmed_at[11:]}（精确到秒）；"
            f"我们状态探测首次观测到投放中为 {observed_beijing or '—'}（间隔 60 秒，±1 分钟）"
            + (
                f"，大屏值比观测{'早' if delta_seconds < 0 else '晚'} {abs(delta_seconds)} 秒"
                if delta_seconds is not None
                else ""
            )
            + "。大屏口径是最近一次开播，观测口径是首次转投放，两者不互相替换。"
        )
    else:
        live_start_source = None
        live_start_precision = "minute" if basis == "status_change" else None
        live_start_basis = basis

    duration = session.get("liveDurationSeconds")
    if basis != "status_change" and start_local:
        # 推定口径的时长只能给近似值，并明确标注
        try:
            start_dt = datetime.strptime(start_local, "%Y-%m-%d %H:%M:%S")
            duration = max(int((datetime.now() - start_dt).total_seconds()), 0)
        except ValueError:
            duration = None
        if basis == "platform_modify_time":
            missing["liveDurationSeconds"] = (
                "本地观测缺口期间开播，起点用平台计划最后修改时间近似，已播时长为近似值"
            )
        elif basis == "gap_fallback_day_start":
            missing["liveDurationSeconds"] = (
                "本地观测缺口且平台时间不可用，起点按今日 00:00 兜底，已播时长为近似值"
            )
        else:
            missing["liveDurationSeconds"] = (
                "本场起点为小时桶推定，已播时长是近似值（按小时取整）"
            )

    totals = _sum_rows(all_rows)
    session_window_start = None
    if start_local:
        try:
            session_window_start = datetime.strptime(
                start_local, "%Y-%m-%d %H:%M:%S"
            ).replace(minute=0, second=0, microsecond=0)
        except ValueError:
            session_window_start = None
    # 全域素材池：已加入投放 / 未加入投放的状态映射（纯读库，不发上游请求）
    pool_flags = material_pool_service.flags(db, account.advertiser_id)
    pool_state = material_pool_service.state(db, account.advertiser_id)
    pool_started = time.perf_counter()
    new_material = _session_new_materials(
        db, account.advertiser_id, datetime.now().replace(hour=0, minute=0, second=0, microsecond=0), pool_flags
    )
    stage_seconds["pool"] = time.perf_counter() - pool_started
    new_material_note = "" if new_material["available"] else (
        "素材池尚未完成首次采集（5 分钟一轮），当天新增素材数暂按 0 计"
    )
    join_unknown_note = (
        f"另有 {new_material['unknownJoinCount']} 条已加入投放的素材入池时间未知"
        "（历史存量或平台未返回创建时间），不计入当天新增"
        if new_material.get("unknownJoinCount")
        else ""
    )
    # 并发预取的汇总只有在窗口与最终窗口一致时才可复用（推定口径拿不到提前量）
    if prelim_window_start is not None and prelim_window_start == session_window_start:
        session_account = prefetched_totals
    else:
        fallback_started = time.perf_counter()
        session_account = _session_totals(db, account.advertiser_id, session_window_start)
        stage_seconds["totals"] = stage_seconds.get("totals", 0.0) + (
            time.perf_counter() - fallback_started
        )

    if session_account:
        st = session_account["totals"]
        session_cost = round(st["cost"], 2)
        session_settle = round(st["settleAmount"], 2)
        session_settle_orders = st["settleOrderCount"]
        session_gmv = round(st["gmv"], 2)
        session_pay_orders = st["payOrderCount"]
        session_roi = _ratio(st["settleAmount"], st["cost"])
        # 综合成本 = 本场消耗 / 整体成交（支付）单数，两位截断交给前端 formatMoney
        session_composite_cost = _ratio(st["cost"], st["payOrderCount"])
        session_refund_rate = (
            round(st["refundAmount"] / st["gmv"] * 100, 2) if st["gmv"] else None
        )
        session_cost_basis = "live_session_account"
        session_gmv_basis = "live_session"
    else:
        # 账户级本场汇总拿不到时退回素材行求和，并在 missing 里讲清楚口径降级
        session_cost = totals["cost"] if rank.get("sessionAvailable") else None
        session_settle = totals["settleAmount"] if rank.get("sessionAvailable") else None
        session_settle_orders = (
            totals["settleOrderCount"] if rank.get("sessionAvailable") else None
        )
        session_gmv = None
        session_pay_orders = None
        session_roi = _ratio(totals["settleAmount"], totals["cost"]) if session_cost else None
        session_composite_cost = None
        session_refund_rate = None
        session_cost_basis = "material_sum"
        session_gmv_basis = "unavailable"
        missing["sessionGmv"] = "账户级本场汇总拉取失败，整体成交金额暂不可用"
        missing["sessionRefundRate"] = "账户级本场汇总拉取失败，退款率暂不可用"
    if session_cost is None:
        missing["sessionCost"] = rank.get("sessionNote") or "本场数据不可用"
    if session_gmv is not None and session_refund_rate is None:
        missing["sessionRefundRate"] = "本场整体成交金额为 0，退款率不可算"

    if not tasks.get("available"):
        missing["controlTaskCount"] = tasks.get("reason") or "调控任务不可用"

    # 5 分钟 / 1 小时：快照差分
    delta5 = live_snapshot_service.window_delta(db, account.advertiser_id, WINDOW_MINUTES)
    delta60 = live_snapshot_service.window_delta(db, account.advertiser_id, 60)
    account5 = delta5.get("account")
    account60 = delta60.get("account")
    if account5 is None:
        missing["last5mCost"] = delta5.get("reason") or "近 5 分钟快照不足"
    if account60 is None:
        missing["last1hSettleAmount"] = delta60.get("reason") or "近 1 小时快照不足"

    top_rows = _rank_materials(all_rows, material_sort)[:material_limit]
    five_map = delta5.get("materials") or {}
    top_materials = []
    for item in top_rows:
        boost_status, boost_label = _boost_state(item["materialId"], tasks)
        five = five_map.get(item["materialId"])
        pool_info = pool_flags.get(str(item["materialId"]))
        top_materials.append(
            {
                "materialId": item["materialId"],
                "name": item["name"] or ("未知素材" if item["unknownMaterial"] else item["materialId"]),
                "kind": item.get("kind"),
                "kindLabel": item.get("kindLabel"),
                "unknownMaterial": item.get("unknownMaterial"),
                "cost": round(item["cost"], 2),
                "settleAmount": round(item["settleAmount"], 2),
                "settleOrderCount": item["settleOrderCount"],
                "roi": round(item["roi"], 4),
                # ROI 0 = 本场没有 1h 净成交，不能当成高 ROI 素材，前端单独标注
                "roiAvailable": item["roi"] > 0,
                "roiLowSample": item["cost"] < ROI_MIN_COST,
                "refundRate": round(item["refundRate"], 2),
                "last5mCost": round(five["cost"], 2) if five else None,
                "boostStatus": boost_status,
                "boostLabel": boost_label,
                # 是否已加入全域投放：未加入的素材全域也会自动测并消耗，但不可调控
                "inPlan": pool_info["inPlan"] if pool_info else None,
                "adjustable": pool_info["adjustable"] if pool_info else None,
                "materialStatusLabel": pool_info["statusLabel"] if pool_info else "",
                "materialSourceLabel": pool_info["sourceLabel"] if pool_info else "",
            }
        )
    if rank.get("sessionAvailable") and not top_materials:
        missing["topMaterials"] = (
            "直播间画面数据暂不可用，且本场没有视频素材消耗"
            if rank.get("screenError")
            else "本场还没有任何素材消耗"
        )

    # 当日累计只用于对照，不再冒充本场整体成交
    day = live_snapshot_service.latest_totals(db, account.advertiser_id)

    room = {
        "advertiserId": account.advertiser_id,
        "advertiserName": account.name,
        "anchorName": account.delivery_anchor_name or "",
        "roomAvatar": account.delivery_anchor_avatar or "",
        # 抖音号头像：稳定代理地址（直链带签名会过期，不能用原 URL 长期缓存）
        "awemeId": account.aweme_id or "",
        "awemeName": account.aweme_name or "",
        "awemeAvatar": today_live_service.avatar_proxy_path(
            account.advertiser_id, account.aweme_id or ""
        )
        if (account.aweme_avatar or account.aweme_id)
        else "",
        "planId": account.delivery_plan_id or "",
        "planName": account.delivery_plan_name or "",
        "deliveryStatus": account.delivery_status or "",
        "deliveryStatusLabel": BUDGET_EXHAUSTED_LABEL
        if account.delivery_status == BUDGET_EXHAUSTED
        else live_status_service.status_label(account.delivery_status),
        # 预算耗尽：直播间仍在播，但计划已停投；前端用这个标记把卡片与「投放中/已暂停」区分开
        "budgetExhausted": account.delivery_status == BUDGET_EXHAUSTED,
        "deliveryOptStatus": account.delivery_opt_status or "",
        "deliveryError": account.delivery_error or "",
        # 在播判定与 /batch/live-plan 统一：只认状态事件的 resolve_session，
        # 不再在 basis 非事实口径时回退 delivery_status，避免两处判定口径不一致。
        "isLive": bool(session.get("isLive")),
        "liveStartAt": live_start_at,
        "liveStartAtBeijing": _beijing_text(live_start_at) or (start_local or None),
        "liveStartBasis": live_start_basis,
        "liveStartBasisLabel": _live_start_basis_label(live_start_basis, basis),
        "liveStartIsEstimate": live_start_basis
        not in ("status_change", "screen_confirmed", "platform_detail", "platform_modify_time", "gap_fallback_day_start"),
        "liveStartNote": live_start_note,
        "liveStartSource": live_start_source,
        "liveStartPrecisionSeconds": 1
        if live_start_basis in ("screen_confirmed", "platform_detail")
        else (60 if basis in STATUS_START_BASES else None),
        "liveStartObservedAtBeijing": observed_beijing,
        "liveStartDeltaSeconds": delta_seconds,
        # 平台实际开播（today_live/room/detail）与本地最后一条 DELIVERY_OK 的差，
        # 供页面核对；没有平台场次时为 None，不伪造 0。
        "platformDetailStartAt": session.get("platformDetailStartAt"),
        "platformDetailRoomId": session.get("platformDetailRoomId"),
        "platformDetailStatus": session.get("platformDetailStatus"),
        "platformDetailDiffSeconds": session.get("platformDetailDiffSeconds"),
        "platformDetailNote": session.get("platformDetailNote") or "",
        "liveStartCalibration": session.get("startCalibration")
        if basis == "status_change"
        else None,
        "sessionCrossDay": cross_day,
        "sessionCrossDayNote": (
            "本场跨天：开播时间早于今日 00:00 且仍未下播，本场消耗 / 成交 / 素材按开播时间 → 现在整段累计（含昨日）"
            if cross_day
            else ""
        ),
        "sessionStartOriginalAt": session.get("sessionStartOriginalAt"),
        "sessionGapDetected": bool(session.get("gapDetected")),
        "sessionGapSeconds": session.get("gapSeconds"),
        "liveEndAt": session.get("endAt"),
        "liveEndAtBeijing": _beijing_text(session.get("endAt")),
        "liveEndBasis": session.get("endBasis"),
        "liveEndStatusLabel": session.get("endStatusLabel") or "",
        "liveDurationSeconds": duration,
        "sessionWindowStart": session_window_start.strftime("%Y-%m-%d %H:%M:%S")
        if session_window_start
        else None,
        "sessionCost": session_cost,
        "sessionCostBasis": session_cost_basis,
        # 本场消耗/GMV/ROI 是本地小时快照累计（估算），平台今日场次指标可用性见
        # todayPlatformMetrics：available=false 时页面必须标注「本地小时快照估算」，
        # 不能用 0 冒充平台值。
        "sessionCostIsEstimate": True,
        "todayPlatformMetrics": today_live_service.metric_status(account.advertiser_id),
        "sessionSettleAmount": session_settle,
        "sessionSettleOrderCount": session_settle_orders,
        "sessionGmv": session_gmv,
        "sessionGmvBasis": session_gmv_basis,
        "sessionPayOrderCount": session_pay_orders,
        "sessionRoi": session_roi,
        "sessionCompositeCost": session_composite_cost,
        "sessionRefundRate": session_refund_rate,
        "sessionRefundRateBasis": "live_session" if session_account else "unavailable",
        "sessionMaterialCost": round(totals["cost"], 2)
        if rank.get("sessionAvailable")
        else None,
        "dayCost": round(day["cost"], 2) if day else None,
        # 日预算预警：直接用账户上的直播计划日预算 + 当日累计消耗，不新增外部依赖
        "dailyBudget": float(account.delivery_plan_budget)
        if account.delivery_plan_budget is not None
        else None,
        "budgetUnlimited": bool(account.budget_unlimited),
        "budgetUsage": round(day["cost"] / float(account.delivery_plan_budget), 4)
        if day and account.delivery_plan_budget and float(account.delivery_plan_budget) > 0
        else None,
        "last5mCost": round(account5["cost"], 2) if account5 else None,
        "last5mSettleAmount": round(account5["settleAmount"], 2) if account5 else None,
        "last5mWindowStart": delta5.get("windowStart"),
        "last5mWindowEnd": delta5.get("windowEnd"),
        "last5mWindowSeconds": delta5.get("windowSeconds"),
        "last1hCost": round(account60["cost"], 2) if account60 else None,
        "last1hSettleAmount": round(account60["settleAmount"], 2) if account60 else None,
        "last1hSettleOrderCount": account60["settleOrderCount"] if account60 else None,
        "last1hRoi": _ratio(account60["settleAmount"], account60["cost"]) if account60 else None,
        "last1hRefundRate": round(account60["refundAmount"] / account60["gmv"] * 100, 2)
        if account60 and account60["gmv"]
        else None,
        "last1hWindowStart": delta60.get("windowStart"),
        "last1hWindowEnd": delta60.get("windowEnd"),
        "last1hWindowSeconds": delta60.get("windowSeconds"),
        "controlTaskCount": tasks.get("activeCount"),
        "boostingMaterialCount": len(tasks.get("activeMaterialIds") or [])
        if tasks.get("available")
        else None,
        "topMaterials": top_materials,
        "materialCount": rank.get("totalMaterials"),
        # 「N 条」的构成：直播视频素材行 + 直播间画面行（含未知素材行），跨小时桶已合并
        "materialCountVideo": sum(1 for row in all_rows if row["kind"] == "live_video"),
        "materialCountScreen": sum(1 for row in all_rows if row["kind"] == "live_screen"),
        # 直播间画面来源状态：失败或本场无画面行时前端展示「—/无数据」，
        # 不再把平台 code=40000 当成整卡错误（视频素材与账户指标照常刷新）
        "screenStatus": _screen_status(rank),
        "materialCountUnknown": sum(1 for row in all_rows if row.get("unknownMaterial")),
        # 当天新增素材：全域抓取到的素材（含未加入投放），按投放状态分两档
        "newMaterialCount": new_material["total"],
        "newMaterialAddedCount": new_material["added"],
        "newMaterialUnaddedCount": new_material["unadded"],
        "newMaterialBaselineAt": new_material["baselineAt"],
        "newMaterialAvailable": new_material["available"],
        "newMaterialNote": new_material_note,
        "newMaterialJoinUnknownNote": join_unknown_note if new_material["available"] else "",
        "newMaterialJoinUnknownCount": new_material["unknownJoinCount"]
        if new_material["available"]
        else 0,
        "newMaterialPoolFetchedAt": pool_state.get("fetchedAt"),
        "materialPoolTotal": pool_state.get("total"),
        "materialPoolUnadded": pool_state.get("unadded"),
        "materialScope": "live_only",
        "dataAsOf": rank.get("dataAsOf"),
        "missing": missing,
        "errors": errors,
    }
    total_seconds = time.perf_counter() - room_started
    stage_text = (
        f"状态={stage_seconds.get('status', 0):.2f}s "
        f"素材={stage_seconds.get('materials', 0):.2f}s "
        f"任务={stage_seconds.get('tasks', 0):.2f}s "
        f"汇总={stage_seconds.get('totals', 0):.2f}s "
        f"素材池={stage_seconds.get('pool', 0):.2f}s"
    )
    slow = total_seconds >= BOARD_SLOW_ROOM_SECONDS
    logger.log(
        logging.WARNING if slow else logging.INFO,
        "大屏分段耗时 room=%s total=%.2fs %s 聚合=%.2fs",
        advertiser_id,
        total_seconds,
        stage_text,
        max(total_seconds - sum(stage_seconds.values()), 0.0),
    )
    return room


# 素材状态里能直接判定「素材已失效」的取值（其余视为仍有效）；DELETE* 另由前缀判定
INVALID_MATERIAL_STATUSES = {"REJECT", "AUDIT_FAIL"}


def _unknown_join_reason(row) -> str:
    """入池时间未知的原因：只按字段判定，不猜。

    - seen=0 → MATERIAL_GONE：主页已不可见（删除或隐藏），平台不会再给创建时间；
    - material_status ∈ DELETE* / REJECT / AUDIT_FAIL → MATERIAL_INVALID
      （未知明细已按 DELETE* 过滤，这里保留分支供它处直接调用时判定）；
    - 其余 → REPORT_NO_CREATE_TIME：素材仍在，只是平台报表没返回创建时间；
    - 状态字段缺失无法判定 → UNKNOWN。
    """
    if not row.seen:
        return "MATERIAL_GONE"
    status = str(row.material_status or "").upper()
    if material_pool_service.is_deleted_status(status) or status in INVALID_MATERIAL_STATUSES:
        return "MATERIAL_INVALID"
    if not status:
        return "UNKNOWN"
    return "REPORT_NO_CREATE_TIME"


def _cn_time(value) -> str:
    """库内 UTC → 北京时间字符串；空值返回空串。"""
    return (value + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S") if value else ""


def unknown_join_materials(
    db,
    advertiser_ids: list[str],
    page: int = 1,
    page_size: int = 10,
    advertiser_id: str | None = None,
) -> dict:
    """「另有 N 条入池时间未知」明细（与卡片提示同口径）。

    范围：账户范围内 in_plan=1、pool_joined_at 为空、且未被删除（material_status
    不以 DELETE 开头）的素材池行；N 就是各账户 unknownJoinCount 之和。
    已删除素材平台报表里必然找不到创建时间，放进「未知」只会虚增总数，故排除。

    可选 advertiser_id：只统计该账户，范围与单账户卡片 unknownJoinCount 的
    `advertiser_id == <账户>` 条件完全一致；不传则按 advertiser_ids 统计全部账户。
    传了 advertiser_id 时以它为准（忽略 advertiser_ids），避免明细与卡片数目分叉。
    """
    from app.models.live import LiveMaterialPoolItem

    single = str(advertiser_id or "").strip()
    ids = [single] if single else [str(item) for item in advertiser_ids or [] if item]
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 10), 1), 200)
    result = {"total": 0, "page": page, "pageSize": page_size, "items": []}
    if not ids:
        return result

    # 单账户时用等值条件，与卡片 unknownJoinCount 的 SQL 完全一致（IN(单值) 结果相同，这里写成等值更直观）
    account_cond = (
        LiveMaterialPoolItem.advertiser_id == single
        if single
        else LiveMaterialPoolItem.advertiser_id.in_(ids)
    )
    base = select(LiveMaterialPoolItem).where(
        account_cond,
        LiveMaterialPoolItem.in_plan.is_(True),
        LiveMaterialPoolItem.pool_joined_at.is_(None),
        # 与卡片 unknownJoinCount 同口径：已删除素材不进明细
        material_pool_service.not_deleted_filter(),
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(
        base.order_by(
            LiveMaterialPoolItem.last_seen_at.desc(), LiveMaterialPoolItem.id.desc()
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    names = dict(
        db.execute(
            select(Advertiser.advertiser_id, Advertiser.name).where(
                Advertiser.advertiser_id.in_(ids)
            )
        ).all()
    )
    result["total"] = int(total)
    result["items"] = [
        {
            "advertiserId": str(row.advertiser_id),
            "advertiserName": str(names.get(row.advertiser_id) or ""),
            "materialId": str(row.material_id),
            "title": str(row.title or ""),
            "inPlan": bool(row.in_plan),
            "materialStatus": str(row.material_status or ""),
            "auditStatus": str(row.audit_status or ""),
            "seen": bool(row.seen),
            "lastSeenAt": _cn_time(row.last_seen_at),
            "materialCreatedAt": _cn_time(row.material_created_at),
            "poolJoinedAt": _cn_time(row.pool_joined_at),
            "poolJoinedSource": str(row.pool_joined_source or ""),
            "reasonCode": _unknown_join_reason(row),
        }
        for row in rows
    ]
    return result


def build_control_tasks(db, advertiser_id: str, force: bool = False) -> dict:
    """直播大屏二级页：单个直播间的在投调控任务 + 素材近似归属。"""
    account = (
        db.query(Advertiser).filter(Advertiser.advertiser_id == str(advertiser_id)).first()
    )
    plan_id = str(getattr(account, "delivery_plan_id", "") or "")
    detail = _control_task_details(db, str(advertiser_id), plan_id, force=force)
    rows = db.scalars(
        select(ControlTaskMaterialSnapshot).where(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id)
        )
    ).all()
    pending = {
        str(row.task_id): {
            "pendingChange": row.pending_change or "",
            "pendingAt": row.pending_at.isoformat(timespec="seconds")
            if row.pending_at
            else "",
        }
        for row in rows
        if row.pending_change
    }
    reconciled_at = max(
        (row.reconciled_at or row.seen_at for row in rows),
        default=None,
    )
    items = [
        {**item, **pending.get(str(item.get("taskId")), {})}
        for item in detail.get("items") or []
    ]
    try:
        session = live_status_service.resolve_session(db, str(advertiser_id))
        live_on = bool(session.get("isLive"))
    except Exception:  # noqa: BLE001 - 状态异常时按未开播展示，不影响任务列表
        live_on = False
    return {
        **detail,
        "items": items,
        "liveOn": live_on,
        # 任务生命周期与开播无关：未在播时任务仍保留在调控中，只是不产生消耗
        "liveNote": "" if live_on else "直播间未开播：调控中任务保留，不产生消耗，到预计结束时间才停止",
        "reconciledAt": reconciled_at.isoformat(timespec="seconds") if reconciled_at else "",
        "advertiserId": str(advertiser_id),
        "advertiserName": getattr(account, "name", "") or "",
        # 画面追投任务名前的店铺头像：与直播大屏 RoomAvatar 同一来源
        "anchorAvatar": getattr(account, "delivery_anchor_avatar", "") or "",
        "anchorName": getattr(account, "delivery_anchor_name", "") or "",
        "planId": plan_id,
    }


def _ended_room_reason(room: dict | None, now: datetime | None = None) -> str:
    """回退 / 兜底时判断这条直播间是否已经下播：只用卡片里已有的事实字段，不额外打接口。

    - `platformDetailStatus=FINISH`：今日平台场次已结束（today_live/room/detail 口径）；
    - `liveEndAt`（状态事件下播时间，UTC）已过。

    返回空串表示「没有证据说明它已下播」，仍可回退展示；绝不用 isLive 反推，
    因为 isLive 只看计划状态事件，计划还在投放、直播间已经下播时它仍是 True。
    """
    if not room:
        return ""
    status = str(room.get("platformDetailStatus") or "").upper()
    if status == "FINISH":
        return "平台场次状态 FINISH"
    end_text = str(room.get("liveEndAt") or "").strip()
    if end_text:
        try:
            end_at = datetime.fromisoformat(end_text)
        except ValueError:
            end_at = None
        if end_at is not None and end_at <= (now or utcnow()):
            return f"状态事件下播时间 {end_text}（UTC）已过"
    return ""


def _live_gate_snapshot(db, advertiser_ids: list[str] | None = None) -> dict[str, bool]:
    """回退 / 兜底用的在播闸门：只看库里 60 秒探测写入的状态，不打上游接口。

    口径与导航「正在直播 N 个」一致：状态事件在播，或投放状态仍是直播侧状态
    （DELIVERY_OK / 日预算已耗尽）。查不到账户时返回空字典，调用方按「未知不拦」处理。
    """
    try:
        if db is None:
            return {}
        query = select(Advertiser)
        if advertiser_ids:
            query = query.where(Advertiser.advertiser_id.in_([str(item) for item in advertiser_ids]))
        accounts = {account.advertiser_id: account for account in db.scalars(query).all()}
        live_ids = live_status_service.live_account_ids(db, list(accounts))
    except Exception as exc:  # noqa: BLE001 - 闸门只是兜底，取不到就按未知处理
        logger.warning("回退在播闸门读取失败：%s", exc)
        return {}
    return {
        advertiser_id: (advertiser_id in live_ids)
        or (account.delivery_status in BOARD_STATUSES)
        for advertiser_id, account in accounts.items()
    }


def _stale_board(
    advertiser_ids: list[str] | None,
    reason: str,
    detail: str = "",
    elapsed: float = 0.0,
    material_sort: str = "cost",
    material_limit: int = DEFAULT_MATERIAL_LIMIT,
    live_gate: dict[str, bool] | None = None,
) -> dict:
    """回退上一次成功快照；没有快照时明确 hasSnapshot=false，绝不返回全 0 冒充。

    回退只回退「此刻仍在播」的直播间：已下播（平台场次 FINISH / 下播时间已过）或
    库里状态已不在直播侧的卡片改为写进 skipped，不再随快照一起复活。
    """
    snap = live_board_snapshot_service.load(advertiser_ids)
    reason_text = "超时" if reason == "timeout" else "失败"
    if snap:
        board = dict(snap["board"])
        notes = dict(board.get("notes") or {})
        snapshot_rooms = list(board.get("rooms") or [])
        kept_rooms: list[dict] = []
        skipped = list(board.get("skipped") or [])
        now = utcnow()
        for room in snapshot_rooms:
            advertiser_id = str(room.get("advertiserId") or "")
            ended = _ended_room_reason(room, now)
            # 闸门里「未知」不拦（没查到账户不等于已下播），明确 False 才拦
            offline = live_gate is not None and live_gate.get(advertiser_id) is False
            if ended or offline:
                reason_text_room = (
                    f"该直播间已不在播：{ended}" if ended else "库里投放状态已不在直播侧"
                )
                skipped.append(
                    {
                        "advertiserId": advertiser_id,
                        "advertiserName": room.get("advertiserName") or "",
                        "reason": f"回退快照时{reason_text_room}",
                        "reasonKind": "ended",
                    }
                )
                continue
            kept_rooms.append(room)
        dropped = len(snapshot_rooms) - len(kept_rooms)
        board.update(
            {
                "rooms": kept_rooms,
                "skipped": skipped,
                "liveCount": sum(1 for room in kept_rooms if room.get("isLive")),
                "crossDayCount": sum(1 for room in kept_rooms if room.get("sessionCrossDay")),
            }
        )
        if dropped:
            notes["staleLiveFilter"] = (
                f"回退时剔除 {dropped} 个已下播的直播间，只回退仍在播的 {len(kept_rooms)} 个"
            )
        notes["stale"] = (
            f"本次刷新{reason_text}（耗时 {elapsed:.1f}s），展示 {snap['snapshotAt']}（UTC）"
            "的上一次成功快照"
        )
        board.update(
            {
                "stale": True,
                "hasSnapshot": True,
                "snapshotAt": snap["snapshotAt"],
                # 数据截至时间用快照时间，不能显示成刚刚
                "generatedAt": snap["snapshotAt"],
                "staleReason": reason,
                "staleDetail": detail,
                "notes": notes,
                "cacheHit": False,
                "cacheAgeSeconds": 0,
            }
        )
        return board
    return {
        "generatedAt": None,
        "windowMinutes": WINDOW_MINUTES,
        "materialSort": material_sort,
        "materialLimit": material_limit,
        "sampleIntervalSeconds": live_snapshot_service.SAMPLE_INTERVAL_SECONDS,
        "statusProbeIntervalSeconds": live_status_service.STATUS_PROBE_INTERVAL_SECONDS,
        "liveCount": 0,
        "crossDayCount": 0,
        "rooms": [],
        "skipped": [],
        "hasSnapshot": False,
        "stale": True,
        "snapshotAt": None,
        "staleReason": reason,
        "staleDetail": detail,
        "cacheHit": False,
        "cacheAgeSeconds": 0,
        "notes": {
            "stale": "暂无可用快照，请稍后重试",
            "reason": f"本次刷新{reason_text}，且该账户范围还没有成功过快照",
        },
    }


def _build_board_with_own_session(
    advertiser_ids: list[str] | None, material_sort: str, material_limit: int
) -> dict:
    """后台线程里构建：必须用独立会话，不能复用请求线程的 DB Session。"""
    db = SessionLocal()
    try:
        return _build_board_uncached(db, advertiser_ids, material_sort, material_limit)
    finally:
        db.close()


def _forget_inflight(board_key: str, future) -> None:
    with _BOARD_INFLIGHT_LOCK:
        if _BOARD_INFLIGHT.get(board_key) is future:
            _BOARD_INFLIGHT.pop(board_key, None)


def _submit_board_build(
    board_key: str, advertiser_ids: list[str] | None, material_sort: str, material_limit: int
):
    """同参数只跑一个构建任务；超时返回时它仍在后台跑，完成后照常落快照。"""
    with _BOARD_INFLIGHT_LOCK:
        future = _BOARD_INFLIGHT.get(board_key)
        if future is None or future.done():
            future = _BOARD_BUILD_POOL.submit(
                _build_board_with_own_session, advertiser_ids, material_sort, material_limit
            )
            _BOARD_INFLIGHT[board_key] = future
            future.add_done_callback(
                lambda done, key=board_key, ids=advertiser_ids: _on_build_done(key, ids, done)
            )
    return future


def _on_build_done(board_key: str, advertiser_ids: list[str] | None, future) -> None:
    _forget_inflight(board_key, future)
    try:
        value = future.result()
    except Exception:  # 构建失败已由等待方记录，这里只负责清理
        return
    try:
        live_board_snapshot_service.save(advertiser_ids, value)
        _BOARD_CACHE[board_key] = {"at": time.time(), "value": value}
    except Exception as exc:
        logger.warning("大屏构建完成后落快照失败：%s", exc)


def _cooldown_rows(advertiser_ids: list[str]) -> list[dict]:
    """本轮处于画面冷却的账户（供前端提示「降级中，N 秒后自动重试」）。"""
    rows: list[dict] = []
    for advertiser_id in advertiser_ids or []:
        state = material_board_service.screen_cooldown_state(advertiser_id)
        if state.get("active"):
            rows.append(
                {
                    "advertiserId": advertiser_id,
                    "source": "live_screen",
                    "degraded": True,
                    **state,
                }
            )
    return rows


def _refresh_meta(value: dict, advertiser_ids: list[str] | None = None) -> dict:
    """补本轮刷新时间 / 下次可刷新时间，前端据此避免叠刷。

    冷却状态每轮现算（缓存命中时也更新），前端拿到的永远是当前冷却剩余时间。
    """
    now = utcnow()
    cooldowns = (
        _cooldown_rows(advertiser_ids)
        if advertiser_ids
        else value.get("cooldowns") or []
    )
    return {
        **value,
        "cooldowns": cooldowns,
        "refreshedAt": str(value.get("generatedAt") or now.isoformat(timespec="seconds")),
        "serverTime": now.isoformat(timespec="seconds"),
        "nextRefreshAt": (now + timedelta(seconds=BOARD_REFRESH_INTERVAL_SECONDS)).isoformat(
            timespec="seconds"
        ),
        "refreshIntervalSeconds": BOARD_REFRESH_INTERVAL_SECONDS,
        "manualRefreshMinIntervalSeconds": BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS,
        "refreshThrottled": bool(value.get("refreshThrottled")),
    }


def build_board(
    db,
    advertiser_ids: list[str] | None = None,
    material_sort: str = "cost",
    material_limit: int = DEFAULT_MATERIAL_LIMIT,
    refresh: bool = False,
) -> dict:
    """当前所有在播账户的大屏数据（一次性返回）。

    material_sort / material_limit 由接口透传：素材排行在后端排序后截断，
    不把当日几千行素材拉回前端再排。

    refresh=False 时整份响应缓存 45 秒：同一参数（同一切片、多个标签页/多个用户）
    在缓存期内只算一次，避免重复触发账户汇总与任务列表回源。

    构建放到后台线程并设硬超时：超过 settings.live_board_build_timeout_seconds 就回退
    上一次成功快照（stale=true + snapshotAt），避免前端 30 秒超时后只剩空数据。
    """
    board_key = "|".join(
        [
            ",".join(sorted(str(item) for item in (advertiser_ids or []))),
            str(material_sort or ""),
            str(material_limit or ""),
        ]
    )
    if refresh:
        # 手动刷新节流：10 秒内重复 refresh=true 只回缓存，避免连点叠加一轮全量回源
        throttle_board = _BOARD_CACHE.get(board_key)
        throttle_age = time.time() - throttle_board["at"] if throttle_board else None
        if (
            throttle_board is not None
            and throttle_age is not None
            and throttle_age < BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS
        ):
            value = dict(throttle_board["value"])
            value.update(
                {
                    "cacheHit": True,
                    "cacheAgeSeconds": int(throttle_age),
                    "refreshThrottled": True,
                    "refreshThrottledReason": (
                        f"手动刷新最短间隔 {BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS} 秒，"
                        f"本轮缓存 {int(throttle_age)} 秒前刚生成"
                    ),
                    "hasSnapshot": True,
                    "stale": False,
                    "snapshotAt": value.get("generatedAt"),
                }
            )
            return _refresh_meta(value, advertiser_ids)
    if not refresh:
        cached_board = _BOARD_CACHE.get(board_key)
        if cached_board and time.time() - cached_board["at"] < BOARD_CACHE_TTL_SECONDS:
            value = dict(cached_board["value"])
            value["cacheHit"] = True
            value["cacheAgeSeconds"] = int(time.time() - cached_board["at"])
            value.setdefault("hasSnapshot", True)
            value.setdefault("stale", False)
            value.setdefault("snapshotAt", value.get("generatedAt"))
            return _refresh_meta(value, advertiser_ids)

    started = time.time()
    timeout = float(getattr(settings, "live_board_build_timeout_seconds", 25.0) or 25.0)
    future = _submit_board_build(board_key, advertiser_ids, material_sort, material_limit)
    try:
        value = future.result(timeout=timeout)
    except FuturesTimeoutError:
        elapsed = time.time() - started
        logger.warning(
            "大屏构建超时 %.1fs（阈值 %.0fs，scope=%s），回退上一次成功快照",
            elapsed,
            timeout,
            board_key,
        )
        return _refresh_meta(
            _stale_board(
                advertiser_ids,
                "timeout",
                f"构建超过 {timeout:.0f} 秒",
                elapsed,
                material_sort,
                max(1, min(int(material_limit or DEFAULT_MATERIAL_LIMIT), MAX_MATERIAL_LIMIT)),
                live_gate=_live_gate_snapshot(db, advertiser_ids),
            ),
            advertiser_ids,
        )
    except Exception as exc:
        elapsed = time.time() - started
        logger.exception("大屏构建失败 scope=%s：%s", board_key, exc)
        return _refresh_meta(
            _stale_board(
                advertiser_ids,
                "error",
                str(exc)[:200],
                elapsed,
                material_sort,
                max(1, min(int(material_limit or DEFAULT_MATERIAL_LIMIT), MAX_MATERIAL_LIMIT)),
                live_gate=_live_gate_snapshot(db, advertiser_ids),
            ),
            advertiser_ids,
        )

    snapshot_at = str(value.get("generatedAt") or "")
    live_board_snapshot_service.save(advertiser_ids, value)
    _BOARD_CACHE[board_key] = {"at": time.time(), "value": value}
    return _refresh_meta(
        {
            **value,
            "cacheHit": False,
            "cacheAgeSeconds": 0,
            "hasSnapshot": True,
            "stale": False,
            "snapshotAt": snapshot_at,
            "staleReason": "",
            "staleDetail": "",
        },
        advertiser_ids,
    )


# ---------------------------------------------------------------------------
# 单账户卡片：按账户独立刷新（谁先抓完谁先显示，慢账户不拖整屏）
# ---------------------------------------------------------------------------


def _room_card_key(advertiser_id: str, material_sort: str, material_limit: int) -> str:
    return f"{advertiser_id}|{material_sort}|{material_limit}"


def _build_room_card_with_own_session(advertiser_id: str, material_sort: str, material_limit: int) -> dict:
    """后台线程构建单账户卡片：独立 DB 会话 + 全局并发槽位。"""
    db = SessionLocal()
    try:
        account = db.scalars(
            select(Advertiser).where(Advertiser.advertiser_id == advertiser_id)
        ).first()
        if account is None:
            raise LookupError(f"本地没有账户 {advertiser_id}（尚未同步账户）")
        if not _ACCOUNT_WORK_SEMAPHORE.acquire(timeout=ACCOUNT_WORK_WAIT_SECONDS):
            raise BoardBusyError(
                f"后端同时构建的账户已达上限 {BOARD_GLOBAL_CONCURRENCY} 个，请稍后刷新"
            )
        try:
            return _build_room(db, account, material_sort, material_limit)
        finally:
            _ACCOUNT_WORK_SEMAPHORE.release()
    finally:
        db.close()


def _on_room_card_done(key: str, future) -> None:
    with _ROOM_CARD_LOCK:
        if _ROOM_CARD_INFLIGHT.get(key) is future:
            _ROOM_CARD_INFLIGHT.pop(key, None)
    try:
        room = future.result()
    except Exception:  # 构建失败由等待方记录；这里只负责清理在途标记
        return
    with _ROOM_CARD_LOCK:
        _ROOM_CARD_CACHE[key] = {
            "at": time.time(),
            "builtAt": utcnow().isoformat(timespec="seconds"),
            "room": room,
        }


def _submit_room_card_build(key: str, advertiser_id: str, material_sort: str, material_limit: int):
    """同账户同参数只跑一个构建：并发请求直接等同一个 future，不叠加平台请求。"""
    with _ROOM_CARD_LOCK:
        future = _ROOM_CARD_INFLIGHT.get(key)
        if future is None or future.done():
            future = _ROOM_CARD_POOL.submit(
                _build_room_card_with_own_session, advertiser_id, material_sort, material_limit
            )
            _ROOM_CARD_INFLIGHT[key] = future
            future.add_done_callback(lambda done, k=key: _on_room_card_done(k, done))
    return future


def _room_card_error(advertiser_id: str, stage: str, message: str, degraded: bool = True) -> dict:
    row = today_live_service._account_errors(advertiser_id, stage, message)
    row["degraded"] = degraded
    return row


def _room_card_payload(
    room: dict | None,
    advertiser_id: str,
    *,
    built_at: str = "",
    cache_at: float | None = None,
    cache_hit: bool = False,
    stale: bool = False,
    throttled: bool = False,
    errors: list[dict] | None = None,
    reason: str = "",
) -> dict:
    """单账户响应：room 与整屏 rooms[] 同结构，另带刷新/冷却元数据。"""
    now = utcnow()
    cooldown = material_board_service.screen_cooldown_state(advertiser_id)
    age = max(time.time() - cache_at, 0.0) if cache_at else 0.0
    wait_seconds = (
        max(BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS - age, 0)
        if throttled
        else max(ROOM_CARD_CACHE_TTL_SECONDS - age, 0)
    )
    screen_status = (room or {}).get("screenStatus") or {
        "available": False,
        "error": cooldown.get("lastError") or "",
        "rowCount": 0,
        "degraded": bool(cooldown.get("active")),
        "cooldownUntil": cooldown.get("until") or "",
        "nextRetryAt": cooldown.get("until") or "",
    }
    return {
        "room": room,
        "advertiserId": advertiser_id,
        "refreshedAt": built_at or now.isoformat(timespec="seconds"),
        "nextRefreshAt": (now + timedelta(seconds=wait_seconds)).isoformat(timespec="seconds"),
        "serverTime": now.isoformat(timespec="seconds"),
        "refreshIntervalSeconds": ROOM_CARD_CACHE_TTL_SECONDS,
        "manualRefreshMinIntervalSeconds": BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS,
        "cacheHit": cache_hit,
        "cacheAgeSeconds": int(age),
        "stale": stale,
        "refreshThrottled": throttled,
        "cooldown": {"source": "live_screen", **cooldown},
        "screenStatus": screen_status,
        "errors": errors or [],
        "reason": reason,
        "notLive": room is None and bool(reason),
    }


def _room_live_gate(db, advertiser_id: str) -> dict:
    """单账户在播判定：复用 /live-board/accounts 的平台口径，不信旧卡片缓存。

    返回 {"live": bool, "reason": str, "degraded": bool, "entry": dict|None}。
    平台失败时宁可返回 room=null + 原因，也不拿旧 LIVING 卡片当在播。
    """
    try:
        payload = today_live_service.live_board_accounts(db, [advertiser_id], False)
    except Exception as exc:  # noqa: BLE001 - 判定失败只降级这一张卡
        logger.warning("大屏在播判定失败 advertiser_id=%s：%s", advertiser_id, exc)
        return {"live": False, "degraded": True, "reason": f"在播判定失败：{exc}", "entry": None}
    entry = next(
        (
            item
            for item in (payload.get("accounts") or [])
            if str(item.get("advertiserId") or "") == advertiser_id
        ),
        None,
    )
    if entry is None:
        errors = payload.get("errors") or []
        message = str((errors[0] or {}).get("message") or "").strip()
        reason = message or "平台未返回在播场次（可能已下播或本场已结束）"
        logger.info(
            "直播大屏在播判定 advertiser_id=%s counted=False reason=%s cacheAge=%s",
            advertiser_id,
            reason,
            payload.get("cacheAgeSeconds"),
        )
        return {
            "live": False,
            "degraded": bool(errors),
            "reason": reason,
            "entry": None,
        }
    if entry.get("degraded"):
        reason = "平台查询失败，上次在播结果已不可用（超过沿用窗口），未计入在播"
        logger.info("直播大屏在播判定 advertiser_id=%s counted=False reason=%s", advertiser_id, reason)
        return {"live": False, "degraded": True, "reason": reason, "entry": entry}
    logger.info(
        "直播大屏在播判定 advertiser_id=%s room_id=%s start=%s end=%s counted=True "
        "cacheAge=%s",
        advertiser_id,
        entry.get("roomId"),
        entry.get("startAt"),
        entry.get("endAt"),
        payload.get("cacheAgeSeconds"),
    )
    return {"live": True, "degraded": False, "reason": "", "entry": entry}


def _fallback_cached_room(cached: dict | None) -> tuple[dict | None, str]:
    """回退上一次成功卡片：已经下播的不回退，返回 (可回退的 room, 已下播原因)。"""
    room = (cached or {}).get("room")
    if not room:
        return None, ""
    ended = _ended_room_reason(room)
    if ended:
        return None, ended
    return room, ""


def _ended_room_payload(advertiser_id: str, cached: dict | None, ended: str) -> dict:
    """回退时该账户的直播间已经下播：不回退旧卡片，room 明确为 null + 原因。"""
    reason = f"该直播间已下播（{ended}），回退时不返回已下播的卡片"
    logger.info("单账户卡片回退跳过 advertiser_id=%s reason=%s", advertiser_id, reason)
    return _room_card_payload(
        None,
        advertiser_id,
        built_at=(cached or {}).get("builtAt") or "",
        cache_at=(cached or {}).get("at"),
        cache_hit=cached is not None,
        stale=True,
        errors=[_room_card_error(advertiser_id, "not_live", reason)],
        reason=reason,
    )


def build_room_card(
    db,
    advertiser_id: str,
    material_sort: str = "cost",
    material_limit: int = DEFAULT_MATERIAL_LIMIT,
    refresh: bool = False,
) -> dict:
    """单账户大屏卡片：只等这一个账户，慢账户不再拖住其他直播间。

    - 每账户 45 秒缓存；refresh=true 时 10 秒内重复只回缓存（refreshThrottled）；
    - 同账户同参数 single-flight，不同账户各自构建、互不阻塞；
    - 构建超时/失败时回退该账户上一次成功卡片并标 stale，没有缓存则 room=null + errors。
    - 先做平台口径在播判定：非在播/无场次直接回 room=null + reason，不返回旧缓存卡片。
    """
    gate = _room_live_gate(db, advertiser_id)
    if not gate["live"]:
        # 不用旧缓存冒充在播：room 明确为 null，前端展示无数据卡片
        return _room_card_payload(
            None,
            advertiser_id,
            stale=False,
            errors=[
                _room_card_error(advertiser_id, "not_live", gate["reason"] or "当前不在播")
            ],
            reason=gate["reason"] or "当前不在播",
        )
    sort = material_sort if material_sort in material_board_service.SORT_FIELDS else "cost"
    limit = max(1, min(int(material_limit or DEFAULT_MATERIAL_LIMIT), MAX_MATERIAL_LIMIT))
    key = _room_card_key(advertiser_id, sort, limit)
    with _ROOM_CARD_LOCK:
        cached = _ROOM_CARD_CACHE.get(key)
    if cached is not None:
        age = time.time() - float(cached["at"])
        if refresh and age < BOARD_MANUAL_REFRESH_MIN_INTERVAL_SECONDS:
            return _room_card_payload(
                cached["room"],
                advertiser_id,
                built_at=cached.get("builtAt") or "",
                cache_at=cached["at"],
                cache_hit=True,
                throttled=True,
            )
        if not refresh and age < ROOM_CARD_CACHE_TTL_SECONDS:
            return _room_card_payload(
                cached["room"],
                advertiser_id,
                built_at=cached.get("builtAt") or "",
                cache_at=cached["at"],
                cache_hit=True,
            )

    timeout = float(getattr(settings, "live_board_build_timeout_seconds", 25.0) or 25.0)
    future = _submit_room_card_build(key, advertiser_id, sort, limit)
    try:
        room = future.result(timeout=timeout)
    except FuturesTimeoutError:
        logger.warning("单账户卡片构建超时 %.0fs advertiser_id=%s", timeout, advertiser_id)
        fallback_room, ended = _fallback_cached_room(cached)
        if ended:
            return _ended_room_payload(advertiser_id, cached, ended)
        return _room_card_payload(
            fallback_room,
            advertiser_id,
            built_at=(cached or {}).get("builtAt") or "",
            cache_at=(cached or {}).get("at"),
            cache_hit=cached is not None,
            stale=True,
            errors=[
                _room_card_error(
                    advertiser_id, "build", f"单账户构建超过 {timeout:.0f} 秒，已回退上一次结果"
                )
            ],
        )
    except Exception as exc:  # noqa: BLE001 - 单账户失败只降级这一张卡
        logger.exception("单账户卡片构建失败 advertiser_id=%s", advertiser_id)
        fallback_room, ended = _fallback_cached_room(cached)
        if ended:
            return _ended_room_payload(advertiser_id, cached, ended)
        return _room_card_payload(
            fallback_room,
            advertiser_id,
            built_at=(cached or {}).get("builtAt") or "",
            cache_at=(cached or {}).get("at"),
            cache_hit=cached is not None,
            stale=True,
            errors=[_room_card_error(advertiser_id, "build", str(exc)[:300])],
        )

    built_at = utcnow().isoformat(timespec="seconds")
    with _ROOM_CARD_LOCK:
        _ROOM_CARD_CACHE[key] = {"at": time.time(), "builtAt": built_at, "room": room}
    return _room_card_payload(
        room, advertiser_id, built_at=built_at, cache_at=time.time(), cache_hit=False
    )


def _build_board_uncached(
    db,
    advertiser_ids: list[str] | None = None,
    material_sort: str = "cost",
    material_limit: int = DEFAULT_MATERIAL_LIMIT,
) -> dict:
    started = time.perf_counter()
    sort = material_sort if material_sort in material_board_service.SORT_FIELDS else "cost"
    limit = max(1, min(int(material_limit or DEFAULT_MATERIAL_LIMIT), MAX_MATERIAL_LIMIT))
    query = select(Advertiser).where(Advertiser.status == "active")
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    all_accounts = list(db.scalars(query.order_by(Advertiser.id)).all())
    # 账户准入与在播判定同源：delivery_status 可能被 /dashboard/overview 单独刷新，
    # 与状态事件短暂不一致；按「状态事件在播」并集取账户，保证状态一变本场数据同轮可拉。
    live_ids = live_status_service.live_account_ids(
        db, [account.advertiser_id for account in all_accounts]
    )
    accounts = [
        account
        for account in all_accounts
        if account.advertiser_id in live_ids or account.delivery_status in BOARD_STATUSES
    ]
    accounts_elapsed = time.perf_counter() - started
    logger.info(
        "大屏分段耗时 账户状态 accountTotal=%s live=%s seats=%s 耗时=%.2fs",
        len(all_accounts),
        len(live_ids),
        len(accounts),
        accounts_elapsed,
    )

    rooms: list[dict] = []
    skipped: list[dict] = []
    targets = accounts[:MAX_BOARD_ACCOUNTS]

    def _build_one(account: Advertiser, index: int = 0):
        # 每个账户独立会话：SQLAlchemy Session 非线程安全，不能跨线程复用
        thread_db = SessionLocal()
        try:
            # 逐账户错峰发车：一轮里不把所有在播账户同时打出去（并发见 BOARD_ACCOUNT_WORKERS）
            # 全局并发槽：与单账户卡片共用上限，整屏 2 路 + 单卡合起来不超过 BOARD_GLOBAL_CONCURRENCY
            if not _ACCOUNT_WORK_SEMAPHORE.acquire(timeout=BOARD_ACCOUNT_WORK_WAIT_SECONDS):
                raise BoardBusyError(
                    f"后端同时构建的账户已达上限 {BOARD_GLOBAL_CONCURRENCY} 个"
                )
            try:
                return _build_room(
                    thread_db,
                    account,
                    sort,
                    limit,
                    stagger_seconds=index * BOARD_ACCOUNT_STAGGER_SECONDS,
                ), None
            finally:
                _ACCOUNT_WORK_SEMAPHORE.release()
        except Exception as exc:  # 单账户失败不影响其它直播间
            logger.exception("构建账户 %s 大屏失败", account.advertiser_id)
            thread_db.rollback()
            return None, {
                "advertiserId": account.advertiser_id,
                "advertiserName": account.name,
                "reason": str(exc)[:200],
                "reasonKind": "error",
            }
        finally:
            thread_db.close()

    if targets:
        with ThreadPoolExecutor(
            max_workers=min(len(targets), BOARD_ACCOUNT_WORKERS)
        ) as pool:
            # map 保序：rooms 顺序与账户查询顺序一致；索引用于错峰发车
            for room, skipped_item in pool.map(
                _build_one, targets, range(len(targets))
            ):
                if room is not None:
                    rooms.append(room)
                else:
                    skipped.append(skipped_item)
    if len(accounts) > MAX_BOARD_ACCOUNTS:
        for account in accounts[MAX_BOARD_ACCOUNTS:]:
            skipped.append(
                {
                    "advertiserId": account.advertiser_id,
                    "advertiserName": account.name,
                    "reason": f"单次最多返回 {MAX_BOARD_ACCOUNTS} 个直播间",
                    "reasonKind": "limit",
                }
            )

    # 只在播：平台场次已 FINISH（或状态事件下播时间已过）的账户不当直播间返回，
    # 否则回退整屏刷新时会把没在播的直播间一起画出来。判定只用已有字段，不额外打接口。
    live_rooms: list[dict] = []
    for room in rooms:
        ended = _ended_room_reason(room)
        if ended:
            skipped.append(
                {
                    "advertiserId": room.get("advertiserId"),
                    "advertiserName": room.get("advertiserName") or "",
                    "reason": f"该直播间已下播：{ended}",
                    "reasonKind": "ended",
                }
            )
            continue
        live_rooms.append(room)
    rooms = live_rooms

    board = {
        "generatedAt": utcnow().isoformat(timespec="seconds"),
        "windowMinutes": WINDOW_MINUTES,
        "materialSort": sort,
        "materialLimit": limit,
        "sampleIntervalSeconds": live_snapshot_service.SAMPLE_INTERVAL_SECONDS,
        "statusProbeIntervalSeconds": live_status_service.STATUS_PROBE_INTERVAL_SECONDS,
        "liveCount": sum(1 for room in rooms if room.get("isLive")),
        "crossDayCount": sum(1 for room in rooms if room.get("sessionCrossDay")),
        "rooms": rooms,
        "skipped": skipped,
        # 本轮画面接口冷却的账户：前端按账户提示「画面降级中，N 秒后自动恢复」
        "cooldowns": _cooldown_rows([account.advertiser_id for account in accounts]),
        "notes": {
            "sessionScope": "本场 = 开播所在整点 → 现在（与千川直播大屏「整场直播」一致，跨天整段累计、含昨日）；消耗、1h 净成交、整体成交、退款率均为账户级直播全域（OVERALL_ROI_LIVE_AWEME）汇总，不是素材行求和。",
            "crossDay": "本场跨天 = 账户昨晚开播后一直未下播。本场按开播时间 → 现在整段累计（含昨日），不再按北京自然日 00:00 切割；卡片「开播」展示真实开播时间，并标注「本场跨天 · 已含昨日」。",
            "settle1h": "「1h 净成交」= 本场累计的 1 小时归因净成交（total_order_settle_amount_for_roi2_1h），与千川大屏同名字段一致；不是最近 60 分钟的时间窗增量。",
            "last5m": "近 5 分钟 = 相邻两张 5 分钟累计快照做差；服务刚启动或跨零点时返回 null 并给原因。",
            "last1h": "近 1 小时增量 = 1 小时前快照与最新快照做差，是时间窗增量，和上面的「1h 净成交」不是同一个指标。",
            "liveStart": "开播时间以直播计划状态首次转 DELIVERY_OK 的观测时间为准（探测间隔 60 秒，±1 分钟）；历史不足回落小时桶推定并标注。",
            "materialScope": "素材排行只含直播视频素材（OVERALL_ROI_LIVE_MATERIAL_VIDEO）与直播间画面（OVERALL_ROI_LIVE_MATERIAL_LIVE）；商品素材（OVERALL_ROI_PRODUCT_MATERIAL）不进入直播口径。区分依据是查询时用的 data_topic，不按素材 ID 猜。",
            "materialCount": MATERIAL_COUNT_NOTE,
            "newMaterial": NEW_MATERIAL_NOTE,
            "materialPool": "素材池 = 全域抓取到的全部素材（已加入投放 + 未加入投放），采集间隔 5 分钟。已加入投放取自 uni_promotion/ad/material/get；未加入投放取自抖音号主页视频（file/video/aweme/get）与千川素材库（video/get），它们不在计划素材清单里，不能追投。",
            "readFailure": READ_FAILURE_NOTE,
            "modifyTime": "计划 modify_time 是「最后修改时间」，只做交叉校准，不作为开播时间事实口径。",
        },
    }
    board["_timings"] = {
        "accountsSeconds": round(accounts_elapsed, 2),
        "totalSeconds": round(time.perf_counter() - started, 2),
    }
    logger.info(
        "大屏分段耗时 汇总 scope=%s rooms=%s skipped=%s 账户状态=%.2fs 总耗时=%.2fs",
        ",".join(str(item) for item in (advertiser_ids or [])) or "all",
        len(rooms),
        len(skipped),
        accounts_elapsed,
        time.perf_counter() - started,
    )
    return board


def build_material_ranking(
    db,
    advertiser_ids: list[str] | None = None,
    material_sort: str = "cost",
    material_limit: int = 30,
) -> dict:
    """经营分析内嵌的素材排行：与直播间大屏同一口径、同一份 session payload。

    直播口径只留直播视频素材 + 直播间画面；按消耗或 ROI 排序；ROI 排序时
    消耗 < 1 元与无成交（ROI 为 0）的素材排末尾，并给前端标记用于高亮。
    """
    sort = material_sort if material_sort in material_board_service.SORT_FIELDS else "cost"
    limit = max(1, min(int(material_limit or 30), 100))
    query = select(Advertiser).where(
        Advertiser.status == "active", Advertiser.delivery_status.in_(BOARD_STATUSES)
    )
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = list(db.scalars(query.order_by(Advertiser.id)).all())

    rows: list[dict] = []
    errors: list[dict] = []
    cross_day_accounts: list[str] = []
    for account in accounts[:MAX_BOARD_ACCOUNTS]:
        try:
            account_rows, rank = material_board_service.get_session_payload(
                db, account.advertiser_id, LIVE_MATERIAL_SOURCES
            )
            if rank.get("sessionCrossDay"):
                cross_day_accounts.append(account.advertiser_id)
            if rank.get("error"):
                errors.append(
                    {
                        "advertiserId": account.advertiser_id,
                        "advertiserName": account.name,
                        "reason": rank["error"],
                    }
                )
            pool_flags = material_pool_service.flags(db, account.advertiser_id)
            for item in account_rows:
                pool_info = pool_flags.get(str(item["materialId"]))
                rows.append(
                    {
                        **item,
                        "advertiserId": account.advertiser_id,
                        "advertiserName": account.name,
                        "inPlan": pool_info["inPlan"] if pool_info else None,
                        "adjustable": pool_info["adjustable"] if pool_info else None,
                        "materialStatusLabel": pool_info["statusLabel"] if pool_info else "",
                        "materialSourceLabel": pool_info["sourceLabel"] if pool_info else "",
                        "sessionCrossDay": bool(rank.get("sessionCrossDay")),
                    }
                )
        except Exception as exc:  # 单账户失败不影响整体排行
            logger.exception("构建账户 %s 素材排行失败", account.advertiser_id)
            db.rollback()
            errors.append(
                {
                    "advertiserId": account.advertiser_id,
                    "advertiserName": account.name,
                    "reason": str(exc)[:200],
                }
            )

    items = []
    for item in _rank_materials(rows, sort)[:limit]:
        items.append(
            {
                "materialId": item["materialId"],
                "name": item["name"] or ("未知素材" if item["unknownMaterial"] else item["materialId"]),
                "advertiserId": item["advertiserId"],
                "advertiserName": item["advertiserName"],
                "kindLabel": item.get("kindLabel"),
                "cost": round(item["cost"], 2),
                "settleAmount": round(item["settleAmount"], 2),
                "settleOrderCount": item["settleOrderCount"],
                "roi": round(item["roi"], 4),
                "roiAvailable": item["roi"] > 0,
                "roiLowSample": item["cost"] < ROI_MIN_COST,
                "zeroDeal": item["roi"] <= 0,
                "refundRate": round(item["refundRate"], 2),
                "inPlan": item.get("inPlan"),
                "adjustable": item.get("adjustable"),
                "materialStatusLabel": item.get("materialStatusLabel") or "",
                "materialSourceLabel": item.get("materialSourceLabel") or "",
                "sessionCrossDay": bool(item.get("sessionCrossDay")),
            }
        )

    # 抖音主页视频链接（授权抖音号）：素材榜标题可直接跳转；本地素材没有链接
    links = material_pool_service.aweme_link_map(
        db, {(item["advertiserId"], item["materialId"]) for item in items}
    )
    for item in items:
        item["awemeUrl"] = links.get((item["advertiserId"], item["materialId"]), "")

    return {
        "generatedAt": utcnow().isoformat(timespec="seconds"),
        "materialSort": sort,
        "materialLimit": limit,
        "liveAccountCount": len(accounts),
        "sessionCrossDay": bool(cross_day_accounts),
        "sessionCrossDayAccounts": cross_day_accounts,
        "sessionCrossDayNote": (
            f"{len(cross_day_accounts)} 个在播账户本场跨天（开播早于今日 00:00），"
            "素材与消耗按开播时间 → 现在整段累计（含昨日）"
            if cross_day_accounts
            else ""
        ),
        "items": items,
        "errors": errors,
        "notes": {
            "scope": "直播口径：只含直播视频素材（OVERALL_ROI_LIVE_MATERIAL_VIDEO）与直播间画面（OVERALL_ROI_LIVE_MATERIAL_LIVE），商品素材不进入；按账户本场（开播所在整点→现在）聚合，本场跨天时按开播时间整段累计（含昨日）。",
            "order": "按 ROI 排序时，无成交（ROI 为 0）与消耗不足 1 元的素材排在末尾并标注；按消耗排序时按本场消耗降序。",
            "adjustable": "「未加入投放」= 该素材不在全域计划素材清单里（既没手动加入、也不可调控），但它全域也会自动拿去测并产生消耗，所以消耗照常显示；要追投需先在千川「我的视频」里手动加入全域投放。",
        },
    }


__all__ = [
    "build_board",
    "build_room_card",
    "build_control_tasks",
    "BoardBusyError",
    "WINDOW_MINUTES",
    "MAX_BOARD_ACCOUNTS",
    "ROOM_CARD_CACHE_TTL_SECONDS",
    "BOARD_GLOBAL_CONCURRENCY",
]
