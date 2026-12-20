"""素材盯盘：当前小时 / 本场直播期间的素材级消耗、成交、净成交与 1h 退款率。

口径（2026-11-13 实测于账户 1721805372122123）：
1. 素材小时维度用 dimensions=["range_stat_time_hour"]，值形如 "23:00 ~ 24:00"；
   传 stat_time_hour 会报 40000。素材级 data_topic 三档：
   - OVERALL_ROI_LIVE_MATERIAL_VIDEO：直播视频素材，维度 hour + material_id + 素材名；
   - OVERALL_ROI_PRODUCT_MATERIAL：商品素材，维度 hour + material_id（不支持素材名维度）；
   - OVERALL_ROI_LIVE_MATERIAL_LIVE：直播间画面，只支持 hour 维度，一条小时桶一行。
   VIDEO / PRODUCT 必填筛选 roi2_material_type_v3；实测 type=3 与 ad/material/get
   （material_type=VIDEO）的素材 id 重合 35/36，确认 3=视频素材；type=1/2 为图片素材，
   不可追投，不纳入盯盘表。
2. 本场直播开始时间：以直播计划状态变更时间为事实口径——开播时 status 转 DELIVERY_OK，
   由 live_status_service 每 60 秒探测并只追加落库，取「非投放态 → DELIVERY_OK」的首次
   观测时间（精度 ±1 分钟）。状态历史不足时（服务刚上线）回落到「当日与最新小时桶连续、
   且有消耗的最早小时桶」推定口径，并在 sessionStartBasis / sessionNote 里标明是推定。
3. 净成交金额只有「1 小时净成交」口径（total_order_settle_amount_for_roi2_1h），
   界面不得出现「24小时净成交」。
4. 官方退款率字段 total_refund_order_gmv_for_roi2_1h_rate 在素材维度恒为 0（实测），
   退款率一律自算：1h 退款额 ÷ 整体成交金额。
5. 各 topic 的金额字段口径不同：OVERALL_ROI_LIVE_MATERIAL_LIVE 里
   total_pay_order_gmv_include_coupon_for_roi2 单位是分（比真实值大 100 倍），
   画面素材的整体成交金额 / 成交单数必须取 *_fork 字段；展示 / 点击取
   live_show_count_exclude_video_for_roi2 / live_watch_count_exclude_video_for_roi2。
6. 追投状态不在这里拉：前端复用 /batch/control-tasks（fetch_control_tasks）按素材 id 匹配，
   匹配不到显示「未追投」，任务已过投放结束时间显示「调控结束」。
7. 报表 material_id 可能返回 "-"（未匹配素材），按「未知素材」单独展示，不并入任何素材。
"""
import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource import limiter
from app.datasource.auth import resolve_access_token
from app.services import live_status_service

logger = logging.getLogger(__name__)

DATA_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/data/get/"
PLAN_PATH = "/open_api/v1.0/qianchuan/uni_promotion/list/"
MATERIAL_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/"
CONTROL_TASK_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/control_task/list/"
TOPIC = "OVERALL_ROI_LIVE_MATERIAL_VIDEO"
PRODUCT_TOPIC = "OVERALL_ROI_PRODUCT_MATERIAL"
SCREEN_TOPIC = "OVERALL_ROI_LIVE_MATERIAL_LIVE"
# 素材/画面维度的「追投消耗」字段：按小时窗口返回的是窗口内增量。
ASSIST_COST_FIELD = "additional_delivery_stat_cost_for_roi2_assist"

# 各 data_topic 的指标字段口径不同，必须按来源分别取字段：
# - VIDEO / PRODUCT：整体成交金额 total_pay_order_gmv_include_coupon_for_roi2 单位为元；
# - SCREEN（OVERALL_ROI_LIVE_MATERIAL_LIVE）：同名非 fork 字段单位为分（实测放大 100 倍），
#   整体成交金额 / 成交单数必须用 *_fork 字段；展示 / 点击用 exclude_video 字段，
#   对应千川后台「直播间画面」的“整体展示次数 / 整体点击次数”。
_VIDEO_METRIC_FIELDS = {
    "cost": "stat_cost_for_overall_roi2",
    "roi": "total_prepay_and_pay_settle_overall_roi2_1h",
    "settleAmount": "total_order_settle_amount_for_roi2_1h",
    "settleOrderCount": "total_order_settle_count_for_roi2_1h",
    "payOrderCount": "total_pay_order_count_for_roi2",
    "gmv": "total_pay_order_gmv_include_coupon_for_roi2",
    "refundAmount": "total_refund_order_gmv_for_roi2_1h_all",
    "refundOrderCount": "total_refund_order_count_for_roi2_1h",
}
_SCREEN_METRIC_FIELDS = {
    "cost": "stat_cost_for_overall_roi2",
    "roi": "total_prepay_and_pay_settle_overall_roi2_1h",
    "settleAmount": "total_order_settle_amount_for_roi2_1h",
    "settleOrderCount": "total_order_settle_count_for_roi2_1h",
    "payOrderCount": "total_pay_order_count_for_roi2_fork",
    "gmv": "total_pay_order_gmv_include_coupon_for_roi2_fork",
    "refundAmount": "total_refund_order_gmv_for_roi2_1h_all",
    "refundOrderCount": "total_refund_order_count_for_roi2_1h",
    "showCount": "live_show_count_exclude_video_for_roi2",
    "clickCount": "live_watch_count_exclude_video_for_roi2",
}
# 画面主题的「核心字段」兜底集：只保留盯盘表实际展示的成本 / ROI / 净成交。
# 平台对画面主题的部分可选指标（展示、点击、退款）偶发返回
# code=40000「下游依赖服务相关错误」；去掉可选字段重试一次即可恢复，
# 缺失字段按 0 处理，不影响本表展示列。展示/点击仅用于其他视图，不在这里兜底。
_SCREEN_CORE_METRIC_FIELDS = {
    key: _SCREEN_METRIC_FIELDS[key]
    for key in ("cost", "roi", "settleAmount", "settleOrderCount", "payOrderCount", "gmv")
}


def source_metric_fields(source_key: str) -> dict:
    """来源 → 逻辑指标名 → 平台字段名。画面主题金额单位为分，必须走 *_fork 字段。"""
    return _SCREEN_METRIC_FIELDS if source_key == "live_screen" else _VIDEO_METRIC_FIELDS


# 素材来源：data_topic + 素材类型筛选（实测 3=视频素材，1/2=图片素材，图片不可追投不纳入）
MATERIAL_SOURCES = [
    {
        "key": "live_video",
        "label": "直播视频素材",
        "topic": TOPIC,
        "dimensions": [
            "range_stat_time_hour",
            "material_id",
            "roi2_material_video_name",
            "material_create_time_v2",
        ],
        "materialType": "3",
        "metrics": _VIDEO_METRIC_FIELDS,
    },
    {
        "key": "product_video",
        "label": "商品素材·视频",
        "topic": PRODUCT_TOPIC,
        "dimensions": ["range_stat_time_hour", "material_id"],
        "materialType": "3",
        "metrics": _VIDEO_METRIC_FIELDS,
    },
]

SORT_FIELDS = {
    "cost": "stat_cost_for_overall_roi2",
    "roi": "total_prepay_and_pay_settle_overall_roi2_1h",
    "settle": "total_order_settle_amount_for_roi2_1h",
}

# 批量调控直播素材表的指标维度：本场 / 今日 / 近三天（不含当天）。
# 「本场」沿用开播整点 → 现在（或下播）的整段口径；另外两个是自然日口径。
PERIOD_LABELS = {
    "session": "本场",
    "today": "今日",
    "yesterday": "昨日",
    "last3": "近三天（不含当天）",
    "last7": "近 7 天",
    "last30": "近 30 天",
    "custom": "自定义",
}
PERIOD_LAST3_DAYS = 3
CUSTOM_MAX_DAYS = 90

DATA_TTL_SECONDS = 300
META_TTL_SECONDS = 1800
MAX_META_PAGES = 6  # 单个 ad 最多翻 6 页（600 条）；实测 4 页覆盖当前小时全部素材
MAX_TASK_PAGES = 8
MAX_AD_IDS = 5  # 全域推广账户通常只有 1 个在投计划，留余量
# 本场直播按小时 x 素材聚合：实测单 topic 单日可达 1790 行（page_size 上限 200）。
# 为保证低消耗素材不被截断，最多翻 20 页（4000 行）——跨天场次把昨日与今日的桶
# 放在同一次请求里返回，行数接近翻倍；只有实际 total_page 需要时才会多翻页。
# 分页并发 8，配合下面的 40100 全局限流退避，在高并发被平台限流时统一降速而不是各自重试。
MAX_SESSION_PAGES = 20
SESSION_PAGE_SIZE = 200
PAGE_WORKERS = 8

# 当日素材全量行缓存：本场素材榜、5 分钟快照采样共用同一份拉取结果，
# 避免「抽屉打开 + 定时采样」把同一个 topic 拉两遍。
DAY_ROW_SOURCES = MATERIAL_SOURCES + [
    {
        "key": "live_screen",
        "label": "直播间画面",
        "topic": SCREEN_TOPIC,
        "dimensions": ["range_stat_time_hour"],
        "materialType": "",
        "metrics": _SCREEN_METRIC_FIELDS,
    }
]
# 大屏 / 盯盘只直播侧：商品素材（OVERALL_ROI_PRODUCT_MATERIAL）只有批量调控
# 「商品追投」需要，不进入盯盘取数链路，也不再写入 5 分钟快照。
LIVE_DAY_SOURCES = [source for source in DAY_ROW_SOURCES if source["key"] != "product_video"]

MATERIAL_STATUS_LABELS = {
    "DELIVERY_OK": "投放中",
    "DELIVERY_NOT": "不可投",
    "EXCLUDE": "已排除",
    "DELETED": "已删除",
}

def _page_pool(max_workers: int) -> ThreadPoolExecutor:
    """分页线程池：继承调用方的前后台通道标记。

    大屏前台取数保持原速度；快照/补采等后台链路的分页 worker 也标记为后台，
    受后台 QPS 与并发闸门约束，不会因为一次多页拉取把前台配额挤没。
    """
    background = limiter.is_background()
    return ThreadPoolExecutor(
        max_workers=max_workers,
        initializer=(lambda: limiter.mark_background()) if background else None,
    )


_DATA_CACHE: dict[str, dict] = {}
_META_CACHE: dict[str, dict] = {}
# 每个账户按「起点 + 来源组合」保留多份当日行缓存：
# 大屏本场（开播整点起）与调控任务明细（任务最早创建时间起）起点不同，
# 共用一份会互相覆盖，导致后打开的一方必然重新翻页。多份共存后各自都能命中。
_DAY_CACHE: dict[str, list[dict]] = {}
DAY_ROW_CACHE_KEEP_SECONDS = 600

# 直播间画面失败冷却：用户实测会出现 code=40000「下游依赖服务相关错误」。
# 该来源是可选来源（画面只占素材一档），失败后 N 分钟内直接跳过、标记降级，
# 等冷却结束再试，避免 30 秒一轮的盯盘反复撞同一个错误接口把上游打拥挤。
SCREEN_COOLDOWN_SECONDS = 300
SCREEN_RETRYABLE_CODES = ("40000", "429", "500", "502", "503", "504")
_SCREEN_COOLDOWN: dict[str, dict] = {}
_SCREEN_COOLDOWN_LOCK = threading.Lock()


def screen_cooldown_state(advertiser_id: str) -> dict:
    """该账户直播间画面的冷却状态（冷却中则本轮不再请求画面来源）。"""
    with _SCREEN_COOLDOWN_LOCK:
        entry = _SCREEN_COOLDOWN.get(advertiser_id)
        if not entry:
            return {
                "active": False,
                "until": "",
                "remainingSeconds": 0,
                "lastError": "",
            }
        remaining = int(float(entry.get("until") or 0) - time.time())
        if remaining <= 0:
            _SCREEN_COOLDOWN.pop(advertiser_id, None)
            return {
                "active": False,
                "until": "",
                "remainingSeconds": 0,
                "lastError": "",
            }
        until = datetime.fromtimestamp(float(entry["until"])).strftime("%Y-%m-%d %H:%M:%S")
        return {
            "active": True,
            "until": until,
            "remainingSeconds": remaining,
            "lastError": str(entry.get("error") or ""),
        }


def clear_screen_cooldown(advertiser_id: str = "") -> None:
    """清空画面冷却（测试或手动恢复用；不传账户则清全部）。"""
    with _SCREEN_COOLDOWN_LOCK:
        if advertiser_id:
            _SCREEN_COOLDOWN.pop(advertiser_id, None)
        else:
            _SCREEN_COOLDOWN.clear()


def note_screen_failure(advertiser_id: str, error: str) -> None:
    """按错误类型决定是否进入冷却：40000/429/5xx 才冷却，其他错误照常每轮重试。"""
    text = str(error or "")
    if not any(code in text for code in SCREEN_RETRYABLE_CODES):
        return
    with _SCREEN_COOLDOWN_LOCK:
        _SCREEN_COOLDOWN[advertiser_id] = {
            "until": time.time() + SCREEN_COOLDOWN_SECONDS,
            "error": text[:200],
            "at": time.time(),
        }
    logger.warning(
        "直播间画面进入冷却 advertiser_id=%s %ss 内跳过：%s",
        advertiser_id,
        SCREEN_COOLDOWN_SECONDS,
        text[:200],
    )

# 千川出站请求统一走 datasource.limiter：并发 ≤3、QPS 间隔、40100 全局冷却，
# 与商品目录补采/报表接口共享，避免各模块各自重试放大限流。


def _access_token(db) -> str:
    return resolve_access_token(db)


def _get(
    path: str,
    params: dict,
    token: str,
    retries: int = 2,
    max_wait: float | None = None,
    ttl: float | None = None,
) -> tuple[dict | None, str]:
    """同键并发请求合并为一次，避免分页并发把同一个查询重复打到千川。

    max_wait：交互式读路径的等待预算，排队/冷却超出即放弃（不阻塞请求线程）；
    ttl：显式指定结果复用秒数（计划列表这类分钟级不变的头信息可用 60 秒）。
    """
    key = (
        "material_get",
        path,
        tuple(sorted((str(k), str(v)) for k, v in params.items())),
    )
    try:
        return limiter.coalesce(
            key,
            lambda: _get_uncached(path, params, token, retries, max_wait),
            ttl=float(
                ttl
                if ttl is not None
                else getattr(settings, "qc_request_dedupe_ttl_seconds", 0.0)
            ),
            cache_if=lambda result: result[0] is not None,
            max_wait=max_wait,
        )
    except limiter.WaitBudgetExceeded as exc:
        # 等待同键请求合并结果也超预算：按取数失败返回，调用方走缓存/稍后重试
        return None, str(exc)


def _get_uncached(
    path: str,
    params: dict,
    token: str,
    retries: int = 2,
    max_wait: float | None = None,
) -> tuple[dict | None, str]:
    url = f"{settings.qc_api_base}{path}?{urllib.parse.urlencode(params, doseq=True)}"
    account = str(params.get("advertiser_id") or "")
    limiter.set_label(path)
    last_error = ""
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, headers={"Access-Token": token})
            # 全局限流：与商品目录补采/报表接口共享并发、QPS 与 40100 冷却。
            with limiter.open_keepalive(
                request, timeout=20, account=account, max_wait=max_wait
            ) as response:
                body = json.loads(response.read().decode("utf-8"))
            code = int(body.get("code", -1))
            limiter.note_error(code)
            if code == 0:
                limiter.note_ok()
                return body, ""
            # 平台 request_id 是对账/查工单的唯一线索，错误原文必须带上，不能吞掉
            request_id = str(body.get("request_id") or body.get("log_id") or "").strip()
            rid_text = f" request_id={request_id}" if request_id else ""
            if code == 40100:
                last_error = "40100 系统请求频率超限" + rid_text
                limiter.note_rate_limited()
                # 冷却由共享窗口统一控制，continue 后会在下一个 slot 等待
                if attempt < retries:
                    continue
                return None, last_error
            help_message = str(body.get("help_message") or "").strip()
            message = str(body.get("message") or "").strip()
            # 400153 只回笼统的「请求参数设置错误」，平台把具体字段放在 help_message 里，
            # 必须连同请求参数一起留痕，否则无法定位是哪一路 data_topic/字段传错。
            if code == 400153:
                logger.warning(
                    "千川报表 400153 path=%s params=%s help_message=%s",
                    path,
                    params,
                    help_message,
                )
                # 平台偶发把参数校验失败当作 400153 返回（同一请求重试即恢复），
                # 与 40100 一样短暂退避重试；持续失败仍把 help_message 原样透出。
                if attempt < retries:
                    limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)
                    continue
            detail = message + (f"（{help_message}）" if help_message and help_message != message else "")
            return None, f"code={code} {detail}".strip() + rid_text
        except limiter.WaitBudgetExceeded as exc:
            # 这次请求的等待预算不够等冷却，立刻返回，让调用方走本地缓存/稍后重试
            return None, str(exc)
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last_error = f"网络异常: {exc}"
        if attempt < retries:
            limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)
    return None, last_error


def _gv(value):
    if isinstance(value, dict):
        return value.get("ValueStr") if value.get("ValueStr") not in (None, "") else value.get("Value")
    return value


def _num(value) -> float:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _hour_window(now: datetime) -> tuple[str, str, str]:
    start = now.replace(minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=1)
    return (
        start.strftime("%Y-%m-%d %H:%M:%S"),
        now.strftime("%Y-%m-%d %H:%M:%S"),
        f"{start:%H}:00~{end:%H}:00",
    )


def _sort_rows(rows: list[dict], sort: str) -> list[dict]:
    if sort == "roi":
        # ROI 大量 0 值时顺序不稳定，必须用消耗做二级排序
        return sorted(rows, key=lambda item: (-item["roi"], -item["cost"]))
    if sort == "settle":
        return sorted(rows, key=lambda item: (-item["settleAmount"], -item["cost"]))
    return sorted(rows, key=lambda item: (-item["cost"], -item["settleAmount"]))


def _hour_start(hour_text, day: datetime | None = None) -> datetime | None:
    """把 '23:00 ~ 24:00' 解析为 day 当天的 23:00（day 默认今天）。

    千川返回的 range_stat_time_hour 可能是字符串，也可能是
    {"Value": "23:00 ~ 24:00", "ValueStr": "23:00 ~ 24:00"} 这种字典。
    不先取值会导致解析失败、任务时间窗过滤整体失效（把全天消耗都算进窗口）。
    """
    value = _gv(hour_text)
    text = str(value or "").split("~")[0].strip()
    if not text:
        return None
    try:
        hour, minute = text.split(":")
        return (day or datetime.now()).replace(
            hour=int(hour) % 24, minute=int(minute), second=0, microsecond=0
        )
    except (TypeError, ValueError):
        return None


def _row_hour(item: dict) -> datetime | None:
    """小时桶所属的本地整点，优先用带日期的 stat_time_hour 定日。

    跨天窗口下同一钟点会在昨天与今天各出现一次，只按 range_stat_time_hour
    （'23:00 ~ 24:00'，不带日期）解析会把昨日的桶错算成今天。
    stat_time_hour 形如 '2026-11-24 20:00'；Value 可能是毫秒时间戳（UTC）。
    """
    dims = item.get("dimensions") or {}
    stat = dims.get("stat_time_hour")
    text = ""
    if isinstance(stat, dict):
        text = str(stat.get("ValueStr") or "").strip()
        if not text and str(stat.get("Value") or "").isdigit():
            try:
                return datetime.utcfromtimestamp(int(stat["Value"]) / 1000) + timedelta(hours=8)
            except (TypeError, ValueError, OSError):
                return None
    elif stat not in (None, ""):
        text = str(stat).strip()
    if text:
        try:
            return datetime.strptime(text, "%Y-%m-%d %H:%M")
        except ValueError:
            return None
    return _hour_start(dims.get("range_stat_time_hour"))


def _utc_iso_to_local(text: str) -> datetime | None:
    """库内状态事件时间是 UTC，小时桶是北京时间，比较前统一转本地。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw) + timedelta(hours=8)
    except ValueError:
        return None


def _dedupe_rows(rows: list[dict]) -> list[dict]:
    """按「带日期小时桶 + 素材」去重，保证跨天时零点桶只计一次。

    只在 stat_time_hour（带日期）存在时去重：缺该维度时同一钟点在两天无法区分，
    盲目去重会把昨天与今天的同名桶合并，反而少算。
    """
    seen: set[tuple] = set()
    result: list[dict] = []
    for item in rows:
        dims = item.get("dimensions") or {}
        stat_time = str(_gv(dims.get("stat_time_hour")) or "").strip()
        if not stat_time:
            result.append(item)
            continue
        key = (
            stat_time,
            str(_gv(dims.get("material_id")) or ""),
            str(_gv(dims.get("roi2_material_video_name")) or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _fetch_source_rows(
    advertiser_id: str,
    token: str,
    source: dict,
    start_time: str,
    end_time: str,
    paged: bool,
    max_pages: int,
    max_wait: float | None = None,
) -> tuple[list[dict], str]:
    filters = (
        [{"field": "roi2_material_type_v3", "operator": 7, "values": [source["materialType"]]}]
        if source.get("materialType")
        else []
    )
    metric_fields = list(
        dict.fromkeys((source.get("metrics") or source_metric_fields(source["key"])).values())
    )

    def _page(page: int, metrics: list[str]) -> tuple[list[dict], int, str]:
        body, err = _get(
            DATA_PATH,
            {
                "advertiser_id": advertiser_id,
                "data_topic": source["topic"],
                "data_period": settings.report_data_period,
                "dimensions": json.dumps(source["dimensions"]),
                "metrics": json.dumps(metrics),
                "filters": json.dumps(filters),
                "order_by": json.dumps([{"type": 2, "field": SORT_FIELDS["cost"]}]),
                "start_time": start_time,
                "end_time": end_time,
                "page": page,
                "page_size": SESSION_PAGE_SIZE,
            },
            token,
            max_wait=max_wait,
        )
        if body is None:
            return [], 1, err or "素材数据拉取失败"
        data = body.get("data") or {}
        info = data.get("page_info") or {}
        return data.get("rows") or [], int(info.get("total_page") or 1), ""

    first_rows, total_page, error = _page(1, metric_fields)
    if error and _should_retry_screen_with_core(source, error):
        # 画面主题整段指标查询被平台下游拒绝时，缩到核心指标（成本/ROI/净成交）重试一次；
        # 成功则照常出画面行，不再把 code=40000 抛给页面。
        core_metrics = list(dict.fromkeys(_SCREEN_CORE_METRIC_FIELDS.values()))
        logger.warning(
            "直播间画面整段字段查询失败，改用核心 %s 个字段重试：advertiser_id=%s "
            "data_topic=%s dimensions=%s filters=%s 窗口=%s~%s 原错误=%s",
            len(core_metrics),
            advertiser_id,
            source["topic"],
            source["dimensions"],
            filters,
            start_time,
            end_time,
            error,
        )
        first_rows, total_page, error = _page(1, core_metrics)
        if not error:
            metric_fields = core_metrics
    if error:
        # 失败必须留痕完整请求（不含 token），否则线上只能看到「code=40000」无法定位字段/窗口
        logger.warning(
            "素材报表取数失败 source=%s advertiser_id=%s data_topic=%s data_period=%s "
            "dimensions=%s metrics=%s filters=%s order_by=%s 窗口=%s~%s page_size=%s error=%s",
            source["key"],
            advertiser_id,
            source["topic"],
            settings.report_data_period,
            source["dimensions"],
            metric_fields,
            filters,
            [{"type": 2, "field": SORT_FIELDS["cost"]}],
            start_time,
            end_time,
            SESSION_PAGE_SIZE,
            error,
        )
        return [], error
    if not paged or total_page <= 1:
        return _dedupe_rows(first_rows), ""

    pages = range(2, min(total_page, max_pages) + 1)
    rows = list(first_rows)
    with _page_pool(PAGE_WORKERS) as pool:
        for batch, _, err in pool.map(lambda page: _page(page, metric_fields), pages):
            if err:
                error = err
                continue
            rows.extend(batch)
    return _dedupe_rows(rows), error


def _should_retry_screen_with_core(source: dict, error: str) -> bool:
    """画面主题遇平台下游 40000/400153 时用核心字段重试；其它来源保持原样。"""
    if source.get("key") != "live_screen":
        return False
    text = str(error or "")
    return any(
        token in text
        for token in ("code=40000", "code=400153", "code=50000", "下游依赖")
    )


def _explicit_day(window_start: str) -> datetime:
    """从显式窗口起点取日期；禁止用隐式「今日」兜底。"""
    return datetime.strptime(str(window_start)[:10], "%Y-%m-%d")


def _report_rows_with_filters(
    db,
    advertiser_id: str,
    topic: str,
    dimensions: list[str],
    metrics: list[str],
    filters: list[dict],
    start_time: str,
    end_time: str,
    max_wait: float | None = None,
    max_pages: int = MAX_SESSION_PAGES,
) -> tuple[list[dict], str]:
    """按显式窗口与过滤条件拉报表原始行（素材 / 画面追投消耗专用）。

    素材查询必须带 material_id in (...) 过滤，否则整份素材日报翻页会撞总频控 40100。
    """
    token = _access_token(db)
    if not token:
        return [], "缺少千川 access_token，无法拉取追投消耗"

    def _page(page: int) -> tuple[list[dict], int, str]:
        body, err = _get(
            DATA_PATH,
            {
                "advertiser_id": advertiser_id,
                "data_topic": topic,
                "data_period": settings.report_data_period,
                "dimensions": json.dumps(dimensions),
                "metrics": json.dumps(metrics),
                "filters": json.dumps(filters or []),
                "order_by": json.dumps([{"type": 2, "field": ASSIST_COST_FIELD}]),
                "start_time": start_time,
                "end_time": end_time,
                "page": page,
                "page_size": SESSION_PAGE_SIZE,
            },
            token,
            max_wait=max_wait,
        )
        if body is None:
            return [], 1, err or "追投消耗拉取失败"
        data = body.get("data") or {}
        info = data.get("page_info") or {}
        return data.get("rows") or [], int(info.get("total_page") or 1), ""

    first_rows, total_page, error = _page(1)
    if error:
        return [], error
    rows = list(first_rows)
    pages = range(2, min(total_page, max_pages) + 1)
    if pages:
        with _page_pool(PAGE_WORKERS) as pool:
            for batch, _, err in pool.map(_page, pages):
                if err:
                    error = err
                    continue
                rows.extend(batch)
    return _dedupe_rows(rows), error


# 任务内消耗归属报表短缓存：数据按小时桶更新，同一组素材/窗口 3 分钟内结果一致。
# 面板强制刷新（force）时不再重复打 data/get；写操作后由 invalidate_day_cache 一并清理。
ASSIST_CACHE_TTL_SECONDS = int(getattr(settings, "qc_assist_cache_seconds", 180) or 180)
ASSIST_CACHE_MAX_ENTRIES = 400
_ASSIST_CACHE: dict[str, dict] = {}
_ASSIST_CACHE_LOCK = threading.Lock()


def _assist_cache_key(advertiser_id: str, kind: str, start: str, end: str, ids: list[str]) -> str:
    raw = f"{advertiser_id}|{kind}|{start}|{end}|" + ",".join(ids)
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]
    return f"{advertiser_id}:{kind}:{digest}"


def _assist_cache_get(key: str) -> dict | None:
    entry = _ASSIST_CACHE.get(key)
    if not entry:
        return None
    if time.time() - entry["at"] > ASSIST_CACHE_TTL_SECONDS:
        _ASSIST_CACHE.pop(key, None)
        return None
    entry["hits"] = entry.get("hits", 0) + 1
    return entry["value"]


def _assist_cache_set(key: str, value: dict) -> None:
    with _ASSIST_CACHE_LOCK:
        if len(_ASSIST_CACHE) >= ASSIST_CACHE_MAX_ENTRIES:
            # 简单 FIFO 淘汰，避免进程常驻字典无界增长
            for stale_key in list(_ASSIST_CACHE)[: ASSIST_CACHE_MAX_ENTRIES // 4]:
                _ASSIST_CACHE.pop(stale_key, None)
        _ASSIST_CACHE[key] = {"at": time.time(), "value": value}


def invalidate_assist_cache(advertiser_id: str) -> None:
    prefix = f"{advertiser_id}:"
    with _ASSIST_CACHE_LOCK:
        for key in [item for item in _ASSIST_CACHE if item.startswith(prefix)]:
            _ASSIST_CACHE.pop(key, None)


def video_assist_hourly(
    db,
    advertiser_id: str,
    material_ids: list[str],
    window_start: str,
    window_end: str,
    max_wait: float | None = None,
) -> dict:
    """19 位视频素材在显式窗口内的逐小时追投消耗。

    返回 costs：{(material_id, 'YYYY-MM-DD HH:00'): 消耗}；hours 为出现过的整点。
    只查任务 material_list 里的素材 ID，接口行数受 material_id in (...) 限制。
    """
    ids = sorted(
        {str(mid) for mid in material_ids if str(mid).isdigit() and len(str(mid)) == 19}
    )
    result = {"costs": {}, "hours": [], "error": ""}
    if not ids:
        return result
    cache_key = _assist_cache_key(advertiser_id, "video", window_start, window_end, ids)
    cached = _assist_cache_get(cache_key)
    if cached is not None:
        return cached
    rows, error = _report_rows_with_filters(
        db,
        advertiser_id,
        TOPIC,
        ["material_id", "range_stat_time_hour"],
        [ASSIST_COST_FIELD],
        [
            {"field": "roi2_material_type_v3", "operator": 7, "values": ["3"]},
            {"field": "material_id", "operator": 7, "values": ids},
        ],
        window_start,
        window_end,
        max_wait=max_wait,
    )
    day = _explicit_day(window_start)
    costs: dict[tuple[str, str], float] = {}
    for item in rows:
        dims = item.get("dimensions") or {}
        metrics = item.get("metrics") or {}
        material_id = str(_gv(dims.get("material_id")) or "")
        hour = _hour_start(dims.get("range_stat_time_hour"), day)
        if not material_id or hour is None:
            continue
        key = hour.strftime("%Y-%m-%d %H:00")
        costs[(material_id, key)] = costs.get((material_id, key), 0.0) + _num(
            _gv(metrics.get(ASSIST_COST_FIELD))
        )
    result["costs"] = costs
    result["hours"] = sorted({key for _, key in costs})
    result["error"] = error
    # 只缓存成功结果：error 时下次仍要重试，不能把失败缓存 3 分钟
    if not error:
        _assist_cache_set(cache_key, result)
    return result


def screen_assist_hourly(
    db,
    advertiser_id: str,
    window_start: str,
    window_end: str,
    max_wait: float | None = None,
) -> dict:
    """直播间画面主题在显式窗口内的逐小时追投消耗（16 位画面素材的交叉校验口径）。"""
    cache_key = _assist_cache_key(advertiser_id, "screen", window_start, window_end, [])
    cached = _assist_cache_get(cache_key)
    if cached is not None:
        return cached
    rows, error = _report_rows_with_filters(
        db,
        advertiser_id,
        SCREEN_TOPIC,
        ["range_stat_time_hour"],
        [ASSIST_COST_FIELD],
        [],
        window_start,
        window_end,
        max_wait=max_wait,
    )
    day = _explicit_day(window_start)
    costs: dict[str, float] = {}
    for item in rows:
        dims = item.get("dimensions") or {}
        metrics = item.get("metrics") or {}
        hour = _hour_start(dims.get("range_stat_time_hour"), day)
        if hour is None:
            continue
        key = hour.strftime("%Y-%m-%d %H:00")
        costs[key] = costs.get(key, 0.0) + _num(_gv(metrics.get(ASSIST_COST_FIELD)))
    value = {"costs": costs, "hours": sorted(costs), "error": error}
    if not error:
        _assist_cache_set(cache_key, value)
    return value


def _accumulate(
    rows: list[dict],
    aggregated: dict[str, dict],
    source: dict,
    since: datetime | None = None,
    until: datetime | None = None,
) -> None:
    for item in rows:
        dims = item.get("dimensions") or {}
        metrics = item.get("metrics") or {}
        if since is not None or until is not None:
            hour = _row_hour(item)
            # 小时桶只有整点边界：开播在 14:03 时，14:00~15:00 桶必须整桶计入，
            # 否则本场会漏掉开播所在的那一小时（与千川「整场直播」口径不一致）。
            if since is not None and hour is not None and hour + timedelta(hours=1) <= since:
                continue
            # until 是开区间（近三天不含当天）：今日 00:00 起的桶一律不进入前三天口径
            if until is not None and hour is not None and hour >= until:
                continue
        material_id = str(_gv(dims.get("material_id")) or "")
        screen = source["key"] == "live_screen"
        unknown = not screen and material_id in ("", "-", "None")
        key = "LIVE_SCREEN" if screen else ("-" if unknown else material_id)
        fields = source.get("metrics") or source_metric_fields(source["key"])
        row = aggregated.setdefault(
            key,
            {
                "materialId": key,
                "unknownMaterial": unknown,
                "kind": source["key"],
                "kindLabel": source["label"],
                "name": "直播间画面"
                if screen
                else str(_gv(dims.get("roi2_material_video_name")) or "").strip(),
                "createTime": str(_gv(dims.get("material_create_time_v2")) or ""),
                "cost": 0.0,
                "settleAmount": 0.0,
                "roi": 0.0,
                "settleOrderCount": 0,
                "payOrderCount": 0,
                "gmv": 0.0,
                "refundAmount": 0.0,
                "refundOrderCount": 0,
                "showCount": 0,
                "clickCount": 0,
            },
        )
        row["cost"] += _num(_gv(metrics.get(fields["cost"])))
        row["settleAmount"] += _num(_gv(metrics.get(fields["settleAmount"])))
        row["settleOrderCount"] += _num(_gv(metrics.get(fields["settleOrderCount"])))
        row["payOrderCount"] += _num(_gv(metrics.get(fields["payOrderCount"])))
        row["gmv"] += _num(_gv(metrics.get(fields["gmv"])))
        row["refundAmount"] += _num(_gv(metrics.get(fields["refundAmount"])))
        row["refundOrderCount"] += _num(_gv(metrics.get(fields["refundOrderCount"])))
        if fields.get("showCount"):
            row["showCount"] += _num(_gv(metrics.get(fields["showCount"])))
        if fields.get("clickCount"):
            row["clickCount"] += _num(_gv(metrics.get(fields["clickCount"])))
        if not row["name"]:
            row["name"] = str(_gv(dims.get("roi2_material_video_name")) or "").strip()


def _attach_local_tags(db, advertiser_id: str, rows: list[dict]) -> None:
    """把本地素材标签库（material_tag_links）附到素材行。

    千川没有自定义素材标签接口，标签由本系统维护（与后台「标签管理」互不同步）。
    tags 为逗号拼接串（兼容旧展示），tagList 为 [{id,name}] 供前端多标签展示与筛选。
    """
    try:
        from app.services.material_tag_service import tags_by_material

        ids = [
            str(row.get("materialId"))
            for row in rows
            if str(row.get("materialId") or "").isdigit()
        ]
        mapping = tags_by_material(db, advertiser_id, ids) if ids else {}
        for row in rows:
            tags = mapping.get(str(row.get("materialId")), [])
            row["tags"] = ",".join(item["name"] for item in tags)
            row["tagList"] = tags
    except Exception:  # 标签只是筛选项，失败不影响榜单
        logger.debug("attach local tags failed", exc_info=True)


def _finalize_rows(aggregated: dict[str, dict]) -> list[dict]:
    rows = []
    for row in aggregated.values():
        # 汇总结算 ROI = 1h 净成交金额 ÷ 综合成本，与千川后台口径一致
        row["roi"] = row["settleAmount"] / row["cost"] if row["cost"] else 0.0
        # 官方退款率字段素材维度恒为 0，这里自算 1h 退款率
        row["refundRate"] = row["refundAmount"] / row["gmv"] * 100 if row["gmv"] else 0.0
        rows.append(row)
    return rows


def _session_start(rows_by_source: dict[str, list[dict]]) -> datetime | None:
    """推定本场开播时间：取与最新小时桶连续且有消耗的最早小时桶。

    接口不返回直播开始时间，只能用该可观测替代口径，界面必须标注「推定」。
    """
    costs: dict[datetime, float] = {}
    for rows in rows_by_source.values():
        for item in rows:
            hour = _row_hour(item)
            if hour is None:
                continue
            cost = _num(_gv((item.get("metrics") or {}).get("stat_cost_for_overall_roi2")))
            costs[hour] = costs.get(hour, 0.0) + cost
    active = {hour for hour, cost in costs.items() if cost > 0}
    if not active:
        return None
    start = max(active)
    while start - timedelta(hours=1) in active:
        start -= timedelta(hours=1)
    return start


def _sources_for_keys(source_keys: set[str] | None) -> list[dict]:
    """把来源 key 集合映射成待拉取的 source 定义；None 表示全部来源。"""
    if not source_keys:
        return list(DAY_ROW_SOURCES)
    return [source for source in DAY_ROW_SOURCES if source["key"] in source_keys]


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _fetch_day_rows(
    db,
    advertiser_id: str,
    now: datetime,
    max_age_seconds: int = DATA_TTL_SECONDS,
    max_pages: int = MAX_SESSION_PAGES,
    sources: list[dict] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    max_wait: float | None = None,
) -> dict:
    """拉取「起点 → 终点（默认现在）」指定 topic 的小时桶行，带进程内缓存。

    - sources：只拉指定来源；大屏只传直播来源，不再顺带拉商品素材。
      商品素材只有批量调控「商品追投」需要。
    - since：只拉本场窗口（开播整点 → 现在）；None=当日 00:00。
      大屏只展示本场数据，没必要为算本场总数把当天更早的页也翻一遍。
    - until：区间终点（近三天等历史口径）；None=现在。缓存命中还要求缓存终点不早于本次终点，
      避免把「只拉到昨天」的缓存复用给「要拉到今天」的请求。
    - 缓存命中条件：覆盖请求来源、页数足够、缓存起点不晚于本次请求起点、终点不早于本次终点，
      这样 5 分钟快照预热的「当日全量」缓存可以直接被大屏的本场请求复用。
    """
    wanted = list(sources) if sources else list(DAY_ROW_SOURCES)
    wanted_keys = {source["key"] for source in wanted}
    # 画面冷却中：本轮不再请求 live_screen（返回降级标记），等冷却结束自动恢复
    cooling_before = (
        screen_cooldown_state(advertiser_id)
        if "live_screen" in wanted_keys
        else {"active": False}
    )
    if cooling_before.get("active"):
        wanted = [source for source in wanted if source["key"] != "live_screen"]
        wanted_keys.discard("live_screen")
    start_local = (since or _day_start(now)).replace(minute=0, second=0, microsecond=0)
    end_local = until or now

    # 只有显式指定历史区间（until）时才要求缓存终点覆盖该区间；
    # 「拉到当前时刻」的请求由 max_age_seconds 控制新鲜度，否则缓存永远不可能命中
    # （任何缓存终点都早于下一次请求的 now）。
    cached = _best_day_cache(
        advertiser_id, now, start_local, wanted_keys, max_pages, max_age_seconds, until
    )
    if cached is not None:
        # 采样器（当日全量）可直接复用给大屏（本场子集），避免同一 topic 重复翻页
        return {**cached, "cached": True}

    token = _access_token(db)
    if not token:
        return {
            "rowsBySource": {},
            "errors": ["缺少千川 access_token，无法拉取素材数据"],
            "sourceErrors": {},
            "fetchedAtLocal": now,
            "fetchedAtUtc": utcnow(),
            "cached": False,
        }

    start_time = f"{start_local:%Y-%m-%d %H:%M:%S}"
    end_time = end_local.strftime("%Y-%m-%d %H:%M:%S")
    # 各 topic 相互独立，并发拉取，缩短等待
    with _page_pool(len(wanted)) as pool:
        results = list(
            pool.map(
                lambda src: _fetch_source_rows(
                    advertiser_id, token, src, start_time, end_time, True, max_pages, max_wait
                ),
                wanted,
            )
        )
    rows_by_source: dict[str, list[dict]] = {}
    errors: list[str] = []
    source_errors: dict[str, str] = {}
    for source, (rows, error) in zip(wanted, results):
        rows_by_source[source["key"]] = rows
        if error:
            errors.append(f"{source['label']}：{error}")
            source_errors[source["key"]] = error
    # 40000/429/5xx 进入冷却；冷却期内不再请求画面，直接标降级并告诉前端何时重试
    if source_errors.get("live_screen"):
        note_screen_failure(advertiser_id, source_errors["live_screen"])
    cooling_after = screen_cooldown_state(advertiser_id)
    screen_cooldown_until = ""
    screen_cooldown_ts = 0.0
    if cooling_after.get("active"):
        screen_cooldown_until = cooling_after["until"]
        screen_cooldown_ts = time.time() + float(cooling_after["remainingSeconds"])
        if "live_screen" not in rows_by_source:
            message = (
                "直播间画面接口冷却中（"
                f"{cooling_after['lastError'] or '平台返回错误'}），"
                f"{cooling_after['remainingSeconds']} 秒后自动重试"
            )
            source_errors.setdefault("live_screen", message)
            if message not in errors:
                errors.append(f"直播间画面：{message}")
    entry = {
        "rowsBySource": rows_by_source,
        "errors": errors,
        "sourceErrors": source_errors,
        "fetchedAtLocal": now,
        "fetchedAtUtc": utcnow(),
        "maxPages": max_pages,
        "startLocal": start_local,
        "endLocal": end_local,
        "sources": sorted(wanted_keys),
        # 画面冷却到期时间：缓存命中时若已过冷却，不能沿用「无画面」的旧结果
        "screenCooldownUntil": screen_cooldown_until,
        "screenCooldownTs": screen_cooldown_ts,
        "cached": False,
    }
    _store_day_cache(advertiser_id, entry, now)
    return entry


def _best_day_cache(
    advertiser_id: str,
    now: datetime,
    start_local: datetime,
    wanted_keys: set[str],
    max_pages: int,
    max_age_seconds: int,
    end_local: datetime | None = None,
) -> dict | None:
    """在账户的多份缓存里挑一份能覆盖本次请求的。

    条件：起点不晚于请求起点、来源覆盖、页数足够、未过期；
    显式历史区间（end_local 非空）还要求缓存终点覆盖该区间。
    满足时优先用起点最晚的那份（冗余行最少）。
    """
    best = None
    for cached in _DAY_CACHE.get(advertiser_id) or []:
        cached_keys = set((cached.get("rowsBySource") or {}).keys())
        if (
            (cached.get("startLocal") or _day_start(now)) <= start_local
            and wanted_keys <= cached_keys
            and cached.get("maxPages", 0) >= max_pages
            and (now - cached["fetchedAtLocal"]).total_seconds() < max_age_seconds
        ):
            # 冷却期内存下的「无画面」缓存，冷却结束后必须重新回源，不能继续复用
            cooldown_ts = float(cached.get("screenCooldownTs") or 0)
            if cooldown_ts and cooldown_ts <= time.time():
                continue
            if end_local is not None:
                cached_end = cached.get("endLocal")
                if cached_end is not None and cached_end < end_local:
                    continue
            if best is None or cached["startLocal"] > best["startLocal"]:
                best = cached
    return best


def _store_day_cache(advertiser_id: str, entry: dict, now: datetime) -> None:
    """写入新缓存：同「起点 + 来源组合」替换，保留最近几份，按固定时长淘汰旧条目。"""
    kept = [
        item
        for item in _DAY_CACHE.get(advertiser_id) or []
        if (now - item["fetchedAtLocal"]).total_seconds() < DAY_ROW_CACHE_KEEP_SECONDS
        and not (
            item.get("startLocal") == entry["startLocal"]
            and sorted(item.get("sources") or []) == entry["sources"]
        )
    ]
    kept.append(entry)
    _DAY_CACHE[advertiser_id] = kept[-4:]


def day_rows_for_snapshot(db, advertiser_id: str, max_age_seconds: int = 60) -> dict:
    """给 5 分钟快照采样用的当日行：只拉直播侧来源，强制拿到足够新的数据。

    预热页数必须与大屏本场榜一致（MAX_SESSION_PAGES）：大屏命中缓存的条件是
    「缓存页数 ≥ 自身需要页数」，预热少翻一页都会让大屏判定缓存不足而重新翻页，
    定时预热等于白做（原先 6 页 vs 大屏 14 页，缓存永不命中）。
    """
    return _fetch_day_rows(
        db,
        advertiser_id,
        datetime.now(),
        max_age_seconds=max_age_seconds,
        max_pages=MAX_SESSION_PAGES,
        sources=LIVE_DAY_SOURCES,
    )


def day_rows_to_rows(rows_by_source: dict[str, list[dict]]) -> list[dict]:
    """把当日行聚合成「当日累计」素材列表（不做本场过滤），供快照落库。"""
    aggregated: dict[str, dict] = {}
    for source in DAY_ROW_SOURCES:
        _accumulate(rows_by_source.get(source["key"]) or [], aggregated, source)
    return _finalize_rows(aggregated)


def day_rows(
    db,
    advertiser_id: str,
    sources: list[dict] | None = None,
    since: datetime | None = None,
    max_wait: float | None = None,
) -> dict[str, list[dict]]:
    """「起点 → 现在」的原始小时桶行（含 dimensions / metrics）。

    供调控任务二级页按「任务时间窗」做素材级近似：复用同一个当日缓存，
    不额外请求接口；返回空 dict 表示取数失败（调用方按无数据处理）。
    sources / since 可收窄拉取范围：任务素材近似只用直播来源，起点也不必回到日初。
    max_wait：交互式读路径的等待预算，冷却中直接放弃而不是空等。
    """
    return _fetch_day_rows(
        db, advertiser_id, datetime.now(), sources=sources, since=since, max_wait=max_wait
    ).get("rowsBySource") or {}


def invalidate_day_cache(advertiser_id: str) -> None:
    """任务写操作后失效该账户的素材小时行缓存，下一次读取立即回源。"""
    _DAY_CACHE.pop(str(advertiser_id), None)
    # 任务内消耗归属报表与任务写入相关，一起失效，避免编辑后 3 分钟内看旧归属
    invalidate_assist_cache(str(advertiser_id))


def _cache_key(
    advertiser_id: str,
    scope: str,
    source_keys: set[str] | None,
    period: str = "session",
    range_key: str = "",
) -> str:
    """带来源与维度过滤的缓存键：本场 / 今日 / 昨日 / 近 7 天 / 近 30 天 / 自定义区间不能共用聚合结果。"""
    base = f"{advertiser_id}:{scope}"
    if source_keys:
        base += f":{','.join(sorted(source_keys))}"
    if period != "session":
        base += f":{period}"
    if range_key:
        base += f":{range_key}"
    return base


def get_material_rank(
    db,
    advertiser_id: str,
    sort: str = "cost",
    limit: int = 50,
    scope: str = "session",
    source_keys: set[str] | None = None,
    period: str = "session",
    start_date: str = "",
    end_date: str = "",
) -> dict:
    """素材盯盘。

    scope=session：本场直播期间（推定开播时间 → 现在），聚合小时桶；
    scope=current：当前小时桶（原素材实时榜口径）。
    period：指标维度。session=本场、today=今日、yesterday=昨日、
    last7=近 7 天（含今天）、last30=近 30 天（含今天）、
    custom=自定义日期区间（start_date/end_date，按天，最多 90 天）。
    source_keys：只聚合指定来源（直播大屏传 live_video + live_screen，剔除商品素材），
    过滤发生在聚合前，避免同一 material_id 在直播/商品两侧被合并后来源失真。
    """
    sort = sort if sort in SORT_FIELDS else "cost"
    scope = scope if scope in ("session", "current") else "session"
    period = period if period in PERIOD_LABELS else "session"
    if source_keys:
        # 前端「商品追投」传 sources=product；报表来源 key 是 product_video，这里做一次别名归一
        source_keys = {"product_video" if key == "product" else key for key in source_keys}
    now = datetime.now()
    day_start = _day_start(now)
    period_label = PERIOD_LABELS.get(period, "本场")
    # 开播门控：本场口径必须先确认计划当前在投放在播，未在播直接返回空，
    # 不发起任何千川请求，避免拿上一场的累计值冒充本场。
    # 今日 / 近三天是历史自然日口径，不要求当前在播。
    session_state = live_status_service.resolve_session(db, advertiser_id)
    if period == "session" and scope == "session" and not session_state.get("isLive"):
        return {
            "advertiserId": advertiser_id,
            "sort": sort,
            "scope": scope,
            "period": period,
            "periodLabel": PERIOD_LABELS[period],
            "bucket": scope,
            "dataAsOf": now.strftime("%H:%M"),
            "dataAsOfFull": now.isoformat(timespec="seconds"),
            "settled": False,
            "rows": [],
            "totalMaterials": 0,
            "unknownMaterials": 0,
            "cached": False,
            "error": "",
            "sessionAvailable": False,
            "sessionStartHour": "",
            "sessionStartTime": "",
            "sessionStartBasis": "not_live",
            "sessionCrossDay": False,
            "sessionStartPrecisionSeconds": None,
            "sessionIsLive": False,
            "sessionEndAt": "",
            "liveGate": "not_live",
            "liveStatus": session_state.get("lastStatus") or "",
            "sessionNote": (
                "账户当前不在投放中（计划状态非 DELIVERY_OK），已跳过本场数据拉取，"
                "不会用上一场累计值充当本场。"
            ),
        }
    cache_key = _cache_key(
        advertiser_id,
        scope,
        source_keys,
        period,
        f"{start_date}~{end_date}" if period == "custom" else "",
    )
    cached = _DATA_CACHE.get(cache_key)
    if cached and (now - cached["at"]).total_seconds() < DATA_TTL_SECONDS:
        # 标签库可在缓存有效期内被改动，返回前重新附加一次，保证打标/解绑立刻可见
        _attach_local_tags(db, advertiser_id, cached["allRows"])
        return {
            **cached["meta"],
            "sort": sort,
            "rows": _sort_rows(cached["allRows"], sort)[:limit],
            "cached": True,
        }

    base = {
        "advertiserId": advertiser_id,
        "sort": sort,
        "scope": scope,
        "period": period,
        "periodLabel": period_label,
        "bucket": scope,
        "dataAsOf": now.strftime("%H:%M"),
        "dataAsOfFull": now.isoformat(timespec="seconds"),
        "settled": False,
        "rows": [],
        "totalMaterials": 0,
        "unknownMaterials": 0,
        "cached": False,
        "error": "",
        "sessionAvailable": False,
        "sessionStartHour": "",
        "sessionStartTime": "",
        "sessionHours": 0,
        "sessionStartBasis": "estimated_hour_bucket",
        "sessionCrossDay": False,
        "sessionStartPrecisionSeconds": None,
        "sessionIsLive": session_state.get("isLive") if period != "session" else None,
        "sessionEndAt": "",
        "sessionNote": "",
        # 直播间画面来源状态：失败时前端展示「—/无数据」，不把 code=40000 当成整卡错误
        "screenAvailable": True,
        "screenError": "",
        "screenRowCount": 0,
    }
    # 自然日维度的窗口：起点按自然日 00:00，终点为开区间（None 表示到现在）
    period_start = None
    period_end = None
    period_label = PERIOD_LABELS.get(period, "本场")
    if period == "today":
        period_start = day_start
    elif period == "yesterday":
        period_start = day_start - timedelta(days=1)
        period_end = day_start
    elif period == "last3":
        period_start = day_start - timedelta(days=PERIOD_LAST3_DAYS)
        period_end = day_start
    elif period == "last7":
        period_start = day_start - timedelta(days=6)
    elif period == "last30":
        period_start = day_start - timedelta(days=29)
    elif period == "custom":
        try:
            custom_start = datetime.strptime(str(start_date), "%Y-%m-%d")
            custom_end = datetime.strptime(str(end_date), "%Y-%m-%d")
        except ValueError:
            custom_start = custom_end = None
        if custom_start and custom_end:
            if custom_end < custom_start:
                custom_start, custom_end = custom_end, custom_start
            span_days = (custom_end - custom_start).days + 1
            if span_days > CUSTOM_MAX_DAYS:
                custom_end = custom_start + timedelta(days=CUSTOM_MAX_DAYS - 1)
                span_days = CUSTOM_MAX_DAYS
            period_start = _day_start(custom_start)
            period_end = (
                None
                if _day_start(custom_end) >= day_start
                else _day_start(custom_end) + timedelta(days=1)
            )
            period_label = f"自定义 {custom_start:%m-%d}~{custom_end:%m-%d}"
        else:
            # 自定义缺日期时退回今日，避免整表为空
            period = "today"
            period_label = PERIOD_LABELS["today"]
            period_start = day_start
    base["periodLabel"] = period_label

    if scope == "current":
        token = _access_token(db)
        if not token:
            return {**base, "error": "缺少千川 access_token，无法拉取素材数据"}
        start_time, end_time, hour_label = _hour_window(now)
        base.update({"hourLabel": hour_label, "sessionNote": ""})
        rows, error = _fetch_source_rows(
            advertiser_id, token, MATERIAL_SOURCES[0], start_time, end_time, False, 1
        )
        if not rows:
            return {**base, "error": error or "素材数据拉取失败"}
        aggregated: dict[str, dict] = {}
        _accumulate(rows, aggregated, MATERIAL_SOURCES[0])
        rows_out = _finalize_rows(aggregated)
        _attach_local_tags(db, advertiser_id, rows_out)
        meta = {
            **base,
            "totalMaterials": len(rows_out),
            "unknownMaterials": sum(1 for row in rows_out if row["unknownMaterial"]),
            "error": error,
        }
        _DATA_CACHE[cache_key] = {"at": now, "meta": meta, "allRows": rows_out}
        return {**meta, "rows": _sort_rows(rows_out, sort)[:limit]}

    # 大屏只展示本场：状态口径能确定开播整点时，直接从开播整点拉，
    # 不再为算本场总数把当天更早的小时桶也翻一遍。
    fetch_since = period_start
    if period == "session" and session_state["startBasis"] in (
        "status_change",
        "platform_modify_time",
        "gap_fallback_day_start",
    ) and session_state["startAt"]:
        status_start = _utc_iso_to_local(session_state["startAt"])
        if status_start is not None:
            fetch_since = status_start.replace(minute=0, second=0, microsecond=0)
    # 近三天用开区间终点，减 1 秒避免把今日 00:00 的桶算进来
    fetch_until = (
        period_end - timedelta(seconds=1) if period_end is not None else None
    )
    # 页数随窗口天数放大：单日实测可达 34 页（6600 行），只按单日 20 页会截断长尾素材
    window_days = 1
    if fetch_since is not None:
        window_days = max(1, ((period_end or now) - fetch_since).days + 1)
    fetch_pages = min(MAX_SESSION_PAGES * window_days, MAX_SESSION_PAGES * 4)
    day = _fetch_day_rows(
        db,
        advertiser_id,
        now,
        max_pages=fetch_pages,
        sources=_sources_for_keys(source_keys),
        since=fetch_since,
        until=fetch_until,
    )
    rows_by_source = {
        key: value
        for key, value in day["rowsBySource"].items()
        if not source_keys or key in source_keys
    }
    errors = day.get("errors") or []
    # 直播间画面是可选来源：整段查询失败时只降级成「—/无数据」，
    # 不再把 code=40000 写进整卡错误，也不影响视频素材与账户指标刷新。
    source_errors = day.get("sourceErrors") or {}
    screen_in_scope = not source_keys or "live_screen" in source_keys
    screen_error = str(source_errors.get("live_screen") or "") if screen_in_scope else ""
    if screen_error:
        screen_label = next(
            (item["label"] for item in DAY_ROW_SOURCES if item["key"] == "live_screen"),
            "直播间画面",
        )
        errors = [item for item in errors if not str(item).startswith(f"{screen_label}：")]
    base.update(
        {
            "screenAvailable": not screen_error,
            "screenError": screen_error,
            "screenRowCount": len(rows_by_source.get("live_screen") or []),
            # 画面接口冷却到期时间：前端据此提示「降级中，N 秒后自动重试」
            "screenCooldownUntil": day.get("screenCooldownUntil") or "",
        }
    )
    if not rows_by_source:
        return {
            **base,
            "error": "；".join(errors) or screen_error or "素材数据拉取失败",
        }

    # 事实口径优先：计划状态变更；历史不足才回落到小时桶推定
    status_session = session_state
    since = period_start
    basis = "estimated_hour_bucket"
    precision = None
    cross_day = bool(status_session.get("crossDay")) if period == "session" else False
    gap_detected = bool(status_session.get("gapDetected"))
    # 观测缺口时起点可能来自平台 modify_time 或今日 00:00 兜底，同样按真实起点聚合；
    # platform_detail 是 today_live/room/detail 的平台实际开播，优先级高于本地观测。
    if period == "session" and status_session["startBasis"] in (
        "status_change",
        "platform_detail",
        "platform_modify_time",
        "gap_fallback_day_start",
    ) and status_session["startAt"]:
        since = _utc_iso_to_local(status_session["startAt"])
        basis = status_session["startBasis"]
        precision = status_session["startPrecisionSeconds"]
    if since is None and period == "session":
        since = _session_start(rows_by_source)
    if since is None:
        return {
            **base,
            "error": "；".join(errors),
            "sessionNote": "当日所有小时桶都没有消耗，无法推定本场开播时间；可切到「当前小时」查看。",
        }

    aggregated = {}
    for source in DAY_ROW_SOURCES:
        source_rows = rows_by_source.get(source["key"])
        if source_rows is None:
            continue
        _accumulate(source_rows, aggregated, source, since, period_end)
    rows = _finalize_rows(aggregated)
    _attach_local_tags(db, advertiser_id, rows)
    # 报表已带 material_create_time_v2：顺手回写素材池，供「创建时间」列与入池时间使用，
    # 不额外发请求；写入失败不影响报表返回
    try:
        from app.services import material_pool_service

        material_pool_service.sync_material_create_times(db, advertiser_id, rows)
    except Exception as exc:  # noqa: BLE001 - 回写只是补充信息，失败降级
        logger.warning("回写素材创建时间失败：%s", exc)
    # 本场小时数：只数本场窗口内的小时桶，避免缓存里带着更早的当日数据时口径漂移
    session_hour_set = set()
    for rows_ in rows_by_source.values():
        for item in rows_:
            hour = _row_hour(item)
            if hour is None:
                continue
            if hour + timedelta(hours=1) <= since:
                continue
            if period_end is not None and hour >= period_end:
                continue
            session_hour_set.add(hour)
    session_hours = len(session_hour_set)
    if period == "today":
        session_note = "今日口径：按北京时间自然日 00:00 至今累计，与场次无关。"
    elif period == "last3":
        session_note = (
            f"近三天口径：{period_start:%Y-%m-%d} 00:00 → {period_end:%Y-%m-%d} 00:00"
            "（不含当天，按自然日整段累计）。"
        )
    elif basis == "platform_detail":
        session_note = (
            "本场起点取今日直播场次接口（today_live/room/detail）的平台实际开播时间，"
            "精确到秒；本地 DELIVERY_OK 状态观测仅作兜底。"
        )
    elif basis == "platform_modify_time":
        session_note = (
            f"本地观测缺口 {round((status_session.get('gapSeconds') or 0) / 3600, 1)} 小时，"
            "期间可能已重新开播；本场起点改用平台计划最后修改时间 "
            f"{status_session.get('platformStartAt')} 近似。"
        )
    elif basis == "gap_fallback_day_start":
        session_note = (
            "本地观测缺口且平台时间不可用，本场起点按今日 00:00 兜底，"
            "实际开播时刻可能更晚。"
        )
    elif basis == "status_change":
        session_note = (
            "本场起点取直播计划状态首次转为 DELIVERY_OK 的观测时间"
            "（状态探测间隔 60 秒，精度 ±1 分钟）；停播后重新开播会另起一场。"
        )
        if cross_day:
            session_note = (
                "本场跨天：开播时间早于今日 00:00 且一直未下播，"
                "本场数据按开播时间 → 现在整段累计（含昨日，状态探测间隔 60 秒，精度 ±1 分钟）。"
            )
    else:
        session_note = (
            "本场开播时间为**推定**口径：状态变更历史不足（服务上线晚于开播），"
            "这里取「当日与最新小时桶连续、且有消耗的最早小时桶」。请以实际开播记录为准。"
        )
    if period == "last3":
        hour_label = (
            f"{period_start:%m-%d} 00:00~{(period_end - timedelta(seconds=1)):%m-%d} 23:59"
        )
    else:
        hour_label = f"{since:%H:%M}~现在"
    meta = {
        **base,
        "hourLabel": hour_label,
        "periodWindowStart": since.strftime("%Y-%m-%d %H:%M:%S"),
        "periodWindowEnd": (
            (period_end - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
            if period_end is not None
            else now.strftime("%Y-%m-%d %H:%M:%S")
        ),
        "sessionAvailable": True,
        "sessionStartHour": f"{since:%H:%M}",
        "sessionStartTime": since.strftime("%Y-%m-%d %H:%M:%S"),
        "sessionStartBasis": basis if period == "session" else f"period_{period}",
        "sessionCrossDay": cross_day,
        "sessionStartOriginalAt": status_session.get("sessionStartOriginalAt"),
        "sessionStartPrecisionSeconds": precision,
        "sessionIsLive": (
            status_session.get("isLive")
            if period != "session"
            else (
                status_session.get("isLive")
                if basis in ("status_change", "platform_modify_time", "gap_fallback_day_start")
                else None
            )
        ),
        "sessionEndAt": (
            (period_end - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
            if period_end is not None
            else (
                _utc_iso_to_local(status_session["endAt"]).strftime("%Y-%m-%d %H:%M:%S")
                if period == "session" and status_session.get("endAt")
                else ""
            )
        ),
        "sessionStartModifyTime": (status_session.get("startCalibration") or {}).get(
            "planModifyTime"
        ),
        "sessionStartModifyDeltaSeconds": (status_session.get("startCalibration") or {}).get(
            "deltaSeconds"
        ),
        "sessionHours": session_hours,
        "sessionNote": session_note,
        "totalMaterials": len(rows),
        "unknownMaterials": sum(1 for row in rows if row["unknownMaterial"]),
        "error": "；".join(errors),
    }
    _DATA_CACHE[cache_key] = {"at": now, "meta": meta, "allRows": rows}
    return {**meta, "rows": _sort_rows(rows, sort)[:limit]}


def get_session_payload(
    db, advertiser_id: str, source_keys: set[str] | None = None
) -> tuple[list[dict], dict]:
    """本场完整素材行（不截断）与元信息，供多直播间大屏汇总使用。

    get_material_rank 的 rows 会按 limit 截断，但内部缓存里保存了全量 allRows，
    这里直接取缓存，避免为了「本场汇总」而重复拉一遍 topic。
    source_keys 用于限定来源（大屏只取直播视频素材 + 直播间画面）。
    """
    payload = get_material_rank(
        db, advertiser_id, sort="cost", limit=1, scope="session", source_keys=source_keys
    )
    cached = _DATA_CACHE.get(_cache_key(advertiser_id, "session", source_keys))
    rows = list(cached["allRows"]) if cached else list(payload.get("rows") or [])
    return rows, payload


def _ad_ids(
    advertiser_id: str, token: str, max_wait: float | None = None
) -> tuple[list[str], str]:
    """取今日直播全域计划的 ad_id；素材列表 / 调控任务接口都必填 ad_id。

    计划头一分钟内不会变，用 60 秒复用（与 datasource.fetch_live_plans 一致），
    避免大屏/素材/调控任务各自重复打同一个列表接口把 40100 顶出来。
    """
    today = f"{datetime.now():%Y-%m-%d}"
    body, error = _get(
        PLAN_PATH,
        {
            "advertiser_id": advertiser_id,
            "marketing_goal": "LIVE_PROM_GOODS",
            "adlab_scene": "OVERALL_PROJECT",  # 不传只会查到 UNI_PROJECT，直播计划恒 0
            "start_time": f"{today} 00:00:00",
            "end_time": f"{today} 23:59:59",
            "page": 1,
            "page_size": 50,
        },
        token,
        max_wait=max_wait,
        ttl=60,
    )
    # 等待预算不够（接口冷却中）时不要重试，直接把原因交给调用方走缓存/稍后重试
    if body is None and error and ("等待预算" in error or "冷却" in error):
        return [], error
    # 平台偶发「code=40000 下游依赖服务相关错误」，重试一次再判定失败
    if body is None:
        limiter.sleep_backoff(1, base=1.0, cap=4.0)
        body, error = _get(
            PLAN_PATH,
            {
                "advertiser_id": advertiser_id,
                "marketing_goal": "LIVE_PROM_GOODS",
                "adlab_scene": "OVERALL_PROJECT",
                "start_time": f"{today} 00:00:00",
                "end_time": f"{today} 23:59:59",
                "page": 1,
                "page_size": 50,
            },
            token,
            max_wait=max_wait,
            ttl=60,
        )
    if body is None:
        return [], error or "全域计划列表拉取失败"
    ads: list[str] = []
    for item in (body.get("data") or {}).get("ad_list") or []:
        info = item.get("ad_info") or {}
        ad_id = info.get("ad_id") or info.get("id")
        if ad_id:
            ads.append(str(ad_id))
    if not ads:
        return [], "今日无直播全域计划（adlab_scene=OVERALL_PROJECT）"
    return ads[:MAX_AD_IDS], ""


# 计划素材共享缓存：素材池、自动加素材、大屏兜底都走这里，避免同一计划 5 分钟内重复翻页。
# 只缓存「完整成功」的结果；缺页时调用方必须放弃本轮判定，不能拿半份清单做加素材/追投。
_PLAN_MATERIAL_CACHE: dict[str, dict] = {}
_PLAN_MATERIAL_LOCKS: dict[str, threading.Lock] = {}
_PLAN_MATERIAL_LOCKS_GUARD = threading.Lock()
_PLAN_MATERIAL_STATS = {"hits": 0, "misses": 0, "requests": 0}
_PLAN_MATERIAL_STALE_TTL = 600.0


def _plan_material_lock(key: str) -> threading.Lock:
    with _PLAN_MATERIAL_LOCKS_GUARD:
        lock = _PLAN_MATERIAL_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PLAN_MATERIAL_LOCKS[key] = lock
    return lock


def _normalize_plan_material(info: dict) -> dict:
    video = (info.get("material_info") or {}).get("video_material") or {}
    stats = info.get("stats_info") or {}
    return {
        "materialId": str(video.get("material_id") or ""),
        "awemeItemId": str(video.get("aweme_item_id") or ""),
        "selectType": str(info.get("material_select_type") or ""),
        "status": str(info.get("material_status") or ""),
        "auditStatus": str(info.get("audit_status") or ""),
        "title": str(video.get("title") or ""),
        "coverUrl": str((video.get("cover_image") or {}).get("image_url") or ""),
        "duration": int(_num(video.get("video_duration")) or 0),
        "cost": _num(
            stats.get("stat_cost_for_overall_roi2")
            or stats.get("stat_cost_for_roi2")
        ),
    }


def plan_materials(
    advertiser_id: str,
    plan_id: str,
    marketing_goal: str,
    token: str,
    *,
    ttl: float | None = None,
    max_pages: int | None = None,
) -> dict:
    """读取一个计划的 CUSTOM 视频素材（含全部状态），带共享缓存。

    返回 records / complete / error / pages / requests / cached / fetchedAt。
    只有 complete=True 的结果才写缓存；缺页时调用方必须放弃本轮 add/追投判定。
    """
    key = f"{advertiser_id}:{plan_id}:{marketing_goal}"
    effective_ttl = (
        float(getattr(settings, "qc_plan_material_cache_ttl_seconds", 300.0))
        if ttl is None
        else float(ttl)
    )
    page_limit = int(
        getattr(settings, "qc_plan_material_max_pages", 80)
        if max_pages is None
        else max_pages
    )
    now = time.time()
    cached = _PLAN_MATERIAL_CACHE.get(key)
    if cached and now - cached["fetchedAt"] < effective_ttl:
        _PLAN_MATERIAL_STATS["hits"] += 1
        return {**cached, "cached": True, "requests": 0, "pages": 0}

    with _plan_material_lock(key):
        now = time.time()
        cached = _PLAN_MATERIAL_CACHE.get(key)
        if cached and now - cached["fetchedAt"] < effective_ttl:
            _PLAN_MATERIAL_STATS["hits"] += 1
            return {**cached, "cached": True, "requests": 0, "pages": 0}

        _PLAN_MATERIAL_STATS["misses"] += 1
        records: list[dict] = []
        pages = 0
        requests = 0
        error = ""
        complete = False
        filtering = json.dumps(
            {
                "material_type": "VIDEO",
                "material_status": "ALL",
                "material_select_type": "CUSTOM",
            },
            ensure_ascii=False,
        )
        page = 1
        while page <= page_limit:
            requests += 1
            _PLAN_MATERIAL_STATS["requests"] += 1
            body, err = _get(
                MATERIAL_PATH,
                {
                    "advertiser_id": advertiser_id,
                    "ad_id": str(plan_id),
                    "marketing_goal": marketing_goal,
                    "filtering": filtering,
                    "page": page,
                    "page_size": 100,
                },
                token,
            )
            if body is None:
                error = f"计划素材第 {page} 页读取失败：{err or '拉取失败'}"
                break
            data = body.get("data") or {}
            infos = data.get("ad_material_infos") or []
            pages = page
            for info in infos:
                if str(info.get("material_select_type") or "") != "CUSTOM":
                    continue
                records.append(_normalize_plan_material(info))
            total_page = int((data.get("page_info") or {}).get("total_page") or 1)
            if page >= total_page or not infos:
                complete = True
                break
            page += 1
            # 保留原有逐页间隔，避免共享缓存把 30+ 页压缩成瞬时突发触发 40100。
            time.sleep(0.15)
        result = {
            "records": records,
            "complete": complete,
            "error": error,
            "pages": pages,
            "requests": requests,
            "cached": False,
            "fetchedAt": time.time(),
        }
        if complete:
            _PLAN_MATERIAL_CACHE[key] = result
        return result


def peek_plan_materials(
    advertiser_id: str,
    plan_id: str,
    marketing_goal: str,
    ttl: float = _PLAN_MATERIAL_STALE_TTL,
) -> dict | None:
    """只读缓存，不触发上游请求；用于自动加素材的轻量核对与大屏失败兜底。"""
    key = f"{advertiser_id}:{plan_id}:{marketing_goal}"
    cached = _PLAN_MATERIAL_CACHE.get(key)
    if cached and time.time() - cached["fetchedAt"] < ttl:
        return {**cached, "cached": True, "requests": 0}
    return None


def plan_material_cache_stats() -> dict:
    return {
        **_PLAN_MATERIAL_STATS,
        "entries": len(_PLAN_MATERIAL_CACHE),
    }


def _eligible_plan_record(record: dict) -> bool:
    """追投共用三重口径：CUSTOM + DELIVERY_OK + 非 REJECT。"""
    return bool(
        record.get("materialId")
        and str(record.get("selectType") or "") == "CUSTOM"
        and str(record.get("status") or "") == "DELIVERY_OK"
        and str(record.get("auditStatus") or "").upper() != "REJECT"
    )


def _collect_plan_material_ids(
    token: str,
    advertiser_id: str,
    ad_ids: list[str],
    marketing_goal: str,
    ttl: float | None = None,
) -> tuple[set[str], str]:
    ids: set[str] = set()
    failed: list[str] = []
    ok_plans = 0
    for ad_id in ad_ids:
        result = plan_materials(advertiser_id, str(ad_id), marketing_goal, token, ttl=ttl)
        if not result["complete"]:
            # 单个计划可能已结束/被删除，平台返回「GetUniPromMaterial fail!」；
            # 允许用 10 分钟内的旧完整结果兜底，避免整个追投入口不可用。
            stale = peek_plan_materials(advertiser_id, str(ad_id), marketing_goal)
            if stale and stale.get("complete"):
                logger.warning(
                    "计划 %s 素材刷新失败，暂用上次缓存：%s",
                    ad_id,
                    result.get("error") or "",
                )
                result = stale
            else:
                failed.append(f"{ad_id}: {result.get('error') or '计划素材列表拉取失败'}")
                continue
        ok_plans += 1
        for record in result.get("records") or []:
            material_id = str(record.get("materialId") or "")
            # 旧实现未传 material_status，平台默认只返回 DELIVERY_OK；共享缓存改为 ALL 后
            # 这里必须显式过滤，保持大屏/追投“可调控集合”的口径不变。
            # 再排除审核未通过：DELIVERY_OK 不等于审核通过。
            if material_id and _eligible_plan_record(record):
                ids.add(material_id)

    warning = ""
    if failed and not ok_plans:
        warning = failed[0]
    elif failed:
        # 部分计划已结束/被删：记录但不阻断，其余计划的可调控集合仍然有效
        logger.warning(
            "跳过 %s 个无法拉取素材的%s计划：%s",
            len(failed),
            marketing_goal,
            failed[0],
        )
    return ids, warning


def live_plan_material_ids(
    db, advertiser_id: str, fresh: bool = False
) -> tuple[set[str], str]:
    """当前账户直播全域计划里可调控（CUSTOM）的视频素材集合。

    默认优先直接读素材池：池子本身按 live 全域计划逐计划采集，且只收
    material_select_type=CUSTOM；in_plan + DELIVERY_OK 即直播计划内、审核通过的在投素材。
    读池不产生平台请求，避免「添加视频」每次打开都逐计划翻页触发 40100。
    池子尚未采集过该账户时，再回退到平台实时拉取。

    fresh=True：跳过素材池，直接按「当轮新鲜」口径回源平台（plan_materials ttl=0）。
    自动追投提交前用它逐条校验候选，避免拿 5 分钟滞后的池子误杀刚 add 的素材。
    """
    from app.models.live import LiveMaterialPoolItem

    if not fresh:
        rows = db.scalars(
            select(LiveMaterialPoolItem.material_id).where(
                LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
                LiveMaterialPoolItem.seen.is_(True),
                LiveMaterialPoolItem.in_plan.is_(True),
                LiveMaterialPoolItem.material_status == "DELIVERY_OK",
            )
        ).all()
        if rows:
            return {str(item) for item in rows}, ""

    token = _access_token(db)
    if not token:
        return set(), "缺少千川 access_token"
    ads, error = _ad_ids(advertiser_id, token)
    if error:
        return set(), error
    return _collect_plan_material_ids(
        token,
        advertiser_id,
        ads,
        "LIVE_PROM_GOODS",
        ttl=0.0 if fresh else None,
    )


def product_plan_material_ids(db, advertiser_id: str, ad_id: str) -> tuple[set[str], str]:
    """指定商品计划（VIDEO_PROM_GOODS）里可调控（CUSTOM）的视频素材集合。"""
    token = _access_token(db)
    if not token:
        return set(), "缺少千川 access_token"
    if not ad_id:
        return set(), "缺少商品计划 ID"
    return _collect_plan_material_ids(token, advertiser_id, [ad_id], "VIDEO_PROM_GOODS")


def product_plan_candidates(
    db, advertiser_id: str, ad_id: str
) -> tuple[list[dict], str]:
    """商品计划候选视频：CUSTOM + DELIVERY_OK + 非 REJECT，且限定在该计划域内。

    返回给「+ 添加视频」；提交时 boost_service 仍会用同一口径再校验一次。
    """
    token = _access_token(db)
    if not token:
        return [], "缺少千川 access_token"
    if not ad_id:
        return [], "缺少商品计划 ID"
    result = plan_materials(advertiser_id, str(ad_id), "VIDEO_PROM_GOODS", token)
    if not result.get("complete"):
        return [], str(result.get("error") or "计划素材列表拉取失败")

    seen: set[str] = set()
    items: list[dict] = []
    for record in result.get("records") or []:
        if not _eligible_plan_record(record):
            continue
        material_id = str(record.get("materialId"))
        if material_id in seen:
            continue
        seen.add(material_id)
        items.append(
            {
                "materialId": material_id,
                "title": str(record.get("title") or ""),
                "coverUrl": str(record.get("coverUrl") or ""),
                "cost": float(record.get("cost") or 0),
            }
        )
    items.sort(key=lambda item: item["cost"], reverse=True)
    return items, ""


def get_material_meta(db, advertiser_id: str, material_ids: list[str]) -> dict:
    """素材投放状态 / 封面 / 调控结束：只在抽屉打开时拉一次，缓存 10 分钟。"""
    wanted = [str(item) for item in material_ids if str(item) and str(item) != "-"]
    now = time.time()
    state = _META_CACHE.get(advertiser_id)
    if not state or now - state["at"] > META_TTL_SECONDS:
        state = {
            "at": now,
            "items": {},
            "adPages": {},
            "taskPages": {},
            "tasks": {},
            "ads": [],
        }
        _META_CACHE[advertiser_id] = state

    errors: list[str] = []
    token = _access_token(db)
    if not token:
        return {"advertiserId": advertiser_id, "items": {}, "error": "缺少千川 access_token"}

    if not state["ads"]:
        ads, ad_error = _ad_ids(advertiser_id, token)
        if ad_error:
            errors.append(ad_error)
        state["ads"] = ads

    for ad_id in state["ads"]:
        page = state["adPages"].get(ad_id, 1)
        while page <= MAX_META_PAGES:
            missing = [item for item in wanted if item not in state["items"]]
            if not missing:
                break
            body, error = _get(
                MATERIAL_PATH,
                {
                    "advertiser_id": advertiser_id,
                    "ad_id": ad_id,
                    "marketing_goal": "LIVE_PROM_GOODS",
                    "filtering": json.dumps({"material_type": "VIDEO", "material_select_type": "CUSTOM"}),
                    "page": page,
                    "page_size": 100,
                },
                token,
            )
            if body is None:
                errors.append(error or "素材列表拉取失败")
                break
            data = body.get("data") or {}
            infos = data.get("ad_material_infos") or []
            for info in infos:
                # 只认官方 CUSTOM（自提）素材；AUTO/空为智选素材，不能调控
                if info.get("material_select_type") != "CUSTOM":
                    continue
                video = (info.get("material_info") or {}).get("video_material") or {}
                material_id = str(video.get("material_id") or "")
                if not material_id:
                    continue
                status = str(info.get("material_status") or "")
                state["items"][material_id] = {
                    "title": video.get("title") or "",
                    "duration": video.get("video_duration"),
                    "coverUrl": (video.get("cover_image") or {}).get("image_url") or "",
                    "materialStatus": status,
                    "materialStatusLabel": MATERIAL_STATUS_LABELS.get(status, status),
                    "auditStatus": info.get("audit_status") or "",
                }
            page += 1
            state["adPages"][ad_id] = page
            if not infos:
                break

    for ad_id in state["ads"]:
        page = state["taskPages"].get(ad_id, 1)
        while page <= MAX_TASK_PAGES:
            body, error = _get(
                CONTROL_TASK_PATH,
                {
                    "advertiser_id": advertiser_id,
                    "ad_id": ad_id,
                    "marketing_goal": "LIVE_PROM_GOODS",
                    "scene": "MATERIAL_ADD_BUDGET",
                    "start_time": f"{datetime.now():%Y-%m-%d} 00:00:00",
                    "end_time": f"{datetime.now():%Y-%m-%d} 23:59:59",
                    "page": page,
                    "page_size": 100,
                },
                token,
            )
            if body is None:
                errors.append(error or "调控任务拉取失败")
                break
            data = body.get("data") or {}
            tasks = data.get("task_list") or []
            for task in tasks:
                task_status = str(task.get("task_status") or "")
                for material in task.get("material_list") or []:
                    material_id = str(material.get("material_id") or material.get("id") or "")
                    if material_id:
                        state["tasks"].setdefault(material_id, set()).add(task_status)
            page += 1
            state["taskPages"][ad_id] = page
            if not tasks:
                break

    items = {}
    for material_id in wanted:
        meta = dict(state["items"].get(material_id) or {})
        statuses = state["tasks"].get(material_id) or set()
        meta["adjustment"] = "调控结束" if "FROZEN" in statuses else ""
        items[material_id] = meta
    return {
        "advertiserId": advertiser_id,
        "fetchedAt": datetime.now().isoformat(timespec="seconds"),
        "items": items,
        "error": "；".join(dict.fromkeys(errors)),
    }


def clear_cache() -> None:
    _DATA_CACHE.clear()
    _META_CACHE.clear()
    _DAY_CACHE.clear()
    _PLAN_MATERIAL_CACHE.clear()
