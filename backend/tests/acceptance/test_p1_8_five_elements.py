"""P1-8 五要素 / 驳回原因 / 24h 效果标签（真实出口：/api/v1/batch/actions 动作台账）。

- 五要素 = 对象/动作类型/责任人/截止时间/停止条件，缺一不可（创建 400 并列出缺项）；
- 驳回必须带原因码（空/非法 400，合法中文原因归一成原因码，重复驳回 409）；
- 完成满 24h 才允许回填效果标签（未满 409，非法标签 400）。
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models.ops import BatchJob
from tests.acceptance.conftest import ADV_NORMAL, ADV_PENDING, p1_contract

ACTION_ENDPOINT = p1_contract.ACTION_LEDGER_ENDPOINT


def _action_payload(**overrides) -> dict:
    """五要素齐全的动作载荷；用例通过 overrides 逐项挖空。"""
    payload = {
        "advertiserId": ADV_NORMAL,
        "targetObject": "素材 M1（直播短视频）",
        "actionType": "加预算 200 元",
        "ownerName": "张投手",
        "dueAt": (datetime(2026, 12, 20, 18, 0)).isoformat(),
        "stopCondition": "ROI 低于 1.5 或消耗超预算即停止",
        "level": "L3",
    }
    payload.update(overrides)
    return payload


def _create_action(p1_client, p1_headers, role: str = "admin", **overrides) -> dict:
    response = p1_client.post(
        ACTION_ENDPOINT, json=_action_payload(**overrides), headers=p1_headers(role)
    )
    assert response.status_code == 201, (
        f"动作台账创建失败：{response.status_code} {response.text}"
    )
    return response.json()


def test_p1_8_01_five_elements_match_action_service():
    """P1-8-01 契约守卫：五要素/驳回原因/效果标签必须与 action_service 实际口径一致。"""
    from app.services import action_service

    assert dict(p1_contract.FIVE_ELEMENTS) == dict(action_service.FIVE_ELEMENTS), (
        "P1-8-01：五要素契约与后端 action_service.FIVE_ELEMENTS 不一致，"
        f"契约 {p1_contract.FIVE_ELEMENTS} / 实现 {action_service.FIVE_ELEMENTS}"
    )
    assert list(p1_contract.FIVE_ELEMENT_KEYS) == [
        key for key, _ in action_service.FIVE_ELEMENTS
    ], "P1-8-01：五要素顺序必须与后端一致（报错文案按此顺序列出缺项）"

    assert p1_contract.REJECT_REASON_CODES == action_service.REJECT_REASONS, (
        "P1-8-01：驳回原因码与后端不一致，前端会显示成原始码"
    )
    assert p1_contract.EFFECT_LABEL_VALUES == action_service.EFFECT_LABELS, (
        "P1-8-01：效果标签与后端不一致（尤其是「无法判断」不能写成「不可判定」）"
    )
    assert p1_contract.ACTION_STATUS_LABELS == action_service.STATUS_LABELS, (
        "P1-8-01：台账状态文案与后端不一致"
    )
    assert (
        p1_contract.EFFECT_LABEL_WINDOW_HOURS
        == action_service.EFFECT_DELAY_HOURS
        == 24
    ), "P1-8-01：效果观察窗口固定 24 小时"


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


def test_p1_8_03_reject_requires_reason_code(p1_client, p1_headers):
    """P1-8-03 驳回必带原因码：空/非法 400，合法原因归一成码，重复驳回 409。"""
    action = _create_action(p1_client, p1_headers)
    action_id = action["id"]

    # ① 空原因：必须拒绝并说清要选原因
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/reject", json={"reason": ""}, headers=p1_headers("admin")
    )
    assert response.status_code == 400, (
        f"P1-8-03：驳回不带原因必须 400，实际 {response.status_code}：{response.text}"
    )
    detail = response.json().get("detail", "")
    assert "驳回必须选择原因" in detail, (
        f"P1-8-03：拒绝原因必须指明「必须选择原因」，实际 {detail!r}"
    )
    for label in p1_contract.REJECT_REASON_CODES.values():
        assert label in detail, f"P1-8-03：提示里应列出可选原因「{label}」，实际 {detail!r}"

    # ② 非法原因：必须拒绝并列出可选项
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/reject",
        json={"reason": "随便写个原因"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 400, (
        f"P1-8-03：非法原因码必须 400，实际 {response.status_code}：{response.text}"
    )
    assert "驳回原因不支持" in response.json().get("detail", ""), (
        f"P1-8-03：非法原因提示不可读，实际 {response.json().get('detail')!r}"
    )

    # ③ 合法中文原因：归一成原因码并落库
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/reject",
        json={"reason": "数据不对", "note": "消耗字段串板块"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 200, f"P1-8-03：合法原因驳回失败：{response.text}"
    payload = response.json()
    assert payload["status"] == "rejected", (
        f"P1-8-03：驳回后状态应为 rejected，实际 {payload['status']!r}"
    )
    assert payload["rejectReason"] == "data_wrong", (
        f"P1-8-03：中文原因必须归一成原因码 data_wrong，实际 {payload['rejectReason']!r}"
    )
    assert payload["rejectReasonLabel"] == "数据不对", (
        f"P1-8-03：必须回中文文案供前端展示，实际 {payload['rejectReasonLabel']!r}"
    )
    assert payload["rejectedAt"], "P1-8-03：驳回必须记录时间，用于负样本追溯"

    # ④ 终态不可再操作
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/reject",
        json={"reason": "data_wrong"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 409, (
        f"P1-8-03：已驳回动作再次驳回必须 409，实际 {response.status_code}：{response.text}"
    )
    assert "不能再操作" in response.json().get("detail", ""), (
        f"P1-8-03：409 原因不可读，实际 {response.json().get('detail')!r}"
    )

    # ⑤ 无 batch:execute 的角色不得驳回
    another = _create_action(p1_client, p1_headers)
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{another['id']}/reject",
        json={"reason": "data_wrong"},
        headers=p1_headers("editor"),
    )
    assert response.status_code == 403, (
        f"P1-8-03：无 batch:execute 的角色驳回应 403，实际 {response.status_code}：{response.text}"
    )

    # ⑥ 列表接口随包下发原因码字典，前端不硬编码
    listing = p1_client.get(ACTION_ENDPOINT, headers=p1_headers("admin")).json()
    reasons = {item["value"]: item["label"] for item in listing["rejectReasons"]}
    assert reasons == p1_contract.REJECT_REASON_CODES, (
        f"P1-8-03：列表下发的驳回原因字典与契约不一致，实际 {reasons}"
    )
    labels = {item["value"]: item["label"] for item in listing["effectLabels"]}
    assert labels == p1_contract.EFFECT_LABEL_VALUES, (
        f"P1-8-03：列表下发的效果标签字典与契约不一致，实际 {labels}"
    )


def test_p1_8_04_effect_label_window_semantics():
    """P1-8-04 效果标签三选一；「观察中」不是标签而是未到窗口的状态。"""
    values = p1_contract.EFFECT_LABEL_VALUES
    assert set(values) == {"effective", "ineffective", "inconclusive"}, (
        f"P1-8-04：效果标签只能是 有效/无效/无法判断，实际 {sorted(values)}"
    )
    assert values["effective"] != values["inconclusive"], (
        "P1-8-04：「有效」与「无法判断」必须是两个文案，缺数时不得回填成有效"
    )
    assert "pending" not in values, (
        "P1-8-04：观察中（pending）是台账状态，不是效果标签，不能混进标签枚举"
    )
    assert p1_contract.EFFECT_PENDING_LABEL_TEXT == "观察中"
    assert p1_contract.EFFECT_LABEL_WINDOW_HOURS == 24


def test_p1_8_05_effect_backfill_waits_full_24h(monkeypatch, p1_client, p1_headers):
    """P1-8-05 效果回填：未完成 409、未满 24h 409、非法标签 400、满 24h 成功。"""
    from app.services import action_service

    action = _create_action(p1_client, p1_headers)
    action_id = action["id"]

    # ① pending 状态不能回填
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/effect",
        json={"label": "effective"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 409, (
        f"P1-8-05：未完成动作回填效果必须 409，实际 {response.status_code}：{response.text}"
    )
    assert "只有已完成动作才能回填效果" in response.json().get("detail", ""), (
        f"P1-8-05：409 原因不可读，实际 {response.json().get('detail')!r}"
    )

    # ② 完成：必须预约 24h 后的回填窗口
    completed = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/complete",
        json={"result": "已加预算 200 元"},
        headers=p1_headers("admin"),
    )
    assert completed.status_code == 200, f"P1-8-05：完成动作失败：{completed.text}"
    completed_payload = completed.json()
    assert completed_payload["status"] == "completed"
    assert completed_payload["effectDueAt"], "P1-8-05：完成时必须给出效果回填到期时间"
    completed_at = datetime.fromisoformat(completed_payload["completedAt"])
    due_at = datetime.fromisoformat(completed_payload["effectDueAt"])
    assert due_at - completed_at == timedelta(hours=24), (
        f"P1-8-05：观察窗口必须是 24h，实际 {due_at - completed_at}"
    )
    assert completed_payload["effectLabel"] == "", (
        "P1-8-05：刚完成时不得预填效果标签（前端显示「观察中」）"
    )

    # ③ 未满 24h 立刻回填：必须拒绝并给出最早可回填时间
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/effect",
        json={"label": "effective"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 409, (
        f"P1-8-05：未满 24h 回填必须 409，实际 {response.status_code}：{response.text}"
    )
    detail = response.json().get("detail", "")
    assert "24" in detail and "最早可回填时间" in detail, (
        f"P1-8-05：拒绝原因必须写清 24h 窗口与最早时间，实际 {detail!r}"
    )

    # ④ 窗口满后：非法标签被拒
    monkeypatch.setattr(action_service, "_now", lambda: completed_at + timedelta(hours=25))
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/effect",
        json={"label": "还不错"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 400, (
        f"P1-8-05：非法效果标签必须 400，实际 {response.status_code}：{response.text}"
    )
    assert "效果标签只支持" in response.json().get("detail", ""), (
        f"P1-8-05：非法标签提示不可读，实际 {response.json().get('detail')!r}"
    )

    # ⑤ 满 24h 后回填成功，字段齐备
    response = p1_client.post(
        f"{ACTION_ENDPOINT}/{action_id}/effect",
        json={"label": "有效", "note": "ROI 由 1.6 升到 1.9"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 200, f"P1-8-05：满 24h 回填失败：{response.text}"
    payload = response.json()
    assert payload["effectLabel"] == "effective", (
        f"P1-8-05：中文标签必须归一成 effective，实际 {payload['effectLabel']!r}"
    )
    assert payload["effectLabelText"] == "有效"
    for field in p1_contract.EFFECT_LABEL_REQUIRED_FIELDS:
        assert field in payload, f"P1-8-05：回填结果缺少字段 {field}"
    assert payload["effectAt"], "P1-8-05：回填必须记录时间"
    assert payload["effectNote"] == "ROI 由 1.6 升到 1.9"


@pytest.mark.parametrize(
    "field,label",
    [
        ("targetObject", "对象"),
        ("actionType", "动作类型"),
        ("ownerName", "责任人"),
        ("dueAt", "截止时间"),
        ("stopCondition", "停止条件"),
    ],
)
def test_p1_8_06_missing_element_rejected(p1_client, p1_headers, field, label):
    """P1-8-06 五要素缺任一项：创建被拒，且报错点名缺的是哪一项。"""
    value = None if field == "dueAt" else ""
    response = p1_client.post(
        ACTION_ENDPOINT,
        json=_action_payload(**{field: value}),
        headers=p1_headers("admin"),
    )

    assert response.status_code == 400, (
        f"P1-8-06：缺 {label} 必须 400，实际 {response.status_code}：{response.text}"
    )
    detail = response.json().get("detail", "")
    assert "五要素不完整" in detail, (
        f"P1-8-06：缺 {label} 的报错必须说明五要素不完整，实际 {detail!r}"
    )
    assert label in detail, (
        f"P1-8-06：报错必须点名缺少「{label}」，否则用户不知道该补什么，实际 {detail!r}"
    )


def test_p1_8_06_complete_elements_created(p1_client, p1_headers, p1_db):
    """P1-8-06 反向：五要素齐全必须创建成功（完整率 100%），并落台账。"""
    from app.models.ops import FactAction

    payload = _create_action(p1_client, p1_headers)

    assert payload["actionNo"].startswith("ACT-"), (
        f"P1-8-06：动作编号格式应为 ACT-YYYYMMDD-xxxx，实际 {payload['actionNo']!r}"
    )
    assert payload["status"] == "pending" and payload["statusLabel"] == "待处理"
    for field in p1_contract.FIVE_ELEMENT_KEYS:
        assert payload[field], f"P1-8-06：返回载荷缺少五要素字段 {field}"

    saved = p1_db.scalar(
        select(func.count(FactAction.id)).where(FactAction.action_no == payload["actionNo"])
    )
    assert saved == 1, f"P1-8-06：创建成功必须写台账，实际写入 {saved} 条"
