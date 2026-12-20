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


def test_get_with_order_by_falls_back_to_empty_array(monkeypatch):
    """order_by 只允许 SDK 对象数组 + 空数组降级，不再试字符串形状。"""
    calls = []

    def fake_get(path, params, token, retries=1, ttl=None):
        calls.append(dict(params))
        if json.loads(params.get("order_by") or "[]"):
            return None, 'code=40000 order_by 参数错误 request_id=rid-order'
        return {"code": 0, "data": {"rows": [{"stat_cost": 1}]}}, ""

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    body, error, shape, sent = probe._get_with_order_by(
        "/x", {"advertiser_id": "1"}, "t", "stat_cost"
    )
    assert body is not None and error == ""
    assert shape == "empty_array"
    assert sent["order_by"] == "[]"
    assert len(calls) == 2


def test_b_alternatives_fall_back_to_local_session(monkeypatch):
    """没有固定 12-19 对照场次时，自动取本地场次并打印四种策略。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.models  # noqa: F401
    from app.db.base import Base
    from app.models.live_analysis import DimLiveRoomSession

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(
        DimLiveRoomSession(
            advertiser_id="1001",
            room_id="room-local",
            stat_date=date(2026, 12, 19),
            room_status="FINISH",
            room_title="秋冬年终狂欢季火热进行中",
            aweme_id="2458160859451767",
            room_start_at=datetime(2026, 12, 19, 11, 55, 31),
            room_end_at=datetime(2026, 12, 19, 16, 38, 39),
        )
    )
    db.commit()
    captured: dict = {}

    def fake_probe(
        advertiser_id, room_id, room_title, aweme_id, start_local, end_local, token, metrics=None
    ):
        captured.update(
            room_id=room_id,
            room_title=room_title,
            aweme_id=aweme_id,
            start_local=start_local,
            end_local=end_local,
            metrics=metrics,
        )
        return [
            {
                "strategy": "room_name",
                "dimensions": ["room_name"],
                "filters": [],
                "status": "zero",
                "code": 0,
                "rows": 1,
                "totals": {"stat_cost": 0},
                "requestId": "rid",
                "note": "",
            }
        ]

    monkeypatch.setattr(
        probe.svc,
        "room_metric_plan",
        lambda *a, **k: {
            "status": probe.svc.SourceStatus.OK,
            "selected": {"cost": {"field": "stat_cost", "unit": "3", "scale": 1.0, "topic": ""}},
        },
    )
    monkeypatch.setattr(probe.svc, "probe_room_metric_dimensions", fake_probe)
    out = probe._print_b_dimension_alternatives(db, "1001", None, "t")
    assert out["roomId"] == "room-local"
    assert out["strategies"][0]["strategy"] == "room_name"
    # 本地存 UTC，探针按北京时间打印窗口（+8h）
    assert captured["start_local"] == datetime(2026, 12, 19, 19, 55, 31)
    assert captured["end_local"] == datetime(2026, 12, 20, 0, 38, 39)
    assert captured["room_title"] == "秋冬年终狂欢季火热进行中"


def test_b_metrics_uses_declared_fields_and_no_data_period(monkeypatch):
    """B 探针按 SDK：顶层 room_id、不传 data_period、metrics 来自 config 声明。"""
    import app.services.live_analysis_service as svc

    svc._METRIC_PLAN_CACHE.clear()
    seen: list[dict] = []

    def fake_get(path, params, token, retries=1, ttl=None):
        if path == svc.ROOM_CONFIG_PATH:
            return {
                "code": 0,
                "data": {
                    "custom_config_datas": [
                        {
                            "data_topic": "OVERALL_ROI_LIVE_AWEME",
                            "metrics": [
                                {"field": "stat_cost_for_roi2", "unit": "3"},
                                {"field": "total_pay_order_gmv_for_roi2", "unit": "3"},
                                {"field": "total_prepay_and_pay_order_roi2", "unit": "0"},
                            ],
                        }
                    ]
                },
            }, ""
        seen.append(dict(params))
        return {
            "code": 0,
            "data": {
                "list": [
                    {
                        "stat_cost_for_roi2": 100.0,
                        "total_pay_order_gmv_for_roi2": 200.0,
                        "total_prepay_and_pay_order_roi2": 2.0,
                    }
                ]
            },
        }, ""

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    out = probe._print_b_metrics(
        None,
        "1001",
        [
            {
                "room_id": "r-1",
                "day": date(2026, 12, 19),
                "status": "FINISH",
                "start_time": "2026-12-19 20:00:00",
                "end_time": "2026-12-19 23:00:00",
            }
        ],
        "t",
    )
    assert out["nonzero"] == 1
    assert out["details"][0]["cost"] == 100.0
    assert len(seen) == 1
    assert seen[0]["room_id"] == "r-1"
    assert "data_period" not in seen[0]
    assert json.loads(seen[0]["metrics"]) == [
        "stat_cost_for_roi2",
        "total_pay_order_gmv_for_roi2",
        "total_prepay_and_pay_order_roi2",
    ]


def test_b_aweme_control_sends_only_aweme_fields(monkeypatch):
    """单 topic 对照：只发 AWEME 声明内的 stat_cost/gmv/roi，仍不传 data_period。"""
    import app.services.live_analysis_service as svc

    svc._METRIC_PLAN_CACHE.clear()
    seen: list[dict] = []

    def fake_get(path, params, token, retries=1, ttl=None):
        if path == svc.ROOM_CONFIG_PATH:
            return {
                "code": 0,
                "data": {
                    "custom_config_datas": [
                        {
                            "data_topic": "OVERALL_ROI_LIVE_AWEME",
                            "metrics": [
                                {"field": "stat_cost", "unit": "3"},
                                {"field": "stat_cost_for_roi2", "unit": "3"},
                                {"field": "total_pay_order_gmv_for_roi2", "unit": "3"},
                                {"field": "total_prepay_and_pay_order_roi2", "unit": "0"},
                            ],
                        }
                    ]
                },
            }, ""
        seen.append(dict(params))
        fields = json.loads(params["metrics"])
        return {
            "code": 0,
            "message": "OK",
            "request_id": f"rid-{fields[0]}",
            "data": {"list": [{"room_id": params["room_id"], **{f: 7.0 for f in fields}}]},
        }, ""

    monkeypatch.setattr(probe.material_board_service, "_get", fake_get)
    out = probe._print_b_metrics(
        None,
        "1001",
        [
            {
                "room_id": "r-1",
                "day": date(2026, 12, 19),
                "status": "FINISH",
                "start_time": "2026-12-19 20:00:00",
                "end_time": "2026-12-19 23:00:00",
            }
        ],
        "t",
    )
    # 第一枪跨 topic 混选，第二枪 AWEME 单 topic 对照
    assert len(seen) == 2
    assert json.loads(seen[0]["metrics"])[0] == "stat_cost_for_roi2"
    assert json.loads(seen[1]["metrics"]) == [
        "stat_cost",
        "total_pay_order_gmv_for_roi2",
        "total_prepay_and_pay_order_roi2",
    ]
    assert all("data_period" not in item for item in seen)
    assert all(item["room_id"] == "r-1" for item in seen)
    assert out["control"][0]["aweme"]["requestId"] == "rid-stat_cost"
    assert out["control"][0]["aweme"]["cost"] == 7.0


def test_fetch_today_room_config_backs_off_on_40100(monkeypatch):
    """40100 只退避重试，不当作参数错误。"""
    calls: list[str] = []
    sleeps: list[float] = []

    def fake_config(advertiser_id, token):
        calls.append(advertiser_id)
        if len(calls) == 1:
            return {
                "status": "error",
                "message": "40100 系统请求频率超限 request_id=rid-40100",
                "platformCode": 40100,
                "requestId": "rid-40100",
                "rateLimited": True,
                "topics": {},
                "params": {},
                "raw": "",
            }
        return {
            "status": "ok",
            "message": "",
            "platformCode": 0,
            "requestId": "rid-ok",
            "rateLimited": False,
            "topics": {},
            "params": {"advertiser_id": advertiser_id},
            "raw": "{}",
        }

    monkeypatch.setattr(
        probe.live_audience_service.today_live_service,
        "fetch_room_report_config",
        fake_config,
    )
    monkeypatch.setattr(probe.time, "sleep", lambda seconds: sleeps.append(seconds))
    config = probe._fetch_today_room_config("1001", "t")
    assert len(calls) == 2
    assert sleeps == [probe.RATE_LIMIT_BACKOFF_SECONDS]
    assert config["requestId"] == "rid-ok"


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
        "bDetails": [
            {
                "classification": "zero_cost",
                "roomId": "r-1",
                "start": "2026-12-19 20:00:00",
                "end": "2026-12-19 23:00:00",
                "cost": None,
                "gmv": None,
                "roi": None,
            }
        ],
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
        "roomReport": {"topics": []},
        "reportLiveEmpty": True,
        "liveStatCost": None,
        "history": {"supported": True, "probes": []},
    }
    probe._print_conclusion([item])
    text = capsys.readouterr().out
    assert "§9.5.4" in text
    assert "维度不支持" in text
    assert "含 room_id 维度的 topic：OVERALL_ROI_LIVE_AWEME" in text
    assert "该接口今日无返回" in text
    # 不出现「字段错误」这类没有证据的推断
    assert "字段选错" not in text
