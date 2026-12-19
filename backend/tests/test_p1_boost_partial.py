"""P1-6：调控任务 partial 与错误码兜底。

派工原文：
- C-8（平台超限错误码）未实测前只做「partial=true 或翻页不完整一律不放行」；
- 平台超限错误码映射先建空表 + TODO，文案不写「同抖音号已满」；
- 未知错误提示「平台拒绝，原因待确认」；
- 验收：partial 场景阻断而非通过。

本文件只覆盖后端可离线验证的部分；C-8 的真实错误码需拿真实账户实测后补映射表。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.config import settings
from app.datasource import qianchuan as qc
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.advertising import Advertiser
from app.schemas import BoostPreviewRequest
from app.services import boost_service
from app.services.task_name import is_duplicate_name_error

ADVERTISER_ID = "1750433182156815"
PLAN_ID = "1765583559262259"
VALID_ID = "7720435404037832747"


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


def _add_account(db) -> None:
    db.add(
        Advertiser(
            advertiser_id=ADVERTISER_ID,
            name="测试店铺",
            status="active",
            auth_status="authorized",
        )
    )
    db.commit()


def _payload() -> BoostPreviewRequest:
    return BoostPreviewRequest(
        advertiserId=ADVERTISER_ID,
        materialIds=[VALID_ID],
        mode="scale",
        budget=100,
        duration=4,
        controlType="live_boost",
        targetType="video",
        planId=PLAN_ID,
        planName="测试直播计划",
    )


class _FakeSource:
    """最小真实源替身：计划状态/余额正常，在投任务数按用例返回。"""

    def __init__(self, count_result=(0, False, "")):
        self.count_result = count_result
        self.count_calls = 0

    def fetch_delivery_status(self, advertiser_id):
        return {
            "status": SourceStatus.OK,
            "data": {"status": "DELIVERY_OK", "budget": 100000, "plan_id": PLAN_ID},
        }

    def count_active_control_tasks(
        self, advertiser_id, marketing_goal, plan_ids=None, max_wait=None
    ):
        self.count_calls += 1
        return self.count_result

    def fetch_balance(self, advertiser_id):
        return {"status": SourceStatus.OK, "data": {"balance": 100000, "source": "test"}}


def _use_real_source(monkeypatch, source) -> None:
    monkeypatch.setattr(boost_service, "get_metrics_source", lambda db_: source)
    monkeypatch.setattr(settings, "data_source", "qianchuan")
    monkeypatch.setattr(settings, "boost_real_execute", True)


def _preview(db):
    return boost_service.build_preview(
        db, _payload(), light=True, allowed_material_ids={VALID_ID}
    )


# ---------------- 三态：ok / degraded / unavailable ----------------


def test_partial_count_degrades_and_blocks(db, monkeypatch):
    """翻页不完整（degraded）：即便拿到部分计数也必须阻断，不能按 30 个放行。"""
    _add_account(db)
    source = _FakeSource(count_result=(30, True, "SMART_BOOST 在投任务拉取失败"))
    _use_real_source(monkeypatch, source)

    result = _preview(db)

    assert result["activeTaskCountState"] == "degraded"
    # 部分计数仍回显（只作「至少 N 个」参考），但状态为 degraded、照样阻断
    assert result["activeTaskCount"] == 30
    assert "ACTIVE_TASK_COUNT_PARTIAL" in result["blockerCodes"]
    assert any("取数不完整" in item for item in result["blockers"])
    # 阻断即不可提交：文案里不能出现未经实测的结论
    assert all("同抖音号已满" not in item for item in result["blockers"])


def test_unknown_count_blocks_with_unknown_code(db, monkeypatch):
    """完全取不到（unavailable）：保持既有 ACTIVE_TASK_COUNT_UNKNOWN 阻断码。"""
    _add_account(db)
    source = _FakeSource(count_result=(None, True, "接口不可用"))
    _use_real_source(monkeypatch, source)

    result = _preview(db)

    assert result["activeTaskCountState"] == "unavailable"
    assert "ACTIVE_TASK_COUNT_UNKNOWN" in result["blockerCodes"]
    assert result["activeTaskCountError"] == "接口不可用"


def test_complete_count_passes(db, monkeypatch):
    """完整计数 39 个：只警告不阻断，state=ok。"""
    _add_account(db)
    _use_real_source(monkeypatch, _FakeSource(count_result=(39, False, "")))

    result = _preview(db)

    assert result["activeTaskCountState"] == "ok"
    assert result["activeTaskCount"] == 39
    assert "ACTIVE_TASK_COUNT_UNKNOWN" not in result["blockerCodes"]
    assert "ACTIVE_TASK_COUNT_PARTIAL" not in result["blockerCodes"]


def test_state_never_returns_unknown_literal(db, monkeypatch):
    """mock 数据源也要给出三态之一（不能出现历史遗留的 unknown 字面量）。"""
    _add_account(db)
    monkeypatch.setattr(settings, "data_source", "mock")

    result = _preview(db)

    assert result["activeTaskCountState"] in ("ok", "degraded", "unavailable")
    # mock 不参与阻断：没有真实任务数，也不该拦人
    assert "ACTIVE_TASK_COUNT_UNKNOWN" not in result["blockerCodes"]
    assert "ACTIVE_TASK_COUNT_PARTIAL" not in result["blockerCodes"]


# ---------------- fetch_control_tasks 的 partial 回传 ----------------


class _SceneFailSource(qc.QianchuanSource):
    """按 scene 制造失败：用于验证 partial 不会被 EMPTY 吞掉。"""

    def __init__(self, fail_scenes: set[str], rows: dict[str, int] | None = None):
        super().__init__(db=None, access_token="token")
        self.fail_scenes = fail_scenes
        self.rows = rows or {}

    def _get_api(self, path, params, ttl=None, max_wait=None):  # noqa: D102 - 测试替身
        scene = str(params.get("scene") or "")
        if scene in self.fail_scenes:
            return {"status": SourceStatus.ERROR, "code": 40100, "message": f"{scene} 超频"}
        total = int(self.rows.get(scene, 0))
        page = int(params.get("page") or 1)
        size = qc.CONTROL_TASK_PAGE_SIZE
        start = (page - 1) * size
        items = [{"id": f"{scene}-{i}"} for i in range(start, min(total, start + size))]
        return {
            "status": SourceStatus.OK if items else SourceStatus.EMPTY,
            "data": {"task_list": items},
        }


def test_fetch_control_tasks_empty_keeps_partial_flag():
    """全部结果为空但有场景失败：EMPTY 也要回 partial=true，调用方不得当成「没有任务」。"""
    source = _SceneFailSource({"SMART_BOOST"}, rows={"MATERIAL_ADD_BUDGET": 0})

    result = source.fetch_control_tasks(ADVERTISER_ID, PLAN_ID, "LIVE_PROM_GOODS")

    assert result["status"] == SourceStatus.EMPTY
    assert result["data"]["partial"] is True
    assert result["data"]["messages"]
    assert "SMART_BOOST 超频" in " ".join(result["data"]["messages"])


def test_fetch_control_tasks_ok_marks_partial_when_scene_failed():
    source = _SceneFailSource({"SMART_BOOST"}, rows={"MATERIAL_ADD_BUDGET": 3})

    result = source.fetch_control_tasks(ADVERTISER_ID, PLAN_ID, "LIVE_PROM_GOODS")

    assert result["status"] == SourceStatus.OK
    assert result["data"]["partial"] is True
    assert len(result["data"]["items"]) == 3


def test_fetch_control_tasks_requires_ad_id():
    """P0-5 前提已否证：平台没有账户维度任务列表，plan_id 为空必须报错而不是静默查全账户。"""
    source = _SceneFailSource(set(), rows={"MATERIAL_ADD_BUDGET": 3})

    result = source.fetch_control_tasks(ADVERTISER_ID, "", "LIVE_PROM_GOODS")

    assert result["status"] == SourceStatus.ERROR
    assert "ad_id 必填" in result["message"]


class _PerPlanSource(qc.QianchuanSource):
    """按 ad_id 返回在投任务数的假源：用于验证客户端逐计划求和。"""

    def __init__(self, per_plan: dict[str, dict[str, int]], fail_plan: str = ""):
        super().__init__(db=None, access_token="token")
        self.per_plan = per_plan
        self.fail_plan = fail_plan
        self.requests: list[dict] = []

    def _get_api(self, path, params, ttl=None, max_wait=None):  # noqa: D102 - 测试替身
        self.requests.append(dict(params))
        ad_id = str(params.get("ad_id") or "")
        if not ad_id:
            return {"status": SourceStatus.ERROR, "code": 40000, "message": "ad_id 缺失"}
        if ad_id == self.fail_plan:
            return {"status": SourceStatus.ERROR, "code": 40100, "message": f"{ad_id} 超频"}
        scene = str(params.get("scene") or "")
        total = int(self.per_plan.get(ad_id, {}).get(scene, 0))
        page = int(params.get("page") or 1)
        size = qc.CONTROL_TASK_PAGE_SIZE
        start = (page - 1) * size
        rows = [
            {"id": f"{ad_id}-{scene}-{index}"}
            for index in range(start, min(total, start + size))
        ]
        return {
            "status": SourceStatus.OK if rows else SourceStatus.EMPTY,
            "data": {"task_list": rows},
        }


def test_count_active_tasks_sums_per_plan_with_ad_id():
    """逐计划求和：请求必须带 ad_id，总数 = 各计划各 scene 之和。"""
    source = _PerPlanSource(
        {"P1": {"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 5}, "P2": {"SMART_BOOST": 10}}
    )

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS", plan_ids=["P1", "P2"]
    )

    assert (count, partial, message) == (45, False, "")
    assert all(item.get("ad_id") in ("P1", "P2") for item in source.requests)
    assert len(source.requests) == 4  # 2 计划 × 2 scene


def test_count_active_tasks_partial_when_one_plan_fails():
    """某计划取数失败：回部分计数但 partial=True，调用方必须按「不可信」处理。"""
    source = _PerPlanSource(
        {"P1": {"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 5}, "P2": {"SMART_BOOST": 10}},
        fail_plan="P2",
    )

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS", plan_ids=["P1", "P2"]
    )

    assert count == 35
    assert partial is True
    assert "P2" in message


def test_count_active_tasks_resolves_plan_ids_when_absent(monkeypatch):
    """不传 plan_ids 时由适配层解析计划集合（直播取全部计划，商品取全部计划）。"""
    source = _PerPlanSource({"P1": {"MATERIAL_ADD_BUDGET": 7}})
    monkeypatch.setattr(
        source,
        "_fetch_live_plan_list",
        lambda advertiser_id, strict=True: {
            "status": SourceStatus.OK,
            "plans": [{"ad_info": {"id": "P1", "status": "DELIVERY_OK"}}],
        },
    )

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )

    assert (count, partial, message) == (7, False, "")


def test_live_plan_ids_include_every_plan(monkeypatch):
    """D37：直播不再只取 1 条主计划，同抖音号下今日全部直播计划都参与汇总。

    平台 uni_promotion/list 没有「一个抖音号只能有一条直播计划」的字段/状态约束，
    ad_list 可能返回多条，客户端不能假设唯一；重复与空 ID 需要去重/忽略。
    """
    source = _PerPlanSource(
        {"P1": {"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 5}, "P2": {"SMART_BOOST": 10}}
    )
    monkeypatch.setattr(
        source,
        "_fetch_live_plan_list",
        lambda advertiser_id, strict=True: {
            "status": SourceStatus.OK,
            "plans": [
                {"ad_info": {"id": "P1", "status": "DELIVERY_OK"}},
                {"ad_info": {"id": "P2", "status": "DELIVERY_OK"}},
                {"ad_info": {"id": ""}},
                {"ad_info": {"id": "P1"}},
            ],
        },
    )

    plan_ids, error = source.list_control_task_plan_ids(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )

    assert (plan_ids, error) == (["P1", "P2"], "")

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )

    assert (count, partial, message) == (45, False, "")
    assert len(source.requests) == 4  # 2 计划 × 2 scene


def test_delivery_status_still_picks_one_representative_plan(monkeypatch):
    """展示口径不变：多条直播计划时仍挑一条代表计划（优先投放中）。"""
    source = _PerPlanSource({})
    monkeypatch.setattr(
        source,
        "_fetch_live_plan_list",
        lambda advertiser_id, strict=True: {
            "status": SourceStatus.OK,
            "plans": [
                {"ad_info": {"id": "P1", "status": "DISABLE", "modify_time": "2026-12-19 10:00:00"}},
                {"ad_info": {"id": "P2", "status": "DELIVERY_OK", "modify_time": "2026-12-18 10:00:00"}},
            ],
        },
    )

    result = source.fetch_delivery_status(ADVERTISER_ID)

    assert result["status"] == SourceStatus.OK
    assert result["data"]["plan_id"] == "P2"
    assert "plans" not in result


class _PagedLivePlanSource(qc.QianchuanSource):
    """直播计划分页替身：按 PRODUCT_PLAN_PAGE_SIZE 分页返回计划，可指定某页失败。"""

    def __init__(self, total_plans: int, fail_page: int = 0):
        super().__init__(db=None, access_token="token")
        self.total_plans = total_plans
        self.fail_page = fail_page
        self.requests: list[dict] = []

    def _request_live_plan_page(self, advertiser_id, day, page):  # noqa: D102 - 测试替身
        self.requests.append({"kind": "plan", "page": page})
        if self.fail_page and page == self.fail_page:
            return {"status": SourceStatus.ERROR, "code": 40100, "message": "平台限流"}
        size = qc.PRODUCT_PLAN_PAGE_SIZE
        start = (page - 1) * size
        count = max(0, min(self.total_plans, start + size) - start)
        return {
            "status": SourceStatus.OK,
            "plans": [
                {"ad_info": {"id": f"PLAN{start + index + 1}", "status": "DELIVERY_OK"}}
                for index in range(count)
            ],
        }

    def _get_api(self, path, params, ttl=None, max_wait=None):  # noqa: D102 - 测试替身
        # 调控任务查询：本用例只关心计划集合，任务数恒 0
        self.requests.append(dict(params))
        return {"status": SourceStatus.OK, "data": {"task_list": []}}

    def fetch_balance(self, advertiser_id):  # noqa: D102 - 测试替身
        return {"status": SourceStatus.OK, "data": {"balance": 100000, "source": "test"}}


def test_live_plans_paginate_beyond_first_page():
    """超过 50 条直播计划必须分页取全，不能只取第一页（D37 补分页）。"""
    source = _PagedLivePlanSource(70)

    plan_ids, error = source.list_control_task_plan_ids(ADVERTISER_ID, "LIVE_PROM_GOODS")

    assert error == ""
    assert len(plan_ids) == 70
    assert plan_ids[0] == "PLAN1"
    assert plan_ids[-1] == "PLAN70"
    assert [item["page"] for item in source.requests if item.get("kind") == "plan"] == [1, 2]

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )

    assert (count, partial, message) == (0, False, "")
    # 70 个计划 × 2 个 scene 全部要逐条查，不能漏计划
    assert len([item for item in source.requests if item.get("ad_id")]) == 140


def test_live_plan_page_failure_blocks_instead_of_truncating(db, monkeypatch):
    """翻页失败不得静默截断：适配层回 None+partial，预览落 unavailable 并阻断。"""
    source = _PagedLivePlanSource(70, fail_page=2)

    plan_ids, error = source.list_control_task_plan_ids(ADVERTISER_ID, "LIVE_PROM_GOODS")

    assert plan_ids == []
    assert "第 2 页" in error
    assert "平台限流" in error

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )

    assert count is None
    assert partial is True
    assert "第 2 页" in message

    _add_account(db)
    _use_real_source(monkeypatch, source)
    result = _preview(db)

    assert result["activeTaskCountState"] == "unavailable"
    assert "ACTIVE_TASK_COUNT_UNKNOWN" in result["blockerCodes"]
    # 阻断文案要说明是计划集合不完整，而不是「没有任务」
    assert "第 2 页" in result["activeTaskCountError"]


class _PagedProductPlanSource(qc.QianchuanSource):
    """商品计划分页替身：按 PRODUCT_PLAN_PAGE_SIZE 分页返回 ad_list，可指定某页失败。"""

    def __init__(self, total_plans: int, fail_page: int = 0):
        super().__init__(db=None, access_token="token")
        self.total_plans = total_plans
        self.fail_page = fail_page
        self.requests: list[dict] = []

    def _get_api(self, path, params, ttl=None, max_wait=None):  # noqa: D102 - 测试替身
        self.requests.append(dict(params))
        if path != qc.UNI_PROMOTION_LIST_PATH:
            # 调控任务查询：本用例只关心计划集合，任务数恒 0
            return {"status": SourceStatus.OK, "data": {"task_list": []}}
        page = int(params.get("page") or 1)
        if self.fail_page and page == self.fail_page:
            return {"status": SourceStatus.ERROR, "code": 40100, "message": "平台限流"}
        size = qc.PRODUCT_PLAN_PAGE_SIZE
        start = (page - 1) * size
        count = max(0, min(self.total_plans, start + size) - start)
        return {
            "status": SourceStatus.OK,
            "data": {
                "ad_list": [
                    {"ad_info": {"id": f"GOODS{start + index + 1}", "status": "DELIVERY_OK"}}
                    for index in range(count)
                ]
            },
        }


def test_product_plans_paginate_beyond_first_page():
    """超过 50 条商品计划必须分页取全，并在在投任务统计里全部参与求和。"""
    source = _PagedProductPlanSource(70)

    result = source.fetch_product_plans(ADVERTISER_ID, refresh=True)

    assert result["status"] == SourceStatus.OK
    plans = result["data"]["plans"]
    assert len(plans) == 70
    assert plans[0]["planId"] == "GOODS1"
    assert plans[-1]["planId"] == "GOODS70"
    assert [item.get("page") for item in source.requests] == [1, 2]

    plan_ids, error = source.list_control_task_plan_ids(
        ADVERTISER_ID, "VIDEO_PROM_GOODS"
    )

    assert error == ""
    assert plan_ids == [f"GOODS{index}" for index in range(1, 71)]

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "VIDEO_PROM_GOODS"
    )

    assert (count, partial, message) == (0, False, "")
    # 70 个计划 × 2 个 scene 全部要逐条查
    assert len([item for item in source.requests if item.get("ad_id")]) == 140


def test_product_plan_page_failure_blocks_instead_of_truncating():
    """商品计划第 2 页失败：partial=True 且阻断，不能只用手里的前 50 条。"""
    source = _PagedProductPlanSource(70, fail_page=2)

    result = source.fetch_product_plans(ADVERTISER_ID, refresh=True)

    assert result["status"] == SourceStatus.ERROR
    assert result["partial"] is True
    assert "第 2 页" in result["message"]
    # 已取部分仅作诊断参考，不能当完整集合
    assert len(result["data"]["plans"]) == 50

    plan_ids, error = source.list_control_task_plan_ids(
        ADVERTISER_ID, "VIDEO_PROM_GOODS"
    )

    assert plan_ids == []
    assert "第 2 页" in error

    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "VIDEO_PROM_GOODS"
    )

    assert count is None
    assert partial is True
    assert "第 2 页" in message


# ---------------- 错误码兜底与文案 ----------------


def test_error_code_table_is_empty_and_documented():
    """C-8 未实测：映射表必须是空表，避免臆造平台文案。"""
    assert qc.CONTROL_TASK_ERROR_CODES == {}


def test_unknown_platform_error_uses_pending_wording():
    text, raw = qc.normalize_control_error(310001, "some platform message")

    assert "平台拒绝，原因待确认" in text
    assert "310001" in text
    assert "some platform message" in text
    assert "同抖音号已满" not in text
    assert raw == "some platform message"


def test_mapped_error_code_uses_mapping_text(monkeypatch):
    monkeypatch.setitem(qc.CONTROL_TASK_ERROR_CODES, 310001, "已达平台调控任务上限")

    text, _ = qc.normalize_control_error(310001, "raw")

    assert text.startswith("已达平台调控任务上限")
    assert "310001" in text


def test_network_error_keeps_raw_message_for_outcome_unknown():
    """没有 code = 平台没应答，不能判成「平台拒绝」，否则重试会建出重复任务。"""
    text, raw = qc.normalize_control_error(None, "网络异常: timed out")

    assert text == "网络异常: timed out"
    assert raw == "网络异常: timed out"
    assert "平台拒绝" not in text


def test_create_control_task_keeps_platform_message(monkeypatch):
    """业务拒绝：用户文案归一化，平台原文保留在 platformMessage 供幂等判定。"""
    source = qc.QianchuanSource(db=None, access_token="token")
    monkeypatch.setattr(
        source,
        "_post_api",
        lambda path, payload: {
            "status": SourceStatus.ERROR,
            "code": 40000,
            "message": "计划名称不能重复",
        },
    )

    result = source.create_control_task({"advertiser_id": int(ADVERTISER_ID)})

    assert result["status"] == SourceStatus.ERROR
    assert "平台拒绝，原因待确认" in result["message"]
    assert result["platformMessage"] == "计划名称不能重复"
    # 同名判定必须仍能识别（依赖平台原文）
    assert is_duplicate_name_error(result["code"], result["platformMessage"]) is True
    assert "同抖音号已满" not in result["message"]
