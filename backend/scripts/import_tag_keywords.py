"""按店铺 sheet 导入「关键字 → 标签」映射。

用法：cd backend 后执行
    .venv\\Scripts\\python.exe scripts/import_tag_keywords.py "<xlsx 路径>"

表格约定：每个店铺一个 sheet，sheet 名就是店铺关键字（一店/二店/独束/小花/男装），
列为 A 店铺关键字、B 店铺、C 标签名、D 标签关键词；「说明」sheet 跳过。
导入时会把源表复制到 backend/data/tag_list_source.xlsx，供运行时按 mtime 重读。

规则：
- 同一店铺同一关键字命中多个标签 → 冲突，不写入映射（运行时回提示让用户说具体标签名）；
- 关键字为空的行跳过并回报；
- 标签名在当前标签列表里找不到 → 跳过并回报（标签可能已被删除重建）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal
from app.services import tag_keyword_service


def main() -> None:
    if len(sys.argv) < 2:
        print("用法：python scripts/import_tag_keywords.py <xlsx 路径>")
        raise SystemExit(1)
    source = Path(sys.argv[1])

    db = SessionLocal()
    try:
        _, stats, unknown_sheets = tag_keyword_service.import_file(db, source)
    finally:
        db.close()

    print(f"saved: {tag_keyword_service.CACHE_PATH}")
    print(f"source: {tag_keyword_service.SOURCE_PATH}")
    for key, stat in stats.items():
        print(
            f"[{key}] {stat['storeName']}（{stat['advertiserId'] or '无账户'}）"
            f" sheet={stat['sheet'] or '缺失'} 共 {stat['total']} 行，映射成功 {stat['mapped']} 条"
        )
        if stat["empty"]:
            print(f"  关键字为空 {len(stat['empty'])} 条：{'、'.join(stat['empty'])}")
        for item in stat["conflicts"]:
            print(f"  冲突：关键字「{item['keyword']}」→ {'、'.join(item['tags'])}（未写入映射）")
        if stat["missingTags"]:
            print(f"  标签不存在 {len(stat['missingTags'])} 条：{'、'.join(stat['missingTags'])}")
    if unknown_sheets:
        print(f"未识别的 sheet（已跳过）：{'、'.join(unknown_sheets)}")


if __name__ == "__main__":
    main()
