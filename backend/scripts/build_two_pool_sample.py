# -*- coding: utf-8 -*-
"""按「两池」口径，把自然周有消耗视频直链表缩成可直接批量采集的样本表。

口径（中位数只在「有量池」内算，避免被长尾碎量素材拉低）：
- 有量池：该店本周消耗 ≥ 门槛（默认 50 元）的素材；门槛可调 --floor-cost
- 消耗中位数：有量池内全部素材
- CTR 中位数：有量池内展示 > 0 且点击非空的素材（CTR = 点击 / 展示）
- CVR 中位数：有量池内点击 > 0 的素材（CVR = 订单 / 点击）
- A 池（正向样本）：消耗 ≥ 店消耗中位数 且 CTR > 店 CTR 中位数 且 CVR > 店 CVR 中位数
- B 池（对比样本）：消耗 ≥ 店消耗中位数 且 CTR < 店 CTR 中位数 且 CVR < 店 CVR 中位数
- 排除：无消耗、消耗低于有量门槛、消耗低于店中位数、CTR/CVR 一高一低或与中位数持平、
  展示或点击为 0/NULL（比率不可比）
- 每店每池默认按消耗降序取前 10 条（--top-per-pool 可改）；无直链的不进采集清单，单独列出

数据来源默认只读数据库现算（mode=ro，展示/点击按天累加，缺失日不整行置空）；
库不可用时回落到 exports/ 里同周的导出表（--source xlsx / --xlsx 可强制用导出表）。
直链只取库内已解析出的真实值，不用素材ID拼。

只读数据库（mode=ro），不写库、不调接口、不影响正在跑的服务。

用法：
  python backend/scripts/build_two_pool_sample.py                    # 上一完整自然周，每池 10 条
  python backend/scripts/build_two_pool_sample.py --week 2026-12-10   # 指定周内任意一天
  python backend/scripts/build_two_pool_sample.py --top-per-pool 20   # 改每池上限
  python backend/scripts/build_two_pool_sample.py --floor-cost 100    # 改有量门槛
  python backend/scripts/build_two_pool_sample.py --xlsx exports/有消耗视频直链_20261207-20261213.xlsx
"""
from __future__ import annotations

import argparse
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
EXPORT_DIR = PROJECT_DIR / "exports"
DB_PATH = BACKEND_DIR / "data" / "qianchuan_ops.db"

POOL_A, POOL_B = "A", "B"
DEFAULT_FLOOR_COST = 50.0
DEFAULT_TOP_PER_POOL = 10

REASON_NO_COST = "无消耗"
REASON_BELOW_FLOOR = "消耗低于有量门槛"
REASON_LOW_COST = "消耗低于店中位数"
REASON_NO_RATIO = "指标不可比(展示或点击为0/缺失)"
REASON_TIE = "指标与中位数持平"
REASON_MIXED = "方向不一致(一高一低)"

# 导出表表头 → 内部字段
HEADER_MAP = {
    "周起始(周一)": "weekStart",
    "周结束(周日)": "weekEnd",
    "账户ID": "advertiserId",
    "账户/店铺名": "advertiserName",
    "素材ID": "materialId",
    "素材名称": "materialName",
    "抖音直链": "douyinUrl",
    "直链来源": "linkSource",
    "消耗": "cost",
    "展示": "show",
    "点击": "click",
    "订单": "order",
    "是否已有本地原片": "hasLocal",
}


def last_complete_week_start(today: date | None = None) -> date:
    today = today or date.today()
    return today - timedelta(days=today.weekday()) - timedelta(days=7)


def load_from_xlsx(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows_iter = ws.iter_rows(values_only=True)
    header = [str(c or "").strip() for c in next(rows_iter)]
    index = {HEADER_MAP[h]: i for i, h in enumerate(header) if h in HEADER_MAP}
    missing = set(HEADER_MAP.values()) - set(index)
    if missing:
        sys.exit(f"导出表缺少列：{sorted(missing)}（{path}）")

    rows: list[dict] = []
    for values in rows_iter:
        if values is None or all(v in (None, "") for v in values):
            continue
        row = {key: values[i] for key, i in index.items()}
        row["advertiserId"] = str(row["advertiserId"] or "")
        row["materialId"] = str(row["materialId"] or "")
        row["advertiserName"] = str(row["advertiserName"] or row["advertiserId"])
        row["materialName"] = str(row["materialName"] or "")
        row["douyinUrl"] = str(row["douyinUrl"] or "").strip()
        row["linkSource"] = str(row["linkSource"] or "")
        row["hasLocal"] = str(row["hasLocal"] or "")
        row["cost"] = float(row["cost"] or 0)
        row["order"] = float(row["order"] or 0)
        row["show"] = None if row["show"] in (None, "") else float(row["show"])
        row["click"] = None if row["click"] in (None, "") else float(row["click"])
        rows.append(row)
    wb.close()
    return rows


def load_from_db(week_start: date) -> list[dict]:
    """只读库现算。展示/点击按天求和（SUM 忽略 NULL 行），不用导出表的「有 NULL 就整行置空」。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import export_week_video_links as ew

    week_end = week_start + timedelta(days=6)
    con = ew.connect_ro()
    try:
        advertisers = {
            str(r["advertiser_id"]): str(r["name"])
            for r in con.execute("SELECT advertiser_id, name FROM advertisers")
        }
        bridge, bridge_sources, pool, by_material = ew.load_aweme_maps(con)
        cache_index = ew.load_video_cache()
        sql = """
            SELECT advertiser_id, material_id,
                   MAX(NULLIF(material_name, '')) AS material_name,
                   SUM(cost) AS cost,
                   SUM(order_count) AS orders,
                   SUM(show_cnt) AS shows,
                   SUM(click_cnt) AS clicks
            FROM fact_material_daily
            WHERE stat_date BETWEEN ? AND ?
            GROUP BY advertiser_id, material_id
            HAVING SUM(cost) > 0
        """
        rows: list[dict] = []
        for r in con.execute(sql, (week_start.isoformat(), week_end.isoformat())):
            adv = str(r["advertiser_id"])
            mid = str(r["material_id"])
            aweme, url, source = ew.resolve_link(adv, mid, bridge, bridge_sources, pool, by_material)
            candidates = cache_index.get(mid) or []
            exact = [p for p in candidates if p.split("\\")[-2:] == [adv, f"{mid}.mp4"]]
            if exact:
                has_local = "有"
            elif candidates:
                has_local = "有(其他账户目录)"
            else:
                has_local = "无"
            rows.append({
                "weekStart": week_start.isoformat(),
                "weekEnd": week_end.isoformat(),
                "advertiserId": adv,
                "advertiserName": advertisers.get(adv, adv),
                "materialId": mid,
                "materialName": str(r["material_name"] or ""),
                "douyinUrl": url,
                "linkSource": source,
                "cost": float(r["cost"] or 0),
                "order": float(r["orders"] or 0),
                "show": None if r["shows"] is None else float(r["shows"]),
                "click": None if r["clicks"] is None else float(r["clicks"]),
                "hasLocal": has_local,
            })
    finally:
        con.close()
    return rows


def patch_ratios_from_db(rows: list[dict], week_start: date) -> int:
    """导出表对「某天展示/点击缺数」的素材会整行置空，这里回库补回按天累加的真实值。"""
    need = {(r["advertiserId"], r["materialId"]) for r in rows if r["show"] is None or r["click"] is None}
    if not need or not DB_PATH.exists():
        return 0
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import export_week_video_links as ew

    week_end = week_start + timedelta(days=6)
    con = ew.connect_ro()
    try:
        fixed = 0
        for r in con.execute(
            "SELECT advertiser_id, material_id, SUM(show_cnt) AS shows, SUM(click_cnt) AS clicks "
            "FROM fact_material_daily WHERE stat_date BETWEEN ? AND ? GROUP BY 1, 2",
            (week_start.isoformat(), week_end.isoformat()),
        ):
            key = (str(r["advertiser_id"]), str(r["material_id"]))
            if key not in need:
                continue
            for row in rows:
                if (row["advertiserId"], row["materialId"]) == key:
                    if row["show"] is None and r["shows"] is not None:
                        row["show"] = float(r["shows"])
                        fixed += 1
                    if row["click"] is None and r["clicks"] is not None:
                        row["click"] = float(r["clicks"])
    finally:
        con.close()
    return fixed


def ctr_of(row: dict) -> float | None:
    show = row["show"]
    return (row["click"] / show) if show and row["click"] is not None else None


def cvr_of(row: dict) -> float | None:
    click = row["click"]
    return (row["order"] / click) if click else None


def compute_store_medians(rows: list[dict], floor_cost: float) -> dict[str, dict]:
    """中位数只在有量池（本周消耗 ≥ 门槛）内算，碎量长尾不参与。"""
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row["advertiserId"]].append(row)
    medians: dict[str, dict] = {}
    for adv, items in groups.items():
        pool = [r for r in items if r["cost"] >= floor_cost]
        ctrs = [v for v in (ctr_of(r) for r in pool) if v is not None]
        cvrs = [v for v in (cvr_of(r) for r in pool) if v is not None]
        costs = [r["cost"] for r in pool]
        medians[adv] = {
            "cost": statistics.median(costs) if costs else 0.0,
            "ctr": statistics.median(ctrs) if ctrs else 0.0,
            "cvr": statistics.median(cvrs) if cvrs else 0.0,
            "materials": len(items),
            "costTotal": sum(r["cost"] for r in items),
            "poolCount": len(pool),
            "poolCost": sum(costs),
            "ctrSamples": len(ctrs),
            "cvrSamples": len(cvrs),
            "aboveMedianCost": sum(1 for r in pool if r["cost"] >= (statistics.median(costs) if costs else 0)),
        }
    return medians


def classify(rows: list[dict], medians: dict[str, dict], floor_cost: float) -> None:
    for row in rows:
        med = medians[row["advertiserId"]]
        row["ctr"] = ctr_of(row)
        row["cvr"] = cvr_of(row)
        row["costMedian"] = med["cost"]
        row["ctrMedian"] = med["ctr"]
        row["cvrMedian"] = med["cvr"]
        row["pool"] = ""
        if row["cost"] <= 0:
            row["excludeReason"] = REASON_NO_COST
        elif row["cost"] < floor_cost:
            row["excludeReason"] = REASON_BELOW_FLOOR
        elif row["cost"] < med["cost"]:
            row["excludeReason"] = REASON_LOW_COST
        elif row["ctr"] is None or row["cvr"] is None:
            row["excludeReason"] = REASON_NO_RATIO
        elif row["ctr"] > med["ctr"] and row["cvr"] > med["cvr"]:
            row["pool"], row["excludeReason"] = POOL_A, ""
        elif row["ctr"] < med["ctr"] and row["cvr"] < med["cvr"]:
            row["pool"], row["excludeReason"] = POOL_B, ""
        elif row["ctr"] == med["ctr"] or row["cvr"] == med["cvr"]:
            row["excludeReason"] = REASON_TIE
        else:
            row["excludeReason"] = REASON_MIXED


def rank_and_pick(rows: list[dict], top_per_pool: int) -> tuple[list[dict], list[dict]]:
    """池内按消耗降序排名取前 N 条；无直链的同样占名额，但不进采集清单。"""
    picks: list[dict] = []
    no_link: list[dict] = []
    for pool in (POOL_A, POOL_B):
        by_store: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            if row["pool"] == pool:
                by_store[row["advertiserId"]].append(row)
        for items in by_store.values():
            items.sort(key=lambda r: (-r["cost"], r["materialId"]))
            for idx, row in enumerate(items, start=1):
                row["rank"] = idx
                if idx > top_per_pool:
                    row["excludeReason"] = f"超出每池上限({top_per_pool})"
                    continue
                row["selected"] = True
                row["reason"] = reason_text(row)
                picks.append(row)
                if not row["douyinUrl"]:
                    no_link.append(row)
    picks.sort(key=lambda r: (r["pool"], -r["cost"], r["advertiserName"]))
    no_link.sort(key=lambda r: (r["pool"], r["advertiserName"], r["rank"]))
    return picks, no_link


def reason_text(row: dict) -> str:
    tag = "双高：放量且点击/转化都优于店中位" if row["pool"] == POOL_A else "双低：放量但点击/转化都低于店中位"
    return (
        f"{tag}｜消耗 {row['cost']:,.2f}(中位 {row['costMedian']:,.2f})、"
        f"CTR {row['ctr']:.2%}(中位 {row['ctrMedian']:.2%})、"
        f"CVR {row['cvr']:.2%}(中位 {row['cvrMedian']:.2%})"
    )


DETAIL_COLUMNS = [
    ("pool", "池标记", 8),
    ("advertiserName", "店铺", 26),
    ("advertiserId", "账户ID", 20),
    ("materialId", "素材ID", 22),
    ("douyinUrl", "抖音直链", 46),
    ("linkSource", "直链来源", 14),
    ("cost", "消耗", 12),
    ("show", "展示", 12),
    ("click", "点击", 10),
    ("order", "订单", 9),
    ("ctr", "CTR(点击/展示)", 14),
    ("cvr", "CVR(订单/点击)", 14),
    ("costMedian", "店铺消耗中位数", 15),
    ("ctrMedian", "店铺CTR中位数", 14),
    ("cvrMedian", "店铺CVR中位数", 14),
    ("rank", "池内排名(消耗降序)", 16),
    ("hasLocal", "是否已有本地原片", 15),
    ("reason", "判定理由", 62),
]


def write_outputs(out_xlsx: Path, picks: list[dict], no_link: list[dict], rows: list[dict],
                  medians: dict[str, dict], week_start: date, top_per_pool: int,
                  floor_cost: float) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    header_fill = PatternFill("solid", fgColor="1F3864")
    header_font = Font(color="FFFFFF", bold=True)
    pool_fill = {POOL_A: PatternFill("solid", fgColor="E2EFDA"), POOL_B: PatternFill("solid", fgColor="FCE4D6")}

    def style_header(ws, count, widths):
        for idx in range(1, count + 1):
            cell = ws.cell(row=1, column=idx)
            cell.fill, cell.font = header_fill, header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width

    wb = Workbook()

    # 1. 采集明细：只放有直链的
    ws = wb.active
    ws.title = "采集明细(有直链)"
    ws.append([label for _, label, _ in DETAIL_COLUMNS])
    style_header(ws, len(DETAIL_COLUMNS), [w for _, _, w in DETAIL_COLUMNS])
    for row in picks:
        if not row["douyinUrl"]:
            continue
        ws.append([row.get(key, "") for key, _, _ in DETAIL_COLUMNS])
        r = ws.max_row
        ws.cell(row=r, column=3).number_format = "@"
        ws.cell(row=r, column=4).number_format = "@"
        ws.cell(row=r, column=7).number_format = "#,##0.00"
        ws.cell(row=r, column=8).number_format = "#,##0"
        ws.cell(row=r, column=9).number_format = "#,##0"
        ws.cell(row=r, column=10).number_format = "#,##0"
        ws.cell(row=r, column=11).number_format = "0.00%"
        ws.cell(row=r, column=12).number_format = "0.00%"
        ws.cell(row=r, column=13).number_format = "#,##0.00"
        ws.cell(row=r, column=14).number_format = "0.000%"
        ws.cell(row=r, column=15).number_format = "0.000%"
        ws.cell(row=r, column=5).hyperlink = row["douyinUrl"]
        ws.cell(row=r, column=5).font = Font(color="0563C1", underline="single")
        ws.cell(row=r, column=1).fill = pool_fill[row["pool"]]
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(DETAIL_COLUMNS))}{ws.max_row}"

    # 2. 无直链：入选了但拉不了
    ws2 = wb.create_sheet("无直链_拉不了")
    cols2 = [("pool", "池标记", 8), ("advertiserName", "店铺", 26), ("materialId", "素材ID", 22),
             ("cost", "消耗", 12), ("ctr", "CTR", 12), ("cvr", "CVR", 12), ("rank", "池内排名", 10),
             ("linkSource", "无直链原因", 26), ("hasLocal", "是否已有本地原片", 15)]
    ws2.append([label for _, label, _ in cols2])
    style_header(ws2, len(cols2), [w for _, _, w in cols2])
    for row in no_link:
        ws2.append([row.get(key, "") for key, _, _ in cols2])
        r = ws2.max_row
        ws2.cell(row=r, column=3).number_format = "@"
        ws2.cell(row=r, column=4).number_format = "#,##0.00"
        ws2.cell(row=r, column=5).number_format = "0.00%"
        ws2.cell(row=r, column=6).number_format = "0.00%"
        ws2.cell(row=r, column=1).fill = pool_fill[row["pool"]]
    ws2.freeze_panes = "A2"

    # 3. 店铺中位数（有量池口径）
    ws3 = wb.create_sheet("店铺中位数")
    cols3 = [("advertiserName", "店铺", 26), ("advertiserId", "账户ID", 20),
             ("materials", "本周有消耗素材数", 16), ("poolCount", "有量池素材数", 12),
             ("poolCost", "有量池消耗合计", 15), ("costTotal", "本周消耗合计", 15),
             ("poolShare", "有量池消耗占比", 14),
             ("ctrSamples", "CTR样本数", 12), ("cvrSamples", "CVR样本数", 12),
             ("aboveMedianCost", "消耗≥中位数的素材数", 18),
             ("cost", "消耗中位数", 14), ("ctr", "CTR中位数", 12), ("cvr", "CVR中位数", 12)]
    ws3.append([label for _, label, _ in cols3])
    style_header(ws3, len(cols3), [w for _, _, w in cols3])
    for adv, med in sorted(medians.items(), key=lambda kv: -kv[1]["costTotal"]):
        ws3.append([med_names(adv, rows), adv, med["materials"], med["poolCount"],
                    round(med["poolCost"], 2), round(med["costTotal"], 2),
                    (med["poolCost"] / med["costTotal"]) if med["costTotal"] else 0,
                    med["ctrSamples"], med["cvrSamples"], med["aboveMedianCost"],
                    round(med["cost"], 2), med["ctr"], med["cvr"]])
        r = ws3.max_row
        ws3.cell(row=r, column=2).number_format = "@"
        for col in (5, 6, 11):
            ws3.cell(row=r, column=col).number_format = "#,##0.00"
        ws3.cell(row=r, column=7).number_format = "0.00%"
        ws3.cell(row=r, column=12).number_format = "0.000%"
        ws3.cell(row=r, column=13).number_format = "0.000%"
    ws3.freeze_panes = "A2"

    # 4. 汇总：每店每池入选条数与消耗占比
    ws4 = wb.create_sheet("汇总")
    headers = ["店铺", "池", "入选条数", "其中有直链", "无直链(拉不了)", "入选消耗合计",
               "该店本周消耗合计", "占该店消耗比", "占本周总消耗比"]
    ws4.append(headers)
    style_header(ws4, len(headers), [26, 8, 10, 11, 14, 14, 18, 13, 15])
    grand = sum(m["costTotal"] for m in medians.values())
    for adv, med in sorted(medians.items(), key=lambda kv: -kv[1]["costTotal"]):
        for pool in (POOL_A, POOL_B):
            items = [r for r in picks if r["advertiserId"] == adv and r["pool"] == pool]
            cost = sum(r["cost"] for r in items)
            ws4.append([med_names(adv, rows), pool, len(items),
                        sum(1 for r in items if r["douyinUrl"]),
                        sum(1 for r in items if not r["douyinUrl"]), round(cost, 2),
                        round(med["costTotal"], 2),
                        (cost / med["costTotal"]) if med["costTotal"] else 0,
                        (cost / grand) if grand else 0])
            r = ws4.max_row
            ws4.cell(row=r, column=6).number_format = "#,##0.00"
            ws4.cell(row=r, column=7).number_format = "#,##0.00"
            ws4.cell(row=r, column=8).number_format = "0.00%"
            ws4.cell(row=r, column=9).number_format = "0.00%"
    for pool in (POOL_A, POOL_B):
        items = [r for r in picks if r["pool"] == pool]
        cost = sum(r["cost"] for r in items)
        ws4.append(["合计", pool, len(items), sum(1 for r in items if r["douyinUrl"]),
                    sum(1 for r in items if not r["douyinUrl"]), round(cost, 2), round(grand, 2),
                    (cost / grand) if grand else 0, (cost / grand) if grand else 0])
        r = ws4.max_row
        ws4.cell(row=r, column=6).number_format = "#,##0.00"
        ws4.cell(row=r, column=7).number_format = "#,##0.00"
        ws4.cell(row=r, column=8).number_format = "0.00%"
        ws4.cell(row=r, column=9).number_format = "0.00%"
    ws4.freeze_panes = "A2"

    # 5. 排除原因
    ws5 = wb.create_sheet("排除原因")
    reasons = [REASON_NO_COST, REASON_BELOW_FLOOR, REASON_LOW_COST, REASON_NO_RATIO, REASON_TIE, REASON_MIXED]
    ws5.append(["店铺", "本周素材数", f"A池候选(截断前)", f"B池候选(截断前)",
                f"其中超出每池上限({top_per_pool})未取"] + reasons)
    style_header(ws5, 5 + len(reasons),
                 [26, 12, 12, 12, 16] + [22 if r == REASON_NO_RATIO else 14 for r in reasons])
    for adv, med in sorted(medians.items(), key=lambda kv: -kv[1]["costTotal"]):
        items = [r for r in rows if r["advertiserId"] == adv]
        ws5.append([med_names(adv, rows), len(items),
                    sum(1 for r in items if r["pool"] == POOL_A),
                    sum(1 for r in items if r["pool"] == POOL_B),
                    sum(1 for r in items if r["excludeReason"].startswith("超出每池上限"))]
                   + [sum(1 for r in items if r["excludeReason"] == reason) for reason in reasons])
    ws5.append(["合计", len(rows),
                sum(1 for r in rows if r["pool"] == POOL_A),
                sum(1 for r in rows if r["pool"] == POOL_B),
                sum(1 for r in rows if r["excludeReason"].startswith("超出每池上限"))]
               + [sum(1 for r in rows if r["excludeReason"] == reason) for reason in reasons])
    ws5.freeze_panes = "A2"

    # 6. 口径说明
    ws6 = wb.create_sheet("口径说明")
    week_end = week_start + timedelta(days=6)
    notes = [
        f"数据范围：{week_start} ~ {week_end}（自然周，按店铺分别统计）",
        f"有量池：该店本周消耗 ≥ {floor_cost:g} 元的素材，中位数只在这个池里算（长尾碎量不参与）。",
        f"每店每池上限：{top_per_pool} 条，按池内消耗降序取；无直链的同样占名额，但不进采集清单。",
        "CTR = 点击 / 展示；CVR = 订单 / 点击，与库内 fact_material_daily 汇总口径一致"
        "（展示/点击按天累加，缺某天的展示/点击不把整行作废）。",
        "消耗中位数：有量池内全部素材；CTR/CVR 中位数只用比率可算的素材（展示>0、点击>0）。",
        "A 池 = 消耗 ≥ 店消耗中位数 且 CTR > 店 CTR 中位数 且 CVR > 店 CVR 中位数（正向样本）。",
        "B 池 = 消耗 ≥ 店消耗中位数 且 CTR < 店 CTR 中位数 且 CVR < 店 CVR 中位数（对比样本）。",
        "排除：无消耗、消耗低于有量门槛、消耗低于店中位数、CTR/CVR 一高一低或与中位数持平、"
        "展示或点击为 0/NULL（比率不可比）、超出每池上限。",
        "无直链的行不放进采集清单（拉不了），单独列在「无直链_拉不了」页；直链只取库内已解析出的真实值，"
        "不用素材ID拼。",
        f"本周素材总数：{len(rows)}；入选 A {sum(1 for r in rows if r['pool'] == POOL_A)} 条、"
        f"B {sum(1 for r in rows if r['pool'] == POOL_B)} 条；其中有直链 "
        f"{sum(1 for r in picks if r['douyinUrl'])} 条、无直链 {len(no_link)} 条。",
    ]
    empty_b = [med_names(adv, rows) for adv in medians
               if not any(r["pool"] == POOL_B for r in rows if r["advertiserId"] == adv)]
    if empty_b:
        notes.append(f"本周 B 池无样本的店铺（有量池内没有双低素材）：{'、'.join(empty_b)}。")
    empty_a = [med_names(adv, rows) for adv in medians
               if not any(r["pool"] == POOL_A for r in rows if r["advertiserId"] == adv)]
    if empty_a:
        notes.append(f"本周 A 池无样本的店铺：{'、'.join(empty_a)}。")
    for line in notes:
        ws6.append([line])
    ws6.column_dimensions["A"].width = 130

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_xlsx)


def med_names(adv: str, rows: list[dict]) -> str:
    for row in rows:
        if row["advertiserId"] == adv:
            return row["advertiserName"]
    return adv


def write_txt(path: Path, items: list[dict]) -> int:
    seen: set[str] = set()
    lines: list[str] = []
    for row in items:
        url = row["douyinUrl"].strip()
        if not url or url in seen:
            continue
        seen.add(url)
        lines.append(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return len(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="两池口径采样：A 正向 / B 对比，输出可批量采集的链接表（只读库）")
    parser.add_argument("--week", help="周内任意一天 YYYY-MM-DD，默认上一完整自然周")
    parser.add_argument("--top-per-pool", type=int, default=DEFAULT_TOP_PER_POOL, help="每店每池最多取几条，默认 10")
    parser.add_argument("--floor-cost", type=float, default=DEFAULT_FLOOR_COST, help="有量池消耗门槛，默认 50 元")
    parser.add_argument("--xlsx", help="直接指定该周的有消耗视频直链导出表（强制用导出表取数）")
    parser.add_argument("--source", choices=["auto", "db", "xlsx"], default="auto",
                        help="auto=有库就读库(只读)，否则用导出表；默认 auto")
    parser.add_argument("--out-dir", help="输出目录，默认 exports/")
    args = parser.parse_args()

    if args.week:
        anchor = date.fromisoformat(args.week)
        week_start = anchor - timedelta(days=anchor.weekday())
    else:
        week_start = last_complete_week_start()
    week_end = week_start + timedelta(days=6)
    tag = f"{week_start:%Y%m%d}-{week_end:%Y%m%d}"

    source_xlsx = Path(args.xlsx) if args.xlsx else EXPORT_DIR / f"有消耗视频直链_{tag}.xlsx"
    use_xlsx = bool(args.xlsx) or args.source == "xlsx" or (args.source == "auto" and not DB_PATH.exists())
    if use_xlsx:
        if not source_xlsx.exists():
            sys.exit(f"找不到该周导出表：{source_xlsx}（可先跑 export_week_video_links.py --week {week_start}）")
        rows = load_from_xlsx(source_xlsx)
        patched = patch_ratios_from_db(rows, week_start)
        origin = f"导出表 {source_xlsx.name}" + (f"（缺日的展示/点击已回库补 {patched} 条）" if patched else "")
    else:
        rows = load_from_db(week_start)
        origin = "只读库现算"

    rows = [r for r in rows if str(r.get("weekStart") or week_start.isoformat()) == week_start.isoformat()]
    if not rows:
        sys.exit(f"{week_start} 这一周没有任何有消耗素材记录，检查导出表或数据是否已落库。")

    medians = compute_store_medians(rows, args.floor_cost)
    classify(rows, medians, args.floor_cost)
    picks, no_link = rank_and_pick(rows, args.top_per_pool)

    out_dir = Path(args.out_dir) if args.out_dir else EXPORT_DIR
    out_xlsx = out_dir / f"两池样本_正向A_对比B_{tag}.xlsx"
    write_outputs(out_xlsx, picks, no_link, rows, medians, week_start, args.top_per_pool, args.floor_cost)

    txt_a = out_dir / f"采集链接_A池_{tag}.txt"
    txt_b = out_dir / f"采集链接_B池_{tag}.txt"
    n_a = write_txt(txt_a, [r for r in picks if r["pool"] == POOL_A])
    n_b = write_txt(txt_b, [r for r in picks if r["pool"] == POOL_B])

    print(f"数据来源：{origin}　周：{week_start} ~ {week_end}")
    print(f"有量池门槛 {args.floor_cost:g} 元　每池上限 {args.top_per_pool} 条")
    print(f"本周有消耗素材 {len(rows)} 条；入选 A {sum(1 for r in rows if r['pool'] == POOL_A)} 条、"
          f"B {sum(1 for r in rows if r['pool'] == POOL_B)} 条；其中可采集（有直链）A {n_a} / B {n_b}")

    grand = sum(m["costTotal"] for m in medians.values())
    print("\n按店铺（占比＝占该店本周消耗 / 占本周总消耗）：")
    for adv, med in sorted(medians.items(), key=lambda kv: -kv[1]["costTotal"]):
        line = (f"  {med_names(adv, rows)}({adv})\n"
                f"    本周消耗 {med['costTotal']:,.2f}｜有量池 {med['poolCount']} 条 {med['poolCost']:,.2f}"
                f"({med['poolCost'] / med['costTotal']:.1%})｜中位数 消耗 {med['cost']:,.2f}"
                f" CTR {med['ctr']:.2%} CVR {med['cvr']:.2%}")
        for pool in (POOL_A, POOL_B):
            items = [r for r in picks if r["advertiserId"] == adv and r["pool"] == pool]
            cost = sum(r["cost"] for r in items)
            share = (cost / med["costTotal"]) if med["costTotal"] else 0
            share_all = (cost / grand) if grand else 0
            line += f"\n    {pool} 池：{len(items)} 条，消耗 {cost:,.2f}（{share:.1%} / {share_all:.1%}）"
        print(line)

    print("\n无直链未进采集表（拉不了）：")
    if no_link:
        for row in no_link:
            print(f"  {row['advertiserName']} 池{row['pool']} 第{row['rank']}名 {row['materialId']} "
                  f"消耗 {row['cost']:,.2f}　{row['linkSource']}")
    else:
        print("  无")
    empty_b = [med_names(adv, rows) for adv in medians
               if not any(r["pool"] == POOL_B for r in rows if r["advertiserId"] == adv)]
    if empty_b:
        print(f"\nB 池无样本（有量池内没有双低素材）：{'、'.join(empty_b)}")
    print(f"\n明细：{out_xlsx}")
    print(f"A 池链接：{txt_a}（{n_a} 条）")
    print(f"B 池链接：{txt_b}（{n_b} 条）")


if __name__ == "__main__":
    main()
