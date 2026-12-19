"""P1-REAL-03 system/contract：四 topic 字段清单 + 180 天上限（真实环境）。

即便在真实环境，这条也先检查接口是否存在：契约端点没实现时明确 skip，
不把「接口 404」误判成「字段清单不对」。
"""
import os
from datetime import date, timedelta

import pytest

from tests.fixtures import p1_contract

pytestmark = pytest.mark.p1_real_env


def test_p1_real_03_contract_topics_and_history_limit(real_client, evidence_writer):
    """P1-REAL-03：契约接口返回四 topic 明细（对象结构）与三态阻断码语义。"""
    response = real_client.get("/api/v1/system/contract")
    if response.status_code == 404:
        pytest.skip("system/contract 尚未实现（P1 契约已约定），待后端合入后本条自动生效")

    assert response.status_code == 200, (
        f"P1-REAL-03：契约接口失败（{response.status_code}）：{response.text[:300]}"
    )
    payload = response.json()
    evidence_writer("P1-REAL-03-contract", {"response": payload})

    for key in p1_contract.CONTRACT_RESPONSE_KEYS:
        assert key in payload, f"P1-REAL-03：响应缺少顶层字段 {key}"

    topics = payload.get("topics")
    assert isinstance(topics, dict), (
        f"P1-REAL-03：topics 必须是对象（主题名为键），实际 {type(topics).__name__}"
    )
    missing = sorted(set(p1_contract.CONTRACT_TOPICS) - set(topics))
    assert not missing, f"P1-REAL-03：契约接口缺少 topic：{missing}"

    for topic in p1_contract.CONTRACT_TOPICS:
        item = topics[topic]
        for key in p1_contract.CONTRACT_TOPIC_KEYS:
            assert key in item, f"P1-REAL-03：{topic} 缺少字段 {key}"
        assert item["status"] in p1_contract.CONTRACT_STATUS_VALUES, (
            f"P1-REAL-03：{topic} 的 status 非法：{item['status']!r}"
        )
        if item["status"] == "ok":
            names = {str(name) for name in item.get("metrics") or []}
            absent = sorted(set(p1_contract.CONTRACT_TOPICS[topic]["metrics"]) - names)
            assert not absent, f"P1-REAL-03：{topic} 缺少约定指标字段：{absent}"


def test_p1_real_03_history_limit_enforced(real_client, evidence_writer):
    """P1-REAL-03：180 天外必须拒绝，181 天前与 180 天前的边界行为一致。"""
    advertiser_id = str(os.getenv("QC_REAL_ADV_PRODUCT") or "").strip()
    if not advertiser_id:
        pytest.skip("未配置 QC_REAL_ADV_PRODUCT，跳过 180 天边界联调")

    today = date.today()
    over = today - timedelta(days=p1_contract.HISTORY_MAX_DAYS + 1)
    edge = today - timedelta(days=p1_contract.HISTORY_MAX_DAYS)

    over_response = real_client.get(
        "/api/v1/catalog-library/products",
        params={
            "advertiserIds": advertiser_id,
            "startDate": over.isoformat(),
            "endDate": today.isoformat(),
        },
    )
    evidence_writer(
        "P1-REAL-03-181d",
        {"startDate": over.isoformat(), "status": over_response.status_code,
         "response": over_response.json()},
    )
    assert over_response.status_code == 400, (
        f"P1-REAL-03：181 天前必须拒绝（400），实际 {over_response.status_code}："
        f"{over_response.text[:300]}"
    )
    detail = str(over_response.json().get("detail") or "")
    assert "180" in detail, f"P1-REAL-03：超限原因必须写明天数上限，实际 {detail!r}"

    edge_response = real_client.get(
        "/api/v1/catalog-library/products",
        params={
            "advertiserIds": advertiser_id,
            "startDate": edge.isoformat(),
            "endDate": today.isoformat(),
        },
    )
    evidence_writer(
        "P1-REAL-03-180d",
        {"startDate": edge.isoformat(), "status": edge_response.status_code},
    )
    assert edge_response.status_code == 200, (
        f"P1-REAL-03：整 180 天前应放行（200），实际 {edge_response.status_code}："
        f"{edge_response.text[:300]}"
    )
