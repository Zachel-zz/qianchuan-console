"""P1 契约守卫：system/contract 四 topic 字段清单、180 天回溯上限、原因码不漂移。

本文件里既包含「现在就该成立」的护栏（契约与代码一致），
也包含「端点尚未实现」的探针（skip 并写明待实现），避免假绿。
"""
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.services import material_pool_service as mps
from app.services import product_catalog_service as pcs
from tests.acceptance.conftest import p1_contract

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


def test_p1_9_04_system_contract_endpoint(require_api_path, p1_client, p1_headers):
    """P1-REAL-03 system/contract：一次返回四 topic 字段清单与 180 天上限。"""
    require_api_path("/api/v1/system/contract", "P1-REAL-03")

    response = p1_client.get("/api/v1/system/contract", headers=p1_headers("admin"))
    assert response.status_code == 200, f"P1-REAL-03：契约接口失败：{response.text}"

    payload = response.json()
    assert payload.get("historyMaxDays") == 180, (
        f"P1-REAL-03：契约接口必须返回 180 天上限，实际 {payload.get('historyMaxDays')!r}"
    )
    topics = {item["topic"]: item for item in payload.get("topics") or []}
    assert set(topics) == set(p1_contract.CONTRACT_TOPICS), (
        f"P1-REAL-03：topic 清单与契约不一致，实际 {sorted(topics)}"
    )
    for topic, item in topics.items():
        assert item.get("fields"), f"P1-REAL-03：{topic} 没有字段清单"
        for field_item in item["fields"]:
            assert {"name", "type", "meaning", "missingPolicy"} <= set(field_item), (
                f"P1-REAL-03：{topic} 的字段项必须含 name/type/meaning/missingPolicy，"
                f"实际 {sorted(field_item)}"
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
