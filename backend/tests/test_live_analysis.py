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


def test_material_attribution_cut_by_next_session(db, monkeypatch):
    """下一场开播切割归因窗口：下播滑翔整桶归上一场，下一场不重复计入同一桶。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-a", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=100, aweme_id="aw-1")
    _session(db, "1001", "room-b", datetime(2026, 12, 18, 11, 40), datetime(2026, 12, 18, 12, 30), cost=100, aweme_id="aw-1")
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
                _material_row("10:00 ~ 11:00", "111", "素材A", 30),
                _material_row("10:00 ~ 11:00", "222", "素材B", 10),
                _material_row("11:00 ~ 12:00", "111", "素材A", 20),  # 下播后滑翔，整桶归 A
                _material_row("12:00 ~ 13:00", "222", "素材B", 40),
            ],
            "",
        ),
    )

    room_a = svc.session_detail(db, "1001", "room-a")
    assert room_a["attributionWindow"]["endBasis"] == "next_session"
    assert room_a["attributionWindow"]["nextSessionRoomId"] == "room-b"
    assert room_a["attributionWindow"]["endAt"] == "2026-12-18 11:40:00"
    assert room_a["attributedCost"] == 60.0
    assert room_a["coreAttributedCost"] == 40.0
    assert room_a["tailCost"] == 20.0
    assert room_a["materialCostSum"] == 60.0
    assert room_a["unassignedCost"] == 60.0  # 100 - 核心窗口归因 40
    assert room_a["overflowCost"] == 0.0
    row_111 = next(item for item in room_a["materials"] if item["materialId"] == "111")
    assert row_111["title"] == "素材A"
    assert row_111["coverUrl"] == "https://cdn/a.jpg"
    assert row_111["bucketCount"] == 2
    assert row_111["costEstimate"] == 50.0
    assert row_111["coreCost"] == 30.0
    assert row_111["tailCost"] == 20.0
    assert row_111["costShare"] == round(50 / 60, 4)
    assert row_111["estimated"] is True
    assert any("下一场" in note for note in room_a["notes"])

    room_b = svc.session_detail(db, "1001", "room-b")
    # 11:00 桶起点早于 B 开播，整桶归 A，B 只有 12:00 桶
    assert room_b["attributedCost"] == 40.0
    assert room_b["tailCost"] == 0.0


def test_whole_bucket_not_proportional(db, monkeypatch):
    """开播所在整点桶不按分钟比例拆分：桶起点不在窗口内就不计入本场。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 30), datetime(2026, 12, 18, 11, 0), cost=70)
    _session(db, "1001", "room-next", datetime(2026, 12, 18, 12, 0), datetime(2026, 12, 18, 13, 0), cost=100)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: (
            [
                _material_row("10:00 ~ 11:00", "111", "素材A", 60),  # 起点 10:00 < 开播 10:30 → 不属于本场
                _material_row("11:00 ~ 12:00", "111", "素材A", 20),  # 起点在归因窗口 [10:30, 12:00) → 整桶
            ],
            "",
        ),
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["attributedCost"] == 20.0  # 不是 60 × 0.5
    assert payload["coreAttributedCost"] == 0.0
    assert payload["tailCost"] == 20.0
    assert payload["unassignedCost"] == 70.0
    assert payload["materials"][0]["bucketCount"] == 1


def test_aweme_preferred_when_finding_next_session(db, monkeypatch):
    """同一账户不同抖音号并行：优先用同 aweme 的下一场切割，而不是更早的别号场次。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-a", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=100, aweme_id="aw-1")
    _session(db, "1001", "room-b", datetime(2026, 12, 18, 11, 10), datetime(2026, 12, 18, 12, 0), cost=100, aweme_id="aw-2")
    _session(db, "1001", "room-c", datetime(2026, 12, 18, 11, 50), datetime(2026, 12, 18, 12, 30), cost=100, aweme_id="aw-1")
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: ([_material_row("11:00 ~ 12:00", "111", "素材A", 10)], ""),
    )
    payload = svc.session_detail(db, "1001", "room-a")
    assert payload["attributionWindow"]["match"] == "same_aweme"
    assert payload["attributionWindow"]["nextSessionRoomId"] == "room-c"
    assert payload["attributionWindow"]["endAt"] == "2026-12-18 11:50:00"
    assert payload["tailCost"] == 10.0


def test_last_session_tail_cap_configurable(db, monkeypatch):
    """当天最后一场按「下播 +N 分钟」封顶，N 可配置。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-last", datetime(2026, 12, 18, 21, 0), datetime(2026, 12, 18, 22, 0), cost=100)
    monkeypatch.setattr(svc.settings, "live_analysis_tail_minutes", 5)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: (
            [
                _material_row("21:00 ~ 22:00", "111", "素材A", 5),
                _material_row("22:00 ~ 23:00", "111", "素材A", 10),  # 下播后滑翔，落在封顶窗口内
                _material_row("23:00 ~ 24:00", "111", "素材A", 50),
            ],
            "",
        ),
    )
    payload = svc.session_detail(db, "1001", "room-last")
    assert payload["attributionWindow"]["endBasis"] == "tail_cap"
    assert payload["attributionWindow"]["tailMinutes"] == 5
    assert payload["attributionWindow"]["endAt"] == "2026-12-18 22:05:00"
    assert payload["attributedCost"] == 15.0  # 23:00 桶在封顶之后，不归本场
    assert payload["coreAttributedCost"] == 5.0
    assert payload["tailCost"] == 10.0
    assert payload["unassignedCost"] == 95.0


def test_material_overflow_not_scaled(db, monkeypatch):
    """素材归因合计高于平台场次消耗：不缩放，保留 overflowCost 并说明来源。"""
    _advertiser(db, "1001", "账户一")
    _session(db, "1001", "room-1", datetime(2026, 12, 18, 10, 0), datetime(2026, 12, 18, 11, 0), cost=100)
    monkeypatch.setattr(svc, "resolve_access_token", lambda _db: "token")
    monkeypatch.setattr(
        svc,
        "_fetch_material_rows",
        lambda _db, _adv, day, token: ([_material_row("10:00 ~ 11:00", "111", "素材A", 150)], ""),
    )
    payload = svc.session_detail(db, "1001", "room-1")
    assert payload["attributedCost"] == 150.0
    assert payload["materials"][0]["costEstimate"] == 150.0  # 不缩放
    assert payload["overflowCost"] == 50.0
    assert payload["unassignedCost"] == 0.0
    assert any("overflowCost" in note for note in payload["notes"])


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
