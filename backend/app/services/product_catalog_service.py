"""商品维度 / 计划-商品-素材归属 / 素材日消耗拆分 的数据层服务。

已用真实账号验证的接口约束（详见模块 docstring）：
1. uni_promotion/product/get 必须带 aweme_id；product/available/get 是店铺商品全量；
2. uni_promotion/ad/product/get 必须带 ad_id + marketing_goal + start_date/end_date + fields，
   fields 只接受指标字段（商品 ID/名称/主图随行返回，不需要也不允许传 product_id）；
3. uni_promotion/ad/material/get 返回 product_id_list / product_info / aweme_id_list，
   可判定「素材来源 = AWEME_VIDEO / AD」与「是否挂车」；
4. 素材日消耗走 report/uni_promotion/data/get，两个 topic 分开：
   推直播 OVERALL_ROI_LIVE_MATERIAL_VIDEO，推商品 OVERALL_ROI_PRODUCT_MATERIAL。
   接口只返回有消耗的素材（实测 1721 单日 412 / 72 条），这是平台行为，不是漏数。
5. 日期跨度：汇总类接口最早 180 天，素材日维度按天取，单日请求最稳。
"""
import copy
import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, select

from app.core import refresh_priority
from app.core.config import settings
from app.core.clock import utcnow
from app.datasource import limiter
from app.db.session import SessionLocal, WRITE_LOCK, run_write
from app.models.advertising import Advertiser
from app.models.catalog import (
    BridgePlanMaterial,
    BridgePlanProduct,
    CatalogNoDataDate,
    DimProduct,
    FactMaterialDaily,
    FactPlanProductDaily,
    FactProductBaseline,
)
from app.models.metrics import SyncRun
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)

AWEME_PATH = "/open_api/v1.0/qianchuan/aweme/authorized/get/"
PRODUCT_PATH = "/open_api/v1.0/qianchuan/uni_promotion/product/get/"
AVAILABLE_PATH = "/open_api/v1.0/qianchuan/product/available/get/"
AD_PRODUCT_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/product/get/"
PROMSHOP_PRODUCT_PATH = (
    "/open_api/v1.0/qianchuan/uni_promotion/promshop/product/get/"
)
AD_MATERIAL_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/"
REPORT_PATH = "/open_api/v1.0/qianchuan/report/uni_promotion/data/get/"

PAGE_SIZE = 100
MAX_PAGES = 60
MAX_DAYS_SPAN = 180

# 千川「推商品」报表接口单次最多查询 90 天跨度（end − start ≤ 90 天，
# 含首尾最多 91 个自然日）。依据：实测可导出 2026-08-01~2026-10-30（91 个自然日）。
PRODUCT_REPORT_MAX_DAYS = 90

# 千川「推商品」报表接口只能回溯近 180 天；起始日早于「今天 − 180 天」直接拒绝。
# 与单次跨度 ≤90 天是两条独立校验。
PRODUCT_REPORT_MAX_LOOKBACK_DAYS = 180

# 成交/净成交在订单归因完成后仍会回补：预售最长 35 天 + 退换货 7 天 ≈ 42 天，
# 极端情况按 50 天兜底。窗口内自动重刷，窗口外只做一次全量补采后冻结快照，
# 不再定时回源，仅用户手动刷新 / 手动查询可覆盖。
BACKFILL_WINDOW_DAYS = 50

# ad/product/get 的 fields 只接受指标字段（实测 product_id/product_name 等会报 400154）
AD_PRODUCT_FIELDS = [
    # 计划商品接口目前不返回 overall 字段（实测静默忽略），必须保留旧字段兜底；
    # 平台后续放开综合字段时会自动优先使用，不影响现有数据。
    "stat_cost_for_overall_roi2",
    "stat_cost_for_roi2",
    "total_prepay_and_pay_settle_overall_roi2_1h",
    "total_prepay_and_pay_settle_roi2_1h",
    "total_pay_order_count_for_roi2",
    "total_pay_order_gmv_include_coupon_for_roi2",
    "total_prepay_and_pay_order_roi2",
    "total_order_settle_amount_for_roi2_1h",
    "total_order_settle_count_for_roi2_1h",
    "total_refund_order_gmv_for_roi2_1h_all",
    "total_refund_order_count_for_roi2_1h",
]


def _first_value(stats: dict, *fields: str):
    for field in fields:
        value = _gv(stats.get(field))
        if value is not None:
            return value
    return None

MATERIAL_TOPICS = {
    "live": "OVERALL_ROI_LIVE_MATERIAL_VIDEO",
    "product": "OVERALL_ROI_PRODUCT_MATERIAL",
}
# 成交/消耗类指标：两个 topic 同名
MATERIAL_METRICS = [
    "stat_cost_for_overall_roi2",
    "total_order_settle_amount_for_roi2_1h",
    "total_order_settle_count_for_roi2_1h",
    "total_pay_order_count_for_roi2",
    "total_pay_order_gmv_include_coupon_for_roi2",
    "total_prepay_and_pay_settle_overall_roi2_1h",
    "total_refund_order_gmv_for_roi2_1h_all",
    "total_refund_order_count_for_roi2_1h",
]
# 播放/互动指标：两个 topic 同名（字段名来自官方 config/get 接口，2026-12-14 实测）。
# 比率类返回百分数（29.38 = 29.38%），平均观看时长单位秒。
MATERIAL_PLAY_METRICS = [
    "video_play_count_for_roi2_v2",
    "video_play_finish_rate_for_roi2_v2",
    "video_avg_watch_duration_for_roi2",
    "video_play_duration_2s_rate_for_roi2",
    "video_play_duration_3s_rate_for_roi2",
    "video_play_duration_5s_rate_for_roi2",
    "video_play_duration_10s_rate_for_roi2",
    "video_like_count_for_roi2",
    "video_comment_count_for_roi2_v2",
    "video_follow_count_for_roi2",
]
# 展示/点击/点击率：两个 topic 字段名不同（直播侧 live_*_v2，商品侧 product_*）
MATERIAL_CLICK_METRICS = {
    "live": ["live_show_count_for_roi2_v2", "live_watch_count_for_roi2_v2", "live_cvr_rate_for_roi2_v2"],
    "product": ["product_show_count_for_roi2", "product_click_count_for_roi2", "product_cvr_rate_for_roi2"],
}
# (展示次数, 点击次数, 点击率) 在各 topic 下的字段名
MATERIAL_CLICK_FIELDS = {
    "live": ("live_show_count_for_roi2_v2", "live_watch_count_for_roi2_v2", "live_cvr_rate_for_roi2_v2"),
    "product": ("product_show_count_for_roi2", "product_click_count_for_roi2", "product_cvr_rate_for_roi2"),
}
# 素材维度：官方素材建议标签 / 自选或智能优选 / 素材创建时间（可替代「周内首次消耗」推断新素材）
MATERIAL_EXTRA_DIMS = ["roi2_material_advice", "roi2_material_video_type", "material_create_time_v2"]
MATERIAL_ADVICE_LABELS = {"4": "搬运素材", "5": "低效素材", "6": "首发素材", "8": "优质素材", "10": "低质素材"}
MATERIAL_VIDEO_TYPE_LABELS = {"2": "自选投放视频", "3": "智能优选视频"}

# SyncRun.source 用作同步范围标记，避免和指标同步的 source 混用
RUN_SOURCES = {
    "product": "catalog_product",
    "relation": "catalog_relation",
    "plan_product": "catalog_plan_product",
    "material": "catalog_material",
}

# 历史日「数据已稳定」判定：北京时间次日 10 点后才认为当天投放数据结算完成。
# 早于该时点的成功记录不能作为最终结果，否则会在当天数据未跑完时永久跳过补数。
PLAN_PRODUCT_SETTLE_HOURS = 10
_PLAN_COVERAGE_TTL_SECONDS = 6 * 3600
_PLAN_COVERAGE_CACHE: dict[tuple[str, date], tuple[float, bool]] = {}

_started = False
_start_lock = threading.Lock()

# 任务级并行：账户之间并行，单账户串行。
# - 账户锁保证同一账户不会跨日期/跨域同时回源（同账户同接口不并发）；
# - 任务锁保证同一 (域, 账户, 日期) 只有一个写者；
# - 锁都用 RLock，调用方可以安全地重复获取。
_TASK_WORKERS = max(1, int(getattr(settings, "product_catalog_parallel_workers", 4)))
_ACCOUNT_LOCKS: dict[str, threading.RLock] = {}
_ACCOUNT_LOCKS_GUARD = threading.Lock()
_TASK_LOCKS: dict[tuple[str, str, date], threading.RLock] = {}
_TASK_LOCKS_GUARD = threading.Lock()


def _account_lock(advertiser_id: str) -> threading.RLock:
    key = str(advertiser_id)
    with _ACCOUNT_LOCKS_GUARD:
        lock = _ACCOUNT_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _ACCOUNT_LOCKS[key] = lock
    return lock


def _task_lock(scope: str, advertiser_id: str, day: date) -> threading.RLock:
    key = (scope, str(advertiser_id), day)
    with _TASK_LOCKS_GUARD:
        lock = _TASK_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _TASK_LOCKS[key] = lock
    return lock


def _acquire_lock(lock, should_stop=None, cancel_check=None) -> bool:
    """带让位/取消检查的锁获取；等待期间每秒检查一次。"""
    while not lock.acquire(timeout=1):
        if should_stop and should_stop():
            return False
        if cancel_check and cancel_check():
            return False
    return True


# 区间补采：查询历史区间时按天补采缺失的计划商品快照。
# 补采在后台线程执行，接口立即返回 pending 列表，前端轮询后自动刷新。
_RANGE_BACKFILL_LOCK = threading.Lock()
_RANGE_INFLIGHT: set[str] = set()
_RANGE_STATE: dict[str, dict] = {}
_RANGE_TRIGGERED: dict[str, float] = {}
_RANGE_RETRY_SECONDS = 600

# 千川的成交/净成交在订单归因完成后仍会继续回补，消耗当天就定型。
# 按数据年龄分档重刷：
#   0~10 天：每 6 小时；11~50 天：每天一次；50 天以前不再自动重刷（冻结快照）。
# 窗口上限 50 天覆盖「预售 35 天 + 退换 7 天」的极端回补周期。
REFRESH_TIERS = (
    (10, 6 * 3600),
    (BACKFILL_WINDOW_DAYS, 24 * 3600),
)
# 自动重刷窗口上限：超过该天数的日期为冻结快照，只补采缺失日，不再定时回源。
REFRESH_MAX_DAYS = BACKFILL_WINDOW_DAYS
# 11~50 天档的日更只在夜间窗口执行，白天不叠加；窗口内没跑完的顺延到下一晚。
OLD_TIER_NIGHT_START_HOUR = 3
OLD_TIER_NIGHT_END_HOUR = 6
# 结果里出现这些标记即认为撞线，暂停本轮后续账户
RATE_LIMIT_MARKERS = (
    "code=40100",
    "code=429",
    "40100 系统请求频率超限",
    "触发千川限流",
    "平台限流",
    "已全局降速",
    "HTTP 429",
    "已熔断",
)
# 同步失败（含 40100 限流耗尽重试）后 10 分钟再试，避免整轮定时任务空转
RETRY_AFTER_FAILURE_SECONDS = 600

# 各域的主接口：定时任务遇到该接口 45 秒长冷却时先跳过，下一轮续采，
# 避免多个 worker 一起睡在同一个接口冷却上。
_PRIMARY_INTERFACES = {
    "plan_product": (
        "qianchuan/uni_promotion/ad/product/get",
        "qianchuan/uni_promotion/promshop/product/get",
    ),
    "material": ("qianchuan/report/uni_promotion/data/get",),
}
_INTERFACE_SKIP_SECONDS = 3.0


def _interface_pause_seconds(scope: str) -> float:
    return max(
        (
            limiter.interface_cooldown_remaining(interface)
            for interface in _PRIMARY_INTERFACES.get(scope, ())
        ),
        default=0.0,
    )


# 视频素材事实表同样支持按区间补采：展开行的「视频素材直接成交」依赖它，
# 缺口会被算进「非视频差额」，必须和整体口径一样补齐。
# 账户/计划指标（dashboard）与商品/素材共用一套手动刷新任务，单独加锁避免同页重复任务并写。
_METRIC_SYNC_LOCK = threading.Lock()
_MATERIAL_RANGE_LOCK = threading.Lock()
_MATERIAL_INFLIGHT: set[str] = set()
_MATERIAL_STATE: dict[str, dict] = {}
_MATERIAL_TRIGGERED: dict[str, float] = {}


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _get(path: str, params: dict, token: str, retries: int = 2):
    return mbs._get(path, params, token, retries=retries)


def _gv(value):
    return mbs._gv(value)


def _num(value) -> float:
    return mbs._num(value)


def _paged(path: str, base: dict, token: str, list_key: str, max_pages: int = MAX_PAGES):
    """按 page_info 翻页，返回 (items, error)。任何一页失败即返回已拿到的部分 + 错误。"""
    items: list[dict] = []
    error = ""
    for page in range(1, max_pages + 1):
        body, err = _get(path, {**base, "page": page}, token)
        if body is None:
            error = err or f"{path} 拉取失败"
            break
        data = body.get("data") or {}
        batch = data.get(list_key) or []
        items.extend(item for item in batch if isinstance(item, dict))
        info = data.get("page_info") or {}
        total_page = int(info.get("total_page") or 1)
        if not batch or page >= total_page:
            break
    return items, error


def _merge_sources(existing: str, new: str) -> str:
    values = [item for item in (existing or "").split(",") if item]
    if new and new not in values:
        values.append(new)
    return ",".join(values)


def _log_run(db, scope: str, stat_date: date, advertiser_id: str, status: str, rows: int, message: str) -> None:
    def _apply():
        db.add(
            SyncRun(
                source=RUN_SOURCES[scope],
                granularity="day",
                stat_date=stat_date,
                advertiser_id=str(advertiser_id),
                status=status,
                row_count=rows,
                message=(message or "")[:255],
                finished_at=utcnow(),
            )
        )

    try:
        run_write(
            db,
            _apply,
            label=f"catalog SyncRun {scope} {advertiser_id} {stat_date}",
        )
    except Exception:  # 日志失败不影响数据
        logger.debug("写 catalog SyncRun 失败", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass


def _run_exists(db, scope: str, stat_date: date, advertiser_id: str) -> bool:
    """当天该账户该范围是否已有成功记录；partial / error 不跳过，下一轮重试。"""
    row = db.scalars(
        select(SyncRun.id).where(
            SyncRun.source == RUN_SOURCES[scope],
            SyncRun.stat_date == stat_date,
            SyncRun.advertiser_id == str(advertiser_id),
            SyncRun.status == "ok",
        )
    ).first()
    return row is not None


def _quanyu_baseline_days(
    db, advertiser_ids: list[str], begin: date, finish: date, level: str | None = None
) -> dict[date, set[str]]:
    """全域导出基准覆盖的日期；这些日期没有乘方接口数据，不触发自动回补。"""
    if not advertiser_ids:
        return {}
    query = (
        select(FactProductBaseline.stat_date, FactProductBaseline.advertiser_id)
        .where(
            FactProductBaseline.advertiser_id.in_([str(item) for item in advertiser_ids]),
            FactProductBaseline.stat_date >= begin,
            FactProductBaseline.stat_date <= finish,
            FactProductBaseline.source == "quanyu",
        )
        .distinct()
    )
    if level:
        query = query.where(FactProductBaseline.source_level == level)
    result: dict[date, set[str]] = {}
    for stat_date, advertiser_id in db.execute(query).all():
        result.setdefault(stat_date, set()).add(str(advertiser_id))
    return result


def _pre_chengfang_days(
    db, advertiser_ids: list[str], begin: date, finish: date
) -> dict[date, set[str]]:
    """有全域基准的账户，在最早乘方基准日之前的日期也视为已覆盖，不再回补。"""
    ids = [str(item) for item in advertiser_ids]
    if not ids:
        return {}
    result: dict[date, set[str]] = {}
    finish_limit = finish + timedelta(days=1)
    for advertiser_id in dict.fromkeys(ids):
        # 逐账户 min()，走既有 (advertiser_id, stat_date) 索引定位首行，
        # 与原先 group_by 求 min 的结果完全等价，但不再整表分组扫描 20 万行基准。
        earliest = db.scalar(
            select(func.min(FactProductBaseline.stat_date)).where(
                FactProductBaseline.advertiser_id == advertiser_id,
                FactProductBaseline.source == "chengfang",
                FactProductBaseline.source_level == "product",
            )
        )
        if not earliest or earliest <= begin:
            # 无基准行，或最早基准日不晚于查询起点：原先的逐日填充一天也不会命中
            continue
        # 仅当窗口内确有早于最早基准日的日期时，才需要「该账户是否有全域基准」这一条件；
        # 存在性判断与原先的 DISTINCT 账户集合等价，且 LIMIT 1 走索引即停。
        has_quanyu = db.scalar(
            select(FactProductBaseline.id)
            .where(
                FactProductBaseline.advertiser_id == advertiser_id,
                FactProductBaseline.source == "quanyu",
            )
            .limit(1)
        )
        if has_quanyu is None:
            continue
        day = begin
        limit = min(earliest, finish_limit)
        while day < limit:
            result.setdefault(day, set()).add(advertiser_id)
            day += timedelta(days=1)
    return result


def _no_data_days(
    db, advertiser_ids: list[str], begin: date, finish: date, domain: str
) -> dict[date, set[str]]:
    """已确认零投放（无数据）的日期，按账户集合返回。"""
    ids = [str(item) for item in advertiser_ids]
    if not ids:
        return {}
    rows = db.execute(
        select(CatalogNoDataDate.stat_date, CatalogNoDataDate.advertiser_id)
        .where(
            CatalogNoDataDate.advertiser_id.in_(ids),
            CatalogNoDataDate.stat_date >= begin,
            CatalogNoDataDate.stat_date <= finish,
            CatalogNoDataDate.domain == domain,
        )
        .distinct()
    ).all()
    result: dict[date, set[str]] = {}
    for stat_date, advertiser_id in rows:
        result.setdefault(stat_date, set()).add(str(advertiser_id))
    return result


def confirm_no_data(
    db, stat_date: date, domain: str, advertiser_ids: list[str], *, note: str = "", source: str = "manual"
) -> int:
    """写入「确认零投放」标记；重复写入幂等。返回新增账户数。"""
    ids = [str(item) for item in advertiser_ids]
    if not ids:
        return 0
    existing = {
        str(item)
        for (item,) in db.execute(
            select(CatalogNoDataDate.advertiser_id).where(
                CatalogNoDataDate.stat_date == stat_date,
                CatalogNoDataDate.domain == domain,
                CatalogNoDataDate.advertiser_id.in_(ids),
            )
        ).all()
    }
    added = [item for item in ids if item not in existing]
    for advertiser_id in added:
        db.add(
            CatalogNoDataDate(
                advertiser_id=advertiser_id,
                stat_date=stat_date,
                domain=domain,
                source=source,
                note=note[:255],
            )
        )
    if added:
        db.commit()
    return len(added)


def _day_cost(db, stat_date: date, domain: str, advertiser_ids: list[str]) -> float:
    model = FactPlanProductDaily if domain == "plan_product" else FactMaterialDaily
    ids = [str(item) for item in advertiser_ids]
    if not ids:
        return 0.0
    return float(
        db.scalar(
            select(func.coalesce(func.sum(model.cost), 0.0)).where(
                model.advertiser_id.in_(ids),
                model.stat_date == stat_date,
            )
        )
        or 0.0
    )


def _confirm_zero_spend_day(
    db, stat_date: date, domain: str, advertiser_ids: list[str]
) -> None:
    """同步成功且该日消耗为 0 → 记为确认零投放，后续不再反复回补。

    只标记 7 天以前的日期：近 7 天仍可能有延迟归因，不能提前冻结。
    """
    if (_beijing_today() - stat_date).days < 7:
        return
    if _day_cost(db, stat_date, domain, advertiser_ids) > 0.005:
        return
    try:
        with WRITE_LOCK:
            confirm_no_data(
                db,
                stat_date,
                domain,
                advertiser_ids,
                note="同步成功且接口消耗为 0",
                source="auto",
            )
    except Exception:  # 标记失败不影响数据本身
        logger.debug("写入零投放标记失败：%s %s", stat_date, domain, exc_info=True)




def _scope_pending(db, scope: str, stat_date: date, accounts: list[Advertiser]) -> bool:
    return any(not _run_exists(db, scope, stat_date, item.advertiser_id) for item in accounts)


def _accounts(db, advertiser_ids: list[str] | None) -> list[Advertiser]:
    query = select(Advertiser).order_by(Advertiser.id)
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_([str(item) for item in advertiser_ids]))
    return list(db.scalars(query).all())


def _aweme_ids(advertiser_id: str, token: str) -> tuple[list[str], str]:
    items, error = _paged(AWEME_PATH, {"advertiser_id": advertiser_id, "page_size": 50}, token, "aweme_id_list", 5)
    ids = [str(item.get("aweme_id")) for item in items if item.get("aweme_id")]
    return ids, error


def _plan_list(advertiser_id: str, token: str, goal: str, day: date) -> tuple[list[dict], str]:
    """列账户当日全域计划；adlab_scene=OVERALL_PROJECT 必传，否则只能查到 UNI_PROJECT。"""
    plans: list[dict] = []
    error = ""
    for page in range(1, 21):
        body, err = _get(
            mbs.PLAN_PATH,
            {
                "advertiser_id": advertiser_id,
                "marketing_goal": goal,
                "adlab_scene": "OVERALL_PROJECT",
                "start_time": f"{day.isoformat()} 00:00:00",
                "end_time": f"{day.isoformat()} 23:59:59",
                "page": page,
                "page_size": 50,
            },
            token,
        )
        if body is None:
            error = err or "全域计划列表拉取失败"
            break
        ads = (body.get("data") or {}).get("ad_list") or []
        for item in ads:
            info = item.get("ad_info") or {}
            plan_id = str(info.get("ad_id") or info.get("id") or "")
            if not plan_id:
                continue
            plans.append(
                {
                    "plan_id": plan_id,
                    "plan_name": str(info.get("ad_name") or info.get("name") or ""),
                    "plan_type": "product" if goal == "VIDEO_PROM_GOODS" else "live",
                }
            )
        if len(ads) < 50:
            break
    return plans, error


def _upsert_dim_product(
    db,
    advertiser_id: str,
    shop_id: str,
    shop_name: str,
    product: dict,
    source: str,
    now: datetime,
) -> DimProduct | None:
    product_id = str(product.get("product_id") or product.get("id") or "")
    if not product_id:
        return None
    existing = db.scalars(
        select(DimProduct).where(
            DimProduct.advertiser_id == advertiser_id,
            DimProduct.product_id == product_id,
        )
    ).first()
    if existing is None:
        existing = DimProduct(
            advertiser_id=advertiser_id,
            product_id=product_id,
            first_seen_at=now,
        )
        db.add(existing)
        # SessionLocal 关闭了 autoflush，先 flush 才能让同事务内后续查询看到新行
        db.flush()
    existing.shop_id = shop_id or existing.shop_id or ""
    existing.shop_name = shop_name or existing.shop_name or ""
    name = str(product.get("name") or product.get("product_name") or "")
    if name:
        existing.name = name[:255]
    # 商品图字段可能是字符串，也可能是 {url_list/uri} 或数组，统一规整成 https 绝对地址；
    # 否则缺协议/域名的相对地址会原样落库，前端 <img> 直接破图。
    from app.services.product_cover_service import normalize_image_url

    image = normalize_image_url(
        product.get("img") or product.get("product_image") or product.get("image_url")
    )
    if image:
        existing.image_url = image[:512]
    category = str(product.get("category_name") or "")
    if category:
        existing.category_name = category[:128]
    for field, key in (("stock_num", "stock_num"), ("sell_num", "sell_num")):
        value = product.get(key)
        if value is not None:
            try:
                setattr(existing, field, int(value))
            except (TypeError, ValueError):
                pass
    # available/get 用 inventory 表示库存（uni_promotion/product/get 用 stock_num）
    inv = product.get("inventory")
    if inv is not None:
        try:
            existing.stock_num = int(inv)
        except (TypeError, ValueError):
            pass
    # 首次上架时间（available/get 的 sale_time）
    sale_time = product.get("sale_time") or product.get("saleTime")
    if sale_time:
        existing.sale_time = str(sale_time)[:32]
    # 商品标签（product_tag：破圈尖货/猜喜入选/店铺新品/搜索趋势品等），
    # promshop 接口返回在 product_info.product_tag，兼容顶层 tags/labels/recommend_reasons
    product_info = product.get("product_info") or {}
    reasons = (
        product.get("tags")
        or product.get("recommend_reasons")
        or product.get("labels")
        or product_info.get("product_tag")
    )
    tag_text = ""
    if isinstance(reasons, (list, tuple)):
        tag_text = ",".join(str(r) for r in reasons if r)
    elif reasons:
        tag_text = str(reasons)
    if tag_text:
        existing.tags = tag_text[:256]
    existing.sources = _merge_sources(existing.sources, source)[:96]
    existing.last_seen_at = now
    return existing


def _upsert_plan_product(
    db,
    advertiser_id: str,
    plan: dict,
    product_id: str,
    product_info: dict,
    audit_status: str,
    is_del: bool,
    source: str,
    now: datetime,
) -> None:
    if not product_id:
        return
    row = db.scalars(
        select(BridgePlanProduct).where(
            BridgePlanProduct.advertiser_id == advertiser_id,
            BridgePlanProduct.plan_id == plan["plan_id"],
            BridgePlanProduct.product_id == product_id,
        )
    ).first()
    if row is None:
        row = BridgePlanProduct(
            advertiser_id=advertiser_id,
            plan_id=plan["plan_id"],
            plan_type=plan["plan_type"],
            product_id=product_id,
            created_at=now,
        )
        db.add(row)
        db.flush()
    name = str(product_info.get("product_name") or product_info.get("name") or "")
    image = str(product_info.get("product_image") or product_info.get("img") or "")
    if name:
        row.product_name = name[:255]
    if image:
        row.product_image = image[:512]
    row.audit_status = str(audit_status or product_info.get("audit_status") or "")[:24]
    row.is_del = bool(is_del)
    row.source = source
    row.last_seen_at = now


# --------------------------------------------------------------------------- #
# 1. 商品维度库
# --------------------------------------------------------------------------- #
def sync_products(db, advertiser_ids: list[str] | None = None) -> dict:
    """逐账户拉商品库并增量 upsert：aweme 商品为主，店铺可售商品补充。"""
    accounts = _accounts(db, advertiser_ids)
    token = mbs._access_token(db)
    if not token:
        return {"status": "error", "message": "缺少千川 access_token", "accounts": [], "summary": {}}

    results = []
    total_products = 0
    for account in accounts:
        adv = account.advertiser_id
        shop_id = account.shop_id or ""
        shop_name = account.name or ""
        errors: list[str] = []
        seen: dict[str, dict] = {}
        now = utcnow()

        awemes, aweme_err = _aweme_ids(adv, token)
        if aweme_err:
            errors.append(f"授权抖音号: {aweme_err}")
        for aweme_id in awemes:
            items, error = _paged(
                PRODUCT_PATH,
                {
                    "advertiser_id": adv,
                    "aweme_id": aweme_id,
                    "filtering": json.dumps({}),
                    "page_size": PAGE_SIZE,
                },
                token,
                "product_list",
            )
            if error:
                errors.append(f"aweme {aweme_id} 商品: {error}")
            for item in items:
                pid = str(item.get("id") or "")
                if not pid:
                    continue
                seen[pid] = {**item, "product_id": pid, "_source": "uni_promotion"}

        available, available_err = _paged(
            AVAILABLE_PATH,
            {"advertiser_id": adv, "page_size": PAGE_SIZE},
            token,
            "product_list",
        )
        if available_err:
            errors.append(f"店铺可售商品: {available_err}")
        available_ids: set[str] = set()
        for item in available:
            pid = str(item.get("id") or "")
            if not pid:
                continue
            available_ids.add(pid)
            if pid in seen:
                for key in ("name", "img", "category_name", "sell_num", "inventory", "sale_time"):
                    if not seen[pid].get(key) and item.get(key):
                        seen[pid][key] = item[key]
                # 该商品同时在可售列表（可投），额外记录 available 来源，避免丢失可投标记
                seen[pid].setdefault("_extra_sources", []).append("available")
            else:
                seen[pid] = {**item, "product_id": pid, "_source": "available"}

        def _apply(product_map=seen, account_id=adv, sid=shop_id, sname=shop_name, ts=now, avail_ids=available_ids):
            for product in product_map.values():
                _upsert_dim_product(
                    db, account_id, sid, sname, product, product["_source"], ts
                )
                for extra in product.get("_extra_sources", []):
                    _upsert_dim_product(
                        db, account_id, sid, sname,
                        {"product_id": product["product_id"], "id": product["product_id"]},
                        extra, ts,
                    )
            # 重建可投标记：available 精确反映当前 product/available/get 结果，
            # 清除已下架商品残留的 available 来源（对齐千川后台「可投商品」数量）。
            if avail_ids:
                stale = db.scalars(
                    select(DimProduct).where(
                        DimProduct.advertiser_id == account_id,
                        DimProduct.sources.like("%available%"),
                    )
                ).all()
                for p in stale:
                    if p.product_id not in avail_ids:
                        p.sources = ",".join(
                            s for s in (p.sources or "").split(",") if s and s != "available"
                        )

        ok = run_write(db, _apply, label=f"商品库落库 {adv}")
        count = len(seen) if ok else 0
        total_products += count
        status = "ok" if not errors else "partial"
        message = "；".join(errors[:3])
        _log_run(db, "product", date.today(), adv, status, count, message)
        results.append(
            {
                "advertiserId": adv,
                "name": account.name,
                "awemes": len(awemes),
                "products": count,
                "status": status,
                "errors": errors[:5],
            }
        )
        logger.info("商品库同步 %s：%s 个商品，错误=%s", adv, count, message or "无")
    return {
        "status": "ok",
        "accounts": results,
        "summary": {"accounts": len(results), "products": total_products},
    }


# --------------------------------------------------------------------------- #
# 2. 计划-商品-素材关系
# --------------------------------------------------------------------------- #
def _sync_product_plan_products(db, adv: str, token: str, plan: dict, day: date, errors: list[str]) -> int:
    """ad/product/get：计划下商品。fields 只传指标字段，商品信息随行返回。"""
    if plan["plan_type"] != "product":
        return 0
    count = 0
    for page in range(1, 21):
        body, err = _get(
            AD_PRODUCT_PATH,
            {
                "advertiser_id": adv,
                "ad_id": plan["plan_id"],
                "marketing_goal": "VIDEO_PROM_GOODS",
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
                "fields": json.dumps(AD_PRODUCT_FIELDS),
                "page": page,
                "page_size": 100,
            },
            token,
        )
        if body is None:
            errors.append(f"计划 {plan['plan_id']} 商品: {err}")
            break
        data = body.get("data") or {}
        items = data.get("product_list") or []
        for item in items:
            product_info = item.get("product_info") or {}
            pid = str(item.get("product_id") or product_info.get("product_id") or "")
            _upsert_plan_product(
                db,
                adv,
                plan,
                pid,
                product_info,
                product_info.get("audit_status", ""),
                bool(item.get("is_del")),
                "ad_product_get",
                utcnow(),
            )
            if pid:
                _upsert_dim_product(
                    db,
                    adv,
                    "",
                    "",
                    {"product_id": pid, **product_info},
                    "material_binding",
                    utcnow(),
                )
                count += 1
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if not items or page >= total_page:
            break
    return count


def _sync_plan_materials(db, adv: str, token: str, plan: dict, errors: list[str]) -> int:
    """ad/material/get：计划下素材，记录来源/自选或自动/绑定商品。"""
    count = 0
    for page in range(1, 41):
        body, err = _get(
            AD_MATERIAL_PATH,
            {
                "advertiser_id": adv,
                "ad_id": plan["plan_id"],
                "marketing_goal": "VIDEO_PROM_GOODS"
                if plan["plan_type"] == "product"
                else "LIVE_PROM_GOODS",
                "filtering": json.dumps(
                    {
                        "material_type": "VIDEO",
                        "material_status": "ALL",
                        "material_select_type": "ALL",
                    }
                ),
                "page": page,
                "page_size": 100,
            },
            token,
        )
        if body is None:
            errors.append(f"计划 {plan['plan_id']} 素材: {err}")
            break
        data = body.get("data") or {}
        infos = data.get("ad_material_infos") or []
        now = utcnow()
        for info in infos:
            video = (info.get("material_info") or {}).get("video_material") or {}
            material_id = str(video.get("material_id") or "")
            if not material_id:
                continue
            aweme_ids = [str(item) for item in (info.get("aweme_id_list") or []) if item]
            aweme_item_id = str(video.get("aweme_item_id") or "")
            product_ids = [str(item) for item in (info.get("product_id_list") or []) if item]
            product_info = info.get("product_info") or []
            row = db.scalars(
                select(BridgePlanMaterial).where(
                    BridgePlanMaterial.advertiser_id == adv,
                    BridgePlanMaterial.plan_id == plan["plan_id"],
                    BridgePlanMaterial.material_id == material_id,
                )
            ).first()
            if row is None:
                row = BridgePlanMaterial(
                    advertiser_id=adv,
                    plan_id=plan["plan_id"],
                    plan_type=plan["plan_type"],
                    material_id=material_id,
                    created_at=now,
                )
                db.add(row)
                db.flush()
            row.material_name = str(video.get("title") or "")[:255]
            row.plan_name = str(plan.get("plan_name") or "")[:200]
            row.material_source = "AWEME_VIDEO" if (aweme_item_id or aweme_ids) else "AD"
            row.material_select_type = str(info.get("material_select_type") or "UNKNOWN")[:16]
            row.material_status = str(info.get("material_status") or "")[:24]
            row.audit_status = str(info.get("audit_status") or "")[:24]
            row.cover_url = str((video.get("cover_image") or {}).get("image_url") or "")[:512]
            try:
                row.duration = int(video.get("video_duration") or 0)
            except (TypeError, ValueError):
                row.duration = 0
            row.aweme_item_id = aweme_item_id[:64]
            row.aweme_ids = ",".join(aweme_ids)[:255]
            row.product_ids = ",".join(product_ids)[:512]
            row.product_info_json = json.dumps(product_info, ensure_ascii=False)[:4000]
            row.stats_cost = _num(
                _first_value(
                    info.get("stats_info") or {},
                    "stat_cost_for_overall_roi2",
                    "stat_cost_for_roi2",
                )
            )
            row.last_seen_at = now
            count += 1
            for item in product_info if isinstance(product_info, list) else []:
                pid = str(item.get("product_id") or "")
                _upsert_dim_product(db, adv, "", "", item, "material_binding", now)
                if pid:
                    _upsert_plan_product(
                        db, adv, plan, pid, item, "", False, "material_binding", now
                    )
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if not infos or page >= total_page:
            break
    return count


def sync_plan_relations(db, advertiser_ids: list[str] | None = None, day: date | None = None) -> dict:
    """同步计划→商品、计划→素材（来源/自选/绑商品）。"""
    accounts = _accounts(db, advertiser_ids)
    token = mbs._access_token(db)
    if not token:
        return {"status": "error", "message": "缺少千川 access_token", "accounts": [], "summary": {}}
    day = day or date.today()
    results = []
    total_products = 0
    total_materials = 0
    source_stats = {"AD": 0, "AWEME_VIDEO": 0, "UNKNOWN": 0}
    select_stats = {"CUSTOM": 0, "AUTO": 0, "UNKNOWN": 0}

    for account in accounts:
        adv = account.advertiser_id
        errors: list[str] = []
        product_plans, err1 = _plan_list(adv, token, "VIDEO_PROM_GOODS", day)
        live_plans, err2 = _plan_list(adv, token, "LIVE_PROM_GOODS", day)
        if err1:
            errors.append(err1)
        if err2:
            errors.append(err2)
        plans = product_plans + live_plans
        plan_products = 0
        plan_materials = 0
        local_source = {"AD": 0, "AWEME_VIDEO": 0, "UNKNOWN": 0}
        local_select = {"CUSTOM": 0, "AUTO": 0, "UNKNOWN": 0}

        # 逐计划提交：关系同步含多次接口翻页，整账户包在一个写事务里会长时间占住
        # SQLite 写锁，导致盯盘快照写不进来；按计划提交把锁粒度降到单计划。
        for plan in plans:
            counts = {"products": 0, "materials": 0}

            def _apply(one_plan=plan, counter=counts):
                counter["products"] = 0
                counter["materials"] = 0
                counter["products"] = _sync_product_plan_products(
                    db, adv, token, one_plan, day, errors
                )
                counter["materials"] = _sync_plan_materials(db, adv, token, one_plan, errors)

            if run_write(db, _apply, label=f"计划关系落库 {adv}/{plan['plan_id']}"):
                plan_products += counts["products"]
                plan_materials += counts["materials"]

        # 统计本账户素材来源/自选占比（按当前关系表），失败不影响数据
        rows = db.scalars(
            select(BridgePlanMaterial).where(BridgePlanMaterial.advertiser_id == adv)
        ).all()
        for row in rows:
            key = row.material_source if row.material_source in local_source else "UNKNOWN"
            local_source[key] += 1
            skey = row.material_select_type if row.material_select_type in local_select else "UNKNOWN"
            local_select[skey] += 1
        total_products += plan_products
        total_materials += plan_materials
        for key in source_stats:
            source_stats[key] += local_source[key]
        for key in select_stats:
            select_stats[key] += local_select[key]
        status = "ok" if not errors else "partial"
        _log_run(db, "relation", day, adv, status, plan_products + plan_materials, "；".join(errors[:3]))
        results.append(
            {
                "advertiserId": adv,
                "name": account.name,
                "plans": {"product": len(product_plans), "live": len(live_plans)},
                "planProducts": plan_products,
                "planMaterials": plan_materials,
                "materialSource": local_source,
                "selectType": local_select,
                "status": status,
                "errors": errors[:5],
            }
        )
        logger.info(
            "计划关系同步 %s：商品计划 %s / 直播计划 %s / 计划商品 %s / 计划素材 %s",
            adv, len(product_plans), len(live_plans), plan_products, plan_materials,
        )
    return {
        "status": "ok",
        "accounts": results,
        "summary": {
            "accounts": len(results),
            "planProducts": total_products,
            "planMaterials": total_materials,
            "materialSource": source_stats,
            "selectType": select_stats,
        },
    }


# --------------------------------------------------------------------------- #
# 2.1 计划-商品整体投放（含全部素材类型）
# --------------------------------------------------------------------------- #
def _report_product_plan_ids(adv: str, token: str, day: date, errors: list[str]) -> list[str]:
    """商品视图当天出现过的计划 ID（同时覆盖自选商品与全店托管）。

    uni_promotion/list 只返回自选商品计划；全店托管计划不会出现在该列表里，
    必须从报表的 ad_id 维度补齐，否则商品库会少一整块消耗。
    """
    plan_ids: list[str] = []
    for page in range(1, 6):
        body, err = _get(
            REPORT_PATH,
            {
                "advertiser_id": adv,
                "data_topic": "OVERALL_ROI_PRODUCT_PROJECT",
                "data_period": settings.report_data_period,
                "dimensions": json.dumps(["ad_id"]),
                "metrics": json.dumps(["stat_cost_for_overall_roi2"]),
                "filters": json.dumps([]),
                "order_by": json.dumps(
                    [{"type": 2, "field": "stat_cost_for_overall_roi2"}]
                ),
                "start_time": f"{day.isoformat()} 00:00:00",
                "end_time": f"{day.isoformat()} 23:59:59",
                "page": page,
                "page_size": 100,
            },
            token,
        )
        if body is None:
            errors.append(f"商品计划报表第 {page} 页: {err}")
            break
        data = body.get("data") or {}
        rows = data.get("rows") or []
        for row in rows:
            dimension = (row.get("dimensions") or {}).get("ad_id") or {}
            plan_id = str(dimension.get("Value") or dimension.get("value") or "")
            if plan_id:
                plan_ids.append(plan_id)
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if not rows or page >= total_page:
            break
    return plan_ids


def _product_stats_bucket(stats: dict) -> dict:
    # 优先综合成本（含达人佣金）；计划商品接口未放开时用 stat_cost_for_roi2 兜底
    cost = _num(_first_value(stats, "stat_cost_for_overall_roi2", "stat_cost_for_roi2"))
    settle = _num(_gv(stats.get("total_order_settle_amount_for_roi2_1h")))
    gmv = _num(_gv(stats.get("total_pay_order_gmv_include_coupon_for_roi2")))
    # 净成交综合 ROI 统一用 1h 净成交 ÷ 综合成本，与汇总口径一致
    roi = round(settle / cost, 4) if cost else 0.0
    return {
        "cost": cost,
        "gmv": gmv,
        "order_count": _num(_gv(stats.get("total_pay_order_count_for_roi2"))),
        "settle_amount": settle,
        "settle_order_count": _num(
            _gv(stats.get("total_order_settle_count_for_roi2_1h"))
        ),
        "refund_amount": _num(
            _gv(stats.get("total_refund_order_gmv_for_roi2_1h_all"))
        ),
        "refund_order_count": _num(
            _gv(stats.get("total_refund_order_count_for_roi2_1h"))
        ),
        "roi": roi,
        "pay_roi": round(gmv / cost, 4) if cost else 0.0,
    }


# ad/product/get 单页最多 100 条；全店托管计划常有 10~20 页，逐页串行是主要耗时。
# 第 1 页拿到 total_page 后，其余页用 4 个 worker 有限并发；接口级闸门已按 20 QPS
# 跨账户错峰，40100 只冷却本接口，不再因为 3 个 worker 就牺牲吞吐。
PRODUCT_PAGE_WORKERS = 4


def _fetch_plan_products(
    path: str, params: dict, token: str, should_stop=None
) -> tuple[list[dict] | None, str, dict | None]:
    """拉取一个计划下全部商品页，返回 (items, 错误, 第 1 页响应)。"""
    if should_stop and should_stop():
        return None, "手动刷新优先", {"code": -1, "message": "手动刷新优先"}
    first, err = _get(path, {**params, "page": 1}, token)
    # 40100 等瞬时错误先重试同一接口；40000 留给调用方判断自选/全店接口是否用错。
    for attempt in range(2):
        if first is not None and (
            first.get("code") in (None, 0) or first.get("code") == 40000
        ):
            break
        limiter.sleep_backoff(attempt + 1, base=1.0, cap=8.0)
        first, err = _get(path, {**params, "page": 1}, token)
    if first is None:
        return None, err or "拉取失败", None
    if first.get("code") not in (None, 0):
        return None, f"{first.get('code')} {first.get('message') or err or ''}".strip(), first

    data = first.get("data") or {}
    items = list(data.get("product_list") or [])
    total_page = max(1, int((data.get("page_info") or {}).get("total_page") or 1))
    if total_page <= 1:
        return items, "", first

    def _page(page_no: int):
        if should_stop and should_stop():
            return page_no, (None, "手动刷新优先")
        return page_no, _get(path, {**params, "page": page_no}, token)

    page_errors: list[str] = []
    with ThreadPoolExecutor(
        max_workers=min(PRODUCT_PAGE_WORKERS, total_page - 1)
    ) as pool:
        for page_no, (body, page_err) in pool.map(_page, range(2, total_page + 1)):
            if body is None or body.get("code") not in (None, 0):
                page_errors.append(
                    f"第 {page_no} 页: "
                    f"{page_err or (body or {}).get('message') or '拉取失败'}"
                )
                continue
            items.extend((body.get("data") or {}).get("product_list") or [])
    return items, "；".join(page_errors[:3]), first


def sync_plan_product_daily(
    db,
    stat_date: date,
    advertiser_ids: list[str] | None = None,
    should_stop=None,
) -> dict:
    """按日拉取推商品计划下「每个商品」的整体投放数据（含全部素材类型）。

    - 自选商品计划：uni_promotion/ad/product/get；
    - 全店托管计划：uni_promotion/promshop/product/get。
    计划 ID 从报表 ad_id 维度补齐，因为 uni_promotion/list 不返回全店托管计划。
    逐商品消耗之和等于计划整体报表，因此可作为商品库收起行的整体口径；
    视频素材明细仍以 fact_material_daily 为准。
    """
    accounts = _accounts(db, advertiser_ids)
    token = mbs._access_token(db)
    if not token:
        return {"status": "error", "message": "缺少千川 access_token", "accounts": [], "summary": {}}

    results = []
    total_rows = 0
    for account in accounts:
        # 手动刷新在等锁时，定时任务在账户边界让出，不再整批跑完 5 个账户。
        if should_stop and should_stop():
            logger.info("检测到手动刷新等待，定时同步在账户边界提前结束")
            break
        adv = account.advertiser_id
        errors: list[str] = []
        self_plans, plan_err = _plan_list(adv, token, "VIDEO_PROM_GOODS", stat_date)
        if plan_err:
            errors.append(plan_err)
        self_ids = {str(plan["plan_id"]) for plan in self_plans}
        # 自选商品计划的计划名由计划列表返回；全店托管计划接口不返回名称，留空，
        # 由前端用「全店托管计划」类型标签兜底展示。
        plan_names = {
            str(plan["plan_id"]): str(plan.get("plan_name") or "")
            for plan in self_plans
        }
        report_ids = _report_product_plan_ids(adv, token, stat_date, errors)
        plan_ids = list(dict.fromkeys([*self_ids, *report_ids]))
        daily: dict[tuple[str, str], dict] = {}
        source_by_plan: dict[str, str] = {}

        for plan_id in plan_ids:
            if should_stop and should_stop():
                # 让位时标记为 partial，避免 clean=True 把未拉到的商品删掉。
                errors.append("定时同步让位给手动刷新")
                break
            is_full_store = plan_id not in self_ids
            path = PROMSHOP_PRODUCT_PATH if is_full_store else AD_PRODUCT_PATH
            source = "promshop_product_get" if is_full_store else "ad_product_get"
            params = {
                "advertiser_id": adv,
                "ad_id": plan_id,
                "start_date": stat_date.isoformat(),
                "end_date": stat_date.isoformat(),
                "fields": json.dumps(AD_PRODUCT_FIELDS),
                "page_size": 100,
            }
            if is_full_store:
                # 全店托管商品可能有上千个，按消耗倒序
                params.update({"order_field": "stat_cost_for_overall_roi2", "order_type": "DESC"})
            else:
                params["marketing_goal"] = "VIDEO_PROM_GOODS"

            items, page_err, first_body = _fetch_plan_products(
                path, params, token, should_stop
            )
            if first_body is None or first_body.get("code") == 40000:
                # 自选 / 全店判断兜底：用错接口时换另一个再试一次
                fallback = AD_PRODUCT_PATH if is_full_store else PROMSHOP_PRODUCT_PATH
                fallback_source = "ad_product_get" if is_full_store else "promshop_product_get"
                fallback_params = {
                    key: value
                    for key, value in params.items()
                    if key not in ("order_field", "order_type", "marketing_goal")
                }
                if fallback == AD_PRODUCT_PATH:
                    fallback_params["marketing_goal"] = "VIDEO_PROM_GOODS"
                items, page_err, first_body = _fetch_plan_products(
                    fallback, fallback_params, token, should_stop
                )
                if first_body is None or first_body.get("code") not in (None, 0):
                    errors.append(
                        f"计划 {plan_id} 商品整体指标: "
                        f"{(first_body or {}).get('message') or page_err or '拉取失败'}"
                    )
                    continue
                source = fallback_source
            elif first_body.get("code") not in (None, 0):
                errors.append(
                    f"计划 {plan_id} 商品整体指标: "
                    f"{first_body.get('code')} {first_body.get('message') or ''}"
                )
                continue

            if page_err:
                errors.append(f"计划 {plan_id} 商品整体指标: {page_err}")
            source_by_plan[plan_id] = source
            for item in items or []:
                product_info = item.get("product_info") or {}
                product_id = str(
                    item.get("product_id") or product_info.get("product_id") or ""
                )
                if not product_id:
                    continue
                daily[(plan_id, product_id)] = {
                    "stats": _product_stats_bucket(item.get("stats_info") or {}),
                    "is_del": bool(item.get("is_del")),
                    "tags": [str(t) for t in (product_info.get("product_tag") or [])],
                    "name": str(product_info.get("product_name") or ""),
                    "image": str(product_info.get("product_image") or ""),
                }

        now = utcnow()

        def _apply(
            daily_map=daily,
            account_id=adv,
            day=stat_date,
            ts=now,
            clean=not errors,
            sources=source_by_plan,
            names=plan_names,
        ):
            if clean:
                db.execute(
                    delete(FactPlanProductDaily).where(
                        FactPlanProductDaily.advertiser_id == account_id,
                        FactPlanProductDaily.stat_date == day,
                    )
                )
            for (plan_id, product_id), data in daily_map.items():
                row = db.scalars(
                    select(FactPlanProductDaily).where(
                        FactPlanProductDaily.advertiser_id == account_id,
                        FactPlanProductDaily.stat_date == day,
                        FactPlanProductDaily.plan_id == plan_id,
                        FactPlanProductDaily.product_id == product_id,
                    )
                ).first()
                if row is None:
                    row = FactPlanProductDaily(
                        advertiser_id=account_id,
                        stat_date=day,
                        plan_id=plan_id,
                        product_id=product_id,
                        created_at=ts,
                    )
                    db.add(row)
                for field, value in data["stats"].items():
                    setattr(row, field, value)
                row.is_del = bool(data.get("is_del"))
                row.source = sources.get(plan_id, "ad_product_get")
                row.plan_name = str(names.get(plan_id) or "")[:200]
                # 商品维度库回填：无论有无标签都写入（含「在投但无 product_tag」的商品）。
                # 之前只在有标签时 upsert，导致零投放数据、无标签的在投商品不落 dim_products，
                # 商品视图因此漏掉它们（千川后台 296 = 自选 30 + 托管 266 口径下的 8 个）。
                _upsert_dim_product(
                    db, account_id, "", "",
                    {
                        "product_id": product_id,
                        "name": data.get("name") or "",
                        "img": data.get("image") or "",
                        "tags": data.get("tags") or [],
                    },
                    sources.get(plan_id, "ad_product_get"), ts,
                )

        ok = run_write(db, _apply, label=f"计划商品整体指标落库 {adv} {stat_date}")
        row_count = len(daily) if ok else 0
        total_rows += row_count
        status = "ok" if not errors else "partial"
        _log_run(db, "plan_product", stat_date, adv, status, row_count, "；".join(errors[:3]))
        results.append(
            {
                "advertiserId": adv,
                "name": account.name,
                "statDate": stat_date.isoformat(),
                "plans": len(plan_ids),
                "selfSelectPlans": len([pid for pid in plan_ids if pid in self_ids]),
                "fullStorePlans": len([pid for pid in plan_ids if pid not in self_ids]),
                "rows": row_count,
                "status": status,
                "errors": errors[:5],
            }
        )
        logger.info(
            "计划商品整体指标 %s %s：计划 %s 个（自选 %s / 全店 %s），落库 %s 行",
            adv,
            stat_date,
            len(plan_ids),
            len([pid for pid in plan_ids if pid in self_ids]),
            len([pid for pid in plan_ids if pid not in self_ids]),
            row_count,
        )
    return {
        "status": "ok",
        "statDate": stat_date.isoformat(),
        "accounts": results,
        "summary": {"accounts": len(results), "rows": total_rows},
    }


def _beijing_today() -> date:
    """库内 utcnow 为 UTC，页面口径按北京时间自然日。"""
    return (utcnow() + timedelta(hours=8)).date()


def product_report_earliest_date(today: date | None = None) -> date:
    """推商品报表允许的最早起始日：今天 − 180 天。"""
    return (today or _beijing_today()) - timedelta(
        days=PRODUCT_REPORT_MAX_LOOKBACK_DAYS
    )


def validate_product_report_lookback(begin: date, today: date | None = None) -> None:
    """推商品报表 180 天回溯校验；早于最早日期时拒绝。"""
    base = today or _beijing_today()
    earliest = product_report_earliest_date(base)
    if begin < earliest:
        raise ValueError(
            f"推商品报表仅支持近 {PRODUCT_REPORT_MAX_LOOKBACK_DAYS} 天数据，"
            f"起始日期不能早于 {earliest.isoformat()}（今天 {base.isoformat()}）"
        )


def _range_state_key(advertiser_ids: list[str], day: date) -> str:
    return f"{','.join(sorted(str(item) for item in advertiser_ids))}|{day.isoformat()}"


def _is_frozen_day(db, day: date, advertiser_ids: list[str]) -> bool:
    """该日所有账户都已被基准监控冻结时，不再自动回源，直接读导出。"""
    from app.models.catalog import BaselineFreezeState

    rows = db.execute(
        select(BaselineFreezeState.advertiser_id).where(
            BaselineFreezeState.stat_date == day,
            BaselineFreezeState.status == "frozen",
        )
    ).all()
    frozen = {str(row[0]) for row in rows}
    ids = {str(item) for item in advertiser_ids}
    return bool(ids) and ids.issubset(frozen)


def _recent_refresh_needed(
    db, scope: str, day: date, advertiser_ids: list[str]
) -> bool:
    """按数据年龄分档判断是否需要重刷；今天始终需要，50 天以前不再自动重刷。"""
    ids = [str(item) for item in advertiser_ids]
    today = _beijing_today()
    age = (today - day).days
    if not ids or age < 0 or age > REFRESH_MAX_DAYS:
        return False
    if scope == "plan_product" and _is_frozen_day(db, day, ids):
        return False
    # 已确认零投放（导出无行 / 接口消耗 0）的日期不再重刷
    confirmed = _no_data_days(db, ids, day, day, scope).get(day, set())
    if set(ids).issubset(confirmed):
        return False
    if age == 0:
        return True
    if age == 1:
        # 昨天：日终后平台仍在回补成交/净成交，固定每 1 小时强制重算一次，
        # 避免 10:00 后最后一次快照一直停在那、下午对账偏低。
        interval = 3600
    else:
        interval = next(
            seconds for max_age, seconds in REFRESH_TIERS if age <= max_age
        )
    cutoff = utcnow() - timedelta(seconds=interval)
    rows = db.execute(
        select(SyncRun.advertiser_id, func.max(SyncRun.finished_at))
        .where(
            SyncRun.source == RUN_SOURCES[scope],
            SyncRun.status == "ok",
            SyncRun.stat_date == day,
            SyncRun.advertiser_id.in_(ids),
        )
        .group_by(SyncRun.advertiser_id)
    ).all()
    latest = {str(advertiser_id): finished for advertiser_id, finished in rows}
    for advertiser_id in ids:
        finished = latest.get(advertiser_id)
        if finished is None or finished < cutoff:
            return True
    return False


def _backfill_range_worker(dates: list[date], advertiser_ids: list[str]) -> None:
    """后台逐日补采；每天一个事务，失败不阻塞后续日期。"""
    with SessionLocal() as db:
        for day in dates:
            key = _range_state_key(advertiser_ids, day)
            with _RANGE_BACKFILL_LOCK:
                _RANGE_STATE[key] = {"status": "running", "message": ""}
            try:
                result = _sync_many_locked(db, "plan_product", day, advertiser_ids)
                failed = [
                    item
                    for item in result.get("accounts") or []
                    if item.get("status") != "ok"
                ]
                if failed:
                    message = "；".join(
                        str(err)
                        for item in failed
                        for err in (item.get("errors") or [item.get("status") or "失败"])
                    )[:200]
                    state = "error"
                else:
                    message, state = "", "done"
                    _confirm_zero_spend_day(db, day, "plan_product", advertiser_ids)
            except Exception as exc:  # 后台线程不能因单日失败退出
                logger.exception("商品库区间补采失败：%s", day)
                message, state = str(exc)[:200], "error"
            with _RANGE_BACKFILL_LOCK:
                _RANGE_STATE[key] = {
                    "status": state,
                    "message": message,
                    "finishedAt": utcnow().isoformat(),
                }
                _RANGE_INFLIGHT.discard(key)


def ensure_plan_product_coverage(
    db, advertiser_ids: list[str], begin: date, finish: date
) -> dict:
    """检查查询区间内每个自然日是否有完整的计划商品快照，缺失日触发后台补采。

    覆盖判定（按账户）：
    1) 该日 fact_plan_product_daily 有行；或
    2) 该日每个账户都有 status=ok 的同步记录（确实无投放时行数为 0 也算已覆盖）。
    今天不触发补采，由 30 分钟定时任务刷新；早于 180 天的日期直接标记无法补采。
    """
    ids = [str(item) for item in (advertiser_ids or [])]
    today = _beijing_today()
    earliest = today - timedelta(days=MAX_DAYS_SPAN - 1)
    requested: list[date] = []
    day = begin
    while day <= finish:
        requested.append(day)
        day += timedelta(days=1)

    out_of_range = [item.isoformat() for item in requested if item < earliest]
    window_days = [item for item in requested if earliest <= item <= today]
    coverage = {
        "requestedDates": [item.isoformat() for item in requested],
        "existingDates": [],
        "backfilledDates": [],
        "pendingDates": [],
        "failedDates": [],
        "emptyDates": [],
        "staleDates": [],
        "todayDates": [],
        "outOfRangeDates": out_of_range,
        "baselineDates": [],
        "zeroSpendDates": [],
    }
    if not ids or not window_days:
        return coverage

    run_rows = db.execute(
        select(SyncRun.stat_date, SyncRun.advertiser_id)
        .where(
            SyncRun.source == RUN_SOURCES["plan_product"],
            SyncRun.status == "ok",
            SyncRun.stat_date >= window_days[0],
            SyncRun.stat_date <= window_days[-1],
            SyncRun.advertiser_id.in_(ids),
        )
        .distinct()
    ).all()
    run_days: dict[date, set[str]] = {}
    for stat_date, advertiser_id in run_rows:
        run_days.setdefault(stat_date, set()).add(str(advertiser_id))

    scope = set(ids)
    # 只认每个账户都有 status=ok 的同步记录：partial 会留下部分行，
    # 仅凭「有行」判断会把半量快照当成已覆盖。
    covered = {item for item, advs in run_days.items() if scope.issubset(advs)}
    stale = {
        item
        for item in covered
        if item < today and _recent_refresh_needed(db, "plan_product", item, ids)
    }
    covered -= stale
    coverage["staleDates"] = sorted(item.isoformat() for item in stale)
    # 全域推广日期没有乘方接口数据，由后台导出基准覆盖，不触发自动回补。
    baseline_days = _quanyu_baseline_days(
        db, ids, window_days[0], window_days[-1], "product"
    )
    for day, advs in _pre_chengfang_days(
        db, ids, window_days[0], window_days[-1]
    ).items():
        baseline_days.setdefault(day, set()).update(advs)
    baseline_covered = {
        day for day, advs in baseline_days.items() if scope.issubset(advs)
    }
    covered |= baseline_covered
    coverage["baselineDates"] = sorted(item.isoformat() for item in baseline_covered)
    # 已确认零投放的日期视为已覆盖，不再触发回补、不算缺日
    zero_days = _no_data_days(db, ids, window_days[0], window_days[-1], "plan_product")
    zero_covered = {
        day for day, advs in zero_days.items() if scope.issubset(advs)
    }
    covered |= zero_covered
    coverage["zeroSpendDates"] = sorted(item.isoformat() for item in zero_covered)

    launches: list[date] = []
    now_ts = time.time()
    for current in window_days:
        if current == today:
            coverage["todayDates"].append(current.isoformat())
            continue
        if current in covered:
            continue
        key = _range_state_key(ids, current)
        with _RANGE_BACKFILL_LOCK:
            in_flight = key in _RANGE_INFLIGHT
            last = _RANGE_TRIGGERED.get(key, 0)
        if not in_flight and now_ts - last > _RANGE_RETRY_SECONDS:
            launches.append(current)

    if launches:
        with _RANGE_BACKFILL_LOCK:
            for current in launches:
                key = _range_state_key(ids, current)
                _RANGE_INFLIGHT.add(key)
                _RANGE_TRIGGERED[key] = now_ts
        threading.Thread(
            target=_backfill_range_worker,
            args=(launches, ids),
            name="catalog-range-backfill",
            daemon=True,
        ).start()

    for current in window_days:
        if current == today:
            continue
        key = _range_state_key(ids, current)
        with _RANGE_BACKFILL_LOCK:
            state = dict(_RANGE_STATE.get(key) or {})
            in_flight = key in _RANGE_INFLIGHT
        if current in covered:
            if key in _RANGE_TRIGGERED:
                coverage["backfilledDates"].append(current.isoformat())
            else:
                coverage["existingDates"].append(current.isoformat())
        elif in_flight or state.get("status") == "running":
            coverage["pendingDates"].append(current.isoformat())
        elif state.get("status") == "error":
            coverage["failedDates"].append(current.isoformat())
        elif state.get("status") == "done":
            coverage["emptyDates"].append(current.isoformat())
        else:
            coverage["pendingDates"].append(current.isoformat())
    coverage["incompleteDates"] = sorted(
        set(coverage["pendingDates"]) | set(coverage["failedDates"])
    )
    coverage["complete"] = not coverage["incompleteDates"]
    return coverage


def _backfill_material_worker(dates: list[date], advertiser_ids: list[str]) -> None:
    with SessionLocal() as db:
        for day in dates:
            key = _range_state_key(advertiser_ids, day)
            with _MATERIAL_RANGE_LOCK:
                _MATERIAL_STATE[key] = {"status": "running", "message": ""}
            try:
                result = _sync_many_locked(db, "material", day, advertiser_ids)
                failed = [
                    item
                    for item in result.get("accounts") or []
                    if item.get("status") != "ok"
                ]
                if failed:
                    message = "；".join(
                        str(err)
                        for item in failed
                        for err in (item.get("errors") or [item.get("status") or "失败"])
                    )[:200]
                    state = "error"
                else:
                    message, state = "", "done"
                    _confirm_zero_spend_day(db, day, "material", advertiser_ids)
            except Exception as exc:
                logger.exception("素材库区间补采失败：%s", day)
                message, state = str(exc)[:200], "error"
            with _MATERIAL_RANGE_LOCK:
                _MATERIAL_STATE[key] = {
                    "status": state,
                    "message": message,
                    "finishedAt": utcnow().isoformat(),
                }
                _MATERIAL_INFLIGHT.discard(key)


def ensure_material_coverage(
    db, advertiser_ids: list[str], begin: date, finish: date
) -> dict:
    """检查区间内视频素材事实表覆盖情况，缺失日触发后台补采（逻辑同计划商品表）。"""
    ids = [str(item) for item in (advertiser_ids or [])]
    today = _beijing_today()
    earliest = today - timedelta(days=MAX_DAYS_SPAN - 1)
    requested: list[date] = []
    day = begin
    while day <= finish:
        requested.append(day)
        day += timedelta(days=1)

    coverage = {
        "requestedDates": [item.isoformat() for item in requested],
        "existingDates": [],
        "backfilledDates": [],
        "pendingDates": [],
        "failedDates": [],
        "emptyDates": [],
        "staleDates": [],
        "todayDates": [],
        "outOfRangeDates": [item.isoformat() for item in requested if item < earliest],
        "baselineDates": [],
    }
    window_days = [item for item in requested if earliest <= item <= today]
    if not ids or not window_days:
        return coverage

    run_rows = db.execute(
        select(SyncRun.stat_date, SyncRun.advertiser_id)
        .where(
            SyncRun.source == RUN_SOURCES["material"],
            SyncRun.status == "ok",
            SyncRun.stat_date >= window_days[0],
            SyncRun.stat_date <= window_days[-1],
            SyncRun.advertiser_id.in_(ids),
        )
        .distinct()
    ).all()
    run_days: dict[date, set[str]] = {}
    for stat_date, advertiser_id in run_rows:
        run_days.setdefault(stat_date, set()).add(str(advertiser_id))

    scope = set(ids)
    # 与整体口径一致：partial 写入会留下部分行，必须以 ok 同步记录为准。
    covered = {item for item, advs in run_days.items() if scope.issubset(advs)}
    stale = {
        item
        for item in covered
        if item < today and _recent_refresh_needed(db, "material", item, ids)
    }
    covered -= stale
    coverage["staleDates"] = sorted(item.isoformat() for item in stale)
    # 全域推广日期没有乘方素材接口数据，不再触发自动回补。
    baseline_days = _quanyu_baseline_days(db, ids, window_days[0], window_days[-1])
    for day, advs in _pre_chengfang_days(
        db, ids, window_days[0], window_days[-1]
    ).items():
        baseline_days.setdefault(day, set()).update(advs)
    baseline_covered = {
        day for day, advs in baseline_days.items() if scope.issubset(advs)
    }
    covered |= baseline_covered
    coverage["baselineDates"] = sorted(item.isoformat() for item in baseline_covered)
    # 已确认零投放的日期视为已覆盖，不再触发回补、不算缺日
    zero_days = _no_data_days(db, ids, window_days[0], window_days[-1], "material")
    zero_covered = {
        day for day, advs in zero_days.items() if scope.issubset(advs)
    }
    covered |= zero_covered
    coverage["zeroSpendDates"] = sorted(item.isoformat() for item in zero_covered)

    launches: list[date] = []
    now_ts = time.time()
    for current in window_days:
        if current == today:
            coverage["todayDates"].append(current.isoformat())
            continue
        if current in covered:
            continue
        key = _range_state_key(ids, current)
        with _MATERIAL_RANGE_LOCK:
            in_flight = key in _MATERIAL_INFLIGHT
            last = _MATERIAL_TRIGGERED.get(key, 0)
        if not in_flight and now_ts - last > _RANGE_RETRY_SECONDS:
            launches.append(current)
    if launches:
        with _MATERIAL_RANGE_LOCK:
            for current in launches:
                key = _range_state_key(ids, current)
                _MATERIAL_INFLIGHT.add(key)
                _MATERIAL_TRIGGERED[key] = now_ts
        threading.Thread(
            target=_backfill_material_worker,
            args=(launches, ids),
            name="catalog-material-range-backfill",
            daemon=True,
        ).start()

    for current in window_days:
        if current == today:
            continue
        key = _range_state_key(ids, current)
        with _MATERIAL_RANGE_LOCK:
            state = dict(_MATERIAL_STATE.get(key) or {})
            in_flight = key in _MATERIAL_INFLIGHT
        if current in covered:
            if key in _MATERIAL_TRIGGERED:
                coverage["backfilledDates"].append(current.isoformat())
            else:
                coverage["existingDates"].append(current.isoformat())
        elif in_flight or state.get("status") == "running":
            coverage["pendingDates"].append(current.isoformat())
        elif state.get("status") == "error":
            coverage["failedDates"].append(current.isoformat())
        elif state.get("status") == "done":
            coverage["emptyDates"].append(current.isoformat())
        else:
            coverage["pendingDates"].append(current.isoformat())
    coverage["incompleteDates"] = sorted(
        set(coverage["pendingDates"]) | set(coverage["failedDates"])
    )
    coverage["complete"] = not coverage["incompleteDates"]
    return coverage


# --------------------------------------------------------------------------- #
# 3. 素材日消耗拆分
# --------------------------------------------------------------------------- #
def _fetch_topic_rows(
    adv: str, token: str, stat_date: date, topic: str, plan_type: str = "product"
) -> tuple[list[dict], str]:
    rows: list[dict] = []
    error = ""
    page_retry = 0
    for page in range(1, MAX_PAGES + 1):
        body, err = _get(
            REPORT_PATH,
            {
                "advertiser_id": adv,
                "data_topic": topic,
                "data_period": settings.report_data_period,
                "dimensions": json.dumps(
                    ["stat_time_day", "material_id", "roi2_material_video_name"] + MATERIAL_EXTRA_DIMS
                ),
                "metrics": json.dumps(
                    MATERIAL_METRICS
                    + MATERIAL_PLAY_METRICS
                    + MATERIAL_CLICK_METRICS.get(plan_type, MATERIAL_CLICK_METRICS["product"])
                ),
                "filters": json.dumps(
                    [{"field": "roi2_material_type_v3", "operator": 7, "values": ["3"]}]
                ),
                "order_by": json.dumps(
                    [{"type": 2, "field": "stat_cost_for_overall_roi2"}]
                ),
                "start_time": f"{stat_date.isoformat()} 00:00:00",
                "end_time": f"{stat_date.isoformat()} 23:59:59",
                "page": page,
                "page_size": 200,
            },
            token,
        )
        if body is None:
            error = err or "素材日报拉取失败"
            break
        if body.get("code") != 0:
            # 千川偶发 400153（同参数重试即过）。不当作「本页无数据」：否则会少行，
            # 且整日重建时把没拉到的素材删掉。重试一次仍失败则标记 partial，只 upsert 不删。
            msg = body.get("message") or f"code={body.get('code')}"
            if page_retry == 0:
                page_retry += 1
                time.sleep(2)
                continue
            error = f"第{page}页 {msg}"
            break
        data = body.get("data") or {}
        page_retry = 0
        batch = data.get("rows") or []
        rows.extend(item for item in batch if isinstance(item, dict))
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if not batch or page >= total_page:
            break
    return rows, error


# 播放/点击类字段的聚合方式：次数累加；比率按「播放次数」加权；点击率按 点击/展示 重算
_PLAY_RATE_KEYS = (
    ("play_2s_rate", "video_play_duration_2s_rate_for_roi2"),
    ("play_3s_rate", "video_play_duration_3s_rate_for_roi2"),
    ("play_5s_rate", "video_play_duration_5s_rate_for_roi2"),
    ("play_10s_rate", "video_play_duration_10s_rate_for_roi2"),
    ("play_finish_rate", "video_play_finish_rate_for_roi2_v2"),
    ("avg_watch_sec", "video_avg_watch_duration_for_roi2"),
)
_PLAY_COUNT_KEYS = (
    ("like_cnt", "video_like_count_for_roi2"),
    ("comment_cnt", "video_comment_count_for_roi2_v2"),
    ("follow_cnt", "video_follow_count_for_roi2"),
)


def _metric_num(metrics: dict, field: str) -> float:
    """取指标原始数值：优先 Value（已是数字），退回 ValueStr 并剥掉千分位与 % 号。

    不能用 _gv+_num：_gv 偏好 ValueStr（"29.38%"），_num 不剥 % 会把比率算成 0。
    """
    raw = metrics.get(field)
    value = raw
    if isinstance(raw, dict):
        value = raw.get("Value")
        if value is None:
            value = raw.get("ValueStr")
    try:
        return float(str(value).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return 0.0


def _empty_play_bucket() -> dict:
    return {
        "show_cnt": 0.0,
        "click_cnt": 0.0,
        "play_cnt": 0.0,
        "like_cnt": 0.0,
        "comment_cnt": 0.0,
        "follow_cnt": 0.0,
        # 比率 × 播放次数 的累加，最后除以播放次数得加权均值
        "play_2s_rate": 0.0,
        "play_3s_rate": 0.0,
        "play_5s_rate": 0.0,
        "play_10s_rate": 0.0,
        "play_finish_rate": 0.0,
        "avg_watch_sec": 0.0,
        "material_advice": "",
        "material_video_type": "",
        "material_create_time": "",
    }


def _accumulate_play(bucket: dict, metrics: dict, plan_type: str) -> None:
    show_f, click_f, _ = MATERIAL_CLICK_FIELDS.get(plan_type, MATERIAL_CLICK_FIELDS["product"])
    bucket["show_cnt"] += _metric_num(metrics, show_f)
    bucket["click_cnt"] += _metric_num(metrics, click_f)
    play_cnt = _metric_num(metrics, "video_play_count_for_roi2_v2")
    bucket["play_cnt"] += play_cnt
    for key, field in _PLAY_COUNT_KEYS:
        bucket[key] += _metric_num(metrics, field)
    for key, field in _PLAY_RATE_KEYS:
        bucket[key] += _metric_num(metrics, field) * play_cnt


def _finalize_play(bucket: dict) -> None:
    """把加权累加收成最终值；没有播放数据的保持 None（展示「—」，不冒充 0）。"""
    play_cnt = bucket.get("play_cnt") or 0.0
    for key, _ in _PLAY_RATE_KEYS:
        raw = bucket.get(key)
        if raw is None or play_cnt <= 0:
            bucket[key] = None
        else:
            bucket[key] = round(raw / play_cnt, 2)
    for key in ("show_cnt", "click_cnt", "play_cnt", "like_cnt", "comment_cnt", "follow_cnt"):
        if bucket.get(key) is None:
            bucket[key] = None
    show = bucket.get("show_cnt") or 0.0
    click = bucket.get("click_cnt") or 0.0
    bucket["ctr"] = round(click / show * 100, 2) if show > 0 else None


def _accumulate_daily(rows: list[dict], stat_date: date, plan_type: str = "product") -> dict[str, dict]:
    """按 material_id 聚合；接口只返回有消耗素材，零消耗素材不会出现在这里。"""
    buckets: dict[str, dict] = {}
    for item in rows:
        dims = item.get("dimensions") or {}
        metrics = item.get("metrics") or {}
        material_id = str(_gv(dims.get("material_id")) or "")
        if material_id in ("", "-", "None"):
            continue
        day_text = str(_gv(dims.get("stat_time_day")) or "")
        if day_text and day_text != stat_date.isoformat():
            # 单日请求理论不会跨天；跨天数据不混入本日快照
            continue
        bucket = buckets.setdefault(
            material_id,
            {
                "material_id": material_id,
                "material_name": "",
                "cost": 0.0,
                "gmv": 0.0,
                "order_count": 0.0,
                "settle_amount": 0.0,
                "settle_order_count": 0.0,
                "refund_amount": 0.0,
                "refund_order_count": 0.0,
                **_empty_play_bucket(),
            },
        )
        name = str(_gv(dims.get("roi2_material_video_name")) or "").strip()
        if name and not bucket["material_name"]:
            bucket["material_name"] = name[:255]
        advice_raw = str(_gv(dims.get("roi2_material_advice")) or "").strip()
        if advice_raw and advice_raw not in ("null", "-") and not bucket["material_advice"]:
            codes = re.findall(r"\d+", advice_raw)
            bucket["material_advice"] = "、".join(MATERIAL_ADVICE_LABELS.get(c, c) for c in codes)[:32]
        vtype_raw = str(_gv(dims.get("roi2_material_video_type")) or "").strip()
        if vtype_raw and not bucket["material_video_type"]:
            bucket["material_video_type"] = MATERIAL_VIDEO_TYPE_LABELS.get(vtype_raw, vtype_raw)[:16]
        created = str(_gv(dims.get("material_create_time_v2")) or "").strip()
        if created and created not in ("null", "-") and not bucket["material_create_time"]:
            bucket["material_create_time"] = created[:19]
        row_cost = _num(
            _first_value(
                metrics, "stat_cost_for_overall_roi2", "stat_cost_for_roi2"
            )
        )
        bucket["cost"] += row_cost
        bucket["gmv"] += _num(_gv(metrics.get("total_pay_order_gmv_include_coupon_for_roi2")))
        bucket["order_count"] += _num(_gv(metrics.get("total_pay_order_count_for_roi2")))
        bucket["settle_amount"] += _num(
            _gv(metrics.get("total_order_settle_amount_for_roi2_1h"))
        )
        bucket["settle_order_count"] += _num(
            _gv(metrics.get("total_order_settle_count_for_roi2_1h"))
        )
        bucket["refund_amount"] += _num(
            _gv(metrics.get("total_refund_order_gmv_for_roi2_1h_all"))
        )
        bucket["refund_order_count"] += _num(
            _gv(metrics.get("total_refund_order_count_for_roi2_1h"))
        )
        _accumulate_play(bucket, metrics, plan_type)
    for bucket in buckets.values():
        _finalize_play(bucket)
    return buckets


def _material_bindings(db, adv: str) -> tuple[dict[str, set[str]], set[str]]:
    """返回 (已绑定商品的素材, 明确无挂车的素材)。

    「明确无挂车」只认商品计划（plan_type=product）里 product_ids 为空的素材；
    直播计划里的素材本来就不挂车，不能据此把同 ID 的商品素材误判成无挂车。
    """
    rows = db.scalars(
        select(BridgePlanMaterial).where(BridgePlanMaterial.advertiser_id == adv)
    ).all()
    bindings: dict[str, set[str]] = {}
    no_cart: set[str] = set()
    for row in rows:
        ids = {item for item in (row.product_ids or "").split(",") if item}
        if ids:
            bindings.setdefault(row.material_id, set()).update(ids)
        elif row.plan_type == "product":
            no_cart.add(row.material_id)
    return bindings, no_cart


def sync_material_daily(
    db,
    stat_date: date,
    advertiser_ids: list[str] | None = None,
    should_stop=None,
) -> dict:
    """按日拉取素材消耗并拆成推直播 / 推商品（推商品=直接成交）。"""
    accounts = _accounts(db, advertiser_ids)
    token = mbs._access_token(db)
    if not token:
        return {"status": "error", "message": "缺少千川 access_token", "accounts": [], "summary": {}}

    results = []
    totals = {
        "accounts": 0,
        "materials": 0,
        "liveMaterials": 0,
        "productMaterials": 0,
        "directMaterials": 0,
        "liveCost": 0.0,
        "productCost": 0.0,
        "directGmv": 0.0,
    }
    for account in accounts:
        if should_stop and should_stop():
            logger.info("检测到手动刷新等待，素材同步在账户边界提前结束")
            break
        adv = account.advertiser_id
        errors: list[str] = []
        bindings, no_cart = _material_bindings(db, adv)
        daily: dict[tuple[str, str], dict] = {}
        topic_materials = {"live": 0, "product": 0}

        for plan_type, topic in MATERIAL_TOPICS.items():
            rows, error = _fetch_topic_rows(adv, token, stat_date, topic, plan_type)
            if error:
                errors.append(f"{plan_type}: {error}")
            buckets = _accumulate_daily(rows, stat_date, plan_type)
            topic_materials[plan_type] = len(buckets)
            for material_id, bucket in buckets.items():
                # 推商品 topic 本身即「商品计划在投」的证据；只有商品计划里
                # 明确记录「无挂车」（product_ids 为空）才改判推直播。
                target_type = plan_type
                if plan_type == "product" and material_id in no_cart:
                    target_type = "live"
                bound = material_id in bindings or (
                    plan_type == "product" and material_id not in no_cart
                )
                key = (material_id, target_type)
                row = daily.setdefault(
                    key,
                    {
                        "material_id": material_id,
                        "material_name": bucket["material_name"],
                        "plan_type": target_type,
                        "is_direct_deal": target_type == "product",
                        "has_product": bound,
                        "cost": 0.0,
                        "gmv": 0.0,
                        "order_count": 0.0,
                        "settle_amount": 0.0,
                        "settle_order_count": 0.0,
                        "refund_amount": 0.0,
                        "refund_order_count": 0.0,
                        "source_topic": topic,
                        # 播放/点击：先保留首行的加权累加原始值，合并后再 finalize
                        "_play": None,
                        "material_advice": "",
                        "material_video_type": "",
                        "material_create_time": "",
                    },
                )
                if bucket["material_name"] and not row["material_name"]:
                    row["material_name"] = bucket["material_name"]
                for attr in ("material_advice", "material_video_type", "material_create_time"):
                    if bucket[attr] and not row[attr]:
                        row[attr] = bucket[attr]
                for field in (
                    "cost", "gmv", "order_count", "settle_amount",
                    "settle_order_count", "refund_amount", "refund_order_count",
                ):
                    row[field] += bucket[field]
                # 播放/点击合并：同一素材可能同时出现在两个 topic（推商品被改判推直播），
                # 次数直接相加；比率按各自播放次数还原成加权累加再相加。
                play = row["_play"]
                if play is None:
                    play = row["_play"] = _empty_play_bucket()
                for cnt_key in ("show_cnt", "click_cnt", "play_cnt", "like_cnt", "comment_cnt", "follow_cnt"):
                    v = bucket.get(cnt_key)
                    if v is not None:
                        play[cnt_key] += v
                b_play = bucket.get("play_cnt") or 0.0
                for rate_key, _ in _PLAY_RATE_KEYS:
                    v = bucket.get(rate_key)
                    if v is not None:
                        play[rate_key] += v * b_play

        for row in daily.values():
            if row["_play"] is not None:
                _finalize_play(row["_play"])

        now = utcnow()

        def _apply(daily_map=daily, account_id=adv, day=stat_date, ts=now, clean=not errors):
            # 两个 topic 都成功时，本日快照可整日重建：先删旧行，避免口径升级后
            # 同一素材残留「推直播 / 推商品」两份旧分类。partial 时只 upsert 不删。
            if clean:
                db.execute(
                    delete(FactMaterialDaily).where(
                        FactMaterialDaily.advertiser_id == account_id,
                        FactMaterialDaily.stat_date == day,
                    )
                )
            for (material_id, plan_type), bucket in daily_map.items():
                row = db.scalars(
                    select(FactMaterialDaily).where(
                        FactMaterialDaily.advertiser_id == account_id,
                        FactMaterialDaily.stat_date == day,
                        FactMaterialDaily.material_id == material_id,
                        FactMaterialDaily.plan_type == plan_type,
                    )
                ).first()
                if row is None:
                    row = FactMaterialDaily(
                        advertiser_id=account_id,
                        stat_date=day,
                        material_id=material_id,
                        plan_type=plan_type,
                        created_at=ts,
                    )
                    db.add(row)
                row.material_name = bucket["material_name"][:255]
                row.is_direct_deal = bucket["is_direct_deal"]
                row.has_product = bucket["has_product"]
                row.cost = round(bucket["cost"], 2)
                row.gmv = round(bucket["gmv"], 2)
                row.order_count = bucket["order_count"]
                row.settle_amount = round(bucket["settle_amount"], 2)
                row.settle_order_count = bucket["settle_order_count"]
                row.refund_amount = round(bucket["refund_amount"], 2)
                row.refund_order_count = bucket["refund_order_count"]
                row.roi = (
                    round(bucket["settle_amount"] / bucket["cost"], 4)
                    if bucket["cost"] > 0 else 0.0
                )
                row.pay_roi = (
                    round(bucket["gmv"] / bucket["cost"], 4) if bucket["cost"] > 0 else 0.0
                )
                row.source_topic = bucket["source_topic"]
                play = bucket.get("_play")
                if play is not None:
                    row.show_cnt = play["show_cnt"]
                    row.click_cnt = play["click_cnt"]
                    row.ctr = play["ctr"]
                    row.play_cnt = play["play_cnt"]
                    row.play_2s_rate = play["play_2s_rate"]
                    row.play_3s_rate = play["play_3s_rate"]
                    row.play_5s_rate = play["play_5s_rate"]
                    row.play_10s_rate = play["play_10s_rate"]
                    row.avg_watch_sec = play["avg_watch_sec"]
                    row.play_finish_rate = play["play_finish_rate"]
                    row.like_cnt = play["like_cnt"]
                    row.comment_cnt = play["comment_cnt"]
                    row.follow_cnt = play["follow_cnt"]
                    row.material_advice = bucket["material_advice"]
                    row.material_video_type = bucket["material_video_type"]
                    ct = bucket["material_create_time"]
                    try:
                        row.material_create_time = (
                            datetime.strptime(ct, "%Y-%m-%d %H:%M:%S") if ct else None
                        )
                    except ValueError:
                        row.material_create_time = None

        ok = run_write(db, _apply, label=f"素材日报落库 {adv} {stat_date}")
        row_count = len(daily) if ok else 0
        live_rows = [b for (mid, pt), b in daily.items() if pt == "live"]
        product_rows = [b for (mid, pt), b in daily.items() if pt == "product"]
        direct_rows = [b for b in product_rows if b["is_direct_deal"]]
        live_cost = round(sum(b["cost"] for b in live_rows), 2)
        product_cost = round(sum(b["cost"] for b in product_rows), 2)
        direct_gmv = round(sum(b["gmv"] for b in direct_rows), 2)

        totals["accounts"] += 1
        totals["materials"] += len({mid for mid, _ in daily})
        totals["liveMaterials"] += len(live_rows)
        totals["productMaterials"] += len(product_rows)
        totals["directMaterials"] += len(direct_rows)
        totals["liveCost"] += live_cost
        totals["productCost"] += product_cost
        totals["directGmv"] += direct_gmv

        status = "ok" if not errors else "partial"
        _log_run(db, "material", stat_date, adv, status, row_count, "；".join(errors[:3]))
        results.append(
            {
                "advertiserId": adv,
                "name": account.name,
                "statDate": stat_date.isoformat(),
                "topicMaterials": topic_materials,
                "materials": len({mid for mid, _ in daily}),
                "rows": row_count,
                "live": {"materials": len(live_rows), "cost": live_cost},
                "product": {
                    "materials": len(product_rows),
                    "directMaterials": len(direct_rows),
                    "cost": product_cost,
                    "directGmv": direct_gmv,
                },
                "status": status,
                "errors": errors[:5],
            }
        )
        logger.info(
            "素材日报 %s %s：推直播 %s 条 / 推商品 %s 条（直接成交 %s 条），落库 %s 行",
            adv, stat_date, len(live_rows), len(product_rows), len(direct_rows), row_count,
        )
    return {"status": "ok", "statDate": stat_date.isoformat(), "accounts": results, "summary": totals}


# --------------------------------------------------------------------------- #
# 编排 / 定时
# --------------------------------------------------------------------------- #
def sync_range(
    db,
    start_date: date,
    end_date: date,
    advertiser_ids: list[str] | None = None,
    include_products: bool = True,
    include_relations: bool = True,
    include_material: bool = True,
) -> dict:
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    span = (end_date - start_date).days + 1
    if span > MAX_DAYS_SPAN:
        start_date = end_date - timedelta(days=MAX_DAYS_SPAN - 1)
        span = MAX_DAYS_SPAN

    summary: dict = {
        "startDate": start_date.isoformat(),
        "endDate": end_date.isoformat(),
        "days": span,
        "products": None,
        "relations": None,
        "material": [],
    }
    if include_products:
        summary["products"] = sync_products(db, advertiser_ids)
    if include_relations:
        summary["relations"] = sync_plan_relations(db, advertiser_ids, day=end_date)
    if include_material:
        day = start_date
        while day <= end_date:
            summary["material"].append(_sync_many_locked(db, "material", day, advertiser_ids))
            day += timedelta(days=1)
    return summary


def _plan_product_run_ready(db, day: date, account: Advertiser) -> bool:
    """历史日计划商品快照是否已完整同步。

    旧逻辑只要存在一条 status=ok 就跳过，会出现两类永久缺数：
    1) 当天还没跑完就写入并标记成功；
    2) 只同步了自选商品计划，漏掉 uni_promotion/list 不返回的全店托管计划。
    这里同时校验「同步完成时间」与「库内计划是否覆盖报表计划」。
    """
    adv = str(account.advertiser_id)
    cache_key = (adv, day)
    cached = _PLAN_COVERAGE_CACHE.get(cache_key)
    if cached and cached[1] and time.time() - cached[0] < _PLAN_COVERAGE_TTL_SECONDS:
        return True

    run = db.scalars(
        select(SyncRun)
        .where(
            SyncRun.source == RUN_SOURCES["plan_product"],
            SyncRun.stat_date == day,
            SyncRun.advertiser_id == adv,
            SyncRun.status == "ok",
        )
        .order_by(SyncRun.finished_at.desc())
    ).first()
    if run is None or run.finished_at is None:
        return False
    # utcnow 存的是 UTC；北京时间次日 10:00 = UTC 次日 02:00
    settle_at = datetime.combine(day + timedelta(days=1), datetime.min.time()) + timedelta(
        hours=PLAN_PRODUCT_SETTLE_HOURS - 8
    )
    if run.finished_at < settle_at:
        return False

    token = mbs._access_token(db)
    if not token:
        return True
    errors: list[str] = []
    report_ids = {
        str(plan_id)
        for plan_id in _report_product_plan_ids(adv, token, day, errors)
        if plan_id
    }
    if errors:
        return False
    if not report_ids:
        return True
    db_ids = {
        str(plan_id)
        for plan_id in db.scalars(
            select(FactPlanProductDaily.plan_id)
            .where(
                FactPlanProductDaily.advertiser_id == adv,
                FactPlanProductDaily.stat_date == day,
            )
            .distinct()
        ).all()
    }
    ready = report_ids.issubset(db_ids)
    if ready:
        _PLAN_COVERAGE_CACHE[cache_key] = (time.time(), True)
    return ready


def _beijing_now() -> datetime:
    return utcnow() + timedelta(hours=8)


def _in_old_tier_window() -> bool:
    """11~50 天档只在北京时间 03:00~06:00 回源，白天不叠加。"""
    return OLD_TIER_NIGHT_START_HOUR <= _beijing_now().hour < OLD_TIER_NIGHT_END_HOUR


def _gate_pause_reason() -> str:
    """只有全局熔断才暂停整轮；单个接口的 40100 由接口级冷却吸收。"""
    if limiter.circuit_open():
        return "circuit_open"
    return ""


def _result_rate_limited(result: dict) -> bool:
    """Sync 结果里出现 40100/429/限流/熔断即视为撞线。"""
    blob = json.dumps(result or {}, ensure_ascii=False, default=str)
    return any(marker in blob for marker in RATE_LIMIT_MARKERS)


def _account_day_due(db, scope: str, day: date, account: Advertiser, offset: int) -> bool:
    """单账户单日的回源判断：今天必刷，其余按「缺失 / 档位到期 / 未冻结 / 非零投放」。"""
    adv = str(account.advertiser_id)
    if offset == 0:
        return True
    if offset > BACKFILL_WINDOW_DAYS:
        return False
    if scope == "plan_product":
        due = not _plan_product_run_ready(db, day, account)
    else:
        due = _scope_pending(db, scope, day, [account])
    if not due:
        due = _recent_refresh_needed(db, scope, day, [adv])
    if not due:
        return False
    if scope == "plan_product" and _is_frozen_day(db, day, [adv]):
        return False
    confirmed = _no_data_days(db, [adv], day, day, scope).get(day, set())
    return adv not in confirmed


def _sync_locked(
    db,
    scope: str,
    day: date,
    advertiser_id: str,
    should_stop=None,
    cancel_check=None,
):
    """单账户单日单域回源：同账户串行 + 同键单写者；None 表示让位/取消。"""
    adv = str(advertiser_id)
    lock = _account_lock(adv)
    if not _acquire_lock(lock, should_stop=should_stop, cancel_check=cancel_check):
        return None
    try:
        with _task_lock(scope, adv, day):
            if scope == "plan_product":
                return sync_plan_product_daily(
                    db, day, [adv], should_stop=should_stop or cancel_check
                )
            return sync_material_daily(
                db, day, [adv], should_stop=should_stop or cancel_check
            )
    finally:
        lock.release()


def _sync_many_locked(
    db,
    scope: str,
    day: date,
    advertiser_ids: list[str],
    should_stop=None,
    cancel_check=None,
) -> dict:
    """多账户逐个调用 _sync_locked，合并成原接口的返回结构。"""
    accounts_out: list[dict] = []
    total_rows = 0
    errors: list[str] = []
    for advertiser_id in advertiser_ids:
        item = _sync_locked(
            db,
            scope,
            day,
            advertiser_id,
            should_stop=should_stop,
            cancel_check=cancel_check,
        )
        if item is None:
            break
        accounts_out.extend(item.get("accounts") or [])
        total_rows += int((item.get("summary") or {}).get("rows") or 0)
        if item.get("status") not in (None, "ok"):
            errors.append(str(item.get("message") or item.get("status") or "失败"))
        for account_item in item.get("accounts") or []:
            if account_item.get("status") not in (None, "ok"):
                errors.extend(
                    str(err)
                    for err in (
                        account_item.get("errors")
                        or [account_item.get("status") or "失败"]
                    )
                )
    return {
        "status": "ok" if not errors else "partial",
        "statDate": day.isoformat(),
        "accounts": accounts_out,
        "summary": {"accounts": len(accounts_out), "rows": total_rows},
        "message": "；".join(errors[:3]),
    }


def _serial_sync_day(db, account: Advertiser, day: date, offset: int, summary: dict) -> bool:
    """串行采集一个账户的一天；返回 True 表示全局熔断，需要暂停。"""
    adv = str(account.advertiser_id)
    if _account_day_due(db, "plan_product", day, account, offset):
        if _interface_pause_seconds("plan_product") > _INTERFACE_SKIP_SECONDS:
            logger.info("计划商品接口冷却中，跳过本轮：%s %s", adv, day)
        else:
            item = _sync_locked(
                db, "plan_product", day, adv, should_stop=_manual_refresh_waiting
            )
            if item is not None:
                summary["planProduct"].append(item)
                _PLAN_COVERAGE_CACHE.pop((adv, day), None)
                if _result_rate_limited(item) and limiter.circuit_open():
                    return True
    if _account_day_due(db, "material", day, account, offset):
        if _interface_pause_seconds("material") > _INTERFACE_SKIP_SECONDS:
            logger.info("素材报表接口冷却中，跳过本轮：%s %s", adv, day)
        else:
            item = _sync_locked(
                db, "material", day, adv, should_stop=_manual_refresh_waiting
            )
            if item is not None:
                summary["material"].append(item)
                if _result_rate_limited(item) and limiter.circuit_open():
                    return True
    return False


def _run_account_due(
    account_id: str, today: date, fresh_days: list[date], old_days: list[date], night: bool
) -> dict:
    """一个账户的定时补采循环；账户之间并行，账户内部保持串行。"""
    # 补采 worker 属于后台通道：QPS 与并发都受后台闸门约束，不与前台抢
    limiter.mark_background()
    result = {
        "planProduct": [],
        "material": [],
        "paused": False,
        "pausedAccount": account_id,
        "pausedReason": "",
    }
    with SessionLocal() as db:
        account = db.scalars(
            select(Advertiser).where(Advertiser.advertiser_id == account_id)
        ).first()
        if account is None:
            return result
        for day in fresh_days:
            reason = _gate_pause_reason()
            if reason:
                result.update(paused=True, pausedReason=reason)
                return result
            if _manual_refresh_waiting():
                logger.info("检测到手动刷新等待，定时同步在账户边界提前结束")
                return result
            if _serial_sync_day(db, account, day, (today - day).days, result):
                result.update(paused=True, pausedReason="rate_limited")
                return result
        if not night:
            return result
        for day in old_days:
            if not _in_old_tier_window():
                # 窗口结束立即停手，剩余日期顺延到下一晚，不在白天叠加
                return result
            reason = _gate_pause_reason()
            if reason:
                result.update(paused=True, pausedReason=reason)
                return result
            if _manual_refresh_waiting():
                logger.info("检测到手动刷新等待，定时同步在账户边界提前结束")
                return result
            if _serial_sync_day(db, account, day, (today - day).days, result):
                result.update(paused=True, pausedReason="rate_limited_night")
                return result
    return result


def _run_due() -> dict:
    """定时入口：账户之间并行补采，单账户内部串行。

    并发数由 `product_catalog_parallel_workers` 控制（默认 4）；
    同账户同接口不跨日期/跨计划并发，计划内分页仍保留 4 并发。
    0~1 天每轮必刷；2~10 天按 `product_catalog_rolling_seconds`（默认 2 小时）轮转，
    一轮只补 1 天（滚动窗口，降低单轮 data/get 突发）。
    11~50 天档只在 03:00~06:00 执行，窗口没跑完顺延到下一晚。
    """
    today = _beijing_today()
    summary = {
        "products": None,
        "relations": None,
        "planProduct": [],
        "material": [],
        "paused": False,
        "pausedAccount": "",
        "pausedReason": "",
        "nightWindow": _in_old_tier_window(),
    }
    with SessionLocal() as db:
        accounts = _accounts(db, None)
        if _scope_pending(db, "product", today, accounts):
            summary["products"] = sync_products(db)
        if _scope_pending(db, "relation", today, accounts):
            summary["relations"] = sync_plan_relations(db, day=today)
        account_ids = [str(item.advertiser_id) for item in accounts]

    if not account_ids:
        return summary

    # 滚动窗口（P1）：今天/昨天每轮必刷；3~11 天按 2 小时轮转，一轮只补 1 天。
    # 原来每轮把 11 天全部重拉，5 账户 × 11 天 × 多页 = 上百条 data/get 集中爆发，
    # 直接顶满全局 20 QPS 把前台大屏挤成 40100；滚动后单轮降到 3 天口径，
    # 每天仍会被覆盖多次（数据仍是小时级新鲜），后台突发下降约 70%。
    rolling_pool = [today - timedelta(days=offset) for offset in range(2, 11)]
    rolling_seconds = max(1800, int(getattr(settings, "product_catalog_rolling_seconds", 7200) or 7200))
    rolling_day = rolling_pool[int(time.time() // rolling_seconds) % len(rolling_pool)]
    fresh_days = [today, today - timedelta(days=1), rolling_day]
    old_days = [
        today - timedelta(days=offset)
        for offset in range(11, BACKFILL_WINDOW_DAYS + 1)
    ]
    workers = max(1, min(_TASK_WORKERS, len(account_ids)))
    results: list[dict] = []
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="catalog-due"
    ) as pool:
        futures = [
            pool.submit(
                _run_account_due,
                account_id,
                today,
                fresh_days,
                old_days,
                summary["nightWindow"],
            )
            for account_id in account_ids
        ]
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception:
                logger.exception("定时同步账户任务失败")
    for item in results:
        summary["planProduct"].extend(item.get("planProduct") or [])
        summary["material"].extend(item.get("material") or [])
        if item.get("paused") and not summary["paused"]:
            summary["paused"] = True
            summary["pausedAccount"] = item.get("pausedAccount") or ""
            summary["pausedReason"] = item.get("pausedReason") or ""
    return summary


def _has_sync_failure(result: dict) -> bool:
    # 撞线暂停也按失败处理：等待 RETRY_AFTER_FAILURE_SECONDS 再继续，
    # 让闸门冷却/熔断先结束，不立即重试。
    if result.get("paused") or result.get("rateLimited"):
        return True
    for key in ("planProduct", "material"):
        for item in result.get(key) or []:
            if (item or {}).get("status") != "ok":
                return True
            for account in (item or {}).get("accounts") or []:
                if (account or {}).get("status") != "ok":
                    return True
    for key in ("products", "relations"):
        item = result.get(key)
        if item and item.get("status") not in (None, "ok"):
            return True
    return False


def _loop() -> None:
    # 主循环里的商品/关系同步也在本线程执行，必须同样标记后台通道，
    # 否则它们会以前台身份和页面抢配额（实测空载 62 秒仍有 88 条前台调用）。
    limiter.mark_background()
    interval = max(300, int(settings.product_catalog_interval_seconds))
    while True:
        result: dict = {}
        failed = False
        if limiter.circuit_open():
            # 熔断期不再主动回源，等窗口结束后再跑，避免继续撞线
            logger.warning("千川限流熔断中，跳过本轮商品/素材同步")
            time.sleep(60)
            continue
        try:
            result = _run_due()
            done = sum(
                1
                for key in ("products", "relations")
                if result.get(key) and result[key].get("status") == "ok"
            ) + len(result.get("material") or [])
            if done:
                logger.info("商品/素材归属定时同步完成：%s", done)
            if result.get("paused"):
                logger.warning(
                    "账户串行补采暂停：account=%s reason=%s；冷却后从断点继续",
                    result.get("pausedAccount"),
                    result.get("pausedReason"),
                )
        except Exception:  # 定时线程不能因单轮失败退出
            failed = True
            logger.exception("商品/素材归属定时同步失败")
        if failed or _has_sync_failure(result):
            # 失败/限流后固定 10 分钟冷却再重试，避免边限流边重刷放大 40100
            time.sleep(RETRY_AFTER_FAILURE_SECONDS)
        else:
            time.sleep(interval)


def start() -> dict:
    global _started
    if not getattr(settings, "product_catalog_enabled", True):
        return {"started": False, "reason": "PRODUCT_CATALOG_ENABLED=false"}
    with _start_lock:
        if _started:
            return {"started": False, "reason": "already running"}
        threading.Thread(target=_loop, name="product-catalog", daemon=True).start()
        _started = True
    return {"started": True}


# --------------------------------------------------------------------------- #
# 手动刷新：用户点「刷新」时真正回源拉数，并返回逐账户结果供前端展示
# --------------------------------------------------------------------------- #
# 手动刷新严格回源用户选中的区间，不做截断；超过 7 天只提示，不擅自缩短。
MANUAL_REFRESH_WARN_DAYS = 7
REFRESH_DOMAINS = ("product", "material", "plan", "account")
_REFRESH_TASK_LOCK = threading.Lock()
_REFRESH_TASKS: dict[str, dict] = {}
_REFRESH_TASK_TTL_SECONDS = 6 * 3600
_REFRESH_SCOPE_LABELS = {
    "product": "商品库",
    "material": "素材库",
    "account_plan": "账户 / 计划指标",
}


def _normalize_domains(domains: list[str] | None) -> list[str]:
    wanted = [str(item) for item in (domains or []) if str(item) in REFRESH_DOMAINS]
    if not wanted:
        wanted = ["product", "material"]
    return list(dict.fromkeys(wanted))


# 手动刷新优先级：有用户在等时，定时任务在账户/计划边界尽快让出同步锁，
# 避免用户点一次刷新被后台整批同步堵上几分钟。
def _manual_refresh_waiting() -> bool:
    return refresh_priority.waiting()


def _manual_refresh_enter() -> None:
    refresh_priority.enter()


def _manual_refresh_exit() -> None:
    refresh_priority.exit()


def _refresh_status_rank(value: str) -> int:
    return {"ok": 0, "partial": 1, "error": 2}.get(str(value or ""), 2)


def _refresh_aggregate_accounts(details: list[dict]) -> list[dict]:
    """把逐日 × 逐范围的明细合并成账户级结果：账户成功 / 部分成功 / 失败。"""
    merged: dict[str, dict] = {}
    for item in details:
        adv = str(item.get("advertiserId") or "")
        if not adv:
            continue
        bucket = merged.setdefault(
            adv,
            {
                "advertiserId": adv,
                "name": item.get("name") or "",
                "status": "ok",
                "rows": 0,
                "errors": [],
            },
        )
        bucket["rows"] += int(item.get("rows") or 0)
        if _refresh_status_rank(item.get("status")) > _refresh_status_rank(bucket["status"]):
            bucket["status"] = item.get("status") or "error"
        for err in item.get("errors") or []:
            text = str(err or "").strip()
            if text and text not in bucket["errors"]:
                bucket["errors"].append(text[:200])
    return sorted(merged.values(), key=lambda row: row["advertiserId"])


def _refresh_public(state: dict) -> dict:
    payload = copy.deepcopy(state)
    for key in list(payload):
        if key.startswith("_"):
            payload.pop(key, None)
    return payload


def _refresh_mutate(task_id: str, **changes) -> None:
    with _REFRESH_TASK_LOCK:
        state = _REFRESH_TASKS.get(task_id)
        if state is None:
            return
        state.update(changes)
        details = state.get("details") or []
        state["accounts"] = _refresh_aggregate_accounts(details)
        state["summary"] = {
            "rows": sum(int(item.get("rows") or 0) for item in details),
            "successAccounts": sum(
                1 for item in state["accounts"] if item.get("status") == "ok"
            ),
            "partialAccounts": sum(
                1 for item in state["accounts"] if item.get("status") == "partial"
            ),
            "failedAccounts": sum(
                1 for item in state["accounts"] if item.get("status") == "error"
            ),
            "totalAccounts": len(state["accounts"]),
        }


def _refresh_cancel_requested(task_id: str) -> bool:
    with _REFRESH_TASK_LOCK:
        state = _REFRESH_TASKS.get(task_id)
        return bool(state and state.get("_cancelRequested"))


def _refresh_elapsed(task_id: str) -> float | None:
    with _REFRESH_TASK_LOCK:
        state = _REFRESH_TASKS.get(task_id)
        started = float((state or {}).get("_startedTs") or 0)
    return round(time.time() - started, 1) if started else None


def _refresh_collect(
    details: list[dict], scope: str, day: date, result: dict
) -> None:
    accounts = result.get("accounts") or []
    if not accounts:
        details.append(
            {
                "scope": scope,
                "scopeLabel": _REFRESH_SCOPE_LABELS.get(scope, scope),
                "statDate": day.isoformat(),
                "advertiserId": "",
                "name": "全部账户",
                "status": result.get("status") or "error",
                "rows": int((result.get("summary") or {}).get("rows") or 0),
                "errors": [str(result.get("message") or "同步失败")[:200]],
            }
        )
        return
    for item in accounts:
        details.append(
            {
                "scope": scope,
                "scopeLabel": _REFRESH_SCOPE_LABELS.get(scope, scope),
                "statDate": day.isoformat(),
                "advertiserId": str(item.get("advertiserId") or ""),
                "name": item.get("name") or "",
                "status": item.get("status") or result.get("status") or "error",
                "rows": int(item.get("rows") or 0),
                "plans": item.get("plans"),
                "materials": item.get("materials"),
                "errors": list(item.get("errors") or [])[:3],
            }
        )


def _refresh_collect_metric(
    details: list[dict], day: date, result: dict, domains: list[str]
) -> None:
    """账户/计划指标刷新的结果归一：empty / zero_cost 不算失败。"""
    accounts = result.get("accounts") or []
    if not accounts:
        details.append(
            {
                "scope": "account_plan",
                "scopeLabel": _REFRESH_SCOPE_LABELS["account_plan"],
                "domains": domains,
                "statDate": day.isoformat(),
                "advertiserId": "",
                "name": "全部账户",
                "status": "error",
                "rows": int((result.get("summary") or {}).get("rows") or 0),
                "errors": [str(result.get("message") or "同步失败")[:200]],
            }
        )
        return
    for item in accounts:
        raw = item.get("status") or "error"
        raw = str(getattr(raw, "value", raw))
        status = "ok" if raw in ("ok", "empty", "zero_cost") else "error"
        details.append(
            {
                "scope": "account_plan",
                "scopeLabel": _REFRESH_SCOPE_LABELS["account_plan"],
                "domains": domains,
                "statDate": day.isoformat(),
                "advertiserId": str(item.get("advertiserId") or ""),
                "name": item.get("name") or "",
                "status": status,
                "rows": int(item.get("rows") or 0),
                "errors": [str(item.get("message") or "")[:200]]
                if status == "error" and item.get("message") else [],
            }
        )


def _refresh_last_sync_at(ids: list[str], dates: list[date]) -> str:
    if not ids or not dates:
        return ""
    try:
        with SessionLocal() as db:
            value = db.scalar(
                select(func.max(SyncRun.finished_at)).where(
                    SyncRun.status.in_(("ok", "empty", "zero_cost", "partial")),
                    SyncRun.stat_date.in_(dates),
                    SyncRun.advertiser_id.in_(ids),
                )
            )
    except Exception:
        logger.exception("读取手动刷新最后同步时间失败")
        return ""
    return value.isoformat() if value else ""


def _run_locked(lock, task_id: str, fn):
    """等待同步锁时每秒检查一次停止请求，避免用户已经点了停止还在干等。"""
    while not lock.acquire(timeout=1):
        if _refresh_cancel_requested(task_id):
            return None
    try:
        return fn()
    finally:
        lock.release()


def _publish_refresh_details(
    task_id: str, details: list[dict], details_lock: threading.Lock
) -> None:
    with details_lock:
        snapshot = list(details)
    _refresh_mutate(
        task_id,
        details=snapshot,
        doneDates=sorted(
            {item.get("statDate") for item in snapshot if item.get("statDate")}
        ),
    )


def _manual_account_worker(
    task_id: str,
    advertiser_id: str,
    dates: list[date],
    domains: list[str],
    details: list[dict],
    details_lock: threading.Lock,
) -> bool:
    """一个账户的 product/material 串行回源；账户之间并行。返回是否被取消。"""
    adv = str(advertiser_id)
    with SessionLocal() as db:
        for day in dates:
            if _refresh_cancel_requested(task_id):
                return True
            local: list[dict] = []
            for scope in ("product", "material"):
                if scope not in domains:
                    continue
                if _refresh_cancel_requested(task_id):
                    return True
                label = _REFRESH_SCOPE_LABELS.get(scope, scope)
                _refresh_mutate(
                    task_id,
                    status="running",
                    message="",
                    currentDate=day.isoformat(),
                    currentScope=scope,
                    currentScopeLabel=f"{label} · {adv}",
                )
                lock = _account_lock(adv)
                if not _acquire_lock(
                    lock, cancel_check=lambda: _refresh_cancel_requested(task_id)
                ):
                    return True
                try:
                    with _task_lock(scope, adv, day):
                        if scope == "product":
                            item = sync_plan_product_daily(db, day, [adv])
                        else:
                            item = sync_material_daily(db, day, [adv])
                except Exception as exc:
                    logger.exception("手动刷新失败：%s %s %s", adv, day, scope)
                    item = {
                        "status": "error",
                        "message": str(exc)[:200],
                        "accounts": [
                            {
                                "advertiserId": adv,
                                "name": "",
                                "status": "error",
                                "rows": 0,
                                "errors": [str(exc)[:200]],
                            }
                        ],
                        "summary": {"rows": 0},
                    }
                finally:
                    lock.release()
                if scope == "product":
                    _PLAN_COVERAGE_CACHE.pop((adv, day), None)
                _refresh_collect(local, scope, day, item)
            if local:
                with details_lock:
                    details.extend(local)
                _publish_refresh_details(task_id, details, details_lock)
    return False


def _run_manual_refresh(
    task_id: str, ids: list[str], dates: list[date], domains: list[str]
) -> None:
    details: list[dict] = []
    details_lock = threading.Lock()
    cancelled = False
    metric_domains = [item for item in ("account", "plan") if item in domains]
    run_domains = [item for item in ("product", "material") if item in domains]
    try:
        # 第一阶段：product/material 按账户并行；单账户内部保持串行。
        if run_domains and dates:
            workers = max(1, min(_TASK_WORKERS, len(ids)))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="catalog-refresh"
            ) as pool:
                futures = [
                    pool.submit(
                        _manual_account_worker,
                        task_id,
                        advertiser_id,
                        dates,
                        run_domains,
                        details,
                        details_lock,
                    )
                    for advertiser_id in ids
                ]
                for future in as_completed(futures):
                    try:
                        if future.result():
                            cancelled = True
                    except Exception:
                        logger.exception("手动刷新账户任务失败：%s", task_id)

        # 第二阶段：账户/计划指标仍按日期串行（与商品/素材写表不同，保持原行为）。
        if metric_domains and dates and not cancelled:
            from app.services.sync_service import sync_date

            with SessionLocal() as db:
                for day in dates:
                    if _refresh_cancel_requested(task_id):
                        cancelled = True
                        break
                    _refresh_mutate(
                        task_id,
                        status="running",
                        message="",
                        currentDate=day.isoformat(),
                        currentScope="account_plan",
                        currentScopeLabel=_REFRESH_SCOPE_LABELS["account_plan"],
                    )
                    try:
                        result = _run_locked(
                            _METRIC_SYNC_LOCK,
                            task_id,
                            lambda d=day: sync_date(db, d, ids),
                        )
                        if result is None:
                            cancelled = True
                            break
                        local: list[dict] = []
                        _refresh_collect_metric(local, day, result, metric_domains)
                        with details_lock:
                            details.extend(local)
                        _publish_refresh_details(task_id, details, details_lock)
                    except Exception as exc:
                        logger.exception("手动刷新失败：%s account_plan", day)
                        with details_lock:
                            details.append(
                                {
                                    "scope": "account_plan",
                                    "scopeLabel": _REFRESH_SCOPE_LABELS["account_plan"],
                                    "statDate": day.isoformat(),
                                    "advertiserId": "",
                                    "name": "全部账户",
                                    "status": "error",
                                    "rows": 0,
                                    "errors": [str(exc)[:200]],
                                }
                            )
                        _publish_refresh_details(task_id, details, details_lock)

        with details_lock:
            snapshot = list(details)
        ranks = [_refresh_status_rank(item.get("status")) for item in snapshot]
        baseline_diff = None
        try:
            from app.services import baseline_service

            if dates:
                with SessionLocal() as db:
                    baseline_diff = baseline_service.diff_for_range(
                        db, ids, min(dates), max(dates)
                    )
        except Exception:
            logger.exception("计算后台导出基准差额失败")
        if cancelled:
            final_status = "cancelled"
            message = (
                f"已停止：完成 {len({item.get('statDate') for item in snapshot})}/"
                f"{len(dates)} 天"
            )
        elif ranks and max(ranks) == 0:
            final_status, message = "done", ""
        elif ranks and min(ranks) == 2:
            final_status, message = "failed", "全部日期同步失败"
        else:
            final_status, message = "partial", "部分日期或账户同步失败"
        _refresh_mutate(
            task_id,
            status=final_status,
            message=message,
            details=snapshot,
            doneDates=sorted(
                {item.get("statDate") for item in snapshot if item.get("statDate")}
            ),
            baselineDiff=baseline_diff,
            currentDate="",
            currentScope="",
            currentScopeLabel="",
            finishedAt=utcnow().isoformat(),
            durationSeconds=_refresh_elapsed(task_id),
            lastSyncAt=_refresh_last_sync_at(ids, dates),
        )
    except Exception as exc:
        logger.exception("手动刷新任务失败：%s", task_id)
        with details_lock:
            snapshot = list(details)
        _refresh_mutate(
            task_id,
            status="failed",
            message=str(exc)[:200],
            details=snapshot,
            finishedAt=utcnow().isoformat(),
            durationSeconds=_refresh_elapsed(task_id),
        )
    finally:
        _manual_refresh_exit()


def start_catalog_refresh(
    advertiser_ids: list[str],
    begin: date,
    end: date,
    domains: list[str] | None = None,
) -> dict:
    """启动后台手动刷新，返回任务状态；同一账户 + 区间 + 数据域正在跑时直接复用。"""
    ids = [str(item) for item in (advertiser_ids or []) if item]
    if not ids:
        raise ValueError("没有可刷新的账户")
    domains = _normalize_domains(domains)
    today = _beijing_today()
    if end > today:
        end = today
    if begin > end:
        raise ValueError("开始日期不能晚于结束日期")

    dates: list[date] = []
    day = begin
    while day <= end:
        dates.append(day)
        day += timedelta(days=1)
    # 推商品报表接口单次最多 90 天跨度（含首尾最多 91 天），超过直接拒绝。
    if "product" in domains and (end - begin).days > PRODUCT_REPORT_MAX_DAYS:
        raise ValueError(
            f"推商品数据单次最多支持 {PRODUCT_REPORT_MAX_DAYS} 天跨度（含首尾最多 "
            f"{PRODUCT_REPORT_MAX_DAYS + 1} 天），当前跨度 {(end - begin).days} 天，"
            "请缩小日期范围后再刷新"
        )
    if "product" in domains:
        validate_product_report_lookback(begin)
    # 严格按用户选择回源，不截断；区间大只提示，由用户决定是否先缩小范围。
    notice = ""
    if len(dates) > MANUAL_REFRESH_WARN_DAYS:
        notice = (
            f"本次区间 {len(dates)} 天，回源耗时可能较长；"
            f"建议优先刷新近 {MANUAL_REFRESH_WARN_DAYS} 天，可随时点「停止刷新」。"
        )
    key = (
        f"{','.join(sorted(ids))}|{dates[0].isoformat()}|"
        f"{dates[-1].isoformat()}|{','.join(sorted(domains))}"
    )

    now_ts = time.time()
    with _REFRESH_TASK_LOCK:
        for old_id, state in list(_REFRESH_TASKS.items()):
            if now_ts - float(state.get("_startedTs") or now_ts) > _REFRESH_TASK_TTL_SECONDS:
                _REFRESH_TASKS.pop(old_id, None)
        for state in _REFRESH_TASKS.values():
            if state.get("_key") == key and state.get("status") in ("queued", "running"):
                return _refresh_public(state)

        task_id = uuid.uuid4().hex
        state = {
            "_key": key,
            "_startedTs": now_ts,
            "taskId": task_id,
            "status": "queued",
            "requestedRange": {
                "startDate": begin.isoformat(),
                "endDate": end.isoformat(),
            },
            "domains": domains,
            "dates": [item.isoformat() for item in dates],
            "skippedDates": [],
            "warnDays": MANUAL_REFRESH_WARN_DAYS,
            "notice": notice,
            "durationSeconds": None,
            "_cancelRequested": False,
            "doneDates": [],
            "currentDate": "",
            "currentScope": "",
            "currentScopeLabel": "",
            "details": [],
            "accounts": [],
            "summary": {
                "rows": 0,
                "successAccounts": 0,
                "partialAccounts": 0,
                "failedAccounts": 0,
                "totalAccounts": 0,
            },
            "startedAt": utcnow().isoformat(),
            "finishedAt": "",
            "lastSyncAt": "",
            "message": "",
        }
        _REFRESH_TASKS[task_id] = state
        snapshot = _refresh_public(state)

    _manual_refresh_enter()
    threading.Thread(
        target=_run_manual_refresh,
        args=(task_id, ids, dates, domains),
        name="catalog-manual-refresh",
        daemon=True,
    ).start()
    return snapshot


def get_catalog_refresh(task_id: str) -> dict | None:
    with _REFRESH_TASK_LOCK:
        state = _REFRESH_TASKS.get(task_id)
        return _refresh_public(state) if state else None


def cancel_catalog_refresh(task_id: str) -> dict | None:
    """请求停止；当前接口请求结束后在下一个日期/范围前退出，不中断正在处理的单次请求。"""
    with _REFRESH_TASK_LOCK:
        state = _REFRESH_TASKS.get(task_id)
        if state is None:
            return None
        if state.get("status") in ("queued", "running"):
            state["_cancelRequested"] = True
            state["message"] = "已请求停止，当前请求完成后停止"
        return _refresh_public(state)


__all__ = [
    "sync_products",
    "sync_plan_relations",
    "sync_plan_product_daily",
    "sync_material_daily",
    "sync_range",
    "start",
    "start_catalog_refresh",
    "get_catalog_refresh",
    "cancel_catalog_refresh",
]
