"""P1-5 四态开关：开启 / 关闭 / 未知 / 无权限。

重点：`auto_boost_real_execute`（自动追投真实执行）取不到时必须显示「未知」，
绝不能回落成「关闭」——否则投手会以为「没开真实执行」，实际是页面没拿到配置。
"""
from pathlib import Path

import pytest

from app.core.config import settings
from app.services import auto_boost_service
from tests.acceptance.conftest import ADV_NORMAL, p1_contract

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_p1_5_01_four_state_vocabulary_fixed():
    """P1-5-01 四态取值与中文文案固定，前端直接映射，不允许自造第五态。"""
    values = p1_contract.FOUR_STATE_VALUES

    assert set(values) == {"on", "off", "unknown", "denied"}, (
        f"P1-5-01：开关必须恰好四态，实际 {sorted(values)}"
    )
    assert values["unknown"] == "未知" and values["off"] == "关闭", (
        "P1-5-01：「未知」与「关闭」必须是两个不同文案，禁止合并"
    )
    assert p1_contract.REAL_EXECUTE_SWITCH_KEYS == (
        "auto_boost_real_execute",
        "boost_real_execute",
    ), "P1-5-01：真实执行必须同时看自动追投与批量调控两个开关"


def test_p1_5_02_meta_system_exposes_auto_boost_real_execute(p1_client):
    """P1-5-02 meta/system 必须返回 autoBoostRealExecute，否则前端只能当「关闭」。"""
    response = p1_client.get("/api/v1/meta/system")
    assert response.status_code == 200, f"P1-5-02：meta/system 不可用：{response.text}"

    payload = response.json()

    for key, label in p1_contract.REAL_EXECUTE_META_FIELDS.items():
        assert key in payload, (
            f"P1-5-02：meta/system 缺少 {key}（{label}）。缺这个字段时前端无法区分"
            "「明确关闭」与「取不到」，会把 auto_boost_real_execute 显示成「关闭」而不是「未知」"
        )
        assert isinstance(payload[key], bool), (
            f"P1-5-02：{key} 必须是布尔值，实际 {type(payload[key]).__name__}={payload[key]!r}"
        )

    assert payload["autoBoostRealExecute"] == bool(settings.auto_boost_real_execute), (
        "P1-5-02：autoBoostRealExecute 必须反映后端真实配置，不能写死"
    )
    assert payload["boostRealExecute"] == bool(settings.boost_real_execute), (
        "P1-5-02：boostRealExecute 必须反映后端真实配置"
    )


@pytest.mark.parametrize(
    "auto_boost,boost,expected",
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (True, True, True),
    ],
)
def test_p1_5_03_real_execute_requires_both_switches(monkeypatch, auto_boost, boost, expected):
    """P1-5-03 两个开关同时为真才算「开启」，任一关闭都不能显示成已开启。"""
    monkeypatch.setattr(settings, "auto_boost_real_execute", auto_boost)
    monkeypatch.setattr(settings, "boost_real_execute", boost)

    assert auto_boost_service._real_execute() is expected, (
        f"P1-5-03：auto_boost_real_execute={auto_boost} / boost_real_execute={boost} 时，"
        f"真实执行应为 {expected}，否则会出现「显示开启但其实不执行」或反之"
    )


def test_p1_5_04_read_settings_without_permission_rejected(p1_client, p1_headers):
    """P1-5-04 无权限读开关配置：403 + 可读原因（前端据此展示「无权限」而不是「关闭」）。"""
    response = p1_client.get(
        "/api/v1/batch/auto-boost/settings",
        params={"advertiserId": ADV_NORMAL},
        headers=p1_headers("editor"),
    )

    assert response.status_code == 403, (
        f"P1-5-04：剪辑角色没有 batch:preview，期望 403，实际 {response.status_code}"
    )
    detail = response.json().get("detail", "")
    assert "权限" in detail, (
        f"P1-5-04：无权限原因必须可读（前端要显示「无权限」四态），实际 {detail!r}"
    )


def test_p1_5_05_frontend_four_state_testid_contract():
    """P1-5-05 前端四态标签 data-testid 落地（约定了才能写 UI 断言）。"""
    page = REPO_ROOT / p1_contract.P1_PAGES["live-room"]
    text = page.read_text(encoding="utf-8")

    if "data-testid" not in text:
        pytest.skip(
            "P1-5-05：直播大屏尚未落地 data-testid 契约，"
            "待前端合入后自动生效（约定见 tests/fixtures/p1_contract.py:DATA_TESTID）"
        )

    assert p1_contract.DATA_TESTID["four_state"] in text, (
        f"P1-5-05：缺少真实执行四态开关 data-testid="
        f"\"{p1_contract.DATA_TESTID['four_state']}\""
    )
    assert p1_contract.DATA_TESTID["four_state_label"] in text, (
        f"P1-5-05：缺少四态文案节点 data-testid="
        f"\"{p1_contract.DATA_TESTID['four_state_label']}\""
    )
