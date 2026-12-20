"""品牌管理后端测试（全离线，不连真实千川）。

覆盖：seed 幂等与不覆盖、列表/详情、账号唯一与跨品牌、矩阵号绑定规则、
主播多对多与主主播唯一、权限 403、画像乐观锁、行级范围、归档拒绝。
ASGI 请求沿用 test_live_analysis 的最小自建 harness（环境未装 httpx）。
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  注册全部 ORM 表
from app.api.deps import get_current_user
from app.api.v1 import brands as brands_api
from app.db.base import Base
from app.db.session import get_db
from app.models.advertising import Advertiser
from app.models.brand import (
    BridgeBrandMatrixHost,
    DimBrandAccount,
)
from app.models.live_recording import LiveHost
from app.models.rbac import UserAccountScope
from app.services import brand_service as svc
from app.services.brand_service import BrandError

ALL_BRAND_PERMS = ("brand:view", "brand:profile_edit", "brand:manage")


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _user(
    data_scope: str = "all",
    user_id: int = 1,
    username: str = "buyer1",
    perms: tuple[str, ...] = ALL_BRAND_PERMS,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        username=username,
        status="active",
        data_scope=data_scope,
        role=SimpleNamespace(permissions=[SimpleNamespace(code=code) for code in perms]),
    )


def _advertiser(db, advertiser_id: str, name: str = "测试账户") -> Advertiser:
    row = Advertiser(advertiser_id=advertiser_id, name=name)
    db.add(row)
    db.commit()
    return row


def _brand(db, user=None, code: str = "b1", name: str = "品牌一") -> dict:
    return svc.create_brand(db, user or _user(), {"code": code, "name": name})


def _account(db, user, brand_id: int, account_type: str, external_id: str, **kwargs) -> dict:
    payload = {"accountType": account_type, "externalId": external_id}
    payload.update(kwargs)
    return svc.create_account(db, user, brand_id, payload)


def _seed_profile() -> dict:
    return {
        key: {"title": title, "content": f"{title}正文"}
        for key, title in (
            ("audience", "基础人群画像"),
            ("positioning", "品牌定位"),
            ("tone", "品牌调性"),
            ("target_customer", "目标客户"),
        )
    }


# ---------------------------------------------------------------------------
# seed
# ---------------------------------------------------------------------------


def test_seed_idempotent_and_never_overwrites_profile(db):
    user = _user()
    first = svc.seed_brands(db)
    assert first["created"] == 4
    assert first["skipped"] == 0

    brands = db.scalars(select(svc.DimBrand).order_by(svc.DimBrand.sort_order)).all()
    assert [item.code for item in brands] == ["keigan", "nans", "dushu", "flowersays"]
    keigan = brands[0]
    assert keigan.profile_status == "draft"
    assert keigan.profile_updated_at is None
    profile = json.loads(keigan.profile_json)
    assert set(profile) == {"audience", "positioning", "tone", "target_customer"}
    for key in profile:
        assert profile[key]["title"] and profile[key]["content"]
    # seed 不编造账号/主播
    assert db.scalar(select(func.count(DimBrandAccount.id))) == 0

    second = svc.seed_brands(db)
    assert second["created"] == 0 and second["filled"] == 0 and second["skipped"] == 4
    assert db.scalar(select(func.count(svc.DimBrand.id))) == 4

    # 用户改过画像后，重复 seed 不覆盖
    keigan.profile_status = "confirmed"
    keigan.profile_json = json.dumps({"audience": {"title": "自定义", "content": "用户改过"}})
    db.commit()
    third = svc.seed_brands(db)
    assert third["skipped"] == 4
    db.refresh(keigan)
    assert keigan.profile_status == "confirmed"
    assert "用户改过" in keigan.profile_json

    # 只有 profile_status=empty 且画像为空时才补写
    keigan.profile_status = "empty"
    keigan.profile_json = "{}"
    db.commit()
    filled = svc.seed_brands(db)
    assert filled["filled"] == 1
    db.refresh(keigan)
    assert keigan.profile_status == "draft"
    assert set(json.loads(keigan.profile_json)) == {
        "audience",
        "positioning",
        "tone",
        "target_customer",
    }
    assert user is not None


# ---------------------------------------------------------------------------
# 列表 / 详情
# ---------------------------------------------------------------------------


def test_list_and_detail_shape(db):
    svc.seed_brands(db)
    user = _user()
    result = svc.list_brands(db, user)
    assert result["total"] == 4
    assert result["page"] == 1 and result["pageSize"] == 20
    row = result["items"][0]
    assert row["code"] == "keigan"
    assert row["accountCounts"] == {"doudian": 0, "qianchuan": 0, "matrix": 0}
    assert row["hostCount"] == 0
    assert row["logoUrl"] is None
    assert "profile" not in row

    brand_id = row["id"]
    detail = svc.get_brand_detail(db, user, brand_id)
    assert detail["brand"]["profileStatus"] == "draft"
    assert set(detail["brand"]["profile"]) == {
        "audience",
        "positioning",
        "tone",
        "target_customer",
    }
    assert detail["summary"] == {
        "accountCounts": {"doudian": 0, "qianchuan": 0, "matrix": 0},
        "hostCount": 0,
    }
    assert detail["matrices"] == [] and detail["ungroupedAccounts"] == []


def test_duplicate_brand_conflict(db):
    user = _user()
    brand = _brand(db, user)
    with pytest.raises(BrandError) as exc:
        svc.create_brand(db, user, {"code": brand["code"], "name": "另一个名字"})
    assert exc.value.status_code == 409
    assert exc.value.code == "BRAND_EXISTS"
    assert exc.value.extra["brandId"] == brand["id"]

    with pytest.raises(BrandError) as exc:
        svc.create_brand(db, user, {"code": "other", "name": brand["name"]})
    assert exc.value.code == "BRAND_EXISTS"


# ---------------------------------------------------------------------------
# 账号：唯一 / 跨品牌 / 千川必须存在
# ---------------------------------------------------------------------------


def test_account_unique_and_cross_brand(db):
    user = _user()
    brand1 = _brand(db, user, "b1", "品牌一")
    brand2 = _brand(db, user, "b2", "品牌二")

    created = _account(db, user, brand1["id"], "doudian", "shop-1", displayName="一号店")
    assert created["shopId"] == "shop-1" and created["advertiserId"] is None
    assert created["visible"] is True

    with pytest.raises(BrandError) as exc:
        _account(db, user, brand2["id"], "doudian", "shop-1")
    assert exc.value.status_code == 409
    assert exc.value.code == "ACCOUNT_IN_OTHER_BRAND"
    assert exc.value.extra["brandId"] == brand1["id"]

    with pytest.raises(BrandError) as exc:
        _account(db, user, brand1["id"], "doudian", "shop-1")
    assert exc.value.code == "ACCOUNT_EXISTS"

    # 千川账号必须已存在于 advertisers
    with pytest.raises(BrandError) as exc:
        _account(db, user, brand1["id"], "qianchuan", "A404")
    assert exc.value.status_code == 400
    assert exc.value.field == "externalId"

    _advertiser(db, "A1", "账户一")
    qc = _account(db, user, brand1["id"], "qianchuan", "A1", displayName="千川一号")
    assert qc["advertiserId"] == "A1" and qc["advertiserName"] == "账户一"
    assert qc["authStatus"] == "authorized"


def test_list_accounts_ungrouped_and_matrix_filter(db):
    user = _user()
    _advertiser(db, "A1", "账户一")
    brand = _brand(db, user)
    matrix = _account(db, user, brand["id"], "matrix", "aweme-1", displayName="直播号-1")
    qc = _account(db, user, brand["id"], "qianchuan", "A1")
    ungrouped = svc.list_accounts(db, user, brand["id"], matrix_account_id="ungrouped")
    assert {item["id"] for item in ungrouped["items"]} == {qc["id"]}

    svc.bind_matrix_account(db, user, brand["id"], matrix["id"], {"accountId": qc["id"]})
    ungrouped = svc.list_accounts(db, user, brand["id"], matrix_account_id="ungrouped")
    assert ungrouped["items"] == []
    grouped = svc.list_accounts(
        db, user, brand["id"], matrix_account_id=str(matrix["id"])
    )
    assert {item["id"] for item in grouped["items"]} == {qc["id"]}


# ---------------------------------------------------------------------------
# 矩阵号绑定规则
# ---------------------------------------------------------------------------


def test_matrix_binding_rules(db):
    user = _user()
    _advertiser(db, "A1", "账户一")
    brand1 = _brand(db, user, "b1", "品牌一")
    brand2 = _brand(db, user, "b2", "品牌二")
    matrix1 = _account(db, user, brand1["id"], "matrix", "aweme-1", displayName="直播号-1")
    matrix2 = _account(db, user, brand1["id"], "matrix", "aweme-2", displayName="直播号-2")
    matrix3 = _account(db, user, brand2["id"], "matrix", "aweme-3")
    qc = _account(db, user, brand1["id"], "qianchuan", "A1")
    shop = _account(db, user, brand1["id"], "doudian", "shop-1")

    # 抖店账号可进多个矩阵号
    svc.bind_matrix_account(db, user, brand1["id"], matrix1["id"], {"accountId": shop["id"]})
    svc.bind_matrix_account(db, user, brand1["id"], matrix2["id"], {"accountId": shop["id"]})
    # 重复绑定：幂等返回，不报错
    again = svc.bind_matrix_account(
        db, user, brand1["id"], matrix1["id"], {"accountId": shop["id"]}
    )
    assert again["alreadyBound"] is True

    # 千川账号只能属一个矩阵号
    svc.bind_matrix_account(db, user, brand1["id"], matrix1["id"], {"accountId": qc["id"]})
    with pytest.raises(BrandError) as exc:
        svc.bind_matrix_account(db, user, brand1["id"], matrix2["id"], {"accountId": qc["id"]})
    assert exc.value.status_code == 409
    assert exc.value.code == "ADVERTISER_BOUND"
    assert exc.value.extra["matrixAccountId"] == matrix1["id"]

    # 跨品牌
    with pytest.raises(BrandError) as exc:
        svc.bind_matrix_account(db, user, brand2["id"], matrix3["id"], {"accountId": shop["id"]})
    assert exc.value.code == "CROSS_BRAND"

    # 矩阵号不能挂矩阵号
    with pytest.raises(BrandError) as exc:
        svc.bind_matrix_account(
            db, user, brand1["id"], matrix1["id"], {"accountId": matrix2["id"]}
        )
    assert exc.value.status_code == 400

    # 千川账号已属矩阵号时，删账号前必须先移出
    with pytest.raises(BrandError) as exc:
        svc.delete_account(db, user, brand1["id"], qc["id"])
    assert exc.value.code == "ACCOUNT_IN_MATRIX"


# ---------------------------------------------------------------------------
# 主播：多对多 / 主主播唯一 / 解绑不动台账
# ---------------------------------------------------------------------------


def test_host_binding_many_to_many_and_primary(db):
    user = _user()
    brand = _brand(db, user)
    matrix1 = _account(db, user, brand["id"], "matrix", "aweme-1", displayName="直播号-1")
    matrix2 = _account(db, user, brand["id"], "matrix", "aweme-2", displayName="直播号-2")

    host1 = svc.bind_matrix_host(
        db,
        user,
        brand["id"],
        matrix1["id"],
        {"host": {"hostId": "h1", "name": "主播一", "aliases": ["小一"]}, "isPrimary": True},
    )
    assert host1["isPrimary"] is True
    assert db.get(LiveHost, "h1").name == "主播一"

    host2 = svc.bind_matrix_host(
        db, user, brand["id"], matrix1["id"], {"hostId": "h1", "isPrimary": False}
    )
    assert host2["alreadyBound"] is True
    assert host2["isPrimary"] is True

    svc.bind_matrix_host(
        db,
        user,
        brand["id"],
        matrix1["id"],
        {"host": {"hostId": "h2", "name": "主播二"}, "isPrimary": True},
    )
    svc.update_matrix_host(
        db, user, brand["id"], matrix1["id"], "h1", {"isPrimary": True}
    )
    bindings = db.scalars(
        select(BridgeBrandMatrixHost).where(
            BridgeBrandMatrixHost.matrix_account_id == matrix1["id"]
        )
    ).all()
    primaries = [item.host_id for item in bindings if item.is_primary]
    assert primaries == ["h1"]

    # 同一主播绑两个矩阵号：品牌页按 host_id 去重
    svc.bind_matrix_host(db, user, brand["id"], matrix2["id"], {"hostId": "h1"})
    hosts = svc.list_brand_hosts(db, user, brand["id"])
    assert hosts["total"] == 2
    row = next(item for item in hosts["items"] if item["hostId"] == "h1")
    assert {item["id"] for item in row["matrixAccounts"]} == {matrix1["id"], matrix2["id"]}
    detail = svc.get_brand_detail(db, user, brand["id"])
    assert detail["summary"]["hostCount"] == 2

    # 解绑只删桥表，live_host 保留
    svc.unbind_matrix_host(db, user, brand["id"], matrix2["id"], "h1")
    assert db.get(LiveHost, "h1") is not None
    hosts = svc.list_brand_hosts(db, user, brand["id"])
    row = next(item for item in hosts["items"] if item["hostId"] == "h1")
    assert [item["id"] for item in row["matrixAccounts"]] == [matrix1["id"]]


# ---------------------------------------------------------------------------
# 画像：校验 + 乐观锁
# ---------------------------------------------------------------------------


def test_profile_optimistic_lock_and_confirm_validation(db):
    user = _user()
    brand = _brand(db, user)
    profile = _seed_profile()

    with pytest.raises(BrandError) as exc:
        svc.update_profile(
            db,
            user,
            brand["id"],
            {"profileUpdatedAt": "2026-01-01T00:00:00", "profileStatus": "draft", "profile": profile},
        )
    assert exc.value.status_code == 409
    assert exc.value.code == "PROFILE_VERSION_CONFLICT"

    updated = svc.update_profile(
        db,
        user,
        brand["id"],
        {"profileUpdatedAt": None, "profileStatus": "confirmed", "profile": profile},
    )
    assert updated["profileStatus"] == "confirmed"
    token = updated["profileUpdatedAt"]
    assert token

    # 旧 token 再提交 → 409，不丢数据
    with pytest.raises(BrandError) as exc:
        svc.update_profile(
            db,
            user,
            brand["id"],
            {"profileUpdatedAt": None, "profileStatus": "draft", "profile": profile},
        )
    assert exc.value.code == "PROFILE_VERSION_CONFLICT"

    # confirmed 时四段正文必填
    empty = {key: {"title": "标题", "content": ""} for key in profile}
    with pytest.raises(BrandError) as exc:
        svc.update_profile(
            db,
            user,
            brand["id"],
            {"profileUpdatedAt": token, "profileStatus": "confirmed", "profile": empty},
        )
    assert exc.value.status_code == 400
    assert exc.value.field == "audience.content"

    # draft 允许空正文；服务端只 trim 首尾空白
    padded = {key: {"title": " 标题 ", "content": "  正文  "} for key in profile}
    saved = svc.update_profile(
        db,
        user,
        brand["id"],
        {"profileUpdatedAt": token, "profileStatus": "draft", "profile": padded},
    )
    assert saved["profile"]["audience"] == {"title": "标题", "content": "正文"}


# ---------------------------------------------------------------------------
# 行级范围
# ---------------------------------------------------------------------------


def test_row_level_scope(db):
    admin = _user()
    _advertiser(db, "A1", "账户一")
    _advertiser(db, "A2", "账户二")
    _advertiser(db, "A3", "账户三")
    brand1 = _brand(db, admin, "b1", "品牌一")
    brand2 = _brand(db, admin, "b2", "品牌二")
    qc1 = _account(db, admin, brand1["id"], "qianchuan", "A1")
    qc2 = _account(db, admin, brand1["id"], "qianchuan", "A2")
    _account(db, admin, brand1["id"], "doudian", "shop-1")
    _account(db, admin, brand2["id"], "qianchuan", "A3")

    bound = _user(data_scope="bound", user_id=7, username="operator01")
    db.add(
        UserAccountScope(user_id=7, resource_type="advertiser", resource_id="A1")
    )
    db.commit()

    result = svc.list_brands(db, bound)
    assert result["total"] == 1
    assert result["items"][0]["code"] == "b1"

    detail = svc.get_brand_detail(db, bound, brand1["id"])
    visibility = {item["externalId"]: item["visible"] for item in detail["ungroupedAccounts"]}
    assert visibility == {"A1": True, "A2": False, "shop-1": True}
    assert qc1["id"] != qc2["id"]

    with pytest.raises(BrandError) as exc:
        svc.get_brand_detail(db, bound, brand2["id"])
    assert exc.value.status_code == 403

    assert svc.brand_by_advertiser(db, bound, "A3")["brand"] is None
    assert svc.brand_by_advertiser(db, bound, "A1")["brand"]["id"] == brand1["id"]


# ---------------------------------------------------------------------------
# 归档
# ---------------------------------------------------------------------------


def test_archive_rejects_brand_with_accounts(db):
    user = _user()
    brand = _brand(db, user)
    shop = _account(db, user, brand["id"], "doudian", "shop-1")

    with pytest.raises(BrandError) as exc:
        svc.archive_brand(db, user, brand["id"])
    assert exc.value.status_code == 409
    assert exc.value.code == "BRAND_HAS_ACCOUNTS"

    svc.delete_account(db, user, brand["id"], shop["id"])
    archived = svc.archive_brand(db, user, brand["id"])
    assert archived["status"] == "archived"
    # 默认列表不出现，status=all 才出现
    assert svc.list_brands(db, user)["total"] == 0
    assert svc.list_brands(db, user, status="all")["total"] == 1


# ---------------------------------------------------------------------------
# 接口层：权限 403（服务端是唯一安全边界）
# ---------------------------------------------------------------------------


def _asgi(app: FastAPI, method: str, path: str, query: str = "", payload=None):
    body = json.dumps(payload).encode() if payload is not None else b""

    async def run():
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": query.encode(),
            "headers": [
                (b"host", b"testserver"),
                (b"content-type", b"application/json"),
            ],
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        }
        await app(scope, receive, send)
        return messages

    messages = asyncio.run(run())
    status = next(item["status"] for item in messages if item["type"] == "http.response.start")
    raw = b"".join(
        item.get("body", b"") for item in messages if item["type"] == "http.response.body"
    )
    return status, json.loads(raw or b"{}")


@pytest.fixture
def api_app(db):
    app = FastAPI()
    app.include_router(brands_api.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    return app


def test_api_permission_403(db, api_app):
    admin = _user()
    brand = _brand(db, admin)
    profile = _seed_profile()

    # 无 brand:view：读也 403
    api_app.dependency_overrides[get_current_user] = lambda: _user(perms=())
    status, _ = _asgi(api_app, "GET", "/api/v1/brands")
    assert status == 403

    # 只有查看权：写接口 403
    viewer = _user(perms=("brand:view",))
    api_app.dependency_overrides[get_current_user] = lambda: viewer
    status, body = _asgi(api_app, "GET", "/api/v1/brands")
    assert status == 200 and body["total"] == 1
    status, _ = _asgi(api_app, "POST", "/api/v1/brands", payload={"code": "x", "name": "X"})
    assert status == 403
    status, _ = _asgi(
        api_app,
        "PATCH",
        f"/api/v1/brands/{brand['id']}/profile",
        payload={"profileUpdatedAt": None, "profileStatus": "draft", "profile": profile},
    )
    assert status == 403

    # 有 profile_edit 无 manage：可保存画像，但不能建品牌
    editor = _user(perms=("brand:view", "brand:profile_edit"))
    api_app.dependency_overrides[get_current_user] = lambda: editor
    status, body = _asgi(
        api_app,
        "PATCH",
        f"/api/v1/brands/{brand['id']}/profile",
        payload={"profileUpdatedAt": None, "profileStatus": "draft", "profile": profile},
    )
    assert status == 200 and body["profileStatus"] == "draft"
    status, _ = _asgi(api_app, "POST", "/api/v1/brands", payload={"code": "x", "name": "X"})
    assert status == 403


def test_api_conflict_detail_contract(db, api_app):
    api_app.dependency_overrides[get_current_user] = lambda: _user()
    status, created = _asgi(api_app, "POST", "/api/v1/brands", payload={"code": "b1", "name": "品牌一"})
    assert status == 200
    status, body = _asgi(api_app, "POST", "/api/v1/brands", payload={"code": "b1", "name": "品牌二"})
    assert status == 409
    assert body["detail"]["code"] == "BRAND_EXISTS"
    assert body["detail"]["brandId"] == created["id"]

    _advertiser(db, "A1", "账户一")
    status, account = _asgi(
        api_app,
        "POST",
        f"/api/v1/brands/{created['id']}/accounts",
        payload={"accountType": "qianchuan", "externalId": "A1"},
    )
    assert status == 200 and account["advertiserName"] == "账户一"

    status, detail = _asgi(api_app, "GET", "/api/v1/brands/options")
    assert status == 200
    assert detail["advertisers"][0]["boundBrandId"] == created["id"]
    status, detail = _asgi(api_app, "GET", "/api/v1/brands/by-advertiser/A1")
    assert status == 200 and detail["brand"]["id"] == created["id"]
