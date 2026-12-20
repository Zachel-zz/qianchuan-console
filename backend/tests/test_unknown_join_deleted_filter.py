"""「入池时间未知素材明细」剔除已删除素材 + 单账户过滤的回归测试（离线，SQLite 内存库）。

线上问题（2026-12-20 截图）：明细里混进了 material_status=DELETED 的素材，
它们平台报表里必然没有创建时间，既不应出现在明细，也不应计入「另有 N 条」。
判定用前缀 DELETE*，兼容 DELETED / DELETE，同时不能误伤 DELIVERY_OK。

补充：明细按全部可见账户统计时，条数与单账户卡片的「另有 N 条」对不上，
因此接口新增可选 advertiserId；传了只统计该账户，且 total 必须等于该账户
卡片的 unknownJoinCount（DELETE* 剔除规则同时生效）。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  注册全部 ORM 表
from app.api.deps import get_current_user
from app.api.v1 import live as live_api
from app.core.clock import utcnow
from app.db.base import Base
from app.db.session import get_db
from app.models.advertising import Advertiser
from app.models.live import LiveMaterialPoolItem
from app.services import live_board_service, material_pool_service

TZ_CN = timezone(timedelta(hours=8))
ADVERTISER_ID = "1750433182156815"
OTHER_ADVERTISER_ID = "1750433182156816"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _pool_row(
    advertiser_id: str,
    material_id: str,
    status: str,
    in_plan: bool,
    joined: datetime | None,
    now: datetime,
) -> LiveMaterialPoolItem:
    return LiveMaterialPoolItem(
        advertiser_id=advertiser_id,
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


def _seed(db) -> None:
    db.add(
        Advertiser(
            advertiser_id=ADVERTISER_ID,
            name="测试店铺",
            status="active",
            auth_status="authorized",
        )
    )
    db.add(
        Advertiser(
            advertiser_id=OTHER_ADVERTISER_ID,
            name="测试店铺二",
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
        db.add(_pool_row(ADVERTISER_ID, material_id, status, in_plan, joined, now))
    # 第二个账户：用于验证「不传 = 全部可见账户」「传了 = 只统计该账户」
    other_rows = [
        ("o_ok", "DELIVERY_OK", True, None),
        ("o_not", "DELIVERY_NOT", True, None),
        ("o_deleted", "DELETED", True, None),
        ("o_joined", "DELIVERY_OK", True, now - timedelta(hours=2)),
    ]
    for material_id, status, in_plan, joined in other_rows:
        db.add(_pool_row(OTHER_ADVERTISER_ID, material_id, status, in_plan, joined, now))
    db.commit()


def _flags() -> dict:
    return {"m_ok": {"inPlan": True, "materialStatus": "DELIVERY_OK"}}


def _window_start() -> datetime:
    return datetime.now(TZ_CN).replace(hour=0, minute=0, second=0, microsecond=0)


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


def test_unknown_join_without_advertiser_filter_keeps_all_accounts(db):
    """不传 advertiserId：保持现有行为，按传入的账户范围统计（含其它账户）。"""
    _seed(db)
    result = live_board_service.unknown_join_materials(
        db, [ADVERTISER_ID, OTHER_ADVERTISER_ID], page=1, page_size=50
    )
    assert result["total"] == 6
    # 两个账户都在明细里，且各自已删除的行仍被剔除
    assert {item["advertiserId"] for item in result["items"]} == {
        ADVERTISER_ID,
        OTHER_ADVERTISER_ID,
    }
    assert "o_deleted" not in {item["materialId"] for item in result["items"]}


def test_unknown_join_with_advertiser_filter_matches_card(db):
    """传 advertiserId：只统计该账户，total 必须等于该账户卡片的 unknownJoinCount。"""
    _seed(db)
    card_a = material_pool_service.new_materials(db, ADVERTISER_ID, _window_start(), _flags())
    card_b = material_pool_service.new_materials(
        db, OTHER_ADVERTISER_ID, _window_start(), _flags()
    )
    detail_a = live_board_service.unknown_join_materials(
        db, [ADVERTISER_ID, OTHER_ADVERTISER_ID], page=1, page_size=50, advertiser_id=ADVERTISER_ID
    )
    detail_b = live_board_service.unknown_join_materials(
        db, [ADVERTISER_ID, OTHER_ADVERTISER_ID], page=1, page_size=50, advertiser_id=OTHER_ADVERTISER_ID
    )

    assert card_a["unknownJoinCount"] == detail_a["total"] == 4
    assert card_b["unknownJoinCount"] == detail_b["total"] == 2
    # 明细行只属于被指定的账户，不会串账户
    assert {item["advertiserId"] for item in detail_a["items"]} == {ADVERTISER_ID}
    assert {item["advertiserId"] for item in detail_b["items"]} == {OTHER_ADVERTISER_ID}


def test_unknown_join_pagination_total_stays_with_account_filter(db):
    """分页时 total 始终是过滤后的总数，翻页只影响 rows。"""
    _seed(db)
    first = live_board_service.unknown_join_materials(
        db, [ADVERTISER_ID], page=1, page_size=3, advertiser_id=ADVERTISER_ID
    )
    second = live_board_service.unknown_join_materials(
        db, [ADVERTISER_ID], page=2, page_size=3, advertiser_id=ADVERTISER_ID
    )
    overflow = live_board_service.unknown_join_materials(
        db, [ADVERTISER_ID], page=3, page_size=3, advertiser_id=ADVERTISER_ID
    )

    assert first["total"] == second["total"] == overflow["total"] == 4
    assert len(first["items"]) == 3
    assert len(second["items"]) == 1
    assert overflow["items"] == []
    page1_ids = {item["materialId"] for item in first["items"]}
    page2_ids = {item["materialId"] for item in second["items"]}
    assert page1_ids.isdisjoint(page2_ids)
    assert page1_ids | page2_ids == {"m_ok", "m_not", "m_exclude", "m_empty"}


def test_unknown_join_account_filter_and_delete_filter_both_apply(db):
    """单账户过滤与 DELETE* 剔除同时生效：DELIVERY_OK / DELIVERY_NOT 不被误伤。"""
    _seed(db)
    detail = live_board_service.unknown_join_materials(
        db, [OTHER_ADVERTISER_ID], page=1, page_size=50, advertiser_id=OTHER_ADVERTISER_ID
    )
    items = {item["materialId"]: item for item in detail["items"]}

    assert detail["total"] == 2
    assert set(items) == {"o_ok", "o_not"}
    assert items["o_ok"]["materialStatus"] == "DELIVERY_OK"
    assert items["o_not"]["materialStatus"] == "DELIVERY_NOT"
    # 已删除素材（DELETE*）即便属于该账户也不进明细；另一账户的有效素材也不串进来
    assert "o_deleted" not in items
    assert "m_ok" not in items


def test_unknown_join_total_matches_card_count(db):
    """明细 total 必须等于大屏卡片提示的 unknownJoinCount。"""
    _seed(db)
    card = material_pool_service.new_materials(db, ADVERTISER_ID, _window_start(), _flags())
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


# ---------------------------------------------------------------------------
# 接口层：advertiserId 参数契约（环境未装 httpx，用最小 ASGI harness）
# ---------------------------------------------------------------------------

UNKNOWN_PATH = "/api/v1/dashboard/live-board/new-materials/unknown"


def _user(data_scope: str = "all", user_id: int = 1):
    permission = SimpleNamespace(code="dashboard:view")
    return SimpleNamespace(
        id=user_id,
        status="active",
        data_scope=data_scope,
        role=SimpleNamespace(permissions=[permission]),
    )


def _asgi_get(app: FastAPI, path: str, query: str = "") -> tuple[int, dict]:
    async def run():
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": query.encode(),
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        }
        await app(scope, receive, send)
        return messages

    messages = asyncio.run(run())
    status = next(item["status"] for item in messages if item["type"] == "http.response.start")
    body = b"".join(
        item.get("body", b"") for item in messages if item["type"] == "http.response.body"
    )
    return status, json.loads(body or b"{}")


@pytest.fixture()
def api_app(db):
    app = FastAPI()
    app.include_router(live_api.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: _user()
    return app


def test_api_unknown_join_advertiser_id_contract(db, api_app):
    """不传 advertiserId = 全部可见账户；传了 = 只统计该账户；驼峰/蛇形参数等价。"""
    _seed(db)

    status, body = _asgi_get(api_app, UNKNOWN_PATH, "advertiser_ids=all&page=1&pageSize=50")
    assert status == 200
    assert body["total"] == 6
    assert {item["advertiserId"] for item in body["items"]} == {
        ADVERTISER_ID,
        OTHER_ADVERTISER_ID,
    }

    status, body = _asgi_get(
        api_app,
        UNKNOWN_PATH,
        f"advertiser_ids=all&advertiserId={ADVERTISER_ID}&page=1&pageSize=50",
    )
    assert status == 200
    assert body["total"] == 4
    assert {item["advertiserId"] for item in body["items"]} == {ADVERTISER_ID}

    # 蛇形别名与驼峰等价
    status, body = _asgi_get(api_app, UNKNOWN_PATH, f"advertiser_id={OTHER_ADVERTISER_ID}")
    assert status == 200
    assert body["total"] == 2
    assert {item["advertiserId"] for item in body["items"]} == {OTHER_ADVERTISER_ID}


def test_api_unknown_join_advertiser_id_forbidden(db, api_app):
    """单账户参数也要过行级数据范围：无权限账户 403，不能靠参数越权。"""
    _seed(db)
    api_app.dependency_overrides[get_current_user] = lambda: _user(data_scope="bound", user_id=9)

    status, _ = _asgi_get(api_app, UNKNOWN_PATH, f"advertiserId={ADVERTISER_ID}")
    assert status == 403
