"""P1-2 缺数一致性：无快照 / 超时 / 权限不足 / 零消耗。

验收要求：
1. 四种场景都不许用 0 冒充（拿不到就是 None / 明确状态）；
2. 悬浮（或折叠原因）必须能看到原因；
3. 「无权限」与「无数据」不能混成同一个状态。
"""
import time
from datetime import datetime, timedelta

from app.core.config import settings
from app.services import live_board_service, live_board_snapshot_service
from app.services.read_contract import EMPTY, STALE, read_meta
from tests.acceptance.conftest import (
    ADV_NORMAL,
    ADV_PENDING,
    ADV_ZERO_COST,
    assert_missing_has_reason,
    assert_testid_contract,
    p1_contract,
)


def test_p1_2_01_no_snapshot_never_claims_fresh():
    """P1-2-01 无快照：asOf 为空、状态不能是 fresh、也不编造过期秒数。"""
    meta = read_meta(None, has_data=False)

    assert meta["asOf"] is None, "P1-2-01：没有快照时 asOf 必须为 None，不能编造最后更新时间"
    assert meta["dataStatus"] == EMPTY, (
        f"P1-2-01：无快照且无数据应为 empty，实际 {meta['dataStatus']!r}"
    )
    assert meta["staleSeconds"] is None, (
        f"P1-2-01：无 asOf 时不得给出 staleSeconds，实际 {meta['staleSeconds']!r}"
    )


def test_p1_2_02_timeout_marks_stale_with_seconds():
    """P1-2-02 超时（快照过期）：状态 stale 且带真实过期秒数。"""
    as_of = datetime.utcnow() - timedelta(hours=2)
    meta = read_meta(as_of, has_data=True, now=datetime.utcnow())

    assert meta["dataStatus"] == STALE, (
        f"P1-2-02：超过新鲜窗口（{settings.qc_read_fresh_seconds}s）必须标 stale，"
        f"实际 {meta['dataStatus']!r}"
    )
    assert meta["staleSeconds"] >= 3600, (
        f"P1-2-02：过期秒数应反映真实时差，实际 {meta['staleSeconds']}"
    )
    assert meta["asOf"] == as_of.isoformat(timespec="seconds"), (
        "P1-2-02：asOf 必须原样返回快照时间，供前端展示数据截止时刻"
    )


def test_p1_2_03_permission_denied_state_has_reason(p1_client, p1_headers):
    """P1-2-03 权限不足：dataState=no_permission，且 reason 说明是权限而不是没投放。"""
    response = p1_client.get("/api/v1/dashboard/overview", headers=p1_headers("admin"))
    assert response.status_code == 200, f"P1-2-03：概览接口失败：{response.text}"

    payload = response.json()
    accounts = {item["advertiserId"]: item for item in payload["accounts"]}
    pending = accounts[ADV_PENDING]

    assert pending["dataState"] == "no_permission", (
        f"P1-2-03：授权 pending 的账户必须判 no_permission，实际 {pending['dataState']!r}"
    )
    assert pending["reason"].strip(), "P1-2-03：无权限必须给出可读原因（悬浮可见）"
    assert "40002" in pending["reason"] or "权限" in pending["reason"], (
        f"P1-2-03：原因需说明权限问题（含错误码或「权限」），实际 {pending['reason']!r}"
    )
    assert pending["cost"] == 0 and pending["dataState"] != "has_data", (
        "P1-2-03：无权限时消耗虽然为 0，但状态不能是 has_data，否则就是用 0 冒充"
    )
    assert payload["summary"]["noPermissionCount"] == 1, (
        f"P1-2-03：汇总口径必须单独计数无权限账户，实际 {payload['summary']['noPermissionCount']}"
    )


def test_p1_2_04_zero_cost_not_masqueraded_as_has_data(p1_client, p1_headers):
    """P1-2-04 零消耗：接口成功但消耗为 0 要单列 zero_cost 告警，不能当成正常有数。"""
    response = p1_client.get("/api/v1/dashboard/overview", headers=p1_headers("admin"))
    assert response.status_code == 200, f"P1-2-04：概览接口失败：{response.text}"

    payload = response.json()
    accounts = {item["advertiserId"]: item for item in payload["accounts"]}
    zero = accounts[ADV_ZERO_COST]

    assert zero["dataState"] != "has_data", (
        "P1-2-04：last_sync_status=zero_cost 的账户不能判 has_data（0 不是有效数据）"
    )
    assert zero["lastSyncStatus"] == "zero_cost", (
        f"P1-2-04：同步状态必须透传 zero_cost，实际 {zero['lastSyncStatus']!r}"
    )

    alerts_response = p1_client.get("/api/v1/dashboard/alerts", headers=p1_headers("admin"))
    assert alerts_response.status_code == 200, (
        f"P1-2-04：告警接口失败：{alerts_response.text}"
    )
    alert_items = alerts_response.json()["items"]
    zero_alerts = [item for item in alert_items if item["type"] == "zero_cost"]

    assert zero_alerts, (
        f"P1-2-04：零消耗账户必须出现在 zero_cost 告警里，实际告警类型="
        f"{[item['type'] for item in alert_items]}"
    )
    assert zero_alerts[0]["detail"].strip(), (
        "P1-2-04：zero_cost 告警必须带原因（口径/主题不匹配提示），否则用户无从排查"
    )


def test_p1_2_05_live_board_missing_always_has_reason(p1_db, p1_session_factory, monkeypatch):
    """P1-2-05 大屏缺数：每个 missing 键都要有原因，对应指标必须 None 不能是 0。"""
    from app.models.advertising import Advertiser

    # 大屏并发取数的三个线程各开独立会话，这里指向临时库，禁止碰真实库
    monkeypatch.setattr(live_board_service, "SessionLocal", p1_session_factory)

    account = Advertiser(
        advertiser_id=ADV_NORMAL,
        name="P1无快照账户",
        auth_status="authorized",
        delivery_plan_budget=1000,
        delivery_plan_roi_goal=2.0,
    )
    p1_db.add(account)
    p1_db.commit()

    room = live_board_service._build_room(
        p1_db, account, material_sort="cost", material_limit=20
    )

    missing = room.get("missing") or {}
    assert missing, "P1-2-05：没有任何快照的账户，大屏必须返回 missing 原因而不是空对象"
    assert_missing_has_reason(missing, "P1-2-05")

    # 缺数字段对应的指标必须是 None；出现 0 就说明在用 0 冒充
    pairs = {
        "sessionCost": "sessionCost",
        "sessionGmv": "sessionGmv",
        "sessionRefundRate": "sessionRefundRate",
        "last5mCost": "last5mCost",
        "last1hSettleAmount": "last1hSettleAmount",
        "controlTaskCount": "controlTaskCount",
    }
    for missing_key, field in pairs.items():
        if missing_key in missing:
            assert room.get(field) is None, (
                f"P1-2-05：{field} 已在 missing 里标注不可用，值必须是 None，"
                f"实际 {room.get(field)!r}（疑似 0 冒充）"
            )


def test_p1_2_06_board_timeout_falls_back_to_snapshot_not_zero(monkeypatch, tmp_path):
    """P1-2-06 超时回退：展示上一次成功快照并标注原因，不能返回全 0 房间。"""
    monkeypatch.setattr(live_board_snapshot_service, "SNAPSHOT_DIR", tmp_path)
    live_board_service._BOARD_CACHE.clear()
    with live_board_service._BOARD_INFLIGHT_LOCK:
        live_board_service._BOARD_INFLIGHT.clear()

    snapshot = {
        "generatedAt": "2026-12-18T02:00:00",
        "windowMinutes": 5,
        "materialSort": "cost",
        "materialLimit": 20,
        "liveCount": 1,
        "crossDayCount": 0,
        "rooms": [{"advertiserId": ADV_NORMAL, "advertiserName": "P1快照账户"}],
        "skipped": [],
        "notes": {"sessionScope": "测试快照"},
    }
    live_board_snapshot_service.save(None, snapshot)

    def _slow(*args, **kwargs):
        time.sleep(0.5)
        return {**snapshot, "generatedAt": "2026-12-18T09:00:00", "rooms": []}

    monkeypatch.setattr(live_board_service, "_build_board_uncached", _slow)
    monkeypatch.setattr(settings, "live_board_build_timeout_seconds", 0.05)

    try:
        result = live_board_service.build_board(None, refresh=True)

        assert result["stale"] is True, "P1-2-06：超时后必须标 stale，不能装作实时"
        assert result["snapshotAt"] == "2026-12-18T02:00:00", (
            "P1-2-06：必须回退到上一次成功快照的时刻"
        )
        assert result["rooms"], "P1-2-06：超时不能返回空房间列表，否则前端会显示全 0"
        assert result["notes"].get("stale", "").strip(), (
            "P1-2-06：回退时必须给出可读原因（悬浮可见）"
        )
        assert result["staleReason"] == "timeout", (
            f"P1-2-06：原因码应为 timeout，实际 {result['staleReason']!r}"
        )
    finally:
        time.sleep(0.6)
        live_board_service._BOARD_CACHE.clear()
        with live_board_service._BOARD_INFLIGHT_LOCK:
            live_board_service._BOARD_INFLIGHT.clear()


def test_p1_2_07_unavailable_component_testid(frontend_sources):
    """P1-2-07 缺数组件：qc-unavailable 必须带 state/kind/format/reason 四属性。"""
    text = assert_testid_contract(frontend_sources, "unavailable", "P1-2-07")
    assert_testid_contract(frontend_sources, "unavailable_text", "P1-2-07")

    # 缺数必须能给出原因（悬浮/点击可见），不能只有一个「—」
    assert "data-reason" in text, (
        "P1-2-07：qc-unavailable 缺少 data-reason，悬浮时没有原因可展示"
    )
    assert "unavailable" in text and "available" in text, (
        "P1-2-07：缺数组件的 data-state 应区分 available / unavailable 两种取值"
    )


def test_p1_2_08_inline_pending_testid(frontend_sources):
    """P1-2-08 行内待核：qc-caliber-pending 的 scope/state 取值域固定。"""
    text = assert_testid_contract(frontend_sources, "caliber_pending", "P1-2-08")

    scope_values = p1_contract.DATA_TESTID_ATTRIBUTES["caliber_pending"]["data-scope"]
    assert set(scope_values) == {"material", "product"}, (
        f"P1-2-08：行内待核只允许 material / product 两个作用域，实际 {scope_values}"
    )
    for value in scope_values:
        assert value in text, (
            f"P1-2-08：qc-caliber-pending 没有出现作用域取值 {value!r}，行内待核标记不完整"
        )
    assert p1_contract.DATA_TESTID_ATTRIBUTES["caliber_pending"][
        p1_contract.DATA_STATE_ATTRIBUTE
    ] == ("pending",), "P1-2-08：行内待核状态只有 pending 一种，不能混入 available"
