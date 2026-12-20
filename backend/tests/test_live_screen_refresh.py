"""直播间画面刷新链路：平台 40000 时缩字段重试并降级为「—/无数据」。

背景（2026-12-19 用户现场）：直播间盯盘页点「刷新」后，卡片底部一直显示
`直播间画面：code=40000 下游依赖服务相关错误`，画面行缺失、页面看起来没更新。
请求链路：/dashboard/live-board → live_board_service._build_room →
material_board_service.get_session_payload → get_material_rank → _fetch_day_rows →
_fetch_source_rows（data_topic=OVERALL_ROI_LIVE_MATERIAL_LIVE）。

覆盖：
- 画面主题整段字段 40000 时，自动缩到核心字段重试一次并成功；
- 画面主题彻底失败时，rank.error 不再出现画面错误，改为 screenAvailable=false；
- 视频素材失败仍按原样报错（不能因为修画面把真实错误一起吞掉）；
- 卡片把 rank 的画面状态映射成 screenStatus，前端据此展示「—/无数据」。
"""
import json

import pytest

from app.services import live_board_service, live_status_service, material_board_service


@pytest.fixture(autouse=True)
def _reset_screen_cooldown():
    """画面失败会进 300 秒冷却（模块级），逐个用例前清掉，避免用例间互相影响。"""
    material_board_service.clear_screen_cooldown()
    # 日报行缓存同样跨用例共享，清掉才能确保每个用例真的走到 _get
    material_board_service._DAY_CACHE.clear()
    material_board_service._DATA_CACHE.clear()
    yield
    material_board_service.clear_screen_cooldown()
    material_board_service._DAY_CACHE.clear()
    material_board_service._DATA_CACHE.clear()


def _row(hour: str, metrics: dict, material_id: str | None = None, name: str = "") -> dict:
    dims = {"range_stat_time_hour": {"ValueStr": hour}}
    if material_id is not None:
        dims["material_id"] = material_id
        dims["roi2_material_video_name"] = name
        dims["material_create_time_v2"] = "2026-12-19 12:00:00"
    return {"dimensions": dims, "metrics": metrics}


def _video_row() -> dict:
    return _row(
        "20:00 ~ 21:00",
        {
            "stat_cost_for_overall_roi2": 88.8,
            "total_prepay_and_pay_settle_overall_roi2_1h": 2.1,
            "total_order_settle_amount_for_roi2_1h": 186.5,
            "total_order_settle_count_for_roi2_1h": 2,
            "total_pay_order_count_for_roi2": 3,
            "total_pay_order_gmv_include_coupon_for_roi2": 210.0,
            "total_refund_order_gmv_for_roi2_1h_all": 0.0,
            "total_refund_order_count_for_roi2_1h": 0,
        },
        material_id="7700000000000000001",
        name="测试视频素材",
    )


def _screen_row() -> dict:
    return _row(
        "20:00 ~ 21:00",
        {
            "stat_cost_for_overall_roi2": 12.5,
            "total_prepay_and_pay_settle_overall_roi2_1h": 1.8,
            "total_order_settle_amount_for_roi2_1h": 22.5,
            "total_order_settle_count_for_roi2_1h": 1,
            "total_pay_order_count_for_roi2_fork": 1,
            "total_pay_order_gmv_include_coupon_for_roi2_fork": 25.0,
            "total_refund_order_gmv_for_roi2_1h_all": 0.0,
            "total_refund_order_count_for_roi2_1h": 0,
            "live_show_count_exclude_video_for_roi2": 1000,
            "live_watch_count_exclude_video_for_roi2": 50,
        },
    )


def _source(key: str) -> dict:
    return next(item for item in material_board_service.DAY_ROW_SOURCES if item["key"] == key)


@pytest.fixture(autouse=True)
def _clean_caches():
    material_board_service._DATA_CACHE.clear()
    material_board_service._DAY_CACHE.clear()
    yield
    material_board_service._DATA_CACHE.clear()
    material_board_service._DAY_CACHE.clear()


def test_screen_topic_retries_with_core_metrics_on_40000(monkeypatch):
    """整段 10 个字段被平台 40000 拒绝时，缩到 6 个核心字段重试一次即可恢复。"""
    sent_metrics: list[list[str]] = []

    def fake_get(path, params, token, retries=2, max_wait=None, ttl=None):
        metrics = json.loads(params["metrics"])
        sent_metrics.append(metrics)
        if "live_show_count_exclude_video_for_roi2" in metrics:
            return None, "code=40000 下游依赖服务相关错误"
        return (
            {"data": {"rows": [_screen_row()], "page_info": {"total_page": 1}}},
            "",
        )

    monkeypatch.setattr(material_board_service, "_get", fake_get)
    rows, error = material_board_service._fetch_source_rows(
        "1721805372122123",
        "token",
        _source("live_screen"),
        "2026-12-19 18:00:00",
        "2026-12-19 23:30:00",
        True,
        material_board_service.MAX_SESSION_PAGES,
    )

    assert error == ""
    assert len(sent_metrics) == 2
    assert "live_show_count_exclude_video_for_roi2" in sent_metrics[0]
    assert "live_show_count_exclude_video_for_roi2" not in sent_metrics[1]
    # 核心字段仍保留盯盘表展示列
    assert "stat_cost_for_overall_roi2" in sent_metrics[1]
    assert "total_order_settle_amount_for_roi2_1h" in sent_metrics[1]
    assert rows and rows[0]["metrics"]["stat_cost_for_overall_roi2"] == 12.5


def test_screen_failure_is_not_reported_as_card_error(monkeypatch):
    """画面主题彻底失败：视频素材照常返回，画面降级为 screenAvailable=false。"""
    monkeypatch.setattr(material_board_service, "_access_token", lambda db: "token")
    monkeypatch.setattr(
        live_status_service,
        "resolve_session",
        lambda db, advertiser_id: {
            "isLive": True,
            "startBasis": "status_change",
            "startAt": "2026-12-19T12:00:00",
            "startPrecisionSeconds": 60,
            "crossDay": False,
            "gapDetected": False,
            "endAt": None,
            "note": "",
            "startCalibration": {},
        },
    )

    def fake_get(path, params, token, retries=2, max_wait=None, ttl=None):
        if params["data_topic"] == material_board_service.SCREEN_TOPIC:
            return None, "code=40000 下游依赖服务相关错误"
        return (
            {"data": {"rows": [_video_row()], "page_info": {"total_page": 1}}},
            "",
        )

    monkeypatch.setattr(material_board_service, "_get", fake_get)
    payload = material_board_service.get_material_rank(
        None,
        "1721805372122123",
        sort="cost",
        limit=20,
        scope="session",
        source_keys={"live_video", "live_screen"},
    )

    # 整卡 error 里不能再出现画面错误，否则页面会继续显示红字 40000
    assert "直播间画面" not in payload["error"]
    assert "40000" not in payload["error"]
    # 画面状态单独返回，前端展示「—/无数据」
    assert payload["screenAvailable"] is False
    assert "code=40000" in payload["screenError"]
    assert payload["screenRowCount"] == 0
    # 视频素材与账户口径不受影响
    assert payload["totalMaterials"] == 1
    assert payload["rows"][0]["materialId"] == "7700000000000000001"


def test_video_failure_still_surfaces(monkeypatch):
    """只降级画面：视频素材失败仍然要作为整卡错误暴露，不能被一起吞掉。"""
    monkeypatch.setattr(material_board_service, "_access_token", lambda db: "token")
    monkeypatch.setattr(
        live_status_service,
        "resolve_session",
        lambda db, advertiser_id: {
            "isLive": True,
            "startBasis": "status_change",
            "startAt": "2026-12-19T12:00:00",
            "startPrecisionSeconds": 60,
            "crossDay": False,
            "gapDetected": False,
            "endAt": None,
            "note": "",
            "startCalibration": {},
        },
    )

    def fake_get(path, params, token, retries=2, max_wait=None, ttl=None):
        if params["data_topic"] == material_board_service.SCREEN_TOPIC:
            return (
                {"data": {"rows": [_screen_row()], "page_info": {"total_page": 1}}},
                "",
            )
        return None, "code=40000 下游依赖服务相关错误"

    monkeypatch.setattr(material_board_service, "_get", fake_get)
    payload = material_board_service.get_material_rank(
        None,
        "1721805372122123",
        sort="cost",
        limit=20,
        scope="session",
        source_keys={"live_video", "live_screen"},
    )

    assert "直播视频素材" in payload["error"]
    assert "code=40000" in payload["error"]
    assert payload["screenAvailable"] is True
    assert payload["screenRowCount"] == 1


def test_screen_status_mapping_prefers_explicit_unavailable():
    assert live_board_service._screen_status(
        {"screenAvailable": False, "screenError": "code=40000 下游依赖服务相关错误", "screenRowCount": 0}
    ) == {
        "available": False,
        "error": "code=40000 下游依赖服务相关错误",
        "rowCount": 0,
        # 没有冷却信息时 degraded 必须是 False，避免把普通失败说成降级
        "degraded": False,
        "cooldownUntil": "",
        "nextRetryAt": "",
    }
    # 旧缓存/未带字段时默认可用，行为与改动前一致
    assert live_board_service._screen_status({})["available"] is True
    assert live_board_service._screen_status({})["rowCount"] == 0


def test_screen_cooldown_skips_source_and_exposes_state(monkeypatch):
    """40000 后进入冷却：本轮不再请求画面来源，并返回冷却到期时间。"""
    monkeypatch.setattr(material_board_service, "_access_token", lambda db: "token")
    monkeypatch.setattr(
        live_status_service,
        "resolve_session",
        lambda db, advertiser_id: {
            "isLive": True,
            "startBasis": "status_change",
            "startAt": "2026-12-19T12:00:00",
            "startPrecisionSeconds": 60,
            "crossDay": False,
            "gapDetected": False,
            "endAt": None,
            "note": "",
            "startCalibration": {},
        },
    )
    calls = {"screen": 0}

    def fake_get(path, params, token, retries=2, max_wait=None, ttl=None):
        if params["data_topic"] == material_board_service.SCREEN_TOPIC:
            calls["screen"] += 1
            return None, "code=40000 下游依赖服务相关错误 request_id=abc123"
        return (
            {"data": {"rows": [_video_row()], "page_info": {"total_page": 1}}},
            "",
        )

    monkeypatch.setattr(material_board_service, "_get", fake_get)
    first = material_board_service.get_material_rank(
        None,
        "1721805372122123",
        sort="cost",
        limit=20,
        scope="session",
        source_keys={"live_video", "live_screen"},
    )
    # 首个请求失败 + 核心 6 字段重试（原有重试逻辑保留，不额外放大）
    assert calls["screen"] == 2
    assert first["screenAvailable"] is False
    assert first["screenCooldownUntil"]
    state = material_board_service.screen_cooldown_state("1721805372122123")
    assert state["active"] is True
    assert "40000" in state["lastError"]

    # 冷却期内再刷新：直接跳过画面来源，不再打上游（避免 30 秒一轮反复撞 40000）
    material_board_service._DAY_CACHE.clear()
    material_board_service._DATA_CACHE.clear()
    calls["screen"] = 0
    second = material_board_service.get_material_rank(
        None,
        "1721805372122123",
        sort="cost",
        limit=20,
        scope="session",
        source_keys={"live_video", "live_screen"},
    )
    assert calls["screen"] == 0
    assert second["screenAvailable"] is False
    assert "冷却中" in second["screenError"]
    assert second["screenCooldownUntil"]


def test_screen_cooldown_cleared_when_expired(monkeypatch):
    material_board_service._SCREEN_COOLDOWN["x"] = {
        "until": 0,
        "error": "code=40000",
        "at": 0,
    }
    state = material_board_service.screen_cooldown_state("x")
    assert state["active"] is False
    assert "x" not in material_board_service._SCREEN_COOLDOWN
