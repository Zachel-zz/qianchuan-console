"""直播大屏「按账户独立刷新」：在播账户列表 + 单账户卡片。

背景（2026-12-20 用户现场）：一轮把 4 个在播账户全建完才一起返回，慢账户拖整屏、
卡片一起出现一起消失。改为：
- /dashboard/live-board/accounts 只查 today_live 拿「谁在播、几点开播」，30 秒缓存；
- /dashboard/live-board/room 单账户 45 秒缓存 + 10 秒手动刷新节流 + 按账户冷却；
- 同账户并发 single-flight，不同账户互不阻塞，全局并发上限 BOARD_GLOBAL_CONCURRENCY；
- 整屏 /live-board 保留，新接口不依赖整屏 build。

这些用例全部离线：只 monkeypatch 平台读取与 _build_room，不发真实请求。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.advertising import Advertiser
from app.models.live_analysis import DimLiveRoomSession
from app.services import live_board_service, material_board_service, today_live_service


@pytest.fixture()
def engine():
    """内存库：worker 线程也要能连，所以用 StaticPool + check_same_thread=False。"""
    engine = create_engine(
        "sqlite:///:memory:",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db(engine):
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    session.add_all([_account("A", "账户A", "aweme-a"), _account("B", "账户B", "aweme-b")])
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _account(advertiser_id: str, name: str = "", aweme_id: str = "") -> Advertiser:
    return Advertiser(
        advertiser_id=advertiser_id,
        name=name or f"账户{advertiser_id}",
        aweme_id=aweme_id,
        aweme_name=f"抖音{advertiser_id}" if aweme_id else "",
        aweme_avatar="https://p3.douyinpic.com/avatar.png" if aweme_id else "",
    )


def _living_row(room_id: str, room_status: str = "LIVING", start: str = "2026-12-20 14:00:00") -> dict:
    return {
        "room_id": room_id,
        "room_status": room_status,
        "start_time": start,
        "end_time": "",
    }


@pytest.fixture(autouse=True)
def _clean_state():
    """模块级缓存/冷却跨用例共享，逐个用例前后清干净。"""
    def _clear():
        today_live_service._ACCOUNTS_CACHE.clear()
        today_live_service._ACCOUNTS_LAST_OK.clear()
        live_board_service._ROOM_CARD_CACHE.clear()
        live_board_service._ROOM_CARD_INFLIGHT.clear()
        live_board_service._BOARD_CACHE.clear()
        material_board_service.clear_screen_cooldown()

    _clear()
    yield
    _clear()


# ---------------------------------------------------------------------------
# 在播账户列表
# ---------------------------------------------------------------------------


def _patch_accounts_platform(
    monkeypatch,
    *,
    living: dict,
    detail_start: dict,
    detail_end: dict | None = None,
    failure: str = "",
):
    monkeypatch.setattr(today_live_service, "resolve_access_token", lambda db: "token")
    detail_end = detail_end or {}

    def fake_rooms(advertiser_id, aweme_id, day, token, room_status="ALL", ad_status="ALL"):
        if failure:
            return {
                "status": SourceStatus.ERROR,
                "rows": [],
                "errors": [failure],
                "platformCode": 40000,
                "platformMessage": failure,
                "requestId": "rid-1",
            }
        rows = living.get(advertiser_id) or []
        return {
            "status": SourceStatus.OK if rows else SourceStatus.EMPTY,
            "rows": rows,
            "errors": [],
            "platformCode": 0,
            "platformMessage": "",
        }

    def fake_detail(advertiser_id, room_id, token):
        if failure:
            return {
                "status": SourceStatus.ERROR,
                "data": {},
                "errors": [failure],
                "platformMessage": failure,
            }
        return {
            "status": SourceStatus.OK,
            "data": {
                "start_time": detail_start[room_id],
                "end_time": detail_end.get(room_id, ""),
                "room_status": "LIVING",
            },
            "errors": [],
        }

    monkeypatch.setattr(today_live_service, "fetch_today_rooms", fake_rooms)
    monkeypatch.setattr(today_live_service, "fetch_room_detail", fake_detail)


def test_accounts_list_uses_detail_start_and_caches(monkeypatch, db):
    _patch_accounts_platform(
        monkeypatch,
        living={"A": [_living_row("r-a")], "B": [_living_row("r-b", "FINISH")]},
        detail_start={"r-a": "2026-12-20 14:03:12"},
    )

    first = today_live_service.live_board_accounts(db, ["A", "B"])
    assert first["cacheHit"] is False
    assert first["stale"] is False
    assert first["errors"] == []
    # 只有 LIVING 进列表；开播时间取 detail 的实际开播，不是列表创建时间
    assert [item["advertiserId"] for item in first["accounts"]] == ["A"]
    item = first["accounts"][0]
    assert item["startAt"] == "2026-12-20 14:03:12"
    assert item["startAtBasis"] == "platform_detail"
    assert item["awemeId"] == "aweme-a"
    assert item["awemeAvatar"] == today_live_service.avatar_proxy_path("A", "aweme-a")
    assert item["status"] == "LIVING"
    assert item["degraded"] is False
    assert first["refreshedAt"] and first["serverTime"] and first["nextRefreshAt"]

    second = today_live_service.live_board_accounts(db, ["A", "B"])
    assert second["cacheHit"] is True
    assert second["accounts"] == first["accounts"]


def test_accounts_manual_refresh_is_throttled(monkeypatch, db):
    _patch_accounts_platform(
        monkeypatch, living={"A": [_living_row("r-a")]}, detail_start={"r-a": "2026-12-20 14:00:00"}
    )
    today_live_service.live_board_accounts(db, ["A"])
    throttled = today_live_service.live_board_accounts(db, ["A"], refresh=True)
    assert throttled["refreshThrottled"] is True
    assert throttled["cacheHit"] is True
    assert "手动刷新最短间隔" in throttled["refreshThrottledReason"]


def test_accounts_stale_keeps_last_success_and_error_text(monkeypatch, db):
    _patch_accounts_platform(
        monkeypatch, living={"A": [_living_row("r-a")]}, detail_start={"r-a": "2026-12-20 14:00:00"}
    )
    ok = today_live_service.live_board_accounts(db, ["A"])
    assert ok["accounts"] and ok["stale"] is False

    # 缓存过期后平台报错：保留上次成功列表，不清空，并把 code/request_id 带回
    today_live_service._ACCOUNTS_CACHE["A"] = {"at": 0, "value": today_live_service._ACCOUNTS_CACHE["A"]["value"]}
    _patch_accounts_platform(
        monkeypatch,
        living={},
        detail_start={},
        failure="code=40000 下游依赖服务相关错误 request_id=rid-9",
    )
    stale = today_live_service.live_board_accounts(db, ["A"])
    assert stale["stale"] is True
    assert [item["advertiserId"] for item in stale["accounts"]] == ["A"]
    assert stale["accounts"][0]["degraded"] is True
    assert stale["accounts"][0]["startAt"] == "2026-12-20 14:00:00"
    assert stale["errors"][0]["code"] == 40000
    assert stale["errors"][0]["requestId"] == "rid-9"
    assert stale["errors"][0]["stage"] == "room_list"


def test_accounts_without_token_returns_reason(monkeypatch, db):
    monkeypatch.setattr(today_live_service, "resolve_access_token", lambda db: "")
    payload = today_live_service.live_board_accounts(db, ["A"])
    assert payload["accounts"] == []
    assert payload["stale"] is True
    assert "access_token" in payload["errors"][0]["message"]


# ---------------------------------------------------------------------------
# 单账户卡片
# ---------------------------------------------------------------------------


def _canned_room(advertiser_id: str, **extra) -> dict:
    return {
        "advertiserId": advertiser_id,
        "advertiserName": f"账户{advertiser_id}",
        "isLive": True,
        "liveStartAt": "2026-12-20T06:00:00",
        "sessionCost": 12.5,
        "missing": {},
        "errors": [],
        "screenStatus": {
            "available": True,
            "error": "",
            "rowCount": 1,
            "degraded": False,
            "cooldownUntil": "",
            "nextRetryAt": "",
        },
        **extra,
    }


@pytest.fixture
def room_env(monkeypatch, engine, db):
    """把 SessionLocal / _build_room 换成可控桩，统计真实构建次数。"""
    calls: list[str] = []
    monkeypatch.setattr(
        live_board_service,
        "SessionLocal",
        lambda: sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)(),
    )

    def fake_build(db, account, material_sort="cost", material_limit=20, stagger_seconds=0.0):
        calls.append(account.advertiser_id)
        return _canned_room(account.advertiser_id)

    monkeypatch.setattr(live_board_service, "_build_room", fake_build)
    # 单卡在播判定单独测；缓存/冷却/超时用例默认视为在播，避免每个用例都打平台
    monkeypatch.setattr(
        live_board_service,
        "_room_live_gate",
        lambda db, aid: {"live": True, "reason": "", "degraded": False, "entry": {}},
    )
    return {"calls": calls, "db": db}


def test_room_card_cache_and_manual_throttle(room_env):
    db = room_env["db"]
    first = live_board_service.build_room_card(db, "A")
    assert first["cacheHit"] is False
    assert first["stale"] is False
    assert first["room"]["advertiserId"] == "A"
    assert first["refreshIntervalSeconds"] == live_board_service.ROOM_CARD_CACHE_TTL_SECONDS
    assert first["nextRefreshAt"] and first["serverTime"] and first["refreshedAt"]
    assert first["cooldown"]["active"] is False
    assert first["screenStatus"]["available"] is True
    assert room_env["calls"] == ["A"]

    cached = live_board_service.build_room_card(db, "A")
    assert cached["cacheHit"] is True
    assert room_env["calls"] == ["A"]

    throttled = live_board_service.build_room_card(db, "A", refresh=True)
    assert throttled["refreshThrottled"] is True
    assert throttled["cacheHit"] is True
    assert room_env["calls"] == ["A"]

    # 缓存过期后 refresh=true 才真的重算
    live_board_service._ROOM_CARD_CACHE[f"A|cost|20"]["at"] -= (
        live_board_service.ROOM_CARD_CACHE_TTL_SECONDS + 1
    )
    rebuilt = live_board_service.build_room_card(db, "A", refresh=True)
    assert rebuilt["cacheHit"] is False
    assert room_env["calls"] == ["A", "A"]


def test_room_card_cooldown_is_per_account(room_env):
    material_board_service._SCREEN_COOLDOWN["A"] = {
        "until": time.time() + 120,
        "error": "code=40000 下游依赖服务相关错误",
        "at": time.time(),
    }
    db = room_env["db"]
    a = live_board_service.build_room_card(db, "A")
    b = live_board_service.build_room_card(db, "B")
    assert a["cooldown"]["active"] is True
    assert a["cooldown"]["remainingSeconds"] > 0
    assert "40000" in a["cooldown"]["lastError"]
    # B 不受 A 的冷却影响
    assert b["cooldown"]["active"] is False
    assert b["cooldown"]["remainingSeconds"] == 0


def test_room_card_failure_is_isolated_and_keeps_platform_text(monkeypatch, room_env):
    def fake_build(db, account, material_sort="cost", material_limit=20, stagger_seconds=0.0):
        if account.advertiser_id == "A":
            raise RuntimeError("code=40000 下游依赖服务相关错误 request_id=rid-7")
        return _canned_room(account.advertiser_id)

    monkeypatch.setattr(live_board_service, "_build_room", fake_build)
    db = room_env["db"]
    failed = live_board_service.build_room_card(db, "A")
    ok = live_board_service.build_room_card(db, "B")

    assert failed["room"] is None
    assert failed["stale"] is True
    assert failed["errors"][0]["code"] == 40000
    assert failed["errors"][0]["requestId"] == "rid-7"
    assert failed["errors"][0]["degraded"] is True
    assert failed["screenStatus"]["available"] is False
    # 另一个账户完全不受影响
    assert ok["room"]["advertiserId"] == "B"
    assert ok["errors"] == []
    assert ok["stale"] is False


def test_room_card_failure_falls_back_to_last_success(monkeypatch, room_env):
    db = room_env["db"]
    first = live_board_service.build_room_card(db, "A")
    assert first["room"] is not None

    live_board_service._ROOM_CARD_CACHE["A|cost|20"]["at"] -= (
        live_board_service.ROOM_CARD_CACHE_TTL_SECONDS + 1
    )
    monkeypatch.setattr(
        live_board_service,
        "_build_room",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("code=500 服务异常")),
    )
    degraded = live_board_service.build_room_card(db, "A")
    assert degraded["stale"] is True
    assert degraded["room"]["advertiserId"] == "A"  # 回退上一次成功卡片
    assert degraded["errors"][0]["message"] == "code=500 服务异常"


def test_room_card_fallback_skips_ended_room(monkeypatch, room_env):
    """构建失败回退上一次卡片时，直播间已下播就不回退（room=null + notLive）。"""
    monkeypatch.setattr(
        live_board_service,
        "_build_room",
        lambda db, account, *a, **k: _canned_room(
            account.advertiser_id, platformDetailStatus="FINISH"
        ),
    )
    db = room_env["db"]
    first = live_board_service.build_room_card(db, "A")
    assert first["room"]["platformDetailStatus"] == "FINISH"

    live_board_service._ROOM_CARD_CACHE["A|cost|20"]["at"] -= (
        live_board_service.ROOM_CARD_CACHE_TTL_SECONDS + 1
    )
    monkeypatch.setattr(
        live_board_service,
        "_build_room",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("code=500 服务异常")),
    )
    payload = live_board_service.build_room_card(db, "A")

    assert payload["room"] is None
    assert payload["notLive"] is True
    assert payload["stale"] is True
    assert "已下播" in payload["reason"]


def test_full_board_only_returns_still_live_rooms(monkeypatch, room_env):
    """整屏（回退目标）只返回仍在播的直播间，已 FINISH 的进 skipped。"""
    db = room_env["db"]
    for account in db.query(Advertiser).all():
        account.delivery_status = "DELIVERY_OK"
    db.commit()

    def fake_build(db, account, material_sort="cost", material_limit=20, stagger_seconds=0.0):
        if account.advertiser_id == "A":
            return _canned_room("A", platformDetailStatus="FINISH")
        return _canned_room(account.advertiser_id)

    monkeypatch.setattr(live_board_service, "_build_room", fake_build)

    board = live_board_service._build_board_uncached(db, None)

    assert [room["advertiserId"] for room in board["rooms"]] == ["B"]
    ended = [item for item in board["skipped"] if item["reasonKind"] == "ended"]
    assert [item["advertiserId"] for item in ended] == ["A"]
    assert "已下播" in ended[0]["reason"]


def test_room_card_single_flight_merges_concurrent_requests(room_env, monkeypatch):
    """同一账户并发刷新只允许一次构建（single-flight），慢账户不重复打平台。"""
    calls = []
    started = threading.Event()

    def slow_build(db, account, material_sort="cost", material_limit=20, stagger_seconds=0.0):
        calls.append(account.advertiser_id)
        started.set()
        time.sleep(0.3)
        return _canned_room(account.advertiser_id)

    monkeypatch.setattr(live_board_service, "_build_room", slow_build)
    db = room_env["db"]
    results: list[dict] = []
    barrier = threading.Barrier(3)

    def worker():
        barrier.wait()
        results.append(live_board_service.build_room_card(db, "A", refresh=True))

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(results) == 3
    assert calls == ["A"]
    assert all(item["room"]["advertiserId"] == "A" for item in results)


def test_room_card_does_not_depend_on_full_board(monkeypatch, room_env):
    """/live-board/room 不触发整屏构建：整屏构建坏掉也不影响单账户卡片。"""
    monkeypatch.setattr(
        live_board_service,
        "_build_board_uncached",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应构建整屏")),
    )
    payload = live_board_service.build_room_card(room_env["db"], "A")
    assert payload["room"]["advertiserId"] == "A"
    assert live_board_service._BOARD_CACHE == {}


def test_full_board_refresh_meta_is_unchanged():
    """整屏接口兼容：刷新元数据字段保持原样，旧前端不用改。"""
    meta = live_board_service._refresh_meta(
        {"generatedAt": "2026-12-20T06:00:00", "rooms": [], "cooldowns": []}, ["A"]
    )
    assert meta["rooms"] == []
    assert meta["refreshedAt"]
    assert meta["nextRefreshAt"]
    assert meta["refreshIntervalSeconds"] == live_board_service.BOARD_REFRESH_INTERVAL_SECONDS
    assert meta["manualRefreshMinIntervalSeconds"] == 10
    assert isinstance(meta["cooldowns"], list)
    assert live_board_service.BOARD_GLOBAL_CONCURRENCY == 4


def test_accounts_sorted_by_start_time(monkeypatch, db):
    _patch_accounts_platform(
        monkeypatch,
        living={"A": [_living_row("r-a")], "B": [_living_row("r-b")]},
        detail_start={
            "r-a": (datetime(2026, 12, 20, 16, 0, 0)).strftime("%Y-%m-%d %H:%M:%S"),
            "r-b": (datetime(2026, 12, 20, 14, 0, 0)).strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    payload = today_live_service.live_board_accounts(db, ["A", "B"])
    # 按开播时间升序：前端据此错峰逐个请求单卡
    assert [item["advertiserId"] for item in payload["accounts"]] == ["B", "A"]
    assert payload["nextRefreshAt"] > payload["serverTime"]


def test_accounts_picks_earliest_living_room(monkeypatch, db):
    _patch_accounts_platform(
        monkeypatch,
        living={"A": [_living_row("r-late"), _living_row("r-early")]},
        detail_start={
            "r-late": "2026-12-20 18:00:00",
            "r-early": "2026-12-20 09:00:00",
        },
    )
    payload = today_live_service.live_board_accounts(db, ["A"])
    assert payload["accounts"][0]["roomId"] == "r-early"
    assert payload["accounts"][0]["startAt"] == "2026-12-20 09:00:00"


def test_accounts_cache_expires_after_ttl(monkeypatch, db):
    _patch_accounts_platform(
        monkeypatch, living={"A": [_living_row("r-a")]}, detail_start={"r-a": "2026-12-20 14:00:00"}
    )
    today_live_service.live_board_accounts(db, ["A"])
    today_live_service._ACCOUNTS_CACHE["A"]["at"] -= (
        today_live_service.ACCOUNTS_CACHE_TTL_SECONDS + 1
    )
    again = today_live_service.live_board_accounts(db, ["A"])
    assert again["cacheHit"] is False
    assert again["stale"] is False


def test_accounts_detail_failure_falls_back_to_list_start(monkeypatch, db):
    """detail 失败不能丢场次：退回列表 start_time 并标明 basis，同时保留错误原文。"""
    monkeypatch.setattr(today_live_service, "resolve_access_token", lambda db: "token")
    monkeypatch.setattr(
        today_live_service,
        "fetch_today_rooms",
        lambda advertiser_id, aweme_id, day, token, room_status="ALL", ad_status="ALL": {
            "status": SourceStatus.OK,
            "rows": [_living_row("r-a", start="2026-12-20 13:30:00")],
            "errors": [],
        },
    )
    monkeypatch.setattr(
        today_live_service,
        "fetch_room_detail",
        lambda advertiser_id, room_id, token: {
            "status": SourceStatus.ERROR,
            "data": {},
            "errors": ["code=40000 detail failed request_id=rid-d"],
            "platformMessage": "code=40000 detail failed request_id=rid-d",
        },
    )
    payload = today_live_service.live_board_accounts(db, ["A"])
    assert payload["accounts"][0]["startAt"] == "2026-12-20 13:30:00"
    assert payload["accounts"][0]["startAtBasis"] == "today_live_list"
    assert payload["stale"] is True
    assert payload["errors"][0]["stage"] == "room_detail"
    assert payload["errors"][0]["requestId"] == "rid-d"


def test_accounts_returns_avatar_proxy_for_signed_url():
    """头像稳定地址：签名直链会过期，返回后端代理路径（列表里已验证 awemeAvatar）。"""
    assert today_live_service.avatar_proxy_path("A", "aweme-a").startswith(
        "/api/v1/live-analysis/aweme-avatar"
    )


def test_room_card_expired_cache_still_used_on_timeout(monkeypatch, room_env):
    """构建超时：回退该账户上一次成功卡片并标 stale，不返回空卡。"""
    db = room_env["db"]
    live_board_service.build_room_card(db, "A")
    live_board_service._ROOM_CARD_CACHE["A|cost|20"]["at"] -= (
        live_board_service.ROOM_CARD_CACHE_TTL_SECONDS + 1
    )
    monkeypatch.setattr(live_board_service.settings, "live_board_build_timeout_seconds", 0.01)
    monkeypatch.setattr(
        live_board_service,
        "_build_room",
        lambda *a, **k: time.sleep(0.5) or _canned_room("A"),
    )
    payload = live_board_service.build_room_card(db, "A", refresh=True)
    assert payload["stale"] is True
    assert payload["room"]["advertiserId"] == "A"
    assert "超过" in payload["errors"][0]["message"]


def test_accounts_helper_keeps_timedelta_import_used():
    """保证测试文件自身的时间工具可用（避免误删 import 后静默通过）。"""
    assert datetime(2026, 12, 20) + timedelta(days=1) == datetime(2026, 12, 21)


# ---------------------------------------------------------------------------
# 在播判定：不信陈旧 LIVING，用 start/end 与当前时间交叉校验
# ---------------------------------------------------------------------------


def test_accounts_excludes_living_row_with_end_time_passed(monkeypatch, db):
    """平台返回 LIVING 但 detail 的 end_time 已过：必须排除，不能当在播。"""
    now = today_live_service.bj_now()
    start = (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    end = (now - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    _patch_accounts_platform(
        monkeypatch,
        living={"A": [_living_row("r-a", start=start)], "B": []},
        detail_start={"r-a": start},
        detail_end={"r-a": end},
    )
    payload = today_live_service.live_board_accounts(db, ["A"])
    assert payload["accounts"] == []
    assert payload["errors"] == []


def test_accounts_keeps_living_row_with_future_end_and_exposes_end(monkeypatch, db):
    now = today_live_service.bj_now()
    start = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    end = (now + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    _patch_accounts_platform(
        monkeypatch,
        living={"A": [_living_row("r-a", start=start)]},
        detail_start={"r-a": start},
        detail_end={"r-a": end},
    )
    payload = today_live_service.live_board_accounts(db, ["A"])
    assert [item["advertiserId"] for item in payload["accounts"]] == ["A"]
    assert payload["accounts"][0]["endAt"] == end
    assert payload["accounts"][0]["platformRoomStatus"] == "LIVING"


def test_accounts_does_not_revive_stale_living_after_end(monkeypatch, db):
    """平台报错时，上次成功已过 end_time 的结果不能再当在播复活。"""
    now = today_live_service.bj_now()
    today_live_service._ACCOUNTS_LAST_OK["A"] = {
        "advertiserId": "A",
        "roomId": "r-a",
        "status": "LIVING",
        "startAt": (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"),
        "endAt": (now - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S"),
        "cachedAt": utcnow().isoformat(timespec="seconds"),
    }
    _patch_accounts_platform(
        monkeypatch,
        living={"A": []},
        detail_start={},
        failure="code=50000 平台内部错误 request_id=rid-x",
    )
    payload = today_live_service.live_board_accounts(db, ["A"])
    assert payload["accounts"] == []
    assert payload["errors"][0]["code"] == 50000


def test_room_card_not_live_returns_null_room_with_reason(monkeypatch, room_env):
    """非在播账户：room=null + reason，不返回旧缓存卡片。"""
    db = room_env["db"]
    live_board_service.build_room_card(db, "A")
    monkeypatch.setattr(
        live_board_service,
        "_room_live_gate",
        lambda db, aid: {
            "live": False,
            "degraded": False,
            "reason": "平台未返回在播场次（可能已下播）",
            "entry": None,
        },
    )
    payload = live_board_service.build_room_card(db, "A", refresh=True)
    assert payload["room"] is None
    assert payload["notLive"] is True
    assert "已下播" in payload["reason"]
    assert payload["errors"][0]["stage"] == "not_live"
    assert room_env["calls"] == ["A"]  # 没有再触发平台建卡


def test_close_absent_sessions_marks_old_living_finish(db):
    """消失即收尾：平台列表不再返回的旧 LIVING 场次标 FINISH。"""
    old_start = utcnow() - timedelta(hours=3)
    db.add(
        DimLiveRoomSession(
            advertiser_id="A",
            room_id="r-old",
            room_start_at=old_start,
            stat_date=today_live_service.bj_today(),
            room_status="LIVING",
        )
    )
    db.add(
        DimLiveRoomSession(
            advertiser_id="A",
            room_id="r-new",
            room_start_at=utcnow() - timedelta(minutes=10),
            stat_date=today_live_service.bj_today(),
            room_status="LIVING",
        )
    )
    db.commit()
    closed = today_live_service._close_absent_sessions(db, "A", today_live_service.bj_today(), set())
    assert closed == 1
    rows = {
        row.room_id: row
        for row in db.query(DimLiveRoomSession).filter(DimLiveRoomSession.advertiser_id == "A").all()
    }
    assert rows["r-old"].room_status == "FINISH"
    assert rows["r-old"].end_time_raw == "platform_absent"
    # 刚开播 10 分钟的场次不收尾，避免平台偶发空列表误关
    assert rows["r-new"].room_status == "LIVING"
