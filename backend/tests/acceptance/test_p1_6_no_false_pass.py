"""P1-6 不得假通过：partial / 翻页截断 / 接口异常。

验收要求：三种情况都不能让页面/结论显示「通过（就绪）」。
- 已落地部分：刷新汇总必须把 partial / error 原样透传，不能被归一成 ok；
- 区间超限必须直接报错，不能静默截断后当成「完整数据」；
- 翻页截断目前没有上报字段（见 P1-6-05 的 xfail），属遗留风险。
"""
from datetime import date, timedelta

import pytest

from app.services import product_catalog_service as pcs
from tests.acceptance.conftest import ADV_NORMAL, assert_testid_contract, p1_contract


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


class _FailingControlTaskSource:
    """模拟 control_task/list 上游失败（40100 总频控）。"""

    def fetch_control_tasks(self, *args, **kwargs):
        return {"status": "error", "code": 40100, "message": "40100 接口总频控"}


class _PartialControlTaskSource:
    """模拟分页截断：items 不完整，上游自己标了 partial。"""

    def fetch_control_tasks(self, *args, **kwargs):
        return {
            "status": "ok",
            "data": {
                "items": [{"taskId": "T1", "materialIds": ["M1"], "active": True}],
                "activeCount": 1,
                "partial": True,
                "messages": ["第 2 页超时，任务列表不完整"],
            },
        }


def test_p1_6_03_control_tasks_upstream_error_degrades_with_partial(
    monkeypatch, p1_client, p1_headers, p1_qianchuan_mode
):
    """P1-6-03 接口异常：/control-tasks 上游失败必须 200 降级 + partial=true + messages。"""
    from app.api.v1 import batch as batch_api

    monkeypatch.setattr(
        batch_api, "get_metrics_source", lambda db: _FailingControlTaskSource()
    )

    response = p1_client.get(
        p1_contract.CONTROL_TASKS_ENDPOINT,
        params={"advertiserId": ADV_NORMAL, "planId": "1234567890", "refresh": "true"},
        headers=p1_headers("admin"),
    )

    assert response.status_code == 200, (
        "P1-6-03：上游失败必须降级 200（5xx 会让响应丢掉 partial，前端只能把未知当空列表），"
        f"实际 {response.status_code}：{response.text}"
    )
    payload = response.json()

    for key in p1_contract.PARTIAL_FLAG_FIELDS:
        assert key in payload, (
            f"P1-6-03：降级响应缺少 {key}，前端无法判断「结果不完整」"
        )
    assert payload["partial"] is True, (
        f"P1-6-03：上游失败必须 partial=true，实际 {payload['partial']!r}"
    )
    assert payload["messages"], "P1-6-03：partial 必须带人话原因，否则用户只看到空列表"
    assert "40100" in " ".join(payload["messages"]), (
        f"P1-6-03：messages 必须透传上游原因，实际 {payload['messages']!r}"
    )
    assert payload["enabled"] is False, (
        "P1-6-03：取不到调控任务时 enabled 必须是 false（未知），不能显示成「没有任务」"
    )
    assert str(payload.get("reason") or "").strip(), (
        "P1-6-03：降级响应必须有 reason，否则前端不知道为什么不显示任务"
    )
    assert payload["items"] == [], "P1-6-03：降级时不得编造任务列表"


def test_p1_6_06_control_tasks_partial_passthrough(
    monkeypatch, p1_client, p1_headers, p1_qianchuan_mode
):
    """P1-6-06 翻页截断：上游 partial=true 必须原样透传，不能被吞成 false。"""
    from app.api.v1 import batch as batch_api

    monkeypatch.setattr(
        batch_api, "get_metrics_source", lambda db: _PartialControlTaskSource()
    )

    response = p1_client.get(
        p1_contract.CONTROL_TASKS_ENDPOINT,
        params={
            "advertiserId": ADV_NORMAL,
            "planId": "1234567890",
            "activeOnly": "true",
            "refresh": "true",
        },
        headers=p1_headers("admin"),
    )

    assert response.status_code == 200, f"P1-6-06：接口失败：{response.text}"
    payload = response.json()

    assert payload["partial"] is True, (
        "P1-6-06：上游标了 partial，接口必须透传 true；"
        f"实际 {payload['partial']!r}（吞成 false 会让截断榜单被判「通过」）"
    )
    assert payload["messages"], "P1-6-06：截断必须带原因，不能只说「结果不全」"
    assert any("第 2 页" in item for item in payload["messages"]), (
        f"P1-6-06：截断原因必须透传上游文案，实际 {payload['messages']!r}"
    )
    assert len(payload["items"]) == 1, (
        f"P1-6-06：已取到的部分数据要保留，实际 {len(payload['items'])} 条"
    )


def test_p1_6_07_live_board_task_failure_marks_partial(monkeypatch, p1_qianchuan_mode):
    """P1-6-07 直播大屏：调控任务取数失败必须标 partial=true（含旧快照回退）。"""
    import time

    from app.services import live_board_service as lbs

    monkeypatch.setattr(
        lbs, "get_metrics_source", lambda db: _FailingControlTaskSource()
    )
    cache_key = f"{ADV_NORMAL}:1234567890"

    # ① 无历史快照：不能当成「没有任务」，activeCount 必须是 None 而不是 0
    lbs._TASK_CACHE.clear()
    value = lbs._control_tasks(None, ADV_NORMAL, "1234567890")
    assert value["partial"] is True, (
        "P1-6-07：取数失败必须 partial=true，"
        f"实际 {value['partial']!r}（大屏会把未知当成没有任务）"
    )
    assert value["messages"] and "40100" in value["messages"][0], (
        f"P1-6-07：失败原因必须透传，实际 {value.get('messages')!r}"
    )
    assert value["available"] is False, "P1-6-07：取不到就是不可用，不能显示成 0 个任务"
    assert value["activeCount"] is None, (
        f"P1-6-07：未知任务数必须是 None，实际 {value['activeCount']!r}（0 会被当成没有任务）"
    )

    # ② 有过成功快照：回退旧快照展示，但必须同时标 stale + partial
    lbs._TASK_CACHE.clear()
    lbs._TASK_CACHE[cache_key] = {
        "at": time.time() - (lbs.TASK_CACHE_TTL_SECONDS + 5),
        "value": {
            "available": True,
            "reason": "",
            "items": [{"taskId": "T1", "materialIds": ["M1"], "active": True}],
            "activeCount": 1,
            "activeMaterialIds": ["M1"],
            "stale": False,
            "partial": False,
            "messages": [],
        },
    }
    stale_value = lbs._control_tasks(None, ADV_NORMAL, "1234567890")
    lbs._TASK_CACHE.clear()

    assert stale_value["stale"] is True, "P1-6-07：回退旧快照必须标 stale=true"
    assert stale_value["partial"] is True, (
        "P1-6-07：旧快照回退属于不完整结果，必须 partial=true 而不是当成最新全量"
    )
    assert stale_value["messages"], "P1-6-07：回退快照必须带原因"
    assert "40100" in stale_value["messages"][0], (
        f"P1-6-07：回退原因应包含上游错误，实际 {stale_value['messages']!r}"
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


def test_p1_6_08_product_plan_error_blocks_rendering(frontend_sources):
    """P1-6-08 商品面板计划列表 partial/error：错误块透出 message、列表与 total 清空、data.plans 不渲染。

    验证层级说明：本用例是**静态源码断言**，能验到「节点存在 + 取值域 + 错误态清空/total 归零 +
    data.plans 只诊断」的实现约束；真实 partial 响应下的渲染效果（错误块是否真的盖住表格）
    无法在纯 pytest 里验证，留手工证据（见 manual-evidence.md P1-6 表格），不硬造通过。
    """
    text = assert_testid_contract(frontend_sources, "product_plan_error", "P1-6-08")

    # ① partial / error 两种失败态都要能表达
    for value in p1_contract.PRODUCT_PLAN_ERROR_STATE_VALUES:
        assert value in text, (
            f"P1-6-08：qc-product-plan-error 没有实现 data-state={value!r}"
        )

    # ② 错误块必须把后端 message 透出给人看，不能只有一句「失败」
    assert "planListErrorMessage" in text and "{{ planListErrorMessage }}" in text, (
        "P1-6-08：错误块必须渲染后端 message（planListErrorMessage），否则用户无法排查"
    )

    # ③ 列表必须被阻断：错误态下不展示计划表
    assert "已阻断，未展示计划列表" in text, (
        "P1-6-08：错误态必须明确写出计划列表已阻断，不能悄悄留空表格"
    )
    assert "未展示计划数据" in text, (
        "P1-6-08：空态文案必须区分「取数失败」与「所选周期没有计划」"
    )

    # ④ 错误分支必须清空 plans / total，不能留着上次数据冒充本次结果
    assert "plans: []" in text and "total: 0" in text, (
        "P1-6-08：错误分支必须把 plans 清空、total 归零"
    )

    # ⑤ data.plans 只用于诊断，绝不渲染
    assert "仅用于诊断，不渲染" in text, (
        "P1-6-08：必须显式声明 data.plans 仅用于诊断不渲染（strict 失败时会带回部分数据）"
    )
