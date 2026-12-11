"""商品维度 / 计划-商品-素材归属 / 素材日消耗拆分 的手工同步入口。

用法（在项目根目录）：
  .\\backend\\.venv\\Scripts\\python.exe backend\\scripts\\product_catalog_sync.py --days 3
  .\\backend\\.venv\\Scripts\\python.exe backend\\scripts\\product_catalog_sync.py --date 2026-12-01
  .\\backend\\.venv\\Scripts\\python.exe backend\\scripts\\product_catalog_sync.py --days 1 --account 1721805372122123

默认：商品库 + 计划关系 + 最近 3 天素材日报（含当天）。
"""
import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db.init_db import create_schema  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services import product_catalog_service as pcs  # noqa: E402


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def main() -> int:
    parser = argparse.ArgumentParser(description="商品维度与素材归属同步")
    parser.add_argument("--date", help="只同步指定日期的素材日报（YYYY-MM-DD）")
    parser.add_argument("--days", type=int, default=3, help="素材日报回溯天数，含当天，默认 3")
    parser.add_argument("--account", action="append", help="只处理指定 advertiser_id，可重复")
    parser.add_argument("--skip-products", action="store_true", help="跳过商品维度库")
    parser.add_argument("--skip-relations", action="store_true", help="跳过计划-商品-素材关系")
    parser.add_argument("--skip-material", action="store_true", help="跳过素材日消耗")
    args = parser.parse_args()

    create_schema()

    if args.date:
        start = end = _parse_date(args.date)
    else:
        days = max(1, min(int(args.days), 180))
        end = date.today()
        start = end - timedelta(days=days - 1)

    with SessionLocal() as db:
        result = pcs.sync_range(
            db,
            start,
            end,
            advertiser_ids=args.account,
            include_products=not args.skip_products,
            include_relations=not args.skip_relations,
            include_material=not args.skip_material,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
