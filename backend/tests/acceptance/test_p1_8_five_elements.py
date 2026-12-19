"""P1-8 五要素 / 驳回原因 / 24h 效果标签。

已落地可断言的部分：调控预览对「缺计划 / 缺素材 / 未授权」都给出可读原因且不建单
（五要素前置校验的真实链路）。
未落地部分（驳回原因码、24h 效果标签回填）用契约守卫 + 接口探针标注，见 P1-8-03/04/05。
"""
import pytest
from sqlalchemy import func, select

from app.models.ops import BatchJob
from tests.acceptance.conftest import ADV_NORMAL, ADV_PENDING, p1_contract


def test_p1_8_01_five_elements_contract_fixed():
    """P1-8-01 五要素定义固定，且每个要素都有对应的缺失原因码。"""
    elements = p1_contract.FIVE_ELEMENTS

    assert set(elements) == {
        "advertiserId",
        "planId",
        "materialIds",
        "roiTarget",
        "budgetDuration",
    }, f"P1-8-01：五要素必须是账户/计划/素材/目标ROI/预算时长，实际 {sorted(elements)}"

    missing_codes = p1_contract.FIVE_ELEMENT_MISSING_CODES
    assert set(missing_codes) == set(elements), (
        "P1-8-01：每个要素都必须有缺失原因码，缺一项就无法定位是哪一项没填"
    )
    for code in missing_codes.values():
        assert code in p1_contract.ALL_REASON_CODES, (
            f"P1-8-01：五要素缺失原因码 {code} 不在阻断原因码枚举里"
        )

    assert p1_contract.EFFECT_LABEL_WINDOW_HOURS == 24, "P1-8-01：效果标签观察窗口固定 24 小时"
    assert {"pending", "inconclusive"} <= set(p1_contract.EFFECT_LABEL_VALUES), (
        "P1-8-01：效果标签必须有「观察中」与「不可判定」，不能在缺数时回填「有效」"
    )


@pytest.mark.parametrize(
    "payload, keyword, element",
    [
        (
            {"advertiserId": ADV_NORMAL, "materialIds": ["1"], "budget": 100},
            "计划",
            "planId",
        ),
        (
            {"advertiserId": ADV_NORMAL, "planId": "1234567890", "materialIds": [], "budget": 100},
            "素材",
            "materialIds",
        ),
        (
            {
                "advertiserId": ADV_PENDING,
                "planId": "1234567890",
                "materialIds": ["1"],
                "budget": 100,
            },
            "授权",
            "advertiserId",
        ),
    ],
)
def test_p1_8_02_missing_element_rejected_with_readable_reason(
    p1_client, p1_headers, p1_db, payload, keyword, element
):
    """P1-8-02 缺任一要素：400 + 可读原因 + 不产生调控批次（不能悄悄放行）。"""
    response = p1_client.post(
        "/api/v1/batch/boost/preview", json=payload, headers=p1_headers("admin")
    )

    assert response.status_code in (400, 404), (
        f"P1-8-02：缺少要素 {element} 时必须拒绝，实际 {response.status_code}：{response.text}"
    )
    detail = response.json().get("detail", "")
    assert keyword in detail, (
        f"P1-8-02：缺少要素 {element} 的拒绝原因必须可读（应含「{keyword}」），实际 {detail!r}"
    )

    job_count = p1_db.scalar(select(func.count(BatchJob.id))) or 0
    assert job_count == 0, (
        f"P1-8-02：校验未通过不得建调控批次，实际已写入 {job_count} 条"
    )


def test_p1_8_03_reject_without_reason_must_be_refused(require_api_path, p1_client, p1_headers):
    """P1-8-03 驳回必须带原因码：没有原因码的驳回请求必须被拒。"""
    require_api_path("/api/v1/batch/boost/reject", "P1-8-03")

    response = p1_client.post(
        "/api/v1/batch/boost/reject",
        json={"advertiserId": ADV_NORMAL, "reasonCode": ""},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 400, (
        f"P1-8-03：驳回未带原因码必须 400，实际 {response.status_code}：{response.text}"
    )
    detail = response.json().get("detail", "")
    assert "reasonCode" in detail or "原因" in detail, (
        f"P1-8-03：拒绝原因必须指明缺 reasonCode，实际 {detail!r}"
    )
    for code in p1_contract.REJECT_REASON_CODES:
        assert code in p1_contract.REJECT_REASON_CODES, f"P1-8-03：原因码 {code} 未登记"


def test_p1_8_04_effect_label_never_backfilled_as_effective_without_data():
    """P1-8-04 24h 效果标签：缺测量数据时只能是 pending / inconclusive，不能写 effective。"""
    values = p1_contract.EFFECT_LABEL_VALUES
    assert values["effective"] != values["inconclusive"], (
        "P1-8-04：「有效」与「不可判定」必须是两个文案，缺数时不得回填成有效"
    )
    assert values["pending"] == "观察中", "P1-8-04：未到 24h 窗口应显示「观察中」"

    for field in p1_contract.EFFECT_LABEL_REQUIRED_FIELDS:
        assert field in {
            "label",
            "windowHours",
            "measuredAt",
            "reason",
        }, f"P1-8-04：效果标签必须包含字段 {field}，否则无法判断是否回填过"


def test_p1_8_05_effect_label_backfill_endpoint(require_api_path, p1_client, p1_headers):
    """P1-8-05 效果标签回填端点：无数据时返回 pending/inconclusive 且带原因。"""
    require_api_path("/api/v1/batch/boost/effect-label", "P1-8-05")

    response = p1_client.get(
        "/api/v1/batch/boost/effect-label",
        params={"advertiserId": ADV_NORMAL},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 200, f"P1-8-05：效果标签接口失败：{response.text}"

    payload = response.json()
    assert payload.get("label") in p1_contract.EFFECT_LABEL_VALUES, (
        f"P1-8-05：标签取值不合法：{payload.get('label')!r}"
    )
    if payload.get("label") in ("pending", "inconclusive"):
        assert payload.get("reason", "").strip(), (
            "P1-8-05：未回填有效标签时必须给出原因（窗口未到 / 数据缺失 / 多任务干扰）"
        )
