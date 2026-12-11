"""数据范围解析：服务端行级过滤入口，所有查询都必须经过这里。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import DataScope, ResourceType
from app.models.advertising import Advertiser, LiveRoom, ShopAdvertiserMap
from app.models.rbac import User, UserAccountScope


def get_visible_advertiser_ids(db: Session, user: User) -> list[str]:
    all_ids = list(db.scalars(select(Advertiser.advertiser_id).order_by(Advertiser.id)).all())
    if user.data_scope == DataScope.ALL:
        return all_ids

    scopes = db.scalars(
        select(UserAccountScope).where(UserAccountScope.user_id == user.id)
    ).all()
    allowed: set[str] = set()
    shop_ids: set[str] = set()
    room_ids: set[str] = set()
    for scope in scopes:
        if scope.resource_type == ResourceType.ADVERTISER:
            allowed.add(scope.resource_id)
        elif scope.resource_type == ResourceType.SHOP:
            shop_ids.add(scope.resource_id)
        elif scope.resource_type == ResourceType.LIVE_ROOM:
            room_ids.add(scope.resource_id)

    if shop_ids:
        mappings = db.scalars(
            select(ShopAdvertiserMap).where(ShopAdvertiserMap.shop_id.in_(shop_ids))
        ).all()
        allowed.update(item.advertiser_id for item in mappings)
    if room_ids:
        rooms = db.scalars(select(LiveRoom).where(LiveRoom.room_id.in_(room_ids))).all()
        allowed.update(item.advertiser_id for item in rooms if item.advertiser_id)

    return [item for item in all_ids if item in allowed]


def get_shop_scope_ids(db: Session, user: User) -> list[str]:
    """预留：抖店接入后按店铺维度过滤。本期无绑定，返回空列表。"""
    if user.data_scope == DataScope.ALL:
        return list(
            db.scalars(select(ShopAdvertiserMap.shop_id).distinct()).all()
        )
    scopes = db.scalars(
        select(UserAccountScope).where(
            UserAccountScope.user_id == user.id,
            UserAccountScope.resource_type == ResourceType.SHOP,
        )
    ).all()
    return [scope.resource_id for scope in scopes]
