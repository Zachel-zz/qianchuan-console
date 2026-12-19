"""全域报表分区日冷备（P1-4）：同步任务 + 回溯查询。

背景：切乘方后默认分区是 OVER_ALL_DATA，升级前的「全域期间」历史（UNI_DATA）
不再出现在默认合计里。下线旧口径前必须先把这段历史按日冻结，否则事后无法回溯
某一天的原始值，也无法和旧报表对账。

三条硬约束：
1. 只写不读：本服务只写 fact_report_period_daily，绝不把结果并入首页/看板/
   素材榜的默认合计（那些仍走 MetricPoint 与实时接口的 OVER_ALL_DATA 分区）；
2. C-2（全域期间截止日）未定：不设默认分区、不猜历史窗口，同步区间必须显式传入；
3. 分区筛选必须显式 data_period，未传直接 400 并回可选值，禁止静默回落默认分区。
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.models.metrics import FactReportPeriodDaily, SyncRun
from app.models.rbac import User
from app.services.audit_service import write_audit

# 报表分区取值与含义（与 core/config.report_data_period 注释、千川 data/get 的 data_period 对齐）
DATA_PERIOD_LABELS = {
    "OVER_ALL_DATA": "乘方期间（升级后当前口径）",
    "UNI_DATA": "全域期间（升级前历史）",
    "ALL_DATA": "两阶段合并（ROI 无业务意义，仅对账用）",
}
ALLOWED_DATA_PERIODS = tuple(DATA_PERIOD_LABELS)
# 冷备只冻结升级前的全域历史；乘方期间仍由实时接口负责
COLD_BACKUP_DATA_PERIOD = "UNI_DATA"
# 单次同步最多回溯天数：避免一次把历史全量打满平台频控
MAX_SYNC_DAYS = 31
COLD_BACKUP_SCOPES = ("live", "product")
SCOPE_LABELS = {"live": "直播全域", "product": "商品全域"}


class ReportPeriodError(ValueError):
    """业务校验失败：接口层转 400/409。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def options() -> dict:
    """可选分区字典。

    C-2 未定：这里刻意不给 default，前端必须让用户显式选择分区。
    """
    return {
        "options": [
            {
                "value": value,
                "label": label,
                "coldBackup": value == COLD_BACKUP_DATA_PERIOD,
            }
            for value, label in DATA_PERIOD_LABELS.items()
        ],
        "allowedValues": list(ALLOWED_DATA_PERIODS),
        # 不提供默认值：分区影响口径，必须用户显式选择
        "default": None,
        "requiresExplicit": True,
        "coldBackupDataPeriod": COLD_BACKUP_DATA_PERIOD,
        "maxSyncDays": MAX_SYNC_DAYS,
        "notice": "全域期间（UNI_DATA）为历史冷备分区，只用于回溯，不参与首页/看板默认合计",
    }


def require_data_period(value: str) -> str:
    """分区参数校验：未传或传错一律 400，并把可选值写进提示。"""
    period = str(value or "").strip()
    if not period:
        raise ReportPeriodError(
            "必须显式指定 data_period（C-2 未定，不设默认分区）。可选值："
            + "、".join(f"{item}（{DATA_PERIOD_LABELS[item]}）" for item in ALLOWED_DATA_PERIODS)
        )
    if period not in DATA_PERIOD_LABELS:
        raise ReportPeriodError(
            f"不支持的 data_period：{period}。可选值：" + "、".join(ALLOWED_DATA_PERIODS)
        )
    return period


def _iter_days(start_date: date, end_date: date):
    cursor = start_date
    while cursor <= end_date:
        yield cursor
        cursor += timedelta(days=1)


def _upsert_day(db: Session, advertiser_id: str, stat_date: date, scope: str, data: dict) -> FactReportPeriodDaily:
    row = db.scalars(
        select(FactReportPeriodDaily).where(
            FactReportPeriodDaily.advertiser_id == advertiser_id,
            FactReportPeriodDaily.stat_date == stat_date,
            FactReportPeriodDaily.promotion_scope == scope,
            FactReportPeriodDaily.data_period == COLD_BACKUP_DATA_PERIOD,
        )
    ).first()
    if row is None:
        row = FactReportPeriodDaily(
            advertiser_id=advertiser_id,
            stat_date=stat_date,
            promotion_scope=scope,
            data_period=COLD_BACKUP_DATA_PERIOD,
            data_topic="OVERALL_ROI_LIVE_AWEME" if scope == "live" else "OVERALL_ROI_PRODUCT_PROJECT",
        )
        db.add(row)
    row.cost = float(data.get("cost") or 0)
    row.revenue = data.get("revenue")
    row.order_count = int(data.get("orders") or 0)
    row.settle_amount = data.get("settleAmount")
    row.settle_order_count = int(data.get("settleOrders") or 0)
    row.refund_amount = data.get("refundAmount")
    row.refund_order_count = int(data.get("refundOrders") or 0)
    row.roi = data.get("roi")
    row.metrics_json = json.dumps(data, ensure_ascii=False, default=str)
    row.source = "sync"
    row.captured_at = utcnow()
    return row


def sync_history(
    db: Session,
    advertiser_ids: list[str],
    start_date: date,
    end_date: date,
    user: User | None = None,
    ip: str = "",
) -> dict:
    """按日冻结历史全域分区数据（只写不读）。

    逐账户 × 逐日 × 直播/商品两个口径调用 data/get，
    data_period 固定 UNI_DATA，显式覆盖 settings.report_data_period。
    """
    if not advertiser_ids:
        raise ReportPeriodError("没有可同步的账户")
    if start_date > end_date:
        raise ReportPeriodError("开始日期不能晚于结束日期")
    span = (end_date - start_date).days + 1
    if span > MAX_SYNC_DAYS:
        raise ReportPeriodError(f"单次最多同步 {MAX_SYNC_DAYS} 天（本次 {span} 天），请分段执行")
    if settings.data_source.lower() != "qianchuan":
        raise ReportPeriodError("当前为 mock 数据源，历史冷备同步只能在真实数据源下执行", 409)

    source = get_metrics_source(db)
    if not hasattr(source, "fetch_scope_summary"):
        raise ReportPeriodError("当前数据源不支持按分区取数，无法同步历史冷备", 409)

    started = utcnow()
    written = 0
    empty = 0
    errors: list[str] = []
    for advertiser_id in advertiser_ids:
        for stat_date in _iter_days(start_date, end_date):
            for scope in COLD_BACKUP_SCOPES:
                result = source.fetch_scope_summary(
                    advertiser_id, stat_date, stat_date, COLD_BACKUP_DATA_PERIOD, scope
                )
                status = result.get("status")
                if status == SourceStatus.EMPTY:
                    empty += 1
                    continue
                if status != SourceStatus.OK:
                    errors.append(
                        f"{advertiser_id} {stat_date.isoformat()} {SCOPE_LABELS[scope]}："
                        f"{result.get('message') or '取数失败'}"
                    )
                    continue
                _upsert_day(db, advertiser_id, stat_date, scope, result.get("data") or {})
                written += 1
    db.commit()

    # 一轮同步只写一条 SyncRun + 一条审计，便于运维核对「哪天同步过、成功多少行」
    db.add(
        SyncRun(
            source="qianchuan",
            granularity="day",
            stat_date=start_date,
            advertiser_id=",".join(advertiser_ids)[:32],
            status="ok" if not errors else "partial",
            row_count=written,
            message=(f"{start_date}~{end_date} 分区 {COLD_BACKUP_DATA_PERIOD}；"
                     f"失败 {len(errors)} 项")[:255],
            started_at=started,
            finished_at=utcnow(),
        )
    )
    write_audit(
        db,
        user,
        "system:report_period_sync",
        "fact_report_period_daily",
        COLD_BACKUP_DATA_PERIOD,
        {
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
            "advertisers": advertiser_ids,
            "written": written,
            "empty": empty,
            "errors": errors[:5],
        },
        result="success" if not errors else "partial",
        ip=ip,
        commit=False,
    )
    db.commit()

    return {
        "dataPeriod": COLD_BACKUP_DATA_PERIOD,
        "dataPeriodLabel": DATA_PERIOD_LABELS[COLD_BACKUP_DATA_PERIOD],
        "startDate": start_date.isoformat(),
        "endDate": end_date.isoformat(),
        "advertisers": len(advertiser_ids),
        "days": span,
        "written": written,
        "empty": empty,
        "errorCount": len(errors),
        "errors": errors[:20],
        "onlyWrite": True,
    }


def _sum_or_none(values: list[float | None]) -> float | None:
    """合计口径：全部缺失返回 None，绝不把「没数据」显示成 0。"""
    present = [float(item) for item in values if item is not None]
    return round(sum(present), 2) if present else None


def query(
    db: Session,
    data_period: str,
    start_date: date,
    end_date: date,
    advertiser_id: str = "",
    promotion_scope: str = "",
) -> dict:
    """回溯某分区某日/某区间的冷备数据。

    data_period 必须显式传入（C-2 未定，不设默认分区）；
    返回体固定回显分区，并声明默认合计不含全域期间。
    """
    period = require_data_period(data_period)
    if start_date > end_date:
        raise ReportPeriodError("开始日期不能晚于结束日期")
    scope = str(promotion_scope or "").strip()
    if scope and scope not in COLD_BACKUP_SCOPES:
        raise ReportPeriodError("promotion_scope 只支持 live / product")

    conditions = [
        FactReportPeriodDaily.data_period == period,
        FactReportPeriodDaily.stat_date >= start_date,
        FactReportPeriodDaily.stat_date <= end_date,
    ]
    if advertiser_id:
        conditions.append(FactReportPeriodDaily.advertiser_id == advertiser_id)
    if scope:
        conditions.append(FactReportPeriodDaily.promotion_scope == scope)

    rows = db.scalars(
        select(FactReportPeriodDaily)
        .where(*conditions)
        .order_by(FactReportPeriodDaily.stat_date, FactReportPeriodDaily.advertiser_id)
    ).all()

    cost_total = _sum_or_none([row.cost for row in rows])
    settle_total = _sum_or_none([row.settle_amount for row in rows])
    totals = {
        "cost": cost_total,
        "revenue": _sum_or_none([row.revenue for row in rows]),
        "orders": sum(int(row.order_count or 0) for row in rows),
        "settleAmount": settle_total,
        "settleOrders": sum(int(row.settle_order_count or 0) for row in rows),
        "refundAmount": _sum_or_none([row.refund_amount for row in rows]),
        "refundOrders": sum(int(row.refund_order_count or 0) for row in rows),
        # 日 ROI 不可相加：按区间消耗/净成交重算
        "roi": round(settle_total / cost_total, 4)
        if settle_total is not None and cost_total
        else None,
    }

    return {
        "dataPeriod": period,
        "dataPeriodLabel": DATA_PERIOD_LABELS[period],
        "isColdBackup": period == COLD_BACKUP_DATA_PERIOD,
        "startDate": start_date.isoformat(),
        "endDate": end_date.isoformat(),
        "advertiserId": advertiser_id,
        "promotionScope": scope,
        "rowCount": len(rows),
        "items": [
            {
                "advertiserId": row.advertiser_id,
                "statDate": row.stat_date.isoformat(),
                "promotionScope": row.promotion_scope,
                "promotionScopeLabel": SCOPE_LABELS.get(row.promotion_scope, row.promotion_scope),
                "dataTopic": row.data_topic,
                "cost": float(row.cost or 0),
                "revenue": row.revenue,
                "orders": row.order_count,
                "settleAmount": row.settle_amount,
                "settleOrders": row.settle_order_count,
                "refundAmount": row.refund_amount,
                "refundOrders": row.refund_order_count,
                "roi": row.roi,
                "source": row.source,
                "capturedAt": row.captured_at.replace(tzinfo=None).isoformat(timespec="seconds")
                if row.captured_at
                else "",
            }
            for row in rows
        ],
        "totals": totals,
        # 口径声明：默认合计（首页/看板）永远不含全域期间，避免两阶段相加
        "defaultTotalsExclude": True,
        "excludedDataPeriods": [COLD_BACKUP_DATA_PERIOD],
        "defaultDataPeriod": None,
        "notice": (
            "全域期间（UNI_DATA）为冻结的历史分区，仅用于回溯与对账，"
            "不参与首页/看板默认合计（默认口径为 OVER_ALL_DATA）"
        ),
    }


def coverage(db: Session, data_period: str) -> dict:
    """冷备覆盖情况：哪些账户、哪些天已经冻结，便于运维判断是否还要补同步。"""
    period = require_data_period(data_period)
    rows = db.execute(
        select(
            FactReportPeriodDaily.advertiser_id,
            func.min(FactReportPeriodDaily.stat_date),
            func.max(FactReportPeriodDaily.stat_date),
            func.count(),
        )
        .where(FactReportPeriodDaily.data_period == period)
        .group_by(FactReportPeriodDaily.advertiser_id)
    ).all()
    return {
        "dataPeriod": period,
        "dataPeriodLabel": DATA_PERIOD_LABELS[period],
        "advertisers": [
            {
                "advertiserId": item[0],
                "firstDate": item[1].isoformat() if item[1] else "",
                "lastDate": item[2].isoformat() if item[2] else "",
                "rows": int(item[3]),
            }
            for item in rows
        ],
    }
