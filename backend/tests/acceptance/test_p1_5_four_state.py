"""P1-5 四态开关：开启 / 关闭 / 未知 / 无权限。

重点：`auto_boost_real_execute`（自动追投真实执行）取不到时必须显示「未知」，
绝不能回落成「关闭」——否则投手会以为「没开真实执行」，实际是页面没拿到配置。
"""
import pytest

from app.core.config import settings
from app.services import auto_boost_service
from tests.acceptance.conftest import (
    ADV_NORMAL,
    assert_testid_contract,
    p1_contract,
)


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

    notice = payload.get(p1_contract.REAL_EXECUTE_NOTICE_FIELD)
    assert isinstance(notice, str) and notice.strip(), (
        f"P1-5-02：meta/system 缺少 {p1_contract.REAL_EXECUTE_NOTICE_FIELD} 文案，"
        "四态标签没有可展示的说明，用户无法理解「未开启」的含义"
    )
    # 文案必须与开关现状一致：未全开时不能写「已开启」
    both_on = bool(settings.auto_boost_real_execute) and bool(settings.boost_real_execute)
    assert ("已开启" in notice) is both_on, (
        f"P1-5-02：autoBoostNotice 文案与开关状态不一致（两开关全开={both_on}），"
        f"实际 {notice!r}"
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


def test_p1_5_05_four_state_container_testid(frontend_sources):
    """P1-5-05 四态开关区容器 qc-switch-states 落地（容器在才谈得上四态）。"""
    assert_testid_contract(frontend_sources, "switch_states", "P1-5-05")


def test_p1_5_06_four_state_switches_testid_and_domains(frontend_sources):
    """P1-5-06 四态开关：四个 qc-state-* 节点 + data-field 固定 + 必须允许「未知」。"""
    expected_fields = {
        "state_data_source": "DATA_SOURCE",
        "state_executor": "EXECUTOR",
        "state_boost_real_execute": "BOOST_REAL_EXECUTE",
        "state_auto_boost_real_execute": "AUTO_BOOST_REAL_EXECUTE",
    }
    render_file = p1_contract.SWITCH_RENDER_FILE

    for key, field in expected_fields.items():
        text = assert_testid_contract(frontend_sources, key, "P1-5-06", render_file=render_file)
        assert field in text, (
            f"P1-5-06：{p1_contract.DATA_TESTID[key]} 必须带 data-field=\"{field}\"，"
            "否则无法定位是哪个开关取不到值"
        )

    # 关键：auto_boost_real_execute 取不到时必须能表达「未知」，不能被压缩成 disabled
    auto_text = assert_testid_contract(
        frontend_sources,
        "state_auto_boost_real_execute",
        "P1-5-06",
        render_file=render_file,
    )
    domain = p1_contract.DATA_TESTID_ATTRIBUTES["state_auto_boost_real_execute"][
        p1_contract.DATA_STATE_ATTRIBUTE
    ]
    assert "unknown" in domain and "disabled" in domain, (
        "P1-5-06：四态取值域必须同时包含 unknown 与 disabled（两个不同状态）"
    )
    for value in ("enabled", "disabled", "unknown"):
        assert value in auto_text, (
            f"P1-5-06：自动追投真实执行开关没有实现取值 {value!r}，"
            "缺数时会被误显示成「关闭」"
        )

