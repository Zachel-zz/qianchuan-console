"""指标同步：拉取 → 归一化 → 幂等写入 → 回写账户同步状态。

幂等由 metric_points 的唯一键保证：
同一账户/维度/口径(promotion_scope)/粒度/日期/小时重复写入只更新不新增。
数据源能力决定粒度：全域推广报表只有日粒度（supports_hourly=False）。
"""
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.advertising import Advertiser
from app.models.metrics import MetricPoint, SyncRun
from app.services import live_status_service

_METRIC_FIELDS = (
    "cost",
    "revenue",
    "order_count",
    "settle_amount",
    "settle_order_count",
    "refund_amount",
    "refund_order_count",
    "refund_rate",
    "real_settle_amount",
    "roi",
    "pay_roi",
    "click_count",
    "show_count",
    "convert_count",
)


def _row_to_dict(advertiser_id: str, dimension: str, row, granularity: str, stat_date: date, source: str):
    return {
        "advertiser_id": advertiser_id,
        "dimension_type": dimension,
        "dimension_id": row.dimension_id or "",
        "source": source,
        "metric_scope": "ad_attributed",
        "promotion_scope": row.promotion_scope,
        "granularity": granularity,
        "stat_date": stat_date,
        "stat_hour": row.stat_hour if granularity == "hour" else 0,
        "cost": round(row.cost, 2),
        "revenue": round(row.revenue, 2) if row.revenue is not None else None,
        "order_count": row.order_count,
        "settle_amount": round(row.settle_amount, 2) if row.settle_amount is not None else None,
        "settle_order_count": row.settle_order_count,
        "refund_amount": round(row.refund_amount, 2) if row.refund_amount is not None else None,
        "refund_order_count": row.refund_order_count,
        "refund_rate": round(row.refund_rate, 2) if row.refund_rate is not None else None,
        "real_settle_amount": (
            round(row.real_settle_amount, 2) if row.real_settle_amount is not None else None
        ),
        "click_count": row.click_count,
        "show_count": row.show_count,
        "convert_count": row.convert_count,
        "roi": round(row.roi, 4) if row.roi is not None else None,
        "pay_roi": round(row.pay_roi, 4) if row.pay_roi is not None else None,
        "updated_at": utcnow(),
    }


def upsert_metric_points(db, rows: list[dict]) -> int:
    if not rows:
        return 0
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    insert_stmt = pg_insert if dialect == "postgresql" else sqlite_insert
    key_columns = (
        "advertiser_id",
        "dimension_type",
        "dimension_id",
        "source",
        "metric_scope",
        "promotion_scope",
        "granularity",
        "stat_date",
        "stat_hour",
    )
    total = 0
    for start in range(0, len(rows), 500):
        chunk = rows[start : start + 500]
        stmt = insert_stmt(MetricPoint).values(chunk)
        stmt = stmt.on_conflict_do_update(
            index_elements=list(key_columns),
            set_={field: getattr(stmt.excluded, field) for field in _METRIC_FIELDS + ("updated_at",)},
        )
        db.execute(stmt)
        total += len(chunk)
    db.commit()
    return total


def _aggregate_daily(hourly_rows, dimension: str, stat_date: date, advertiser_id: str, source: str):
    buckets: dict[tuple[str, str], dict] = {}
    for row in hourly_rows:
        key = (row.dimension_id or "", row.promotion_scope)
        bucket = buckets.setdefault(
            key,
            {
                "advertiser_id": advertiser_id,
                "dimension_type": dimension,
                "dimension_id": key[0],
                "source": source,
                "metric_scope": "ad_attributed",
                "promotion_scope": key[1],
                "granularity": "day",
                "stat_date": stat_date,
                "stat_hour": 0,
                "cost": 0.0,
                "revenue": 0.0,
                "order_count": 0,
                "settle_amount": 0.0,
                "settle_order_count": 0,
                "refund_amount": 0.0,
                "refund_order_count": 0,
                "click_count": 0,
                "show_count": 0,
                "convert_count": 0,
                "updated_at": utcnow(),
            },
        )
        bucket["cost"] += row.cost
        if row.revenue is not None:
            bucket["revenue"] = (bucket["revenue"] or 0) + row.revenue
        else:
            bucket["revenue"] = None
        bucket["order_count"] += row.order_count
        if row.settle_amount is not None:
            bucket["settle_amount"] = (bucket["settle_amount"] or 0) + row.settle_amount
        else:
            bucket["settle_amount"] = None
        bucket["settle_order_count"] += row.settle_order_count
        if row.refund_amount is not None:
            bucket["refund_amount"] = (bucket["refund_amount"] or 0) + row.refund_amount
        else:
            bucket["refund_amount"] = None
        bucket["refund_order_count"] += row.refund_order_count
        bucket["click_count"] += row.click_count
        bucket["show_count"] += row.show_count
        bucket["convert_count"] += row.convert_count
    for bucket in buckets.values():
        bucket["cost"] = round(bucket["cost"], 2)
        if bucket["revenue"] is not None:
            bucket["revenue"] = round(bucket["revenue"], 2)
        if bucket["settle_amount"] is not None:
            bucket["settle_amount"] = round(bucket["settle_amount"], 2)
        if bucket["refund_amount"] is not None:
            bucket["refund_amount"] = round(bucket["refund_amount"], 2)
        bucket["roi"] = (
            round(bucket["settle_amount"] / bucket["cost"], 4)
            if bucket["settle_amount"] is not None and bucket["cost"] > 0
            else None
        )
        bucket["pay_roi"] = (
            round(bucket["revenue"] / bucket["cost"], 4)
            if bucket["revenue"] is not None and bucket["cost"] > 0
            else None
        )
        bucket["refund_rate"] = (
            round(bucket["refund_amount"] / bucket["revenue"] * 100, 2)
            if bucket["refund_amount"] is not None and bucket["revenue"]
            else None
        )
        bucket["real_settle_amount"] = None
    return list(buckets.values())


def sync_account(db, account: Advertiser, stat_date: date, source=None) -> dict:
    """同步单个账户：账户/计划/素材三个维度，粒度由数据源能力决定。"""
    source = source or get_metrics_source(db)
    granularity = "hour" if getattr(source, "supports_hourly", True) else "day"
    run = SyncRun(
        source=source.name,
        granularity=granularity,
        stat_date=stat_date,
        advertiser_id=account.advertiser_id,
        status="running",
    )
    db.add(run)
    db.commit()

    total_rows = 0
    final_status = SourceStatus.OK
    message = ""
    try:
        for dimension in ("account", "plan", "creative"):
            result = source.fetch_metrics(account.advertiser_id, stat_date, granularity, dimension)
            is_account_dim = dimension == "account"

            if result.status in (SourceStatus.PERMISSION_DENIED, SourceStatus.ERROR):
                if is_account_dim:
                    final_status = result.status
                    message = result.message or "数据源异常"
                    break
                # 计划/素材维度失败不影响账户级状态
                message = message or (result.message or "")
                continue
            if result.status == SourceStatus.ZERO_COST:
                if is_account_dim:
                    final_status = SourceStatus.ZERO_COST
                    message = result.message
                    break
                continue
            if result.status == SourceStatus.EMPTY or not result.rows:
                if is_account_dim:
                    final_status = SourceStatus.EMPTY
                    message = result.message or "当日无投放数据"
                continue

            rows = result.rows
            if granularity == "hour":
                payload = [
                    _row_to_dict(account.advertiser_id, dimension, row, "hour", stat_date, source.platform)
                    for row in rows
                ]
                payload += _aggregate_daily(rows, dimension, stat_date, account.advertiser_id, source.platform)
            else:
                payload = [
                    _row_to_dict(account.advertiser_id, dimension, row, "day", stat_date, source.platform)
                    for row in rows
                ]
            total_rows += upsert_metric_points(db, payload)

        if final_status == SourceStatus.PERMISSION_DENIED:
            account.auth_status = "pending"
        elif final_status in (SourceStatus.OK, SourceStatus.EMPTY):
            account.auth_status = "authorized"
        account.last_sync_status = final_status
        account.last_sync_at = utcnow()
        account.last_sync_message = message[:255]
        run.status = final_status
        run.row_count = total_rows
        run.message = message[:255]
        run.finished_at = utcnow()
        db.commit()
    except Exception as exc:  # 单账户失败不影响整批
        db.rollback()
        account.last_sync_status = SourceStatus.ERROR
        account.last_sync_at = utcnow()
        account.last_sync_message = f"同步失败: {exc}"[:255]
        run = SyncRun(
            source=source.name,
            granularity=granularity,
            stat_date=stat_date,
            advertiser_id=account.advertiser_id,
            status=SourceStatus.ERROR,
            message=str(exc)[:255],
            finished_at=utcnow(),
        )
        db.add(run)
        db.commit()
        final_status = SourceStatus.ERROR
        message = str(exc)

    return {
        "advertiserId": account.advertiser_id,
        "status": final_status,
        "rows": total_rows,
        "message": message,
    }


def sync_date(db, stat_date: date, advertiser_ids: list[str] | None = None) -> dict:
    query = select(Advertiser)
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = db.scalars(query.order_by(Advertiser.id)).all()
    source = get_metrics_source(db)
    results = [sync_account(db, account, stat_date, source) for account in accounts]
    return {
        "date": stat_date.isoformat(),
        "source": source.name,
        "accounts": results,
        "summary": {
            "total": len(results),
            "ok": sum(1 for item in results if item["status"] == SourceStatus.OK),
            "empty": sum(1 for item in results if item["status"] == SourceStatus.EMPTY),
            "zeroCost": sum(1 for item in results if item["status"] == SourceStatus.ZERO_COST),
            "permissionDenied": sum(
                1 for item in results if item["status"] == SourceStatus.PERMISSION_DENIED
            ),
            "error": sum(1 for item in results if item["status"] == SourceStatus.ERROR),
        },
    }


def sync_recent_days(db, days: int = 7) -> dict:
    today = date.today()
    summaries = []
    for offset in range(days - 1, -1, -1):
        summaries.append(sync_date(db, today - timedelta(days=offset)))
    return {"days": days, "results": summaries}


def today_has_synced(db) -> bool:
    today = date.today()
    runs = db.scalars(
        select(SyncRun).where(SyncRun.stat_date == today, SyncRun.status != "permission_denied")
    ).first()
    return runs is not None


# 投放状态刷新间隔：常规 5 分钟检查一次即可（只为发现新开播），报表拉取由轮询服务调度
DELIVERY_STATUS_TTL_SECONDS = 300


def _apply_delivery_status(account: Advertiser, data: dict) -> None:
    """把 uni_promotion/list 的官方字段原样落到账户上，不做任何开播推断。"""
    account.delivery_status = str(data.get("status") or "")
    account.delivery_opt_status = str(data.get("opt_status") or "")
    account.delivery_plan_id = str(data.get("plan_id") or "")
    account.delivery_plan_name = str(data.get("plan_name") or "")[:200]
    budget = data.get("budget")
    roi_goal = data.get("roi_goal")
    account.delivery_plan_budget = float(budget) if budget is not None else None
    account.delivery_plan_roi_goal = float(roi_goal) if roi_goal is not None else None
    account.delivery_anchor_name = str(data.get("anchor_name") or "")[:128]
    account.delivery_anchor_avatar = str(data.get("anchor_avatar") or "")[:512]
    account.delivery_modify_time = str(data.get("modify_time") or "")[:32]
    account.delivery_synced_at = utcnow()
    account.delivery_error = ""


def refresh_delivery_status(
    db,
    advertiser_ids: list[str] | None = None,
    max_age_seconds: int = DELIVERY_STATUS_TTL_SECONDS,
    force: bool = False,
    source=None,
) -> dict:
    """按 TTL 刷新账户「投放状态」。

    失败时保留上一次成功状态，只记录 delivery_error，避免把「拉取失败」误显示成「无状态」。
    """
    query = select(Advertiser)
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = db.scalars(query.order_by(Advertiser.id)).all()
    if not accounts:
        return {"refreshed": 0, "skipped": 0, "failed": 0}

    now = utcnow()
    pending = [
        account
        for account in accounts
        if force
        or account.delivery_synced_at is None
        or (now - account.delivery_synced_at).total_seconds() >= max_age_seconds
    ]
    if not pending:
        return {"refreshed": 0, "skipped": len(accounts), "failed": 0}

    source = source or get_metrics_source(db)
    refreshed = 0
    failed = 0
    for account in pending:
        try:
            result = source.fetch_delivery_status(account.advertiser_id)
        except Exception as exc:  # 单个账户失败不影响其它账户
            account.delivery_error = f"投放状态拉取失败: {exc}"[:255]
            account.delivery_synced_at = utcnow()
            failed += 1
            continue

        data = result.get("data") or {}
        if result.get("status") == SourceStatus.OK and data:
            _apply_delivery_status(account, data)
            refreshed += 1
        else:
            # 保留上次成功状态，只把失败原因记下来
            account.delivery_error = (result.get("message") or "投放状态不可用")[:255]
            account.delivery_synced_at = utcnow()
            failed += 1
    db.commit()
    return {"refreshed": refreshed, "skipped": len(accounts) - len(pending), "failed": failed}


# 余额刷新分档：在播账户 5 分钟一拉，未播账户 10 分钟一拉。
# 未播从 1 小时收紧到 10 分钟：充值后前端分钟级轮询能在 10 分钟内自动消掉误报。
BALANCE_LIVE_TTL_SECONDS = 300
BALANCE_IDLE_TTL_SECONDS = 600


def refresh_balances(
    db,
    advertiser_ids: list[str] | None = None,
    force: bool = False,
    source=None,
) -> dict:
    """按账户直播状态分档刷新余额（qianchuan/account/balance/get）。

    在播（live_status_service 口径：最后一条状态事件为 DELIVERY_OK）→ 5 分钟一次；
    未播 → 1 小时一次；force=True（手动刷新）跳过闸门。
    失败时保留上一次成功余额，只写 balance_error，避免把「拉取失败」显示成 0 元。
    """
    query = select(Advertiser)
    if advertiser_ids:
        query = query.where(Advertiser.advertiser_id.in_(advertiser_ids))
    accounts = db.scalars(query.order_by(Advertiser.id)).all()
    if not accounts:
        return {"refreshed": 0, "skipped": 0, "failed": 0}

    now = utcnow()
    live_ids: set[str] = set()
    live_loaded = False
    pending = []
    for account in accounts:
        if force or account.balance_synced_at is None:
            pending.append(account)
            continue
        age = (now - account.balance_synced_at).total_seconds()
        if age < BALANCE_LIVE_TTL_SECONDS:
            continue
        if age >= BALANCE_IDLE_TTL_SECONDS:
            pending.append(account)
            continue
        # 卡在 5 分钟~1 小时之间：只有正在播的账户才值得再拉一次
        if not live_loaded:
            live_ids = live_status_service.live_account_ids(
                db, [item.advertiser_id for item in accounts]
            )
            live_loaded = True
        if account.advertiser_id in live_ids:
            pending.append(account)
    if not pending:
        return {"refreshed": 0, "skipped": len(accounts), "failed": 0}

    source = source or get_metrics_source(db)
    refreshed = 0
    failed = 0
    for account in pending:
        if not hasattr(source, "fetch_balance"):
            # mock 源不提供余额，保持原值
            continue
        try:
            result = source.fetch_balance(account.advertiser_id)
        except Exception as exc:  # 单个账户失败不影响其它账户
            account.balance_error = f"余额拉取失败: {exc}"[:255]
            account.balance_synced_at = utcnow()
            failed += 1
            continue

        data = result.get("data") or {}
        if result.get("status") == SourceStatus.OK and data:
            account.balance = float(data.get("balance"))
            account.balance_error = ""
            refreshed += 1
        else:
            account.balance_error = (result.get("message") or "余额不可用")[:255]
            failed += 1
        account.balance_synced_at = utcnow()
    db.commit()
    return {"refreshed": refreshed, "skipped": len(accounts) - len(pending), "failed": failed}


__all__ = [
    "sync_account",
    "sync_date",
    "sync_recent_days",
    "upsert_metric_points",
    "today_has_synced",
    "refresh_delivery_status",
    "refresh_balances",
    "DELIVERY_STATUS_TTL_SECONDS",
    "BALANCE_LIVE_TTL_SECONDS",
    "BALANCE_IDLE_TTL_SECONDS",
]
