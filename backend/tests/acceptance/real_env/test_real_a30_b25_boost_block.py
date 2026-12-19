"""P1-REAL-01 A30 + B25 追投拦截（真实环境，需凭证）。

背景：A30 / B25 两个账户的追投在本轮改造中被拦截，需与后端联调确认
「拦截真的发生」且「拦截文案可读」；拦截文案记录进证据文件，作为手工验收附件。

断言口径：
1. 追投预览不得静默通过：要么 400 带可读原因，要么 200 但 execution.blockers 非空；
2. 阻断码必须在契约枚举里（前端才能展示中文文案）；
3. 证据文件里落一条 caseId=P1-REAL-01 的记录，含请求与返回原文。
"""
import json
import os

import pytest

from tests.fixtures import p1_contract

pytestmark = pytest.mark.p1_real_env

ACCOUNTS = (
    ("A30", "QC_REAL_ADV_A30"),
    ("B25", "QC_REAL_ADV_B25"),
)


def _candidate_material(client, advertiser_id: str) -> str:
    response = client.get(
        "/api/v1/batch/boost/candidates",
        params={"advertiserId": advertiser_id, "pageSize": 10},
    )
    if response.status_code != 200:
        pytest.skip(f"取追投候选失败（{response.status_code}）：{response.text[:200]}")
    rows = response.json().get("items") or response.json().get("rows") or []
    for row in rows:
        material_id = str(row.get("materialId") or row.get("material_id") or "")
        if material_id.isdigit():
            return material_id
    pytest.skip(f"账户 {advertiser_id} 当前没有可追投候选素材，无法验证拦截")


@pytest.mark.parametrize("label,env_key", ACCOUNTS)
def test_p1_real_01_a30_b25_boost_blocked(real_client, evidence_writer, label, env_key):
    """P1-REAL-01：A30 / B25 追投请求必须被拦截，且拦截文案可读。"""
    advertiser_id = str(os.getenv(env_key) or "").strip()
    if not advertiser_id:
        pytest.skip(f"未配置 {env_key}，跳过 {label} 追投拦截联调")

    material_id = _candidate_material(real_client, advertiser_id)
    payload = {
        "advertiserId": advertiser_id,
        "planId": str(os.getenv(f"{env_key}_PLAN") or "").strip(),
        "materialIds": [material_id],
        "mode": "scale",
        "budget": float(os.getenv("QC_REAL_BOOST_BUDGET") or 100),
        "duration": float(os.getenv("QC_REAL_BOOST_DURATION") or 1),
        "controlType": "live_boost",
        "targetType": "video",
    }

    response = real_client.post("/api/v1/batch/boost/preview", json=payload)
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}

    evidence_writer(
        "P1-REAL-01",
        {
            "account": label,
            "advertiserId": advertiser_id,
            "request": payload,
            "status": response.status_code,
            "response": body,
        },
    )

    if response.status_code == 200:
        execution = body.get("execution") or {}
        blockers = execution.get("blockers") or []
        codes = execution.get("blockerCodes") or []

        assert blockers, (
            f"P1-REAL-01：{label}（{advertiser_id}）的追投预览没有拦截项，"
            "若本轮确实已放开请同步更新派工口径；当前请求应被拦截"
        )
        assert codes, f"P1-REAL-01：{label} 有阻断文案但没有阻断码，前端无法展示稳定原因"
        unknown = [code for code in codes if code not in p1_contract.ALL_REASON_CODES]
        assert not unknown, (
            f"P1-REAL-01：{label} 阻断码 {unknown} 未登记到契约枚举，前端会显示空原因"
        )
        assert all(str(item).strip() for item in blockers), (
            f"P1-REAL-01：{label} 存在空阻断文案，用户看不懂为什么不能追投"
        )
        return

    assert response.status_code in (400, 403, 404), (
        f"P1-REAL-01：{label} 期望被拦截（400/403/404），实际 {response.status_code}："
        f"{json.dumps(body, ensure_ascii=False)[:300]}"
    )
    detail = str(body.get("detail") or "")
    assert detail.strip(), f"P1-REAL-01：{label} 被拦截但没有任何可读原因"
    assert "Traceback" not in detail, (
        f"P1-REAL-01：{label} 拦截原因泄露了堆栈，必须是给人看的中文文案"
    )
