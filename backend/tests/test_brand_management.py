"""品牌管理后端测试（全离线，不连真实千川）。

覆盖：seed 幂等与不覆盖、列表/详情、抖音号同步与兜底、品牌↔抖音号唯一与跨品牌、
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
    BridgeAdvertiserAweme,
    DimAwemeAccount,
    DimBrand,
)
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


def _advertiser(db, advertiser_id: str, name: str = "测试账户", aweme_id: str = "") -> Advertiser:
    row = Advertiser(
        advertiser_id=advertiser_id,
        name=name,
        aweme_id=aweme_id,
        aweme_name="兜底抖音号" if aweme_id else "",
        aweme_avatar="https://cdn.example/avatar.jpg" if aweme_id else "",
    )
    db.add(row)
    db.commit()
    return row


def _brand(db, user=None, code: str = "b1", name: str = "品牌一") -> dict:
    return svc.create_brand(db, user or _user(), {"code": code, "name": name})


def _aweme(db, aweme_id: str, name: str = "", brand_id: int | None = None) -> DimAwemeAccount:
    row = DimAwemeAccount(aweme_id=aweme_id, aweme_name=name, brand_id=brand_id)
    db.add(row)
    db.commit()
    return row


def _link(db, advertiser_id: str, aweme_id: str, source: str = "test") -> None:
    db.add(
        BridgeAdvertiserAweme(
            advertiser_id=advertiser_id, aweme_id=aweme_id, source=source
        )
    )
    db.commit()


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
    first = svc.seed_brands(db)
    assert first["created"] == 4
    assert first["skipped"] == 0

    brands = db.scalars(select(DimBrand).order_by(DimBrand.sort_order)).all()
    assert [item.code for item in brands] == ["keigan", "nans", "dushu", "flowersays"]
    keigan = brands[0]
    assert keigan.profile_status == "draft"
    assert keigan.profile_updated_at is None
    profile = json.loads(keigan.profile_json)
    assert set(profile) == {"audience", "positioning", "tone", "target_customer"}
    for key in profile:
        assert profile[key]["title"] and profile[key]["content"]
    # seed 不编造抖音号/千川账号/主播
    assert db.scalar(select(func.count(DimAwemeAccount.id))) == 0
    assert db.scalar(select(func.count(BridgeAdvertiserAweme.id))) == 0

    second = svc.seed_brands(db)
    assert second["created"] == 0 and second["filled"] == 0 and second["skipped"] == 4
    assert db.scalar(select(func.count(DimBrand.id))) == 4

    # 用户改过画像后，重复 seed 不覆盖
    keigan.profile_status = "confirmed"
    keigan.profile_json = json.dumps({"audience": {"title": "自定义", "content": "用户改过"}})
    db.commit()
    third = svc.seed_brands(db)
    assert third["skipped"] == 4
    db.refresh(keigan)
    assert keigan.profile_status == "confirmed"
    assert json.loads(keigan.profile_json)["audience"]["content"] == "用户改过"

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
    assert row["awemeCount"] == 0
    assert row["advertiserCount"] == 0
    assert row["qianchuanCount"] == 0
    assert row["awemes"] == []
    assert row["logoUrl"] is None
    assert "profile" not in row

    detail = svc.get_brand_detail(db, user, row["id"])
    assert detail["brand"]["profileStatus"] == "draft"
    assert set(detail["brand"]["profile"]) == {
        "audience",
        "positioning",
        "tone",
        "target_customer",
    }
    assert detail["summary"] == {"awemeCount": 0, "advertiserCount": 0}
    assert detail["awemeAccounts"] == []


def test_list_brand_awemes_and_qianchuan_count(db):
    user = _user()
    brand1 = _brand(db, user, "b1", "品牌一")
    brand2 = _brand(db, user, "b2", "品牌二")
    _advertiser(db, "A1", "账户一")
    _advertiser(db, "A2", "账户二")
    _aweme(db, "aw2", "二号抖音", brand_id=brand1["id"])
    _aweme(db, "aw1", "一号抖音", brand_id=brand1["id"])
    row = db.scalars(select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == "aw1")).first()
    row.avatar = "https://cdn.example/aw1.jpg"
    db.commit()
    _link(db, "A1", "aw1")
    _link(db, "A2", "aw1")

    result = svc.list_brands(db, user)
    by_code = {item["code"]: item for item in result["items"]}
    first = by_code["b1"]
    assert [item["awemeId"] for item in first["awemes"]] == ["aw1", "aw2"]
    assert first["awemes"][0]["nickname"] == "一号抖音"
    assert first["awemes"][0]["avatarUrl"] == "https://cdn.example/aw1.jpg"
    assert first["awemes"][0]["avatarProxyUrl"].endswith("/brands/awemes/aw1/avatar")
    assert first["qianchuanCount"] == 2
    assert first["qianchuanCount"] == first["advertiserCount"]
    assert by_code["b2"]["awemes"] == []
    assert by_code["b2"]["qianchuanCount"] == 0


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
# 抖音号同步：逐账户、失败隔离、兜底、头像
# ---------------------------------------------------------------------------


def _mock_token(monkeypatch, token: str = "token"):
    monkeypatch.setattr("app.datasource.auth.resolve_access_token", lambda _db: token)


def test_sync_iterates_all_advertisers_and_isolates_failures(db, monkeypatch):
    for index in range(1, 6):
        if index == 2:
            _advertiser(db, "A2", "账户2", aweme_id="aw-A2-fallback")
        else:
            _advertiser(db, f"A{index}", f"账户{index}")
    _mock_token(monkeypatch)
    calls: list[str] = []

    def _fake(_db, advertiser_id, _token):
        calls.append(advertiser_id)
        if advertiser_id == "A2":
            return [], {
                "code": 40002,
                "message": "no permission",
                "requestId": "rid-A2",
            }
        if advertiser_id == "A3":
            return [], None  # 接口成功但无授权抖音号，且无兜底
        return (
            [
                {
                    "awemeId": f"aw-{advertiser_id}",
                    "name": f"抖音{advertiser_id}",
                    "avatar": f"https://cdn.example/{advertiser_id}.jpg",
                }
            ],
            None,
        )

    monkeypatch.setattr(svc, "_fetch_authorized_awemes", _fake)
    result = svc.sync_aweme_accounts(db, _user())

    # 5 个账户全部尝试，顺序稳定
    assert calls == ["A1", "A2", "A3", "A4", "A5"]
    assert result["advertiserCount"] == 5
    by_id = {item["advertiserId"]: item for item in result["advertisers"]}
    assert by_id["A1"]["ok"] is True and by_id["A1"]["count"] == 1
    assert by_id["A1"]["source"] == "authorized"
    # 单账户失败不影响其他：A2 接口失败但有 advertisers 兜底
    assert by_id["A2"]["ok"] is True and by_id["A2"]["count"] == 1
    assert by_id["A2"]["source"] == "fallback"
    assert by_id["A2"]["error"]["code"] == 40002
    assert by_id["A2"]["error"]["requestId"] == "rid-A2"
    # 前端同步明细直接读扁平字段
    assert by_id["A2"]["code"] == 40002
    assert by_id["A2"]["requestId"] == "rid-A2"
    assert by_id["A2"]["message"] == "no permission"
    assert any("A2" in item and "rid-A2" in item for item in result["errors"])
    # 接口成功但 0 条：不是错误，但计入 missing
    assert by_id["A3"]["ok"] is False and by_id["A3"]["error"] is None
    assert result["missing"] == ["A3"]
    # results 为 advertisers 别名；failedAccounts 只含失败项
    assert result["results"] == result["advertisers"]
    assert [item["advertiserId"] for item in result["failedAccounts"]] == ["A3"]
    assert result["failedAccounts"][0]["message"].startswith("未识别到授权抖音号")
    assert by_id["A4"]["ok"] is True and by_id["A5"]["ok"] is True


def test_sync_same_aweme_multiple_advertisers_and_avatar(db, monkeypatch):
    _advertiser(db, "A1", "账户一")
    _advertiser(db, "A2", "账户二")
    _mock_token(monkeypatch)
    monkeypatch.setattr(
        svc,
        "_fetch_authorized_awemes",
        lambda _db, _adv, _token: (
            [
                {
                    "awemeId": "aw-shared",
                    "name": "共用抖音号",
                    "avatar": "https://cdn.example/shared.jpg",
                }
            ],
            None,
        ),
    )

    result = svc.sync_aweme_accounts(db, _user())
    assert result["awemeCount"] == 1
    assert result["linked"] == 2
    assert db.scalar(select(func.count(DimAwemeAccount.id))) == 1
    assert db.scalar(select(func.count(BridgeAdvertiserAweme.id))) == 2
    row = db.scalars(
        select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == "aw-shared")
    ).first()
    assert row.aweme_name == "共用抖音号"
    assert row.avatar == "https://cdn.example/shared.jpg"

    options = svc.aweme_options(db, _user())
    item = options["items"][0]
    assert item["nickname"] == "共用抖音号"
    assert item["avatarUrl"] == "https://cdn.example/shared.jpg"
    assert item["avatarProxyUrl"].endswith("/brands/awemes/aw-shared/avatar")
    assert set(item["advertiserIds"]) == {"A1", "A2"}
    assert item["qianchuanAccounts"] == item["advertisers"]
    assert {adv["name"] for adv in item["advertisers"]} == {"账户一", "账户二"}


def test_sync_without_token_uses_fallback(db, monkeypatch):
    _advertiser(db, "A1", "账户一", aweme_id="aw-fallback")
    _mock_token(monkeypatch, "")
    result = svc.sync_aweme_accounts(db, _user())
    assert result["linked"] == 0
    assert result["fallback"] == 1
    assert any("access_token" in item for item in result["errors"])
    account = result["advertisers"][0]
    assert account["advertiserId"] == "A1"
    assert account["ok"] is True and account["count"] == 1
    assert account["source"] == "fallback"
    assert account["error"]["message"] == "缺少千川 access_token"
    assert db.scalar(select(func.count(DimAwemeAccount.id))) == 1


def test_sync_only_visible_advertisers(db, monkeypatch):
    _advertiser(db, "A1", "账户一")
    _advertiser(db, "A2", "账户二")
    _mock_token(monkeypatch)
    calls: list[str] = []

    def _fake(_db, advertiser_id, _token):
        calls.append(advertiser_id)
        return ([{"awemeId": f"aw-{advertiser_id}", "name": advertiser_id, "avatar": ""}], None)

    monkeypatch.setattr(svc, "_fetch_authorized_awemes", _fake)
    bound = _user(data_scope="bound", user_id=7, username="operator01")
    db.add(UserAccountScope(user_id=7, resource_type="advertiser", resource_id="A1"))
    db.commit()

    result = svc.sync_aweme_accounts(db, bound)
    assert calls == ["A1"]
    assert result["advertiserCount"] == 1
    assert [item["advertiserId"] for item in result["advertisers"]] == ["A1"]


def test_aweme_options_includes_bound_items(db):
    user = _user()
    brand1 = _brand(db, user, "b1", "品牌一")
    brand2 = _brand(db, user, "b2", "品牌二")
    _advertiser(db, "A1", "账户一")
    _advertiser(db, "A2", "账户二")
    _aweme(db, "aw-bound", "已绑定号", brand_id=brand1["id"])
    _aweme(db, "aw-other", "其他品牌号", brand_id=brand2["id"])
    _aweme(db, "aw-free", "未绑定号")
    _link(db, "A1", "aw-bound")
    _link(db, "A2", "aw-bound")
    _link(db, "A1", "aw-other")

    options = svc.aweme_options(db, user)
    assert options["total"] == 3
    by_id = {item["awemeId"]: item for item in options["items"]}
    bound = by_id["aw-bound"]
    assert bound["boundBrandId"] == brand1["id"]
    assert bound["boundBrandName"] == "品牌一"
    assert bound["brandId"] == brand1["id"]
    assert set(bound["advertiserIds"]) == {"A1", "A2"}
    assert by_id["aw-other"]["boundBrandName"] == "品牌二"
    assert by_id["aw-free"]["boundBrandId"] is None
    assert by_id["aw-free"]["boundBrandName"] is None

    # 即使品牌对 bound 用户不可见，options 仍返回池子全部项（页面勾选需要）
    bound_user = _user(data_scope="bound", user_id=8, username="operator02")
    db.add(UserAccountScope(user_id=8, resource_type="advertiser", resource_id="A1"))
    db.commit()
    assert svc.aweme_options(db, bound_user)["total"] == 3


def test_avatar_proxy_reads_and_404(db, monkeypatch):
    _aweme(db, "aw1", "有头像")
    row = db.scalars(select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == "aw1")).first()
    row.avatar = "https://cdn.example/a.png"
    db.commit()
    _aweme(db, "aw2", "无头像")

    class _FakeResponse:
        headers = {"Content-Type": "image/png"}

        def read(self, _size=-1):
            return b"PNGDATA"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(
        svc.urllib.request, "urlopen", lambda _request, timeout=8: _FakeResponse()
    )
    content, media_type = svc.fetch_aweme_avatar(db, "aw1")
    assert content == b"PNGDATA"
    assert media_type == "image/png"

    with pytest.raises(BrandError) as exc:
        svc.fetch_aweme_avatar(db, "aw2")
    assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# 品牌 ↔ 抖音号
# ---------------------------------------------------------------------------


def test_bind_aweme_unique_and_cross_brand(db):
    user = _user()
    brand1 = _brand(db, user, "b1", "品牌一")
    brand2 = _brand(db, user, "b2", "品牌二")
    _aweme(db, "aw1", "直播号一")

    bound = svc.bind_aweme(db, user, brand1["id"], {"awemeId": "aw1"})
    assert bound["brandId"] == brand1["id"]

    with pytest.raises(BrandError) as exc:
        svc.bind_aweme(db, user, brand1["id"], {"awemeId": "aw1"})
    assert exc.value.status_code == 409
    assert exc.value.code == "AWEME_ALREADY_BOUND"
    assert "已绑定本品牌" in exc.value.message

    with pytest.raises(BrandError) as exc:
        svc.bind_aweme(db, user, brand2["id"], {"awemeId": "aw1"})
    assert exc.value.code == "AWEME_IN_OTHER_BRAND"
    assert exc.value.extra["brandId"] == brand1["id"]
    assert "品牌一" in exc.value.message

    with pytest.raises(BrandError) as exc:
        svc.bind_aweme(db, user, brand1["id"], {"awemeId": "missing"})
    assert exc.value.status_code == 404

    removed = svc.unbind_aweme(db, user, brand1["id"], "aw1")
    assert removed["removed"] is True
    row = db.scalars(select(DimAwemeAccount).where(DimAwemeAccount.aweme_id == "aw1")).first()
    assert row.brand_id is None
    # 解绑后其它品牌可绑定
    svc.bind_aweme(db, user, brand2["id"], {"awemeId": "aw1"})


def test_detail_shows_readonly_advertisers(db):
    user = _user()
    _advertiser(db, "A1", "账户一")
    _advertiser(db, "A2", "账户二")
    brand = _brand(db, user)
    _aweme(db, "aw1", "直播号一", brand_id=brand["id"])
    _link(db, "A1", "aw1")
    _link(db, "A2", "aw1")

    detail = svc.get_brand_detail(db, user, brand["id"])
    assert detail["summary"] == {"awemeCount": 1, "advertiserCount": 2}
    aweme = detail["awemeAccounts"][0]
    assert aweme["awemeId"] == "aw1"
    assert {item["advertiserId"] for item in aweme["advertisers"]} == {"A1", "A2"}
    assert {item["name"] for item in aweme["advertisers"]} == {"账户一", "账户二"}
    assert all(item["visible"] for item in aweme["advertisers"])
    # 前端兼容：awemes 别名 + nickname/avatarUrl/qianchuanAccounts
    assert detail["awemes"] == detail["awemeAccounts"]
    assert aweme["nickname"] == aweme["awemeName"]
    assert aweme["avatarUrl"] == aweme["avatar"]
    assert aweme["qianchuanAccounts"] == aweme["advertisers"]


# ---------------------------------------------------------------------------
# 主播信息库（独立，不绑品牌/抖音号）
# ---------------------------------------------------------------------------


def test_live_host_info_library(db):
    from app.services import live_recording_service as host_svc

    created = host_svc.upsert_host(
        db,
        {
            "hostId": "h1",
            "name": "小林",
            "aliases": ["林林", "小琳"],
            "avatarUrl": "https://cdn.example/host.jpg",
            "bio": "三年女装主播",
            "tags": ["女装", "高转化"],
            "status": "active",
        },
    )
    assert created["avatarUrl"] == "https://cdn.example/host.jpg"
    assert created["bio"] == "三年女装主播"
    assert created["tags"] == ["女装", "高转化"]
    assert created["status"] == "active"

    updated = host_svc.update_host(
        db, "h1", {"bio": "改过的简介", "tags": ["新标签"], "status": "inactive"}
    )
    assert updated["bio"] == "改过的简介"
    assert updated["tags"] == ["新标签"]
    assert updated["status"] == "inactive"

    # 前端停用传 status=disabled，后端归一为 inactive
    normalized = host_svc.upsert_host(
        db, {"hostId": "h1", "name": "小林", "enabled": False, "status": "disabled"}
    )
    assert normalized["status"] == "inactive"
    assert normalized["enabled"] is False

    disabled = host_svc.disable_host(db, "h1")
    assert disabled["status"] == "inactive"
    assert disabled["enabled"] is False

    assert host_svc.get_host(db, "h1")["hostId"] == "h1"
    with pytest.raises(LookupError):
        host_svc.get_host(db, "nope")
    # 主播库独立：品牌/抖音号不因主播存在而产生任何绑定
    assert db.scalar(select(func.count(DimBrand.id))) == 0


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

    with pytest.raises(BrandError) as exc:
        svc.update_profile(
            db,
            user,
            brand["id"],
            {"profileUpdatedAt": None, "profileStatus": "draft", "profile": profile},
        )
    assert exc.value.code == "PROFILE_VERSION_CONFLICT"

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
    _aweme(db, "aw1", "直播号一", brand_id=brand1["id"])
    _aweme(db, "aw2", "直播号二", brand_id=brand2["id"])
    _link(db, "A1", "aw1")
    _link(db, "A2", "aw1")
    _link(db, "A3", "aw2")

    bound = _user(data_scope="bound", user_id=7, username="operator01")
    db.add(UserAccountScope(user_id=7, resource_type="advertiser", resource_id="A1"))
    db.commit()

    result = svc.list_brands(db, bound)
    assert result["total"] == 1
    assert result["items"][0]["code"] == "b1"

    detail = svc.get_brand_detail(db, bound, brand1["id"])
    visibility = {
        item["advertiserId"]: item["visible"] for item in detail["awemeAccounts"][0]["advertisers"]
    }
    assert visibility == {"A1": True, "A2": False}

    with pytest.raises(BrandError) as exc:
        svc.get_brand_detail(db, bound, brand2["id"])
    assert exc.value.status_code == 403

    assert svc.brand_by_advertiser(db, bound, "A3")["brand"] is None
    assert svc.brand_by_advertiser(db, bound, "A1")["brand"]["id"] == brand1["id"]

    # aweme-options 返回池子全部抖音号（含不可见品牌的），通过 advertisers[].visible 标记
    options = svc.aweme_options(db, bound)
    assert {item["awemeId"] for item in options["items"]} == {"aw1", "aw2"}
    aw2 = next(item for item in options["items"] if item["awemeId"] == "aw2")
    assert aw2["advertisers"][0]["advertiserId"] == "A3"
    assert aw2["advertisers"][0]["visible"] is False


# ---------------------------------------------------------------------------
# 归档
# ---------------------------------------------------------------------------


def test_archive_rejects_brand_with_awemes(db):
    user = _user()
    brand = _brand(db, user)
    _aweme(db, "aw1", "直播号一", brand_id=brand["id"])

    with pytest.raises(BrandError) as exc:
        svc.archive_brand(db, user, brand["id"])
    assert exc.value.status_code == 409
    assert exc.value.code == "BRAND_HAS_AWEMES"

    svc.unbind_aweme(db, user, brand["id"], "aw1")
    archived = svc.archive_brand(db, user, brand["id"])
    assert archived["status"] == "archived"
    assert svc.list_brands(db, user)["total"] == 0
    assert svc.list_brands(db, user, status="all")["total"] == 1


# ---------------------------------------------------------------------------
# 接口层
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

    api_app.dependency_overrides[get_current_user] = lambda: _user(perms=())
    status, _ = _asgi(api_app, "GET", "/api/v1/brands")
    assert status == 403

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
    status, _ = _asgi(api_app, "POST", "/api/v1/brands/aweme-sync")
    assert status == 403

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


def test_api_aweme_flow_and_conflict_detail(db, api_app, monkeypatch):
    _advertiser(db, "A1", "账户一", aweme_id="aw1")
    monkeypatch.setattr("app.datasource.auth.resolve_access_token", lambda _db: "")
    api_app.dependency_overrides[get_current_user] = lambda: _user()

    status, synced = _asgi(api_app, "POST", "/api/v1/brands/aweme-sync")
    assert status == 200
    assert synced["fallback"] == 1

    status, body = _asgi(api_app, "POST", "/api/v1/brands", payload={"code": "b1", "name": "品牌一"})
    assert status == 200
    brand_id = body["id"]
    status, body = _asgi(api_app, "POST", "/api/v1/brands", payload={"code": "b1", "name": "品牌二"})
    assert status == 409
    assert body["detail"]["code"] == "BRAND_EXISTS"
    assert body["detail"]["brandId"] == brand_id

    status, options = _asgi(api_app, "GET", "/api/v1/brands/aweme-options")
    assert status == 200
    assert options["items"][0]["awemeId"] == "aw1"
    assert options["items"][0]["advertisers"][0]["advertiserId"] == "A1"
    assert options["items"][0]["nickname"] == "兜底抖音号"
    assert options["items"][0]["avatarProxyUrl"].endswith("/brands/awemes/aw1/avatar")
    assert options["items"][0]["boundBrandId"] is None
    assert options["items"][0]["boundBrandName"] is None
    assert options["items"][0]["advertiserIds"] == ["A1"]

    status, bound = _asgi(
        api_app, "POST", f"/api/v1/brands/{brand_id}/awemes", payload={"awemeId": "aw1"}
    )
    assert status == 200 and bound["brandId"] == brand_id

    status, detail = _asgi(api_app, "GET", f"/api/v1/brands/{brand_id}")
    assert status == 200
    assert detail["awemeAccounts"][0]["awemeId"] == "aw1"
    assert detail["awemes"][0]["awemeId"] == "aw1"
    assert detail["awemes"][0]["nickname"] == "兜底抖音号"
    assert detail["awemes"][0]["qianchuanAccounts"][0]["advertiserId"] == "A1"

    # aweme-sync 前端会带 brandId：语义仍是全局同步，不能 422
    status, synced_again = _asgi(
        api_app, "POST", "/api/v1/brands/aweme-sync", payload={"brandId": brand_id}
    )
    assert status == 200 and synced_again["fallback"] == 1

    status, body = _asgi(
        api_app, "POST", f"/api/v1/brands/{brand_id}/awemes", payload={"awemeId": "aw1"}
    )
    assert status == 409 and body["detail"]["code"] == "AWEME_ALREADY_BOUND"
    assert "已绑定本品牌" in body["detail"]["message"]

    status, by_adv = _asgi(api_app, "GET", "/api/v1/brands/by-advertiser/A1")
    assert status == 200 and by_adv["brand"]["id"] == brand_id

    # 前端当前调用方式：DELETE 集合路径 + body.awemeId
    status, removed = _asgi(
        api_app, "DELETE", f"/api/v1/brands/{brand_id}/awemes", payload={"awemeId": "aw1"}
    )
    assert status == 200 and removed["removed"] is True

    # 路径版本保留
    _asgi(api_app, "POST", f"/api/v1/brands/{brand_id}/awemes", payload={"awemeId": "aw1"})
    status, removed = _asgi(api_app, "DELETE", f"/api/v1/brands/{brand_id}/awemes/aw1")
    assert status == 200 and removed["removed"] is True


@pytest.fixture
def host_api_app(db):
    from app.api.v1 import live_recordings

    app = FastAPI()
    app.include_router(live_recordings.hosts_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db
    return app


def test_host_library_api_uses_brand_permissions(db, host_api_app):
    viewer = _user(perms=("brand:view",))
    host_api_app.dependency_overrides[get_current_user] = lambda: viewer
    status, _ = _asgi(
        host_api_app, "POST", "/api/v1/live-hosts", payload={"hostId": "h1", "name": "小林"}
    )
    assert status == 403

    editor = _user(perms=("brand:view", "brand:profile_edit"))
    host_api_app.dependency_overrides[get_current_user] = lambda: editor
    status, created = _asgi(
        host_api_app,
        "POST",
        "/api/v1/live-hosts",
        payload={
            "hostId": "h1",
            "name": "小林",
            "avatarUrl": "https://cdn.example/host.jpg",
            "bio": "三年女装主播",
            "tags": ["女装"],
        },
    )
    assert status == 200
    assert created["tags"] == ["女装"]
    assert created["status"] == "active"

    status, detail = _asgi(host_api_app, "GET", "/api/v1/live-hosts/h1")
    assert status == 200 and detail["bio"] == "三年女装主播"

    status, updated = _asgi(
        host_api_app, "PATCH", "/api/v1/live-hosts/h1", payload={"bio": "改过的简介"}
    )
    assert status == 200 and updated["bio"] == "改过的简介"

    status, disabled = _asgi(host_api_app, "POST", "/api/v1/live-hosts/h1/disable")
    assert status == 200 and disabled["status"] == "inactive"

    status, _ = _asgi(host_api_app, "GET", "/api/v1/live-hosts/nope")
    assert status == 404
