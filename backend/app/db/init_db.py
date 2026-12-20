"""建表 + 初始化数据（角色、权限、员工、账户、计划、素材、近 7 天模拟指标）。"""
import random
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import PERMISSION_CATALOG, ROLE_DEFINITIONS, DataScope
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.models import (  # noqa: F401  确保模型注册到 metadata
    AdPlan,
    Advertiser,
    BridgeAdvertiserAweme,
    Credential,
    Creative,
    DimAwemeAccount,
    DimBrand,
    LiveRoom,
    Permission,
    Role,
    RolePermission,
    ShopAdvertiserMap,
    User,
    UserAccountScope,
)
from app.seed_data import (
    ACCOUNT_SEEDS,
    CREATIVE_NAME_POOL,
    DELIVERY_STATUS_SEEDS,
    DEMO_USERS,
    PLAN_NAME_POOL,
    REAL_STAT_WINDOW,
    ROOM_NAME_POOL,
)
from app.services.sync_service import sync_date


def create_schema() -> None:
    Base.metadata.create_all(bind=engine)


# 老库补列：项目没有 Alembic，用轻量 ALTER TABLE 保证已有数据文件可继续使用
_METRIC_EXTRA_COLUMNS = {
    "settle_amount": "NUMERIC(14, 2)",
    "settle_order_count": "INTEGER DEFAULT 0",
    "refund_amount": "NUMERIC(14, 2)",
    "refund_order_count": "INTEGER DEFAULT 0",
    "refund_rate": "NUMERIC(8, 4)",
    "real_settle_amount": "NUMERIC(14, 2)",
    "pay_roi": "NUMERIC(10, 4)",
}


def _ensure_metric_columns() -> bool:
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "metric_points" not in inspector.get_table_names():
        return False
    existing = {column["name"] for column in inspector.get_columns("metric_points")}
    missing = [name for name in _METRIC_EXTRA_COLUMNS if name not in existing]
    if not missing:
        return False
    with engine.begin() as connection:
        for name in missing:
            connection.execute(
                text(
                    f"ALTER TABLE metric_points ADD COLUMN {name} {_METRIC_EXTRA_COLUMNS[name]}"
                )
            )
    return True


# 账户余额 / 日预算 / ROI 目标 / 素材标签：新增列，老库同样按需补
_EXTRA_COLUMNS = {
    # 追投提交幂等键：老库补列后 4 分钟重试也不会重复建任务
    "batch_jobs": {
        "request_id": "VARCHAR(64) DEFAULT ''",
    },
    "advertisers": {
        "balance": "FLOAT",
        "balance_synced_at": "TIMESTAMP",
        "balance_error": "VARCHAR(255) DEFAULT ''",
        "pace_today_cost": "FLOAT",
        "pace_baseline_cost": "FLOAT",
        "pace_sample_days": "INTEGER DEFAULT 0",
        "pace_window_hours": "INTEGER DEFAULT 0",
        "pace_synced_at": "TIMESTAMP",
        "pace_error": "VARCHAR(255) DEFAULT ''",
        "roi_target": "FLOAT",
        "budget_unlimited": "BOOLEAN DEFAULT 0",
        # 投放状态：官方 status 原文与判断依据（计划/预算/ROI/主播/modify_time）
        "delivery_status": "VARCHAR(32) DEFAULT ''",
        "delivery_opt_status": "VARCHAR(16) DEFAULT ''",
        "delivery_plan_id": "VARCHAR(32) DEFAULT ''",
        "delivery_plan_name": "VARCHAR(200) DEFAULT ''",
        "delivery_plan_budget": "FLOAT",
        "delivery_plan_roi_goal": "FLOAT",
        "delivery_anchor_name": "VARCHAR(128) DEFAULT ''",
        "delivery_anchor_avatar": "VARCHAR(512) DEFAULT ''",
        "delivery_modify_time": "VARCHAR(32) DEFAULT ''",
        "delivery_synced_at": "TIMESTAMP",
        "delivery_error": "VARCHAR(255) DEFAULT ''",
        # 授权抖音号头像（today_live/room/get 的 aweme_avatar[0]，签名直链会过期）
        "aweme_id": "VARCHAR(32) DEFAULT ''",
        "aweme_name": "VARCHAR(128) DEFAULT ''",
        "aweme_avatar": "VARCHAR(512) DEFAULT ''",
        "aweme_avatar_at": "TIMESTAMP",
    },
    # 直播场次维表：抖音头像/昵称（老库按需补列）
    "dim_live_room_session": {
        "aweme_avatar": "VARCHAR(512) DEFAULT ''",
        "aweme_name": "VARCHAR(128) DEFAULT ''",
        "aweme_avatar_at": "TIMESTAMP",
        # 场次商品 / 人群可用性（today_live 两接口只对当日场次有效）
        "products_status": "VARCHAR(16) DEFAULT 'not_pulled'",
        "products_error": "VARCHAR(400) DEFAULT ''",
        "products_note": "VARCHAR(400) DEFAULT ''",
        "products_fetched_at": "TIMESTAMP",
        "audience_status": "VARCHAR(16) DEFAULT 'not_pulled'",
        "audience_error": "VARCHAR(400) DEFAULT ''",
        "audience_fetched_at": "TIMESTAMP",
    },
    "ad_plans": {"roi_goal": "FLOAT"},
    "creatives": {"tags": "VARCHAR(128) DEFAULT ''"},
    "batch_job_items": {
        "api_path": "VARCHAR(160) DEFAULT ''",
        "params_json": "TEXT",
        "result_id": "VARCHAR(32) DEFAULT ''",
        "duration_ms": "INTEGER",
    },
    # 主播信息库可选字段（老库补列，不改 host_id 语义）
    "live_host": {
        "avatar_url": "VARCHAR(512) DEFAULT ''",
        "bio": "VARCHAR(400) DEFAULT ''",
        "tags_json": "TEXT DEFAULT '[]'",
        "status": "VARCHAR(16) DEFAULT 'active'",
    },
    # 判定流水记录本轮命中的优先级/条件（P0、P1-条件一、P1-条件二）
    "live_auto_boost_events": {
        "rule_tier": "VARCHAR(8) DEFAULT ''",
        "rule_condition": "VARCHAR(32) DEFAULT ''",
    },
    # 观测缺口：停机期间没观测到的时长，本场起点无法用缺口前的旧事件推断
    "live_plan_status_events": {
        "observation_gap_seconds": "INTEGER DEFAULT 0",
    },
    # 计划名：商品库/素材库「关联计划」弹层需要展示计划名与 ID
    "bridge_plan_material": {"plan_name": "VARCHAR(200) DEFAULT ''"},
    "fact_plan_product_daily": {"plan_name": "VARCHAR(200) DEFAULT ''"},
    # 素材播放/点击指标 + 千川官方素材标签/创建时间（老行为 NULL，不冒充 0）
    "fact_material_daily": {
        "show_cnt": "FLOAT",
        "click_cnt": "FLOAT",
        "ctr": "FLOAT",
        "play_cnt": "FLOAT",
        "play_2s_rate": "FLOAT",
        "play_3s_rate": "FLOAT",
        "play_5s_rate": "FLOAT",
        "play_10s_rate": "FLOAT",
        "avg_watch_sec": "FLOAT",
        "play_finish_rate": "FLOAT",
        "like_cnt": "FLOAT",
        "comment_cnt": "FLOAT",
        "follow_cnt": "FLOAT",
        "material_advice": "VARCHAR(32) DEFAULT ''",
        "material_video_type": "VARCHAR(16) DEFAULT ''",
        "material_create_time": "DATETIME",
    },
    # 素材审核状态：与 material_status 分开存，DELIVERY_OK 里仍可能有 REJECT
    # plan_joined_at：采集开始后观测到的「加入计划」时刻；历史存量保持 NULL
    # pool_joined_at：入池时间（优先素材报表创建时间，取不到用本地观测时间）
    "live_material_pool_items": {
        "audit_status": "VARCHAR(24) DEFAULT ''",
        "plan_joined_at": "DATETIME",
        "material_created_at": "DATETIME",
        "pool_joined_at": "DATETIME",
        "pool_joined_source": "VARCHAR(24) DEFAULT ''",
    },
    # 调控任务后台对账快照：状态/预算/时长/起止时间/当前素材/外部变更标记
    "control_task_material_snapshots": {
        "task_name": "VARCHAR(200) DEFAULT ''",
        "scene": "VARCHAR(32) DEFAULT ''",
        "budget": "FLOAT",
        "duration_hours": "FLOAT",
        "create_time": "VARCHAR(32) DEFAULT ''",
        "start_time": "VARCHAR(32) DEFAULT ''",
        "end_time": "VARCHAR(32) DEFAULT ''",
        "current_material_ids": "TEXT DEFAULT '[]'",
        "pending_change": "TEXT DEFAULT ''",
        "pending_at": "TIMESTAMP",
        "last_source": "VARCHAR(16) DEFAULT ''",
        "reconciled_at": "TIMESTAMP",
        "pool_state": "VARCHAR(16) DEFAULT ''",
        "paused_at": "TIMESTAMP",
        "paused_by": "VARCHAR(64) DEFAULT ''",
        "screen_material_id": "VARCHAR(32) DEFAULT ''",
        "smart_bid_type": "VARCHAR(24) DEFAULT ''",
        "bid": "FLOAT",
        "roi2_goal": "FLOAT",
    },
}


def _delivery_seed_fields(advertiser_id: str) -> dict:
    """种子阶段直接写入已实测的官方投放状态，保证首次打开页面即可见。"""
    seed = DELIVERY_STATUS_SEEDS.get(advertiser_id) or {}
    return {
        "delivery_status": seed.get("status", ""),
        "delivery_opt_status": seed.get("opt_status", ""),
        "delivery_plan_id": seed.get("plan_id", ""),
        "delivery_plan_name": seed.get("plan_name", ""),
        "delivery_plan_budget": seed.get("budget"),
        "delivery_plan_roi_goal": seed.get("roi_goal"),
        "delivery_anchor_name": seed.get("anchor_name", ""),
        "delivery_modify_time": seed.get("modify_time", ""),
    }


def _ensure_extra_columns() -> None:
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, columns in _EXTRA_COLUMNS.items():
            if table not in tables:
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    try:
                        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    except Exception as exc:  # 并发启动时可能已被其他进程补上
                        print(f"补列 {table}.{name} 跳过: {exc}")


def _ensure_query_indexes() -> None:
    """补大屏/明细高频查询索引（幂等）。

    672MB 级 SQLite 上，`live_material_pool_items` 只有 (advertiser_id, seen)，
    「当天新增」按 pool_joined_at、「未知明细」按 in_plan 过滤都会全表扫。
    CREATE INDEX 走 IF NOT EXISTS：重复启动不会报错也不会重建。
    """
    from sqlalchemy import inspect, text

    indexes = {
        "live_material_pool_items": {
            "ix_material_pool_adv_joined": ("advertiser_id", "pool_joined_at"),
            "ix_material_pool_adv_inplan": ("advertiser_id", "in_plan"),
        },
        "live_cost_snapshots": {
            "ix_live_snapshot_adv_scope_time": ("advertiser_id", "scope", "captured_at"),
            "ix_live_snapshot_adv_date": ("advertiser_id", "stat_date"),
            # /m0/status 与绑定率：按 scope/source_key/stat_date 过滤，没有 advertiser 前缀
            "ix_live_snapshot_scope_source_date": ("scope", "source_key", "stat_date"),
            "ix_live_snapshot_scope_captured": ("scope", "captured_at"),
        },
        # 四要素绑定率要按 session_start_at 扫桥表，混口径检测再扫一次
        "bridge_material_session": {
            "ix_bridge_session_start": ("session_start_at",),
            "ix_bridge_adv_material_start": (
                "advertiser_id",
                "material_id",
                "session_start_at",
            ),
        },
        # 商品覆盖统计只按 stat_date 过滤（不带 advertiser 前缀）
        "fact_live_session_product": {
            "ix_fact_live_product_date": ("stat_date",),
        },
        "dim_live_room_session": {
            "ix_live_room_session_date": ("stat_date",),
        },
    }
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, items in indexes.items():
            if table not in tables:
                continue
            for name, columns in items.items():
                try:
                    connection.execute(
                        text(
                            f"CREATE INDEX IF NOT EXISTS {name} ON {table} "
                            f"({', '.join(columns)})"
                        )
                    )
                except Exception as exc:  # 并发启动 / 方言差异都只跳过
                    print(f"补索引 {table}.{name} 跳过: {exc}")


def _migrate_material_pool_join() -> None:
    """素材池入池时间口径迁移（幂等）：先落部署基线，再把部署前的历史行改回未知。

    规则（用户 2026-12-18 确认）：
    - 部署基线只写一次，之后恒定，用来区分「历史行」和「部署后新入池」；
    - 历史行有平台创建时间的，入池时间改成平台创建时间（一次性回填，可追溯）；
    - 历史行的「本地观测时间」一律清空，绝不能让老行被盖上「今天」，这是数量放大的根因；
    - 部署后新入池的行（first_seen_at >= 部署时间）保持写入时的固定值，不再改写。
    迁移可重复执行：每条的 WHERE 都带来源/时间条件，第二次执行不会改动任何行。
    """
    from sqlalchemy import text

    from app.core.clock import utcnow
    from app.models.live import LiveMaterialPoolDeploy

    db = SessionLocal()
    try:
        baseline = db.get(LiveMaterialPoolDeploy, 1)
        if baseline is None:
            baseline = LiveMaterialPoolDeploy(
                id=1, deployed_at=utcnow(), note="入池时间口径上线基线"
            )
            db.add(baseline)
            try:
                db.commit()
            except Exception:
                # 并发启动时可能已被其它进程写入，回滚后重读即可
                db.rollback()
                baseline = db.get(LiveMaterialPoolDeploy, 1)
        if baseline is None:
            print("入池时间口径迁移跳过：部署基线不可用")
            return
        deploy_at = baseline.deployed_at
        params = {"deploy": deploy_at}
        history = "COALESCE(first_seen_at, '1970-01-01 00:00:00') < :deploy"
        # 1) 历史行：有平台创建时间 → 入池时间固定为平台值（来源可追溯）
        db.execute(
            text(
                "UPDATE live_material_pool_items "
                "SET pool_joined_at = material_created_at, "
                "pool_joined_source = 'report_create_time' "
                "WHERE material_created_at IS NOT NULL "
                "AND (pool_joined_at IS NULL "
                "OR pool_joined_source NOT IN ('report_create_time')) "
                f"AND {history}"
            ),
            params,
        )
        # 2) 历史行：本地观测时间一律清空，等报表回填；报表也没有就保持未知
        db.execute(
            text(
                "UPDATE live_material_pool_items "
                "SET pool_joined_at = NULL, pool_joined_source = '' "
                "WHERE pool_joined_source = 'local_observed' "
                f"AND {history}"
            ),
            params,
        )
        # 3) 旧版本遗留：有入池时间但没有来源标记、且平台创建时间未知 → 清空
        db.execute(
            text(
                "UPDATE live_material_pool_items "
                "SET pool_joined_at = NULL "
                "WHERE pool_joined_source = '' "
                "AND pool_joined_at IS NOT NULL "
                "AND material_created_at IS NULL"
            )
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"入池时间口径迁移失败: {exc}")
    finally:
        db.close()


def _migrate_legacy_v3_sync_runs(session_factory=None) -> None:
    """一次性清理旧 v3 场次同步记录（幂等）。

    更新前的调度调用过巨量引擎接口 report/live_room/analysis/get，
    在 sync_runs 里留下 status=error/permission_denied + 40002 原文。
    v3 已停用，这些行不改会让页面继续显示「场次同步失败」红条，
    让人误以为现在还在调那个接口。这里统一归一成 local_only。
    """
    from sqlalchemy import text

    db = (session_factory or SessionLocal)()
    try:
        result = db.execute(
            text(
                "UPDATE sync_runs "
                "SET status = 'local_only', "
                "    message = :message "
                "WHERE source = 'qianchuan' AND granularity = 'room' "
                "  AND message LIKE '%live_room/analysis%'"
            ),
            {
                "message": (
                    "历史 v3 直播场次接口已停用（跨平台无权限）；"
                    "场次发现已切 today_live/room/get，历史场次仅保留本地观测"
                )
            },
        )
        db.commit()
        if result.rowcount:
            print(f"旧 v3 场次同步记录已归一为 local_only：{result.rowcount} 行")
    except Exception as exc:  # 迁移失败不能挡住启动
        db.rollback()
        print(f"旧 v3 场次同步记录迁移失败: {exc}")
    finally:
        db.close()


def _seed_rbac(db: Session) -> None:
    for item in PERMISSION_CATALOG:
        permission = db.scalars(
            select(Permission).where(Permission.code == item["code"])
        ).first()
        if permission is None:
            permission = Permission(**item)
            db.add(permission)
        else:
            permission.name = item["name"]
            permission.module = item["module"]
            permission.phase = item["phase"]
    db.commit()

    permission_map = {
        item.code: item for item in db.scalars(select(Permission)).all()
    }
    for definition in ROLE_DEFINITIONS:
        role = db.scalars(select(Role).where(Role.code == definition["code"])).first()
        if role is None:
            role = Role(
                code=definition["code"],
                name=definition["name"],
                description=definition["description"],
            )
            db.add(role)
            db.flush()
        else:
            role.name = definition["name"]
            role.description = definition["description"]
        existing = {item.code for item in role.permissions}
        for code in definition["permissions"]:
            if code not in existing and code in permission_map:
                role.permissions.append(permission_map[code])
    db.commit()


def _seed_users(db: Session) -> None:
    roles = {role.code: role for role in db.scalars(select(Role)).all()}
    for item in DEMO_USERS:
        exists = db.scalars(select(User).where(User.username == item["username"])).first()
        if exists:
            continue
        db.add(
            User(
                username=item["username"],
                name=item["name"],
                password_hash=hash_password(item["password"]),
                role_id=roles[item["role"]].id,
                data_scope=item["data_scope"],
                status="active",
                must_change_password=False,
            )
        )
    db.commit()


def _seed_accounts(db: Session) -> None:
    for index, item in enumerate(ACCOUNT_SEEDS):
        exists = db.scalars(
            select(Advertiser).where(Advertiser.advertiser_id == item["advertiser_id"])
        ).first()
        if exists:
            # 老库补字段：余额 / ROI 目标为空时用种子值补齐（mock 口径）
            if exists.balance is None:
                exists.balance = item.get("balance")
            if exists.roi_target is None:
                exists.roi_target = item.get("roi_target")
            if not exists.daily_budget:
                exists.daily_budget = item["daily_budget"]
            if not exists.delivery_status:
                for field, value in _delivery_seed_fields(item["advertiser_id"]).items():
                    setattr(exists, field, value)
            continue
        db.add(
            Advertiser(
                advertiser_id=item["advertiser_id"],
                name=item["name"],
                industry=item["industry"],
                auth_status=item["auth_status"],
                status="active",
                daily_budget=item["daily_budget"],
                balance=item.get("balance"),
                roi_target=item.get("roi_target"),
                shop_id=item["shop_id"],
                business_mode="uni_promotion",
                last_sync_status="unknown",
                **_delivery_seed_fields(item["advertiser_id"]),
            )
        )
        # 店铺映射先填广告主侧，shop_id 用空串占位表示「尚未绑定店铺」
        db.add(
            ShopAdvertiserMap(
                shop_id="", advertiser_id=item["advertiser_id"], is_primary=index == 0
            )
        )
    db.commit()

    for index, name in enumerate(ROOM_NAME_POOL):
        room_id = f"room_{index + 1:02d}"
        if db.scalars(select(LiveRoom).where(LiveRoom.room_id == room_id)).first():
            continue
        account = ACCOUNT_SEEDS[index] if index < len(ACCOUNT_SEEDS) else None
        db.add(
            LiveRoom(
                room_id=room_id,
                name=name,
                advertiser_id=account["advertiser_id"] if account else None,
                status="active" if account and account["auth_status"] == "authorized" else "pending",
            )
        )
    db.commit()


def _seed_plans_and_creatives(db: Session) -> None:
    authorized = [
        item for item in ACCOUNT_SEEDS if item["auth_status"] == "authorized"
    ]
    for item in authorized:
        advertiser_id = item["advertiser_id"]
        if db.scalars(select(AdPlan).where(AdPlan.advertiser_id == advertiser_id)).first():
            _backfill_roi_goal(db, advertiser_id)
        else:
            rnd = random.Random(f"seed:{advertiser_id}")
            for index, name in enumerate(PLAN_NAME_POOL):
                audit_status = "rejected" if index == len(PLAN_NAME_POOL) - 1 else "approved"
                if index == 3:
                    audit_status = "reviewing"
                db.add(
                    AdPlan(
                        advertiser_id=advertiser_id,
                        plan_id=f"{advertiser_id[-8:]}{index + 1:02d}",
                        name=name,
                        status="enable" if index < len(PLAN_NAME_POOL) - 2 else "disable",
                        audit_status=audit_status,
                        bid=round(rnd.uniform(1.2, 4.8), 2),
                        budget=round(rnd.choice([500, 800, 1000, 1500, 2000, 3000]), 2),
                        delivery_mode=rnd.choice(["MANUAL", "AUTO"]),
                        # 综合营销ROI目标（计划级 roi2_goal）
                        roi_goal=round(rnd.uniform(85, 120), 2),
                        # 前 6 条归直播全域，后 2 条归商品全域，用于三视图过滤
                        promotion_scope="live" if index < 6 else "product",
                    )
                )
        _backfill_creative_tags(db, advertiser_id)
        if not db.scalars(select(Creative).where(Creative.advertiser_id == advertiser_id)).first():
            for index, name in enumerate(CREATIVE_NAME_POOL):
                db.add(
                    Creative(
                        advertiser_id=advertiser_id,
                        creative_id=f"{advertiser_id[-6:]}{index + 1:03d}",
                        name=name,
                        material_type="video" if index % 3 else "image",
                        promotion_scope="live" if index < 5 else "product",
                        tags="爆款" if index < 2 else ("待优化" if index < 4 else "已跑量"),
                    )
                )
    db.commit()


def _backfill_roi_goal(db: Session, advertiser_id: str) -> None:
    missing = db.scalars(
        select(AdPlan).where(AdPlan.advertiser_id == advertiser_id, AdPlan.roi_goal.is_(None))
    ).all()
    for plan in missing:
        plan.roi_goal = round(random.Random(f"roi:{plan.plan_id}").uniform(85, 120), 2)


def _backfill_creative_tags(db: Session, advertiser_id: str) -> None:
    missing = db.scalars(
        select(Creative).where(Creative.advertiser_id == advertiser_id, Creative.tags == "")
    ).all()
    missing.sort(key=lambda item: item.creative_id)
    for index, creative in enumerate(missing):
        creative.tags = "爆款" if index < 2 else ("待优化" if index < 4 else "已跑量")


def _seed_operator_bindings(db: Session) -> None:
    """运营/剪辑默认只绑定一个账户，用来演示行级数据过滤。"""
    account_ids = [item["advertiser_id"] for item in ACCOUNT_SEEDS if item["auth_status"] == "authorized"]
    if not account_ids:
        return
    for username in ("operator01", "editor01"):
        user = db.scalars(select(User).where(User.username == username)).first()
        if user is None:
            continue
        exists = db.scalars(
            select(UserAccountScope).where(UserAccountScope.user_id == user.id)
        ).first()
        if exists:
            continue
        db.add(
            UserAccountScope(
                user_id=user.id, resource_type="advertiser", resource_id=account_ids[0]
            )
        )
    db.commit()


def _seed_brands(db: Session) -> None:
    """品牌 seed：按 code 幂等；已导入画像的品牌不覆盖（详见 brand_service.seed_brands）。"""
    from app.services.brand_service import seed_brands

    result = seed_brands(db)
    if result.get("missing") or result.get("error"):
        print(f"品牌 seed 未执行：{result}")
    elif result.get("created") or result.get("filled"):
        print(
            "品牌 seed 完成：新建 {created}，补写画像 {filled}，跳过 {skipped}".format(**result)
        )


def seed_all(db: Session, with_metrics: bool = True) -> None:
    _seed_rbac(db)
    _seed_users(db)
    _seed_accounts(db)
    _seed_plans_and_creatives(db)
    _seed_operator_bindings(db)
    _seed_brands(db)
    if with_metrics:
        from app.models.metrics import MetricPoint

        if db.scalars(select(MetricPoint.id)).first() is None:
            # 先灌已验证的 7 天真实窗口，再补当天，保证累计消耗可核对
            for stat_date in [*REAL_STAT_WINDOW, date.today()]:
                sync_date(db, stat_date)


def init_database(with_metrics: bool = True) -> None:
    create_schema()
    columns_added = _ensure_metric_columns()
    _ensure_extra_columns()
    _ensure_query_indexes()
    _migrate_material_pool_join()
    _migrate_legacy_v3_sync_runs()
    db = SessionLocal()
    try:
        seed_all(db, with_metrics=with_metrics)
        if columns_added and with_metrics:
            # 老库补列后历史指标行的成交/退款列为空，用同一窗口重新 upsert 回填
            for stat_date in [*REAL_STAT_WINDOW, date.today()]:
                sync_date(db, stat_date)
    finally:
        db.close()


if __name__ == "__main__":
    init_database()
    print("数据库初始化完成：", date.today().isoformat())
