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
from app.db.base import Base
from app.models.advertising import Advertiser
from app.models.live import LiveMaterialPoolItem
from app.schemas import BoostPreviewRequest
from app.services import (
    auto_boost_service,
    boost_service,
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


def test_persist_records_pool_joined_at_without_touching_first_seen(db):
    now = utcnow()
    material_pool_service._persist(db, "adv", {"m1": _merged_item()}, now)
    db.commit()
    row = db.query(LiveMaterialPoolItem).filter_by(material_id="m1").one()
    assert row.first_seen_at == now
    assert row.pool_joined_at == now
    assert row.pool_joined_source == "local_observed"

    # 第二轮平台给了创建时间：入池时间升级为平台参考值，first_seen_at 不动
    later = now + timedelta(minutes=5)
    material_pool_service._persist(
        db, "adv", {"m1": _merged_item(createTime="2026-12-01 08:00:00")}, later
    )
    db.commit()
    db.refresh(row)
    assert row.first_seen_at == now
    expected = datetime(2026, 12, 1, 0, 0, 0)  # 北京时间 08:00 → UTC 00:00
    assert row.pool_joined_at == expected
    assert row.pool_joined_source == "report_create_time"
    assert row.material_created_at == expected


def test_sync_material_create_times_backfills_pool_from_report(db):
    """报表里的 material_create_time_v2 回写素材池：创建时间与入池时间一次补齐。"""
    db.add(_pool_item("m2", pool_joined_at=utcnow(), pool_joined_source="local_observed"))
    db.commit()

    changed = material_pool_service.sync_material_create_times(
        db, "adv", [{"materialId": "m2", "createTime": "2026-12-18 08:39:11"}]
    )
    db.commit()
    row = db.query(LiveMaterialPoolItem).filter_by(material_id="m2").one()
    assert changed >= 1
    assert row.material_created_at == datetime(2026, 12, 18, 0, 39, 11)
    assert row.pool_joined_at == datetime(2026, 12, 18, 0, 39, 11)
    assert row.pool_joined_source == "report_create_time"
    assert row.first_seen_at is not None


def test_new_materials_counts_today_pool_entries_not_platform_create_time(db):
    """旧口径按 material_created_at 统计；新口径只认入池时间落在今天的素材。"""
    today_start_cn = datetime.now(TZ_CN).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).replace(tzinfo=None)
    now = utcnow()
    db.add(
        _pool_item(
            "today_joined",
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
    db.add(_pool_item("unknown_joined", pool_joined_at=None))
    db.commit()

    result = material_pool_service.new_materials(db, "adv", today_start_cn, {"x": {}})
    assert result["total"] == 1
    assert result["added"] == 1
    assert result["unadded"] == 0
    assert result["localObservedCount"] == 1
    assert result["unknownJoinCount"] == 1
