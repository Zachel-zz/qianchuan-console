"""飞书卡片 2.0 的结构断言（防回归）。

重点守住两件事：
1. 单卡元素数不能越过飞书 200 上限（4 间房 + 12 条任务就会超）；
2. 拆卡只拆消息，不降级版式：每张都 ≤190 元素、按钮与该卡任务一一对应、
   控本追投只有「暂停」、头部「在播 X / 共 Y」用全局总数。

不连数据库、不发飞书消息，纯离线可跑。
"""
from __future__ import annotations

import pytest

from app.services import daily_report_service, feishu_bot_service as bot

CARD2 = bot._card2_module()
BUDGET = CARD2.CARD2_ELEMENT_BUDGET
WARN = CARD2.CARD2_WARN_ELEMENTS
FEISHU_MAX_ELEMENTS = 200


# ---------------- 造数 ----------------


def _room(index: int, *, live: bool = True, avatar: bool = True) -> dict:
    return {
        "advertiserId": f"17{index:012d}",
        "advertiserName": f"测试店铺{index}",
        "anchorName": f"主播{index}",
        "isLive": live,
        "liveDurationSeconds": 2280,
        "sessionCost": 505.37,
        "sessionRoi": 97.59,
        "sessionSettleAmount": 49317.0,
        "roomAvatar": f"https://example.com/avatar{index}.jpg" if avatar else "",
        "budgetUsage": 0.634,
        "budgetUnlimited": False,
    }


def _task(index: int, *, custom: bool = False) -> dict:
    """custom=True 即控本追投（平台不支持结束，卡片只能渲染「暂停」）。"""
    return {
        "taskId": f"1884281{index:07d}",
        "adId": f"1765504{index:07d}",
        "name": f"任务{index}",
        "scene": "MATERIAL_ADD_BUDGET",
        "smartBidType": "SMART_BID_CUSTOM" if custom else "SMART_BID_AUTO",
        "budget": 300.0,
        "durationHours": None if custom else 6,
        "roi2Goal": 2.5 if custom else None,
        "bid": 1.2 if custom else None,
        "cost": 12.34,
        "roi": 3.21,
        "payOrderCount": 5,
        "isRoomMaterial": False,
    }


def _build(rooms: list[dict], per_room: list[int], *, custom_every: int = 0):
    """返回 (task_map, {taskId: 是否控本追投})。"""
    task_map: dict[str, dict] = {}
    custom: dict[str, bool] = {}
    index = 0
    for room, count in zip(rooms, per_room):
        items = []
        for _ in range(count):
            is_custom = custom_every > 0 and index % custom_every == 0
            task = _task(index, custom=is_custom)
            items.append(task)
            custom[task["taskId"]] = is_custom
            index += 1
        task_map[room["advertiserId"]] = {
            "available": True,
            "items": items,
            "activeCount": count,
        }
    return task_map, custom


def _buttons(card: dict) -> list[dict]:
    found: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("tag") == "button":
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(card.get("body") or {})
    return found


def _actions(card: dict) -> list[dict]:
    return [button["behaviors"][0]["value"] for button in _buttons(card)]


# ---------------- 元素数悬崖 ----------------


def test_four_rooms_eleven_tasks_just_under_feishu_limit():
    """4 间房 + 11 条任务 = 191 元素（70 + 11×11）：飞书能收，但已超内部 190 预算，必须拆卡。"""
    rooms = [_room(i) for i in range(4)]
    task_map, _ = _build(rooms, [3, 3, 3, 2])

    single = CARD2.build_card(rooms, task_map)[0]
    assert CARD2.count_elements(single) == 191
    assert BUDGET < CARD2.count_elements(single) <= FEISHU_MAX_ELEMENTS

    cards = CARD2.build_cards(rooms, task_map)
    assert all(CARD2.count_elements(card) <= BUDGET for card in cards)


def test_four_rooms_twelve_tasks_exceed_feishu_limit_must_split():
    """4 间房 + 12 条任务 = 202 元素：单卡必被 11310 拒收，必须拆成多张。"""
    rooms = [_room(i) for i in range(4)]
    task_map, _ = _build(rooms, [3, 3, 3, 3])

    single = CARD2.build_card(rooms, task_map)[0]
    assert CARD2.count_elements(single) == 202
    assert CARD2.count_elements(single) > FEISHU_MAX_ELEMENTS

    cards = CARD2.build_cards(rooms, task_map)
    assert len(cards) >= 2
    assert all(CARD2.count_elements(card) <= BUDGET for card in cards)
    # 12 条任务 × 2 个按钮，一条都不能少
    assert sum(len(_buttons(card)) for card in cards) == 24


def test_warning_threshold_is_between_normal_and_budget():
    """预警线 150 必须落在「正常卡」和「拆卡线 190」之间，且真实可达。"""
    rooms = [_room(i) for i in range(4)]
    task_map, _ = _build(rooms, [2, 2, 2, 2])
    elements = CARD2.count_elements(CARD2.build_card(rooms, task_map)[0])

    assert WARN == 150
    assert WARN < elements <= BUDGET


# ---------------- 按钮 ----------------


def test_custom_task_renders_pause_only():
    """控本追投：只有「暂停」，没有「结束」。"""
    rooms = [_room(0)]
    task_map, custom = _build(rooms, [1])
    task_id = next(iter(custom))
    task_map[rooms[0]["advertiserId"]]["items"] = [_task(0, custom=True)]

    buttons = _buttons(CARD2.build_card(rooms, task_map)[0])
    assert [button["text"]["content"] for button in buttons] == ["暂停"]
    assert buttons[0]["type"] == "default"
    assert buttons[0]["behaviors"][0]["type"] == "callback"
    assert buttons[0]["behaviors"][0]["value"]["action"] == "pause"
    assert buttons[0]["behaviors"][0]["value"]["taskId"] == task_id


def test_normal_task_renders_pause_and_end():
    """普通追投：暂停（白底描边）+ 结束（红字红边），回调值带齐任务三件套。"""
    rooms = [_room(0)]
    task_map, custom = _build(rooms, [1])
    task_id = next(iter(custom))

    buttons = _buttons(CARD2.build_card(rooms, task_map)[0])
    assert [button["text"]["content"] for button in buttons] == ["暂停", "结束"]
    assert [button["type"] for button in buttons] == ["default", "danger"]
    for button in buttons:
        value = button["behaviors"][0]["value"]
        assert value["taskId"] == task_id
        assert value["advertiserId"] == rooms[0]["advertiserId"]
        assert value["adId"]
    assert [button["behaviors"][0]["value"]["action"] for button in buttons] == ["pause", "end"]


def test_split_cards_keep_one_button_set_per_task():
    """拆卡后每张：≤190 元素；每条任务恰好一个「暂停」；控本追投没有「结束」。"""
    rooms = [_room(i) for i in range(4)]
    task_map, custom = _build(rooms, [20, 20, 20, 20], custom_every=5)
    cards = CARD2.build_cards(rooms, task_map)

    assert len(cards) > 1
    seen_pause: list[str] = []
    for card in cards:
        assert CARD2.count_elements(card) <= BUDGET
        values = _actions(card)
        by_task: dict[str, set[str]] = {}
        for value in values:
            by_task.setdefault(value["taskId"], set()).add(value["action"])
        for task_id, actions in by_task.items():
            expected = {"pause"} if custom[task_id] else {"pause", "end"}
            assert actions == expected, f"任务 {task_id} 按钮异常：{actions}"
        assert sum(1 for value in values if value["action"] == "pause") == len(by_task)
        seen_pause.extend(value["taskId"] for value in values if value["action"] == "pause")

    # 80 条任务一条不丢、不重复
    assert sorted(seen_pause) == sorted(custom)


# ---------------- 头部总数 ----------------


def test_header_keeps_global_totals_after_split():
    """拆卡后每张头部仍显示全局「在播 2 / 共 4」，不是本卡里的数量。"""
    rooms = [_room(i, live=(i < 2)) for i in range(4)]
    task_map, _ = _build(rooms, [30, 30, 30, 30])
    cards = CARD2.build_cards(rooms, task_map)

    assert len(cards) > 1
    for card in cards:
        assert "在播 2 / 共 4 个直播间" in card["header"]["subtitle"]["content"]


def test_empty_board_still_builds_a_legal_card():
    cards = CARD2.build_cards([], {})
    assert len(cards) == 1
    assert CARD2.count_elements(cards[0]) <= BUDGET
    assert cards[0]["body"]["elements"]


# ---------------- 同类卡片：每日预算提醒 ----------------


def test_daily_report_card_within_same_budget():
    """每日预算提醒卡也纳入同一元素预算断言；元素数不随预算条数增长。"""
    card = daily_report_service.build_card(
        [
            {"label": "POP", "budget": 3000},
            {"label": "自营", "budget": None},
            {"label": "唯品", "budget": 1200},
        ]
    )
    elements = CARD2.count_elements(card)
    assert card["schema"] == "2.0"
    assert elements <= BUDGET
    assert elements < WARN

    buttons = _buttons(card)
    assert buttons and buttons[0]["behaviors"][0]["type"] == "open_url"

    many = daily_report_service.build_card(
        [{"label": f"渠道{i}", "budget": i * 100} for i in range(12)]
    )
    assert CARD2.count_elements(many) == elements


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
