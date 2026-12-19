"""P1-6 不得假通过：partial / 翻页截断 / 接口异常。

验收要求：三种情况都不能让页面/结论显示「通过（就绪）」。
- 已落地部分：刷新汇总必须把 partial / error 原样透传，不能被归一成 ok；
- 区间超限必须直接报错，不能静默截断后当成「完整数据」；
- 翻页截断目前没有上报字段（见 P1-6-05 的 xfail），属遗留风险。
"""
from datetime import date, timedelta

import pytest

from app.services import product_catalog_service as pcs
from tests.acceptance.conftest import p1_contract


def test_p1_6_01_partial_accounts_never_aggregate_to_ok():
    """P1-6-01 partial=true：账户级状态不得归一成成功，且必须能被单独计数。"""
    details = [
        {"advertiserId": "A1", "name": "甲", "status": "ok", "rows": 10, "errors": []},
        {
            "advertiserId": "A2",
            "name": "乙",
            "status": "partial",
            "rows": 3,
            "errors": ["第 2 页超时"],
        },
    ]

    accounts = pcs._refresh_aggregate_accounts(details)
    by_id = {item["advertiserId"]: item for item in accounts}

    assert by_id["A2"]["status"] == "partial", (
        f"P1-6-01：有 partial 明细的账户必须保持 partial，实际 {by_id['A2']['status']!r}"
    )
    assert by_id["A2"]["errors"], "P1-6-01：partial 必须保留错误原因，供用户排查"
    assert pcs._refresh_status_rank("partial") > pcs._refresh_status_rank("ok"), (
        "P1-6-01：状态优先级必须 partial > ok，否则汇总会把 partial 吞成成功"
    )
    assert pcs._refresh_status_rank("error") > pcs._refresh_status_rank("partial"), (
        "P1-6-01：error 优先级必须高于 partial"
    )

    partial_count = sum(1 for item in accounts if item["status"] == "partial")
    success_count = sum(1 for item in accounts if item["status"] == "ok")
    assert (partial_count, success_count) == (1, 1), (
        f"P1-6-01：应得到 1 个 partial + 1 个 ok，实际 partial={partial_count} / ok={success_count}"
    )


def test_p1_6_02_upstream_error_never_aggregate_to_ok():
    """P1-6-02 接口异常：任一明细 error，账户级必须是 error，不能显示成功。"""
    details = [
        {"advertiserId": "A3", "name": "丙", "status": "ok", "rows": 5, "errors": []},
        {
            "advertiserId": "A3",
            "name": "丙",
            "status": "error",
            "rows": 0,
            "errors": ["40100 接口总频控"],
        },
    ]

    accounts = pcs._refresh_aggregate_accounts(details)
    assert len(accounts) == 1, "P1-6-02：同一账户的多条明细必须合并成一条"
    assert accounts[0]["status"] == "error", (
        f"P1-6-02：同账户一旦有 error 明细，账户状态必须是 error，实际 {accounts[0]['status']!r}"
    )
    assert any("40100" in item for item in accounts[0]["errors"]), (
        "P1-6-02：错误原因必须透传给前端，否则用户只看到「失败」无法排查"
    )


def test_p1_6_03_verdict_endpoint_never_passes_on_partial(require_api_path, p1_client, p1_headers):
    """P1-6-03 判定端点：partial / truncated / error 任一为真都不得返回「通过」。"""
    require_api_path("/api/v1/system/readiness", "P1-6-03")

    for page in p1_contract.P1_PAGES:
        response = p1_client.get(
            "/api/v1/system/readiness",
            params={"page": page},
            headers=p1_headers("admin"),
        )
        assert response.status_code == 200, f"P1-6-03：{page} 判定接口失败：{response.text}"

        payload = response.json()
        flags = {
            "partial": bool(payload.get("partial")),
            "truncated": bool(payload.get("truncated")),
            "error": bool(payload.get("error")),
        }
        if any(flags.values()):
            assert payload.get("state") != "ready", (
                f"P1-6-03：{page} 存在 {flags} 却被判「就绪/通过」，属于假通过"
            )
            assert payload.get("reasonCode") in p1_contract.ALL_REASON_CODES, (
                f"P1-6-03：{page} 未通过时必须给原因码，实际 {payload.get('reasonCode')!r}"
            )


def test_p1_6_04_oversize_range_rejected_not_silently_truncated(p1_client, p1_headers):
    """P1-6-04 区间超限：直接报错并说明上限，不允许静默截断后当完整数据。"""
    today = date.today()

    # ① 单次刷新跨度上限 90 天（推商品）
    refresh_payload = {
        "advertiserIds": "all",
        "startDate": (today - timedelta(days=120)).isoformat(),
        "endDate": today.isoformat(),
        "domains": ["product"],
    }
    response = p1_client.post("/api/v1/refresh", json=refresh_payload, headers=p1_headers("admin"))
    assert response.status_code == 400, (
        f"P1-6-04①：单次刷新跨度 120 天必须拒绝（400），实际 {response.status_code}："
        f"{response.text}"
    )
    detail = response.json().get("detail", "")
    assert "90" in detail and "天" in detail, (
        f"P1-6-04①：拒绝原因必须写明 90 天上限，实际 {detail!r}"
    )

    # ② 商品库查询回溯上限 180 天
    response = p1_client.get(
        "/api/v1/catalog-library/products",
        params={
            "advertiserIds": "all",
            "startDate": (today - timedelta(days=181)).isoformat(),
            "endDate": today.isoformat(),
        },
        headers=p1_headers("admin"),
    )
    assert response.status_code == 400, (
        f"P1-6-04②：回溯 181 天必须拒绝（400）而不是静默截断，实际 {response.status_code}："
        f"{response.text}"
    )
    detail = response.json().get("detail", "")
    assert "180" in detail and "天" in detail, (
        f"P1-6-04②：拒绝原因必须写明 180 天上限，实际 {detail!r}"
    )


@pytest.mark.xfail(
    strict=False,
    reason="P1-6-05 遗留：素材报表翻页达到 MAX_SESSION_PAGES 后直接丢弃后续页，"
    "响应里没有 truncated 标记，前端无法判断「榜单是否被截断」",
)
def test_p1_6_05_pagination_truncation_must_be_signalled(monkeypatch):
    """P1-6-05 翻页截断：达到翻页上限时，结果必须带「已截断」标记。"""
    from app.services import material_board_service as mbs

    monkeypatch.setattr(mbs, "_access_token", lambda db: "fake-token")

    def _fake_get(path, params, token, max_wait=None):
        page = int(params.get("page") or 1)
        rows = [{"material_id": f"M{page}", "range_stat_time_hour": "10:00 ~ 11:00"}]
        # 共 5 页，但调用方只允许翻 2 页
        return {"data": {"rows": rows, "page_info": {"total_page": 5}}}, ""

    monkeypatch.setattr(mbs, "_get", _fake_get)

    rows, error = mbs._report_rows_with_filters(
        None,
        "1800000000000001",
        topic=mbs.TOPIC,
        dimensions=["range_stat_time_hour", "material_id"],
        metrics=["stat_cost_for_overall_roi2"],
        filters=[],
        start_time="2026-12-18 10:00:00",
        end_time="2026-12-18 11:00:00",
        max_pages=2,
    )

    assert not error, f"P1-6-05：本用例只验证截断标记，不应出现错误：{error}"
    assert len(rows) == 2, f"P1-6-05：预期只取回 2 页，实际 {len(rows)} 行"
    # 期望：返回值里能拿到「还有 3 页未取」的信号
    assert getattr(rows, "truncated", None) is True or "截断" in (error or ""), (
        "P1-6-05：翻页达到上限后没有任何截断信号，调用方会把不完整榜单当成完整数据"
    )
