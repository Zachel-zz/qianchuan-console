"""P1-8 动作台账最小闭环。

派工验收：五要素完整率 100%、驳回必填原因、完成 24h 后回填效果标签、只写一条审计。
另覆盖：关闭权限（创建人 + 管理员，产品待确认）、列表接口返回枚举字典与数据范围过滤。
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.core.clock import utcnow
from app.db.base import Base
from app.models.advertising import Advertiser
from app.models.ops import AuditLog, FactAction
from app.models.rbac import Role, User, UserAccountScope
from app.schemas import ActionCreateRequest
from app.services import action_service
from app.services.action_service import ActionError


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


def _user(db, username="buyer1", name="投手甲", role_code="buyer", data_scope="all"):
    role = db.scalars(select(Role).where(Role.code == role_code)).first()
    if role is None:
        role = Role(code=role_code, name=role_code)
        db.add(role)
        db.flush()
    user = User(
        username=username,
        name=name,
        password_hash="x",
        role_id=role.id,
        data_scope=data_scope,
        status="active",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _payload(**kwargs) -> ActionCreateRequest:
    data = {
        "advertiserId": "A1",
        "targetObject": "计划 1765583559262259（直播全域）",
        "actionType": "降预算 20%",
        "ownerName": "李四",
        "dueAt": utcnow() + timedelta(hours=6),
        "stopCondition": "ROI 回到 1.5 以上",
    }
    data.update(kwargs)
    return ActionCreateRequest(**data)


def _audit_count(db) -> int:
    return len(db.scalars(select(AuditLog)).all())


def _create(db, user, **kwargs) -> FactAction:
    return action_service.create_action(db, user, _payload(**kwargs))


# ---------------- 五要素 ----------------


@pytest.mark.parametrize(
    "field,label",
    [
        ("targetObject", "对象"),
        ("actionType", "动作类型"),
        ("ownerName", "责任人"),
        ("stopCondition", "停止条件"),
    ],
)
def test_create_rejects_missing_element(db, field, label):
    """五要素缺一不可：缺项直接 400，且不落库、不写审计。"""
    user = _user(db)

    with pytest.raises(ActionError) as exc:
        _create(db, user, **{field: "  "})

    assert exc.value.status_code == 400
    assert label in exc.value.message
    assert db.scalars(select(FactAction)).all() == []
    assert _audit_count(db) == 0


def test_create_rejects_missing_due_at(db):
    user = _user(db)

    with pytest.raises(ActionError) as exc:
        _create(db, user, dueAt=None)

    assert "截止时间" in exc.value.message
    assert db.scalars(select(FactAction)).all() == []


def test_create_ok_writes_single_audit(db):
    """创建成功：五要素全落库，且只写一条审计。"""
    user = _user(db)

    action = _create(db, user)

    assert action.status == "pending"
    assert action.action_no.startswith("ACT-")
    assert action.target_object and action.action_type and action.owner_name
    assert action.due_at is not None and action.stop_condition
    assert action.created_by == user.id
    logs = db.scalars(select(AuditLog)).all()
    assert len(logs) == 1
    assert logs[0].action == "action_ledger:create"
    assert logs[0].resource_type == "fact_action"
    assert logs[0].resource_id == action.action_no


# ---------------- 驳回 ----------------


def test_reject_requires_reason(db):
    user = _user(db)
    action = _create(db, user)

    with pytest.raises(ActionError) as exc:
        action_service.reject_action(db, user, action.id, reason="")

    assert "驳回必须选择原因" in exc.value.message
    db.refresh(action)
    assert action.status == "pending"
    assert _audit_count(db) == 1


def test_reject_rejects_unknown_reason(db):
    user = _user(db)
    action = _create(db, user)

    with pytest.raises(ActionError) as exc:
        action_service.reject_action(db, user, action.id, reason="随便写的原因")

    assert "驳回原因不支持" in exc.value.message
    db.refresh(action)
    assert action.status == "pending"


def test_reject_with_chinese_label_normalizes_code(db):
    """前端可直接传中文原因，服务端归一化成原因码，并且只多写一条审计。"""
    user = _user(db)
    action = _create(db, user)

    action = action_service.reject_action(db, user, action.id, reason="数据不对", note="ROI 口径有误")

    assert action.status == "rejected"
    assert action.reject_reason == "data_wrong"
    assert action.rejected_by == user.name
    assert action.rejected_at is not None
    assert _audit_count(db) == 2


def test_reject_only_creator_or_admin(db):
    """关闭权限：创建人 + 管理员；其他人 403（权限模型待产品确认）。"""
    creator = _user(db, "buyer1", "投手甲")
    other = _user(db, "buyer2", "投手乙")
    admin = _user(db, "admin1", "管理员", role_code="admin")
    action = _create(db, creator)

    with pytest.raises(ActionError) as exc:
        action_service.reject_action(db, other, action.id, reason="timing_wrong")
    assert exc.value.status_code == 403

    action = action_service.reject_action(db, admin, action.id, reason="timing_wrong")
    assert action.status == "rejected"


def test_rejected_action_cannot_be_completed(db):
    user = _user(db)
    action = _create(db, user)
    action_service.reject_action(db, user, action.id, reason="manual_done")

    with pytest.raises(ActionError) as exc:
        action_service.complete_action(db, user, action.id, result="补做")

    assert exc.value.status_code == 409


# ---------------- 完成与效果回填 ----------------


def test_complete_sets_24h_window(db):
    user = _user(db)
    action = _create(db, user)

    action = action_service.complete_action(db, user, action.id, result="已把预算降到 7200")

    assert action.status == "completed"
    assert action.completed_by == user.name
    assert action.completed_at is not None
    assert action.effect_due_at == action.completed_at + timedelta(hours=24)
    assert _audit_count(db) == 2


def test_effect_blocked_within_24h(db):
    user = _user(db)
    action = _create(db, user)
    action = action_service.complete_action(db, user, action.id)

    with pytest.raises(ActionError) as exc:
        action_service.fill_effect(db, user, action.id, label="effective")

    assert exc.value.status_code == 409
    assert "24" in exc.value.message
    db.refresh(action)
    assert action.effect_label == ""


def test_effect_allowed_after_24h(db, monkeypatch):
    user = _user(db)
    action = _create(db, user)
    action = action_service.complete_action(db, user, action.id)
    future = action.completed_at + timedelta(hours=25)
    monkeypatch.setattr(action_service, "_now", lambda: future)

    action = action_service.fill_effect(db, user, action.id, label="有效", note="ROI 回升到 1.7")

    assert action.effect_label == "effective"
    assert action.effect_note == "ROI 回升到 1.7"
    assert action.effect_at == future
    assert _audit_count(db) == 3


def test_effect_rejects_unknown_label(db, monkeypatch):
    user = _user(db)
    action = _create(db, user)
    action = action_service.complete_action(db, user, action.id)
    monkeypatch.setattr(action_service, "_now", lambda: action.completed_at + timedelta(hours=30))

    with pytest.raises(ActionError) as exc:
        action_service.fill_effect(db, user, action.id, label="好像还不错")

    assert "效果标签只支持" in exc.value.message


def test_effect_requires_completed_status(db):
    user = _user(db)
    action = _create(db, user)

    with pytest.raises(ActionError) as exc:
        action_service.fill_effect(db, user, action.id, label="effective")

    assert exc.value.status_code == 409


# ---------------- 列表 ----------------


def test_list_returns_counts_and_options(db):
    user = _user(db)
    first = _create(db, user)
    _create(db, user, actionType="提预算 10%")
    action_service.complete_action(db, user, first.id)

    payload = action_service.list_actions(db, user)

    assert payload["total"] == 2
    assert payload["counts"] == {"pending": 1, "rejected": 0, "completed": 1}
    assert [item["value"] for item in payload["statusOptions"]] == [
        "pending",
        "rejected",
        "completed",
    ]
    assert {item["value"] for item in payload["rejectReasons"]} >= {"data_wrong", "manual_done"}
    assert {item["value"] for item in payload["effectLabels"]} == {
        "effective",
        "ineffective",
        "inconclusive",
    }
    assert payload["effectDelayHours"] == 24
    # 列表按创建时间倒序：最新在前
    assert payload["items"][0]["actionNo"] != first.action_no
    assert payload["items"][0]["canClose"] is True


def test_list_filters_status_and_keyword(db):
    user = _user(db)
    action = _create(db, user, targetObject="素材 7720435404037832747")
    _create(db, user, targetObject="计划 1765583559262259")
    action_service.reject_action(db, user, action.id, reason="data_wrong")

    rejected = action_service.list_actions(db, user, status="rejected")
    assert rejected["total"] == 1
    assert rejected["items"][0]["rejectReasonLabel"] == "数据不对"

    hit = action_service.list_actions(db, user, keyword="7720435404037832747")
    assert hit["total"] == 1


def test_list_respects_data_scope(db):
    """行级范围：绑定账户的用户只看自己账户的动作（未绑定账户的动作不隐藏）。"""
    db.add_all(
        [
            Advertiser(advertiser_id="A1", name="账户A", status="active", auth_status="authorized"),
            Advertiser(advertiser_id="B1", name="账户B", status="active", auth_status="authorized"),
        ]
    )
    db.commit()
    buyer = _user(db, "buyer-scope", "受限投手", data_scope="bound")
    db.add(UserAccountScope(user_id=buyer.id, resource_type="advertiser", resource_id="A1"))
    db.commit()

    creator = _user(db, "buyer-all", "全量投手")
    _create(db, creator, advertiserId="A1")
    _create(db, creator, advertiserId="B1")
    _create(db, creator, advertiserId="")

    payload = action_service.list_actions(db, buyer)

    assert {item["advertiserId"] for item in payload["items"]} == {"A1", ""}


# ---------------- 接口注册 ----------------


def test_router_registers_action_endpoints():
    """批量调控页动作台账 tab 的四个接口挂在 /api/v1/batch/actions 下。"""
    from app.api.v1 import actions

    assert actions.router.prefix == "/batch/actions"
    paths = {route.path for route in actions.router.routes}
    assert "/batch/actions" in paths
    assert "/batch/actions/{action_id}/reject" in paths
    assert "/batch/actions/{action_id}/complete" in paths
    assert "/batch/actions/{action_id}/effect" in paths
