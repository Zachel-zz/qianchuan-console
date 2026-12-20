"""直播分析后端测试（全离线）：场次 upsert、分页、时区、素材分摊、权限。

不发起任何真实千川请求：A/B 取数函数整体 monkeypatch，素材小时桶也直接注入。
ASGI 请求用最小自建 harness（环境未装 httpx，不能用 fastapi TestClient）。
"""
import asyncio
import json
from datetime import date, datetime, time, timedelta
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
from app.models.metrics import SyncRun
from app.services import live_analysis_service as svc
from app.services import (
    live_analysis_scheduler,
    live_board_service,
    live_status_service,
    material_board_service,
    today_live_service,
)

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
    aweme_id: str = "",
) -> DimLiveRoomSession:
    row = DimLiveRoomSession(
        advertiser_id=advertiser_id,
        room_id=room_id,
        aweme_id=aweme_id,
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
# 时区：北京日切、跨零点归开播日
# ---------------------------------------------------------------------------


def test_cross_midnight_session_belongs_to_start_day(db):
    _advertiser(db, "1001", "账户一")
    # 入库口径：stat_date 取北京开播日（跨零点仍归 12-18）
    _session(db, "1001", "room-x", datetime(2026, 12, 18, 23, 30), datetime(2026, 12, 19, 0, 20), cost=50)
    hit = svc.list_sessions(db, ["1001"], date(2026, 12, 18), date(2026, 12, 18))
    miss = svc.list_sessions(db, ["1001"], date(2026, 12, 19), date(2026, 12, 19))
    assert hit["total"] == 1
    assert hit["items"][0]["statDate"] == "2026-12-18"
    assert hit["items"][0]["startAt"] == "2026-12-18 23:30:00"
    assert hit["items"][0]["durationMinutes"] == 50.0
    assert miss["total"] == 0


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

    def fake_today(_db, advertiser_id, day=None, *, token=""):
        if advertiser_id == "1001":
            raise RuntimeError("模拟平台超时")
        return {"advertiserId": advertiser_id, "rooms": 0, "errors": []}

    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service, "sync_today_sessions", fake_today
    )
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service,
        "sync_history_sessions",
        lambda *args, **kwargs: {"rooms": 0, "errors": [], "status": "empty"},
    )
    today = today_live_service.bj_today()
    result = live_analysis_scheduler._run_phase(
        db, ["1001", "1002"], today - timedelta(days=1), today, "sessions"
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


def _screen_row(hour_text: str, cost: float) -> dict:
    return {
        "dimensions": {"range_stat_time_hour": hour_text},
        "metrics": {"stat_cost_for_overall_roi2": cost},
    }


def _patch_rows(monkeypatch, video: list[dict], screen: list[dict] | None = None):
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(svc, "_fetch_material_rows", lambda *args, **kwargs: (list(video), ""))
    monkeypatch.setattr(
        svc, "_fetch_screen_rows", lambda *args, **kwargs: (list(screen or []), "")
    )
    # 直播计划小时报表默认无行：这些用例只验证本地小时桶/素材归因，
    # 避免测试里真的去打千川接口
    monkeypatch.setattr(
        svc, "_fetch_live_plan_hour_rows", lambda *args, **kwargs: ([], "")
    )


def test_hour_buckets_whole_sum_from_start_hour_to_end_hour(db, monkeypatch):
    """用户例：07:09–12:46 → 7~12 六个整点桶，素材消耗直接按桶求和。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 7, 9), datetime(2026, 12, 18, 12, 46), cost=400)
    costs = [100.0, 60.0, 50.0, 45.0, 40.0, 32.77]
    hours = [f"{hour:02d}:00 ~ {hour + 1:02d}:00" for hour in range(7, 13)]
    _patch_rows(
        monkeypatch,
        [_material_row(text, "7709390233300959274", "爆款素材", cost) for text, cost in zip(hours, costs)],
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["hourBuckets"] == [f"2026-12-18 {hour:02d}:00" for hour in range(7, 13)]
    assert payload["bucketCount"] == 6
    assert payload["sessionCost"] == 400.0
    assert payload["sessionCostSource"] == "platform"
    assert payload["attributedCost"] == 327.77
    assert payload["materialCostSum"] == 327.77
    material = payload["materials"][0]
    assert material["materialId"] == "7709390233300959274"
    assert material["type"] == "video"
    assert material["costEstimate"] == 327.77
    assert material["bucketCount"] == 6
    assert len(material["hourKeys"]) == 6
    assert payload["materials"][0]["costShare"] == 1.0
    assert payload["typeBreakdown"]["videoMaterial"] == 327.77
    assert payload["typeBreakdown"]["residual"] == 72.23
    assert payload["overflowCost"] == 0.0
    assert payload["drilldownAvailable"] is True


def test_cross_midnight_includes_next_day_zero_bucket(db, monkeypatch):
    """19:59–00:49 → 19~23 加次日 0 点，必须取到次日 0 点桶的数据。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 19, 59), datetime(2026, 12, 19, 0, 49), cost=300)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(svc, "_fetch_screen_rows", lambda *args, **kwargs: ([], ""))
    monkeypatch.setattr(svc, "_fetch_live_plan_hour_rows", lambda *args, **kwargs: ([], ""))

    def fake_video(_db, _adv, day, _token):
        if day == date(2026, 12, 18):
            rows = [
                _material_row(f"{hour:02d}:00 ~ {hour + 1:02d}:00", "111", "素材A", 10)
                for hour in range(19, 24)
            ]
        else:
            rows = [_material_row("00:00 ~ 01:00", "111", "素材A", 20)]
        return rows, ""

    monkeypatch.setattr(svc, "_fetch_material_rows", fake_video)
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["hourBuckets"] == [
        "2026-12-18 19:00",
        "2026-12-18 20:00",
        "2026-12-18 21:00",
        "2026-12-18 22:00",
        "2026-12-18 23:00",
        "2026-12-19 00:00",
    ]
    assert payload["bucketCount"] == 6
    assert payload["attributedCost"] == 70.0
    material = payload["materials"][0]
    assert "2026-12-19 00:00" in material["hourKeys"]
    assert material["bucketCount"] == 6


def test_three_sessions_sum_equals_material_day_total(db, monkeypatch):
    """用户验证例：同一素材单日 327.77，按三场（7-12 / 13-18 / 19-次日0）小时桶求和相等。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 7, 9), datetime(2026, 12, 18, 12, 46), cost=200)
    _session(db, "1001", "room-2", datetime(2026, 12, 18, 13, 50), datetime(2026, 12, 18, 18, 43), cost=200)
    _session(db, "1001", "room-3", datetime(2026, 12, 18, 19, 59), datetime(2026, 12, 19, 0, 49), cost=200)
    hourly = [18.21] * 17 + [18.20]
    day1_hours = list(range(7, 24))
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(svc, "_fetch_screen_rows", lambda *args, **kwargs: ([], ""))
    monkeypatch.setattr(svc, "_fetch_live_plan_hour_rows", lambda *args, **kwargs: ([], ""))

    def fake_video(_db, _adv, day, _token):
        if day == date(2026, 12, 18):
            return [
                _material_row(f"{hour:02d}:00 ~ {hour + 1:02d}:00", "7709390233300959274", "爆款素材", cost)
                for hour, cost in zip(day1_hours, hourly[:17])
            ], ""
        return [_material_row("00:00 ~ 01:00", "7709390233300959274", "爆款素材", hourly[17])], ""

    monkeypatch.setattr(svc, "_fetch_material_rows", fake_video)
    costs = [
        svc.session_detail(db, "1001", room)["attributedCost"]
        for room in ("room-1", "room-2", "room-3")
    ]
    assert costs == [109.26, 109.26, 109.25]  # 6 桶 × 18.21 / 6 桶 × 18.21 / 5×18.21+18.20
    assert round(sum(costs), 2) == 327.77
    third = svc.session_detail(db, "1001", "room-3")
    assert "2026-12-19 00:00" in third["hourBuckets"]
    assert third["bucketCount"] == 6


def test_type_breakdown_residual_for_aigc(db, monkeypatch):
    """AIGC/AI成片无接口数据：差额放 residual，归「AIGC+AI成片」，不影响视频素材。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=1000)
    _patch_rows(
        monkeypatch,
        [_material_row("10:00 ~ 11:00", "111", "素材A", 700)],
        [_screen_row("10:00 ~ 11:00", 100)],
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["sessionCost"] == 1000.0
    assert payload["attributedCost"] == 800.0
    assert payload["typeBreakdown"] == {
        "liveScreen": 100.0,
        "videoMaterial": 700.0,
        "aigc": 0.0,
        "aiVideo": 0.0,
        "residual": 200.0,
        "residualAssignedTo": "AIGC+AI成片",
    }
    assert {row["type"] for row in payload["materials"]} == {"video", "live_screen"}
    screen = next(row for row in payload["materials"] if row["type"] == "live_screen")
    assert screen["materialId"] == "LIVE_SCREEN"
    assert screen["costEstimate"] == 100.0
    assert payload["overflowCost"] == 0.0
    assert any("AIGC" in note for note in payload["notes"])


def test_material_overflow_not_scaled(db, monkeypatch):
    """素材合计高于场次总消耗：保留 overflowCost，不缩放、不摊回。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=1000)
    _patch_rows(monkeypatch, [_material_row("10:00 ~ 11:00", "111", "素材A", 1200)])
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["attributedCost"] == 1200.0
    assert payload["materials"][0]["costEstimate"] == 1200.0
    assert payload["overflowCost"] == 200.0
    assert payload["typeBreakdown"]["residual"] == 0.0
    assert any("overflowCost" in note for note in payload["notes"])


def test_overlapping_sessions_split_hour_by_minutes(db, monkeypatch):
    """同一小时被两场覆盖：按分钟占比拆分，合计不超过该桶，不重复计入。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-a", datetime(2026, 12, 18, 10, 30), datetime(2026, 12, 18, 11, 0), cost=100)
    _session(db, "1001", "room-b", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 10, 50), cost=100)
    _patch_rows(monkeypatch, [_material_row("10:00 ~ 11:00", "111", "素材A", 80)])
    room_a = svc.session_detail(db, "1001", "room-a")
    room_b = svc.session_detail(db, "1001", "room-b")
    assert room_a["hourBuckets"] == ["2026-12-18 10:00"]
    assert room_b["hourBuckets"] == ["2026-12-18 10:00"]
    # A 在 10 点桶内 30 分钟，B 50 分钟 → 80 × 30/80 = 30，80 × 50/80 = 50
    assert room_a["attributedCost"] == 30.0
    assert room_b["attributedCost"] == 50.0
    assert room_a["attributedCost"] + room_b["attributedCost"] == 80.0
    assert any("分钟占比" in note for note in room_a["notes"])


def test_session_cost_falls_back_to_bucket_sum(db, monkeypatch):
    """平台场次消耗缺失时，场次总消耗用各小时桶合计兜底。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    _patch_rows(
        monkeypatch,
        [_material_row("10:00 ~ 11:00", "111", "素材A", 60)],
        [_screen_row("10:00 ~ 11:00", 40)],
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["metrics"]["available"] is False
    assert payload["sessionCost"] == 100.0
    assert payload["sessionCostSource"] == "hour_bucket_sum"
    assert payload["attributedCost"] == 100.0
    assert payload["typeBreakdown"]["residual"] == 0.0


def test_metrics_sync_includes_today_and_overnight_living(db, monkeypatch):
    """今日同步：今天已结束 + 今天在播 + 昨天开播仍在播的场次都要调 B。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "today-end", datetime(2026, 12, 19, 9, 0), datetime(2026, 12, 19, 10, 0), cost=10)
    _session(db, "1001", "today-live", datetime(2026, 12, 19, 11, 0), None, status="LIVING")
    _session(db, "1001", "overnight-live", datetime(2026, 12, 18, 23, 0), None, status="LIVING")
    called: list[str] = []
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "fetch_room_metrics",
        lambda advertiser_id, room_id, start_local, end_local, token: (
            called.append(room_id) or {"status": SourceStatus.EMPTY, "message": "", "rows": []}
        ),
    )
    svc.sync_metrics(db, "1001", date(2026, 12, 19), date(2026, 12, 19))
    assert set(called) == {"today-end", "today-live", "overnight-live"}


def test_today_phase_refreshes_all_today_sessions(db, monkeypatch):
    """30 分钟今日刷新不再只刷 LIVING：传 only_living=False，今日已结束也要刷。"""
    _advertiser(db, "1001", "账户一")
    captured: dict = {}
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service,
        "sync_today_sessions",
        lambda *args, **kwargs: {"rooms": 3, "errors": []},
    )

    def fake_metrics(_db, advertiser_id, start_date, end_date, *, only_living=False, token=""):
        captured["onlyLiving"] = only_living
        captured["range"] = (start_date, end_date)
        return {"ok": 0, "errors": ["mock"]}

    monkeypatch.setattr(
        live_analysis_scheduler.live_analysis_service, "sync_metrics", fake_metrics
    )
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service, "sync_today_metrics", lambda *a, **k: {}
    )
    result = live_analysis_scheduler._run_phase(
        db, ["1001"], date(2026, 12, 19), date(2026, 12, 19), "today"
    )
    assert captured["onlyLiving"] is False
    assert captured["range"] == (date(2026, 12, 19), date(2026, 12, 19))
    assert result["accounts"] == 1


def test_short_session_not_drillable(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-short", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 10, 8), cost=100)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(svc, "_fetch_live_plan_hour_rows", lambda *args, **kwargs: ([], ""))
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
    assert payload["hourBuckets"] == ["2026-12-18 10:00"]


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


def test_api_detail_disambiguates_same_room_by_stat_date(db, api_app):
    """同一 roomId 跨天两场：不传参取最新，带 statDate 回到指定那天。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-x", datetime(2026, 12, 17, 20, 0), datetime(2026, 12, 17, 22, 0), cost=10)
    _session(db, "1001", "room-x", datetime(2026, 12, 18, 20, 0), datetime(2026, 12, 18, 22, 0), cost=20)
    api_app.dependency_overrides[get_current_user] = lambda: _user()

    # 不传 statDate/startAt：保持现状，取最新一场
    status, body = _asgi_get(api_app, "/api/v1/live-analysis/sessions/room-x", "advertiserId=1001")
    assert status == 200
    assert body["statDate"] == "2026-12-18"
    assert body["sessionCost"] == 20
    # 详情补齐账户名，前端头部不用拿 advertiserId 顶替
    assert body["advertiserName"] == "账户一"

    # 带 statDate + startAt：回到 12-17 那场
    status, body = _asgi_get(
        api_app,
        "/api/v1/live-analysis/sessions/room-x",
        "advertiserId=1001&statDate=2026-12-17&startAt=2026-12-17%2020%3A00%3A00",
    )
    assert status == 200
    assert body["statDate"] == "2026-12-17"
    assert body["sessionCost"] == 10
    assert body["startAt"] == "2026-12-17 20:00:00"

    # 只带 statDate 也能只在该天内定位
    status, body = _asgi_get(
        api_app, "/api/v1/live-analysis/sessions/room-x", "advertiserId=1001&statDate=2026-12-17"
    )
    assert status == 200
    assert body["statDate"] == "2026-12-17"


def test_api_detail_disambiguates_same_day_sessions_by_start_at(db, api_app):
    """同一天同一个 roomId 两场：statDate 相同，必须靠 startAt 精确到点开的那一场。

    注意：fact_live_room_session_metrics 的唯一键是 (advertiser_id, room_id, stat_date)，
    同日同 roomId 只有一行指标（平台按天给），所以这里只给第一场写指标，
    同日多场的区分看 dim 表的 startAt / 时间窗，不改指标存储口径。
    """
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-y", datetime(2026, 12, 18, 9, 0), datetime(2026, 12, 18, 10, 0), cost=5)
    _session(db, "1001", "room-y", datetime(2026, 12, 18, 20, 0), datetime(2026, 12, 18, 22, 0))
    api_app.dependency_overrides[get_current_user] = lambda: _user()

    # 只有 statDate：同一天多场，仍取该天最新一场
    status, body = _asgi_get(
        api_app, "/api/v1/live-analysis/sessions/room-y", "advertiserId=1001&statDate=2026-12-18"
    )
    assert status == 200
    assert body["startAt"] == "2026-12-18 20:00:00"
    assert body["durationMinutes"] == 120

    # statDate + startAt：回到上午那场
    status, body = _asgi_get(
        api_app,
        "/api/v1/live-analysis/sessions/room-y",
        "advertiserId=1001&statDate=2026-12-18&startAt=2026-12-18%2009%3A00%3A00",
    )
    assert status == 200
    assert body["startAt"] == "2026-12-18 09:00:00"
    assert body["durationMinutes"] == 60
    assert body["metrics"]["available"] is True

    # 只带 startAt 不带 statDate 也能定位
    status, body = _asgi_get(
        api_app,
        "/api/v1/live-analysis/sessions/room-y",
        "advertiserId=1001&startAt=2026-12-18%2009%3A00%3A00",
    )
    assert status == 200
    assert body["startAt"] == "2026-12-18 09:00:00"


def test_api_detail_404_and_400_for_detail_key(db, api_app):
    """带定位参数但不匹配 → 404；startAt 格式非法 → 400，不静默退回最新一场。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-z", datetime(2026, 12, 18, 20, 0), datetime(2026, 12, 18, 22, 0), cost=30)
    api_app.dependency_overrides[get_current_user] = lambda: _user()

    status, _ = _asgi_get(
        api_app, "/api/v1/live-analysis/sessions/room-z", "advertiserId=1001&statDate=2026-12-17"
    )
    assert status == 404
    status, _ = _asgi_get(
        api_app,
        "/api/v1/live-analysis/sessions/room-z",
        "advertiserId=1001&startAt=2026-12-17%2020%3A00%3A00",
    )
    assert status == 404
    status, body = _asgi_get(
        api_app, "/api/v1/live-analysis/sessions/room-z", "advertiserId=1001&startAt=not-a-time"
    )
    assert status == 400
    assert "startAt" in body["detail"]


# ---------------------------------------------------------------------------
# A 无权限 40002：permission_denied（不是普通失败、也不是空数据）
# ---------------------------------------------------------------------------


class _FakeAwemeSource:
    def __init__(self, _db, access_token=""):
        pass

    def fetch_aweme_authorized(self, advertiser_id):
        return {"status": SourceStatus.OK, "data": {"awemes": [{"awemeId": "aw-1"}]}}


PERMISSION_MESSAGE = (
    "code=40002 advertiser does no grant you "
    "/open_api/v3.0/report/live_room/analysis/get/ permission"
)


def test_list_sessions_exposes_permission_denied_status(db):
    """历史 permission_denied 记录映射为 local_only，提示已切换 today_live，不显示 40002 红字。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    db.add(
        SyncRun(
            source="qianchuan",
            granularity="room",
            stat_date=date(2026, 12, 18),
            advertiser_id="1001",
            status="permission_denied",
            row_count=0,
            message=PERMISSION_MESSAGE,
            finished_at=datetime(2026, 12, 18, 3, 0),
        )
    )
    db.commit()
    payload = svc.list_sessions(db, ["1001"], date(2026, 12, 18), date(2026, 12, 18))
    status = payload["dataStatus"]
    assert status["status"] == "local_only"
    assert status["discovery"] == "local_only"
    assert "千川应用" in status["hint"]
    assert "today_live" in status["hint"]
    assert "40002" not in status["hint"]
    assert "本地观测" in status["hint"]
    assert status["accounts"][0]["status"] == "local_only"
    assert any("today_live" in note for note in payload["notes"])


def test_legacy_v3_error_status_row_is_mapped_to_local_only(db):
    """12-19 那种 status=error + v3 40002 原文的旧 SyncRun：列表与详情都不再报红。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 19, 19, 56), datetime(2026, 12, 19, 20, 38))
    db.add(
        SyncRun(
            source="qianchuan",
            granularity="room",
            stat_date=date(2026, 12, 19),
            advertiser_id="1001",
            status="error",
            row_count=0,
            message=(
                "场次同步失败 (aweme=2458160859451767): code=40002 advertiser does not "
                "grant you /report/live_room/analysis/get/ permission"
            ),
            finished_at=datetime(2026, 12, 19, 12, 0),
        )
    )
    db.commit()

    payload = svc.list_sessions(db, ["1001"], date(2026, 12, 19), date(2026, 12, 19))
    status = payload["dataStatus"]
    assert status["status"] == "local_only"
    assert status["accounts"][0]["status"] == "local_only"
    assert status["accounts"][0]["platformCode"] is None
    assert "40002" not in status["accounts"][0]["message"]
    assert "live_room/analysis" not in status["accounts"][0]["message"]
    assert "已停用" in status["accounts"][0]["message"]

    detail_status = svc.session_data_status(
        db, ["1001"], date(2026, 12, 19), date(2026, 12, 19)
    )
    assert detail_status["status"] == "local_only"
    assert detail_status["accounts"][0]["platformCode"] is None


def test_legacy_v3_sync_run_migration_is_idempotent(db):
    """一次性迁移只改 v3 40002 的行，跑两次结果一致。"""
    from app.db import init_db as init_module

    db.add(
        SyncRun(
            source="qianchuan",
            granularity="room",
            stat_date=date(2026, 12, 19),
            advertiser_id="1001",
            status="error",
            row_count=0,
            message="code=40002 /report/live_room/analysis/get/ permission",
            finished_at=datetime(2026, 12, 19, 12, 0),
        )
    )
    db.add(
        SyncRun(
            source="qianchuan",
            granularity="room",
            stat_date=date(2026, 12, 19),
            advertiser_id="1002",
            status="error",
            row_count=0,
            message="真实的其他错误：网络超时",
            finished_at=datetime(2026, 12, 19, 12, 0),
        )
    )
    db.commit()

    init_module._migrate_legacy_v3_sync_runs(
        session_factory=lambda: sessionmaker(bind=db.get_bind())()
    )
    init_module._migrate_legacy_v3_sync_runs(
        session_factory=lambda: sessionmaker(bind=db.get_bind())()
    )
    db.expire_all()

    rows = list(db.scalars(select(SyncRun).order_by(SyncRun.id)).all())
    assert rows[0].status == "local_only"
    assert "已停用" in rows[0].message
    assert "40002" not in rows[0].message
    # 与 v3 无关的真实错误不能被改写
    assert rows[1].status == "error"
    assert "网络超时" in rows[1].message


def test_scheduler_local_only_does_not_report_40002(db, monkeypatch):
    """历史回溯不支持：记 local_only，保留本地场次，不写 40002 错误。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "local-1", datetime(2026, 12, 17, 10, 0), datetime(2026, 12, 17, 11, 0))
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service,
        "sync_today_sessions",
        lambda *args, **kwargs: {"rooms": 1, "errors": [], "status": SourceStatus.OK},
    )
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service,
        "sync_history_sessions",
        lambda *args, **kwargs: {
            "rooms": 0,
            "errors": [],
            "status": "local_only",
            "message": today_live_service.LOCAL_ONLY_MESSAGE,
        },
    )
    result = live_analysis_scheduler._run_phase(
        db, ["1001"], date(2026, 12, 17), date(2026, 12, 18), "sessions"
    )
    run = db.scalars(select(SyncRun).order_by(SyncRun.id.desc())).first()
    assert run is not None
    assert run.status == "local_only"
    assert "40002" not in run.message
    assert "本地观测" in run.message
    assert result["localOnly"] == 1
    assert db.scalar(select(func.count()).select_from(DimLiveRoomSession)) == 1


def test_scheduler_sessions_phase_stops_calling_v3_analysis(db, monkeypatch):
    """场次发现不再调用 v3 live_room/analysis，改用 today_live/room/get。"""
    _advertiser(db, "1001", "账户一")
    called = {"today": 0}

    # v3 的 fetch/sync 代码已整体删除，这里直接断言不存在，避免以后又被加回来
    assert not hasattr(svc, "sync_sessions")
    assert not hasattr(svc, "fetch_room_sessions")
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service,
        "sync_today_sessions",
        lambda *args, **kwargs: called.update(today=called["today"] + 1)
        or {"rooms": 1, "errors": [], "status": SourceStatus.OK},
    )
    monkeypatch.setattr(
        live_analysis_scheduler.today_live_service,
        "sync_history_sessions",
        lambda *args, **kwargs: {"rooms": 0, "errors": [], "historySupported": True},
    )
    # 用「今天」的相对日期：该用例原先写死 12-19~12-20，跨过北京零点后
    # _run_phase 不再进入 today 分支（end_date >= today），会随日期失效
    today = svc.bj_now().date()
    result = live_analysis_scheduler._run_phase(
        db, ["1001"], today - timedelta(days=1), today, "sessions"
    )
    assert called["today"] == 1
    assert result["ok"] == 1


# ---------------------------------------------------------------------------
# today_live：今日 LIVING / FINISH 场次 + detail 实际开播
# ---------------------------------------------------------------------------


def test_today_live_sync_uses_detail_actual_start(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    today = today_live_service.bj_today()
    monkeypatch.setattr(today_live_service, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(today_live_service, "QianchuanSource", _FakeAwemeSource)
    rows = [
        {
            "room_id": "r-live",
            "room_status": "LIVING",
            "start_time": f"{today.isoformat()} 09:50:00",
        },
        {
            "room_id": "r-finish",
            "room_status": "FINISH",
            "start_time": f"{today.isoformat()} 07:00:00",
            "end_time": f"{today.isoformat()} 08:00:00",
        },
        # PREPARING 不算场次，不能落库
        {"room_id": "r-prep", "room_status": "PREPARING", "start_time": ""},
    ]
    monkeypatch.setattr(
        today_live_service,
        "fetch_today_rooms",
        lambda *args, **kwargs: {"status": SourceStatus.OK, "rows": rows, "errors": []},
    )
    detail_starts = {
        "r-live": f"{today.isoformat()} 09:59:50",
        "r-finish": f"{today.isoformat()} 07:00:05",
    }

    def fake_detail(_advertiser_id, room_id, _token):
        return {
            "status": SourceStatus.OK,
            "data": {
                "room_id": room_id,
                "room_status": "LIVING" if room_id == "r-live" else "FINISH",
                "start_time": detail_starts[room_id],
                "end_time": "" if room_id == "r-live" else f"{today.isoformat()} 08:00:00",
            },
            "errors": [],
        }

    monkeypatch.setattr(today_live_service, "fetch_room_detail", fake_detail)

    first = today_live_service.sync_today_sessions(db, "1001", today, token="t")
    assert first["status"] == SourceStatus.OK
    assert first["rooms"] == 2
    assert first["created"] == 2
    row = db.scalars(select(DimLiveRoomSession).where(DimLiveRoomSession.room_id == "r-live")).one()
    # 起点取 detail 的实际开播，不是列表的直播间创建时间
    assert row.start_basis == "platform_detail"
    assert row.source == "today_live"
    assert row.room_start_at == _utc(
        datetime.strptime(detail_starts["r-live"], "%Y-%m-%d %H:%M:%S")
    )
    assert row.room_status == "LIVING"

    second = today_live_service.sync_today_sessions(db, "1001", today, token="t")
    assert second["created"] == 0
    assert second["updated"] == 2
    assert db.scalar(select(func.count()).select_from(DimLiveRoomSession)) == 2


def test_dingpan_prefers_platform_detail_start(db):
    """盯盘起点优先平台 detail 实际开播，本地 DELIVERY_OK 只做兜底并保留差值。"""
    _advertiser(db, "1001", "账户一")
    today = today_live_service.bj_today()
    local_start = datetime.combine(today, time(10, 0))
    platform_start = local_start - timedelta(seconds=10)
    db.add(
        LivePlanStatusEvent(
            advertiser_id="1001",
            status="DELIVERY_OK",
            prev_status="",
            observed_at=_utc(local_start),
        )
    )
    db.add(
        DimLiveRoomSession(
            advertiser_id="1001",
            room_id="r-live",
            room_start_at=_utc(platform_start),
            room_status="LIVING",
            stat_date=today,
            source="today_live",
            start_basis="platform_detail",
        )
    )
    db.commit()

    payload = live_status_service.resolve_session(db, "1001")
    assert payload["isLive"] is True
    assert payload["startBasis"] == "platform_detail"
    assert payload["startAt"] == _utc(platform_start).isoformat(timespec="seconds")
    assert payload["platformDetailStartAt"] == platform_start.strftime("%Y-%m-%d %H:%M:%S")
    assert payload["platformDetailDiffSeconds"] == -10
    assert payload["platformDetailLocalStartAt"] == _utc(local_start).isoformat(timespec="seconds")
    assert "平台实际开播" in payload["note"]


def test_dingpan_falls_back_to_status_change_without_platform_row(db):
    _advertiser(db, "1001", "账户一")
    today = today_live_service.bj_today()
    local_start = datetime.combine(today, time(10, 0))
    db.add(
        LivePlanStatusEvent(
            advertiser_id="1001",
            status="DELIVERY_OK",
            prev_status="",
            observed_at=_utc(local_start),
        )
    )
    db.commit()
    payload = live_status_service.resolve_session(db, "1001")
    assert payload["startBasis"] == "status_change"
    assert payload["startAt"] == _utc(local_start).isoformat(timespec="seconds")
    assert payload["platformDetailStartAt"] is None
    assert payload["platformDetailDiffSeconds"] is None


# ---------------------------------------------------------------------------
# 今日本场消耗 / GMV / ROI：拿不到明确不可用，不写 0
# ---------------------------------------------------------------------------


def test_today_room_metrics_unavailable_does_not_fake_zero(db, monkeypatch):
    monkeypatch.setattr(
        today_live_service.material_board_service,
        "_get",
        lambda *args, **kwargs: (None, PERMISSION_MESSAGE),
    )
    payload = today_live_service.fetch_today_room_metrics("1001", "r-1", "t")
    assert payload["available"] is False
    assert payload["values"]["cost"] is None
    assert payload["values"]["gmv"] is None
    assert payload["platformCode"] == 40002
    assert "不做 0 冒充" in payload["reason"]


def test_today_room_metrics_reads_positive_values(db, monkeypatch):
    sent: list[dict] = []

    def fake_get(path, params, token, retries=1, ttl=0):
        sent.append(dict(params))
        if path == today_live_service.REPORT_CONFIG_PATH:
            # config 只传 advertiser_id + data_topics，不传 room_id
            return {
                "code": 0,
                "data": {
                    "custom_config_datas": [
                        {
                            "data_topic": "ROOM_FLOW_PERFORMANCE",
                            "dimensions": [{"field": "room_id"}],
                            "metrics": [
                                {"field": "stat_cost", "unit": "3"},
                                {"field": "luban_live_pay_order_gmv", "unit": "3"},
                                {"field": "ad_live_prepay_and_pay_order_gmv_roi", "unit": "0"},
                            ],
                        }
                    ]
                },
            }, ""
        return {
            "code": 0,
            "data": {
                "rows": [
                    {
                        "dimensions": {"room_id": "r-1"},
                        "metrics": {
                            "stat_cost": 123.45,
                            "luban_live_pay_order_gmv": 456.7,
                            "ad_live_prepay_and_pay_order_gmv_roi": 3.7,
                        },
                    }
                ]
            },
        }, ""

    monkeypatch.setattr(today_live_service.material_board_service, "_get", fake_get)
    payload = today_live_service.fetch_today_room_metrics("1001", "r-1", "t")
    assert payload["available"] is True
    assert payload["values"]["cost"] == 123.45
    assert payload["values"]["gmv"] == 456.7
    assert payload["values"]["roi"] == 3.7
    assert payload["unit"] == "declared"
    assert payload["units"]["cost"] == "3"
    assert payload["dataTopic"] == "ROOM_FLOW_PERFORMANCE"
    # 第一条是 config：只传 data_topics 两个枚举，无 room_id
    assert json.loads(sent[0]["data_topics"]) == [
        "ROOM_FLOW_PERFORMANCE",
        "ROOM_PRODUCT_LIST",
    ]
    assert "room_id" not in sent[0]
    # 第二条是 data：SDK 必填四件套，空数组也要传，且无 data_period / 顶层 room_id
    data_params = sent[1]
    assert data_params["data_topic"] == "ROOM_FLOW_PERFORMANCE"
    assert json.loads(data_params["dimensions"]) == ["room_id"]
    assert json.loads(data_params["filters"]) == []
    assert json.loads(data_params["order_by"]) == [{"field": "stat_cost", "type": 2}]
    assert data_params["page_size"] == 100
    assert "data_period" not in data_params
    assert "room_id" not in data_params


def test_today_live_history_unsupported_keeps_local_sessions(db, monkeypatch):
    """date_time 回溯不支持：明确 local_only，保留本地场次，不报 40002。"""
    today_live_service._HISTORY_CACHE.clear()
    _advertiser(db, "1001", "账户一")
    today = today_live_service.bj_today()
    _session(
        db,
        "1001",
        "local-1",
        datetime.combine(today - timedelta(days=2), time(10, 0)),
        datetime.combine(today - timedelta(days=2), time(11, 0)),
    )
    monkeypatch.setattr(today_live_service, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(today_live_service, "QianchuanSource", _FakeAwemeSource)
    monkeypatch.setattr(
        today_live_service,
        "fetch_today_rooms",
        lambda *args, **kwargs: {"status": SourceStatus.EMPTY, "rows": [], "errors": []},
    )
    result = today_live_service.sync_history_sessions(
        db, "1001", today - timedelta(days=7), today, token="t"
    )
    assert result["status"] == "local_only"
    assert result["historySupported"] is False
    assert result["rooms"] == 0
    assert "本地观测" in result["message"]
    assert "40002" not in result["message"]
    assert len(result["probes"]) == 4
    # 本地已抓场次不受影响
    assert db.scalar(select(func.count()).select_from(DimLiveRoomSession)) == 1


def test_today_live_history_supported_syncs_each_day(db, monkeypatch):
    """date_time 能回溯时按区间逐天补历史场次。"""
    today_live_service._HISTORY_CACHE.clear()
    _advertiser(db, "1001", "账户一")
    today = today_live_service.bj_today()

    def fake_fetch(_advertiser_id, _aweme_id, day, _token, **kwargs):
        return {
            "status": SourceStatus.OK,
            "rows": [
                {
                    "room_id": f"r-{day.isoformat()}",
                    "room_status": "FINISH",
                    "start_time": f"{day.isoformat()} 10:00:00",
                    "end_time": f"{day.isoformat()} 11:00:00",
                }
            ],
            "errors": [],
        }

    def fake_detail(_advertiser_id, room_id, _token):
        day = date.fromisoformat(room_id[2:])
        return {
            "status": SourceStatus.OK,
            "data": {
                "room_status": "FINISH",
                "start_time": f"{day.isoformat()} 10:00:00",
                "end_time": f"{day.isoformat()} 11:00:00",
            },
            "errors": [],
        }

    monkeypatch.setattr(today_live_service, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(today_live_service, "QianchuanSource", _FakeAwemeSource)
    monkeypatch.setattr(today_live_service, "fetch_today_rooms", fake_fetch)
    monkeypatch.setattr(today_live_service, "fetch_room_detail", fake_detail)
    result = today_live_service.sync_history_sessions(
        db, "1001", today - timedelta(days=3), today, token="t"
    )
    assert result["historySupported"] is True
    assert result["days"] == 3
    assert result["rooms"] == 3
    assert result["created"] == 3
    assert len(result["probes"]) == 4
    rows = db.scalars(select(DimLiveRoomSession)).all()
    assert {row.room_id for row in rows} == {
        f"r-{(today - timedelta(days=offset)).isoformat()}" for offset in (1, 2, 3)
    }
    assert all(row.start_basis == "platform_detail" for row in rows)


def test_sync_metrics_counts_nonzero_cost(db, monkeypatch):
    """B 返回非 0 消耗才计入 nonzeroCost，用于确认全域账户能否返回本场消耗。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "r-metric", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0))
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "fetch_room_metrics",
        lambda *args, **kwargs: {
            "status": SourceStatus.OK,
            "rows": [{"room_id": "r-metric", "stat_datetime": "r-metric"}],
            "totals": {"cost": 88.0, "gmv": 176.0, "roi": 2.0, "pay_order_count": 1.0},
            "roles": {
                "cost": "stat_cost_for_roi2",
                "gmv": "total_pay_order_gmv_for_roi2",
                "roi": "total_prepay_and_pay_order_roi2",
            },
            "stat_datetime": "r-metric",
            "roi_from_platform": True,
        },
    )
    result = svc.sync_metrics(db, "1001", date(2026, 12, 19), date(2026, 12, 19))
    assert result["ok"] == 1
    assert result["nonzeroCost"] == 1
    fact = db.scalars(select(FactLiveRoomSessionMetrics)).one()
    assert fact.cost == 88.0
    assert fact.pull_status == "ok"


# ---------------------------------------------------------------------------
# 本轮修复：指标 metricsStatus / 头像 / 平台错误原文 / 大屏刷新与冷却
# ---------------------------------------------------------------------------


def test_metrics_payload_distinguishes_zero_cost_from_real_zero(db):
    """B 有行但全 0 → zero_cost：指标返回 null，原始 0 值只放 platformRaw。"""
    _advertiser(db, "1001", "账户一")
    zero = FactLiveRoomSessionMetrics(
        advertiser_id="1001",
        room_id="r-zero",
        stat_date=date(2026, 12, 19),
        cost=0,
        gmv=0,
        roi=0,
        pay_order_count=0,
        pull_status="ok",
    )
    db.add(zero)
    db.commit()
    payload = svc._metrics_payload(zero)
    assert payload["metricsStatus"] == "zero_cost"
    assert payload["available"] is False
    assert payload["cost"] is None and payload["gmv"] is None and payload["roi"] is None
    assert payload["platformRaw"]["cost"] == 0
    assert payload["estimate"] is True

    # 没有事实行 = no_rows；接口报错 = error
    assert svc.metrics_state(None) == "no_rows"
    zero.pull_status = "error"
    assert svc.metrics_state(zero) == "error"


def test_list_sessions_zero_cost_returns_null_and_estimate(db, monkeypatch):
    """历史场次 B 全 0：列表指标必须是 null + estimate，不允许显示 0。"""
    _advertiser(db, "1001", "账户一")
    row = _session(
        db,
        "1001",
        "r-zero",
        datetime(2026, 12, 19, 10, 0),
        datetime(2026, 12, 19, 11, 0),
    )
    # B 有行但三项全 0（用户实测 today_live room_id 的情况）
    db.add(
        FactLiveRoomSessionMetrics(
            advertiser_id="1001",
            room_id="r-zero",
            stat_date=row.stat_date,
            cost=0,
            gmv=0,
            roi=0,
            pay_order_count=0,
            pull_status="ok",
        )
    )
    db.commit()
    # 没有 token 时估算不可用，但必须明确给出 estimate 结构而不是 0
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "")
    payload = svc.list_sessions(db, ["1001"], date(2026, 12, 19), date(2026, 12, 19))
    item = payload["items"][0]
    assert item["metricsStatus"] == "zero_cost"
    assert item["hasMetrics"] is False
    assert item["cost"] is None and item["gmv"] is None and item["roi"] is None
    assert item["estimate"]["estimated"] is True
    assert item["estimate"]["cost"] is None
    assert "全为 0" in item["metricsMessage"]


def test_list_sessions_nonzero_has_no_estimate(db):
    _advertiser(db, "1001", "账户一")
    _session(
        db,
        "1001",
        "r-ok",
        datetime(2026, 12, 19, 10, 0),
        datetime(2026, 12, 19, 11, 0),
        cost=12.5,
    )
    payload = svc.list_sessions(db, ["1001"], date(2026, 12, 19), date(2026, 12, 19))
    item = payload["items"][0]
    assert item["metricsStatus"] == "nonzero"
    assert item["cost"] == 12.5
    assert "estimate" not in item


def test_sync_metrics_keeps_last_nonzero_when_platform_returns_zero(db, monkeypatch):
    """B 本次返回全 0：不能把上次非 0 消耗擦成 0，只记 zero_cost。"""
    _advertiser(db, "1001", "账户一")
    _session(
        db,
        "1001",
        "r-keep",
        datetime(2026, 12, 19, 10, 0),
        datetime(2026, 12, 19, 11, 0),
        cost=50,
    )
    monkeypatch.setattr(
        svc,
        "fetch_room_metrics",
        lambda *args, **kwargs: {
            "status": SourceStatus.OK,
            "message": "",
            "rows": [{"stat_datetime": "r-keep"}],
            "totals": {"cost": 0.0, "gmv": 0.0, "roi": 0.0, "pay_order_count": 0.0},
            "roles": {
                "cost": "stat_cost_for_roi2",
                "gmv": "total_pay_order_gmv_for_roi2",
                "roi": "total_prepay_and_pay_order_roi2",
            },
            "units": {"cost": "3", "gmv": "3", "roi": "0"},
            "stat_datetime": "r-keep",
            "roi_from_platform": False,
        },
    )
    result = svc.sync_metrics(db, "1001", date(2026, 12, 19), date(2026, 12, 19), token="t")
    assert result["zeroCost"] == 1
    assert result["nonzeroCost"] == 0
    fact = db.scalars(select(FactLiveRoomSessionMetrics)).one()
    assert fact.cost == 50
    assert "zero_cost" in fact.pull_error


def _declaration(cost="stat_cost_for_roi2", unit="3"):
    return {
        "code": 0,
        "data": {
            "custom_config_datas": [
                {
                    "data_topic": "OVERALL_ROI_LIVE_AWEME",
                    "dimensions": [{"field": "room_id"}],
                    "metrics": [
                        {"field": cost, "unit": unit},
                        {"field": "total_pay_order_gmv_for_roi2", "unit": "3"},
                        {"field": "total_prepay_and_pay_order_roi2", "unit": "0"},
                    ],
                }
            ]
        },
    }


def test_fetch_room_metrics_uses_declared_metrics_without_data_period(monkeypatch):
    """SDK 未声明 data_period：首次就不传；metrics 只发 config 声明内的字段。"""
    svc._METRIC_PLAN_CACHE.clear()
    calls: list[dict] = []

    def fake_get(path, params, token, retries=2, ttl=None, max_wait=None):
        if path == svc.ROOM_CONFIG_PATH:
            return _declaration(), ""
        calls.append(dict(params))
        return None, "code=40000 下游依赖服务相关错误 request_id=req-1"

    monkeypatch.setattr(svc.material_board_service, "_get", fake_get)
    payload = svc.fetch_room_metrics(
        "1001", "r-1", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0), "t"
    )
    assert payload["status"] == SourceStatus.ERROR
    assert payload["platformCode"] == 40000
    assert payload["requestId"] == "req-1"
    assert "下游依赖服务相关错误" in payload["platformMessage"]
    # 顶层 room_id，不是维度；不传 data_period
    assert calls[0]["room_id"] == "r-1"
    assert "data_period" not in calls[0]
    assert json.loads(calls[0]["metrics"]) == [
        "stat_cost_for_roi2",
        "total_pay_order_gmv_for_roi2",
        "total_prepay_and_pay_order_roi2",
    ]
    # 全 0/报错也要留 §9.5.4 五步归因
    assert payload["diagnosis"]["step2Request"]["dataPeriod"].startswith("未传")


def test_fetch_room_metrics_success_exposes_code_and_request_id(monkeypatch):
    """成功响应也要带 platformCode/platformMessage/request_id 和原始行。"""
    svc._METRIC_PLAN_CACHE.clear()

    def fake_get(path, params, token, retries=2, ttl=None, max_wait=None):
        if path == svc.ROOM_CONFIG_PATH:
            return _declaration(), ""
        return {
            "code": 0,
            "message": "OK",
            "request_id": "rid-ok",
            "data": {
                "list": [
                    {
                        "room_id": "r-1",
                        "stat_cost_for_roi2": 12.5,
                        "total_pay_order_gmv_for_roi2": 25.0,
                        "total_prepay_and_pay_order_roi2": 2.0,
                    }
                ]
            },
        }, ""

    monkeypatch.setattr(svc.material_board_service, "_get", fake_get)
    payload = svc.fetch_room_metrics(
        "1001", "r-1", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0), "t"
    )
    assert payload["status"] == SourceStatus.OK
    assert payload["platformCode"] == 0
    assert payload["platformMessage"] == "OK"
    assert payload["requestId"] == "rid-ok"
    assert payload["rows"][0]["stat_cost_for_roi2"] == 12.5


def test_fetch_room_metrics_missing_core_field_keeps_code_and_available_totals(monkeypatch):
    """行里缺 cost 时仍保留 code/request_id 与已返回的 gmv/roi，不能吞掉证据。"""
    svc._METRIC_PLAN_CACHE.clear()

    def fake_get(path, params, token, retries=2, ttl=None, max_wait=None):
        if path == svc.ROOM_CONFIG_PATH:
            return {
                "code": 0,
                "data": {
                    "custom_config_datas": [
                        {
                            "data_topic": "OVERALL_ROI_LIVE_AWEME",
                            "metrics": [
                                {"field": "stat_cost", "unit": "3"},
                                {"field": "total_pay_order_gmv_for_roi2", "unit": "3"},
                                {"field": "total_prepay_and_pay_order_roi2", "unit": "0"},
                            ],
                        }
                    ]
                },
            }, ""
        return {
            "code": 0,
            "message": "OK",
            "request_id": "rid-missing-cost",
            "data": {
                "list": [
                    {
                        "room_id": "r-1",
                        "total_pay_order_gmv_for_roi2": 0,
                        "total_prepay_and_pay_order_roi2": 0,
                    }
                ]
            },
        }, ""

    monkeypatch.setattr(svc.material_board_service, "_get", fake_get)
    payload = svc.fetch_room_metrics(
        "1001", "r-1", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0), "t"
    )
    assert payload["status"] == SourceStatus.EMPTY
    assert payload["platformCode"] == 0
    assert payload["requestId"] == "rid-missing-cost"
    assert payload["totals"] == {"gmv": 0.0, "roi": 0.0}
    assert payload["missingFields"] == ["stat_cost"]
    assert len(payload["rows"]) == 1


def test_fetch_room_metrics_skips_when_core_field_not_declared(monkeypatch):
    """声明里缺核心字段就不发 B 请求，也不用 0 补。"""
    svc._METRIC_PLAN_CACHE.clear()
    calls: list[str] = []

    def fake_get(path, params, token, retries=2, ttl=None, max_wait=None):
        calls.append(path)
        if path == svc.ROOM_CONFIG_PATH:
            # 只有消耗，没有 GMV/ROI
            return {
                "code": 0,
                "data": {
                    "custom_config_datas": [
                        {
                            "data_topic": "OVERALL_ROI_LIVE_AWEME",
                            "metrics": [{"field": "stat_cost_for_roi2", "unit": "3"}],
                        }
                    ]
                },
            }, ""
        raise AssertionError("核心字段缺失时不应请求 dimension_data/room/get")

    monkeypatch.setattr(svc.material_board_service, "_get", fake_get)
    payload = svc.fetch_room_metrics(
        "1001", "r-2", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0), "t"
    )
    assert payload["status"] == SourceStatus.EMPTY
    assert "缺" in payload["message"] and "gmv" in payload["message"]
    assert calls and all(path == svc.ROOM_CONFIG_PATH for path in calls)
    assert payload["diagnosis"]["step4Rows"]["status"] == "empty"


def test_sync_today_sessions_persists_aweme_avatar(db, monkeypatch):
    """today_live 的 aweme_avatar / aweme_name / room_title 落库，账户级也更新。"""
    _advertiser(db, "1001", "账户一")
    monkeypatch.setattr(today_live_service, "QianchuanSource", _FakeAwemeSource)
    monkeypatch.setattr(
        today_live_service,
        "fetch_today_rooms",
        lambda *args, **kwargs: {
            "status": SourceStatus.OK,
            "rows": [
                {
                    "room_id": "room-9",
                    "room_status": "LIVING",
                    "start_time": "2026-12-20 10:00:00",
                    "aweme_avatar": ["https://p3.example.com/a.jpg?sig=1"],
                    "room_title": "今日直播",
                }
            ],
            "errors": [],
        },
    )
    monkeypatch.setattr(
        today_live_service,
        "fetch_room_detail",
        lambda *args, **kwargs: {
            "status": SourceStatus.OK,
            "data": {
                "start_time": "2026-12-20 10:05:00",
                "room_status": "LIVING",
                "room_title": "今日直播",
                "aweme_avatar": ["https://p3.example.com/a.jpg?sig=2"],
                "aweme_name": "小店号",
            },
            "errors": [],
        },
    )
    result = today_live_service.sync_today_sessions(
        db, "1001", date(2026, 12, 20), token="t"
    )
    assert result["rooms"] == 1
    row = db.scalars(select(DimLiveRoomSession)).one()
    assert row.aweme_avatar.endswith("sig=2")
    assert row.aweme_name == "小店号"
    assert row.room_title == "今日直播"
    account = db.scalars(select(Advertiser)).one()
    assert account.aweme_avatar.endswith("sig=2")
    assert account.aweme_id == "aw-1"


def test_list_sessions_returns_proxy_avatar_path(db, monkeypatch):
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "r-avatar", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0))
    row = db.scalars(select(DimLiveRoomSession)).one()
    row.aweme_id = "aw-1"
    row.aweme_avatar = "https://p3.example.com/a.jpg?sig=1"
    db.commit()
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "")
    payload = svc.list_sessions(db, ["1001"], date(2026, 12, 19), date(2026, 12, 19))
    item = payload["items"][0]
    assert item["awemeAvatar"].startswith("/api/v1/live-analysis/aweme-avatar")
    assert "awemeId=aw-1" in item["awemeAvatar"]
    # 不返回即将过期的签名直链
    assert "sig=1" not in item["awemeAvatar"]


def test_resolve_aweme_avatar_uses_db_and_api_redirects(db, api_app):
    from app.core.clock import utcnow

    today_live_service._AVATAR_CACHE.clear()
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "r-av", datetime(2026, 12, 19, 10, 0), datetime(2026, 12, 19, 11, 0))
    row = db.scalars(select(DimLiveRoomSession)).one()
    row.aweme_id = "aw-1"
    row.aweme_avatar = "https://p3.example.com/a.jpg?sig=1"
    row.aweme_avatar_at = utcnow()
    db.commit()

    payload = today_live_service.resolve_aweme_avatar(db, "1001", "aw-1")
    assert payload["url"] == "https://p3.example.com/a.jpg?sig=1"
    assert payload["stale"] is False

    status, _ = _asgi_get(
        api_app, "/api/v1/live-analysis/aweme-avatar", "advertiserId=1001&awemeId=aw-1"
    )
    assert status == 302
    # 库里没有的账户：404，不触达上游
    status, _ = _asgi_get(
        api_app, "/api/v1/live-analysis/aweme-avatar", "advertiserId=9999"
    )
    assert status == 404


def test_session_data_status_surfaces_platform_error_detail(db):
    """红条要能显示平台 code / message / request_id，而不是只有通用文案。"""
    _advertiser(db, "1001", "账户一")
    db.add(
        SyncRun(
            source="qianchuan",
            granularity="room",
            stat_date=date(2026, 12, 20),
            advertiser_id="1001",
            status="error",
            row_count=0,
            message="code=40000 下游依赖服务相关错误 request_id=req-9",
            finished_at=datetime(2026, 12, 20, 3, 0),
        )
    )
    db.commit()
    status = svc.session_data_status(db, ["1001"], date(2026, 12, 20), date(2026, 12, 20))
    assert status["status"] == "error"
    assert status["platformCode"] == 40000
    assert status["requestId"] == "req-9"
    assert "下游依赖服务相关错误" in status["message"]
    assert "code=40000" in status["platformMessage"]
    account = status["accounts"][0]
    assert account["platformCode"] == 40000
    assert account["requestId"] == "req-9"


def test_board_refresh_meta_and_cooldown_rows():
    import time as _time

    meta = live_board_service._refresh_meta(
        {"generatedAt": "2026-12-20T10:00:00"}, ["1001"]
    )
    assert meta["refreshedAt"] == "2026-12-20T10:00:00"
    assert meta["refreshIntervalSeconds"] == 30
    assert meta["manualRefreshMinIntervalSeconds"] == 10
    assert meta["nextRefreshAt"]

    material_board_service.clear_screen_cooldown()
    material_board_service._SCREEN_COOLDOWN["1001"] = {
        "until": _time.time() + 120,
        "error": "code=40000 下游依赖服务相关错误",
        "at": _time.time(),
    }
    rows = live_board_service._cooldown_rows(["1001", "1002"])
    material_board_service.clear_screen_cooldown()
    assert len(rows) == 1
    assert rows[0]["advertiserId"] == "1001"
    assert rows[0]["source"] == "live_screen"
    assert rows[0]["degraded"] is True
    assert rows[0]["remainingSeconds"] > 0


def test_sync_metrics_skips_finished_session_without_platform_end_time(db, monkeypatch):
    """FINISH 场次缺平台 end_time：不拿 now 当终点查询 B，直接留痕跳过。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "r-no-end", datetime(2026, 12, 19, 10, 0), None, status="FINISH")
    calls = []
    monkeypatch.setattr(svc, "fetch_room_metrics", lambda *args, **kwargs: calls.append(args) or {})
    result = svc.sync_metrics(db, "1001", date(2026, 12, 19), date(2026, 12, 19), token="t")
    assert calls == []
    assert result["ok"] == 0
    assert any("end_time" in item for item in result["errors"])
    fact = db.scalars(select(FactLiveRoomSessionMetrics)).one()
    assert fact.pull_status == "error"


# ---------------------------------------------------------------------------
# 直播计划小时归因（2026-12-20 用户新口径）
# 接口：report/uni_promotion/data/get + OVERALL_ROI_LIVE_AWEME + range_stat_time_hour
# ---------------------------------------------------------------------------


def _plan_row(
    hour_text: str,
    *,
    cost: float | None = None,
    gmv: float | None = None,
    orders: float | None = None,
    roi: float | None = None,
) -> dict:
    metrics: dict = {}
    if cost is not None:
        metrics["stat_cost"] = cost
    if gmv is not None:
        metrics["total_pay_order_gmv_for_roi2"] = gmv
    if orders is not None:
        metrics["total_pay_order_count_for_roi2"] = orders
    if roi is not None:
        metrics["total_prepay_and_pay_order_roi2"] = roi
    return {"dimensions": {"range_stat_time_hour": hour_text}, "metrics": metrics}


def _patch_plan_hours(monkeypatch, by_day: dict) -> list[date]:
    """直播计划小时行按北京日期注入；素材/画面默认 0 行，只验证归因本身。"""
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(svc, "_fetch_material_rows", lambda *args, **kwargs: ([], ""))
    monkeypatch.setattr(svc, "_fetch_screen_rows", lambda *args, **kwargs: ([], ""))
    seen: list[date] = []

    def fake(_db, _adv, day, _token):
        seen.append(day)
        return list(by_day.get(day, [])), ""

    monkeypatch.setattr(svc, "_fetch_live_plan_hour_rows", fake)
    return seen


def test_live_plan_hour_backfills_cost_gmv_orders_roi(db, monkeypatch):
    """开播小时 → 下播小时闭区间整桶求和，GMV/订单/ROI 一起回填，source 标明归因来源。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 9), datetime(2026, 12, 18, 12, 46))
    _patch_plan_hours(
        monkeypatch,
        {
            date(2026, 12, 18): [
                _plan_row("10:00 ~ 11:00", cost=100, gmv=200, orders=4, roi=2.0),
                _plan_row("11:00 ~ 12:00", cost=50, gmv=100, orders=2, roi=2.0),
                _plan_row("12:00 ~ 13:00", cost=30, gmv=60, orders=1, roi=2.0),
                # 场次窗口外的小时（13~14）不应计入
                _plan_row("13:00 ~ 14:00", cost=999, gmv=1998, orders=99),
            ]
        },
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["metricsStatus"] == "live_plan_hour"
    assert payload["metrics"]["available"] is True
    assert payload["metrics"]["cost"] == 180.0
    assert payload["metrics"]["gmv"] == 360.0
    assert payload["metrics"]["roi"] == 2.0
    assert payload["metrics"]["payOrderCount"] == 7
    assert payload["metrics"]["estimate"] is False
    assert payload["metrics"]["sourceLabel"] == "直播计划小时归因"
    # 不是平台场次级口径：B 原值仍是 None（本场没有事实行）
    assert payload["metrics"]["platformRaw"] is None
    assert payload["sessionCost"] == 180.0
    assert payload["sessionCostSource"] == "live_plan_hour"
    assert payload["sessionCostIsEstimate"] is False
    assert any("直播计划小时报表" in note for note in payload["notes"])


def test_live_plan_hour_cross_midnight_reads_two_days(db, monkeypatch):
    """跨零点：23 点桶取开播日、次日 0 点桶取次日，合计不能漏。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 23, 10), datetime(2026, 12, 19, 0, 40))
    seen = _patch_plan_hours(
        monkeypatch,
        {
            date(2026, 12, 18): [_plan_row("23:00 ~ 24:00", cost=100, gmv=250, orders=5)],
            date(2026, 12, 19): [_plan_row("00:00 ~ 01:00", cost=50, gmv=100, orders=2)],
        },
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert seen == [date(2026, 12, 18), date(2026, 12, 19)]
    assert payload["hourBuckets"] == ["2026-12-18 23:00", "2026-12-19 00:00"]
    assert payload["metrics"]["cost"] == 150.0
    assert payload["metrics"]["gmv"] == 350.0
    assert payload["metrics"]["payOrderCount"] == 7


def test_live_plan_hour_overlap_split_by_minutes(db, monkeypatch):
    """同一小时被两场覆盖：按直播分钟占比拆分，两场合计等于该桶，不重复计。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-a", datetime(2026, 12, 18, 10, 30), datetime(2026, 12, 18, 11, 0))
    _session(db, "1001", "room-b", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 10, 50))
    _patch_plan_hours(
        monkeypatch, {date(2026, 12, 18): [_plan_row("10:00 ~ 11:00", cost=80, gmv=160, orders=8)]}
    )
    room_a = svc.session_detail(db, "1001", "room-a")
    room_b = svc.session_detail(db, "1001", "room-b")
    # A 30 分钟 / B 50 分钟 → 80 × 30/80 = 30，80 × 50/80 = 50
    assert room_a["metrics"]["cost"] == 30.0
    assert room_b["metrics"]["cost"] == 50.0
    assert room_a["metrics"]["cost"] + room_b["metrics"]["cost"] == 80.0
    assert room_a["metrics"]["gmv"] + room_b["metrics"]["gmv"] == 160.0


def test_live_plan_hour_duplicate_hour_rows_counted_once(db, monkeypatch):
    """同一小时返回多行（分页/重试重复）：只计一次，不把同一笔计划消耗加两遍。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    _patch_plan_hours(
        monkeypatch,
        {
            date(2026, 12, 18): [
                _plan_row("10:00 ~ 11:00", cost=100, gmv=200, orders=4),
                _plan_row("10:00 ~ 11:00", cost=100, gmv=200, orders=4),
            ]
        },
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["metrics"]["cost"] == 100.0
    assert payload["metrics"]["gmv"] == 200.0
    assert payload["metrics"]["payOrderCount"] == 4


def test_live_plan_hour_missing_fields_stay_null(db, monkeypatch):
    """只返回消耗：GMV/订单/ROI 一律 null，不用 0 补。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    _patch_plan_hours(
        monkeypatch, {date(2026, 12, 18): [_plan_row("10:00 ~ 11:00", cost=88)]}
    )
    metrics = svc.session_detail(db, "1001", "room-1")["metrics"]
    assert metrics["cost"] == 88.0
    assert metrics["gmv"] is None
    assert metrics["roi"] is None
    assert metrics["payOrderCount"] is None
    assert metrics["settleAmount"] is None


def test_live_plan_hour_zero_cost_not_used_as_backfill(db, monkeypatch):
    """直播计划小时行全 0：不算可用回填值，指标保持 null，不写成 0。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    _patch_plan_hours(
        monkeypatch, {date(2026, 12, 18): [_plan_row("10:00 ~ 11:00", cost=0, gmv=0, orders=0)]}
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["metrics"]["cost"] is None
    assert payload["metrics"]["metricsStatus"] != "live_plan_hour"
    assert payload["sessionCostSource"] == "hour_bucket_sum"


def test_live_plan_hour_empty_falls_back_to_local_estimate(db, monkeypatch):
    """直播计划小时报表为空：回退本地小时快照，estimate=true，列表给出原因。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    _patch_plan_hours(monkeypatch, {})
    monkeypatch.setattr(
        svc, "_fetch_material_rows", lambda *args, **kwargs: ([_material_row("10:00 ~ 11:00", "111", "素材A", 60)], "")
    )
    monkeypatch.setattr(
        svc, "_fetch_screen_rows", lambda *args, **kwargs: ([_screen_row("10:00 ~ 11:00", 40)], "")
    )
    detail = svc.session_detail(db, "1001", "room-1")
    assert detail["sessionCost"] == 100.0
    assert detail["sessionCostSource"] == "hour_bucket_sum"
    assert detail["sessionCostIsEstimate"] is True
    assert detail["metrics"]["cost"] is None
    assert any("回退本地小时快照" in note for note in detail["notes"])

    listed = svc.list_sessions(db, ["1001"], date(2026, 12, 18), date(2026, 12, 18))["items"][0]
    assert listed["metricsStatus"] == "no_rows"
    assert listed["cost"] is None
    assert listed["estimate"]["source"] == "hour_bucket_sum"
    assert listed["estimate"]["estimated"] is True
    assert listed["estimate"]["planHourReason"]


def test_list_sessions_backfills_from_live_plan_hour(db, monkeypatch):
    """列表：B 无可用值时用直播计划小时归因填 cost/gmv/roi，并标 metricsStatus。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0))
    _patch_plan_hours(
        monkeypatch,
        {date(2026, 12, 18): [_plan_row("10:00 ~ 11:00", cost=66.5, gmv=133, orders=3)]},
    )
    item = svc.list_sessions(db, ["1001"], date(2026, 12, 18), date(2026, 12, 18))["items"][0]
    assert item["metricsStatus"] == "live_plan_hour"
    assert item["hasMetrics"] is True
    assert item["cost"] == 66.5
    assert item["gmv"] == 133.0
    assert item["roi"] == 2.0
    assert item["payOrderCount"] == 3
    assert item["metricsSource"] == "live_plan_hour"
    assert item["metricsSourceLabel"] == "直播计划小时归因"
    assert item["estimate"]["estimated"] is False
