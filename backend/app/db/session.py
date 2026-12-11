import logging
import threading
import time
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.config import BACKEND_DIR, settings

logger = logging.getLogger(__name__)

# SQLite 写锁等待与重试：busy timeout 交给驱动先等，仍失败再短退避重试。
# 总退避 0.2+0.5=0.7 秒，避免拖慢 5 分钟快照周期。
SQLITE_BUSY_TIMEOUT_MS = 30000
WRITE_RETRY_ATTEMPTS = 3
WRITE_RETRY_DELAYS = (0.2, 0.5)

# 进程内写事务串行锁：任务级并行后网络请求并行，但 SQLite 只允许一个写者。
# 用 RLock 兼容 run_write 内部再次调用（如日志写入）。
WRITE_LOCK = threading.RLock()


def _resolve_url(url: str) -> str:
    """SQLite 相对路径统一按 backend 目录解析，保证任意工作目录启动一致。"""
    if not url.startswith("sqlite:///"):
        return url
    raw = url[len("sqlite:///") :]
    if raw.startswith(":memory:") or Path(raw).is_absolute():
        return url
    absolute = (BACKEND_DIR / raw).resolve()
    absolute.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{absolute.as_posix()}"


_connect_args = {}
if settings.database_url.startswith("sqlite"):
    _connect_args["check_same_thread"] = False
    # pysqlite 的 timeout 即 busy timeout（秒）
    _connect_args["timeout"] = SQLITE_BUSY_TIMEOUT_MS / 1000

engine = create_engine(
    _resolve_url(settings.database_url),
    pool_pre_ping=True,
    connect_args=_connect_args,
    future=True,
)

if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - 驱动回调
        cursor = dbapi_connection.cursor()
        try:
            # WAL：读不阻塞写、写不阻塞读，消除大部分 database is locked
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
        finally:
            cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def is_locked_error(exc: BaseException) -> bool:
    text = str(getattr(exc, "orig", exc)).lower()
    return "database is locked" in text or "database is busy" in text or "table is locked" in text


def run_write(db, apply, *, label: str = "写事务") -> bool:
    """执行一次写事务，SQLite 锁冲突时回滚并短退避重试。

    apply 必须是可重复执行的纯写函数（只 add/赋值，不 commit）：重试前会 rollback，
    上一轮的未提交改动已丢弃，重新执行不会产生重复数据。
    返回是否提交成功；最终失败会记 ERROR 日志，由调用方决定后续（不抛出）。
    """
    with WRITE_LOCK:
        for attempt in range(1, WRITE_RETRY_ATTEMPTS + 1):
            try:
                apply()
                db.commit()
                return True
            except OperationalError as exc:
                try:
                    db.rollback()
                except Exception:
                    pass
                if not is_locked_error(exc) or attempt >= WRITE_RETRY_ATTEMPTS:
                    logger.error(
                        "写事务失败：%s（第 %d/%d 次）%s", label, attempt, WRITE_RETRY_ATTEMPTS, exc
                    )
                    return False
                delay = WRITE_RETRY_DELAYS[min(attempt - 1, len(WRITE_RETRY_DELAYS) - 1)]
                logger.warning(
                    "写事务锁冲突，%.1fs 后重试：%s（第 %d/%d 次）",
                    delay,
                    label,
                    attempt,
                    WRITE_RETRY_ATTEMPTS,
                )
                time.sleep(delay)
        return False


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
