"""千川后台「整体成交金额」人工录入与对账。

后台整体成交 = 毛成交 − 异常交易剔除（≤60s 退款、同日异常关单、凑单 ≤60s）。
开放接口没有异常交易剔除字段，因此按账户 + 起止日期人工录入页面值，
再由商品库汇总计算剔除额。
"""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import ManualBackendOverall


def list_entries(
    db: Session,
    advertiser_ids: list[str],
    start_date: date,
    end_date: date,
) -> list[ManualBackendOverall]:
    if not advertiser_ids:
        return []
    return list(
        db.scalars(
            select(ManualBackendOverall)
            .where(
                ManualBackendOverall.advertiser_id.in_(advertiser_ids),
                ManualBackendOverall.start_date == start_date,
                ManualBackendOverall.end_date == end_date,
            )
            .order_by(ManualBackendOverall.advertiser_id)
        ).all()
    )


def upsert_entry(
    db: Session,
    advertiser_id: str,
    start_date: date,
    end_date: date,
    overall_gmv: float,
    note: str = "",
) -> ManualBackendOverall:
    entry = db.scalars(
        select(ManualBackendOverall).where(
            ManualBackendOverall.advertiser_id == advertiser_id,
            ManualBackendOverall.start_date == start_date,
            ManualBackendOverall.end_date == end_date,
        )
    ).first()
    if entry is None:
        entry = ManualBackendOverall(
            advertiser_id=advertiser_id,
            start_date=start_date,
            end_date=end_date,
            overall_gmv=overall_gmv,
            note=note,
        )
        db.add(entry)
    else:
        entry.overall_gmv = overall_gmv
        entry.note = note
    db.commit()
    db.refresh(entry)
    return entry


def delete_entry(db: Session, entry_id: int, advertiser_ids: list[str]) -> bool:
    entry = db.scalars(
        select(ManualBackendOverall).where(
            ManualBackendOverall.id == entry_id,
            ManualBackendOverall.advertiser_id.in_(advertiser_ids),
        )
    ).first()
    if entry is None:
        return False
    db.delete(entry)
    db.commit()
    return True


def summarize(
    db: Session,
    advertiser_ids: list[str],
    start_date: date,
    end_date: date,
    gross_gmv: float,
) -> dict:
    entries = list_entries(db, advertiser_ids, start_date, end_date)
    by_adv = {str(entry.advertiser_id): entry for entry in entries}
    missing = [adv for adv in advertiser_ids if adv not in by_adv]
    complete = bool(advertiser_ids) and not missing
    backend_gmv = (
        round(sum(float(entry.overall_gmv) for entry in entries), 2) if complete else None
    )
    return {
        "entries": [
            {
                "id": entry.id,
                "advertiserId": str(entry.advertiser_id),
                "startDate": entry.start_date.isoformat(),
                "endDate": entry.end_date.isoformat(),
                "overallGmv": round(float(entry.overall_gmv), 2),
                "note": entry.note or "",
                "updatedAt": entry.updated_at.isoformat() if entry.updated_at else None,
            }
            for entry in entries
        ],
        "backendOverallGmv": backend_gmv,
        "abnormalExclusion": (
            round(float(gross_gmv) - backend_gmv, 2) if backend_gmv is not None else None
        ),
        "complete": complete,
        "missingAdvertiserIds": missing,
    }
