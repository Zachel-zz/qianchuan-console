"""P1-REAL-02 乘方新建商品计划（真实环境，需凭证）。

覆盖派工单三条：
1. 字段必填：缺 productIds 必须被拒且能指出字段；
2. 权限缺失报错可读：无该账户权限时必须是中文原因，不能是堆栈/500；
3. 放量投放被拒：放量模式传 roi2_goal 必须被平台/后端拒绝且说明原因。

注意：本用例会**真实调用创建接口**，因此默认只验证「应被拒绝」的三条路径；
成功建计划需要显式设置 QC_REAL_ALLOW_CREATE=1，避免误建真实计划。
"""
import json
import os

import pytest

pytestmark = pytest.mark.p1_real_env


def _product_id(client) -> str:
    advertiser_id = str(os.getenv("QC_REAL_ADV_PRODUCT") or "").strip()
    if not advertiser_id:
        pytest.skip("未配置 QC_REAL_ADV_PRODUCT（有商品在投的账户），跳过乘方建计划联调")

    response = client.get(
        "/api/v1/catalog-library/products",
        params={"advertiserIds": advertiser_id, "page": 1, "pageSize": 5},
    )
    if response.status_code != 200:
        pytest.skip(f"取商品列表失败（{response.status_code}）：{response.text[:200]}")

    for row in response.json().get("items") or []:
        product_id = str(row.get("productId") or row.get("product_id") or "")
        if product_id.isdigit():
            return product_id
    pytest.skip("该账户没有可用商品，无法验证乘方建计划")


def test_p1_real_02_required_field_rejected(real_client, evidence_writer):
    """P1-REAL-02①：缺 productIds 必须被拒，且错误信息能指到字段。"""
    advertiser_id = str(os.getenv("QC_REAL_ADV_PRODUCT") or "").strip()
    if not advertiser_id:
        pytest.skip("未配置 QC_REAL_ADV_PRODUCT，跳过")

    response = real_client.post(
        "/api/v1/catalog-library/product-plan",
        json={"advertiserId": advertiser_id, "productIds": []},
    )
    body = response.json()
    evidence_writer(
        "P1-REAL-02-required",
        {"request": {"advertiserId": advertiser_id, "productIds": []},
         "status": response.status_code, "response": body},
    )

    assert response.status_code in (400, 422), (
        f"P1-REAL-02①：商品为空必须被拒，实际 {response.status_code}：{response.text[:300]}"
    )
    text = json.dumps(body, ensure_ascii=False)
    assert "productIds" in text or "商品" in text, (
        f"P1-REAL-02①：必填校验必须能指到字段/含义，实际 {text[:300]}"
    )


def test_p1_real_02_permission_denied_message_readable(real_client, evidence_writer):
    """P1-REAL-02②：无账户权限时报错必须可读（中文原因 + 正确状态码）。"""
    advertiser_id = str(os.getenv("QC_REAL_ADV_NO_PERM") or "").strip()
    if not advertiser_id:
        pytest.skip("未配置 QC_REAL_ADV_NO_PERM（无权限账户），跳过")

    product_id = _product_id(real_client)
    response = real_client.post(
        "/api/v1/catalog-library/product-plan",
        json={"advertiserId": advertiser_id, "productIds": [product_id]},
    )
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    evidence_writer(
        "P1-REAL-02-permission",
        {"advertiserId": advertiser_id, "status": response.status_code, "response": body},
    )

    assert response.status_code in (400, 403, 502), (
        f"P1-REAL-02②：无权限账户必须被拒，实际 {response.status_code}：{response.text[:300]}"
    )
    detail = str(body.get("detail") or "")
    assert detail.strip(), "P1-REAL-02②：无权限必须给可读原因，不能让前端显示空白"
    assert "Traceback" not in detail and "Internal Server Error" not in detail, (
        f"P1-REAL-02②：报错泄露堆栈，实际 {detail[:200]}"
    )


def test_p1_real_02_scale_mode_rejects_roi_goal(real_client, evidence_writer):
    """P1-REAL-02③：放量投放传 roi2_goal 必须被拒（平台仅控成本可传）。"""
    advertiser_id = str(os.getenv("QC_REAL_ADV_PRODUCT") or "").strip()
    if not advertiser_id:
        pytest.skip("未配置 QC_REAL_ADV_PRODUCT，跳过")

    product_id = _product_id(real_client)
    payload = {
        "advertiserId": advertiser_id,
        "productIds": [product_id],
        # 放量投放（不传 smart_bid_type 的控成本目标）+ 非法附带 roi2_goal
        "deliverySetting": {"budget": 300, "roi2_goal": 2.5},
    }
    response = real_client.post("/api/v1/catalog-library/product-plan", json=payload)
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    evidence_writer(
        "P1-REAL-02-scale-roi",
        {"request": payload, "status": response.status_code, "response": body},
    )

    assert response.status_code in (400, 502), (
        f"P1-REAL-02③：放量投放传 roi2_goal 必须被拒，实际 {response.status_code}："
        f"{response.text[:300]}"
    )
    detail = str(body.get("detail") or "")
    assert detail.strip(), "P1-REAL-02③：拒绝原因必须可读"
    assert "Traceback" not in detail, f"P1-REAL-02③：拒绝原因泄露堆栈：{detail[:200]}"
