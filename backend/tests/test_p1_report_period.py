"""P1-4 全域历史冷备 + 分区筛选。

派工验收：
- 冷备可回溯某日；
- 默认合计不含全域期间；
- 响应回显分区。

另守门：C-2 未定 → 不设默认分区，未传 data_period 必须 400 并回提示可选值；
冷备只写不读（不写 metric_points、不参与默认合计）。
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.config import settings
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.metrics import FactReportPeriodDaily, MetricPoint, SyncRun
from app.models.ops import AuditLog
from app.models.rbac import Role, User
from app.services import report_period_service
from app.services.report_period_service import ReportPeriodError

ADVERTISER_ID = "1750433182156815"
DAY = date(2026, 6, 1)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _user(db) -> User:
    role = Role(code="admin", name="管理员")
    db.add(role)
    db.flush()
    user = User(
        username="admin1",
        name="管理员",
        password_hash="x",
        role_id=role.id,
        data_scope="all",
        status="active",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


class _FakePeriodSource:
    """假真实源：按分区/口径返回固定汇总，并记录请求参数。"""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[tuple] = []

    def fetch_scope_summary(self, advertiser_id, start_date, end_date, data_period, promotion_scope):
        self.calls.append((advertiser_id, start_date, data_period, promotion_scope))
        if self.fail:
            return {"status": SourceStatus.ERROR, "code": 40100, "message": "40100 请求过于频繁"}
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {
                "cost": 100.0 if promotion_scope == "live" else 50.0,
                "revenue": 300.0,
                "orders": 3,
                "settleAmount": 200.0,
                "settleOrders": 2,
                "refundAmount": 10.0,
                "refundOrders": 1,
                "roi": 2.0,
            },
        }


def _use_source(monkeypatch, source) -> None:
    monkeypatch.setattr(report_period_service, "get_metrics_source", lambda db_: source)
    monkeypatch.setattr(settings, "data_source", "qianchuan")


# ---------------- 分区字典：不设默认 ----------------


def test_options_have_no_default_partition():
    payload = report_period_service.options()

    assert payload["allowedValues"] == ["OVER_ALL_DATA", "UNI_DATA", "ALL_DATA"]
    # C-2 未定：绝不返回默认分区
    assert payload["default"] is None
    assert payload["requiresExplicit"] is True
    assert payload["coldBackupDataPeriod"] == "UNI_DATA"
    assert payload["maxSyncDays"] == 31
    assert [item["value"] for item in payload["options"] if item["coldBackup"]] == ["UNI_DATA"]


def test_require_data_period_rejects_empty_with_allowed_values():
    with pytest.raises(ReportPeriodError) as exc:
        report_period_service.require_data_period("")

    assert exc.value.status_code == 400
    assert "必须显式指定 data_period" in exc.value.message
    assert "UNI_DATA" in exc.value.message
    assert "OVER_ALL_DATA" in exc.value.message


def test_require_data_period_rejects_unknown_value():
    with pytest.raises(ReportPeriodError) as exc:
        report_period_service.require_data_period("HALF_YEAR")

    assert "不支持的 data_period" in exc.value.message


# ---------------- 同步：只写冷备分区 ----------------


def test_sync_writes_only_cold_backup_partition(db, monkeypatch):
    user = _user(db)
    source = _FakePeriodSource()
    _use_source(monkeypatch, source)

    result = report_period_service.sync_history(
        db, [ADVERTISER_ID], DAY, date(2026, 6, 2), user=user
    )

    assert result["written"] == 4  # 2 天 × 2 个口径
    assert result["dataPeriod"] == "UNI_DATA"
    assert result["onlyWrite"] is True
    # 请求必须显式带 UNI_DATA，不能跟随 settings.report_data_period（OVER_ALL_DATA）
    assert all(call[2] == "UNI_DATA" for call in source.calls)
    rows = db.scalars(select(FactReportPeriodDaily)).all()
    assert len(rows) == 4
    assert {row.data_period for row in rows} == {"UNI_DATA"}
    assert {row.promotion_scope for row in rows} == {"live", "product"}
    # 只写不读：不得写入业务指标表
    assert db.scalars(select(MetricPoint)).all() == []
    # 一轮同步只留一条 SyncRun + 一条审计
    assert len(db.scalars(select(SyncRun)).all()) == 1
    assert len(db.scalars(select(AuditLog)).all()) == 1


def test_sync_is_idempotent(db, monkeypatch):
    user = _user(db)
    _use_source(monkeypatch, _FakePeriodSource())

    report_period_service.sync_history(db, [ADVERTISER_ID], DAY, DAY, user=user)
    report_period_service.sync_history(db, [ADVERTISER_ID], DAY, DAY, user=user)

    rows = db.scalars(select(FactReportPeriodDaily)).all()
    assert len(rows) == 2  # 同一天两个口径，重复同步只更新不新增


def test_sync_collects_errors_without_aborting(db, monkeypatch):
    user = _user(db)
    _use_source(monkeypatch, _FakePeriodSource(fail=True))

    result = report_period_service.sync_history(db, [ADVERTISER_ID], DAY, DAY, user=user)

    assert result["written"] == 0
    assert result["errorCount"] == 2
    assert "40100" in result["errors"][0]
    assert db.scalars(select(FactReportPeriodDaily)).all() == []


def test_sync_rejects_too_long_span(db, monkeypatch):
    user = _user(db)
    _use_source(monkeypatch, _FakePeriodSource())

    with pytest.raises(ReportPeriodError) as exc:
        report_period_service.sync_history(
            db, [ADVERTISER_ID], date(2026, 5, 1), date(2026, 6, 30), user=user
        )

    assert "单次最多同步" in exc.value.message


def test_sync_rejects_mock_data_source(db, monkeypatch):
    user = _user(db)
    _use_source(monkeypatch, _FakePeriodSource())
    monkeypatch.setattr(settings, "data_source", "mock")

    with pytest.raises(ReportPeriodError) as exc:
        report_period_service.sync_history(db, [ADVERTISER_ID], DAY, DAY, user=user)

    assert exc.value.status_code == 409


# ---------------- 回溯：某日可查、回显分区、默认合计不含全域期间 ----------------


def _seed(db, monkeypatch, days=(DAY,)) -> None:
    user = _user(db)
    _use_source(monkeypatch, _FakePeriodSource())
    report_period_service.sync_history(db, [ADVERTISER_ID], days[0], days[-1], user=user)


def test_query_single_day_lookup(db, monkeypatch):
    _seed(db, monkeypatch)

    payload = report_period_service.query(db, "UNI_DATA", DAY, DAY, advertiser_id=ADVERTISER_ID)

    assert payload["rowCount"] == 2
    assert payload["dataPeriod"] == "UNI_DATA"
    assert payload["dataPeriodLabel"] == "全域期间（升级前历史）"
    assert payload["isColdBackup"] is True
    assert {item["statDate"] for item in payload["items"]} == {"2026-06-01"}
    # 区间合计：直播 100 + 商品 50
    assert payload["totals"]["cost"] == 150.0
    assert payload["totals"]["settleAmount"] == 400.0
    assert payload["totals"]["roi"] == pytest.approx(400.0 / 150.0, rel=1e-4)


def test_query_declares_default_totals_exclude_cold_backup(db, monkeypatch):
    _seed(db, monkeypatch)

    payload = report_period_service.query(db, "UNI_DATA", DAY, DAY, advertiser_id=ADVERTISER_ID)

    assert payload["defaultTotalsExclude"] is True
    assert payload["excludedDataPeriods"] == ["UNI_DATA"]
    # C-2 未定：不返回默认分区
    assert payload["defaultDataPeriod"] is None


def test_default_partition_does_not_contain_cold_backup(db, monkeypatch):
    """默认口径（OVER_ALL_DATA）查询不能看到全域期间冷备：两阶段绝不相加。"""
    _seed(db, monkeypatch)

    payload = report_period_service.query(
        db, "OVER_ALL_DATA", DAY, DAY, advertiser_id=ADVERTISER_ID
    )

    assert payload["rowCount"] == 0
    assert payload["totals"]["cost"] is None
    assert payload["isColdBackup"] is False


def test_query_requires_explicit_period(db, monkeypatch):
    _seed(db, monkeypatch)

    with pytest.raises(ReportPeriodError) as exc:
        report_period_service.query(db, "", DAY, DAY, advertiser_id=ADVERTISER_ID)

    assert exc.value.status_code == 400


def test_coverage_lists_frozen_range(db, monkeypatch):
    _seed(db, monkeypatch, days=(DAY, date(2026, 6, 2)))

    payload = report_period_service.coverage(db, "UNI_DATA")

    assert payload["dataPeriod"] == "UNI_DATA"
    assert payload["advertisers"][0]["advertiserId"] == ADVERTISER_ID
    assert payload["advertisers"][0]["firstDate"] == "2026-06-01"
    assert payload["advertisers"][0]["lastDate"] == "2026-06-02"
    assert payload["advertisers"][0]["rows"] == 4


# ---------------- 接口层：未传 data_period 返回 400 ----------------


def test_api_returns_400_when_data_period_missing(db, monkeypatch):
    from app.api.v1.system import report_period_query

    user = _user(db)

    with pytest.raises(HTTPException) as exc:
        report_period_query(
            data_period="",
            startDate=DAY,
            endDate=DAY,
            advertiserId=ADVERTISER_ID,
            promotionScope="",
            user=user,
            db=db,
        )

    assert exc.value.status_code == 400
    assert "UNI_DATA" in exc.value.detail
    assert "必须显式指定 data_period" in exc.value.detail


def test_api_returns_partition_echo(db, monkeypatch):
    from app.api.v1.system import report_period_query

    _seed(db, monkeypatch)
    user = db.scalars(select(User)).first()

    payload = report_period_query(
        data_period="UNI_DATA",
        startDate=DAY,
        endDate=DAY,
        advertiserId=ADVERTISER_ID,
        promotionScope="live",
        user=user,
        db=db,
    )

    assert payload["dataPeriod"] == "UNI_DATA"
    assert payload["rowCount"] == 1
    assert payload["items"][0]["promotionScope"] == "live"
