"""P1 验收用例公共夹具（只服务 backend/tests/acceptance/，不改动 tests/conftest.py）。

约定：
1. 用例只读契约：所有原因码 / data-testid / 字段清单都来自 `tests/fixtures/p1_contract.py`，
   测试里不写魔法字符串；
2. 每个用例独立临时 SQLite 库，绝不连 backend/data 下的真实库；
3. 不触发 lifespan（不起调度线程、不建表、不播种），保证可重复执行；
4. 未实现的接口/页面用 skip 明确标注「待实现」，已实现但违反契约的用失败暴露缺陷。
"""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.permissions import PERMISSION_CATALOG, ROLE_DEFINITIONS
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db

# 契约模块：backend/tests/fixtures/p1_contract.py（命名空间包导入，不新增 tests/__init__.py）
p1_contract = importlib.import_module("tests.fixtures.p1_contract")

# 测试账户：四个账户分别对应「正常 / 无权限 / 零消耗 / 有数据」
ADV_NORMAL = "1800000000000001"
ADV_PENDING = "1800000000000002"
ADV_ZERO_COST = "1800000000000003"
ADV_HAS_DATA = "1800000000000004"
ALL_ADV = (ADV_NORMAL, ADV_PENDING, ADV_ZERO_COST, ADV_HAS_DATA)


def pytest_configure(config):
    config.addinivalue_line("markers", "p1_real_env: 需要真实千川环境与凭证的用例，默认跳过")
    config.addinivalue_line("markers", "p1_pending_impl: 等后端/前端实现后再执行的验收用例")


# --------------------------------------------------------------------------- #
# 路由探针：区分「未实现」与「实现了但坏了」
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="session")
def p1_app():
    from app.main import app

    return app


@pytest.fixture(scope="session")
def p1_api_paths(p1_app) -> set[str]:
    """应用实际注册的全部路径（含 /api/v1 前缀）。"""
    return set(p1_app.openapi().get("paths") or {})


@pytest.fixture()
def require_api_path(p1_api_paths):
    """断言接口已实现；未实现则 skip 并写明契约要求，避免用例变成假绿。"""

    def _require(path: str, case_id: str) -> None:
        if path not in p1_api_paths:
            pytest.skip(f"{case_id}：接口 {path} 尚未实现，P1 契约已约定，待后端合入后自动生效")

    return _require


# --------------------------------------------------------------------------- #
# 临时数据库 + RBAC 种子
# --------------------------------------------------------------------------- #


@pytest.fixture()
def p1_session_factory():
    import app.models  # noqa: F401  确保全部表注册到 Base.metadata

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    yield factory
    engine.dispose()


@pytest.fixture()
def p1_db(p1_session_factory):
    db = p1_session_factory()
    try:
        yield db
    finally:
        db.close()


def _seed_rbac(db) -> dict:
    from app.models.rbac import Permission, Role, RolePermission, User

    permissions = {}
    for item in PERMISSION_CATALOG:
        row = Permission(
            code=item["code"], name=item["name"], module=item["module"], phase=item["phase"]
        )
        db.add(row)
        permissions[item["code"]] = row
    db.flush()

    roles = {}
    for definition in ROLE_DEFINITIONS:
        role = Role(
            code=definition["code"],
            name=definition["name"],
            description=definition["description"],
            is_system=True,
        )
        db.add(role)
        db.flush()
        for code in definition["permissions"]:
            db.add(RolePermission(role_id=role.id, permission_id=permissions[code].id))
        roles[definition["code"]] = role

    users = {}
    for role_code, username in (
        ("admin", "p1_admin"),
        ("buyer", "p1_buyer"),
        ("operator", "p1_operator"),
        ("editor", "p1_editor"),
    ):
        user = User(
            username=username,
            name=username,
            password_hash=hash_password("p1-pass-1234"),
            role_id=roles[role_code].id,
            status="active",
            data_scope=next(
                item["default_data_scope"]
                for item in ROLE_DEFINITIONS
                if item["code"] == role_code
            ),
        )
        db.add(user)
        users[role_code] = user
    db.commit()
    return users


def _seed_advertisers(db) -> None:
    from app.models.advertising import Advertiser

    db.add_all(
        [
            Advertiser(
                advertiser_id=ADV_NORMAL,
                name="P1正常账户",
                auth_status="authorized",
                last_sync_status="ok",
                daily_budget=1000,
                delivery_plan_budget=1000,
                delivery_plan_roi_goal=2.0,
            ),
            Advertiser(
                advertiser_id=ADV_PENDING,
                name="P1待授权账户",
                auth_status="pending",
                last_sync_status="permission_denied",
                last_sync_message="无账户权限（code=40002）",
            ),
            Advertiser(
                advertiser_id=ADV_ZERO_COST,
                name="P1零消耗账户",
                auth_status="authorized",
                last_sync_status="zero_cost",
                last_sync_message="接口返回成功但消耗为 0，疑似口径不匹配",
            ),
            Advertiser(
                advertiser_id=ADV_HAS_DATA,
                name="P1有数账户",
                auth_status="authorized",
                last_sync_status="ok",
                daily_budget=2000,
                delivery_plan_budget=2000,
                delivery_plan_roi_goal=1.8,
            ),
        ]
    )
    db.commit()


@pytest.fixture()
def p1_users(p1_db) -> dict:
    users = _seed_rbac(p1_db)
    _seed_advertisers(p1_db)
    return users


@pytest.fixture()
def p1_tokens(p1_users) -> dict:
    return {code: create_access_token(str(user.id)) for code, user in p1_users.items()}


@pytest.fixture()
def p1_headers(p1_tokens):
    def _headers(role: str = "admin") -> dict:
        return {"Authorization": f"Bearer {p1_tokens[role]}"}

    return _headers


@pytest.fixture()
def p1_qianchuan_mode(monkeypatch):
    """把数据源切成 qianchuan（走真实取数分支），但不联网：source 由用例自己 monkeypatch。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_source", "qianchuan", raising=False)
    monkeypatch.setattr(settings, "executor", "mock", raising=False)
    return settings


@pytest.fixture()
def p1_client(p1_app, p1_session_factory, p1_users):
    """不进入 with 上下文：只挂依赖覆盖，不执行 lifespan。"""

    def _get_db():
        db = p1_session_factory()
        try:
            yield db
        finally:
            db.close()

    original = dict(p1_app.dependency_overrides)
    p1_app.dependency_overrides[get_db] = _get_db
    client = TestClient(p1_app)
    try:
        yield client
    finally:
        p1_app.dependency_overrides.clear()
        p1_app.dependency_overrides.update(original)


# --------------------------------------------------------------------------- #
# 前端静态契约扫描（data-testid）
# --------------------------------------------------------------------------- #

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"


@pytest.fixture(scope="session")
def frontend_sources() -> dict[Path, str]:
    """读取前端源码用于 testid 静态契约扫描。

    前端改动在 feat/p1-frontend，未合并到本分支时无法断言，统一 skip 并写明原因，
    不伪造通过。
    """
    sources: dict[Path, str] = {}
    if FRONTEND_SRC.exists():
        for pattern in ("*.vue", "*.js"):
            for path in FRONTEND_SRC.rglob(pattern):
                try:
                    sources[path] = path.read_text(encoding="utf-8")
                except OSError:
                    continue
    if not any("data-testid" in text for text in sources.values()):
        pytest.skip(
            "前端分支未合入：feat/p1-frontend 尚未合并到 feat/p1-test，"
            "当前 frontend/src 没有任何 data-testid，本轮不判定前端契约（不计通过）"
        )
    return sources


def _testid_hits(sources: dict[Path, str], testid: str) -> list[Path]:
    return [path for path, text in sources.items() if testid in text]


def _find_source(sources: dict[Path, str], relative: str) -> str:
    """按仓库相对路径取源码（sources 的键是绝对路径）。"""
    for path, text in sources.items():
        if path.as_posix().endswith(relative):
            return text
    return ""


def assert_testid_contract(
    sources: dict[Path, str], key: str, case_id: str, render_file: str | None = None
) -> str:
    """断言 testid 已落地，且约定属性都出现；返回命中文件内容（供取值域检查）。

    render_file：testid 由 v-for 列表渲染时（`:data-testid="item.testId"`），
    data-* 属性写在渲染模板上而不是 testid 字面量所在文件里，需把模板一起纳入检查。
    """
    testid = p1_contract.DATA_TESTID[key]
    hits = _testid_hits(sources, testid)
    assert hits, f"{case_id}：前端缺少契约节点 data-testid=\"{testid}\"（{key}）"

    text = "\n".join(sources[path] for path in hits)
    scope = text
    if render_file:
        rendered = _find_source(sources, render_file)
        assert rendered, (
            f"{case_id}：找不到渲染模板 {render_file}，无法确认 {testid} 的 data-* 绑定"
        )
        scope = f"{text}\n{rendered}"
    for attribute in (p1_contract.DATA_TESTID_ATTRIBUTES.get(key) or {}):
        assert attribute in scope, (
            f"{case_id}：{testid} 缺少约定属性 {attribute}"
            f"（已检查 {[p.name for p in hits]}"
            f"{' 与 ' + render_file if render_file else ''}），前端无法被断言"
        )
    return text


def assert_missing_has_reason(missing: dict, case_id: str) -> None:
    """缺数组件契约：每个缺失键都必须有人话原因，空串/None 都算违反。"""
    for key, reason in (missing or {}).items():
        assert isinstance(reason, str) and reason.strip(), (
            f"{case_id}：缺数字段 {key} 没有原因文案（当前值 {reason!r}），"
            "前端悬浮无可展示内容，违反「缺数必有原因」"
        )
