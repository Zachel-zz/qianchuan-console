"""千川后台导出基准（商品级 / 计划级）导入与接口差额核对。

背景：后台页面导出的成交/净成交与开放接口存在稳定差额（10-29、11-02、
11-20~24 等，见 .trae/rules/evidence.md）。用户口径按数据时效分档：
- 0~10 天（含当天）：展示接口最新值，导出基准不覆盖，刷新后页面跟着变；
- 11~50 天：展示后台导出基准，每天用接口值比对，差额 = 接口 − 后台导出；
- 50 天以前：固定导出、不比对。
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.models.catalog import (
    FactMaterialBaseline,
    FactPlanProductDaily,
    FactProductBaseline,
)

logger = logging.getLogger(__name__)

METRIC_FIELDS = (
    "cost",
    "gmv",
    "order_count",
    "settle_amount",
    "settle_order_count",
    "refund_amount",
    "refund_order_count",
)

# 展示分档：0~10 天接口优先；11~50 天后台导出优先；50 天以前固定导出。
FRESH_DAYS = 10
DYNAMIC_DAYS = 50

_BEIJING = timezone(timedelta(hours=8))


def beijing_today() -> date:
    return datetime.now(_BEIJING).date()


def interface_first_date(today: date | None = None) -> date:
    """返回第一条使用接口最新值的日期（含）；早于它的日期使用后台导出基准。"""
    today = today or beijing_today()
    return today - timedelta(days=FRESH_DAYS)


def dynamic_first_date(today: date | None = None) -> date:
    """返回差额比对的起始日期（含）；早于它的日期固定导出、不比对。"""
    today = today or beijing_today()
    return today - timedelta(days=DYNAMIC_DAYS)


def date_band(stat_date: date, today: date | None = None) -> str:
    """fresh=0~10 天接口优先；dynamic=11~50 天导出优先并比对；fixed=50 天以前固定导出。"""
    today = today or beijing_today()
    age = (today - stat_date).days
    if age <= FRESH_DAYS:
        return "fresh"
    if age <= DYNAMIC_DAYS:
        return "dynamic"
    return "fixed"

# 导出列名 → 库字段。商品级与计划级共用金额/订单列；综合成本优先，缺失时用整体消耗。
_COMMON_COLUMNS = {
    "日期": "stat_date",
    "综合成本": "cost",
    "整体成交金额": "gmv",
    "整体成交订单数": "order_count",
    "净成交金额": "settle_amount",
    "净成交订单数": "settle_order_count",
    "1小时内退款金额": "refund_amount",
    "1小时内退款订单数": "refund_order_count",
}
# 全域导出的「综合成本」为占位符「-」，真实消耗在「整体消耗」；仅当综合成本缺失时回落。
_COST_FALLBACK_COLUMN = "整体消耗"
_PRODUCT_ONLY = {"商品ID": "product_id", "商品名称": "product_name"}
_PLAN_ONLY = {"计划ID": "plan_id", "计划名称": "plan_name"}
# 素材级导出：没有计划 ID / 商品 ID；素材导出只有「整体消耗」，没有「综合成本」。
_MATERIAL_COLUMNS = {
    "日期": "stat_date",
    "素材ID": "material_id",
    "素材视频名称": "material_name",
    "素材创建时间": "material_created_at",
    "计划ID": "plan_id",
    "整体成交金额": "gmv",
    "整体成交订单数": "order_count",
    "净成交金额": "settle_amount",
    "净成交订单数": "settle_order_count",
    "1小时内退款金额": "refund_amount",
    "1小时内退款订单数": "refund_order_count",
    "用户实际支付金额": "pay_amount",
    "用户实际支付净成交金额": "pay_settle_amount",
    "智能优惠券金额": "coupon_amount",
    "智能优惠券净成交金额": "coupon_settle_amount",
    "电商平台补贴金额": "subsidy_amount",
    "电商平台补贴净成交金额": "subsidy_settle_amount",
    "整体未完结预售订单预估金额": "presale_amount",
}
MATERIAL_METRIC_FIELDS = (
    "cost",
    "gmv",
    "order_count",
    "settle_amount",
    "settle_order_count",
    "refund_amount",
    "refund_order_count",
    "pay_amount",
    "pay_settle_amount",
    "coupon_amount",
    "coupon_settle_amount",
    "subsidy_amount",
    "subsidy_settle_amount",
    "presale_amount",
)

_DATE_RE = re.compile(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip().strip("'")


def _num(value) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = _text(value).replace(",", "").replace("，", "")
    if text in ("", "-", "--", "—", "/", "全部"):
        return 0.0
    if text.endswith("%"):
        try:
            return float(text[:-1]) / 100
        except ValueError:
            return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    match = _DATE_RE.search(text)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _zeros() -> dict:
    return {field: 0.0 for field in METRIC_FIELDS}


def _add(target: dict, source: dict) -> None:
    for field in METRIC_FIELDS:
        target[field] += float(source.get(field) or 0)


def _has_value(metrics: dict) -> bool:
    return any(abs(float(metrics.get(field) or 0)) > 0.005 for field in METRIC_FIELDS)


def _plan_advertisers(db: Session) -> dict[str, str]:
    rows = db.execute(
        select(FactPlanProductDaily.plan_id, FactPlanProductDaily.advertiser_id)
        .distinct()
        .order_by(FactPlanProductDaily.plan_id)
    ).all()
    mapping: dict[str, str] = {}
    for plan_id, advertiser_id in rows:
        if plan_id and str(plan_id) not in mapping:
            mapping[str(plan_id)] = str(advertiser_id)
    return mapping


def _load_sheet_rows(path: str | Path) -> tuple[str, list[dict], int]:
    """读取导出文件，返回 (层级, 行记录, 跳过行数)。层级取 product / plan / material。"""
    workbook = load_workbook(path, data_only=True, read_only=False)
    try:
        sheet = workbook[workbook.sheetnames[0]]
        header_row = None
        headers: list[str] = []
        for index, values in enumerate(
            sheet.iter_rows(min_row=1, max_row=10, values_only=True), start=1
        ):
            cells = [_text(item) for item in values]
            if "日期" in cells and (
                "素材ID" in cells or "商品ID" in cells or "计划ID" in cells
            ):
                header_row = index
                headers = cells
                break
        if header_row is None:
            raise ValueError(
                "未找到表头：需要包含「日期」以及「素材ID」「商品ID」或「计划ID」"
            )

        if "素材ID" in headers:
            return _load_material_rows(sheet, header_row, headers)

        level = "product" if "商品ID" in headers else "plan"
        column_map = dict(_COMMON_COLUMNS)
        column_map.update(_PRODUCT_ONLY if level == "product" else _PLAN_ONLY)
        index_map = {
            column_map[name]: position
            for position, name in enumerate(headers)
            if name in column_map
        }
        cost_fallback = (
            headers.index(_COST_FALLBACK_COLUMN)
            if _COST_FALLBACK_COLUMN in headers
            else None
        )
        missing = {"stat_date"} - set(index_map)
        if missing:
            raise ValueError("导出文件缺少「日期」列，无法导入")

        records: list[dict] = []
        skipped = 0
        for values in sheet.iter_rows(min_row=header_row + 1, values_only=True):
            if not values or all(item is None or _text(item) == "" for item in values):
                continue
            stat_date = _parse_date(values[index_map["stat_date"]])
            if stat_date is None:
                # 「全部」汇总行、空行不计入
                skipped += 1
                continue
            record = {"stat_date": stat_date, "source_level": level}
            for field, position in index_map.items():
                if field == "stat_date":
                    continue
                if field in ("product_id", "product_name", "plan_id", "plan_name"):
                    record[field] = _text(values[position])
                else:
                    record[field] = _num(values[position])
            # 全域导出「综合成本」为 "-" 时，真实消耗取「整体消耗」，不与其他指标混用。
            if cost_fallback is not None:
                primary = values[index_map["cost"]] if "cost" in index_map else None
                if _text(primary) in ("", "-", "--", "—"):
                    record["cost"] = _num(values[cost_fallback])
            elif "cost" not in index_map:
                record["cost"] = 0.0
            for field in METRIC_FIELDS:
                record.setdefault(field, 0.0)
            if level == "product" and not record.get("product_id"):
                skipped += 1
                continue
            if level == "plan" and not record.get("plan_id"):
                skipped += 1
                continue
            records.append(record)
        return level, records, skipped
    finally:
        workbook.close()


def _load_material_rows(sheet, header_row: int, headers: list[str]) -> tuple[str, list[dict], int]:
    """素材级导出：指标缺列时留 None，不用 0 或其他列顶替。

    素材导出只有「整体消耗」，没有「综合成本」；若文件带综合成本则优先取它。
    """
    index_map = {
        _MATERIAL_COLUMNS[name]: position
        for position, name in enumerate(headers)
        if name in _MATERIAL_COLUMNS
    }
    if "stat_date" not in index_map:
        raise ValueError("导出文件缺少「日期」列，无法导入")
    if "material_id" not in index_map:
        raise ValueError("导出文件缺少「素材ID」列，无法导入")
    if "综合成本" in headers:
        index_map["cost"] = headers.index("综合成本")
    elif _COST_FALLBACK_COLUMN in headers:
        index_map["cost"] = headers.index(_COST_FALLBACK_COLUMN)

    records: list[dict] = []
    skipped = 0
    for values in sheet.iter_rows(min_row=header_row + 1, values_only=True):
        if not values or all(item is None or _text(item) == "" for item in values):
            continue
        stat_date = _parse_date(values[index_map["stat_date"]])
        if stat_date is None:
            # 「全部」汇总行、空行不计入
            skipped += 1
            continue
        material_id = _text(values[index_map["material_id"]])
        if not material_id:
            skipped += 1
            continue
        record = {
            "stat_date": stat_date,
            "material_id": material_id,
            "material_name": _text(values[index_map["material_name"]])
            if "material_name" in index_map
            else "",
            "material_created_at": _text(values[index_map["material_created_at"]])
            if "material_created_at" in index_map
            else "",
            "plan_id": _text(values[index_map["plan_id"]]) if "plan_id" in index_map else "",
        }
        for field in MATERIAL_METRIC_FIELDS:
            position = index_map.get(field)
            if position is None:
                record[field] = None
                continue
            raw = values[position]
            record[field] = None if _text(raw) in ("", "-", "--", "—", "/") else _num(raw)
        records.append(record)
    return "material", records, skipped


def _import_material_rows(
    db: Session,
    records: list[dict],
    skipped: int,
    *,
    advertiser_id: str | None,
    source_file: str,
    source: str,
) -> dict:
    advertiser = str(advertiser_id or "").strip()
    if not advertiser:
        raise ValueError("素材级导出不含计划ID/账户，导入时必须指定账户")
    prepared = [
        {
            **record,
            "advertiser_id": advertiser,
            "source": source,
            "source_file": source_file,
            "imported_at": utcnow(),
        }
        for record in records
    ]
    stat_dates = sorted({item["stat_date"] for item in prepared})
    existing = db.scalar(
        select(func.count())
        .select_from(FactMaterialBaseline)
        .where(
            FactMaterialBaseline.advertiser_id == advertiser,
            FactMaterialBaseline.stat_date.in_(stat_dates),
        )
    )
    db.execute(
        delete(FactMaterialBaseline).where(
            FactMaterialBaseline.advertiser_id == advertiser,
            FactMaterialBaseline.stat_date.in_(stat_dates),
        )
    )
    db.execute(insert(FactMaterialBaseline), prepared)
    db.commit()
    return {
        "fileName": source_file,
        "level": "material",
        "source": source,
        "advertiserIds": [advertiser],
        "rows": len(prepared),
        "replacedRows": int(existing or 0),
        "skippedRows": skipped,
        "dateCount": len(stat_dates),
        "startDate": stat_dates[0].isoformat(),
        "endDate": stat_dates[-1].isoformat(),
        "unresolvedPlanIds": [],
        "note": (
            "素材级导出只有素材ID，没有计划ID/商品ID；缺失指标的列留空（NULL），"
            "消耗取导出中的「整体消耗」，不做其他列替代。"
        ),
    }


def import_workbook(
    db: Session,
    path: str | Path,
    *,
    advertiser_id: str | None = None,
    original_name: str | None = None,
    source: str = "chengfang",
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    """导入后台导出文件；同账户 + 日期 + 层级覆盖旧基准，幂等。

    source=chengfang 为乘方推广导出；source=quanyu 为全域推广导出
    （2026-06-10~07-09，历史区间，不参与乘方接口差额比对）。
    date_from / date_to 可按日期截取文件中的一段，避免整文件覆盖。
    """
    source = (source or "chengfang").strip().lower()
    if source not in ("chengfang", "quanyu"):
        raise ValueError("source 仅支持 chengfang（乘方）或 quanyu（全域）")
    level, records, skipped = _load_sheet_rows(path)
    if date_from or date_to:
        kept = [
            item
            for item in records
            if (not date_from or item["stat_date"] >= date_from)
            and (not date_to or item["stat_date"] <= date_to)
        ]
        skipped += len(records) - len(kept)
        records = kept
    source_file = original_name or Path(path).name
    if level == "material":
        return _import_material_rows(
            db,
            records,
            skipped,
            advertiser_id=advertiser_id,
            source_file=source_file,
            source=source,
        )
    plan_adv = _plan_advertisers(db) if level == "plan" else {}

    unresolved: set[str] = set()
    prepared: list[dict] = []
    for record in records:
        adv = str(advertiser_id or "").strip()
        if not adv and level == "plan":
            adv = plan_adv.get(record.get("plan_id", ""), "")
        if not adv:
            unresolved.add(str(record.get("plan_id") or ""))
            continue
        prepared.append(
            {
                **record,
                "advertiser_id": adv,
                "plan_id": record.get("plan_id", ""),
                "plan_name": record.get("plan_name", ""),
                "product_id": record.get("product_id", ""),
                "product_name": record.get("product_name", ""),
                "source": source,
                "source_file": source_file,
                "imported_at": utcnow(),
            }
        )

    if not prepared:
        reason = "没有可导入的数据行"
        if unresolved:
            reason += f"；以下计划ID无法反查账户，请指定账户：{', '.join(sorted(unresolved))}"
        raise ValueError(reason)

    advertiser_ids = sorted({item["advertiser_id"] for item in prepared})
    stat_dates = sorted({item["stat_date"] for item in prepared})
    existing = db.scalar(
        select(func.count())
        .select_from(FactProductBaseline)
        .where(
            FactProductBaseline.advertiser_id.in_(advertiser_ids),
            FactProductBaseline.stat_date.in_(stat_dates),
            FactProductBaseline.source_level == level,
        )
    )
    db.execute(
        delete(FactProductBaseline).where(
            FactProductBaseline.advertiser_id.in_(advertiser_ids),
            FactProductBaseline.stat_date.in_(stat_dates),
            FactProductBaseline.source_level == level,
        )
    )
    db.execute(insert(FactProductBaseline), prepared)
    db.commit()
    return {
        "fileName": source_file,
        "level": level,
        "source": source,
        "advertiserIds": advertiser_ids,
        "rows": len(prepared),
        "replacedRows": int(existing or 0),
        "skippedRows": skipped,
        "dateCount": len(stat_dates),
        "startDate": stat_dates[0].isoformat(),
        "endDate": stat_dates[-1].isoformat(),
        "unresolvedPlanIds": sorted(unresolved),
        "note": (
            "商品级导出不含计划ID，按指定账户入库；计划级导出不含商品ID，"
            "只能用于汇总核对，不能拆分到商品行。"
        ),
    }


def range_metrics(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
) -> dict:
    """读取区间内的后台基准与接口日数据，供查询与差额核对共用。"""
    result = {
        "baseline_product_total": {},
        "baseline_plan_total": {},
        "baseline_product_rows": {},
        "baseline_sources": {},
        "interface_day_total": {},
        "interface_product_rows": {},
    }
    if not advertiser_ids:
        return result

    sums = [
        func.coalesce(func.sum(getattr(FactProductBaseline, field)), 0.0).label(field)
        for field in METRIC_FIELDS
    ]
    for level, key in (
        ("product", "baseline_product_total"),
        ("plan", "baseline_plan_total"),
    ):
        rows = db.execute(
            select(
                FactProductBaseline.advertiser_id,
                FactProductBaseline.stat_date,
                *sums,
            )
            .where(
                FactProductBaseline.advertiser_id.in_(advertiser_ids),
                FactProductBaseline.stat_date >= begin,
                FactProductBaseline.stat_date <= finish,
                FactProductBaseline.source_level == level,
            )
            .group_by(FactProductBaseline.advertiser_id, FactProductBaseline.stat_date)
        ).all()
        for row in rows:
            result[key][(str(row[0]), row[1])] = {
                field: float(getattr(row, field) or 0) for field in METRIC_FIELDS
            }

    result["baseline_sources"] = {}
    source_rows = db.execute(
        select(
            FactProductBaseline.advertiser_id,
            FactProductBaseline.stat_date,
            FactProductBaseline.source,
        )
        .where(
            FactProductBaseline.advertiser_id.in_(advertiser_ids),
            FactProductBaseline.stat_date >= begin,
            FactProductBaseline.stat_date <= finish,
        )
        .distinct()
    ).all()
    for advertiser_id, stat_date, source in source_rows:
        result["baseline_sources"].setdefault((str(advertiser_id), stat_date), set()).add(
            str(source or "chengfang")
        )

    product_rows = db.execute(
        select(
            FactProductBaseline.advertiser_id,
            FactProductBaseline.stat_date,
            FactProductBaseline.product_id,
            func.max(FactProductBaseline.product_name).label("product_name"),
            *sums,
        )
        .where(
            FactProductBaseline.advertiser_id.in_(advertiser_ids),
            FactProductBaseline.stat_date >= begin,
            FactProductBaseline.stat_date <= finish,
            FactProductBaseline.source_level == "product",
        )
        .group_by(
            FactProductBaseline.advertiser_id,
            FactProductBaseline.stat_date,
            FactProductBaseline.product_id,
        )
    ).all()
    for row in product_rows:
        result["baseline_product_rows"][(str(row[0]), row[1], str(row[2]))] = {
            "product_name": str(row[3] or ""),
            "metrics": {field: float(getattr(row, field) or 0) for field in METRIC_FIELDS},
        }

    interface_sums = [
        func.coalesce(func.sum(getattr(FactPlanProductDaily, field)), 0.0).label(field)
        for field in METRIC_FIELDS
    ]
    day_rows = db.execute(
        select(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.stat_date,
            *interface_sums,
        )
        .where(
            FactPlanProductDaily.advertiser_id.in_(advertiser_ids),
            FactPlanProductDaily.stat_date >= begin,
            FactPlanProductDaily.stat_date <= finish,
        )
        .group_by(FactPlanProductDaily.advertiser_id, FactPlanProductDaily.stat_date)
    ).all()
    for row in day_rows:
        result["interface_day_total"][(str(row[0]), row[1])] = {
            field: float(getattr(row, field) or 0) for field in METRIC_FIELDS
        }

    interface_rows = db.execute(
        select(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.stat_date,
            FactPlanProductDaily.product_id,
            *interface_sums,
        )
        .where(
            FactPlanProductDaily.advertiser_id.in_(advertiser_ids),
            FactPlanProductDaily.stat_date >= begin,
            FactPlanProductDaily.stat_date <= finish,
        )
        .group_by(
            FactPlanProductDaily.advertiser_id,
            FactPlanProductDaily.stat_date,
            FactPlanProductDaily.product_id,
        )
    ).all()
    for row in interface_rows:
        result["interface_product_rows"][(str(row[0]), row[1], str(row[2]))] = {
            field: float(getattr(row, field) or 0) for field in METRIC_FIELDS
        }
    return result


def material_range_metrics(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
) -> dict:
    """读取区间内的素材级后台基准，供素材库优先使用。

    覆盖到的日期只用基准值（缺失素材按 0），未覆盖日期回落到接口事实表；
    直播/商品拆分仍来自接口，基准不提供拆分。
    """
    result = {"days": set(), "rows": {}, "sources": {}}
    if not advertiser_ids:
        return result
    sums = [
        func.coalesce(func.sum(getattr(FactMaterialBaseline, field)), 0.0).label(field)
        for field in METRIC_FIELDS
    ]
    rows = db.execute(
        select(
            FactMaterialBaseline.advertiser_id,
            FactMaterialBaseline.stat_date,
            FactMaterialBaseline.material_id,
            func.max(FactMaterialBaseline.material_name).label("material_name"),
            func.max(FactMaterialBaseline.source).label("source"),
            *sums,
        )
        .where(
            FactMaterialBaseline.advertiser_id.in_(advertiser_ids),
            FactMaterialBaseline.stat_date >= begin,
            FactMaterialBaseline.stat_date <= finish,
        )
        .group_by(
            FactMaterialBaseline.advertiser_id,
            FactMaterialBaseline.stat_date,
            FactMaterialBaseline.material_id,
        )
    ).all()
    for row in rows:
        advertiser_id, stat_date, material_id = str(row[0]), row[1], str(row[2])
        day_key = (advertiser_id, stat_date)
        result["days"].add(day_key)
        result["sources"].setdefault(day_key, set()).add(str(row[4] or "chengfang"))
        result["rows"][(advertiser_id, stat_date, material_id)] = {
            "material_name": str(row[3] or ""),
            "metrics": {
                field: float(getattr(row, field) or 0) for field in METRIC_FIELDS
            },
        }
    return result


def _diff_values(backend: dict, interface: dict) -> dict:
    """差额 = 接口 − 后台导出；正数表示接口比后台高。"""
    return {
        field: round(float(interface.get(field) or 0) - float(backend.get(field) or 0), 2)
        for field in METRIC_FIELDS
    }


def _direction(diff: dict) -> dict:
    mapping = {}
    for field in ("gmv", "settle_amount", "order_count", "settle_order_count", "cost"):
        value = float(diff.get(field) or 0)
        mapping[field] = "higher" if value > 0.005 else "lower" if value < -0.005 else "same"
    return mapping


def _slim(metrics: dict) -> dict:
    return {field: round(float(metrics.get(field) or 0), 2) for field in METRIC_FIELDS}


def build_diff(range_data: dict, *, include_products: bool = True) -> dict:
    """基于 range_metrics 生成「接口 − 后台导出」差额，只比对 11~50 天档。"""
    product_total = range_data.get("baseline_product_total") or {}
    plan_total = range_data.get("baseline_plan_total") or {}
    product_rows = range_data.get("baseline_product_rows") or {}
    interface_day = range_data.get("interface_day_total") or {}
    interface_rows = range_data.get("interface_product_rows") or {}
    sources = range_data.get("baseline_sources") or {}

    baseline_days = set(product_total) | set(plan_total)
    if not baseline_days:
        return {
            "checkedDateCount": 0,
            "affectedDateCount": 0,
            "dates": [],
            "excludedQuanyuDateCount": 0,
            "excludedQuanyuDates": [],
            "excludedFreshDateCount": 0,
            "excludedFixedDateCount": 0,
            "note": "所选区间没有后台导出基准，暂无法计算差额。",
        }

    fresh_first = interface_first_date()
    dynamic_first = dynamic_first_date()
    day_sources: dict[date, set[str]] = {}
    for (_advertiser_id, stat_date), items in sources.items():
        day_sources.setdefault(stat_date, set()).update(items)
    excluded = {
        stat_date
        for stat_date, items in day_sources.items()
        if items and items <= {"quanyu"}
    }

    grouped: dict[date, list[str]] = {}
    excluded_fresh: set[date] = set()
    excluded_fixed: set[date] = set()
    for advertiser_id, stat_date in baseline_days:
        if stat_date in excluded:
            continue
        if stat_date >= fresh_first:
            # 0~10 天以接口为准，不做差额比对
            excluded_fresh.add(stat_date)
            continue
        if stat_date < dynamic_first:
            # 50 天以前固定导出，不再比对
            excluded_fixed.add(stat_date)
            continue
        grouped.setdefault(stat_date, []).append(advertiser_id)

    dates: list[dict] = []
    for stat_date in sorted(grouped):
        advertisers = sorted(set(grouped[stat_date]))
        backend = _zeros()
        levels: set[str] = set()
        product_advertisers: list[str] = []
        for advertiser_id in advertisers:
            key = (advertiser_id, stat_date)
            if key in product_total:
                _add(backend, product_total[key])
                levels.add("product")
                product_advertisers.append(advertiser_id)
            elif key in plan_total:
                _add(backend, plan_total[key])
                levels.add("plan")
        interface = _zeros()
        for advertiser_id in advertisers:
            _add(interface, interface_day.get((advertiser_id, stat_date)) or {})
        diff = _diff_values(backend, interface)
        changed = any(
            abs(float(diff.get(field) or 0)) > 0.005
            for field in ("gmv", "settle_amount", "order_count", "settle_order_count", "cost")
        )
        if not changed:
            continue

        details: list[dict] = []
        if include_products and product_advertisers:
            rows: dict[tuple[str, str], dict] = {}
            for advertiser_id in product_advertisers:
                for (adv, day, product_id), payload in product_rows.items():
                    if adv == advertiser_id and day == stat_date:
                        rows[(adv, product_id)] = {
                            "backend": payload["metrics"],
                            "productName": payload.get("product_name") or "",
                        }
                for (adv, day, product_id), metrics in interface_rows.items():
                    if adv == advertiser_id and day == stat_date:
                        item = rows.setdefault(
                            (adv, product_id),
                            {"backend": _zeros(), "productName": ""},
                        )
                        item["interface"] = metrics
            for (adv, product_id), payload in sorted(rows.items()):
                backend_row = payload.get("backend") or _zeros()
                interface_row = payload.get("interface") or _zeros()
                row_diff = _diff_values(backend_row, interface_row)
                if not any(
                    abs(float(row_diff.get(field) or 0)) > 0.005
                    for field in ("gmv", "settle_amount", "order_count", "settle_order_count", "cost")
                ):
                    continue
                details.append(
                    {
                        "advertiserId": adv,
                        "productId": product_id,
                        "productName": payload.get("productName") or "",
                        "backend": _slim(backend_row),
                        "interface": _slim(interface_row),
                        "diff": row_diff,
                    }
                )

        dates.append(
            {
                "date": stat_date.isoformat(),
                "level": "product" if levels == {"product"} else "plan" if levels == {"plan"} else "mixed",
                "source": "quanyu"
                if day_sources.get(stat_date) == {"quanyu"}
                else "chengfang",
                "advertiserIds": advertisers,
                "backend": _slim(backend),
                "interface": _slim(interface),
                "diff": diff,
                "direction": _direction(diff),
                "products": details,
            }
        )

    return {
        "checkedDateCount": len(grouped),
        "affectedDateCount": len(dates),
        "dates": dates,
        "excludedQuanyuDateCount": len(excluded),
        "excludedQuanyuDates": sorted(item.isoformat() for item in excluded),
        "excludedFreshDateCount": len(excluded_fresh),
        "excludedFixedDateCount": len(excluded_fixed),
        "note": (
            "差额 = 接口 − 后台导出；正数表示接口比后台高，负数表示接口比后台低。"
            "仅比对 11~50 天档：0~10 天以接口最新值为准、不比对，50 天以前固定导出、不比对。"
            "全域推广日期没有乘方接口数据，不参与差额比对。"
        ),
    }


def diff_for_range(
    db: Session,
    advertiser_ids: list[str],
    begin: date,
    finish: date,
) -> dict:
    data = range_metrics(db, advertiser_ids, begin, finish)
    payload = build_diff(data)
    payload.update(
        {
            "startDate": begin.isoformat(),
            "endDate": finish.isoformat(),
            "advertiserIds": advertiser_ids,
        }
    )
    return payload
