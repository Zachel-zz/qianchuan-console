"""直播大屏「上一次成功快照」回退：超时/失败不能返回全 0。

覆盖：
- 快照服务按账户范围隔离、可重复读、clear 清空；
- build_board 超时 → stale=true + snapshotAt + 快照里的 rooms；
- build_board 失败且无快照 → hasSnapshot=false、rooms 为空、notes 明确提示；
- 新接口 /dashboard/live-board/new-materials/unknown 已在路由表里。
"""
import time

import pytest

from app.core.config import settings
from app.services import live_board_service, live_board_snapshot_service


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """每个测试用独立快照目录，并清掉内存缓存 / 在途任务，避免互相污染。"""
    monkeypatch.setattr(live_board_snapshot_service, "SNAPSHOT_DIR", tmp_path)
    live_board_service._BOARD_CACHE.clear()
    with live_board_service._BOARD_INFLIGHT_LOCK:
        live_board_service._BOARD_INFLIGHT.clear()
    yield tmp_path
    live_board_service._BOARD_CACHE.clear()
    with live_board_service._BOARD_INFLIGHT_LOCK:
        live_board_service._BOARD_INFLIGHT.clear()


def _board(generated_at: str = "2026-12-18T02:00:00") -> dict:
    return {
        "generatedAt": generated_at,
        "windowMinutes": 5,
        "materialSort": "cost",
        "materialLimit": 20,
        "liveCount": 1,
        "crossDayCount": 0,
        "rooms": [{"advertiserId": "1750433182156815", "advertiserName": "测试店铺"}],
        "skipped": [],
        "notes": {"sessionScope": "测试"},
    }


def test_snapshot_roundtrip_and_scope_isolation():
    live_board_snapshot_service.save(None, _board())
    live_board_snapshot_service.save(["1750433182156815"], _board("2026-12-18T03:00:00"))

    all_snap = live_board_snapshot_service.load(None)
    assert all_snap is not None
    assert all_snap["scope"] == "all"
    assert all_snap["snapshotAt"] == "2026-12-18T02:00:00"
    assert all_snap["board"]["rooms"][0]["advertiserId"] == "1750433182156815"

    selected = live_board_snapshot_service.load(["1750433182156815"])
    assert selected is not None
    assert selected["scope"].startswith("selected-")
    assert selected["snapshotAt"] == "2026-12-18T03:00:00"

    # 另一个账户范围没有快照 → None，调用方走 hasSnapshot=false
    assert live_board_snapshot_service.load(["9999999999999999"]) is None

    live_board_snapshot_service.clear()
    assert live_board_snapshot_service.load(None) is None


def test_build_board_timeout_falls_back_to_snapshot(monkeypatch):
    live_board_snapshot_service.save(None, _board())

    def _slow(*args, **kwargs):
        time.sleep(0.5)
        return _board("2026-12-18T09:00:00")

    monkeypatch.setattr(live_board_service, "_build_board_uncached", _slow)
    monkeypatch.setattr(settings, "live_board_build_timeout_seconds", 0.05)

    result = live_board_service.build_board(None, refresh=True)

    assert result["stale"] is True
    assert result["hasSnapshot"] is True
    assert result["snapshotAt"] == "2026-12-18T02:00:00"
    # 数据截至时间必须是快照时间，不能显示成刚刚
    assert result["generatedAt"] == "2026-12-18T02:00:00"
    assert result["staleReason"] == "timeout"
    assert [room["advertiserId"] for room in result["rooms"]] == ["1750433182156815"]
    assert "上一次成功快照" in result["notes"]["stale"]
    # 等后台构建跑完，避免线程残留影响后续测试
    time.sleep(0.6)


def test_stale_board_only_rolls_back_still_live_rooms(monkeypatch):
    """回退快照只回退此刻仍在播的直播间：已下播的卡片不能随快照一起复活。"""
    snapshot = _board()
    snapshot["liveCount"] = 2
    snapshot["rooms"] = [
        {"advertiserId": "A", "advertiserName": "在播店铺", "isLive": True},
        {
            "advertiserId": "B",
            "advertiserName": "已下播店铺",
            "isLive": True,
            "platformDetailStatus": "FINISH",
        },
        {
            "advertiserId": "C",
            "advertiserName": "状态事件已下播",
            "isLive": True,
            "liveEndAt": "2026-12-18T01:00:00",
        },
    ]
    live_board_snapshot_service.save(None, snapshot)

    def _slow(*args, **kwargs):
        time.sleep(0.5)
        return _board("2026-12-18T09:00:00")

    monkeypatch.setattr(live_board_service, "_build_board_uncached", _slow)
    monkeypatch.setattr(settings, "live_board_build_timeout_seconds", 0.05)

    result = live_board_service.build_board(None, refresh=True)

    assert result["stale"] is True
    # 只剩真正在播的那一个，liveCount 同步重算
    assert [room["advertiserId"] for room in result["rooms"]] == ["A"]
    assert result["liveCount"] == 1
    ended = {item["advertiserId"] for item in result["skipped"] if item["reasonKind"] == "ended"}
    assert ended == {"B", "C"}
    assert "2 个已下播" in result["notes"]["staleLiveFilter"]
    time.sleep(0.6)


def test_stale_board_gate_drops_accounts_not_live_in_db():
    """回退闸门与导航「在播账号 N 个」同源：库里已不在播的账户不回退。"""
    snapshot = _board()
    snapshot["liveCount"] = 2
    snapshot["rooms"] = [
        {"advertiserId": "A", "advertiserName": "在播店铺", "isLive": True},
        {"advertiserId": "B", "advertiserName": "库里已下播", "isLive": True},
    ]
    live_board_snapshot_service.save(None, snapshot)

    board = live_board_service._stale_board(
        None, "timeout", "", 0.0, "cost", 20, live_gate={"A": True, "B": False}
    )

    assert [room["advertiserId"] for room in board["rooms"]] == ["A"]
    assert board["liveCount"] == 1
    assert board["skipped"][0]["advertiserId"] == "B"
    assert board["skipped"][0]["reasonKind"] == "ended"


def test_build_board_failure_without_snapshot_marks_has_snapshot_false(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("上游接口 40100")

    monkeypatch.setattr(live_board_service, "_build_board_uncached", _boom)

    result = live_board_service.build_board(None, refresh=True)

    assert result["hasSnapshot"] is False
    assert result["stale"] is True
    assert result["snapshotAt"] is None
    assert result["generatedAt"] is None
    assert result["rooms"] == []
    assert result["notes"]["stale"] == "暂无可用快照，请稍后重试"
    assert "40100" in result["staleDetail"]


def test_unknown_join_materials_route_registered():
    """明细接口必须真的挂在路由表上（前端「查看明细」依赖它）。"""
    from app.api.v1.router import api_router

    def _paths(router) -> set[str]:
        found: set[str] = set()
        for route in getattr(router, "routes", []):
            path = getattr(route, "path", None)
            if path:
                found.add(f"{settings.api_prefix}{path}")
                continue
            # 嵌套 include_router：不同 FastAPI 版本字段不同，两种都兼容
            nested = getattr(route, "original_router", None) or getattr(route, "router", None)
            if nested is not None:
                found |= _paths(nested)
        return found

    assert "/api/v1/dashboard/live-board/new-materials/unknown" in _paths(api_router)
