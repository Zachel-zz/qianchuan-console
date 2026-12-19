"""P0 遗留项（P1 分支上的回归守门）。

派工原文要求验证：
1. 四个看板请求体含 data_period，且与后台三区（直播/商品/合计）对得上；
2. overall_video/create 的 overall_cost_items、multi_product_creative_list 字段名，
   以及应用级权限码 200000064 的可读提示；
3. /api/v1/system/contract 四个 topic 的结构（真实返回需有 token 的账户实测）；
4. A30+B25 追投拦截（同一抖音号跨计划累计 55 个在投任务）。

「与后台三区对得上」「四个 topic 真实返回」中依赖真实千川账户的部分，
本文件只能守到源码/结构层，真实值需在运行机上用有 token 的账户再验一次。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.config import settings
from app.db.base import Base
from app.models.advertising import Advertiser
from app.schemas import BoostPreviewRequest
from app.services import boost_service, catalog_library_service, contract_service
from app.services.report_period_service import ALLOWED_DATA_PERIODS

BACKEND_APP = Path(__file__).resolve().parents[1] / "app"
ADVERTISER_ID = "1750433182156815"
PLAN_ID = "1765583559262259"
VALID_ID = "7720435404037832747"

# 四个看板对应的服务模块（素材榜 / 直播大屏 / 素材库与账户下钻 / 商品目录）
# 首页概览读本地 MetricPoint，不发报表请求；真正向 data/get 传 data_period 的是这四个看板。
DASHBOARD_MODULES = (
    "services/material_board_service.py",
    "services/live_snapshot_service.py",
    "services/catalog_library_service.py",
    "services/product_catalog_service.py",
)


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


# ---------------- 1. 四个看板的 data_period ----------------


def test_each_dashboard_sends_data_period():
    """四个看板各自向 report/uni_promotion/data/get 传 data_period。"""
    for relative in DASHBOARD_MODULES:
        text = (BACKEND_APP / relative).read_text(encoding="utf-8")
        assert '"data_period"' in text, f"{relative} 缺少 data_period 参数"
        assert "settings.report_data_period" in text, f"{relative} 未使用统一分区配置"


def test_no_module_hardcodes_data_period_value():
    """分区值只能来自 settings.report_data_period（冷备显式覆盖除外），防止写死某个分区。"""
    literal_values = ('"OVER_ALL_DATA"', "'OVER_ALL_DATA'", '"UNI_DATA"', "'UNI_DATA'")
    offenders: list[str] = []
    for path in BACKEND_APP.rglob("*.py"):
        if "__pycache__" in str(path):
            continue
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if "data_period" not in line:
                continue
            if any(value in line for value in literal_values):
                offenders.append(f"{path.name}:{line_no}: {line.strip()}")
    # 唯一允许写死分区的地方是冷备服务与报表分区字典本身
    allowed_files = {"report_period_service.py", "config.py"}
    offenders = [item for item in offenders if item.split(":", 1)[0] not in allowed_files]
    assert offenders == [], offenders


def test_system_meta_exposes_three_scopes_and_current_period():
    """后台三区（直播/商品/合计）+ 当前分区：前端提示条的数据源。"""
    from app.api.v1.system import system_meta

    payload = system_meta()

    assert [item["value"] for item in payload["promotionScopes"]] == ["live", "product", "total"]
    assert payload["reportDataPeriod"] == settings.report_data_period
    assert payload["reportDataPeriod"] in ALLOWED_DATA_PERIODS
    # 四态开关：数据源 / 批量执行器 / 调控真实执行 / 自动追投真实执行必须同名同义常驻，
    # 缺字段会让前端回落 false，把「未知」显示成「关闭」（P1-5-BUG-01）
    for key in ("dataSource", "executor", "boostRealExecute", "autoBoostRealExecute"):
        assert key in payload, f"/meta/system 缺少 {key}"
    assert isinstance(payload["autoBoostRealExecute"], bool)


# ---------------- 2. overall_video 请求体字段与权限码 ----------------


def test_overall_video_payload_field_names():
    """契约 v1.1 §2.3：delivery_setting.overall_cost_items + multi_product_creative_list。"""
    payload = catalog_library_service._overall_video_payload(
        ["1001", "1002"],
        aweme_id="123",
        name="测试乘方计划",
        delivery_setting={
            "roi2_goal": 2.5,
            "budget": 300.0,
            "smart_bid_type": "SMART_BID_CUSTOM",
        },
        creative_list=[
            {"productId": "1001", "videoMaterialIds": ["111"], "titleMaterialIds": ["222"]}
        ],
    )

    assert payload["marketing_goal"] == "VIDEO_PROM_GOODS"
    assert payload["aweme_id"] == 123
    assert payload["product_ids"] == [1001, 1002]
    cost_items = payload["delivery_setting"]["overall_cost_items"]
    assert {"cost_item": "BUDGET", "budget": 300.0} in cost_items
    assert {"cost_item": "ROI2_GOAL", "roi2_goal": 2.5} in cost_items
    assert payload["multi_product_creative_list"] == [
        {"product_id": 1001, "video_material_ids": [111], "title_material_ids": [222]}
    ]
    # 不允许出现驼峰/嵌套写错的替代字段名
    assert "overallCostItems" not in payload["delivery_setting"]
    assert "multiProductCreativeList" not in payload


def test_overall_video_permission_code_is_readable(monkeypatch):
    """200000064（应用未开通接口）要给出可执行提示，且绝不伪造成功。"""
    from app.datasource import qianchuan as qc
    from app.datasource.base import SourceStatus

    source = qc.QianchuanSource(db=None, access_token="token")
    monkeypatch.setattr(
        source,
        "_post_api",
        lambda path, body: {
            "status": SourceStatus.ERROR,
            "code": 200000064,
            "message": "no permission",
        },
    )

    result = source.create_overall_video_plan("1", {"product_ids": [1001]})

    assert result["status"] == SourceStatus.ERROR
    assert result["code"] == 200000064
    assert "200000064" in result["message"]
    assert "未创建任何计划" in result["message"]
    assert result["platformMessage"] == "no permission"


# ---------------- 3. contract 四个 topic ----------------


def test_contract_covers_four_topics_without_token(db, monkeypatch):
    """无 token 时返回 error + reason，但四个 topic 的结构必须齐全。"""
    monkeypatch.setattr(settings, "qc_access_token", "")
    monkeypatch.setattr(settings, "qc_known_advertiser_ids", "")
    monkeypatch.setattr(contract_service, "resolve_access_token", lambda db_: "")

    payload = contract_service.fetch_contract(db, force=True)

    assert payload["status"] == "error"
    assert payload["reason"]
    assert payload["dataPeriod"] == settings.report_data_period
    assert set(payload["topics"]) == set(contract_service.CONTRACT_TOPICS)
    assert len(contract_service.CONTRACT_TOPICS) == 4
    for topic in contract_service.CONTRACT_TOPICS:
        detail = payload["topics"][topic]
        assert detail["status"] == "error"
        assert detail["metrics"] == [] and detail["dimensions"] == []
        assert "max_day" in detail


# ---------------- 4. A30+B25 追投拦截 ----------------


class _FakeTaskSource:
    """按 scene 返回指定条数在投任务，其余取数固定成功，全程离线。"""

    def __init__(self, counts: dict[str, int]):
        self.counts = counts

    def fetch_delivery_status(self, advertiser_id):
        from app.datasource.base import SourceStatus

        return {
            "status": SourceStatus.OK,
            "data": {"status": "DELIVERY_OK", "budget": 100000, "plan_id": PLAN_ID},
        }

    def count_active_control_tasks(
        self, advertiser_id, marketing_goal, plan_ids=None, max_wait=None
    ):
        return sum(self.counts.values()), False, ""

    def fetch_balance(self, advertiser_id):
        from app.datasource.base import SourceStatus

        return {"status": SourceStatus.OK, "data": {"balance": 100000, "source": "test"}}


def test_a30_b25_still_blocked_on_p1_branch(db, monkeypatch):
    """A 计划 30 个 + B 计划 25 个 = 同一抖音号 55 个：跨计划累计必须拦截。"""
    db.add(
        Advertiser(
            advertiser_id=ADVERTISER_ID,
            name="测试店铺",
            status="active",
            auth_status="authorized",
        )
    )
    db.commit()
    monkeypatch.setattr(
        boost_service, "get_metrics_source", lambda db_: _FakeTaskSource(
            {"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 25}
        )
    )
    monkeypatch.setattr(settings, "data_source", "qianchuan")
    monkeypatch.setattr(settings, "boost_real_execute", True)

    result = boost_service.build_preview(
        db,
        BoostPreviewRequest(
            advertiserId=ADVERTISER_ID,
            materialIds=[VALID_ID],
            mode="scale",
            budget=100,
            duration=4,
            controlType="live_boost",
            targetType="video",
            planId=PLAN_ID,
            planName="测试直播计划",
        ),
        light=True,
        allowed_material_ids={VALID_ID},
    )

    assert result["activeTaskCount"] == 55
    assert result["activeTaskCountState"] == "ok"
    assert "ACTIVE_TASK_LIMIT" in result["blockerCodes"]
