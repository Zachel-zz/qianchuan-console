"""P0 写路径守门：新建商品计划切乘方接口、单条计划编辑审计补 old/new。

全部离线：数据源换成记录请求的假对象，不发任何真实请求。
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.config import settings
from app.datasource import factory
from app.datasource import qianchuan as qc
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.catalog import BridgePlanMaterial
from app.models.ops import AuditLog
from app.schemas import LivePlanUpdateRequest
from app.services import (
    catalog_library_service,
    live_plan_edit_service,
    product_control_service,
    scope_service,
)

ADVERTISER_ID = "1"
PRODUCT_ID = "1001"
CREATIVE_LIST = [
    {"productId": PRODUCT_ID, "videoMaterialIds": ["111"], "titleMaterialIds": ["222"]}
]
DELIVERY = {
    "smart_bid_type": "SMART_BID_CUSTOM",
    "roi2_goal": 2.5,
    "qcpx_mode": "QCPX_MODE_ON",
    "budget": 300.0,
    "video_schedule_type": "SCHEDULE_FROM_NOW",
}


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


class _FakePlanSource:
    """假真实源：记录创建请求，计划详情/改计划返回固定成功应答。"""

    def __init__(self):
        self.overall_calls: list[tuple[str, dict]] = []
        self.uni_calls: list[dict] = []
        self.detail = {"budget": 300.0, "roiGoal": 2.0, "optStatus": "ENABLE"}
        self.fail_write = False

    def create_overall_video_plan(self, advertiser_id, payload):
        self.overall_calls.append((advertiser_id, payload))
        return {
            "status": SourceStatus.OK,
            "code": 0,
            # 适配层会把 ad_id/id 归一化成 adId，这里直接给归一化后的形状
            "data": {"adId": "999"},
            "requestId": "req-overall",
        }

    def create_product_plan(self, payload):
        self.uni_calls.append(payload)
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {"adId": "888"},
            "requestId": "req-uni",
        }

    def fetch_plan_detail(self, advertiser_id, plan_id, refresh=False):
        return {"status": SourceStatus.OK, "data": dict(self.detail)}

    def update_plan_budget(self, advertiser_id, plan_id, budget):
        return self._write()

    def update_plan_roi2_goal(self, advertiser_id, plan_id, roi2_goal):
        return self._write()

    def update_plan_status(self, advertiser_id, plan_id, opt_status):
        return self._write()

    def _write(self):
        if self.fail_write:
            return {"status": SourceStatus.ERROR, "code": 40000, "message": "平台拒绝"}
        return {"status": SourceStatus.OK, "code": 0, "requestId": "req-write"}


def _patch_source(monkeypatch, source) -> None:
    monkeypatch.setattr(factory, "get_metrics_source", lambda db_: source)
    monkeypatch.setattr(scope_service, "get_visible_advertiser_ids", lambda db_, user: {ADVERTISER_ID})


# ---------------- P0-2 新建商品计划迁 overall_video/create ----------------


def test_product_plan_create_uses_overall_video_contract_body(monkeypatch):
    """默认走乘方接口：body 必须带 product_ids + overall_cost_items + 多品创意。"""
    source = _FakePlanSource()
    _patch_source(monkeypatch, source)
    monkeypatch.setattr(settings, "product_plan_create_api", "overall_video")

    result = catalog_library_service.create_product_plan(
        None,
        None,
        ADVERTISER_ID,
        [PRODUCT_ID],
        aweme_id="2002",
        name="测试计划",
        delivery_setting=dict(DELIVERY),
        creative_list=CREATIVE_LIST,
    )

    assert result["adId"] == "999"
    assert source.uni_calls == []
    advertiser_id, payload = source.overall_calls[0]
    assert advertiser_id == ADVERTISER_ID
    assert payload["product_ids"] == [1001]
    assert payload["aweme_id"] == 2002
    assert payload["marketing_goal"] == "VIDEO_PROM_GOODS"
    assert payload["multi_product_creative_list"] == [
        {"product_id": 1001, "video_material_ids": [111], "title_material_ids": [222]}
    ]
    cost_items = payload["delivery_setting"]["overall_cost_items"]
    by_type = {item["cost_item"]: item for item in cost_items}
    assert by_type["BUDGET"]["budget"] == 300.0
    assert by_type["ROI2_GOAL"]["roi2_goal"] == 2.5
    # 现有开关/排期原样带上，不落字段
    assert payload["delivery_setting"]["qcpx_mode"] == "QCPX_MODE_ON"
    assert payload["delivery_setting"]["video_schedule_type"] == "SCHEDULE_FROM_NOW"


def test_product_plan_create_uni_aweme_rollback_keeps_old_path(monkeypatch):
    """PRODUCT_PLAN_CREATE_API=uni_aweme：仍走旧全域创编，delivery_setting 原样透传。"""
    source = _FakePlanSource()
    _patch_source(monkeypatch, source)
    monkeypatch.setattr(settings, "product_plan_create_api", "uni_aweme")

    result = catalog_library_service.create_product_plan(
        None,
        None,
        ADVERTISER_ID,
        [PRODUCT_ID],
        aweme_id="2002",
        name="测试计划",
        delivery_setting=dict(DELIVERY),
        creative_list=CREATIVE_LIST,
    )

    assert result["adId"] == "888"
    assert source.overall_calls == []
    payload = source.uni_calls[0]
    assert payload["delivery_setting"] == DELIVERY
    assert "overall_cost_items" not in payload["delivery_setting"]
    assert "multi_product_creative_list" not in payload


def test_product_plan_create_overall_video_missing_input_and_smart_creative(monkeypatch):
    """缺必填输入时给可读 400 文案；创意为空时交给平台智能优选，不阻塞创编。"""
    source = _FakePlanSource()
    _patch_source(monkeypatch, source)
    monkeypatch.setattr(settings, "product_plan_create_api", "overall_video")

    # 缺 awemeId / roi2_goal 仍必须前置拒绝
    with pytest.raises(ValueError) as exc:
        catalog_library_service.create_product_plan(
            None,
            None,
            ADVERTISER_ID,
            [PRODUCT_ID],
            aweme_id="",
            delivery_setting={},
            creative_list=[],
        )
    assert "awemeId" in str(exc.value)
    assert source.overall_calls == []

    # 创意为空：不传 multi_product_creative_list，交由平台智能优选
    result = catalog_library_service.create_product_plan(
        None,
        None,
        ADVERTISER_ID,
        [PRODUCT_ID],
        aweme_id="2002",
        delivery_setting={"roi2_goal": 2.5},
        creative_list=[],
    )
    assert result
    assert len(source.overall_calls) == 1
    body = source.overall_calls[0][1]
    assert body["product_ids"] == [int(PRODUCT_ID)]
    assert "multi_product_creative_list" not in body

    # 放量投放无法用乘方商品创编表达：前置拒绝，不静默降级
    with pytest.raises(ValueError) as exc:
        catalog_library_service.create_product_plan(
            None,
            None,
            ADVERTISER_ID,
            [PRODUCT_ID],
            aweme_id="2002",
            delivery_setting={"smart_bid_type": "SMART_BID_CONSERVATIVE", "roi2_goal": 2.5},
            creative_list=CREATIVE_LIST,
        )
    assert "放量投放" in str(exc.value)


def test_adapter_overall_video_posts_contract_path_and_never_fakes_success(monkeypatch):
    source = qc.QianchuanSource(db=None, access_token="token")
    captured: dict = {}

    def _post(path, payload):
        captured["path"] = path
        captured["payload"] = payload
        return {
            "status": SourceStatus.OK,
            "code": 0,
            "data": {"ad_id": 123},
            "requestId": "r1",
        }

    monkeypatch.setattr(source, "_post_api", _post)
    result = source.create_overall_video_plan(ADVERTISER_ID, {"product_ids": [1001]})

    assert captured["path"] == "/open_api/v1.0/qianchuan/overall_video/create/"
    assert captured["path"] == qc.PRODUCT_OVERALL_VIDEO_CREATE_PATH
    assert captured["payload"]["advertiser_id"] == 1
    assert result["data"]["adId"] == "123"

    monkeypatch.setattr(
        source,
        "_post_api",
        lambda path, payload: {
            "status": SourceStatus.ERROR,
            "code": 200000064,
            "message": "应用无该接口权限",
        },
    )
    failed = source.create_overall_video_plan(ADVERTISER_ID, {})
    assert failed["status"] == SourceStatus.ERROR
    assert not (failed.get("data") or {}).get("adId")


# ---------------- P0-4 单条计划编辑审计补 old/new ----------------


def _add_product_plan(db) -> None:
    db.add(
        BridgePlanMaterial(
            advertiser_id=ADVERTISER_ID,
            plan_id="900",
            plan_type="product",
            material_id="m1",
        )
    )
    db.commit()


def _only_audit(db, action: str) -> tuple[AuditLog, dict]:
    logs = db.scalars(select(AuditLog).where(AuditLog.action == action)).all()
    assert len(logs) == 1  # 不重复写审计
    return logs[0], json.loads(logs[0].detail_json)


def test_product_plan_update_audit_records_before_and_after(db, monkeypatch):
    source = _FakePlanSource()
    _patch_source(monkeypatch, source)
    _add_product_plan(db)

    product_control_service.update_product_plan(
        db,
        ADVERTISER_ID,
        "900",
        budget=500.0,
        roi2_goal=3.0,
        opt_status="DISABLE",
        confirmed=True,
        ip="1.2.3.4",
    )

    log, detail = _only_audit(db, "product_plan.update")
    assert log.result == "success"
    assert detail["before"] == {"budget": 300.0, "roi2Goal": 2.0, "optStatus": "ENABLE"}
    assert detail["after"] == {"budget": 500.0, "roi2Goal": 3.0, "optStatus": "DISABLE"}
    # 原有 changes 结构保留
    assert detail["changes"] == {"budget": 500.0, "roi2Goal": 3.0, "optStatus": "DISABLE"}


def test_product_plan_update_audit_keeps_new_value_empty_on_failure(db, monkeypatch):
    """平台失败：before 照记，after 留空，避免把未生效的值写成已生效。"""
    source = _FakePlanSource()
    source.fail_write = True
    _patch_source(monkeypatch, source)
    _add_product_plan(db)

    with pytest.raises(ValueError):
        product_control_service.update_product_plan(
            db, ADVERTISER_ID, "900", budget=500.0, confirmed=True, ip="1.2.3.4"
        )

    log, detail = _only_audit(db, "product_plan.update")
    assert log.result == "failed"
    assert detail["before"] == {"budget": 300.0}
    assert detail["after"] == {"budget": None}


def test_live_plan_update_audit_records_before_and_after(db, monkeypatch):
    source = _FakePlanSource()
    monkeypatch.setattr(live_plan_edit_service, "get_metrics_source", lambda db_: source)
    monkeypatch.setattr(
        live_plan_edit_service, "get_visible_advertiser_ids", lambda db_, user: {ADVERTISER_ID}
    )
    monkeypatch.setattr(
        live_plan_edit_service,
        "load_plans",
        lambda db_, advertiser_id, refresh=False: (
            [{"planId": "777", "budget": 300.0, "roiGoal": 2.0, "status": "DELIVERY_OK"}],
            0.0,
        ),
    )

    result = live_plan_edit_service.update_plan(
        db,
        None,
        LivePlanUpdateRequest(
            advertiserId=ADVERTISER_ID,
            planId="777",
            field="budget",
            value=500.0,
            confirmed=True,
        ),
        ip="1.2.3.4",
    )

    assert (result["before"], result["after"]) == (300.0, 500.0)
    log, detail = _only_audit(db, "live_plan.update")
    assert log.result == "success"
    assert detail["before"] == 300.0
    assert detail["after"] == 500.0
    assert detail["changes"] == {"budget": {"before": 300.0, "after": 500.0}}
