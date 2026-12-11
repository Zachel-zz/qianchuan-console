from datetime import datetime, timezone


def utcnow() -> datetime:
    """统一存储不带时区的 UTC 时间，兼容 PostgreSQL 与 SQLite。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def as_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
