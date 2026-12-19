"""P1 契约守卫：system/contract 四 topic 字段清单、180 天回溯上限、原因码不漂移。

本文件里既包含「现在就该成立」的护栏（契约与代码一致），
也包含「端点尚未实现」的探针（skip 并写明待实现），避免假绿。
"""
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.services import material_pool_service as mps
from app.services import product_catalog_service as pcs
from tests.acceptance.conftest import ADV_NORMAL, assert_testid_contract, p1_contract

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_APP = REPO_ROOT / "backend" / "app"
CONTRACT_CASES = p1_contract.CASE_IDS["P1-REAL"]


def test_p1_9_01_contract_topics_field_list_matches_code():
    """P1-REAL-03 契约守卫：四 topic 的字段名必须真实存在于代码里（防拼写漂移）。"""
    topics = p1_contract.CONTRACT_TOPICS
    assert len(topics) == 4, f"P1-REAL-03：契约必须恰好覆盖四个 topic，实际 {len(topics)} 个"

    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            BACKEND_APP / "services" / "material_board_service.py",
            BACKEND_APP / "datasource" / "qianchuan.py",
            BACKEND_APP / "core" / "metric_fields.py",
        )
    )

    for topic, definition in topics.items():
        assert definition["metrics"], f"P1-REAL-03：{topic} 缺指标字段清单"
        for field_name, desc in definition["metrics"].items():
            assert desc.strip(), f"P1-REAL-03：{topic}.{field_name} 缺少中文说明"
            assert field_name in source, (
                f"P1-REAL-03：{topic} 的字段 {field_name} 在代码里找不到，"
                "契约与实现已漂移（拼写或改名）"
            )


def test_p1_9_02_history_limit_is_180_days_everywhere():
    """P1-REAL-03 180 天上限：契约与代码三处常量必须一致。"""
    assert p1_contract.HISTORY_MAX_DAYS == 180, "P1-REAL-03：契约上限必须是 180 天"
    assert pcs.PRODUCT_REPORT_MAX_LOOKBACK_DAYS == 180, (
        f"P1-REAL-03：推商品回溯上限被改成 {pcs.PRODUCT_REPORT_MAX_LOOKBACK_DAYS}，与契约不一致"
    )
    assert mps.REPORT_BACKFILL_DAYS == 180, (
        f"P1-REAL-03：素材报表回填窗口被改成 {mps.REPORT_BACKFILL_DAYS}，与契约不一致"
    )


def test_p1_9_03_181_days_ago_rejected_180_accepted():
    """P1-REAL-03 回溯边界：181 天前拒绝且说明 180 天，180 天前放行。"""
    today = date(2026, 12, 19)

    with pytest.raises(ValueError) as excinfo:
        pcs.validate_product_report_lookback(today - timedelta(days=181), today=today)
    message = str(excinfo.value)
    assert "180" in message and "天" in message, (
        f"P1-REAL-03：超限原因必须写明 180 天，实际 {message!r}"
    )

    # 边界内不报错
    pcs.validate_product_report_lookback(today - timedelta(days=180), today=today)


def test_p1_9_04_system_contract_endpoint(p1_client, p1_headers):
    """P1-REAL-03 system/contract：真实断言四 topic 明细、响应元信息，且不伪造字段。"""
    # 契约自检会读账户库，未登录不得读取
    anonymous = p1_client.get(p1_contract.CONTRACT_ENDPOINT)
    assert anonymous.status_code in (401, 403), (
        f"P1-REAL-03：{p1_contract.CONTRACT_ENDPOINT} 未登录应 401/403，"
        f"实际 {anonymous.status_code}"
    )

    response = p1_client.get(
        p1_contract.CONTRACT_ENDPOINT,
        params={"force": "true"},
        headers=p1_headers("admin"),
    )
    assert response.status_code == 200, f"P1-REAL-03：契约接口失败：{response.text}"

    payload = response.json()
    for key in p1_contract.CONTRACT_RESPONSE_KEYS:
        assert key in payload, f"P1-REAL-03：响应缺少顶层字段 {key}"

    assert payload["status"] in p1_contract.CONTRACT_STATUS_VALUES, (
        f"P1-REAL-03：status 只能是 ok/error，实际 {payload['status']!r}"
    )
    assert str(payload["dataPeriod"]).strip(), "P1-REAL-03：dataPeriod 不能为空（口径由它决定）"
    assert payload["cached"] is False, (
        f"P1-REAL-03：force=true 必须回源，cached 应为 false，实际 {payload['cached']!r}"
    )
    # fetchedAt 必须是可解析的时间戳，前端要显示「上次自检时间」
    datetime.fromisoformat(payload["fetchedAt"])
    assert payload["advertiserId"], (
        "P1-REAL-03：有账户时 advertiserId 不能为空（config/get 依赖它）"
    )

    topics = payload.get("topics")
    assert isinstance(topics, dict), (
        f"P1-REAL-03：topics 必须是以主题名为键的对象，实际 {type(topics).__name__}"
    )
    assert set(topics) == set(p1_contract.CONTRACT_TOPICS), (
        f"P1-REAL-03：topic 清单与后端确认口径不一致，实际 {sorted(topics)}"
    )

    if payload["status"] != "ok":
        assert str(payload.get("reason") or "").strip(), (
            "P1-REAL-03：status=error 时必须给原因，不能只回一个失败状态"
        )

    for topic, item in topics.items():
        for key in p1_contract.CONTRACT_TOPIC_KEYS:
            assert key in item, f"P1-REAL-03：{topic} 缺少字段 {key}"

        assert item["status"] in p1_contract.CONTRACT_STATUS_VALUES + ("empty",), (
            f"P1-REAL-03：{topic} 的 status 非法：{item['status']!r}"
        )
        if item["status"] == "ok":
            assert item.get("metrics"), f"P1-REAL-03：{topic} 状态 ok 但 metrics 为空"
            assert item.get("dimensions"), f"P1-REAL-03：{topic} 状态 ok 但 dimensions 为空"
            # 不伪造：max_day 必须来自平台 query_limit，且与 raw 一致
            raw_limit = (item.get("raw") or {}).get("query_limit") or {}
            assert item["max_day"] == raw_limit.get("max_day"), (
                f"P1-REAL-03：{topic} 的 max_day={item['max_day']!r} 与平台原始 "
                f"query_limit.max_day={raw_limit.get('max_day')!r} 不一致（疑似写死）"
            )
        else:
            assert str(item.get("reason") or "").strip(), (
                f"P1-REAL-03：{topic} 状态 error 但没有 reason，前端无法降级展示"
            )
            assert item["metrics"] == [] and item["dimensions"] == [], (
                f"P1-REAL-03：{topic} 取数失败时不得返回字段清单（会伪装成「契约已知」）"
            )
            assert item["max_day"] is None and item["max_day_by_hour"] is None, (
                f"P1-REAL-03：{topic} 取数失败时 max_day 必须是 None，实际 "
                f"{item['max_day']!r}/{item['max_day_by_hour']!r}（不能写死 180）"
            )
            assert item["raw"] == {}, (
                f"P1-REAL-03：{topic} 取数失败时 raw 必须是空对象，不能编造平台返回"
            )


def test_p1_9_06_active_task_blocking_semantics_fixed():
    """P1-REAL-03 阻断语义：三态与阻断码一一对应，阈值固定 40。"""
    states = p1_contract.ACTIVE_TASK_COUNT_STATES
    mapping = p1_contract.ACTIVE_TASK_COUNT_REASON_CODES

    assert states == ("ok", "degraded", "unavailable"), (
        f"P1-REAL-03：在投任务数只允许 ok/degraded/unavailable 三态，实际 {states}"
    )
    assert set(mapping) == set(states), (
        "P1-REAL-03：每个状态都必须有对应阻断码（ok 为空），否则前端不知道要不要降级"
    )
    assert mapping["ok"] == "", "P1-REAL-03：只有取数完整（ok）才允许没有阻断码"
    assert mapping["degraded"] == "ACTIVE_TASK_COUNT_PARTIAL", (
        "P1-REAL-03：partial/翻页不完整必须用 ACTIVE_TASK_COUNT_PARTIAL"
    )
    assert mapping["unavailable"] == "ACTIVE_TASK_COUNT_UNKNOWN", (
        "P1-REAL-03：完全取不到必须用 ACTIVE_TASK_COUNT_UNKNOWN"
    )
    assert p1_contract.ACTIVE_TASK_LIMIT == 40, "P1-REAL-03：在投任务数阻断阈值固定 40"
    for code in (*mapping.values(), p1_contract.ACTIVE_TASK_LIMIT_REASON_CODE):
        if code:
            assert code in p1_contract.ALL_REASON_CODES, (
                f"P1-REAL-03：阻断码 {code} 未登记到枚举，前端会显示空文案"
            )


def test_p1_9_05_reason_codes_cover_backend_literals():
    """P1-REAL-03 原因码枚举必须覆盖后端已落地字面量，避免前端展示未登记文案。"""
    pattern = re.compile(r'(?:reason_code|reasonCode)\s*=\s*"([A-Z][A-Z_]{3,})"')
    block_pattern = re.compile(r'_block\([^)]*?"([A-Z][A-Z_]{3,})"', re.S)

    found = set()
    for relative in ("services/auto_boost_service.py", "services/boost_service.py"):
        text = (BACKEND_APP / relative).read_text(encoding="utf-8")
        found |= set(pattern.findall(text))
        found |= set(block_pattern.findall(text))

    assert found, "P1-REAL-03：没有从后端提取到任何原因码，正则或实现已变化，需同步本用例"

    unregistered = sorted(code for code in found if code not in p1_contract.ALL_REASON_CODES)
    assert not unregistered, (
        f"P1-REAL-03：后端原因码 {unregistered} 未登记到 p1_contract.ALL_REASON_CODES，"
        "前端会显示成空文案"
    )


def test_p1_real_04_contract_banner_testid(frontend_sources):
    """P1-REAL-04 契约横幅：qc-banner-contract / -topic 的取值域固定（端点仍 skip）。"""
    contract_text = assert_testid_contract(frontend_sources, "banner_contract", "P1-REAL-04")
    topic_text = assert_testid_contract(
        frontend_sources, "banner_contract_topic", "P1-REAL-04"
    )
    assert_testid_contract(frontend_sources, "banner_gap", "P1-REAL-04")
    assert_testid_contract(frontend_sources, "banner_status_error", "P1-REAL-04")
    assert_testid_contract(frontend_sources, "banner_details_trigger", "P1-REAL-04")

    # 契约横幅必须能表达「部分成功/不可用」，不能只有 loading/ok
    for value in ("partial", "unavailable"):
        assert value in contract_text, (
            f"P1-REAL-04：qc-banner-contract 没有实现 data-state={value}，"
            "契约异常时会显示成正常"
        )
    for count_attr in ("data-ok-count", "data-topic-count"):
        assert count_attr in contract_text, (
            f"P1-REAL-04：qc-banner-contract 缺少 {count_attr}，无法展示「几个 topic 成功」"
        )
    for value in ("ok", "error"):
        assert value in topic_text, (
            f"P1-REAL-04：qc-banner-contract-topic 没有实现 data-state={value}"
        )


@pytest.mark.parametrize(
    "state,count,expected_code,should_block",
    [
        ("unavailable", None, "ACTIVE_TASK_COUNT_UNKNOWN", True),
        ("degraded", 39, "ACTIVE_TASK_COUNT_PARTIAL", True),
        ("ok", 40, "ACTIVE_TASK_LIMIT", True),
        ("ok", 10, "", False),
    ],
)
def test_p1_real_05_active_task_state_blocks(
    monkeypatch, p1_users, p1_db, state, count, expected_code, should_block
):
    """P1-REAL-05 在投任务数三态 → 阻断码：取不到/取不全/≥40 一律拦截，只有 ok 且未满放行。"""
    from types import SimpleNamespace

    from app.schemas import BoostPreviewRequest
    from app.services import boost_service

    # 只验证「在投任务数三态 → 阻断码」这一段：账户/素材/计划校验用桩替代，
    # 不依赖素材池与真实计划，避免用例被无关前置条件挡住。
    monkeypatch.setattr(
        boost_service,
        "_validate",
        lambda *args, **kwargs: (
            SimpleNamespace(name="P1正常账户"),
            ["M1"],
            {
                "controlType": "live_boost",
                "mode": "scale",
                "targetType": "live_screen",
                "planId": "1234567890",
                "planName": "P1测试计划",
                "budget": 100.0,
                "duration": 1.0,
                "target": None,
                "externalAction": "",
                "audience": None,
                "smartBidType": "SMART_BID_CONSERVATIVE",
                "namePrefix": "",
                "taskName": "",
                "roomMaterialId": "987654321",
                "materialIds": ["M1"],
            },
            "",
        ),
    )
    monkeypatch.setattr(boost_service, "_real_source", lambda: True)
    monkeypatch.setattr(
        boost_service,
        "_plan_context",
        lambda *args, **kwargs: {
            "planStatus": "DELIVERY_OK",
            "planBudget": 1000.0,
            "balance": None,
            "balanceState": "unknown",
            "balanceError": "",
            "balanceSource": "",
            "activeTaskCount": count,
            "activeTaskCountState": state,
            "activeTaskCountError": "同抖音号在投任务数取数失败",
            "error": "",
        },
    )

    preview = boost_service.build_preview(
        p1_db,
        BoostPreviewRequest(
            advertiserId=ADV_NORMAL,
            planId="1234567890",
            materialIds=["M1"],
            budget=100,
            duration=1,
            controlType="live_boost",
            targetType="live_screen",
            roomMaterialId="987654321",
        ),
    )
    codes = preview["blockerCodes"]
    task_codes = {
        "ACTIVE_TASK_LIMIT",
        "ACTIVE_TASK_COUNT_PARTIAL",
        "ACTIVE_TASK_COUNT_UNKNOWN",
    }

    if should_block:
        assert expected_code in codes, (
            f"P1-REAL-05：activeTaskCountState={state} / count={count} 必须阻断，"
            f"期望阻断码 {expected_code}，实际 {codes}（取不到当成 0 个会放行超限追投）"
        )
        assert preview["blockers"], "P1-REAL-05：阻断必须带人话文案，不能只有码"
    else:
        assert not task_codes & set(codes), (
            f"P1-REAL-05：计数完整且未达阈值时不应误拦，实际阻断码 {codes}"
        )
