"""场次画像 P0：当日场次 × 商品 + 直播间人群（CITY/GENDER/AGE × ENTER/PAY）。

覆盖：
- 商品唯一键（advertiser+room+date+product）幂等 upsert，重复拉取不重复建行；
- 历史场次商品维度 unavailable（product_list 无 date_time），不写 0、不当空列表；
- 人群三档维度落库 + 占比按同维度同事件现算；
- 列表只读库拿 productCount / audienceAvailable，不额外打接口；
- 四要素绑定率保持严格全命中，商品覆盖单列 productCoverage；
- 平台失败保留 code / request_id，状态降级为 error。
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.clock import utcnow
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.advertising import Advertiser
from app.models.live_analysis import DimLiveRoomSession, FactLiveRoomAudience, FactLiveSessionProduct
from app.services import live_analysis_service, live_audience_service, m0_service


def _bj_today() -> date:
    return (utcnow() + timedelta(hours=8)).date()


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    session.add(Advertiser(advertiser_id="A", name="账户A"))
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _session(db, *, day: date | None = None, minutes: int = 30, room_id: str = "room-1") -> DimLiveRoomSession:
    day = day or _bj_today()
    start_local = datetime.combine(day, datetime.min.time()).replace(hour=14)
    row = DimLiveRoomSession(
        advertiser_id="A",
        room_id=room_id,
        room_start_at=start_local - timedelta(hours=8),
        room_end_at=start_local - timedelta(hours=8) + timedelta(minutes=minutes),
        stat_date=day,
        room_status="FINISH",
        start_basis="platform",
    )
    db.add(row)
    db.commit()
    return row


def _product_rows() -> list[dict]:
    return [
        {
            "product_id": "3600000000001",
            "title": "测试商品A",
            "img_url": "https://p3.douyinpic.com/p1.png",
            "live_cost_per_product": 12.5,
            "luban_live_pay_order_gmv": 100.0,
            "live_pay_order_gmv_alias": 300.0,
            "luban_live_pay_order_count": 2,
            "live_pay_order_roi_per_product": 8.0,
            "live_product_price": 49.9,
            "live_product_explain_cnt": 3,
            "live_product_bind_time": "2026-12-20 14:05:00",
            "explain_status": "HASEXPLAIN",
        },
        {
            "productId": "3600000000002",
            "title": "测试商品B",
            "live_cost_per_product": 0.0,
            "luban_live_pay_order_gmv": 0.0,
        },
    ]


def _patch_products(monkeypatch, rows=None, error: str = ""):
    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        if error:
            return None, error
        return (
            {"code": 0, "data": {"product_list": rows if rows is not None else _product_rows(), "page_info": {"total_page": 1}}},
            "",
        )

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    monkeypatch.setattr(live_audience_service, "resolve_access_token", lambda db: "token")


def test_products_upsert_is_idempotent_by_unique_key(db, monkeypatch):
    session = _session(db)
    _patch_products(monkeypatch)
    first = live_audience_service.sync_session_products(db, session, "token")
    second = live_audience_service.sync_session_products(db, session, "token")
    assert first["status"] == "ok" and first["rows"] == 2
    assert second["rows"] == 2
    total = db.scalar(select(func.count()).select_from(FactLiveSessionProduct))
    assert total == 2  # 唯一键 (advertiser, room, date, product) 生效
    row = db.scalars(
        select(FactLiveSessionProduct).where(FactLiveSessionProduct.product_id == "3600000000001")
    ).one()
    assert row.cost == 12.5
    # 营销 GMV 与累积 GMV 分列，不能相加或互相覆盖
    assert row.gmv == 100.0 and row.gmv_alias == 300.0
    assert row.roi == 8.0
    assert row.explain_count == 3
    assert row.bind_time == "2026-12-20 14:05:00"
    assert row.unit == "unknown"  # 官方未标单位，原值落库不换算
    assert session.products_status == "ok"


def test_history_session_products_probe_once_then_unavailable(db, monkeypatch):
    """历史场次按用户要求「试一次并记录是否返回」，之后不再重复打平台。"""
    session = _session(db, day=_bj_today() - timedelta(days=3))
    calls = {"n": 0}

    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        calls["n"] += 1
        return {"code": 0, "data": {"product_list": [], "page_info": {"total_page": 1}}}, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    first = live_audience_service.sync_session_products(db, session, "token")
    assert first["status"] == "unavailable"
    assert calls["n"] == 1  # 只探测一次
    assert session.products_status == "unavailable"
    assert "已实测一次" in session.products_note
    payload = live_audience_service.products_payload(db, session)
    assert payload["available"] is False and payload["unavailable"] is True
    assert payload["items"] == []
    assert db.scalar(select(func.count()).select_from(FactLiveSessionProduct)) == 0

    # 第二次直接按结论复用，不再打平台
    second = live_audience_service.sync_session_products(db, session, "token")
    assert second["status"] == "unavailable"
    assert calls["n"] == 1


def test_history_session_products_ok_when_platform_returns_rows(db, monkeypatch):
    """实测例外：历史 room_id 若真返回商品，按实测入库并记录说明，不当成 unavailable。"""
    session = _session(db, day=_bj_today() - timedelta(days=3))
    _patch_products(monkeypatch)
    result = live_audience_service.sync_session_products(db, session, "token")
    assert result["status"] == "ok" and result["rows"] == 2
    payload = live_audience_service.products_payload(db, session)
    assert payload["available"] is True
    assert "实测可返回" in payload["note"]


def test_audience_dimensions_and_shares(db, monkeypatch):
    session = _session(db)
    calls: list[tuple[str, str]] = []

    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        dimension = json.loads(params["dimension"])[0]  # 平台接受数组形状
        event = params["action_event"]
        calls.append((dimension, event))
        if dimension == "CITY":
            rows = (
                [{"city_name": "上海", "value": 60}, {"city_name": "北京", "value": 40}]
                if event == "ENTER"
                else [{"city_name": "上海", "value": 3}]
            )
        elif dimension == "GENDER":
            rows = [{"gender_type": "FEMALE", "value": 70}, {"gender_type": "MALE", "value": 30}]
        else:
            rows = [{"age_type": "18-23", "value": 50}, {"age_type": "24-30", "value": 50}]
        return {"code": 0, "data": {dimension.lower(): rows}}, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    monkeypatch.setattr(live_audience_service, "resolve_access_token", lambda db: "token")
    result = live_audience_service.sync_session_audience(db, session, "token")
    assert result["status"] == "ok"
    # CITY/GENDER/AGE × ENTER/PAY 六次调用，顺序固定
    assert calls == [
        ("CITY", "ENTER"),
        ("CITY", "PAY"),
        ("GENDER", "ENTER"),
        ("GENDER", "PAY"),
        ("AGE", "ENTER"),
        ("AGE", "PAY"),
    ]
    payload = live_audience_service.audience_payload(db, session)
    assert payload["available"] is True
    shanghai = next(item for item in payload["city"] if item["label"] == "上海")
    assert shanghai["enter"] == 60 and shanghai["enterShare"] == 0.6
    assert shanghai["pay"] == 3 and shanghai["payShare"] == 1.0
    beijing = next(item for item in payload["city"] if item["label"] == "北京")
    assert beijing["enterShare"] == 0.4 and beijing["pay"] is None
    assert payload["totals"]["city"]["enter"] == 100
    assert db.scalar(select(func.count()).select_from(FactLiveRoomAudience)) == 11


def test_audience_failure_keeps_platform_text(db, monkeypatch):
    session = _session(db)
    monkeypatch.setattr(
        live_audience_service.material_board_service,
        "_get",
        lambda *a, **k: (None, "code=40000 下游依赖服务相关错误 request_id=rid-a"),
    )
    monkeypatch.setattr(live_audience_service, "resolve_access_token", lambda db: "token")
    result = live_audience_service.sync_session_audience(db, session, "token")
    assert result["status"] == "error"
    assert "40000" in result["message"] and "rid-a" in result["message"]
    assert "未再尝试其他形状" in result["message"]
    assert session.audience_status == "error"
    payload = live_audience_service.audience_payload(db, session)
    assert payload["available"] is False and "40000" in payload["message"]


def test_audience_dimension_shape_json_array_first(db, monkeypatch):
    """运行机实测：dimension=["CITY"] 被接受；数组形状必须第一位直接命中，不再先打标量。"""
    session = _session(db)
    seen: list[dict] = []

    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        seen.append(dict(params))
        value = params.get("dimension")
        if isinstance(value, str) and value.startswith("["):
            return {"code": 0, "data": {"city": [{"city_name": "上海", "value": 10}]}}, ""
        return (
            None,
            'code=40000 dimensions: error unmarshaling parameter "dimension" '
            "request_id=20261220190223052C3055CF82C61A25C6",
        )

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    monkeypatch.setattr(live_audience_service, "resolve_access_token", lambda db: "token")
    result = live_audience_service.sync_session_audience(db, session, "token")
    assert result["status"] == "ok"
    assert result["dimensionShape"] == "dimension_json_array"
    # 第一条就是数组形状，没有一次被拒的标量请求
    assert seen[0]["dimension"] == '["CITY"]'
    assert all(
        str(item.get("dimension") or "").startswith("[") for item in seen
    )
    payload = live_audience_service.audience_payload(db, session)
    assert payload["available"] is True


def test_probe_audience_shapes_sdk_first_and_one_fallback(db, monkeypatch):
    """探针只打 SDK 数组形状 + 一种标量降级，降级失败原因要记录。"""
    session = _session(db)

    def fake_get(path, params, token, retries=0, max_wait=None, ttl=None):
        value = params.get("dimension")
        if isinstance(value, str) and value.startswith("["):
            return {"code": 0, "data": {"city": [{"city_name": "上海", "value": 1}]}}, ""
        return (
            None,
            'code=40000 dimensions: error unmarshaling parameter "dimension" '
            "request_id=rid-shape",
        )

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    attempts = live_audience_service.probe_audience_shapes("A", session.room_id, "token")
    assert [item["shape"] for item in attempts] == [
        "dimension_json_array",
        "dimension_scalar",
    ]
    assert attempts[0]["accepted"] is True and attempts[0]["fallback"] is False
    assert attempts[1]["accepted"] is False and attempts[1]["fallback"] is True
    assert attempts[1]["code"] == 40000
    assert attempts[1]["requestId"] == "rid-shape"
    assert "非 SDK 形状" in attempts[1]["fallbackReason"]


def test_products_empty_is_not_zero_cost(db, monkeypatch):
    session = _session(db)
    _patch_products(monkeypatch, rows=[])
    result = live_audience_service.sync_session_products(db, session, "token")
    assert result["status"] == "empty"
    payload = live_audience_service.products_payload(db, session)
    assert payload["available"] is False
    assert payload["count"] == 0
    # 没有商品行 ≠ 商品消耗 0：页面必须展示 unavailable
    assert payload["unavailable"] is True


def test_product_list_always_sends_fields_once(db, monkeypatch):
    """运行机实测 fields 必填：同步只带 fields 打一次，不再去掉 fields 重试。"""
    session = _session(db)
    variants: list[bool] = []

    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        variants.append("fields" in params)
        return {"code": 0, "data": {"product_list": _product_rows(), "page_info": {"total_page": 1}}}, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    result = live_audience_service.sync_session_products(db, session, "token")
    assert variants == [True]
    assert result["status"] == "ok" and result["rows"] == 2
    payload = live_audience_service.products_payload(db, session)
    assert payload["available"] is True


def test_products_empty_after_finish_says_live_only(db, monkeypatch):
    """已结束场次 0 行：要写「仅直播中可采」，不能显示成 0 个商品。"""
    session = _session(db)  # _session 默认 room_status=FINISH
    _patch_products(monkeypatch, rows=[])
    result = live_audience_service.sync_session_products(db, session, "token")
    assert result["status"] == "empty"
    assert "仅直播中可采" in result["message"]
    assert "0 个商品" not in result["message"]
    payload = live_audience_service.products_payload(db, session)
    assert payload["available"] is False
    assert "仅直播中可采" in payload["message"]


def test_probe_product_list_uses_sdk_fields_and_page(db, monkeypatch):
    """product_list 探针只打 SDK 形状：fields 必填 + page/page_size，不再试不带 fields。"""
    session = _session(db)
    calls: list[dict] = []

    def fake_get(path, params, token, retries=0, max_wait=None, ttl=None):
        calls.append(dict(params))
        return {
            "code": 0,
            "data": {"product_list": _product_rows(), "page_info": {"total_page": 1}},
        }, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    probe = live_audience_service.probe_product_list("A", session.room_id, "token")
    assert len(calls) == 1
    assert "fields" in calls[0]
    assert calls[0]["page"] == 1 and calls[0]["page_size"] == 100
    assert [item["variant"] for item in probe] == ["sdk_fields_page"]
    assert probe[0]["count"] == 2 and probe[0]["code"] == 0


def test_finished_session_keeps_last_products_snapshot(db, monkeypatch):
    """下播后平台返回 0 行时，保留直播中最后一次商品快照，不改状态为 empty。"""
    session = _session(db)
    _patch_products(monkeypatch)
    first = live_audience_service.sync_session_products(db, session, "token")
    assert first["rows"] == 2
    calls: list[dict] = []

    def fake_empty(path, params, token, retries=1, max_wait=None, ttl=None):
        calls.append(dict(params))
        return {"code": 0, "data": {"product_list": []}}, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_empty)
    again = live_audience_service.sync_session_products(db, session, "token")
    assert calls == []  # 下播后不再打平台
    assert again["retained"] is True and again["status"] == "ok"
    assert session.products_status == "ok"
    assert live_audience_service.products_payload(db, session)["count"] == 2


def test_finished_session_keeps_last_audience_snapshot(db, monkeypatch):
    """下播后保留最后一次人群快照，不因 0 行把 ok 改成 empty。"""
    session = _session(db)
    db.add(
        FactLiveRoomAudience(
            advertiser_id="A",
            room_id=session.room_id,
            stat_date=session.stat_date,
            dimension="CITY",
            action_event="ENTER",
            value_label="上海",
            value_count=10,
            captured_at=utcnow(),
        )
    )
    db.commit()

    def fake_get(*args, **kwargs):  # 下播后不应再被调用
        raise AssertionError("下播场次不应再请求 room/user")

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    result = live_audience_service.sync_session_audience(db, session, "token")
    assert result["retained"] is True and result["status"] == "ok"
    assert session.audience_status == "ok"
    assert live_audience_service.audience_payload(db, session)["available"] is True


def test_audience_empty_says_not_zero_people(db, monkeypatch):
    """room/user 返回 0 行时标 empty，文案不能写成 0 人。"""
    session = _session(db)

    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        return {"code": 0, "data": {}}, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    result = live_audience_service.sync_session_audience(db, session, "token")
    assert result["status"] == "empty"
    assert "不计为 0 人" in result["message"]
    payload = live_audience_service.audience_payload(db, session)
    assert payload["available"] is False
    assert "不计为 0 人" in payload["message"]


def test_probe_room_metric_dimensions_uses_declared_dims(monkeypatch):
    """B 替代路径：只用 config 声明里存在的维度（room_name/anchor_show_id/日/小时）。"""
    calls: list[dict] = []

    def fake_get(path, params, token, retries=1, max_wait=None, ttl=None):
        calls.append(dict(params))
        filters = json.loads(params.get("filters") or "[]")
        if filters and filters[0].get("field") == "room_name":
            return {"code": 0, "data": {"rows": [{"metrics": {"stat_cost": "2664.59"}}]}}, ""
        return {"code": 0, "data": {"rows": []}}, ""

    monkeypatch.setattr(live_analysis_service.material_board_service, "_get", fake_get)
    results = live_analysis_service.probe_room_metric_dimensions(
        "A",
        "7720982503498435362",
        "秋冬年终狂欢季火热进行中",
        "2458160859451767",
        datetime(2026, 12, 19, 10, 0),
        datetime(2026, 12, 19, 14, 0),
        "token",
        metrics=["stat_cost"],
    )
    assert [item["strategy"] for item in results] == [
        "room_name",
        "anchor_show_id",
        "stat_time_day",
        "range_stat_time_hour",
    ]
    assert results[0]["status"] == "nonzero"
    assert results[0]["totals"]["stat_cost"] == 2664.59
    assert all("room_id" not in item["dimensions"] for item in results)
    assert calls and all(item["data_topic"] == "OVERALL_ROI_LIVE_AWEME" for item in calls)
    # data/get 的 order_by 必填：探针必须带对象数组，否则四种策略都会先被 40000 拒
    assert all(json.loads(item["order_by"])[0]["field"] == "stat_cost" for item in calls)


def test_fetch_room_report_config_maps_board_topic_aliases(monkeypatch):
    """运行机 config 返回 board_* 别名，声明要归一到 SDK 的 ROOM_* 枚举。"""

    def fake_get(path, params, token, retries=1, ttl=None):
        return {
            "code": 0,
            "message": "OK",
            "request_id": "rid-config",
            "data": {
                "custom_config_datas": [
                    {
                        "data_topic": "board_traffic_source",
                        "dimensions": [{"field": "room_id"}],
                        "metrics": [{"field": "stat_cost", "unit": 3}],
                    },
                    {
                        "data_topic": "board_product_list",
                        "dimensions": [{"field": "product_id"}],
                        "metrics": [{"field": "live_cost_per_product", "unit": 3}],
                    },
                ]
            },
        }, ""

    monkeypatch.setattr(
        live_audience_service.today_live_service.material_board_service,
        "_get",
        fake_get,
    )
    config = live_audience_service.today_live_service.fetch_room_report_config("A", "t")
    assert set(config["topics"]) == {"ROOM_FLOW_PERFORMANCE", "ROOM_PRODUCT_LIST"}
    assert config["topics"]["ROOM_FLOW_PERFORMANCE"]["platformTopic"] == "board_traffic_source"
    assert config["topics"]["ROOM_PRODUCT_LIST"]["platformTopic"] == "board_product_list"
    assert config["requestId"] == "rid-config"


def test_probe_room_board_uses_sdk_params(monkeypatch):
    """大屏探针：config 声明维度/指标 + SDK order_by；不再带顶层 room_id。"""
    calls: list[dict] = []

    def fake_get(path, params, token, retries=0, max_wait=None, ttl=None):
        calls.append({"path": path, **params})
        if path == live_audience_service.today_live_service.REPORT_CONFIG_PATH:
            return {
                "code": 0,
                "data": {
                    "custom_config_datas": [
                        {
                            "data_topic": "ROOM_FLOW_PERFORMANCE",
                            "dimensions": [{"field": "room_id"}],
                            "metrics": [
                                {"field": "stat_cost", "unit": "3"},
                                {"field": "total_live_pay_order_gmv_flow_ecom", "unit": "3"},
                            ],
                        },
                        {
                            "data_topic": "ROOM_PRODUCT_LIST",
                            "dimensions": [{"field": "product_id"}, {"field": "room_id"}],
                            "metrics": [
                                {"field": "live_cost_per_product", "unit": "3"},
                                {"field": "luban_live_pay_order_gmv", "unit": "3"},
                            ],
                        },
                    ]
                },
            }, ""
        assert json.loads(params["filters"]) == []
        assert json.loads(params["order_by"])[0]["type"] == 2
        return {"code": 0, "data": {"rows": [{"product_id": "1"}]}}, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    results = live_audience_service.probe_room_board(
        "A", "7721255606186855208", "token", "2026-12-20 13:36:25", "2026-12-20 18:42:14"
    )
    # 两个 topic 各打一次 SDK 形状（首枪被接受，不再降级）
    assert len(results) == 2
    assert {item["dataTopic"] for item in results} == {
        "ROOM_FLOW_PERFORMANCE",
        "ROOM_PRODUCT_LIST",
    }
    assert all(item["accepted"] and item["orderByShape"] == "sdk_object" for item in results)
    assert all(item["configStatus"] == SourceStatus.OK for item in results)
    assert all(item["configParams"].get("data_topics") for item in results)
    assert all(item["configRaw"] for item in results)
    data_calls = [item for item in calls if item["path"] == live_audience_service.REPORT_DATA_PATH]
    assert all("room_id" not in item for item in data_calls)
    assert all(item["page_size"] == 100 for item in data_calls)
    product = next(item for item in data_calls if item["data_topic"] == "ROOM_PRODUCT_LIST")
    assert "room_id" not in json.loads(product["dimensions"])
    flow = next(item for item in data_calls if item["data_topic"] == "ROOM_FLOW_PERFORMANCE")
    assert json.loads(flow["dimensions"]) == ["room_id"]


def test_probe_audience_shapes_reads_log_id_and_sample(monkeypatch):
    """成功响应用 log_id 兜底 request_id，并在有行时带 sample。"""

    def fake_get(path, params, token, retries=1, ttl=None):
        return {
            "code": 0,
            "message": "OK",
            "log_id": "log-1",
            "data": {"city": [{"city_name": "上海", "value": 10}]},
        }, ""

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    rows = live_audience_service.probe_audience_shapes("A", "r-1", "token")
    assert rows[0]["requestId"] == "log-1"
    assert rows[0]["rows"] == 1
    assert "上海" in rows[0]["sample"]


def test_probe_room_board_returns_config_evidence(monkeypatch):
    """config 即使为空也要把 status/message/params/raw 带出，不静默跳过。"""
    calls: list[str] = []

    def fake_get(path, params, token, retries=1, ttl=None):
        calls.append(path)
        if path == live_audience_service.today_live_service.REPORT_CONFIG_PATH:
            return None, "40100 系统请求频率超限 request_id=rid-40100"
        raise AssertionError("config 为空时不应请求 room/data")

    monkeypatch.setattr(live_audience_service.material_board_service, "_get", fake_get)
    results = live_audience_service.probe_room_board(
        "A", "r-1", "token", "2026-12-20 10:00:00", "2026-12-20 11:00:00"
    )
    assert len(results) == 2
    assert all(item["configStatus"] == SourceStatus.ERROR for item in results)
    assert all(item["configRateLimited"] for item in results)
    assert all("40100" in item["configMessage"] for item in results)
    assert all(item["params"] == {} for item in results)
    assert calls.count(live_audience_service.today_live_service.REPORT_CONFIG_PATH) == 1


def test_capture_living_extras_only_touches_living(db, monkeypatch):
    """直播中快照只抓 LIVING 场次，已结束场次不重复请求。"""
    live = _session(db, room_id="room-living")
    live.room_status = "LIVING"
    live.room_end_at = None
    db.commit()
    finished = _session(db, room_id="room-finished")
    seen_rooms: list[str] = []
    live_session_id, finished_session_id = live.id, finished.id

    def fake_products(advertiser_id, room_id, token):
        seen_rooms.append(room_id)
        return {
            "status": SourceStatus.OK,
            "rows": _product_rows(),
            "paginationError": "",
            "platformCode": 0,
            "platformMessage": "",
            "requestId": "",
        }

    def fake_audience(advertiser_id, room_id, dimension, action_event, token, *, shape=""):
        return {
            "status": SourceStatus.OK,
            "rows": [{"label": "上海", "value": 10, "raw": {}}],
            "dimensionShape": "dimension_json_array",
            "platformMessage": "",
            "requestId": "",
        }

    monkeypatch.setattr(live_audience_service, "fetch_room_products", fake_products)
    monkeypatch.setattr(live_audience_service, "fetch_room_audience", fake_audience)
    result = live_audience_service.capture_living_extras(db, "token")
    assert result["sessions"] == 1
    assert seen_rooms and set(seen_rooms) == {"room-living"}
    db.expire_all()
    assert db.get(DimLiveRoomSession, live_session_id).products_status == "ok"
    assert db.get(DimLiveRoomSession, finished_session_id).products_status == "not_pulled"


def test_list_session_fields_read_from_db_only(db, monkeypatch):
    session = _session(db)
    _patch_products(monkeypatch)
    live_audience_service.sync_session_products(db, session, "token")
    session.audience_status = "ok"
    session.audience_fetched_at = utcnow()
    db.commit()

    def boom(*args, **kwargs):
        raise AssertionError("列表不应发起平台请求")

    monkeypatch.setattr(live_analysis_service.material_board_service, "_get", boom)
    monkeypatch.setattr(live_analysis_service, "resolve_access_token", lambda db: "token")
    # 直播计划小时归因是独立的报表请求，这里同样固定为空，保证列表除它之外不打平台
    monkeypatch.setattr(
        live_analysis_service, "_fetch_live_plan_hour_rows", lambda *args, **kwargs: ([], "")
    )
    monkeypatch.setattr(
        live_analysis_service, "_fetch_material_rows", lambda *args, **kwargs: ([], "")
    )
    monkeypatch.setattr(
        live_analysis_service, "_fetch_screen_rows", lambda *args, **kwargs: ([], "")
    )
    payload = live_analysis_service.list_sessions(db, ["A"], session.stat_date, session.stat_date)
    item = payload["items"][0]
    assert item["productCount"] == 2
    assert item["productsStatus"] == "ok"
    assert item["productsAvailable"] is True
    assert item["audienceAvailable"] is True


def test_detail_returns_products_and_audience(db, monkeypatch):
    session = _session(db, minutes=3)  # < 10 分钟：不下钻，不发素材请求
    _patch_products(monkeypatch)
    live_audience_service.sync_session_products(db, session, "token")
    session.audience_status = "ok"
    session.audience_fetched_at = utcnow()
    db.commit()
    db.add(
        FactLiveRoomAudience(
            advertiser_id="A",
            room_id=session.room_id,
            stat_date=session.stat_date,
            dimension="GENDER",
            action_event="ENTER",
            value_label="FEMALE",
            value_count=70,
            captured_at=utcnow(),
        )
    )
    db.commit()
    monkeypatch.setattr(live_audience_service, "resolve_access_token", lambda db: "token")

    detail = live_analysis_service.session_detail(db, "A", session.room_id, session.stat_date)
    assert detail["productsStatus"] == "ok"
    assert detail["productCount"] == 2
    assert detail["products"][0]["productId"]
    assert detail["products"][0]["unavailable"] is False
    assert detail["audienceAvailable"] is True
    assert detail["audience"]["gender"][0]["enter"] == 70


def test_detail_history_products_unavailable(db, monkeypatch):
    session = _session(db, day=_bj_today() - timedelta(days=2), minutes=3)

    monkeypatch.setattr(
        live_audience_service.material_board_service,
        "_get",
        lambda *a, **k: ({"code": 0, "data": {"product_list": [], "page_info": {"total_page": 1}}}, ""),
    )
    monkeypatch.setattr(live_audience_service, "resolve_access_token", lambda db: "token")
    detail = live_analysis_service.session_detail(db, "A", session.room_id, None, None)
    assert detail["productsStatus"] == "unavailable"
    assert detail["productsAvailable"] is False
    assert detail["products"] == []
    assert detail["audienceAvailable"] is False


def test_binding_rate_keeps_strict_four_elements(db, monkeypatch):
    """商品覆盖单列：四要素绑定率不受商品维度影响。"""
    report = m0_service.compute_binding_report(db)
    assert report["binding"]["rate"] == 0.0
    assert set(report["binding"]["elements"].keys()) == {
        "materialId",
        "planId",
        "sessionId",
        "skuVersion",
    }
    coverage = report["productCoverage"]
    assert coverage["excludedFromBindingRate"] is True
    assert coverage["scope"] == "today_only"

    session = _session(db)
    _patch_products(monkeypatch)
    live_audience_service.sync_session_products(db, session, "token")
    report = m0_service.compute_binding_report(db)
    coverage = report["productCoverage"]
    assert coverage["productRows"] == 2
    assert coverage["todaySessions"] == 1
    assert coverage["todayCoverageRate"] == 1.0
    # 四要素仍然严格按素材级快照全命中算，商品不进分子分母
    assert report["binding"]["rate"] == 0.0


def test_extras_sync_skips_history_and_recent(db, monkeypatch):
    today_session = _session(db, room_id="room-today")
    history_session = _session(db, day=_bj_today() - timedelta(days=1), room_id="room-old")
    calls = {"products": 0}
    real_products = live_audience_service.fetch_room_products

    def fake_products(*args, **kwargs):
        calls["products"] += 1
        return real_products(*args, **kwargs)

    monkeypatch.setattr(live_audience_service, "fetch_room_products", fake_products)
    monkeypatch.setattr(live_audience_service, "fetch_room_audience", lambda *a, **k: {
        "status": SourceStatus.EMPTY, "rows": [], "platformMessage": ""
    })
    _patch_products(monkeypatch)
    monkeypatch.setattr(live_audience_service, "CALL_GAP_SECONDS", 0)
    first = live_audience_service.sync_extras_for_sessions(
        db, [today_session, history_session], token="token"
    )
    assert first == {"done": 1, "skipped": 1}
    assert calls["products"] == 1
    # TTL 内再跑：跳过，不重复打平台
    second = live_audience_service.sync_extras_for_sessions(
        db, [today_session], token="token"
    )
    assert second == {"done": 0, "skipped": 1}
    assert calls["products"] == 1
