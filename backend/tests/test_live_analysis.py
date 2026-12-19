"""直播分析后端测试（全离线）：场次 upsert、分页、时区、素材分摊、权限。

不发起任何真实千川请求：A/B 取数函数整体 monkeypatch，素材小时桶也直接注入。
ASGI 请求用最小自建 harness（环境未装 httpx，不能用 fastapi TestClient）。
"""
import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  注册全部模型
from app.api.deps import get_current_user
from app.api.v1 import live_analysis as api
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.db.session import get_db
from app.models.advertising import Advertiser
from app.models.live import LiveMaterialPoolItem, LivePlanStatusEvent
from app.models.live_analysis import DimLiveRoomSession, FactLiveRoomSessionMetrics
from app.services import live_analysis_service as svc
from app.services import live_analysis_scheduler

BJ = timedelta(hours=8)


def _utc(local: datetime) -> datetime:
    return local - BJ


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _advertiser(db, advertiser_id: str, name: str) -> Advertiser:
    row = Advertiser(advertiser_id=advertiser_id, name=name)
    db.add(row)
    db.commit()
    return row


def _session(
    db,
    advertiser_id: str,
    room_id: str,
    start_local: datetime,
    end_local: datetime | None,
    *,
    status: str = "END",
    cost: float | None = None,
    stat_date: date | None = None,
) -> DimLiveRoomSession:
    row = DimLiveRoomSession(
        advertiser_id=advertiser_id,
        room_id=room_id,
        room_start_at=_utc(start_local),
        room_end_at=_utc(end_local) if end_local else None,
        room_status=status,
        stat_date=stat_date or start_local.date(),
        start_time_raw=start_local.strftime("%Y-%m-%d %H:%M:%S"),
        end_time_raw=end_local.strftime("%Y-%m-%d %H:%M:%S") if end_local else "",
    )
    db.add(row)
    if cost is not None:
        db.add(
            FactLiveRoomSessionMetrics(
                advertiser_id=advertiser_id,
                room_id=room_id,
                stat_date=row.stat_date,
                cost=cost,
                gmv=cost * 2,
                roi=2.0,
                pay_order_count=10,
                settle_amount=cost * 1.5,
                pull_status="ok",
                fetched_at=datetime(2026, 12, 18, 2, 0),
            )
        )
    db.commit()
    return row


# ---------------------------------------------------------------------------
# 场次同步：幂等 upsert / 双值保留
# ---------------------------------------------------------------------------


def test_sync_is_idempotent_and_updates_metrics(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    state = {"cost": 100.0, "ad_cost": 111.0}

    class _FakeSource:
        def __init__(self, _db, access_token=""):
            pass

        def fetch_aweme_authorized(self, advertiser_id):
            return {"status": SourceStatus.OK, "data": {"awemes": [{"awemeId": "aw-1"}]}}

    def fake_sessions(advertiser_id, aweme_ids, start_date, end_date, token):
        return {
            "status": SourceStatus.OK,
            "sessions": [
                {
                    "room_id": "room-1",
                    "room_create_time": "2026-12-18 10:00:00",
                    "room_finish_time": "2026-12-18 12:00:00",
                    "room_status": "END",
                    "room_title": "首场",
                    "fields": {"std_ad_cost_amount_td": state["ad_cost"]},
                }
            ],
            "errors": [],
        }

    def fake_metrics(advertiser_id, room_id, start_local, end_local, token):
        return {
            "status": SourceStatus.OK,
            "rows": [{"room_id": room_id, "stat_datetime": room_id}],
            "totals": {
                "stat_cost_for_roi2": state["cost"],
                "total_pay_order_gmv_for_roi2": state["cost"] * 3,
                "total_prepay_and_pay_order_roi2": 3.0,
                "total_pay_order_count_for_roi2": 12,
                "total_order_settle_amount_for_roi2_1h": 200.0,
                "total_order_settle_count_for_roi2_1h": 8,
                "total_prepay_and_pay_settle_roi2_1h": 2.5,
                "total_refund_order_gmv_for_roi2_1h_all": 20.0,
                "total_refund_order_count_for_roi2_1h": 2,
            },
            "stat_datetime": room_id,
            "roi_from_platform": True,
        }

    monkeypatch.setattr(svc, "QianchuanSource", _FakeSource)
    monkeypatch.setattr(svc, "fetch_room_sessions", fake_sessions)
    monkeypatch.setattr(svc, "fetch_room_metrics", fake_metrics)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")

    first = svc.sync_advertiser(db, "1001", date(2026, 12, 18), date(2026, 12, 18))
    assert first["sessions"]["created"] == 1
    assert db.scalar(select(func.count()).select_from(DimLiveRoomSession)) == 1
    fact = db.scalars(select(FactLiveRoomSessionMetrics)).one()
    assert fact.cost == 100.0
    assert fact.ad_cost_raw == 111.0
    assert fact.ad_cost_unit == "unknown"
    assert fact.pull_status == "ok"
    assert fact.stat_date == date(2026, 12, 18)
    assert fact.stat_datetime_raw == "room-1"

    state.update(cost=150.0, ad_cost=160.0)
    second = svc.sync_advertiser(db, "1001", date(2026, 12, 18), date(2026, 12, 18))
    assert second["sessions"]["updated"] == 1
    assert db.scalar(select(func.count()).select_from(DimLiveRoomSession)) == 1
    assert db.scalar(select(func.count()).select_from(FactLiveRoomSessionMetrics)) == 1
    fact = db.scalars(select(FactLiveRoomSessionMetrics)).one()
    assert fact.cost == 150.0
    assert fact.ad_cost_raw == 160.0


def test_start_time_jitter_reuses_same_row(db, monkeypatch):
    """A 把开播时间修正了几分钟：沿用原行，不能让同一场次出现两行。"""
    _advertiser(db, "1001", "账户一")
    start = {"value": "2026-12-18 10:00:00"}

    class _FakeSource:
        def __init__(self, _db, access_token=""):
            pass

        def fetch_aweme_authorized(self, advertiser_id):
            return {"status": SourceStatus.OK, "data": {"awemes": [{"awemeId": "aw-1"}]}}

    monkeypatch.setattr(svc, "QianchuanSource", _FakeSource)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "fetch_room_sessions",
        lambda *args, **kwargs: {
            "status": SourceStatus.OK,
            "sessions": [
                {
                    "room_id": "room-j",
                    "room_create_time": start["value"],
                    "room_finish_time": "2026-12-18 12:00:00",
                    "room_status": "END",
                }
            ],
            "errors": [],
        },
    )
    svc.sync_sessions(db, "1001", date(2026, 12, 18), date(2026, 12, 18), token="t")
    start["value"] = "2026-12-18 10:03:00"
    second = svc.sync_sessions(db, "1001", date(2026, 12, 18), date(2026, 12, 18), token="t")
    assert second["created"] == 0
    assert second["updated"] == 1
    assert db.scalar(select(func.count()).select_from(DimLiveRoomSession)) == 1
    row = db.scalars(select(DimLiveRoomSession)).one()
    assert row.room_start_at == _utc(datetime(2026, 12, 18, 10, 3))


def test_window_mismatch_keeps_both_values(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    base = _utc(datetime(2026, 12, 18, 9, 40, 0))
    db.add(
        LivePlanStatusEvent(
            advertiser_id="1001", status="DELIVERY_OK", prev_status="", observed_at=base
        )
    )
    db.add(
        LivePlanStatusEvent(
            advertiser_id="1001",
            status="LIVE_ROOM_OFF",
            prev_status="DELIVERY_OK",
            observed_at=base + timedelta(hours=2),
        )
    )
    db.commit()

    class _FakeSource:
        def __init__(self, _db, access_token=""):
            pass

        def fetch_aweme_authorized(self, advertiser_id):
            return {"status": SourceStatus.OK, "data": {"awemes": [{"awemeId": "aw-1"}]}}

    monkeypatch.setattr(svc, "QianchuanSource", _FakeSource)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "fetch_room_sessions",
        lambda *args, **kwargs: {
            "status": SourceStatus.OK,
            "sessions": [
                {
                    "room_id": "room-2",
                    "room_create_time": "2026-12-18 10:00:00",
                    "room_finish_time": "2026-12-18 12:00:00",
                    "room_status": "END",
                    "fields": {"std_ad_cost_amount_td": 10},
                }
            ],
            "errors": [],
        },
    )
    result = svc.sync_sessions(db, "1001", date(2026, 12, 18), date(2026, 12, 18), token="t")
    assert result["created"] == 1
    row = db.scalars(select(DimLiveRoomSession)).one()
    assert row.window_mismatch is True
    assert row.room_start_at == _utc(datetime(2026, 12, 18, 10, 0))
    assert row.status_event_at == base
    assert "相差 20 分钟" in row.mismatch_reason


# ---------------------------------------------------------------------------
# 时区：北京日切、跨零点归开播日
# ---------------------------------------------------------------------------


def test_cross_midnight_session_belongs_to_start_day(db):
    _advertiser(db, "1001", "账户一")
    normalized = svc._normalize_session(
        {
            "room_id": "room-x",
            "room_create_time": "2026-12-18 23:30:00",
            "room_finish_time": "2026-12-19 00:20:00",
            "room_status": "END",
        },
        date(2026, 12, 19),
    )
    assert normalized["stat_date"] == date(2026, 12, 18)
    assert normalized["room_start_at"] == datetime(2026, 12, 18, 15, 30)
    assert normalized["room_end_at"] == datetime(2026, 12, 18, 16, 20)

    _session(db, "1001", "room-x", datetime(2026, 12, 18, 23, 30), datetime(2026, 12, 19, 0, 20), cost=50)
    hit = svc.list_sessions(db, ["1001"], date(2026, 12, 18), date(2026, 12, 18))
    miss = svc.list_sessions(db, ["1001"], date(2026, 12, 19), date(2026, 12, 19))
    assert hit["total"] == 1
    assert hit["items"][0]["statDate"] == "2026-12-18"
    assert hit["items"][0]["startAt"] == "2026-12-18 23:30:00"
    assert hit["items"][0]["durationMinutes"] == 50.0
    assert miss["total"] == 0


def test_session_without_start_time_falls_back_to_query_day():
    normalized = svc._normalize_session(
        {"room_id": "room-y", "room_status": "LIVING"}, date(2026, 12, 18)
    )
    assert normalized["start_basis"] == "fallback_day"
    assert normalized["room_start_at"] == _utc(datetime(2026, 12, 18, 0, 0))


# ---------------------------------------------------------------------------
# 分页 / 排序 / 多账户隔离
# ---------------------------------------------------------------------------


def test_pagination_and_order(db):
    _advertiser(db, "1001", "账户一")
    _advertiser(db, "1002", "账户二")
    _session(db, "1001", "r1", datetime(2026, 12, 18, 9, 0), datetime(2026, 12, 18, 10, 0), cost=10)
    _session(db, "1001", "r2", datetime(2026, 12, 18, 20, 0), datetime(2026, 12, 18, 21, 0), cost=20)
    _session(db, "1002", "r3", datetime(2026, 12, 18, 15, 0), datetime(2026, 12, 18, 16, 0), cost=30)

    page1 = svc.list_sessions(db, ["1001", "1002"], date(2026, 12, 18), date(2026, 12, 18), 1, 2)
    assert page1["total"] == 3
    assert [item["roomId"] for item in page1["items"]] == ["r2", "r3"]
    page2 = svc.list_sessions(db, ["1001", "1002"], date(2026, 12, 18), date(2026, 12, 18), 2, 2)
    assert [item["roomId"] for item in page2["items"]] == ["r1"]

    only_one = svc.list_sessions(db, ["1001"], date(2026, 12, 18), date(2026, 12, 18), 1, 10)
    assert only_one["total"] == 2
    assert {item["advertiserId"] for item in only_one["items"]} == {"1001"}

    empty = svc.list_sessions(db, [], date(2026, 12, 18), date(2026, 12, 18), 1, 10)
    assert empty["total"] == 0


def test_sync_failure_is_isolated_per_account(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _advertiser(db, "1002", "账户二")

    def fake_sessions(_db, advertiser_id, start_date, end_date, *, token=""):
        if advertiser_id == "1001":
            raise RuntimeError("模拟平台超时")
        return {"advertiserId": advertiser_id, "sessions": 0, "errors": []}

    monkeypatch.setattr(live_analysis_scheduler.live_analysis_service, "sync_sessions", fake_sessions)
    result = live_analysis_scheduler._run_phase(
        db, ["1001", "1002"], date(2026, 12, 18), date(2026, 12, 18), "sessions"
    )
    assert result["accounts"] == 2
    assert result["ok"] == 1
    assert any("1001" in item for item in result["errors"])


# ---------------------------------------------------------------------------
# 素材分摊：估算 + 未归属 + 演出合计 = 场次消耗
# ---------------------------------------------------------------------------


def _material_row(hour_text: str, material_id: str, name: str, cost: float) -> dict:
    return {
        "dimensions": {
            "range_stat_time_hour": hour_text,
            "material_id": material_id,
            "roi2_material_video_name": name,
        },
        "metrics": {"stat_cost_for_overall_roi2": cost},
    }


def test_material_allocation_identity(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=100)
    db.add(
        LiveMaterialPoolItem(
            advertiser_id="1001", material_id="111", title="素材A", cover_url="https://cdn/a.jpg"
        )
    )
    db.commit()
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: (
            [
                _material_row("10:00 ~ 11:00", "111", "素材A", 40),
                _material_row("10:00 ~ 11:00", "222", "素材B", 20),
                _material_row("09:00 ~ 10:00", "111", "素材A", 999),  # 场外小时桶不得计入
            ],
            "",
        ),
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["drilldownAvailable"] is True
    assert payload["sessionCost"] == 100.0
    assert payload["materialCostSum"] == 60.0
    assert payload["unassignedCost"] == 40.0
    assert payload["materialCostSum"] + payload["unassignedCost"] == payload["sessionCost"]
    assert {item["materialId"] for item in payload["materials"]} == {"111", "222"}
    first = next(item for item in payload["materials"] if item["materialId"] == "111")
    assert first["title"] == "素材A"
    assert first["coverUrl"] == "https://cdn/a.jpg"
    assert first["estimated"] is True
    assert first["costEstimate"] == 40.0
    assert first["costShare"] == 0.4
    assert any("未归属" in note for note in payload["notes"])


def test_material_estimate_uses_5min_overlap_ratio(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 30), datetime(2026, 12, 18, 11, 0), cost=70)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: ([_material_row("10:00 ~ 11:00", "111", "素材A", 60)], ""),
    )
    payload = svc.session_detail(db, "1001", "room-1")
    # 只有 30 分钟在窗内 → 30/60 = 0.5
    assert payload["materialCostSum"] == 30.0
    assert payload["unassignedCost"] == 40.0
    assert payload["materials"][0]["costShare"] == round(30 / 70, 4)


def test_material_estimate_scaled_when_exceeds_session_cost(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=100)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: ([_material_row("10:00 ~ 11:00", "111", "素材A", 120)], ""),
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["materialCostScaled"] is True
    assert payload["materialCostSum"] == 100.0
    assert payload["unassignedCost"] == 0.0
    assert payload["materialCostSum"] + payload["unassignedCost"] == payload["sessionCost"]


def test_short_session_not_drillable(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-short", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 10, 8), cost=100)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("短场次不应拉素材")),
    )
    payload = svc.session_detail(db, "1001", "room-short")
    assert payload["durationMinutes"] == 8.0
    assert payload["drilldownAvailable"] is False
    assert payload["materials"] == []
    assert payload["materialCostSum"] == 0
    assert payload["unassignedCost"] == 100.0


# ---------------------------------------------------------------------------
# 接口层：参数默认值 / 非法参数 / 越权
# ---------------------------------------------------------------------------


def _permission(code: str = "dashboard:view"):
    return SimpleNamespace(code=code)


def _user(data_scope: str = "all", user_id: int = 1):
    return SimpleNamespace(
        id=user_id,
        status="active",
        data_scope=data_scope,
        role=SimpleNamespace(permissions=[_permission()]),
    )


def _asgi_get(app: FastAPI, path: str, query: str = "") -> tuple[int, dict]:
    async def run():
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": query.encode(),
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        }
        await app(scope, receive, send)
        return messages

    messages = asyncio.run(run())
    status = next(item["status"] for item in messages if item["type"] == "http.response.start")
    body = b"".join(
        item.get("body", b"") for item in messages if item["type"] == "http.response.body"
    )
    return status, json.loads(body or b"{}")


@pytest.fixture
def api_app(db):
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    return app


def test_api_defaults_and_bounds(db, api_app):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "r1", datetime(2026, 12, 18, 9, 0), datetime(2026, 12, 18, 10, 0), cost=10)
    api_app.dependency_overrides[get_current_user] = lambda: _user()

    status, body = _asgi_get(
        api_app, "/api/v1/live-analysis/sessions", "startDate=2026-12-18&endDate=2026-12-18"
    )
    assert status == 200
    assert body["pageSize"] == 10
    assert body["total"] == 1
    assert body["items"][0]["roomId"] == "r1"

    status, _ = _asgi_get(
        api_app,
        "/api/v1/live-analysis/sessions",
        "startDate=2026-12-18&endDate=2026-12-18&pageSize=500",
    )
    assert status == 422

    status, _ = _asgi_get(
        api_app, "/api/v1/live-analysis/sessions", "startDate=2026-12-19&endDate=2026-12-18"
    )
    assert status == 400


def test_api_detail_permission_and_404(db, api_app):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=10)
    api_app.dependency_overrides[get_current_user] = lambda: _user()

    status, body = _asgi_get(api_app, "/api/v1/live-analysis/sessions/room-1", "advertiserId=1001")
    assert status == 200
    assert body["roomId"] == "room-1"
    assert body["metrics"]["available"] is True

    status, _ = _asgi_get(api_app, "/api/v1/live-analysis/sessions/nope", "advertiserId=1001")
    assert status == 404

    # bound 范围用户没有任何账户授权 → 访问指定账户 403
    api_app.dependency_overrides[get_current_user] = lambda: _user(data_scope="bound", user_id=9)
    status, _ = _asgi_get(api_app, "/api/v1/live-analysis/sessions/room-1", "advertiserId=1001")
    assert status == 403
    status, _ = _asgi_get(api_app, "/api/v1/live-analysis/sessions", "advertiserId=1001")
    assert status == 403
