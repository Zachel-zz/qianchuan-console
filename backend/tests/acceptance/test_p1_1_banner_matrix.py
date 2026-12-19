"""P1-1 四页横幅状态矩阵：就绪 / 未就绪 / contract 失败 / 无权限。

验收要求：四页都要有横幅；非就绪状态必须同时给出「降级文案 + 可读原因」；
无权限时不能把页面显示成「暂无数据」（那是零消耗口径）。
"""
import re
from pathlib import Path

from tests.acceptance.conftest import ADV_NORMAL, assert_testid_contract, p1_contract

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


def test_p1_1_02_readiness_from_m0_status(p1_client, p1_headers):
    """P1-1-02 就绪判定：/m0/status.readiness 五字段齐全 + /health 可用（空库也不伪造）。"""
    health = p1_client.get(p1_contract.HEALTH_ENDPOINT)
    assert health.status_code == 200, (
        f"P1-1-02：{p1_contract.HEALTH_ENDPOINT} 不可用：{health.status_code} {health.text}"
    )
    assert health.json().get(p1_contract.HEALTH_FIELD) == p1_contract.HEALTH_OK_VALUE, (
        f"P1-1-02：health 必须返回 status=ok，实际 {health.json()!r}"
    )

    # 口径状态是账内信息，未登录不得读到
    anonymous = p1_client.get(p1_contract.READINESS_ENDPOINT)
    assert anonymous.status_code in (401, 403), (
        f"P1-1-02：{p1_contract.READINESS_ENDPOINT} 未登录应 401/403，"
        f"实际 {anonymous.status_code}"
    )

    response = p1_client.get(p1_contract.READINESS_ENDPOINT, headers=p1_headers("admin"))
    assert response.status_code == 200, (
        f"P1-1-02：空库下 {p1_contract.READINESS_ENDPOINT} 必须 200（已修复 500），"
        f"实际 {response.status_code}：{response.text}"
    )
    payload = response.json()

    for key in p1_contract.M0_STATUS_KEYS:
        assert key in payload, (
            f"P1-1-02：空库响应缺少顶层键 {key}，前端读不到就会渲染成空白/报错"
        )

    readiness = payload["readiness"]
    for key in p1_contract.READINESS_FIELDS:
        assert key in readiness, (
            f"P1-1-02：readiness 缺少 {key}（空库与有数据分支必须同构），"
            f"实际键 {sorted(readiness)}"
        )

    assert readiness["state"] in p1_contract.READINESS_STATE_VALUES, (
        f"P1-1-02：readiness.state 只能是 {p1_contract.READINESS_STATE_VALUES}，"
        f"实际 {readiness['state']!r}"
    )
    assert str(readiness["label"]).strip(), "P1-1-02：readiness.label 不能为空"
    assert str(readiness["message"]).strip(), (
        "P1-1-02：readiness.message 必须是人话原因，前端横幅直接展示它"
    )

    rate = readiness["bindingRate"]
    assert isinstance(rate, (int, float)) and 0 <= float(rate) <= 1, (
        f"P1-1-02：bindingRate 必须是 0~1 的比例值，实际 {rate!r}"
    )

    thresholds = readiness["thresholds"]
    for key in p1_contract.READINESS_THRESHOLD_KEYS:
        assert key in thresholds, (
            f"P1-1-02：readiness.thresholds 缺少 {key}，前端阈值线会显示 undefined"
        )
    assert {key: float(thresholds[key]) for key in p1_contract.READINESS_THRESHOLD_KEYS} == (
        p1_contract.READINESS_THRESHOLDS
    ), (
        f"P1-1-02：阈值必须与口径一致 {p1_contract.READINESS_THRESHOLDS}，"
        f"实际 {thresholds!r}"
    )

    # 不伪造：分母为 0 时不允许给出非 0 的绑定数/绑定率，且两处 rate 必须同一口径
    binding = payload["binding"]
    for key in p1_contract.M0_BINDING_KEYS:
        assert key in binding, f"P1-1-02：binding 缺少 {key}"
    if binding["denominator"] == 0:
        assert binding["allFour"] == 0 and float(binding["rate"]) == 0.0, (
            f"P1-1-02：空库分母为 0 却给出 allFour={binding['allFour']} / "
            f"rate={binding['rate']}，属于伪造绑定率"
        )
        assert float(readiness["bindingRate"]) == 0.0, (
            f"P1-1-02：空库 readiness.bindingRate 必须是 0，实际 {readiness['bindingRate']}"
        )
    else:
        assert abs(float(binding["rate"]) - float(readiness["bindingRate"])) < 1e-9, (
            "P1-1-02：readiness.bindingRate 与 binding.rate 必须同口径，"
            f"实际 {readiness['bindingRate']} vs {binding['rate']}"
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


def test_p1_1_05_frontend_banner_testid_contract(frontend_sources):
    """P1-1-05 前端契约：口径横幅 12 个 data-testid 全部落地且带约定属性。"""
    keys = (
        "caliber_banner",
        "banner_readiness",
        "banner_binding",
        "banner_partition",
        "banner_cost_scope",
        "banner_contract",
        "banner_details_trigger",
        "banner_details",
        "banner_gap",
        "banner_contract_topic",
        "banner_status_error",
        "banner_health",
    )
    for key in keys:
        assert_testid_contract(frontend_sources, key, "P1-1-05")

    # 就绪横幅的 data-state / data-source 取值域必须落在契约内
    readiness = p1_contract.DATA_TESTID_ATTRIBUTES["banner_readiness"]
    assert "loading" in readiness[p1_contract.DATA_STATE_ATTRIBUTE]
    assert set(readiness["data-source"]) == set(
        p1_contract.BANNER_READINESS_SOURCE_ORDER
    ), "P1-1-05：data-source 取值域必须与降级链一致（m0-status / error）"

    # 服务健康节点的 data-source 是字面量 health，取值域 ok/loading/error
    health = p1_contract.DATA_TESTID_ATTRIBUTES["banner_health"]
    assert health["data-source"] == ("health",), (
        "P1-1-05：qc-banner-health 的 data-source 必须是字面量 health"
    )
    assert set(health[p1_contract.DATA_STATE_ATTRIBUTE]) == {"loading", "ok", "error"}, (
        "P1-1-05：qc-banner-health 的 data-state 只允许 loading/ok/error"
    )


def test_p1_1_06_readiness_banner_degradation_chain(frontend_sources):
    """P1-1-06 降级链两级：m0-status → error；binding-report 中间级已正式作废。"""
    text = assert_testid_contract(frontend_sources, "banner_readiness", "P1-1-06")

    chain = p1_contract.BANNER_READINESS_SOURCE_ORDER
    assert chain == ("m0-status", "error"), (
        f"P1-1-06：降级链应为 m0-status → error 两级（binding-report 中间级已作废），实际 {chain}"
    )

    # data-source 的实际赋值序列就是降级链：先 m0-status，失败才 error
    assignments = re.findall(r"statusSource\.value\s*=\s*'([a-z0-9_-]+)'", text)
    assert assignments == ["m0-status", "error"], (
        "P1-1-06：statusSource 赋值序列必须是 ['m0-status', 'error']"
        f"（先取 m0/status，失败才降级不可用），实际 {assignments}"
    )
    assert re.search(r"statusSource\s*=\s*ref\('m0-status'\)", text), (
        "P1-1-06：statusSource 初始值必须是 m0-status，否则首帧就显示「不可用」"
    )

    # 已作废的中间级不应残留在源码里，避免前端再出现第三档取值
    assert "binding-report-fallback" not in text, (
        "P1-1-06：源码里仍残留已作废的 binding-report-fallback 取值，"
        "会让 data-source 出现契约外的第三档"
    )
    # 最后一级是「不可用」，不能把取不到显示成 ready
    assert p1_contract.BANNER_READINESS_UNAVAILABLE_STATE == "error", (
        "P1-1-06：最终降级态必须是 error（口径状态不可用），而不是 ready"
    )

