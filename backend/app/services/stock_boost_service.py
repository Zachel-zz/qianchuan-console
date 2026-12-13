"""存量素材筛选追投：本场开播后只判定一次，按「账户+计划+本场起点」幂等。

用户口径（2026-11-16 修正）：
- 数据窗口近 3 天 = 不含今天的 3 个完整自然日（如 11-16 时为 11-13 00:00:00 ~ 11-15 23:59:59），
  与经营分析「最近 3 天不含今天」保持一致，不用滚动 72 小时；
- 基准取「该直播计划自身的计划素材集合」作为一个总体：
  计划整体消耗 = 计划下全部直播视频素材近 3 天消耗合计，
  计划整体综合 ROI = 上述素材合计成交金额 / 合计消耗；
- 命中条件：单素材近 3 天 ROI ≥ 计划整体综合 ROI × roiRatio，
  且单素材近 3 天消耗 ≥ 计划整体消耗 × costRatio；
- 单素材与整体基线必须同源同字段：都用 OVERALL_ROI_LIVE_MATERIAL_VIDEO，
  消耗取 stat_cost_for_overall_roi2，成交金额取 total_order_settle_amount_for_roi2_1h，
  ROI = 成交金额 / 消耗（同一 1h 结算口径、同一归因字段）；
- 只取直播视频素材（material_type=3），排除商品素材与直播间画面；
- 最多 10 条打一包，每包放量追投 / 预算 200 / 5 小时（均可配）；
- 只在本场开播后的第一轮跑一次，执行完即标记本场已执行，后续轮次不再跑；
- 开播时长门槛：本场开播 ≤ sessionWindowMinutes（默认 30 分钟）才判定与追投；
  超窗不再补做，直接跳过并记 SESSION_WINDOW_EXPIRED（同一场只记一次，不反复重试）；
  时长按「状态首次转 DELIVERY_OK 的观测时间」计算，探测间隔 60 秒，误差 ±1 分钟；
- 计划素材集合必须取全才计算基线：分页失败/超上限直接跳过并记原因码，
  不用账户级汇总顶替、不用 0 兜底，避免整体基线悄悄偏小；
- 近三天基线全账户各算一次并缓存：唯一重算条件是「缓存窗口右端是否等于当前昨天
  23:59:59」，缓存为空（开机）或跨零点后不覆盖昨天时，由同一个幂等入口重算，
  60 秒轻量轮询只为触发该条件，不设第二个扳机。

取数说明（已实测）：
- 素材级用 OVERALL_ROI_LIVE_MATERIAL_VIDEO，dimensions 去掉小时维度后接口按素材聚合
  （3 天 ≈ 675 行 / 4 页）；按素材聚合的 total 与消耗不随分页变化；
- 计划级没有可用的 ad_id 维度或 filter（传 ad_id 报 40000「禁止传入对外文档未标注的 filter」），
  因此改用 ad/material/get（material_type=VIDEO）翻页取计划素材 id 集合，
  再与素材报表求交集；当前实测单计划 3262 条 / 33 页，翻页 4 并发 + 失败重试。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from app.datasource import limiter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import refresh_priority
from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.db.session import run_write
from app.datasource.factory import get_metrics_source
from app.models.advertising import AdPlan, Advertiser
from app.models.live import LiveStockBoostRun
from app.schemas import BoostPreviewRequest
from app.services import auto_boost_service as ab
from app.services import boost_config_service, boost_service, live_status_service
from app.services import material_add_service

# 刚开播存量素材追投的任务名前缀，与新素材自动追投（ab.NAME_PREFIX）互相独立
NAME_PREFIX = "近3天跑量素材自动追投计划-"
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)

MAX_MATERIAL_PAGES = 30
MAX_PLAN_MATERIAL_PAGES = 40
PLAN_MATERIAL_WORKERS = 4
LOOKBACK_DAYS = 3
# 计划素材集合只在进程内缓存 30 分钟；窗口是固定自然日，跨天后必须换一份
PLAN_MATERIAL_TTL_SECONDS = 1800
TZ_CN = timezone(timedelta(hours=8))
# 上游偶发 400153（同一秒内多路报表请求打同一账户会触发），重试一次即可恢复；
# 本场只判定一次，不重试会白白烧掉本场机会。
RETRY_CODES = ("400153",)
RETRY_WAIT_SECONDS = 2.0
_STATE: dict = {"lastAt": None, "lastResult": None, "lastWarmup": None}
_PLAN_MATERIAL_CACHE: dict[tuple[str, str, str], dict] = {}
# 近三天计划素材基线：账户+计划 维度，当天有效（北京时间 00:00 失效）
_BASELINE_CACHE: dict[tuple[str, str], dict] = {}
_BASELINE_ERRORS: dict[tuple[str, str], dict] = {}
_BASELINE_LOCK = threading.Lock()


def _retry_on_transient(func):
    """取数失败且是上游偶发错误时，等 2 秒重试一次。"""
    value, error = func()
    if error and any(code in error for code in RETRY_CODES):
        logger.info("存量素材追投取数命中 %s，2 秒后重试一次", error[:60])
        time.sleep(RETRY_WAIT_SECONDS)
        value, error = func()
    return value, error


def get_config(db: Session, advertiser_id: str = "") -> dict:
    """取 SESSION_START 场景生效规则（账户优先，回落全局/默认）。"""
    return boost_config_service.effective(
        db, advertiser_id, boost_config_service.SESSION_START
    )["settings"]


def _window_cn() -> tuple[str, str]:
    """近 3 个完整自然日（不含今天）：前 3 天 00:00:00 → 昨天 23:59:59。

    与经营分析「最近 3 天不含今天」一致；时间一律取带时区的北京时间，
    不用 naive UTC 再 astimezone（那会把 UTC 墙钟当成本地时间，整体偏 8 小时）。
    """
    today = datetime.now(TZ_CN).replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=LOOKBACK_DAYS)
    end = today - timedelta(seconds=1)
    return (
        start.strftime("%Y-%m-%d %H:%M:%S"),
        end.strftime("%Y-%m-%d %H:%M:%S"),
    )


def _material_rows(db: Session, advertiser_id: str) -> tuple[list[dict], str]:
    """近 3 个完整自然日（不含今天）的素材级汇总（视频素材），按素材聚合。"""
    token = mbs._access_token(db)
    if not token:
        return [], "缺少 access_token"
    start, end = _window_cn()
    source = {
        **mbs.MATERIAL_SOURCES[0],
        "dimensions": ["material_id", "roi2_material_video_name"],
    }
    rows, error = _retry_on_transient(
        lambda: mbs._fetch_source_rows(
            advertiser_id, token, source, start, end, True, MAX_MATERIAL_PAGES
        )
    )
    if error:
        return [], error
    if not rows:
        return [], ""
    aggregated: dict[str, dict] = {}
    mbs._accumulate(rows, aggregated, source)
    return mbs._finalize_rows(aggregated), ""


def _plan_material_ids(
    db: Session, advertiser_id: str, plan_id: str, token: str
) -> tuple[set[str] | None, str]:
    """取计划素材集合（ad/material/get，material_type=VIDEO）。

    必须整份取全才用于计算基线：翻页失败会重试，仍失败或超过页数上限时返回错误，
    由调用方跳过本场判定，绝不用账户级汇总顶替（否则整体基线会悄悄偏大/偏小）。

    缓存只做进程内短周期（30 分钟）且带北京日期，北京时间 00:00 自动失效：
    窗口是固定自然日，跨天后必须换一份。
    """
    if refresh_priority.waiting():
        return None, "手动刷新优先，计划素材集合稍后重算"
    today = datetime.now(TZ_CN).date().isoformat()
    key = (advertiser_id, plan_id, today)
    cached = _PLAN_MATERIAL_CACHE.get(key)
    if cached and time.time() - cached["at"] <= PLAN_MATERIAL_TTL_SECONDS:
        return cached["ids"], ""

    def _page(page_no: int) -> tuple[int, list[dict], str]:
        # 手动刷新优先：已排队但还没发出去的页直接放弃，避免继续占用 API 并发。
        if refresh_priority.waiting():
            return 0, [], "手动刷新优先，计划素材集合稍后重算"
        last_error = ""
        for attempt in range(3):
            body, error = mbs._get(
                mbs.MATERIAL_PATH,
                {
                    "advertiser_id": advertiser_id,
                    "ad_id": plan_id,
                    "marketing_goal": "LIVE_PROM_GOODS",
                    "filtering": json.dumps({"material_type": "VIDEO"}),
                    "page": page_no,
                    "page_size": 100,
                },
                token,
                retries=1,
            )
            if body is not None:
                data = body.get("data") or {}
                total_page = int((data.get("page_info") or {}).get("total_page") or 1)
                return total_page, data.get("ad_material_infos") or [], ""
            last_error = error or "素材列表拉取失败"
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
        return 0, [], last_error

    total_page, first_infos, error = _page(1)
    if error:
        return None, f"计划素材列表第 1 页取数失败：{error}"
    if total_page > MAX_PLAN_MATERIAL_PAGES:
        return None, (
            f"计划素材共 {total_page} 页，超过上限 {MAX_PLAN_MATERIAL_PAGES} 页，"
            "无法取全，跳过本场判定（避免基线偏小）"
        )

    pages: dict[int, list[dict]] = {1: first_infos}
    if total_page > 1:
        background = limiter.is_background()
        with ThreadPoolExecutor(
            max_workers=PLAN_MATERIAL_WORKERS,
            initializer=(lambda: limiter.mark_background()) if background else None,
        ) as pool:
            for page_no, (_, infos, page_error) in zip(
                range(2, total_page + 1), pool.map(_page, range(2, total_page + 1))
            ):
                if page_error:
                    return None, f"计划素材列表第 {page_no} 页取数失败：{page_error}"
                pages[page_no] = infos

    ids: set[str] = set()
    for page_no in range(1, total_page + 1):
        for info in pages.get(page_no) or []:
            video = (info.get("material_info") or {}).get("video_material") or {}
            material_id = str(video.get("material_id") or "")
            if material_id:
                ids.add(material_id)
    if not ids:
        return None, "计划素材列表为空，无法计算计划整体基线"
    logger.info(
        "存量素材追投：计划 %s 素材集合取全 %s 条 / %s 页", plan_id, len(ids), total_page
    )
    _PLAN_MATERIAL_CACHE[key] = {"at": time.time(), "ids": ids}
    return ids, ""


def _plan_baseline(
    rows: list[dict], plan_material_ids: set[str]
) -> tuple[list[dict], float, float, float]:
    """用计划素材集合切出计划整体口径：返回（计划内素材行、消耗、成交金额、综合 ROI）。"""
    plan_rows = [
        row for row in rows if str(row.get("materialId") or "") in plan_material_ids
    ]
    plan_cost = sum(float(row.get("cost") or 0) for row in plan_rows)
    plan_settle = sum(float(row.get("settleAmount") or 0) for row in plan_rows)
    plan_roi = plan_settle / plan_cost if plan_cost else 0.0
    return plan_rows, plan_cost, plan_settle, plan_roi


def _window_covered(entry: dict | None) -> bool:
    """唯一的重算判定：缓存覆盖的窗口右端是否等于「当前昨天 23:59:59」。

    缓存为空（开机）或不覆盖昨天（跨零点后）都会走到同一条重算路径。
    """
    if entry is None:
        return False
    return entry.get("windowEnd") == _window_cn()[1]


def _compute_baseline(
    db: Session, advertiser_id: str, plan_id: str
) -> tuple[dict | None, str, str]:
    """实算一次「近三天计划素材整体基线」：返回 (基线, 失败原因码, 失败原因)。"""
    if refresh_priority.waiting():
        return None, "DEFERRED", "手动刷新优先，基线稍后重算"
    started = time.time()
    window_start, window_end = _window_cn()
    rows, error = _material_rows(db, advertiser_id)
    if error:
        return (
            None,
            "STOCK_MATERIAL_REPORT_FAILED",
            f"近 {LOOKBACK_DAYS} 天（不含今天）素材报表取数失败：{error}",
        )
    plan_material_ids, error = _plan_material_ids(
        db, advertiser_id, plan_id, mbs._access_token(db)
    )
    if error or plan_material_ids is None:
        return (
            None,
            "STOCK_PLAN_MATERIAL_FAILED",
            f"计划素材集合取数失败：{error or '无数据'}",
        )
    plan_rows, plan_cost, plan_settle, plan_roi = _plan_baseline(rows, plan_material_ids)
    return (
        {
            "windowStart": window_start,
            "windowEnd": window_end,
            "planMaterialTotal": len(plan_material_ids),
            "materialCount": len(plan_rows),
            "planCost": plan_cost,
            "planSettle": plan_settle,
            "planRoi": plan_roi,
            "rows": plan_rows,
            "at": utcnow().isoformat(timespec="seconds"),
            "elapsed": round(time.time() - started, 1),
        },
        "",
        "",
    )


def _cached_baseline(advertiser_id: str, plan_id: str) -> dict | None:
    entry = _BASELINE_CACHE.get((str(advertiser_id), str(plan_id)))
    return entry if _window_covered(entry) else None


def ensure_baseline(db: Session) -> dict:
    """唯一的基线计算入口（幂等）：缓存窗口不覆盖昨天时，全账户重算一次。

    开机缓存为空、跨零点后窗口右端变成前天，都由 `_window_covered` 这一个条件触发；
    判定读取和 60 秒轻量轮询都调用本函数，重复调用不会重复算。
    """
    started = time.time()
    accounts = list(
        db.scalars(select(Advertiser).where(Advertiser.status == "active")).all()
    )
    stale = [
        (str(account.advertiser_id), str(account.delivery_plan_id or ""), account.name)
        for account in accounts
        if not _window_covered(
            _BASELINE_CACHE.get((str(account.advertiser_id), str(account.delivery_plan_id or "")))
        )
    ]
    if not stale:
        return {"computed": 0, "skipped": True, "elapsedSeconds": 0.0, "items": []}

    items: list[dict] = []
    with _BASELINE_LOCK:
        for advertiser_id, plan_id, name in stale:
            # 手动刷新优先：账户边界停止本轮，60 秒轮询会自动重试未算完的账户。
            if refresh_priority.waiting():
                logger.info("检测到手动刷新等待，存量素材追投基线本轮提前结束")
                break
            # 二次检查：等锁期间别的调用可能已经算完
            if _window_covered(_BASELINE_CACHE.get((advertiser_id, plan_id))):
                continue
            if not plan_id:
                items.append(
                    {
                        "advertiserId": advertiser_id,
                        "name": name,
                        "planId": "",
                        "ok": False,
                        "errorCode": "STOCK_PLAN_MISSING",
                        "error": "账户未绑定直播计划",
                    }
                )
                continue
            item_started = time.time()
            entry, code, error = _compute_baseline(db, advertiser_id, plan_id)
            item: dict = {
                "advertiserId": advertiser_id,
                "name": name,
                "planId": plan_id,
                "ok": entry is not None,
                "errorCode": code,
                "error": error,
                "elapsedSeconds": round(time.time() - item_started, 1),
            }
            if entry is not None:
                _BASELINE_CACHE[(advertiser_id, plan_id)] = entry
                _BASELINE_ERRORS.pop((advertiser_id, plan_id), None)
                item.update(
                    {
                        "windowStart": entry["windowStart"],
                        "windowEnd": entry["windowEnd"],
                        "planCost": round(entry["planCost"], 2),
                        "planSettle": round(entry["planSettle"], 2),
                        "planRoi": round(entry["planRoi"], 4),
                        "planMaterialTotal": entry["planMaterialTotal"],
                        "materialCount": entry["materialCount"],
                    }
                )
                logger.info(
                    "存量素材追投基线：%s / 计划 %s 窗口 %s ~ %s 消耗 %.2f 成交 %.2f "
                    "综合ROI %.4f（计划素材 %s 条 / 有数据 %s 条）耗时 %.1fs",
                    advertiser_id,
                    plan_id,
                    entry["windowStart"],
                    entry["windowEnd"],
                    entry["planCost"],
                    entry["planSettle"],
                    entry["planRoi"],
                    entry["planMaterialTotal"],
                    entry["materialCount"],
                    item["elapsedSeconds"],
                )
            else:
                _BASELINE_ERRORS[(advertiser_id, plan_id)] = {
                    "code": code,
                    "error": error,
                    "at": time.time(),
                }
                logger.warning(
                    "存量素材追投基线计算失败：%s / 计划 %s %s %s（不写缓存，由同一入口重试）",
                    advertiser_id,
                    plan_id,
                    code,
                    error,
                )
            items.append(item)

    result = {
        "at": utcnow().isoformat(timespec="seconds"),
        "accounts": len(accounts),
        "ok": sum(1 for item in items if item["ok"]),
        "failed": sum(1 for item in items if not item["ok"]),
        "elapsedSeconds": round(time.time() - started, 1),
        "items": items,
    }
    _STATE["lastWarmup"] = result
    logger.info(
        "存量素材追投基线重算完成：触发 %s 个账户 / 成功 %s / 失败 %s / 耗时 %.1fs",
        len(stale),
        result["ok"],
        result["failed"],
        result["elapsedSeconds"],
    )
    return result


def _baseline_poll_loop() -> None:
    """轻量轮询同一个判定：每 60 秒检查缓存窗口是否还覆盖昨天，不覆盖就重算。

    开机第一轮缓存为空，会立即算一次；跨零点后窗口右端变化，同一判定触发重算。
    """
    from app.db.session import SessionLocal

    while True:
        if refresh_priority.waiting():
            time.sleep(5)
            continue
        db = SessionLocal()
        try:
            ensure_baseline(db)
        except Exception:
            logger.exception("存量素材追投基线重算失败")
        finally:
            db.close()
        time.sleep(60)


def start_baseline_poller() -> None:
    threading.Thread(
        target=_baseline_poll_loop, name="stock-baseline-poll", daemon=True
    ).start()


def _claim(db: Session, target: dict, session_start: str, cfg: dict) -> LiveStockBoostRun | None:
    """抢占本场执行权：唯一键冲突说明本场已跑过，直接返回 None。"""
    holder: dict[str, LiveStockBoostRun] = {}

    def _apply() -> None:
        run = LiveStockBoostRun(
            advertiser_id=target["advertiserId"],
            scenario=boost_config_service.SESSION_START,
            plan_id=target["planId"],
            session_start_at=session_start,
            stat_date=datetime.now(TZ_CN).date(),
            status="running",
            lookback_days=LOOKBACK_DAYS,
            real_execute=ab._real_execute(),
            created_at=utcnow(),
        )
        db.add(run)
        holder["run"] = run

    try:
        if not run_write(db, _apply, label=f"存量追投抢占 {target['advertiserId']}"):
            return None
    except IntegrityError:
        db.rollback()
        return None
    run = holder.get("run")
    if run is None:
        return None
    db.refresh(run)
    return run


def _finish(
    db: Session,
    run: LiveStockBoostRun,
    status: str,
    reason_code: str,
    reason: str,
    **fields,
) -> None:
    def _apply() -> None:
        run.status = status
        run.reason_code = reason_code
        run.reason = reason[:500]
        for key, value in fields.items():
            setattr(run, key, value)

    run_write(db, _apply, label=f"存量追投结果 {run.advertiser_id}")


def _create_package(
    db: Session, target: dict, material_ids: list[str], plan_name: str, cfg: dict
) -> dict:
    advertiser_id, plan_id = target["advertiserId"], target["planId"]
    payload = BoostPreviewRequest(
        advertiserId=advertiser_id,
        materialIds=material_ids,
        mode=cfg["boostMode"],
        budget=cfg["budget"],
        duration=cfg["durationHours"],
        targetValue=None,
        controlType=ab.CONTROL_TYPE,
        targetType=ab.TARGET_TYPE,
        planId=plan_id,
        planName=plan_name or "",
        namePrefix=NAME_PREFIX,
    )
    result = {
        "materialIds": material_ids,
        "budget": cfg["budget"],
        "durationHours": cfg["durationHours"],
        "taskId": "",
        "ok": False,
        "code": None,
        "reasonCode": "",
        "message": "",
    }
    try:
        preview = boost_service.build_preview(db, payload)
    except Exception as exc:
        result["message"] = f"调控校验异常：{exc}"
        return result
    blockers = list(preview.get("blockers") or [])
    if blockers:
        codes = list(preview.get("blockerCodes") or [])
        result["reasonCode"] = codes[0] if codes else "PREVIEW_BLOCKED"
        result["message"] = "调控校验未通过：" + "；".join(blockers)
        return result
    calls = preview.get("calls") or []
    if not calls:
        result["message"] = "没有可执行的调控请求（预览为空）"
        return result
    if not ab._real_execute():
        result.update(ok=False, message="沙盘模式未创建任务", sandbox=True)
        return result
    source = get_metrics_source(db)
    ab._REQUESTS["n"] += 1
    created = source.create_control_task(calls[0]["params"])
    ok = created.get("status") == SourceStatus.OK
    task_id = str((created.get("data") or {}).get("taskId") or "")
    if ok and not task_id:
        task_id = ab._bind_created_task(source, advertiser_id, plan_id, material_ids)
    result.update(
        ok=ok,
        taskId=task_id,
        code=created.get("code"),
        message=str(created.get("message") or ""),
    )
    return result


def _run_target(db: Session, target: dict, cfg: dict, summary: dict) -> dict:
    advertiser_id, plan_id = target["advertiserId"], target["planId"]
    session = live_status_service.resolve_session(db, advertiser_id)
    out = {
        "advertiserId": advertiser_id,
        "planId": plan_id,
        "label": target.get("label") or "",
        "isLive": bool(session.get("isLive")),
        "sessionStartAt": session.get("startAt") or "",
        "sessionBasis": session.get("startBasis") or "",
    }
    if not out["isLive"] or not out["sessionStartAt"]:
        out.update(decision="skip", reasonCode="STOCK_NOT_LIVE", reason="本场未开播，不判定")
        summary["skipped"] += 1
        return out

    run = _claim(db, target, out["sessionStartAt"], cfg)
    if run is None:
        # 本场已有执行记录：若是「开播超窗」跳过的，继续保持同一个原因码，
        # 避免后续轮次把它显示成「本场已判过」，掩盖超窗事实。
        prev = db.scalars(
            select(LiveStockBoostRun)
            .where(
                LiveStockBoostRun.advertiser_id == advertiser_id,
                LiveStockBoostRun.plan_id == plan_id,
                LiveStockBoostRun.session_start_at == out["sessionStartAt"],
                LiveStockBoostRun.scenario == boost_config_service.SESSION_START,
            )
            .order_by(LiveStockBoostRun.id.desc())
        ).first()
        if prev is not None and prev.reason_code == "SESSION_WINDOW_EXPIRED":
            out.update(
                decision="skip",
                reasonCode="SESSION_WINDOW_EXPIRED",
                reason=prev.reason or "本场开播已超过时长门槛，不再补做",
            )
        else:
            out.update(
                decision="skip",
                reasonCode="STOCK_SESSION_DONE",
                reason="本场已执行过存量素材追投，本场不再重复判定",
            )
        summary["skipped"] += 1
        return out

    # 开播时长门槛：本场已播超过 sessionWindowMinutes（默认 30 分钟）就不再补做。
    # 时长按「状态首次转 DELIVERY_OK 的观测时间」计算，探测间隔 60 秒，误差 ±1 分钟。
    window_minutes = int(cfg.get("sessionWindowMinutes") or 30)
    elapsed = session.get("liveDurationSeconds")
    if elapsed is None:
        elapsed = int(
            (utcnow() - datetime.strptime(out["sessionStartAt"], "%Y-%m-%dT%H:%M:%S")).total_seconds()
        )
    elapsed = max(int(elapsed), 0)
    out["liveMinutes"] = round(elapsed / 60, 1)
    out["sessionWindowMinutes"] = window_minutes
    if elapsed > window_minutes * 60:
        start_cn = (
            datetime.strptime(out["sessionStartAt"], "%Y-%m-%dT%H:%M:%S") + timedelta(hours=8)
        ).strftime("%Y-%m-%d %H:%M:%S")
        reason = (
            f"本场开播时间 {start_cn}（北京时间，状态观测精度 ±60 秒），"
            f"当前已播 {elapsed / 60:.1f} 分钟 > 门槛 {window_minutes} 分钟；"
            "已超出开播窗口，不再补做存量素材追投"
        )
        _finish(db, run, "skipped", "SESSION_WINDOW_EXPIRED", reason)
        out.update(decision="skip", reasonCode="SESSION_WINDOW_EXPIRED", reason=reason)
        summary["skipped"] += 1
        return out

    # 基线只从缓存读；缓存窗口不覆盖昨天时调用唯一入口 ensure_baseline 重算（幂等）
    entry = _cached_baseline(advertiser_id, plan_id)
    if entry is None:
        ensure_baseline(db)
        entry = _cached_baseline(advertiser_id, plan_id)
    if entry is None:
        failure = _BASELINE_ERRORS.get((str(advertiser_id), str(plan_id))) or {}
        error_code = failure.get("code") or "STOCK_BASELINE_UNAVAILABLE"
        reason = failure.get("error") or "近三天计划素材基线不可用（计算未成功，稍后由同一入口重试）"
        _finish(db, run, "skipped", error_code, reason)
        out.update(decision="skip", reasonCode=error_code, reason=reason)
        summary["skipped"] += 1
        return out
    plan_rows = entry["rows"]
    plan_cost = entry["planCost"]
    plan_settle = entry["planSettle"]
    plan_roi = entry["planRoi"]
    if plan_cost <= 0:
        reason = (
            f"近 {LOOKBACK_DAYS} 天（不含今天）该计划直播视频素材消耗为 0，无法计算阈值（不用 0 兜底）"
        )
        _finish(db, run, "skipped", "STOCK_PLAN_ZERO_COST", reason, plan_cost=plan_cost)
        out.update(decision="skip", reasonCode="STOCK_PLAN_ZERO_COST", reason=reason)
        summary["skipped"] += 1
        return out

    roi_floor = plan_roi * cfg["roiRatio"]
    cost_floor = plan_cost * cfg["costRatio"]
    formula = (
        f"近 {LOOKBACK_DAYS} 天（不含今天）计划素材合计 ROI {plan_roi:.4f} / 消耗 {plan_cost:.2f}；"
        f"阈值：单素材 ROI ≥ {plan_roi:.4f}×{cfg['roiRatio']:g} = {roi_floor:.4f}，"
        f"单素材消耗 ≥ {plan_cost:.2f}×{cfg['costRatio']:g} = {cost_floor:.2f}"
    )
    candidates = [
        row
        for row in plan_rows
        if not row.get("unknownMaterial")
        and row.get("materialId")
        and float(row.get("cost") or 0) >= cost_floor
        and float(row.get("cost") or 0) > 0
        and float(row.get("roi") or 0) >= roi_floor
    ]
    candidates.sort(key=lambda row: float(row.get("cost") or 0), reverse=True)
    detail = {
        "lookbackDays": LOOKBACK_DAYS,
        "baselineScope": "PLAN_MATERIAL_VIDEO",
        "costField": "stat_cost_for_overall_roi2",
        "roiField": "total_order_settle_amount_for_roi2_1h",
        "planMaterialTotal": entry["planMaterialTotal"],
        "planMaterialCount": len(plan_rows),
        "planSettleAmount": round(plan_settle, 2),
        "formula": formula,
        "roiRatio": cfg["roiRatio"],
        "costRatio": cfg["costRatio"],
        "planCost": round(plan_cost, 2),
        "planRoi": round(plan_roi, 4),
        "roiFloor": round(roi_floor, 4),
        "costFloor": round(cost_floor, 2),
        "materialCount": len(candidates),
    }
    if not candidates:
        reason = f"{formula}；没有命中的存量素材"
        _finish(
            db,
            run,
            "skipped",
            "STOCK_NO_CANDIDATE",
            reason,
            plan_cost=plan_cost,
            plan_roi=plan_roi,
            roi_floor=roi_floor,
            cost_floor=cost_floor,
        )
        out.update(
            decision="skip", reasonCode="STOCK_NO_CANDIDATE", reason=reason, **detail
        )
        summary["skipped"] += 1
        return out

    plan_name = (
        db.scalars(
            select(AdPlan.name).where(
                AdPlan.advertiser_id == advertiser_id, AdPlan.plan_id == plan_id
            )
        ).first()
        or ""
    )
    packages: list[dict] = []
    by_id = {str(row["materialId"]): row for row in candidates}
    material_ids = [str(row["materialId"]) for row in candidates]
    for start in range(0, len(material_ids), cfg["packSize"]):
        chunk = material_ids[start : start + cfg["packSize"]]
        package = _create_package(db, target, chunk, plan_name, cfg)
        # 命中详情：每包实际选中的素材与其 3 天消耗 / ROI
        package["materials"] = [
            {
                "materialId": mid,
                "cost": round(float(by_id[mid].get("cost") or 0), 2),
                "roi": round(float(by_id[mid].get("roi") or 0), 4),
            }
            for mid in chunk
        ]
        packages.append(package)
    created = [item for item in packages if item.get("taskId")]
    ok_count = sum(1 for item in packages if item.get("ok"))
    if any(item.get("reasonCode") == "BALANCE_UNAVAILABLE" for item in packages):
        logger.warning(
            "存量素材追投：账户 %s 余额取数失败，已跳过余额校验（不判余额不足）", advertiser_id
        )
    reason = (
        f"{formula}；命中 {len(material_ids)} 条存量素材，按每包 {cfg['packSize']} 条"
        f"分 {len(packages)} 包，成功 {ok_count} 包，任务 "
        + (", ".join(item["taskId"] for item in created) if created else "(无 task_id)")
    )
    status = "done" if ok_count else ("skipped" if not ab._real_execute() else "failed")
    _finish(
        db,
        run,
        status,
        "STOCK_BOOST_OK" if ok_count else "STOCK_BOOST_FAILED",
        reason,
        plan_cost=plan_cost,
        plan_roi=plan_roi,
        roi_floor=roi_floor,
        cost_floor=cost_floor,
        material_count=len(material_ids),
        package_count=len(packages),
        packages=json.dumps(packages, ensure_ascii=False),
    )
    out.update(
        decision="done" if ok_count else status,
        reasonCode="STOCK_BOOST_OK" if ok_count else "STOCK_BOOST_FAILED",
        reason=reason,
        materialIds=material_ids,
        packages=[
            {
                "taskId": item.get("taskId"),
                "ok": item.get("ok"),
                "reasonCode": item.get("reasonCode"),
                "message": item.get("message"),
                "materialIds": item.get("materialIds"),
                "materialCount": len(item.get("materialIds") or []),
            }
            for item in packages
        ],
        **detail,
    )
    summary["boosted"] += ok_count
    summary["candidates"] += len(material_ids)
    return out


def _write_event(db: Session, out: dict) -> None:
    """把本场判定写成统一流水（scenario=SESSION_START），供 /auto-boost/events 按场景查。"""
    try:
        ab._save(
            db,
            str(out.get("advertiserId") or ""),
            str(out.get("planId") or ""),
            action="boost" if out.get("decision") == "done" else "judge",
            decision=str(out.get("decision") or "skip"),
            reason_code=str(out.get("reasonCode") or ""),
            reason=str(out.get("reason") or ""),
            snapshot={
                "sessionStartAt": out.get("sessionStartAt"),
                "roi": out.get("planRoi"),
                "threshold": out.get("roiFloor"),
                "ratio": out.get("roiRatio"),
                "roiSource": f"近 {LOOKBACK_DAYS} 天计划素材合计（直播视频素材）",
            },
            material_ids=list(out.get("materialIds") or []),
            budget=(out.get("packages") or [{}])[0].get("budget") if out.get("packages") else None,
            duration_hours=None,
            ok=bool(out.get("decision") == "done"),
            dedupe=True,
            scenario=boost_config_service.SESSION_START,
        )
        db.commit()
    except Exception as exc:  # 流水写失败不影响主流程
        db.rollback()
        logger.warning("存量素材追投流水写入失败：%s", exc)


def cycle(db: Session, force: bool = False) -> dict:
    summary = {
        "enabled": True,
        "realExecute": ab._real_execute(),
        "targets": [],
        "boosted": 0,
        "skipped": 0,
        "candidates": 0,
        "requests": 0,
        "errors": [],
    }
    before = ab._REQUESTS["n"]
    targets = material_add_service.resolve_targets(db)
    for target in targets:
        advertiser_id = str(target.get("advertiserId"))
        cfg = get_config(db, advertiser_id)
        if not cfg.get("enabled", True):
            summary["targets"].append(
                {
                    "advertiserId": advertiser_id,
                    "planId": str(target.get("planId")),
                    "decision": "skip",
                    "reasonCode": "SCENARIO_DISABLED",
                    "reason": "该账户 SESSION_START 场景已关闭",
                }
            )
            summary["skipped"] += 1
            continue
        try:
            out = _run_target(db, target, cfg, summary)
            summary["targets"].append(out)
            _write_event(db, out)
        except Exception as exc:  # 单计划异常不影响其它计划
            db.rollback()
            logger.exception("存量素材追投异常：%s", advertiser_id)
            summary["errors"].append(f"{advertiser_id}: {exc}")
    summary["requests"] = ab._REQUESTS["n"] - before
    _STATE.update(lastAt=utcnow().isoformat(timespec="seconds"), lastResult=summary)
    logger.info(
        "存量素材追投：在播计划 %s 个 / 命中素材 %s 条 / 建包成功 %s / 跳过 %s / 请求 %s",
        len(targets),
        summary["candidates"],
        summary["boosted"],
        summary["skipped"],
        summary["requests"],
    )
    return summary


def state() -> dict:
    return dict(_STATE)


def runs(
    db: Session, limit: int = 50, advertiser_id: str | None = None, scenario: str | None = None
) -> list[dict]:
    stmt = select(LiveStockBoostRun)
    if advertiser_id:
        stmt = stmt.where(LiveStockBoostRun.advertiser_id == str(advertiser_id))
    if scenario:
        stmt = stmt.where(LiveStockBoostRun.scenario == scenario)
    rows = db.scalars(stmt.order_by(LiveStockBoostRun.id.desc()).limit(limit)).all()
    return [
        {
            "id": row.id,
            "advertiserId": row.advertiser_id,
            "scenario": row.scenario,
            "planId": row.plan_id,
            "sessionStartAt": row.session_start_at,
            "status": row.status,
            "reasonCode": row.reason_code,
            "reason": row.reason,
            "lookbackDays": row.lookback_days,
            "planCost": row.plan_cost,
            "planRoi": row.plan_roi,
            "roiFloor": row.roi_floor,
            "costFloor": row.cost_floor,
            "materialCount": row.material_count,
            "packageCount": row.package_count,
            "packages": json.loads(row.packages or "[]"),
            "realExecute": bool(row.real_execute),
            "createdAt": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
        }
        for row in rows
    ]


__all__ = ["cycle", "get_config", "runs", "state"]
