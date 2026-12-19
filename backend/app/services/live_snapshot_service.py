"""素材消耗 5 分钟快照与差分。

为什么自己做（2026-11-14 实测）：
1. 千川开放接口**没有** 5 分钟 / 分钟粒度：report/uni_promotion/data/get 传
   range_stat_time_5min / stat_time_minute 等 13 个候选维度全部 40000；
   uni_promotion/report/get、report/live/material/get 等报表接口全部 404；
   调控任务只有 list，没有分钟级 data 接口。
2. 但报表数据本身是近实时的：同一账户日累计 stat_cost 90 秒内 62.21 → 70.29，
   当前小时桶在整点前就已在累积。所以「每 5 分钟拉一次当日累计值、相邻快照做差」
   可以得到 5 分钟级增量，接近千川后台大屏「近 5 分钟」的体感。

表结构：live_cost_snapshots 每次采样按 scope=account / scope=material 各写一批，
值为「当日 00:00 → captured_at」的累计值。同一天内单调递增，做差即区间增量；
跨零点会重置，所以差分必须先校验 stat_date 一致。

调用量与控频（关键）：
- 账户级：每账户 1 次请求（dimensions=[] 直接返回当日汇总）。5 账户 = 5 次/轮。
- 素材级：只采在播账户、只采当日、page_size=200、分页并发 4；两个素材 topic
  （直播视频 + 商品素材）各最多 6 页 = 12 次/账户/轮。5 账户 = 60 次/轮。
- 轮次 5 分钟 → 常态约 (5 + 60) / 5 = 13 次/分钟；调控任务另算（缓存 5 分钟，4 次/轮）。
  40100 由 material_board_service._get 的指数退避兜底，这里不再叠加重试。
- 素材榜抽屉与本采样共用 material_board_service 的当日行缓存（max_age 60 秒），
  抽屉打开时不会把同一 topic 拉两遍。
- 保留策略：素材快照只留 SNAPSHOT_RETENTION_DAYS 天（默认 3 天，够回看 1 小时窗口
  与当天本场），账户快照留 7 天（行数极少）。每次采样顺带清理，避免无限增长。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select

from app.core.clock import utcnow
from app.core.config import settings
from app.db.session import run_write
from app.models.advertising import Advertiser
from app.models.live import LiveCostSnapshot
from app.services import material_board_service

logger = logging.getLogger(__name__)

SAMPLE_INTERVAL_SECONDS = 300  # 5 分钟一轮
# 去重窗口：只挡住并发/重复触发，不挡住整点对齐后的采样，
# 这样调度对齐到 :00/:05 后两张快照间隔正好 300 秒，差分窗口才准确。
SAMPLE_DEDUPE_SECONDS = 60
SAMPLE_FRESH_SECONDS = 60  # 采样时允许复用的当日行缓存年龄
SNAPSHOT_RETENTION_DAYS = 3
ACCOUNT_SNAPSHOT_RETENTION_DAYS = 7
MAX_SAMPLE_ACCOUNTS = 5
# 账户间错峰：自动采样时每账户之间停 1.2 秒，把「5 账户 × 12 页 = 60 条」的
# 整点突发摊到 ~6 秒里，1 秒峰值从 19 降到个位数；手动强制刷新不延迟。
ACCOUNT_STAGGER_SECONDS = 1.2
# 差分窗口容差：快照不会严格落在 5/60 分钟前，允许 ±2 分钟误差
WINDOW_TOLERANCE_SECONDS = 120

ACCOUNT_TOPIC = "OVERALL_ROI_LIVE_AWEME"
# 接口正常返回但当天没有任何汇总行：属于「暂无数据」，不是报错；调用方据此选择更短的负缓存
ACCOUNT_TOTALS_EMPTY = "当日账户汇总为空"
ACCOUNT_METRICS = [
    "stat_cost_for_overall_roi2",
    "total_order_settle_amount_for_roi2_1h",
    "total_order_settle_count_for_roi2_1h",
    "total_pay_order_count_for_roi2",
    "total_pay_order_gmv_include_coupon_for_roi2",
    "total_refund_order_gmv_for_roi2_1h_all",
    "total_refund_order_count_for_roi2_1h",
]


def _account_totals(
    advertiser_id: str, token: str, now: datetime, start: datetime | None = None
) -> tuple[dict | None, str]:
    """账户级汇总：dimensions=[] 一次拿全，用于大屏总量、本场窗口与 5 分钟增量。"""
    body, error = material_board_service._get(
        material_board_service.DATA_PATH,
        {
            "advertiser_id": advertiser_id,
            "data_topic": ACCOUNT_TOPIC,
            "data_period": settings.report_data_period,
            "dimensions": "[]",
            "metrics": json.dumps(ACCOUNT_METRICS),
            "filters": "[]",
            "order_by": '[{"type": 2, "field": "stat_cost_for_overall_roi2"}]',
            "start_time": (start or now.replace(hour=0, minute=0, second=0, microsecond=0)).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "end_time": now.strftime("%Y-%m-%d %H:%M:%S"),
            "page": 1,
            "page_size": 10,
        },
        token,
    )
    if body is None:
        return None, error or "账户汇总拉取失败"
    rows = (body.get("data") or {}).get("rows") or []
    if not rows:
        return None, ACCOUNT_TOTALS_EMPTY
    metrics = rows[0].get("metrics") or {}
    gv = material_board_service._gv
    num = material_board_service._num
    return {
        "cost": num(gv(metrics.get("stat_cost_for_overall_roi2"))),
        "settleAmount": num(gv(metrics.get("total_order_settle_amount_for_roi2_1h"))),
        "settleOrderCount": num(gv(metrics.get("total_order_settle_count_for_roi2_1h"))),
        "payOrderCount": num(gv(metrics.get("total_pay_order_count_for_roi2"))),
        "gmv": num(gv(metrics.get("total_pay_order_gmv_include_coupon_for_roi2"))),
        "refundAmount": num(gv(metrics.get("total_refund_order_gmv_for_roi2_1h_all"))),
        "refundOrderCount": num(gv(metrics.get("total_refund_order_count_for_roi2_1h"))),
    }, ""


def account_totals_since(
    advertiser_id: str, token: str, start_local: datetime, end_local: datetime
) -> tuple[dict | None, str]:
    """本场窗口的账户级直播全域汇总（千川大屏「整场直播」同口径）。

    时间窗由调用方按小时对齐传入（开播所在整点 → 现在），
    只用 OVERALL_ROI_LIVE_AWEME 的 dimensions=[] 汇总行，不做素材行求和。
    """
    return _account_totals(advertiser_id, token, end_local, start=start_local)


def _write_rows(
    db, advertiser_id: str, scope: str, captured_at: datetime, stat_date: date, items: list[dict]
) -> int:
    for item in items:
        db.add(
            LiveCostSnapshot(
                advertiser_id=advertiser_id,
                scope=scope,
                dimension_id=str(item.get("materialId") or ""),
                material_name=str(item.get("name") or "")[:255],
                source_key=str(item.get("kind") or ""),
                stat_date=stat_date,
                captured_at=captured_at,
                cost=item.get("cost") or 0,
                settle_amount=item.get("settleAmount") or 0,
                settle_order_count=item.get("settleOrderCount") or 0,
                pay_order_count=item.get("payOrderCount") or 0,
                gmv=item.get("gmv") or 0,
                refund_amount=item.get("refundAmount") or 0,
                refund_order_count=item.get("refundOrderCount") or 0,
            )
        )
    return len(items)


def _prune(db, advertiser_id: str, now: datetime) -> None:
    db.execute(
        delete(LiveCostSnapshot).where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == "material",
            LiveCostSnapshot.captured_at
            < now - timedelta(days=SNAPSHOT_RETENTION_DAYS),
        )
    )
    db.execute(
        delete(LiveCostSnapshot).where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == "account",
            LiveCostSnapshot.captured_at
            < now - timedelta(days=ACCOUNT_SNAPSHOT_RETENTION_DAYS),
        )
    )


def last_capture_at(db, advertiser_id: str) -> datetime | None:
    return db.scalar(
        select(LiveCostSnapshot.captured_at)
        .where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == "account",
        )
        .order_by(LiveCostSnapshot.captured_at.desc())
    )


def latest_any_capture_at(db) -> datetime | None:
    """全库最近一次账户级采样时间，供调度线程判断是否需要开机补采。"""
    return db.scalar(
        select(LiveCostSnapshot.captured_at)
        .where(LiveCostSnapshot.scope == "account")
        .order_by(LiveCostSnapshot.captured_at.desc())
    )


def capture(
    db, advertiser_ids: list[str] | None = None, force: bool = False
) -> dict:
    """采一轮快照：只采在播账户（DELIVERY_OK），5 分钟节拍。

    返回估算请求数，便于核对频控预算：账户级 1 次 + 直播素材 2 topic × 最多 MAX_SESSION_PAGES 页。
    """
    query = select(Advertiser).where(
        Advertiser.status == "active", Advertiser.delivery_status == "DELIVERY_OK"
    )
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = list(db.scalars(query.order_by(Advertiser.id)).all())[:MAX_SAMPLE_ACCOUNTS]
    if not accounts:
        return {
            "captured": 0,
            "materialRows": 0,
            "skipped": [],
            "reason": "当前无在播账户，不采样",
            "estimatedRequests": 0,
        }

    now_utc = utcnow()
    now_local = datetime.now()
    stat_date = now_local.date()
    material_rows = 0
    skipped: list[dict] = []
    # 先把要落库的行攒起来，最后统一提交；锁冲突重试时按原数据重新落，避免重复
    pending: list[tuple[str, str, list[dict]]] = []
    prune_ids: list[str] = []
    for index, account in enumerate(accounts):
        if index and not force:
            # 整点自动采样：账户错峰，避免与前台大屏抢同一秒配额
            time.sleep(ACCOUNT_STAGGER_SECONDS)
        previous = last_capture_at(db, account.advertiser_id)
        if (
            not force
            and previous is not None
            and (now_utc - previous).total_seconds() < SAMPLE_DEDUPE_SECONDS
        ):
            skipped.append(
                {
                    "advertiserId": account.advertiser_id,
                    "reason": f"距上次采样不足 {SAMPLE_DEDUPE_SECONDS} 秒，判定为重复触发",
                }
            )
            continue

        token = material_board_service._access_token(db)
        if not token:
            skipped.append({"advertiserId": account.advertiser_id, "reason": "缺少千川 access_token"})
            continue

        totals, error = _account_totals(account.advertiser_id, token, now_local)
        if totals is None:
            skipped.append({"advertiserId": account.advertiser_id, "reason": error})
        else:
            pending.append(
                (account.advertiser_id, "account", [{**totals, "materialId": "", "name": ""}])
            )

        day = material_board_service.day_rows_for_snapshot(
            db, account.advertiser_id, max_age_seconds=SAMPLE_FRESH_SECONDS
        )
        rows = material_board_service.day_rows_to_rows(day["rowsBySource"])
        if not rows:
            skipped.append(
                {
                    "advertiserId": account.advertiser_id,
                    "reason": "；".join(day["errors"]) or "素材行拉取为空",
                }
            )
        else:
            pending.append((account.advertiser_id, "material", rows))
            material_rows += len(rows)
        prune_ids.append(account.advertiser_id)

    captured = sum(len(items) for _adv, scope, items in pending if scope == "account")

    def _apply() -> None:
        for advertiser_id, scope, items in pending:
            _write_rows(db, advertiser_id, scope, now_utc, stat_date, items)
        for advertiser_id in prune_ids:
            _prune(db, advertiser_id, now_utc)

    if not run_write(db, _apply, label="成本快照落库"):
        return {
            "captured": 0,
            "materialRows": 0,
            "skipped": skipped,
            "sampledAt": now_utc.isoformat(timespec="seconds"),
            "estimatedRequests": 0,
            "reason": "快照落库失败（SQLite 锁冲突重试仍失败），本轮不落库，下一轮重采",
        }

    return {
        "captured": captured,
        "materialRows": material_rows,
        "skipped": skipped,
        "sampledAt": now_utc.isoformat(timespec="seconds"),
        "estimatedRequests": len(accounts)
        * (
            1
            + len(material_board_service.LIVE_DAY_SOURCES)
            * material_board_service.MAX_SESSION_PAGES
        ),
        "reason": "",
    }


def latest_capture(db, advertiser_id: str, scope: str = "account") -> LiveCostSnapshot | None:
    return db.scalars(
        select(LiveCostSnapshot)
        .where(LiveCostSnapshot.advertiser_id == advertiser_id, LiveCostSnapshot.scope == scope)
        .order_by(LiveCostSnapshot.captured_at.desc(), LiveCostSnapshot.id.desc())
    ).first()


def latest_totals(db, advertiser_id: str) -> dict | None:
    """账户级当日累计（权威口径）。

    注意：素材行不能直接求和——「直播间画面」主题里的
    total_pay_order_gmv_include_coupon_for_roi2 单位是分（实测比真实值放大 100 倍），
    画面素材必须改用 *_fork 字段；跨素材相加会把整体成交金额放大。
    所以整体成交金额、退款率一律取账户级汇总。
    """
    row = latest_capture(db, advertiser_id, "account")
    if row is None:
        return None
    return {
        "capturedAt": row.captured_at.isoformat(timespec="seconds"),
        "statDate": row.stat_date.isoformat(),
        "cost": row.cost,
        "settleAmount": row.settle_amount,
        "settleOrderCount": row.settle_order_count,
        "payOrderCount": row.pay_order_count,
        "gmv": row.gmv,
        "refundAmount": row.refund_amount,
        "refundOrderCount": row.refund_order_count,
    }


def _window_pair(
    db, advertiser_id: str, scope: str, minutes: int
) -> tuple[datetime | None, datetime | None, str]:
    """取「最近一张」与「最接近 N 分钟前的一张」快照时间。

    调度对齐到整分钟边界，实际间隔通常正好 N 分钟；容差内允许 ±2 分钟，
    真实间隔以 windowSeconds 返回，避免把偏差藏起来。
    """
    latest = latest_capture(db, advertiser_id, scope)
    if latest is None:
        return None, None, "还没有任何快照，需等首个 5 分钟采样"
    target = latest.captured_at - timedelta(minutes=minutes)
    lower = target - timedelta(seconds=WINDOW_TOLERANCE_SECONDS)
    upper = target + timedelta(seconds=60)
    candidates = list(
        db.scalars(
            select(LiveCostSnapshot.captured_at).where(
                LiveCostSnapshot.advertiser_id == advertiser_id,
                LiveCostSnapshot.scope == scope,
                LiveCostSnapshot.captured_at >= lower,
                LiveCostSnapshot.captured_at <= upper,
            )
        ).all()
    )
    if not candidates:
        return latest.captured_at, None, (
            f"服务运行不足 {minutes} 分钟，尚无 ≈{minutes} 分钟前的快照"
        )
    base = min(candidates, key=lambda item: abs((item - target).total_seconds()))
    gap = (latest.captured_at - base).total_seconds()
    if abs(gap - minutes * 60) > WINDOW_TOLERANCE_SECONDS:
        return latest.captured_at, None, (
            f"最近两张快照间隔 {int(gap // 60)} 分钟，偏离 {minutes} 分钟窗口过大，不做差"
        )
    return latest.captured_at, base, ""


def window_delta(db, advertiser_id: str, minutes: int) -> dict:
    """近 N 分钟增量：账户级 + 素材级。

    跨零点或跨统计日不做差（累计值会重置），返回 null 与原因。
    """
    scope = "account"
    end_at, start_at, reason = _window_pair(db, advertiser_id, scope, minutes)
    result = {
        "minutes": minutes,
        "windowStart": start_at.isoformat(timespec="seconds") if start_at else None,
        "windowEnd": end_at.isoformat(timespec="seconds") if end_at else None,
        "windowSeconds": int((end_at - start_at).total_seconds())
        if start_at and end_at
        else None,
        "account": None,
        "materials": {},
        "reason": reason,
    }
    if end_at is None or start_at is None:
        return result

    end_row = db.scalars(
        select(LiveCostSnapshot).where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == scope,
            LiveCostSnapshot.captured_at == end_at,
        )
    ).first()
    start_row = db.scalars(
        select(LiveCostSnapshot).where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == scope,
            LiveCostSnapshot.captured_at == start_at,
        )
    ).first()
    if end_row is None or start_row is None:
        result["reason"] = "快照读取失败"
        return result
    if end_row.stat_date != start_row.stat_date:
        result["reason"] = "两张快照跨统计日，累计值已重置，不做差"
        return result

    result["account"] = {
        "cost": max(end_row.cost - start_row.cost, 0.0),
        "settleAmount": max(end_row.settle_amount - start_row.settle_amount, 0.0),
        "settleOrderCount": max(end_row.settle_order_count - start_row.settle_order_count, 0.0),
        "gmv": max(end_row.gmv - start_row.gmv, 0.0),
        "refundAmount": max(end_row.refund_amount - start_row.refund_amount, 0.0),
        "payOrderCount": max(end_row.pay_order_count - start_row.pay_order_count, 0.0),
    }

    # 素材级：以最近一张为准，逐条找同 id 的过去快照；缺失则不带该素材（不猜）
    end_rows = db.scalars(
        select(LiveCostSnapshot).where(
            LiveCostSnapshot.advertiser_id == advertiser_id,
            LiveCostSnapshot.scope == "material",
            LiveCostSnapshot.captured_at == end_at,
        )
    ).all()
    start_rows = {
        row.dimension_id: row
        for row in db.scalars(
            select(LiveCostSnapshot).where(
                LiveCostSnapshot.advertiser_id == advertiser_id,
                LiveCostSnapshot.scope == "material",
                LiveCostSnapshot.captured_at == start_at,
            )
        ).all()
    }
    for row in end_rows:
        base_row = start_rows.get(row.dimension_id)
        if base_row is None:
            continue
        result["materials"][row.dimension_id] = {
            "cost": max(row.cost - base_row.cost, 0.0),
            "settleAmount": max(row.settle_amount - base_row.settle_amount, 0.0),
            "settleOrderCount": max(
                row.settle_order_count - base_row.settle_order_count, 0.0
            ),
            "gmv": max(row.gmv - base_row.gmv, 0.0),
            "refundAmount": max(row.refund_amount - base_row.refund_amount, 0.0),
        }
    result["materialCount"] = len(result["materials"])
    return result


__all__ = [
    "SAMPLE_INTERVAL_SECONDS",
    "capture",
    "window_delta",
    "latest_capture",
    "last_capture_at",
]
