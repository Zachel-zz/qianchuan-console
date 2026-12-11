"""读接口统一新鲜度契约。

页面读路径只查本地库，响应统一附带：
- asOf：本地数据最后写入时间（UTC，naive ISO）
- dataStatus：fresh（新鲜）/ stale（过期）/ empty（无数据）
- staleSeconds：距 asOf 的秒数

只做展示元数据，不参与任何指标计算。
"""
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.models.advertising import Advertiser
from app.models.catalog import FactMaterialDaily, FactPlanProductDaily
from app.models.metrics import MetricPoint

FRESH = "fresh"
STALE = "stale"
EMPTY = "empty"


def _fresh_seconds() -> int:
    return int(getattr(settings, "qc_read_fresh_seconds", 900) or 900)


def _stale_seconds() -> int:
    return max(_fresh_seconds(), int(getattr(settings, "qc_read_stale_seconds", 3600) or 3600))


def read_meta(
    as_of: datetime | None,
    has_data: bool = True,
    now: datetime | None = None,
) -> dict:
    """生成读响应元数据；as_of 为空时不冒充最新。"""
    now = now or utcnow()
    if as_of is None:
        return {
            "asOf": None,
            "dataStatus": STALE if has_data else EMPTY,
            "staleSeconds": None,
        }
    age = max(int((now - as_of).total_seconds()), 0)
    if not has_data:
        status = EMPTY
    elif age <= _fresh_seconds():
        status = FRESH
    else:
        status = STALE
    return {
        "asOf": as_of.isoformat(timespec="seconds"),
        "dataStatus": status,
        "staleSeconds": age,
    }


def catalog_as_of(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
    domain: str,
) -> datetime | None:
    """商品库/素材库：对应事实表在所选日期区间内的最后写入时间。"""
    if not advertiser_ids:
        return None
    model = FactMaterialDaily if domain == "material" else FactPlanProductDaily
    return db.scalar(
        select(func.max(model.updated_at)).where(
            model.advertiser_id.in_(advertiser_ids),
            model.stat_date >= begin,
            model.stat_date <= finish,
        )
    )


def metrics_as_of(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
) -> datetime | None:
    """经营分析：账户/计划/素材指标事实表在区间内的最后写入时间。"""
    if not advertiser_ids:
        return None
    return db.scalar(
        select(func.max(MetricPoint.updated_at)).where(
            MetricPoint.advertiser_id.in_(advertiser_ids),
            MetricPoint.source == "qianchuan",
            MetricPoint.stat_date >= begin,
            MetricPoint.stat_date <= finish,
        )
    )


def account_sync_as_of(db: Session, advertiser_ids: list[str]) -> datetime | None:
    """账户级最后同步时间（状态/余额等非报表数据使用）。"""
    if not advertiser_ids:
        return None
    return db.scalar(
        select(func.max(Advertiser.last_sync_at)).where(
            Advertiser.advertiser_id.in_(advertiser_ids)
        )
    )
