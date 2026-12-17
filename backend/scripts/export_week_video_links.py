# -*- coding: utf-8 -*-
"""导出「自然周 · 各店铺有消耗视频素材的抖音直链清单」。

只读 SQLite（mode=ro），不写库、不调接口、不影响正在跑的服务。
数据来源：
- 消耗/展示/点击/订单/净成交：fact_material_daily（素材日表，按 plan_type 多行合并）
- aweme_item_id：bridge_plan_material（计划素材绑定，material_source=AWEME_VIDEO）
  → live_aweme_materials（授权抖音号主页素材池）→ 跨账户唯一匹配（同素材只在
  另一个账户登记过且值唯一才采用）。三条都没有就写「无直链」，不拿素材 ID 硬拼。
- 是否已拉片：diagnosis_video_insight（week_start = 本周周一）
- 是否已有本地原片：backend/data/video_cache/{账户}/{素材ID}.mp4

用法：
  python backend/scripts/export_week_video_links.py                # 上一完整自然周
  python backend/scripts/export_week_video_links.py --week 2026-11-30
  python backend/scripts/export_week_video_links.py --weeks 4      # 最近 4 个完整周
  python backend/scripts/export_week_video_links.py --out D:/x.xlsx
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
DB_PATH = BACKEND_DIR / "data" / "qianchuan_ops.db"
VIDEO_CACHE = BACKEND_DIR / "data" / "video_cache"
DEFAULT_OUT_DIR = PROJECT_DIR / "exports"

DOUYIN_VIDEO_URL = "https://www.douyin.com/video/{item_id}"

COLUMNS = [
    ("weekStart", "周起始(周一)", 14),
    ("weekEnd", "周结束(周日)", 14),
    ("advertiserId", "账户ID", 20),
    ("advertiserName", "账户/店铺名", 30),
    ("materialId", "素材ID", 22),
    ("materialName", "素材名称", 46),
    ("awemeItemId", "抖音aweme_item_id", 22),
    ("douyinUrl", "抖音直链", 46),
    ("linkSource", "直链来源", 18),
    ("cost", "消耗", 12),
    ("show", "展示", 12),
    ("click", "点击", 10),
    ("order", "订单", 9),
    ("settleAmount", "净成交金额", 13),
    ("roi", "ROI（净成交/消耗）", 16),
    ("costDays", "有消耗天数", 12),
    ("firstCostDate", "首次有消耗日期", 15),
    ("lastCostDate", "最后有消耗日期", 15),
    ("pulled", "是否已拉片", 11),
    ("pullStatus", "拉片状态", 11),
    ("hasLocal", "是否已有本地原片", 15),
    ("localPath", "本地原片路径", 52),
]


def connect_ro() -> sqlite3.Connection:
    if not DB_PATH.exists():
        sys.exit(f"数据库不存在：{DB_PATH}")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def last_complete_week_start(today: date | None = None) -> date:
    today = today or date.today()
    this_monday = today - timedelta(days=today.weekday())
    return this_monday - timedelta(days=7)


def fetch_weekly_materials(con: sqlite3.Connection, weeks: list[date]) -> list[dict]:
    """按 (周, 账户, 素材) 汇总，只保留周消耗 > 0 的素材。"""
    rows: list[dict] = []
    for week_start in weeks:
        week_end = week_start + timedelta(days=6)
        sql = """
            SELECT advertiser_id, material_id,
                   MAX(NULLIF(material_name, '')) AS material_name,
                   SUM(cost) AS cost,
                   SUM(order_count) AS orders,
                   SUM(show_cnt) AS shows,
                   SUM(click_cnt) AS clicks,
                   SUM(settle_amount) AS settle,
                   SUM(gmv) AS gmv,
                   SUM(CASE WHEN show_cnt IS NULL THEN 1 ELSE 0 END) AS show_null_rows,
                   SUM(CASE WHEN click_cnt IS NULL THEN 1 ELSE 0 END) AS click_null_rows,
                   COUNT(DISTINCT CASE WHEN cost > 0 THEN stat_date END) AS cost_days,
                   MIN(CASE WHEN cost > 0 THEN stat_date END) AS first_cost_date,
                   MAX(CASE WHEN cost > 0 THEN stat_date END) AS last_cost_date
            FROM fact_material_daily
            WHERE stat_date BETWEEN ? AND ?
            GROUP BY advertiser_id, material_id
            HAVING SUM(cost) > 0
        """
        for r in con.execute(sql, (week_start.isoformat(), week_end.isoformat())):
            cost = float(r["cost"] or 0)
            settle = float(r["settle"] or 0)
            rows.append(
                {
                    "weekStart": week_start.isoformat(),
                    "weekEnd": week_end.isoformat(),
                    "advertiserId": str(r["advertiser_id"]),
                    "materialId": str(r["material_id"]),
                    "materialName": r["material_name"] or "",
                    "cost": cost,
                    "order": float(r["orders"] or 0),
                    "show": None if r["show_null_rows"] else int(r["shows"] or 0),
                    "click": None if r["click_null_rows"] else int(r["clicks"] or 0),
                    "settleAmount": settle,
                    "roi": (settle / cost) if cost else None,
                    "costDays": int(r["cost_days"] or 0),
                    "firstCostDate": r["first_cost_date"] or "",
                    "lastCostDate": r["last_cost_date"] or "",
                }
            )
    return rows


def load_aweme_maps(con: sqlite3.Connection):
    """返回 (bridge映射, 主页池映射, 跨账户唯一映射, 有无 AWEME_VIDEO 来源)。"""
    bridge: dict[tuple[str, str], set[str]] = {}
    bridge_sources: dict[tuple[str, str], set[str]] = {}
    for r in con.execute(
        "SELECT advertiser_id, material_id, material_source, aweme_item_id, material_name "
        "FROM bridge_plan_material"
    ):
        key = (str(r["advertiser_id"]), str(r["material_id"]))
        bridge_sources.setdefault(key, set()).add(str(r["material_source"] or ""))
        value = str(r["aweme_item_id"] or "").strip()
        if value:
            bridge.setdefault(key, set()).add(value)

    pool: dict[tuple[str, str], set[str]] = {}
    by_material: dict[str, set[str]] = {}
    for r in con.execute(
        "SELECT advertiser_id, material_id, aweme_item_id FROM live_aweme_materials "
        "WHERE aweme_item_id <> ''"
    ):
        key = (str(r["advertiser_id"]), str(r["material_id"]))
        value = str(r["aweme_item_id"]).strip()
        pool.setdefault(key, set()).add(value)
        by_material.setdefault(str(r["material_id"]), set()).add(value)
    return bridge, bridge_sources, pool, by_material


def resolve_link(
    advertiser_id: str,
    material_id: str,
    bridge: dict,
    bridge_sources: dict,
    pool: dict,
    by_material: dict,
) -> tuple[str, str, str]:
    """返回 (aweme_item_id, 抖音直链, 直链来源)；解析不出时后两项为空/无直链。"""
    key = (advertiser_id, material_id)
    sources = bridge_sources.get(key) or set()
    values = bridge.get(key) or set()
    # 只认抖音号原生视频（AWEME_VIDEO）的绑定，本地上传素材没有主页作品
    if "AWEME_VIDEO" in sources and len(values) == 1:
        aweme = next(iter(values))
        return aweme, DOUYIN_VIDEO_URL.format(item_id=aweme), "计划素材绑定"
    if "AWEME_VIDEO" in sources and len(values) > 1:
        return "", "", "无直链(绑定不唯一)"

    values = pool.get(key) or set()
    if len(values) == 1:
        aweme = next(iter(values))
        return aweme, DOUYIN_VIDEO_URL.format(item_id=aweme), "主页素材池"
    if len(values) > 1:
        return "", "", "无直链(池内不唯一)"

    values = by_material.get(material_id) or set()
    if len(values) == 1:
        aweme = next(iter(values))
        return aweme, DOUYIN_VIDEO_URL.format(item_id=aweme), "跨账户唯一匹配"
    if len(values) > 1:
        return "", "", "无直链(跨账户不唯一)"
    if "AD" in sources:
        return "", "", "无直链(本地上传素材)"
    return "", "", "无直链"


def load_pull_status(con: sqlite3.Connection, weeks: list[date]) -> dict[tuple[str, str, str], tuple[str, str]]:
    result: dict[tuple[str, str, str], tuple[str, str]] = {}
    for week_start in weeks:
        for r in con.execute(
            "SELECT advertiser_id, material_id, status, error FROM diagnosis_video_insight "
            "WHERE week_start = ?",
            (week_start.isoformat(),),
        ):
            key = (week_start.isoformat(), str(r["advertiser_id"]), str(r["material_id"]))
            result[key] = (str(r["status"] or ""), str(r["error"] or ""))
    return result


def load_video_cache() -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    if not VIDEO_CACHE.exists():
        return index
    for path in VIDEO_CACHE.rglob("*.mp4"):
        index.setdefault(path.stem, []).append(str(path.relative_to(PROJECT_DIR)))
    return index


def collect_gaps(con: sqlite3.Connection, weeks: list[date], advertisers: dict[str, str]) -> list[dict]:
    """按 (周, 账户) 核对日粒度数据是否齐全，缺失日期如实列出。"""
    confirmed = set()
    for r in con.execute(
        "SELECT advertiser_id, stat_date FROM catalog_no_data_dates "
        "WHERE domain = 'material'"
    ):
        confirmed.add((str(r["advertiser_id"]), str(r["stat_date"])))

    gaps: list[dict] = []
    for week_start in weeks:
        week_end = week_start + timedelta(days=6)
        present: dict[str, set[str]] = {}
        for r in con.execute(
            "SELECT advertiser_id, stat_date, COUNT(*) AS n FROM fact_material_daily "
            "WHERE stat_date BETWEEN ? AND ? GROUP BY 1, 2",
            (week_start.isoformat(), week_end.isoformat()),
        ):
            present.setdefault(str(r["advertiser_id"]), set()).add(str(r["stat_date"]))
        for advertiser_id, name in advertisers.items():
            have = present.get(advertiser_id) or set()
            missing, no_data = [], []
            for offset in range(7):
                day = (week_start + timedelta(days=offset)).isoformat()
                if day in have:
                    continue
                if (advertiser_id, day) in confirmed:
                    no_data.append(day)
                else:
                    missing.append(day)
            gaps.append(
                {
                    "weekStart": week_start.isoformat(),
                    "advertiserId": advertiser_id,
                    "advertiserName": name,
                    "daysWithData": len(have),
                    "missingDates": ",".join(missing),
                    "confirmedNoDataDates": ",".join(no_data),
                }
            )
    return gaps


def build_rows(con: sqlite3.Connection, weeks: list[date]):
    advertisers = {
        str(r["advertiser_id"]): str(r["name"])
        for r in con.execute("SELECT advertiser_id, name FROM advertisers")
    }
    bridge, bridge_sources, pool, by_material = load_aweme_maps(con)
    pulls = load_pull_status(con, weeks)
    cache_index = load_video_cache()

    rows = fetch_weekly_materials(con, weeks)
    for row in rows:
        adv, mid = row["advertiserId"], row["materialId"]
        row["advertiserName"] = advertisers.get(adv, adv)
        aweme, url, source = resolve_link(adv, mid, bridge, bridge_sources, pool, by_material)
        row["awemeItemId"] = aweme
        row["douyinUrl"] = url
        row["linkSource"] = source

        status, error = pulls.get((row["weekStart"], adv, mid), ("", ""))
        row["pulled"] = {"ok": "是", "failed": "是(失败)", "pending": "进行中"}.get(status, "否")
        row["pullStatus"] = status + (f"：{error}" if error else "") if status else ""

        candidates = cache_index.get(mid) or []
        exact = [p for p in candidates if p.split("\\")[-2:] == [adv, f"{mid}.mp4"]]
        if exact:
            row["hasLocal"], row["localPath"] = "有", exact[0]
        elif candidates:
            row["hasLocal"], row["localPath"] = "有(其他账户目录)", candidates[0]
        else:
            row["hasLocal"], row["localPath"] = "无", ""

    rows.sort(key=lambda r: (r["weekStart"], r["advertiserId"], -r["cost"]))
    return rows, advertisers, collect_gaps(con, weeks, advertisers)


def write_xlsx(path: Path, rows: list[dict], gaps: list[dict]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "有消耗视频直链"

    header_fill = PatternFill("solid", fgColor="1F3864")
    header_font = Font(color="FFFFFF", bold=True)
    ws.append([label for _, label, _ in COLUMNS])
    for idx, (_, _, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(idx)].width = width

    for row in rows:
        ws.append([row.get(key, "") for key, _, _ in COLUMNS])
        r = ws.max_row
        ws.cell(row=r, column=7).number_format = "@"
        ws.cell(row=r, column=5).number_format = "@"
        ws.cell(row=r, column=10).number_format = "#,##0.00"
        ws.cell(row=r, column=11).number_format = "#,##0"
        ws.cell(row=r, column=12).number_format = "#,##0"
        ws.cell(row=r, column=13).number_format = "#,##0"
        ws.cell(row=r, column=14).number_format = "#,##0.00"
        ws.cell(row=r, column=15).number_format = "0.00"
        link = row.get("douyinUrl") or ""
        if link:
            ws.cell(row=r, column=8).hyperlink = link
            ws.cell(row=r, column=8).font = Font(color="0563C1", underline="single")
        else:
            ws.cell(row=r, column=9).font = Font(color="C00000")

    ws.freeze_panes = "F2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{ws.max_row}"

    # 汇总：按账户 × 周
    ws2 = wb.create_sheet("汇总_店铺x周")
    headers = ["周起始", "周结束", "账户ID", "账户/店铺名", "视频行数", "有直链行数",
               "直链覆盖率", "消耗合计", "有直链消耗合计", "消耗覆盖率"]
    ws2.append(headers)
    for idx in range(1, len(headers) + 1):
        cell = ws2.cell(row=1, column=idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        groups.setdefault((row["weekStart"], row["advertiserId"]), []).append(row)
    for (week_start, advertiser_id), items in sorted(groups.items()):
        total = len(items)
        linked = [r for r in items if r["douyinUrl"]]
        cost = sum(r["cost"] for r in items)
        linked_cost = sum(r["cost"] for r in linked)
        ws2.append([
            week_start,
            items[0]["weekEnd"],
            advertiser_id,
            items[0]["advertiserName"],
            total,
            len(linked),
            (len(linked) / total) if total else 0,
            round(cost, 2),
            round(linked_cost, 2),
            (linked_cost / cost) if cost else 0,
        ])
    ws2.append([
        "合计", "", "", "",
        len(rows),
        sum(1 for r in rows if r["douyinUrl"]),
        (sum(1 for r in rows if r["douyinUrl"]) / len(rows)) if rows else 0,
        round(sum(r["cost"] for r in rows), 2),
        round(sum(r["cost"] for r in rows if r["douyinUrl"]), 2),
        (sum(r["cost"] for r in rows if r["douyinUrl"]) / sum(r["cost"] for r in rows)) if rows else 0,
    ])
    for r in range(2, ws2.max_row + 1):
        ws2.cell(row=r, column=7).number_format = "0.00%"
        ws2.cell(row=r, column=10).number_format = "0.00%"
        ws2.cell(row=r, column=8).number_format = "#,##0.00"
        ws2.cell(row=r, column=9).number_format = "#,##0.00"
    for idx, width in enumerate([14, 14, 20, 30, 10, 12, 11, 14, 16, 11], start=1):
        ws2.column_dimensions[get_column_letter(idx)].width = width
    ws2.freeze_panes = "A2"

    # 数据完整性：缺日如实列出，不用 0 补
    ws3 = wb.create_sheet("数据完整性")
    headers3 = ["周起始", "账户ID", "账户/店铺名", "有数据天数", "缺失日期(无记录)", "确认无投放日期"]
    ws3.append(headers3)
    for idx in range(1, len(headers3) + 1):
        cell = ws3.cell(row=1, column=idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for gap in gaps:
        ws3.append([
            gap["weekStart"],
            gap["advertiserId"],
            gap["advertiserName"],
            gap["daysWithData"],
            gap["missingDates"] or "无",
            gap["confirmedNoDataDates"] or "无",
        ])
    for idx, width in enumerate([14, 20, 30, 14, 40, 40], start=1):
        ws3.column_dimensions[get_column_letter(idx)].width = width
    ws3.freeze_panes = "A2"

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="导出自然周各店铺有消耗视频素材的抖音直链清单（只读库）")
    parser.add_argument("--week", help="任一周内的日期(YYYY-MM-DD)，自动归到该周周一")
    parser.add_argument("--weeks", type=int, default=1, help="导出最近 N 个完整自然周，默认 1")
    parser.add_argument("--out", help="输出 xlsx 路径")
    args = parser.parse_args()

    if args.week:
        anchor = date.fromisoformat(args.week)
        start = anchor - timedelta(days=anchor.weekday())
        weeks = [start - timedelta(days=7 * i) for i in range(args.weeks - 1, -1, -1)]
    else:
        last = last_complete_week_start()
        weeks = [last - timedelta(days=7 * i) for i in range(args.weeks - 1, -1, -1)]

    con = connect_ro()
    try:
        rows, advertisers, gaps = build_rows(con, weeks)
    finally:
        con.close()

    if args.out:
        out = Path(args.out)
    else:
        first, last = weeks[0], weeks[-1] + timedelta(days=6)
        tag = f"{first:%Y%m%d}-{last:%Y%m%d}"
        if len(weeks) > 1:
            tag += f"_{len(weeks)}周"
        out = DEFAULT_OUT_DIR / f"有消耗视频直链_{tag}.xlsx"

    write_xlsx(out, rows, gaps)

    total = len(rows)
    linked = sum(1 for r in rows if r["douyinUrl"])
    print(f"输出文件：{out}")
    print(f"账号数：{len(advertisers)}  周：{', '.join(w.isoformat() for w in weeks)}")
    print(f"总行数：{total}  有直链：{linked}（{linked / total:.1%}）" if total else "总行数：0")
    print("\n按店铺：")
    for advertiser_id, name in advertisers.items():
        items = [r for r in rows if r["advertiserId"] == advertiser_id]
        hit = sum(1 for r in items if r["douyinUrl"])
        cost = sum(r["cost"] for r in items)
        print(f"  {name}({advertiser_id})：{len(items)} 行，有直链 {hit}"
              f"（{hit / len(items):.1%}），消耗 {cost:,.2f}")
    if len(weeks) > 1:
        print("\n按周：")
        for week_start in weeks:
            items = [r for r in rows if r["weekStart"] == week_start.isoformat()]
            hit = sum(1 for r in items if r["douyinUrl"])
            print(f"  {week_start} 当周：{len(items)} 行，有直链 {hit}"
                  f"（{(hit / len(items)) if items else 0:.1%}）")
    bad_gaps = [g for g in gaps if g["missingDates"]]
    if bad_gaps:
        print("\n数据缺口（这些日期库里没有任何素材记录，未用 0 补）：")
        for gap in bad_gaps:
            print(f"  {gap['weekStart']} {gap['advertiserName']}({gap['advertiserId']})：{gap['missingDates']}")
    else:
        print("\n数据完整性：所选周内 5 个账户每日均有素材记录，无缺日。")


if __name__ == "__main__":
    main()
