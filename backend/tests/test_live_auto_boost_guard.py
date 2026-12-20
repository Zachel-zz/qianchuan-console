"""开播立即轮 / 入池时间口径 / 追投前剔除脏素材 的回归测试（离线，SQLite 内存库）。

覆盖线上 19:31:06 与 11:02:42 两次追投被一条不可调控素材整批拦死的问题：
- 候选必须用当轮新鲜的可调控集合逐条校验，非法素材单独剔除；
- 开播状态变更要立即触发一轮自动化；
- 「当天新增素材数」改按入池时间（pool_joined_at）统计，历史存量保持未知。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.clock import utcnow
from app.core.config import settings
from app.datasource import qianchuan as qc
from app.datasource.base import SourceStatus
from app.db.base import Base
from app.models.advertising import Advertiser
from app.models.live import LiveAutoStopRun, LiveMaterialPoolDeploy, LiveMaterialPoolItem
from app.schemas import BoostPreviewRequest
from app.services import (
    auto_boost_service,
    auto_stop_service,
    boost_service,
    control_task_snapshot_service,
    live_board_service,
    live_scheduler,
    material_board_service,
    material_pool_service,
)

TZ_CN = timezone(timedelta(hours=8))
ADVERTISER_ID = "1750433182156815"
PLAN_ID = "1765583559262259"
VALID_ID = "7720435404037832747"
DIRTY_ID = "7720412577596145700"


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


def _pool_item(material_id: str, **kwargs) -> LiveMaterialPoolItem:
    now = utcnow()
    payload = {
        "advertiser_id": "adv",
        "material_id": material_id,
        "source": "local",
        "in_plan": True,
        "material_status": "DELIVERY_OK",
        "audit_status": "PASS",
        "title": "",
        "cover_url": "",
        "first_seen_at": now,
        "last_seen_at": now,
        "seen": True,
    }
    payload.update(kwargs)
    return LiveMaterialPoolItem(**payload)


def _merged_item(**kwargs) -> dict:
    item = {
        "source": "local",
        "inPlan": True,
        "status": "DELIVERY_OK",
        "auditStatus": "PASS",
        "title": "测试素材",
        "coverUrl": "",
        "duration": 15,
        "costToday": 0,
    }
    item.update(kwargs)
    return item


def _payload(material_ids: list[str]) -> BoostPreviewRequest:
    return BoostPreviewRequest(
        advertiserId=ADVERTISER_ID,
        materialIds=material_ids,
        mode="scale",
        budget=100,
        duration=4,
        controlType="live_boost",
        targetType="video",
        planId=PLAN_ID,
        planName="中开KEIGAN服饰旗舰店",
    )


# ---------------- 追投前剔除脏素材 ----------------


def test_split_controllable_keeps_valid_and_drops_dirty():
    kept, dropped = auto_boost_service._split_controllable(
        [DIRTY_ID, VALID_ID], {VALID_ID}
    )
    assert kept == [VALID_ID]
    assert dropped == [DIRTY_ID]


def test_validate_uses_fresh_allowed_set_instead_of_stale_pool(db):
    """允许集合由调用方传入时，不再读 5 分钟滞后的素材池，合法素材不会被一起拦死。"""
    _add_account(db)
    account, material_ids, normalized, error = boost_service._validate(
        db, _payload([VALID_ID]), allowed_material_ids={VALID_ID}
    )
    assert error == ""
    assert account is not None
    assert material_ids == [VALID_ID]
    assert normalized["planId"] == PLAN_ID


def test_validate_still_reports_invalid_material_when_no_override(db, monkeypatch):
    """手动入口没有传新鲜集合时保持原行为：非法素材给出明确错误文案。"""
    _add_account(db)
    monkeypatch.setattr(
        material_board_service,
        "live_plan_material_ids",
        lambda db_, advertiser_id, fresh=False: (set(), ""),
    )
    _, _, _, error = boost_service._validate(db, _payload([VALID_ID]))
    assert VALID_ID in error
    assert "可调控素材" in error


def test_live_plan_material_ids_fresh_bypasses_pool(db, monkeypatch):
    """fresh=True 必须跳过素材池、按 ttl=0 回源，避免拿滞后集合误杀刚 add 的素材。"""
    db.add(_pool_item("999999"))
    db.commit()
    captured: dict = {}

    monkeypatch.setattr(material_board_service, "_access_token", lambda db_: "token")
    monkeypatch.setattr(
        material_board_service, "_ad_ids", lambda advertiser_id, token: (["1"], "")
    )

    def _fake_collect(token, advertiser_id, ad_ids, marketing_goal, ttl=None):
        captured["ttl"] = ttl
        return {VALID_ID}, ""

    monkeypatch.setattr(material_board_service, "_collect_plan_material_ids", _fake_collect)

    allowed, error = material_board_service.live_plan_material_ids(
        db, ADVERTISER_ID, fresh=True
    )
    assert error == ""
    assert allowed == {VALID_ID}
    assert captured["ttl"] == 0.0


# ---------------- 开播立即触发 ----------------


def test_status_cycle_triggers_immediate_automation(monkeypatch):
    monkeypatch.setattr(
        live_scheduler.live_status_service,
        "probe_accounts",
        lambda db: {"changed": 1, "opened": [ADVERTISER_ID]},
    )
    monkeypatch.setattr(live_scheduler, "_snapshot_health_check", lambda: None)
    live_scheduler._automation_pending.clear()
    with live_scheduler._automation_guard:
        live_scheduler._automation_reasons.clear()
        live_scheduler._automation_accounts.clear()

    live_scheduler._status_cycle()

    assert live_scheduler._automation_pending.is_set()
    with live_scheduler._automation_guard:
        assert "live_start" in live_scheduler._automation_reasons
        assert live_scheduler._automation_accounts == {ADVERTISER_ID}


def test_status_cycle_without_open_does_not_trigger_automation(monkeypatch):
    monkeypatch.setattr(
        live_scheduler.live_status_service,
        "probe_accounts",
        lambda db: {"changed": 0, "opened": []},
    )
    monkeypatch.setattr(live_scheduler, "_snapshot_health_check", lambda: None)
    live_scheduler._automation_pending.clear()
    with live_scheduler._automation_guard:
        live_scheduler._automation_reasons.clear()
        live_scheduler._automation_accounts.clear()

    live_scheduler._status_cycle()

    assert not live_scheduler._automation_pending.is_set()


# ---------------- 入池时间口径 ----------------

def _deploy_marker(db, at: datetime) -> None:
    db.add(LiveMaterialPoolDeploy(id=1, deployed_at=at, note="test"))
    db.commit()


def test_persist_new_row_after_deploy_records_local_join_and_freezes(db):
    """部署后首次观测到 in_plan=1 的新素材：直接写入池时间，之后固定不再改写。"""
    now = utcnow()
    _deploy_marker(db, now - timedelta(hours=1))

    material_pool_service._persist(db, "adv", {"m1": _merged_item()}, now)
    db.commit()
    row = db.query(LiveMaterialPoolItem).filter_by(material_id="m1").one()
    assert row.first_seen_at == now
    assert row.pool_joined_at == now
    assert row.pool_joined_source == "local_observed"

    # 后续报表给了创建时间：只补材料创建时间，入池时间（创建时间列展示值）保持固定
    later = now + timedelta(minutes=5)
    material_pool_service._persist(
        db, "adv", {"m1": _merged_item(createTime="2026-12-01 08:00:00")}, later
    )
    db.commit()
    db.refresh(row)
    assert row.first_seen_at == now
    assert row.pool_joined_at == now
    assert row.pool_joined_source == "local_observed"
    assert row.material_created_at == datetime(2026, 12, 1, 0, 0, 0)


def test_persist_history_row_never_gets_today_join_time(db):
    """历史行（部署基线之前首次观测）即使现在在投，也不能被盖上「今天」。"""
    now = utcnow()
    _deploy_marker(db, now)
    db.add(
        _pool_item(
            "hist",
            first_seen_at=now - timedelta(days=3),
            pool_joined_at=None,
            pool_joined_source="",
        )
    )
    db.commit()

    material_pool_service._persist(db, "adv", {"hist": _merged_item()}, now)
    db.commit()
    row = db.query(LiveMaterialPoolItem).filter_by(material_id="hist").one()
    assert row.pool_joined_at is None
    assert row.pool_joined_source == ""

    # 只能由素材报表创建时间回填（一次性），且回填后固定
    material_pool_service.sync_material_create_times(
        db, "adv", [{"materialId": "hist", "createTime": "2026-12-10 09:00:00"}]
    )
    db.commit()
    db.refresh(row)
    assert row.pool_joined_at == datetime(2026, 12, 10, 1, 0, 0)
    assert row.pool_joined_source == "report_create_time"
    material_pool_service._persist(db, "adv", {"hist": _merged_item()}, now + timedelta(minutes=5))
    db.commit()
    db.refresh(row)
    assert row.pool_joined_at == datetime(2026, 12, 10, 1, 0, 0)


def test_sync_material_create_times_does_not_overwrite_frozen_values(db):
    """创建时间/入池时间写入一次后固定：已有值不再回写。"""
    joined = utcnow()
    db.add(
        _pool_item(
            "local_row",
            first_seen_at=joined,
            pool_joined_at=joined,
            pool_joined_source="local_observed",
        )
    )
    db.add(
        _pool_item(
            "report_row",
            material_created_at=joined,
            pool_joined_at=joined,
            pool_joined_source="report_create_time",
        )
    )
    db.commit()

    changed = material_pool_service.sync_material_create_times(
        db,
        "adv",
        [
            {"materialId": "local_row", "createTime": "2026-12-18 08:39:11"},
            {"materialId": "report_row", "createTime": "2026-12-18 08:39:11"},
        ],
    )
    db.commit()
    local = db.query(LiveMaterialPoolItem).filter_by(material_id="local_row").one()
    report = db.query(LiveMaterialPoolItem).filter_by(material_id="report_row").one()
    assert local.pool_joined_at == joined
    assert local.pool_joined_source == "local_observed"
    assert local.material_created_at == datetime(2026, 12, 18, 0, 39, 11)
    assert report.pool_joined_at == joined
    assert report.pool_joined_source == "report_create_time"
    # 只有补了创建时间的那一行算变更
    assert changed == 1


def test_migration_clears_history_rows_and_is_idempotent(tmp_path, monkeypatch):
    """迁移：清掉历史行的本地入池时间，保留部署后的行；重复执行结果一致。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.db.init_db as init_db

    engine = create_engine(f"sqlite:///{tmp_path / 'migrate.db'}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    now = utcnow()
    session = factory()
    session.add(
        _pool_item(
            "history",
            first_seen_at=now - timedelta(days=3),
            pool_joined_at=now,
            pool_joined_source="local_observed",
        )
    )
    session.add(
        _pool_item(
            "post_deploy",
            first_seen_at=now + timedelta(minutes=1),
            pool_joined_at=now + timedelta(minutes=1),
            pool_joined_source="local_observed",
        )
    )
    session.commit()
    session.close()

    monkeypatch.setattr(init_db, "SessionLocal", factory)
    init_db._migrate_material_pool_join()
    init_db._migrate_material_pool_join()

    session = factory()
    history = session.query(LiveMaterialPoolItem).filter_by(material_id="history").one()
    post = session.query(LiveMaterialPoolItem).filter_by(material_id="post_deploy").one()
    baseline = session.get(LiveMaterialPoolDeploy, 1)
    assert history.pool_joined_at is None
    assert history.pool_joined_source == ""
    assert post.pool_joined_at is not None
    assert post.pool_joined_source == "local_observed"
    assert baseline is not None
    first_deploy = baseline.deployed_at
    session.close()

    init_db._migrate_material_pool_join()
    session = factory()
    assert session.get(LiveMaterialPoolDeploy, 1).deployed_at == first_deploy
    assert (
        session.query(LiveMaterialPoolItem).filter_by(material_id="history").one().pool_joined_at
        is None
    )
    session.close()
    engine.dispose()


def test_utc_window_converts_beijing_dates():
    """日期筛选按北京时间自然日，转库内 UTC 时首尾各偏移 8 小时。"""
    from app.api.v1.batch import _utc_window

    start, end = _utc_window("2026-12-18", "2026-12-18")
    assert start == datetime(2026, 12, 17, 16, 0, 0)
    assert end == datetime(2026, 12, 18, 16, 0, 0)
    assert _utc_window("", "") == (None, None)


def test_new_materials_counts_post_deploy_local_rows_and_excludes_history(db):
    """当天新增 = 报表口径 + 部署后本地观测口径；历史行误标 local_observed 要排除。"""
    today_start_cn = datetime.now(TZ_CN).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).replace(tzinfo=None)
    now = utcnow()
    _deploy_marker(db, now - timedelta(hours=1))
    db.add(
        _pool_item(
            "report_today",
            material_created_at=now,
            pool_joined_at=now,
            pool_joined_source="report_create_time",
        )
    )
    db.add(
        _pool_item(
            "local_today",
            first_seen_at=now,
            pool_joined_at=now,
            pool_joined_source="local_observed",
        )
    )
    # 历史行被误标成 local_observed：first_seen 早于部署基线，必须排除
    db.add(
        _pool_item(
            "history_mislabeled",
            first_seen_at=now - timedelta(days=3),
            pool_joined_at=now,
            pool_joined_source="local_observed",
        )
    )
    db.add(
        _pool_item(
            "old_joined_created_today",
            # 平台创建时间是今天，但早在 5 天前就入池：不能算今天新增
            material_created_at=now,
            pool_joined_at=now - timedelta(days=5),
            pool_joined_source="report_create_time",
        )
    )
    db.add(_pool_item("unknown_joined", pool_joined_at=None, pool_joined_source=""))
    db.commit()

    result = material_pool_service.new_materials(db, "adv", today_start_cn, {"x": {}})
    assert result["total"] == 2
    assert result["added"] == 2
    assert result["unadded"] == 0
    assert result["unknownJoinCount"] == 1


# ---------------- 创建时间解析 / 判定流水分页 ----------------


def test_parse_create_time_accepts_report_formats():
    """报表日期字段可能是秒级/毫秒级时间戳或多种文本格式，都要能解析。"""
    parse = material_pool_service._parse_create_time
    assert parse("2026-12-18 08:39:11") == datetime(2026, 12, 18, 8, 39, 11)
    assert parse("2026-12-18 08:39") == datetime(2026, 12, 18, 8, 39)
    assert parse("2026-12-18") == datetime(2026, 12, 18, 0, 0)
    assert parse("2026-12-18T08:39:11") == datetime(2026, 12, 18, 8, 39, 11)
    assert parse("2026/12/18 08:39:11") == datetime(2026, 12, 18, 8, 39, 11)
    assert parse("") is None
    assert parse("-") is None
    moment = datetime(2026, 12, 18, 8, 39, 11, tzinfo=TZ_CN)
    assert parse(str(int(moment.timestamp()))) == datetime(2026, 12, 18, 8, 39, 11)
    assert parse(str(int(moment.timestamp() * 1000))) == datetime(2026, 12, 18, 8, 39, 11)


def test_auto_stop_runs_paginates_and_filters_by_date(db):
    base = datetime(2026, 12, 18, 2, 0, 0)
    for index in range(3):
        db.add(
            LiveAutoStopRun(
                advertiser_id="adv",
                scenario="STOP_SESSION_LOW_ROI",
                rule="STOP_SESSION_LOW_ROI",
                plan_id=f"p{index}",
                session_start_at="2026-12-18 10:00:00",
                hour_index=1,
                status="triggered",
                created_at=base + timedelta(hours=index),
            )
        )
    db.add(
        LiveAutoStopRun(
            advertiser_id="adv",
            scenario="STOP_SESSION_LOW_ROI",
            rule="STOP_SESSION_LOW_ROI",
            plan_id="old",
            session_start_at="2026-12-15 10:00:00",
            hour_index=1,
            status="triggered",
            created_at=base - timedelta(days=3),
        )
    )
    db.commit()

    first = auto_stop_service.runs(
        db,
        advertiser_id="adv",
        start=base - timedelta(hours=1),
        end=base + timedelta(days=1),
        page=1,
        page_size=2,
    )
    assert first["total"] == 3
    assert len(first["items"]) == 2
    assert first["pageSize"] == 2
    second = auto_stop_service.runs(
        db,
        advertiser_id="adv",
        start=base - timedelta(hours=1),
        end=base + timedelta(days=1),
        page=2,
        page_size=2,
    )
    assert len(second["items"]) == 1
    # 不传区间时包含历史行
    all_rows = auto_stop_service.runs(db, advertiser_id="adv", page=1, page_size=10)
    assert all_rows["total"] == 4


# ---------------- 创建时间服务端排序 / 追投状态快照 ----------------


def test_live_library_sorts_by_create_time_across_pages(db, monkeypatch):
    """创建时间排序必须全量排序后再分页（不能只排当前页），空值固定最后。"""
    monkeypatch.setattr(
        material_board_service,
        "live_plan_material_ids",
        lambda db_, advertiser_id, fresh=False: ({"1", "2", "3", "4"}, ""),
    )
    base = datetime(2026, 12, 18, 0, 0, 0)
    for index, material_id in enumerate(["1", "2", "3"]):
        db.add(
            _pool_item(
                material_id,
                pool_joined_at=base + timedelta(hours=index),
                pool_joined_source="report_create_time",
                cost_today=100 - index,
            )
        )
    db.add(_pool_item("4", pool_joined_at=None, pool_joined_source="", cost_today=1))
    db.commit()

    asc_first = material_pool_service.live_library_page(
        db, "adv", sort="create_time", order="asc", page=1, page_size=2
    )
    assert [item["materialId"] for item in asc_first["items"]] == ["1", "2"]
    asc_second = material_pool_service.live_library_page(
        db, "adv", sort="create_time", order="asc", page=2, page_size=2
    )
    # 空值固定排最后，不随升序插到前面
    assert [item["materialId"] for item in asc_second["items"]] == ["3", "4"]

    desc_first = material_pool_service.live_library_page(
        db, "adv", sort="create_time", order="desc", page=1, page_size=2
    )
    assert [item["materialId"] for item in desc_first["items"]] == ["3", "2"]
    # 不传 sort 时保持默认「消耗从高到低」
    default = material_pool_service.live_library_page(db, "adv", page=1, page_size=2)
    assert [item["materialId"] for item in default["items"]] == ["1", "2"]


def test_control_task_snapshot_ttl_and_invalidate(monkeypatch):
    control_task_snapshot_service.clear_all()
    key = control_task_snapshot_service.cache_key("adv", "plan", "LIVE_PROM_GOODS", "", False)
    control_task_snapshot_service.put(key, {"items": [{"taskId": "t1"}]})

    entry = control_task_snapshot_service.get(key)
    assert entry["payload"]["items"] == [{"taskId": "t1"}]
    assert control_task_snapshot_service.is_stale(entry) is False

    # TTL 调成 0：同一份快照立即视为过期，但仍可返回（先快照后刷新）
    monkeypatch.setattr(control_task_snapshot_service, "CACHE_TTL_SECONDS", 0.0)
    entry = control_task_snapshot_service.get(key)
    assert control_task_snapshot_service.is_stale(entry) is True
    assert control_task_snapshot_service.meta(entry)["stale"] is True
    assert control_task_snapshot_service.meta(entry)["cacheTtlSeconds"] == 0

    assert control_task_snapshot_service.invalidate("other") == 0
    assert control_task_snapshot_service.invalidate("adv") == 1
    assert control_task_snapshot_service.get(key) is None
    control_task_snapshot_service.clear_all()


def test_control_task_snapshot_refresh_async_updates_and_dedupes():
    import threading
    import time

    control_task_snapshot_service.clear_all()
    key = control_task_snapshot_service.cache_key("adv", "plan", "LIVE_PROM_GOODS", "", False)
    control_task_snapshot_service.put(key, {"items": []})
    started = threading.Event()
    release = threading.Event()

    def _loader():
        started.set()
        release.wait(2)
        return {"items": [{"taskId": "t2"}]}

    assert control_task_snapshot_service.refresh_async(key, _loader) is True
    assert started.wait(1)
    # 同一 key 刷新中不再起第二个线程
    assert control_task_snapshot_service.refresh_async(key, _loader) is False
    release.set()
    for _ in range(100):
        entry = control_task_snapshot_service.get(key)
        if entry and entry["payload"]["items"]:
            break
        time.sleep(0.02)
    assert control_task_snapshot_service.get(key)["payload"]["items"] == [{"taskId": "t2"}]
    control_task_snapshot_service.clear_all()


# ---------------- 入池时间未知明细 ----------------


def test_unknown_join_materials_reason_codes_and_pagination(db):
    """原因只按字段判定：不可见 / 失效 / 报表没给 / 无法判定，且只返回本账户范围。"""
    db.add(
        Advertiser(
            advertiser_id="adv",
            name="测试店铺",
            status="active",
            auth_status="authorized",
        )
    )
    now = utcnow()
    db.add(
        _pool_item(
            "gone",
            seen=False,
            material_status="DELIVERY_OK",
            pool_joined_at=None,
            last_seen_at=now - timedelta(hours=1),
        )
    )
    db.add(
        _pool_item(
            "deleted",
            material_status="DELETED",
            pool_joined_at=None,
            last_seen_at=now - timedelta(hours=2),
        )
    )
    db.add(
        _pool_item(
            "no_time",
            material_status="DELIVERY_OK",
            pool_joined_at=None,
            last_seen_at=now - timedelta(hours=3),
        )
    )
    db.add(
        _pool_item(
            "no_status",
            material_status="",
            pool_joined_at=None,
            last_seen_at=now - timedelta(hours=4),
        )
    )
    # 有入池时间的不算未知；其它账户的不在范围
    db.add(
        _pool_item(
            "known",
            material_status="DELIVERY_OK",
            pool_joined_at=now - timedelta(hours=5),
        )
    )
    db.add(
        _pool_item(
            "other_adv",
            advertiser_id="adv-other",
            material_status="DELIVERY_OK",
            pool_joined_at=None,
        )
    )
    db.commit()

    first = live_board_service.unknown_join_materials(db, ["adv"], page=1, page_size=2)
    # 已删除（DELETED/DELETE*）不进未知明细：平台报表里必然没有创建时间
    assert first["total"] == 3
    assert first["pageSize"] == 2
    assert len(first["items"]) == 2
    # 按最后可见倒序：先 gone，再 no_time（deleted 已被过滤）
    assert [item["materialId"] for item in first["items"]] == ["gone", "no_time"]
    assert first["items"][0]["reasonCode"] == "MATERIAL_GONE"
    assert first["items"][0]["advertiserName"] == "测试店铺"
    assert first["items"][1]["reasonCode"] == "REPORT_NO_CREATE_TIME"

    second = live_board_service.unknown_join_materials(db, ["adv"], page=2, page_size=2)
    assert [item["materialId"] for item in second["items"]] == ["no_status"]
    assert [item["reasonCode"] for item in second["items"]] == ["UNKNOWN"]
    # 字段完整
    item = second["items"][0]
    for key in (
        "advertiserId",
        "advertiserName",
        "materialId",
        "title",
        "inPlan",
        "materialStatus",
        "auditStatus",
        "seen",
        "lastSeenAt",
        "materialCreatedAt",
        "poolJoinedAt",
        "poolJoinedSource",
        "reasonCode",
    ):
        assert key in item

    assert live_board_service.unknown_join_materials(db, [], page=1, page_size=10)["total"] == 0


# ---------------- 40 个在投任务本地阈值：客户端按抖音号下的计划集合逐条求和（ad_id 必填） ----------------


class _ControlTaskSource(qc.QianchuanSource):
    """假真实源：调控任务列表按 scene 返回指定条数，其余取数走固定应答，全程不联网。"""

    def __init__(self, counts: dict[str, int] | None = None, error: str = ""):
        super().__init__(db=None, access_token="token")
        self.counts = counts or {}
        self.error = error
        self.requests: list[dict] = []

    def _get_api(self, path, params, ttl=None, max_wait=None):  # noqa: D102 - 测试替身
        self.requests.append(dict(params))
        if self.error:
            return {"status": SourceStatus.ERROR, "code": 40100, "message": self.error}
        scene = str(params.get("scene") or "")
        total = int(self.counts.get(scene, 0))
        page = int(params.get("page") or 1)
        size = qc.CONTROL_TASK_PAGE_SIZE
        start = (page - 1) * size
        rows = [
            {"id": f"{scene}-{index}"}
            for index in range(start, min(total, start + size))
        ]
        return {
            "status": SourceStatus.OK if rows else SourceStatus.EMPTY,
            "data": {"task_list": rows},
        }

    def fetch_delivery_status(self, advertiser_id):
        # control_task/list 的 ad_id 必填：需要给出计划 ID 才能逐计划汇总在投任务数
        return {
            "status": SourceStatus.OK,
            "data": {"status": "DELIVERY_OK", "budget": 100000, "plan_id": PLAN_ID},
        }

    def _fetch_live_plan_list(self, advertiser_id):
        # D37：直播按抖音号下全部计划汇总，替身固定一条计划，避免联网取 uni_promotion/list
        return {
            "status": SourceStatus.OK,
            "plans": [{"ad_info": {"id": PLAN_ID, "status": "DELIVERY_OK"}}],
        }

    def fetch_balance(self, advertiser_id):
        return {"status": SourceStatus.OK, "data": {"balance": 100000, "source": "test"}}


def _use_control_source(monkeypatch, source) -> None:
    monkeypatch.setattr(boost_service, "get_metrics_source", lambda db_: source)
    monkeypatch.setattr(settings, "data_source", "qianchuan")
    monkeypatch.setattr(settings, "boost_real_execute", True)


def test_active_task_limit_counts_all_plans_of_same_douyin_account(db, monkeypatch):
    """A 计划 30 个 + B 计划 25 个 = 同一抖音号 55 个：必须拦截，且不按单计划漏放。"""
    _add_account(db)
    source = _ControlTaskSource({"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 25})
    _use_control_source(monkeypatch, source)

    result = boost_service.build_preview(
        db, _payload([VALID_ID]), light=True, allowed_material_ids={VALID_ID}
    )

    assert result["activeTaskCount"] == 55
    assert "ACTIVE_TASK_LIMIT" in result["blockerCodes"]
    assert any("在投调控任务" in item for item in result["blockers"])
    # 汇总请求必须按计划维度：control_task/list 的 ad_id 必填（P0-5 前提已否证）
    assert source.requests
    assert all(item.get("ad_id") == PLAN_ID for item in source.requests)


def test_active_task_limit_warns_when_near_limit(db, monkeypatch):
    """39 个（A30+B9）只警告不阻断：仍是可提交状态。"""
    _add_account(db)
    source = _ControlTaskSource({"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 9})
    _use_control_source(monkeypatch, source)

    result = boost_service.build_preview(
        db, _payload([VALID_ID]), light=True, allowed_material_ids={VALID_ID}
    )

    assert result["activeTaskCount"] == 39
    assert "ACTIVE_TASK_LIMIT" not in result["blockerCodes"]
    assert any("在投调控任务" in item and "接近" in item for item in result["warnings"])


def test_active_task_count_adapter_error_blocks_instead_of_passing(db, monkeypatch):
    """取数失败不能当成 0 个放行：阻断并要求稍后重试。"""
    _add_account(db)
    source = _ControlTaskSource(error="40100 请求过于频繁")
    _use_control_source(monkeypatch, source)

    result = boost_service.build_preview(
        db, _payload([VALID_ID]), light=True, allowed_material_ids={VALID_ID}
    )

    assert result["activeTaskCount"] is None
    assert result["activeTaskCountState"] == "unavailable"
    assert "ACTIVE_TASK_COUNT_UNKNOWN" in result["blockerCodes"]
    assert any("无法确认本账户（同一抖音号）在投任务数" in item for item in result["blockers"])


def test_active_task_count_adapter_exception_also_blocks(db, monkeypatch):
    """适配层抛异常同样不能放行（异常不等于 0 个）。"""
    _add_account(db)
    source = _ControlTaskSource()

    def _boom(advertiser_id, marketing_goal, plan_ids=None, max_wait=None):
        raise RuntimeError("network down")

    monkeypatch.setattr(source, "count_active_control_tasks", _boom)
    _use_control_source(monkeypatch, source)

    result = boost_service.build_preview(
        db, _payload([VALID_ID]), light=True, allowed_material_ids={VALID_ID}
    )

    assert "ACTIVE_TASK_COUNT_UNKNOWN" in result["blockerCodes"]
    assert any("无法确认本账户（同一抖音号）在投任务数" in item for item in result["blockers"])


def test_count_active_control_tasks_sums_scenes_per_plan():
    """适配层：按计划（ad_id 必填）逐条查、两个 scene 求和；失败时返回 partial=True 而不是 0。

    P0-5 前提已被数据口径否证：平台没有账户/抖音号维度的任务列表，
    「同一抖音号」只能由客户端遍历该抖音号下的计划集合并求和。
    """
    source = _ControlTaskSource({"MATERIAL_ADD_BUDGET": 30, "SMART_BOOST": 25})
    count, partial, message = source.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )
    assert (count, partial, message) == (55, False, "")
    assert source.requests
    assert all(item.get("ad_id") == PLAN_ID for item in source.requests)

    broken = _ControlTaskSource(error="接口不可用")
    count, partial, message = broken.count_active_control_tasks(
        ADVERTISER_ID, "LIVE_PROM_GOODS"
    )
    assert count is None
    assert partial is True
    assert "接口不可用" in message
