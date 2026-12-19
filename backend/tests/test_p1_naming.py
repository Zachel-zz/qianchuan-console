"""P1 口径命名：飞书卡片出口对齐「乘方直播间 / 乘方商品 / 乘方合计」。

背景：前端 P1 已统一三区命名，后端负责把同一套命名同步到自己的出口。
- 飞书卡片出口：backend/scripts/card2_preview.py（机器人「查看当前直播间数据」卡片，
  feishu_bot_service 按需加载同一份脚本，避免两套版式）→ 标题/摘要改为「乘方直播间实时数据」。
- CSV 出口：本仓库后端没有任何 CSV 生成/下载接口（只有读取抖音 annotated_csv 的解析器
  与 xlsx 导入、HTML 周报），因此没有 CSV 表头与文件名可改；本文件只守「不出现旧命名」。
- pay_roi：卡片不展示该字段，后端也没有它的展示字符串；约束是「若出现必须叫
  整体支付 ROI（参考）」，这里守卡片里不会把它写成出价目标。
"""
from __future__ import annotations

import json

from app.services import feishu_bot_service

ADVERTISER_ID = "1750433182156815"


def _card2():
    return feishu_bot_service._card2_module()


def _room() -> dict:
    return {
        "advertiserId": ADVERTISER_ID,
        "advertiserName": "测试店铺",
        "anchorName": "主播甲",
        "roomName": "测试直播间",
        "isLive": True,
        "sessionCost": 1200.0,
        "sessionRoi": 2.1,
        "sessionSettleAmount": 2500.0,
        "liveMinutes": 90,
    }


def test_card_title_uses_chengfang_live_naming():
    """卡片标题与摘要必须用「乘方直播间」，不再是旧的无前缀命名。"""
    module = _card2()

    card, _ = module.build_card([_room()], {}, include_avatar=False)

    assert card["header"]["title"]["content"] == "乘方直播间实时数据"
    assert card["config"]["summary"]["content"].startswith("乘方直播间实时数据")
    assert module.CARD_TITLE == "乘方直播间实时数据"
    assert module.SCOPE_LIVE_LABEL == "乘方直播间"


def test_card_keeps_room_counts_in_subtitle():
    """副标题仍保留「在播 X / 共 Y 个直播间」，避免改命名时丢掉可用信息。"""
    module = _card2()

    card, _ = module.build_card(
        [_room()], {}, include_avatar=False, live_total=1, room_total=3
    )

    subtitle = card["header"]["subtitle"]["content"]
    assert "在播 1 / 共 3 个直播间" in subtitle


def test_card_has_no_legacy_scope_wording():
    """卡片 JSON 里不出现旧口径命名（直播全域 / 全域推广），统一为乘方口径。"""
    module = _card2()

    card, _ = module.build_card([_room()], {}, include_avatar=False)
    text = json.dumps(card, ensure_ascii=False)

    assert "直播全域" not in text
    assert "全域推广" not in text
    # pay_roi 不是乘方出价目标：卡片不能把它写成可出价的目标值
    assert "整体支付ROI" not in text
    assert "出价目标" not in text or "非乘方出价目标" in text


def test_empty_rooms_card_still_named():
    module = _card2()

    card, _ = module.build_card([], {}, include_avatar=False)

    assert card["header"]["title"]["content"] == "乘方直播间实时数据"
    assert card["body"]["elements"]


def test_weekly_report_sections_use_chengfang_naming(monkeypatch):
    """HTML 周报/月报板块统一为「乘方商品 / 乘方直播间」，且不新造历史区。

    口径：板块名由 diagnosis_service.SECTIONS 单点维护，周报/月报共用同一份
    renderer，因此这里既断言板块定义，也走一遍真实渲染路径。
    报告当前没有历史区；按决定保留「全域（历史）」只适用于本来就有该区的出口，
    这里守「不得凭空多出一个历史板块」。
    """
    from datetime import date

    from app.services import diagnosis_report_service, diagnosis_service

    labels = [(item["key"], item["label"]) for item in diagnosis_service.SECTIONS]
    assert labels == [("product", "乘方商品"), ("live", "乘方直播间")]

    sections = {}
    for key, label in labels:
        sections[key] = {
            "key": key,
            "label": label,
            "benchmark": {},
            "wow": {},
            "insights": [],
            "newMaterials": {},
            "typeMix": {},
            "audience": {},
            "topMaterials": [],
            "worryMaterials": [],
        }
    monkeypatch.setattr(
        diagnosis_report_service,
        "build_range_diagnosis",
        lambda *args, **kwargs: {"summary": {}, "sections": sections},
    )

    html_text = diagnosis_report_service.render_report(
        None, [], kind="week", week_start=date(2026, 12, 14)
    )

    assert "<h2>乘方商品</h2>" in html_text
    assert "<h2>乘方直播间</h2>" in html_text
    assert "推直播" not in html_text
    assert "推商品" not in html_text
    assert "全域（历史）" not in html_text
