from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db.base import Base
import app.models  # noqa: F401  ensure all models are registered

HEADER = """-- 巨量千川多账户盯盘后台 · PostgreSQL 建表脚本
-- 由 SQLAlchemy 模型自动导出，与 backend/app/models 保持一致。
-- 用法：createdb qianchuan_ops && psql -d qianchuan_ops -f schema.sql
-- 注意：本地开发默认走 SQLite，启动时由 init_db 自动建表 + 灌种子数据。

BEGIN;

"""

FOOTER = """
COMMIT;
"""

parts = [HEADER]
dialect = postgresql.dialect()
for table in Base.metadata.sorted_tables:
    parts.append(str(CreateTable(table).compile(dialect=dialect)).strip() + ";\n")
    for index in table.indexes:
        parts.append(str(CreateIndex(index).compile(dialect=dialect)).strip() + ";\n")
    parts.append("\n")

parts.append(FOOTER)

print("".join(parts))
