"""探针脚本的离线用例：不发真实请求，只验证参数形状/声明解析/结论输入。

探针是运行机排障工具，改坏了用户就跑不出证据，所以把关键分支固定下来。
"""
from __future__ import annotations

import importlib.util
import json
from datetime import date, datetime
from pathlib import Path

import pytest

PROBE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "probe_live_analysis.py"
_spec = importlib.util.spec_from_file_location("probe_live_analysis", PROBE_PATH)
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def test_compact_decl_parses_list_and_dict_shapes():
    node = {
        "dimensions": [{"field": "room_id", "name": "直播间ID"}],
        "metrics": [
            {"field": "stat_cost", "name": "消耗", "unit": "元"},
            {"field": "total_pay_order_gmv_for_roi2"},
        ],
        "query_limit": {"max_metrics": 10},
        "filter_config": {"range_values": [{"x": 1}]},
    }
    compact = probe._compact_decl(node)
    assert compact["dimensions"] == [{"field": "room_id", "name": "直播间ID"}]
    assert compact["metrics"][0] == {
        "field": "stat_cost",
        "name": "消耗",
        "unit": "元",
    }
    assert compact["metrics"][1]["unit"] == ""
    # 只取声明，不把 filter_config.range_values 带进输出
    assert "filter_config" not in json.dumps(compact, ensure_ascii=False)

    dict_node = {"dimensions": {"room_id": {"name": "直播间ID"}}, "metrics": {"stat_cost": {}}}
    dict_compact = probe._compact_decl(dict_node)
    assert [item["field"] for item in dict_compact["dimensions"]] == ["room_id"]
    assert [item["field"] for item in dict_compact["metrics"]] == ["stat_cost"]


def test_walk_topic_nodes_finds_nested_topics():
    body = {
        "data": {
            "data_topics": [
                {"data_topic": "ROOM_FLOW_PERFORMANCE", "metrics": [{"field": "stat_cost"}]}
            ]
        }
    }
    found = dict(probe._walk_topic_nodes(body))
    assert "ROOM_FLOW_PERFORMANCE" in found


def test_get_with_order_by_falls_back_to_string_shape(monkeypatch):
    calls = []

    def fake_get(path, params, token, retries=1, ttl=None):
        calls.append(dict(params))
        if isinstance(params.get("order_by"), str) and params["order_by"].startswith("["):
            return None, 'code=400153 order_by: parameter "order_by" is required, but missing'
        return {"code": 0, "data": {"rows": [{"stat_cost": 1}]}}, ""

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    body, error, shape, sent = probe._get_with_order_by(
        "/x", {"advertiser_id": "1"}, "t", "stat_cost"
    )
    assert body is not None and error == ""
    assert shape == "字段名字符串"
    assert sent["order_by"] == "stat_cost"
    assert len(calls) == 2


def test_today_room_report_uses_declared_metrics_and_order_by(monkeypatch):
    sent_data_params = []

    def fake_get(path, params, token, retries=1, ttl=None):
        if path == probe.TODAY_ROOM_CONFIG_PATH:
            return (
                {
                    "code": 0,
                    "data": {
                        "data_topics": [
                            {
                                "data_topic": "ROOM_FLOW_PERFORMANCE",
                                "dimensions": [{"field": "room_id", "name": "直播间ID"}],
                                "metrics": [
                                    {"field": "stat_cost", "name": "消耗", "unit": "元"}
                                ],
                                "query_limit": {"max_metrics": 10},
                                "filter_config": {"range_values": [{"a": 1}]},
                            }
                        ]
                    },
                },
                "",
            )
        sent_data_params.append(dict(params))
        if params.get("order_by", "").startswith("["):
            return None, 'code=40000 order_by: parameter "order_by" is required, but missing'
        return {"code": 0, "data": {"rows": [{"stat_cost": 12.3}]}}, ""

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    out = probe._print_today_room_report("1001", "room-1", "t", date(2026, 12, 20))

    assert out["declared"]["ROOM_FLOW_PERFORMANCE"]["dimensions"][0]["field"] == "room_id"
    assert out["available"] is True
    assert out["field"] == "stat_cost"
    # 每个 topic 两次调用：数组对象被拒 → 字段名字符串被接受
    # metrics 只保留 config 声明里存在的（ROOM_PRODUCT_LIST 无声明则退回候选清单）
    flow = [item for item in sent_data_params if item["data_topic"] == "ROOM_FLOW_PERFORMANCE"]
    assert len(flow) == 2
    assert flow[0]["order_by"].startswith("[")
    assert flow[-1]["order_by"] == "stat_cost"
    assert json.loads(flow[-1]["metrics"]) == ["stat_cost"]
    assert flow[-1]["page"] == 1
    assert flow[-1]["page_size"] == 10
    assert out["topics"][0]["orderByShape"] == "字段名字符串"


def test_b_data_period_variants_reports_three_periods(monkeypatch):
    seen = []

    def fake_get(path, params, token, retries=1, ttl=None):
        seen.append(params.get("data_period"))
        if params.get("data_period") == "UNI_DATA":
            return None, "code=400153 data_period invalid"
        cost = 100.0 if params.get("data_period") == "ALL_DATA" else 0.0
        return (
            {
                "code": 0,
                "data": {
                    "list": [
                        {
                            "stat_cost_for_roi2": cost,
                            "total_pay_order_gmv_for_roi2": cost * 2,
                            "total_prepay_and_pay_order_roi2": 2.0 if cost else 0.0,
                        }
                    ]
                },
            },
            "",
        )

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    target = {
        "room_id": probe.B_DATA_PERIOD_TARGET_ROOM,
        "day": date(2026, 12, 19),
        "start_time": "2026-12-19 20:00:00",
        "end_time": "2026-12-19 23:00:00",
    }
    out = probe._print_b_data_period_variants(None, "1001", target, "t")
    assert seen == ["ALL_DATA", "OVER_ALL_DATA", "UNI_DATA"]
    by_period = {row["dataPeriod"]: row for row in out["results"]}
    assert by_period["ALL_DATA"]["accepted"] is True
    assert by_period["ALL_DATA"]["cost"] == 100.0
    assert by_period["OVER_ALL_DATA"]["rows"] == 1
    assert by_period["UNI_DATA"]["accepted"] is False
    assert "400153" in by_period["UNI_DATA"]["message"]


def test_uni_config_marks_room_topics_and_keeps_rejected_topics(monkeypatch):
    def fake_get(path, params, token, retries=1, ttl=None):
        topic = json.loads(params["data_topics"])[0]
        if topic == "OVERALL_ROI_LIVE_AWEME":
            return (
                {
                    "code": 0,
                    "data": {
                        "data_topics": [
                            {
                                "data_topic": topic,
                                "dimensions": [{"field": "room_id", "name": "直播间ID"}],
                                "metrics": [
                                    {"field": "stat_cost_for_overall_roi2", "unit": "元"}
                                ],
                                "query_limit": {"max_metrics": 20},
                            }
                        ]
                    },
                },
                "",
            )
        if topic == "OVERALL_ROI_PRODUCT_PRODUCT":
            return None, "code=40002 advertiser does not have permission"
        return {"code": 0, "data": {"data_topics": [{"data_topic": topic, "metrics": []}]}}, ""

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    out = probe._print_uni_promotion_config("1001", "t")
    assert out["roomTopics"] == ["OVERALL_ROI_LIVE_AWEME"]
    rejected = next(item for item in out["topics"] if item["topic"] == "OVERALL_ROI_PRODUCT_PRODUCT")
    # 被拒的 topic 保留原文，不当成「不支持 room 维度」
    assert "40002" in rejected["message"]
    assert rejected["hasRoomId"] is False


def test_uni_room_dimension_probe_uses_declared_room_topic(monkeypatch):
    sent = {}

    def fake_get(path, params, token, retries=1, ttl=None):
        sent.update(params)
        return (
            {
                "code": 0,
                "data": {"rows": [{"room_id": "r-1", "stat_cost_for_overall_roi2": 88.5}]},
            },
            "",
        )

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    config = {
        "roomTopics": ["OVERALL_ROI_LIVE_AWEME"],
        "topics": [
            {
                "topic": "OVERALL_ROI_LIVE_AWEME",
                "dimensions": [{"field": "room_id"}],
                "metrics": [{"field": "stat_cost_for_overall_roi2", "unit": "元"}],
            }
        ],
    }
    target = {
        "room_id": "r-1",
        "day": date(2026, 12, 19),
        "start_time": "2026-12-19 20:00:00",
        "end_time": "2026-12-19 23:00:00",
    }
    out = probe._print_uni_room_dimension_probe("1001", "t", config, target)
    assert json.loads(sent["dimensions"]) == ["room_id"]
    assert sent["data_period"] == probe.settings.report_data_period
    assert "order_by" in sent
    assert out["available"] is True
    assert out["cost"] == 88.5
    assert out["costField"] == "stat_cost_for_overall_roi2"

    # 没有 room 维度时不发请求，只打印允许的 dimensions
    called = []
    monkeypatch.setattr(
        probe.material_board_service, "_get", lambda *a, **k: called.append(1) or ({}, "")
    )
    out2 = probe._print_uni_room_dimension_probe(
        "1001", "t", {"roomTopics": [], "topics": []}, target
    )
    assert out2["available"] is False
    assert called == []


def test_no_zero_inference_in_conclusion_text(monkeypatch, capsys):
    """结论必须按证据写：三档 data_period 与 room 维度结果都要出现。"""
    item = {
        "advertiserId": "1001",
        "name": "账户一",
        "todayRooms": [{"room_id": "r-1"}],
        "bRooms": 32,
        "bNoRows": 0,
        "bZeroCost": 32,
        "bNonzero": 0,
        "bCost": None,
        "bDetails": [],
        "uniConfig": {
            "code": 0,
            "message": "",
            "topics": [
                {
                    "topic": "OVERALL_ROI_LIVE_AWEME",
                    "dimensions": [{"field": "room_id"}],
                    "metrics": [{"field": "stat_cost_for_overall_roi2", "unit": "元"}],
                }
            ],
            "roomTopics": ["OVERALL_ROI_LIVE_AWEME"],
        },
        "uniRoomProbe": {
            "available": False,
            "topic": "OVERALL_ROI_LIVE_AWEME",
            "code": 0,
            "message": "",
            "rows": 1,
            "allowedDimensions": ["room_id"],
        },
        "bDataPeriod": {
            "roomId": probe.B_DATA_PERIOD_TARGET_ROOM,
            "localCost": 2664.59,
            "results": [
                {"dataPeriod": "ALL_DATA", "accepted": True, "code": 0, "rows": 1, "cost": 0.0},
                {"dataPeriod": "OVER_ALL_DATA", "accepted": True, "code": 0, "rows": 1, "cost": 0.0},
                {"dataPeriod": "UNI_DATA", "accepted": False, "code": 400153, "rows": 0, "cost": None},
            ],
        },
        "roomReport": {"topics": []},
        "reportLiveEmpty": True,
        "liveStatCost": None,
        "history": {"supported": True, "probes": []},
    }
    probe._print_conclusion([item])
    text = capsys.readouterr().out
    assert "data_period 三档" in text
    assert "ALL_DATA" in text and "UNI_DATA" in text
    assert "2664.59" in text
    assert "含 room_id 维度的 topic：OVERALL_ROI_LIVE_AWEME" in text
    assert "该接口今日无返回" in text
    # 不出现「字段错误」这类没有证据的推断
    assert "字段选错" not in text
