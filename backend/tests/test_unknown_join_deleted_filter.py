"""「入池时间未知素材明细」剔除已删除素材的回归测试（离线，SQLite 内存库）。

线上问题（2026-12-20 截图）：明细里混进了 material_status=DELETED 的素材，
它们平台报表里必然没有创建时间，既不应出现在明细，也不应计入「另有 N 条」。
判定用前缀 DELETE*，兼容 DELETED / DELETE，同时不能误伤 DELIVERY_OK。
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
from app.services import live_board_service, material_pool_service

TZ_CN = timezone(timedelta(hours=8))
ADVERTISER_ID = "1750433182156815"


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


def _seed(db) -> None:
    db.add(
        Advertiser(
            advertiser_id=ADVERTISER_ID,
            name="测试店铺",
            status="active",
            auth_status="authorized",
        )
    )
    now = utcnow()
    rows = [
        # material_id, status, in_plan, pool_joined_at
        ("m_deleted", "DELETED", True, None),
        ("m_delete", "DELETE", True, None),
        ("m_delete_lower", " deleted ", True, None),
        ("m_ok", "DELIVERY_OK", True, None),
        ("m_not", "DELIVERY_NOT", True, None),
        ("m_exclude", "EXCLUDE", True, None),
        ("m_empty", "", True, None),
        # 已知入池时间：本来就不在明细里
        ("m_joined", "DELIVERED", True, now - timedelta(days=1)),
        # 未加入投放：不在明细里
        ("m_unadded", "DELETED", False, None),
    ]
    for material_id, status, in_plan, joined in rows:
        db.add(
            LiveMaterialPoolItem(
                advertiser_id=ADVERTISER_ID,
                material_id=material_id,
                source="aweme",
                in_plan=in_plan,
                material_status=status,
                audit_status="PASS" if status == "DELIVERY_OK" else "",
                title=material_id,
                first_seen_at=now,
                last_seen_at=now,
                pool_joined_at=joined,
                seen=True,
            )
        )
    db.commit()


def test_unknown_join_materials_excludes_deleted(db):
    _seed(db)
    result = live_board_service.unknown_join_materials(db, [ADVERTISER_ID], page=1, page_size=50)
    ids = {item["materialId"] for item in result["items"]}

    assert "m_deleted" not in ids
    assert "m_delete" not in ids
    assert "m_delete_lower" not in ids
    # DELIVERY_OK / DELIVERY_NOT / EXCLUDE / 空状态都必须保留，不能被前缀误伤
    assert {"m_ok", "m_not", "m_exclude", "m_empty"} <= ids
    # total 与 items 同口径，且不含已删除的 3 条
    assert result["total"] == len(result["items"]) == 4


def test_unknown_join_total_matches_card_count(db):
    """明细 total 必须等于大屏卡片提示的 unknownJoinCount。"""
    _seed(db)
    flags = {"m_ok": {"inPlan": True, "materialStatus": "DELIVERY_OK"}}
    window_start = datetime.now(TZ_CN).replace(hour=0, minute=0, second=0, microsecond=0)
    card = material_pool_service.new_materials(db, ADVERTISER_ID, window_start, flags)
    detail = live_board_service.unknown_join_materials(db, [ADVERTISER_ID], page=1, page_size=50)
    assert card["unknownJoinCount"] == detail["total"] == 4


def test_deleted_status_predicate_is_prefix_and_safe():
    assert material_pool_service.is_deleted_status("DELETED")
    assert material_pool_service.is_deleted_status("DELETE")
    assert material_pool_service.is_deleted_status(" deleted ")
    assert not material_pool_service.is_deleted_status("DELIVERY_OK")
    assert not material_pool_service.is_deleted_status("DELIVERY_NOT")
    assert not material_pool_service.is_deleted_status("")
    assert not material_pool_service.is_deleted_status(None)


def test_unknown_join_reason_still_marks_deleted_invalid(db):
    """明细已过滤 DELETE*，但原因判定函数本身仍要能识别（供其它调用方使用）。"""
    _seed(db)
    row = db.query(LiveMaterialPoolItem).filter_by(material_id="m_deleted").one()
    assert live_board_service._unknown_join_reason(row) == "MATERIAL_INVALID"
    ok = db.query(LiveMaterialPoolItem).filter_by(material_id="m_ok").one()
    assert live_board_service._unknown_join_reason(ok) == "REPORT_NO_CREATE_TIME"
