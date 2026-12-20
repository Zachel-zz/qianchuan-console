"""测试/产品回归项（P1 分支修复守门）。

1. `/m0/status` 空库不再 500（KeyError: 'binding'）；
2. `/api/v1/batch/control-tasks` 响应体恒带 `partial` / `messages`（D27）：
   mock、上游部分失败、上游整体失败三条路径都要带；
3. 直播大屏调控任务明细同样带 partial（与批量页同一份取数）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.config import settings
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.advertising import Advertiser
from app.models.rbac import Role, User
from app.services import control_task_snapshot_service, live_board_service

ADVERTISER_ID = "1750433182156815"
PLAN_ID = "1765583559262259"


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
    control_task_snapshot_service.clear_all()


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
    db.add(
        Advertiser(
            advertiser_id=ADVERTISER_ID,
            name="测试店铺",
            status="active",
            auth_status="authorized",
        )
    )
    db.commit()
    db.refresh(user)
    return user


# ---------------- 1. /m0/status 空库 ----------------


def test_m0_status_on_empty_db_returns_full_structure(db):
    """空库时也要返回完整结构：旧实现缺 binding → 接口 500。"""
    from app.api.v1.m0 import m0_status

    user = _user(db)

    payload = m0_status(db=db, _=user)

    assert set(payload) >= {
        "generatedAt",
        "window",
        "readiness",
        "binding",
        "registry",
        "mixedScope",
        "tableStats",
        "topGaps",
    }
    assert payload["binding"]["denominator"] == 0
    assert payload["binding"]["rate"] == 0.0
    assert payload["binding"]["elements"]
    # 接口把 mixedScope 压成计数（int），空库应为 0
    assert payload["mixedScope"] == 0
    assert payload["tableStats"]["metric_registry"] == 0
    assert payload["readiness"]["state"] == "未就绪"
    # 空库与有数据分支的 readiness 结构必须一致，否则前端阈值提示会缺字段
    assert payload["readiness"]["thresholds"] == {"alert": 0.95, "stop": 0.80}
    # 商品覆盖必须随 /m0/status 返回（旧实现漏了这个键，前端整块显示「不可用」）
    assert "productCoverage" in payload
    assert payload["productCoverage"] is not None
    assert payload["degraded"] is False


def test_m0_status_degrades_instead_of_timing_out(db):
    """统计超预算：返回 partial/degraded（绑定率 null，不写 0），后台算完后面命中缓存。"""
    import time

    from app.services import m0_service

    m0_service.clear_status_cache()

    def slow_compute():
        time.sleep(0.5)
        return {
            "generatedAt": "2026-12-20T12:00:00",
            "window": None,
            "readiness": {"state": "就绪", "label": "口径就绪", "bindingRate": 1.0},
            "binding": {"denominator": 1, "allFour": 1, "rate": 1.0, "elements": {}},
            "mixedScope": {"count": 0, "rate": 0.0, "top": []},
            "productCoverage": {"todayCoverageRate": 1.0},
            "registry": {"total": 0, "complete": 0, "ready": 0, "pending": 0},
            "tableStats": {},
            "gaps": [],
        }

    started = time.monotonic()
    degraded = m0_service.status_payload(
        db, budget_seconds=0.05, background=True, compute=slow_compute
    )
    elapsed = time.monotonic() - started
    assert elapsed < 0.4  # 不会被慢统计拖住
    assert degraded["degraded"] is True
    assert degraded["readiness"]["state"] == "统计中"
    assert degraded["readiness"]["bindingRate"] is None
    assert degraded["binding"]["rate"] is None
    assert degraded["productCoverage"] is not None

    time.sleep(0.7)
    cached = m0_service.status_payload(db, budget_seconds=0.05, background=True)
    assert cached["cache"]["hit"] is True
    assert cached["readiness"]["state"] == "就绪"
    m0_service.clear_status_cache()


# ---------------- 2. /batch/control-tasks 恒带 partial ----------------


class _FakeControlTaskSource:
    def __init__(self, result: dict):
        self.result = result

    def fetch_control_tasks(self, *args, **kwargs):  # noqa: D102 - 测试替身
        return self.result


def _call_control_tasks(db, user):
    from app.api.v1.batch import control_tasks

    return control_tasks(
        advertiserId=ADVERTISER_ID,
        planId=PLAN_ID,
        marketingGoal="LIVE_PROM_GOODS",
        scene="",
        activeOnly=True,
        refresh=True,
        user=user,
        db=db,
    )


def test_control_tasks_mock_branch_has_partial(db, monkeypatch):
    user = _user(db)
    monkeypatch.setattr(settings, "data_source", "mock")

    payload = _call_control_tasks(db, user)

    assert payload["enabled"] is False
    assert payload["partial"] is False
    assert payload["messages"] == []


def test_control_tasks_partial_flag_passes_through(db, monkeypatch):
    """上游 partial=true：接口必须原样透传，不能吞掉。"""
    import app.api.v1.batch as batch_api

    user = _user(db)
    monkeypatch.setattr(settings, "data_source", "qianchuan")
    monkeypatch.setattr(
        batch_api,
        "get_metrics_source",
        lambda db_: _FakeControlTaskSource(
            {
                "status": SourceStatus.OK,
                "data": {
                    "items": [{"taskId": "1", "active": True, "materialIds": []}],
                    "activeCount": 1,
                    "partial": True,
                    "messages": ["SMART_BOOST 超频"],
                },
            }
        ),
    )

    payload = _call_control_tasks(db, user)

    assert payload["partial"] is True
    assert payload["messages"] == ["SMART_BOOST 超频"]
    assert payload["total"] == 1


def test_control_tasks_upstream_failure_degrades_with_partial(db, monkeypatch):
    """上游整体失败：降级 200 + partial=true，而不是 502 把字段全丢掉。"""
    import app.api.v1.batch as batch_api

    user = _user(db)
    monkeypatch.setattr(settings, "data_source", "qianchuan")
    monkeypatch.setattr(
        batch_api,
        "get_metrics_source",
        lambda db_: _FakeControlTaskSource(
            {"status": SourceStatus.ERROR, "code": 40100, "message": "40100 请求过于频繁"}
        ),
    )

    payload = _call_control_tasks(db, user)

    assert payload["enabled"] is False
    assert payload["partial"] is True
    assert "40100" in payload["messages"][0]
    assert payload["items"] == []


# ---------------- 3. 直播大屏调控任务明细 ----------------


def test_live_board_control_tasks_mock_has_partial(db, monkeypatch):
    monkeypatch.setattr(settings, "data_source", "mock")

    payload = live_board_service._control_tasks(db, ADVERTISER_ID, PLAN_ID)

    assert payload["available"] is False
    assert payload["partial"] is False
    assert payload["messages"] == []
