"""导出五个店铺的标签清单：每个店铺一个 sheet（与导入约定一致）。

用法：cd backend 后执行 .venv\\Scripts\\python.exe scripts/export_tag_list.py
输出：docs/五个店铺标签清单.xlsx

素材数与近三天 ROI 不落表：真正执行追投时从后台实时取并排序。
sheet 名 = 店铺关键字，A 店铺关键字、B 店铺、C 标签名、D 标签关键词（留空给填写）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.services import material_tag_service
from app.services.feishu_command_service import STORE_ACCOUNT_IDS, STORE_KEYWORDS, STORE_ORDER

OUT = Path(__file__).resolve().parents[2] / "docs" / "五个店铺标签清单.xlsx"


def resolve_store(db, keyword: str) -> tuple[str, str]:
    target = STORE_KEYWORDS[keyword]
    # 账户名与群内叫法不一致的店铺（男装）按账户 ID 直连
    explicit_id = STORE_ACCOUNT_IDS.get(keyword)
    if explicit_id:
        row = db.scalar(select(Advertiser).where(Advertiser.advertiser_id == explicit_id))
        return (explicit_id, target) if row else ("", target)
    rows = db.scalars(select(Advertiser).where(Advertiser.status == "active")).all()
    for row in rows:
        name = row.name or ""
        if target in name or name in target:
            return str(row.advertiser_id), name
    for row in rows:
        if target[:4] and target[:4] in (row.name or ""):
            return str(row.advertiser_id), row.name or target
    return "", target


def style_sheet(ws) -> None:
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3B6E8F")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for column, width in zip("ABCD", (12, 34, 26, 20)):
        ws.column_dimensions[column].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:D{max(ws.max_row, 1)}"


def main() -> None:
    db = SessionLocal()
    rows_by_store: dict[str, list[tuple[str, str, str, str]]] = {}
    missing: list[tuple[str, str]] = []
    try:
        for keyword in STORE_ORDER:
            advertiser_id, store_name = resolve_store(db, keyword)
            if not advertiser_id:
                missing.append((keyword, store_name))
                rows_by_store[keyword] = []
                continue
            rows_by_store[keyword] = [
                (keyword, store_name, tag.get("name") or "", "")
                for tag in material_tag_service.list_tags(db, advertiser_id)
            ]
    finally:
        db.close()

    wb = Workbook()
    wb.remove(wb.active)
    headers = ["店铺关键字", "店铺", "标签名", "标签关键词"]
    for keyword in STORE_ORDER:
        ws = wb.create_sheet(keyword)
        ws.append(headers)
        for row in rows_by_store[keyword]:
            ws.append(list(row))
        style_sheet(ws)

    note = wb.create_sheet("说明")
    note["A1"] = "说明"
    note["A1"].font = Font(bold=True, size=12)
    note.append(["1. 每个店铺一个 sheet，sheet 名就是群里的店铺关键字；新增店铺时照此加 sheet。"])
    note.append(["2. 在 D 列「标签关键词」填写群里使用的说法，例如「飞鱼」；导入后生效。"])
    note.append(["3. 素材数与近三天 ROI 不落表：执行时从后台实时取，ROI 降序取前 10（≤10 全选）。"])
    note.append(["4. 同一店铺同一关键字对应多个标签会判为冲突，导入时跳过并回报。"])
    for keyword, store_name in missing:
        note.append([f"5. {keyword}（{store_name}）未在投放账户表中找到，标签未能导出。"])
    note.column_dimensions["A"].width = 110

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    for keyword in STORE_ORDER:
        print(f"[{keyword}] rows={len(rows_by_store[keyword])}")
    print(f"missing={missing}")
    print(f"saved: {OUT}")


if __name__ == "__main__":
    main()
