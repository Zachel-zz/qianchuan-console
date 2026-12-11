"""数据源工厂：配置项 DATA_SOURCE 决定注入哪个实现，上层代码不感知。"""
from app.core.config import settings
from app.datasource.auth import resolve_access_token
from app.datasource.base import MetricsSource
from app.datasource.mock import MockSource
from app.datasource.qianchuan import QianchuanSource


def get_metrics_source(db) -> MetricsSource:
    if settings.data_source.lower() == "qianchuan":
        return QianchuanSource(db, access_token=resolve_access_token(db))
    return MockSource(db)
