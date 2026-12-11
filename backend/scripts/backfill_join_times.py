"""用千川报表的素材创建时间回填历史素材的 plan_joined_at（只补 NULL）。

创建时间不等于真实加入计划时间，仅作近似；已有观测值的行不会被覆盖。
用法：.venv\\Scripts\\python.exe scripts\\backfill_join_times.py [advertiser_id ...]
"""
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.services import material_pool_service as mps


def main() -> None:
    db = SessionLocal()
    try:
        ids = [
            str(item)
            for item in db.scalars(
                select(Advertiser.advertiser_id).where(Advertiser.status == "active")
            ).all()
        ]
        total_filled = 0
        total_remaining = 0
        for advertiser_id in ids:
            result = mps.backfill_join_times(db, advertiser_id)
            db.commit()
            total_filled += result["filled"]
            total_remaining += result["remaining"]
            print(
                f"{advertiser_id} join_unknown={result['unknown']} join_filled={result['filled']} "
                f"join_remaining={result['remaining']} created_unknown={result['createdUnknown']} "
                f"created_filled={result['createdFilled']} created_remaining={result['createdRemaining']} "
                f"errors={result['errors']}"
            )
        print(f"done filled={total_filled} remaining={total_remaining}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
