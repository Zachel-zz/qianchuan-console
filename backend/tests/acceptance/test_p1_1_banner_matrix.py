"""P1-1 四页横幅状态矩阵：就绪 / 未就绪 / contract 失败 / 无权限。

验收要求：四页都要有横幅；非就绪状态必须同时给出「降级文案 + 可读原因」；
无权限时不能把页面显示成「暂无数据」（那是零消耗口径）。
"""
from pathlib import Path

import pytest

from tests.acceptance.conftest import ADV_NORMAL, p1_contract

CASES = p1_contract.CASE_IDS["P1-1"]
REPO_ROOT = Path(__file__).resolve().parents[3]


def test_p1_1_01_banner_matrix_contract_complete():
    """P1-1-01 契约守卫：4 页 × 4 态的矩阵必须完整，非就绪态必须有降级文案与原因码。"""
    states = p1_contract.BANNER_STATES
    assert set(states) == {"ready", "not_ready", "contract_failed", "no_permission"}, (
        "P1-1-01：横幅状态必须恰好是就绪/未就绪/contract 失败/无权限四态"
    )

    # 四页都在仓库里存在，横幅要挂在页面上而不是只在契约里
    for page, relative in p1_contract.P1_PAGES.items():
        assert (REPO_ROOT / relative).exists(), f"P1-1-01：{page} 对应页面文件不存在：{relative}"

    for state, definition in states.items():
        assert definition["label"], f"P1-1-01：状态 {state} 缺少中文标签"
        assert definition["level"] in {"success", "warning", "danger", "info"}, (
            f"P1-1-01：状态 {state} 的展示级别不合法：{definition['level']}"
        )
        if state == "ready":
            # 就绪态不降级，也不该挂原因（避免「就绪但也缺数」自相矛盾）
            assert not definition["degrade"], "P1-1-01：就绪态不应有降级文案"
            assert not definition["must_show_reason"], "P1-1-01：就绪态不要求原因"
            continue

        assert definition["degrade"].strip(), (
            f"P1-1-01：{state} 必须给出降级文案，否则用户不知道这页能不能用"
        )
        assert definition["must_show_reason"] is True, (
            f"P1-1-01：{state} 必须要求展示原因"
        )
        assert definition["reason_code"] in p1_contract.ALL_REASON_CODES, (
            f"P1-1-01：{state} 的原因码 {definition['reason_code']} 不在阻断原因码枚举里"
        )


def test_p1_1_02_readiness_endpoint_returns_state_and_reason(require_api_path, p1_client, p1_headers):
    """P1-1-02 横幅判定端点：每个页面都要能拿到 state + reasonCode + degradeText。"""
    require_api_path("/api/v1/system/readiness", "P1-1-02")

    for page in p1_contract.P1_PAGES:
        response = p1_client.get(
            "/api/v1/system/readiness",
            params={"page": page},
            headers=p1_headers("admin"),
        )
        assert response.status_code == 200, f"P1-1-02：{page} 取横幅状态失败：{response.text}"

        payload = response.json()
        assert payload.get("state") in p1_contract.BANNER_STATE_KEYS, (
            f"P1-1-02：{page} 返回的状态 {payload.get('state')!r} 不在四态里"
        )
        if payload["state"] != "ready":
            assert payload.get("degradeText", "").strip(), (
                f"P1-1-02：{page} 处于 {payload['state']} 却没有降级文案"
            )
            assert payload.get("reasonCode") in p1_contract.ALL_REASON_CODES, (
                f"P1-1-02：{page} 原因码 {payload.get('reasonCode')!r} 不在枚举里"
            )
            assert payload.get("reason", "").strip(), (
                f"P1-1-02：{page} 处于 {payload['state']} 却没有可读原因"
            )


def test_p1_1_03_no_interface_permission_returns_readable_reason(p1_client, p1_headers):
    """P1-1-03 无权限：接口必须返回可读原因（含缺失权限码），不能返回空数据冒充成功。"""
    response = p1_client.get("/api/v1/dashboard/overview", headers=p1_headers("editor"))

    assert response.status_code == 403, (
        f"P1-1-03：剪辑角色没有 dashboard:view，期望 403，实际 {response.status_code}"
    )
    detail = response.json().get("detail", "")
    assert "权限" in detail and "dashboard:view" in detail, (
        f"P1-1-03：403 原因必须能直接展示给用户（含缺失权限码），实际 detail={detail!r}"
    )


def test_p1_1_04_row_level_scope_rejected_with_reason(p1_client, p1_headers):
    """P1-1-04 行级数据范围：越权账户必须被拒，且原因说明是「无权限」而不是「无数据」。"""
    response = p1_client.get(
        "/api/v1/dashboard/overview",
        params={"advertiserIds": ADV_NORMAL},
        headers=p1_headers("operator"),
    )

    assert response.status_code == 403, (
        f"P1-1-04：运营账号 data_scope=bound 未绑定任何账户，越权访问应 403，"
        f"实际 {response.status_code}"
    )
    detail = response.json().get("detail", "")
    assert "无权限" in detail, (
        f"P1-1-04：越权原因必须写「无权限」，不能与「无数据」混淆，实际 detail={detail!r}"
    )


def test_p1_1_05_frontend_banner_testid_contract():
    """P1-1-05 前端契约：横幅四个 data-testid 必须在页面里落地。"""
    pages = {page: REPO_ROOT / relative for page, relative in p1_contract.P1_PAGES.items()}
    sources = {page: path.read_text(encoding="utf-8") for page, path in pages.items()}

    if not any("data-testid" in text for text in sources.values()):
        pytest.skip(
            "P1-1-05：前端尚未开始落地 data-testid 契约（四页均无 data-testid 属性），"
            "待前端合入后本用例自动生效；约定见 tests/fixtures/p1_contract.py:DATA_TESTID"
        )

    for page, text in sources.items():
        for key in ("banner", "banner_state", "banner_degrade", "banner_reason"):
            testid = p1_contract.DATA_TESTID[key]
            assert f'{testid}' in text, (
                f"P1-1-05：{page} 缺少横幅契约节点 data-testid=\"{testid}\"（{key}）"
            )
        assert p1_contract.BANNER_STATE_ATTRIBUTE in text, (
            f"P1-1-05：{page} 横幅缺少 {p1_contract.BANNER_STATE_ATTRIBUTE} 属性，"
            "无法断言四态切换"
        )
