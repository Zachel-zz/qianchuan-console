"""全域素材池：账户下全域抓取到的全部素材（含未加入投放）。

业务事实（用户确认 + 接口实测 2026-11-14，账户 1866351496458307 / 1772821825448963）：
- 素材有两个来源：本地上传到千川素材库、抖音号主页发布的视频；全域会自动抓取进来。
- 抓到的素材要**手动加入全域投放**才能被调控（追投）；未加入投放的素材全域也会
  拿去测并可能产生消耗，但不可调控。
- 接口侧拿到三份清单：
  1) uni_promotion/ad/material/get  已加入投放（material_status 区分投放中/不可投/已删除）
  2) file/video/aweme/get           抖音号主页视频全量（含未加入投放，无创建时间字段）
  3) video/get                      千川素材库本地上传视频（含未加入投放，有 create_time）
- 「是否已加入投放」= material_id 是否出现在第 1 份清单里；
- 「入池时间」记 pool_joined_at：平台没有入池创建时间字段，优先取素材报表创建时间
  （material_create_time_v2 / 素材库 create_time）作参考，取不到用首次观测时间并标注来源；
  「当天新增素材」按它判定。历史存量保持 NULL，不拿观测时间冒充。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.db.session import run_write
from app.models.live import LiveAwemeMaterial, LiveMaterialPoolDeploy, LiveMaterialPoolItem
from app.services import material_board_service as mbs

logger = logging.getLogger(__name__)
TZ_CN = timezone(timedelta(hours=8))


def _today_cn() -> date:
    return datetime.now(TZ_CN).date()


def _get(path: str, params: dict, token: str):
    _REQUESTS["n"] += 1
    return mbs._get(path, params, token)

POOL_TTL_SECONDS = 300  # 5 分钟一轮；抖音主页只抓增量首页，全量留给每天 00:05 的日切基线
# 历史存量回填：报表窗口最多取 180 天，单账户最多翻 60 页（200 条/页）
REPORT_BACKFILL_DAYS = 180
MAX_BACKFILL_PAGES = 60
PLAN_PAGE_SIZE = 100
MAX_AWEME_PAGES = 400  # 日切全量实测 117 页；增量模式首页即可停
MAX_LIBRARY_PAGES = 20
MAX_POOL_ACCOUNTS = 5
DAY_BASELINE_HOUR = 0
DAY_BASELINE_MINUTE = 5

# 单轮采集的实际上游请求数（供调度状态与日志核对频控）
_REQUESTS = {"n": 0}
# 素材库（本地上传）读取失败后的退避截止时间；本轮它不参与「当天新增」判定
_LIBRARY_BACKOFF_UNTIL: datetime | None = None

AWEME_VIDEO_PATH = "/open_api/v1.0/qianchuan/file/video/aweme/get/"
AWEME_AUTH_PATH = "/open_api/v1.0/qianchuan/aweme/authorized/get/"
LIBRARY_VIDEO_PATH = "/open_api/v1.0/qianchuan/video/get/"

SOURCE_LABELS = {"aweme": "抖音主页", "local": "本地上传", "unknown": "来源未知"}
STATUS_LABELS = {
    "DELIVERY_OK": "投放中",
    "DELIVERY_NOT": "已加入·不可投",
    "DELETED": "已加入·已删除",
    "EXCLUDE": "已加入·已排除",
    "UNADDED": "未加入投放",
}
# 平台 material_status 的「已删除」判定：官方枚举是 DELETED，线上也见过 DELETE，
# 用前缀匹配兼容；不能用等值比较，也不能把 DELIVERY_OK 误伤进来。
DELETED_STATUS_PREFIX = "DELETE"


def is_deleted_status(status: str | None) -> bool:
    return str(status or "").strip().upper().startswith(DELETED_STATUS_PREFIX)


def not_deleted_filter():
    """SQL 侧同口径条件：material_status 不以 DELETE 开头（大小写/空格容错，NULL 视为未删除）。"""
    return ~func.coalesce(
        func.upper(func.trim(LiveMaterialPoolItem.material_status)), ""
    ).like(f"{DELETED_STATUS_PREFIX}%")

_POOL_STATE: dict[str, dict] = {}

# 抖音主页视频链接：`file/video/aweme/get` 返回的 url 就是这个格式（实测与
# https://www.douyin.com/video/<aweme_item_id> 完全一致），因此拿到 aweme_item_id
# 即可拼链接，不必为每张卡片额外打上游接口。
DOUYIN_VIDEO_URL = "https://www.douyin.com/video/{item_id}"


def douyin_video_url(aweme_item_id: str) -> str:
    value = str(aweme_item_id or "").strip()
    return DOUYIN_VIDEO_URL.format(item_id=value) if value else ""


def aweme_link_map(
    db: Session, keys: set[tuple[str, str]]
) -> dict[tuple[str, str], str]:
    """(advertiser_id, material_id) → 抖音主页视频链接。

    只认「授权抖音号主页视频」的 aweme_item_id：先取计划素材关系表已记录的
    aweme_item_id，缺失的再按 (账户, material_id) 回查主页素材池；池里也没有
    （本地素材 / 素材库上传）就不给链接，界面保持纯文本。
    """
    from app.models.catalog import BridgePlanMaterial

    pairs = {(str(adv), str(mid)) for adv, mid in (keys or set()) if adv and mid}
    if not pairs:
        return {}
    advertisers = {adv for adv, _ in pairs}
    material_ids = {mid for _, mid in pairs}

    item_by_pair: dict[tuple[str, str], str] = {}
    rows = db.execute(
        select(
            BridgePlanMaterial.advertiser_id,
            BridgePlanMaterial.material_id,
            BridgePlanMaterial.aweme_item_id,
        ).where(
            BridgePlanMaterial.advertiser_id.in_(advertisers),
            BridgePlanMaterial.material_id.in_(material_ids),
        )
    ).all()
    for advertiser_id, material_id, aweme_item_id in rows:
        key = (str(advertiser_id), str(material_id))
        value = str(aweme_item_id or "").strip()
        # 商品计划行优先（它的 aweme 关联最完整），同 key 只取第一个非空
        if value and not item_by_pair.get(key):
            item_by_pair[key] = value

    missing = {pair for pair in pairs if not item_by_pair.get(pair)}
    if missing:
        missing_ids = {mid for _, mid in missing}
        aweme_rows = db.execute(
            select(
                LiveAwemeMaterial.advertiser_id,
                LiveAwemeMaterial.material_id,
                LiveAwemeMaterial.aweme_item_id,
            ).where(
                LiveAwemeMaterial.advertiser_id.in_(advertisers),
                LiveAwemeMaterial.material_id.in_(missing_ids),
                LiveAwemeMaterial.aweme_item_id != "",
            )
        ).all()
        for advertiser_id, material_id, aweme_item_id in aweme_rows:
            pair = (str(advertiser_id), str(material_id))
            if pair in missing and not item_by_pair.get(pair):
                item_by_pair[pair] = str(aweme_item_id)

    # 兜底：同一素材只在另一个账户的主页池里登记过（跨店共用的视频），唯一才采用
    still_missing = {pair for pair in missing if not item_by_pair.get(pair)}
    if still_missing:
        cross_rows = db.execute(
            select(
                LiveAwemeMaterial.material_id,
                LiveAwemeMaterial.aweme_item_id,
            ).where(
                LiveAwemeMaterial.material_id.in_(
                    {mid for _, mid in still_missing}
                ),
                LiveAwemeMaterial.aweme_item_id != "",
            )
        ).all()
        candidates: dict[str, set[str]] = {}
        for material_id, aweme_item_id in cross_rows:
            candidates.setdefault(str(material_id), set()).add(str(aweme_item_id))
        for pair in still_missing:
            values = candidates.get(pair[1]) or set()
            if len(values) == 1:
                item_by_pair[pair] = next(iter(values))

    return {
        pair: douyin_video_url(item_id)
        for pair, item_id in item_by_pair.items()
        if item_id
    }



def active_account_ids(db: Session) -> list[str]:
    """当前需要采集素材池的账户（启用 + 在播），最多 MAX_POOL_ACCOUNTS 个。"""
    from app.models.advertising import Advertiser

    return [
        str(item)
        for item in db.scalars(
            select(Advertiser.advertiser_id)
            .where(
                Advertiser.status == "active",
                Advertiser.delivery_status == "DELIVERY_OK",
            )
            .order_by(Advertiser.id)
        ).all()
    ][:MAX_POOL_ACCOUNTS]


def baseline_account_ids(db: Session) -> list[str]:
    """日切基线（主页素材全量映射）的账户范围：全部启用账户，不要求在播。

    抖音主页素材池是补片链路的链接来源，账户不开播也必须每天补一次映射；
    5 分钟增量采集仍只跑在播账户，避免给未开播账户白烧配额。
    """
    from app.models.advertising import Advertiser

    return [
        str(item)
        for item in db.scalars(
            select(Advertiser.advertiser_id)
            .where(Advertiser.status == "active")
            .order_by(Advertiser.id)
        ).all()
    ]


def has_day_baseline(db: Session, advertiser_id: str, today: date | None = None) -> bool:
    """该账户当天是否已建立主页素材日切基线。"""
    return (
        db.scalar(
            select(LiveAwemeMaterial.id).where(
                LiveAwemeMaterial.advertiser_id == str(advertiser_id),
                LiveAwemeMaterial.baseline_date == (today or _today_cn()),
                LiveAwemeMaterial.is_day_baseline.is_(True),
            )
        )
        is not None
    )


def baseline_progress(db: Session, advertiser_ids: list[str] | None = None) -> dict:
    """日切基线进度（供 /dashboard/live-board/status 展示，纯读库）。"""
    today = _today_cn()
    ids = (
        [str(item) for item in advertiser_ids]
        if advertiser_ids
        else baseline_account_ids(db)
    )
    done = [advertiser_id for advertiser_id in ids if has_day_baseline(db, advertiser_id, today)]
    pending = [advertiser_id for advertiser_id in ids if advertiser_id not in done]
    return {
        "date": today.isoformat(),
        "total": len(ids),
        "done": len(done),
        "pending": len(pending),
        "doneIds": done,
        "pendingIds": pending,
    }


def _plan_materials(advertiser_id: str, token: str) -> tuple[dict[str, dict], set[str], list[str]]:
    """已加入投放的素材：CUSTOM + 全部状态，返回素材表 + 主页视频 id 集合。

    只拉 DELIVERY_OK 会漏掉 DELIVERY_NOT/DELETED/EXCLUDE，把这些已在计划里的素材
    误判成「未加入投放」；主页素材还要用 aweme_item_id 兜底匹配（部分 material_id 为空）。
    逐计划清单走 material_board_service 的共享缓存，自动加素材/大屏兜底复用同一份。
    """
    ads, ad_error = mbs._ad_ids(advertiser_id, token)
    items: dict[str, dict] = {}
    aweme_ids: set[str] = set()
    errors: list[str] = []
    if ad_error:
        errors.append(f"计划列表读取失败：{ad_error}")
        return items, aweme_ids, errors
    for ad_id in ads:
        result = mbs.plan_materials(
            advertiser_id, str(ad_id), "LIVE_PROM_GOODS", token
        )
        _REQUESTS["n"] += int(result.get("requests") or 0)
        if not result.get("complete"):
            errors.append(
                str(result.get("error") or f"计划 {ad_id} 素材清单不完整")
            )
            break
        for record in result.get("records") or []:
            # 官方字段：CUSTOM=自提（可调控），AUTO/空=系统智选素材（含智选商品素材），
            # 后者不属于直播计划的自有视频，不能进入「已加入投放」清单。
            material_id = str(record.get("materialId") or "")
            aweme_id = str(record.get("awemeItemId") or "")
            if aweme_id:
                aweme_ids.add(aweme_id)
            if not material_id:
                continue
            # 同一素材会出现在多个计划里，平台只在部分计划返回 audit_status；
            # 不能用后返回的空值覆盖已拿到的 PASS / REJECT。
            prev_audit = str((items.get(material_id) or {}).get("auditStatus") or "")
            items[material_id] = {
                "materialId": material_id,
                "source": "aweme" if aweme_id else "unknown",
                "awemeItemId": aweme_id,
                "title": str(record.get("title") or ""),
                "coverUrl": str(record.get("coverUrl") or ""),
                "duration": int(record.get("duration") or 0),
                "inPlan": True,
                "status": str(record.get("status") or ""),
                "auditStatus": str(record.get("auditStatus") or prev_audit),
                "costToday": float(record.get("cost") or 0),
            }
    return items, aweme_ids, errors


def _aweme_videos(
    advertiser_id: str, token: str, known: set[str] | None = None
) -> tuple[dict[str, dict], dict[str, dict], list[str]]:
    """抖音号主页视频。

    返回两份：按 material_id 归集的素材池条目（供池表落库）、按 aweme_item_id 归集的
    完整清单（含 material_id 为空的，供日切基线与「当天新增」判定）。

    翻页按发布时间倒序。known 非空时走增量：整页都已知就停，避免每 5 分钟拉完整历史。
    """
    items: dict[str, dict] = {}
    all_items: dict[str, dict] = {}
    errors: list[str] = []
    body, error = _get(AWEME_AUTH_PATH, {"advertiser_id": advertiser_id}, token)
    if error:
        return items, all_items, [f"抖音号读取失败：{error}"]
    aweme_ids = [
        str(item.get("aweme_id"))
        for item in (((body or {}).get("data") or {}).get("aweme_id_list") or [])
        if item.get("aweme_id")
    ]
    for aweme_id in aweme_ids[:2]:
        cursor = 0
        page = 0
        while page < MAX_AWEME_PAGES:
            params = {
                "advertiser_id": advertiser_id,
                "aweme_id": aweme_id,
                "page_size": 100,
            }
            if cursor:
                params["cursor"] = cursor
            body, error = _get(AWEME_VIDEO_PATH, params, token)
            if error:
                errors.append(f"抖音主页视频读取失败：{error}")
                break
            data = (body or {}).get("data") or {}
            videos = data.get("video_list") or []
            info = data.get("page_info") or {}
            page_new = 0
            for video in videos:
                aweme_item_id = str(video.get("aweme_item_id") or "")
                material_id = str(video.get("material_id") or "")
                if aweme_item_id and (not known or aweme_item_id not in known):
                    page_new += 1
                if aweme_item_id:
                    all_items[aweme_item_id] = {
                        "materialId": material_id,
                        "awemeItemId": aweme_item_id,
                        "title": str(video.get("title") or ""),
                        "coverUrl": video.get("video_cover_url") or "",
                        "duration": int(mbs._num(video.get("duration")) or 0),
                    }
                if not material_id:
                    continue
                items[material_id] = {
                    "materialId": material_id,
                    "source": "aweme",
                    "awemeItemId": aweme_item_id,
                    "title": str(video.get("title") or ""),
                    "coverUrl": video.get("video_cover_url") or "",
                    "duration": int(mbs._num(video.get("duration")) or 0),
                    "inPlan": False,
                }
            page += 1
            # 增量模式：整页没有新 aweme_item_id，说明后面只会更旧，直接停
            if known and page_new == 0:
                break
            if not info.get("has_more") or not videos:
                break
            cursor = info.get("cursor") or 0
            time.sleep(0.25)
    return items, all_items, errors


def _library_videos(advertiser_id: str, token: str) -> tuple[dict[str, dict], list[str]]:
    """千川素材库本地上传视频（含未加入投放的），page 翻页。"""
    items: dict[str, dict] = {}
    errors: list[str] = []
    page = 1
    while page <= MAX_LIBRARY_PAGES:
        body, error = _get(
            LIBRARY_VIDEO_PATH,
            {"advertiser_id": advertiser_id, "page": page, "page_size": PLAN_PAGE_SIZE},
            token,
        )
        if error:
            errors.append(f"素材库读取失败：{error}")
            break
        data = (body or {}).get("data") or {}
        videos = data.get("list") or []
        for video in videos:
            material_id = str(video.get("material_id") or "")
            if not material_id:
                continue
            items[material_id] = {
                "materialId": material_id,
                "source": "local",
                "awemeItemId": "",
                "title": str(video.get("filename") or ""),
                "coverUrl": video.get("poster_url") or "",
                "duration": int(mbs._num(video.get("duration")) or 0),
                "inPlan": False,
                # 素材库有真实上传时间（北京时间），能比观测时间更准地判断「新增」
                "createTime": str(video.get("create_time") or ""),
            }
        info = data.get("page_info") or {}
        if page >= int(info.get("total_page") or 1) or not videos:
            break
        page += 1
    return items, errors


def capture(db: Session, advertiser_ids: list[str] | None = None, force: bool = False) -> dict:
    """采集一轮素材池（5 分钟一次，force=True 跳过 TTL）。

    只采在播账户：大屏与素材排行只看在播直播间，未在播账户不需要占配额。
    抖音主页只抓增量（首页已全认识就停），完整历史留给每天 00:05 的日切基线。
    """
    global _LIBRARY_BACKOFF_UNTIL
    if advertiser_ids is None:
        from app.models.advertising import Advertiser

        ids = [
            str(item)
            for item in db.scalars(
                select(Advertiser.advertiser_id)
                .where(
                    Advertiser.status == "active",
                    Advertiser.delivery_status == "DELIVERY_OK",
                )
                .order_by(Advertiser.id)
            ).all()
        ]
    else:
        ids = [str(item) for item in advertiser_ids]
    ids = ids[:MAX_POOL_ACCOUNTS]
    now = utcnow()
    _REQUESTS["n"] = 0
    summary = {
        "accounts": 0,
        "items": 0,
        "skipped": 0,
        "errors": [],
        "fetchedAt": None,
        "requests": 0,
    }
    for advertiser_id in ids:
        state = _POOL_STATE.get(advertiser_id) or {}
        if (
            not force
            and state.get("fetchedAt")
            and (now - state["fetchedAt"]).total_seconds() < POOL_TTL_SECONDS
        ):
            summary["skipped"] += 1
            continue
        token = mbs._access_token(db)
        if not token:
            summary["errors"].append("缺少千川 access_token")
            break
        try:
            known = set(
                db.scalars(
                    select(LiveAwemeMaterial.aweme_item_id).where(
                        LiveAwemeMaterial.advertiser_id == advertiser_id
                    )
                ).all()
            )
            plan, plan_aweme_ids, plan_errors = _plan_materials(advertiser_id, token)
            aweme, aweme_all, aweme_errors = _aweme_videos(advertiser_id, token, known)
            if _LIBRARY_BACKOFF_UNTIL and now < _LIBRARY_BACKOFF_UNTIL:
                library, library_errors = {}, []
            else:
                library, library_errors = _library_videos(advertiser_id, token)
                if library_errors:
                    # 素材库（本地上传）本轮不参与「当天新增」判定；失败只降级，
                    # 不回滚主页与计划清单，并退避 30 分钟，避免每轮空打请求。
                    _LIBRARY_BACKOFF_UNTIL = now + timedelta(minutes=30)
                    logger.warning("素材库读取失败，暂停 30 分钟：%s", library_errors[:1])
            # 计划清单优先：同 id 以「已加入投放」的状态为准
            merged = {**aweme, **library, **plan}
            errors = plan_errors + aweme_errors
            if errors:
                # 任一份清单不完整都不落库：缺页会把在投素材误判成「未加入投放」，
                # 进而错误阻断追投。保留上一轮数据，下一轮再试。
                _POOL_STATE[advertiser_id] = {
                    "fetchedAt": None,
                    "total": 0,
                    "errors": errors,
                }
                summary["errors"].extend(errors[:2])
                continue
            has_baseline = db.scalar(
                select(LiveAwemeMaterial.id).where(
                    LiveAwemeMaterial.advertiser_id == advertiser_id,
                    LiveAwemeMaterial.baseline_date == _today_cn(),
                    LiveAwemeMaterial.is_day_baseline.is_(True),
                )
            )
            today_new_ref: dict[str, int] = {}

            def _apply(captured_today_new=bool(has_baseline)) -> None:
                _persist(db, advertiser_id, merged, now)
                today_new_ref["n"] = _persist_aweme(
                    db,
                    advertiser_id,
                    aweme_all,
                    set(plan),
                    plan_aweme_ids,
                    today_new=captured_today_new,
                    # 增量只看到前几页，不能当成当日全量基线
                    mark_baseline=bool(has_baseline),
                )

            if not run_write(db, _apply, label=f"素材池落库 {advertiser_id}"):
                summary["errors"].append(f"{advertiser_id}: 素材池落库失败（SQLite 锁冲突重试仍失败）")
                _POOL_STATE[advertiser_id] = {
                    "fetchedAt": None,
                    "total": 0,
                    "errors": ["素材池落库失败，保留上一轮数据"],
                }
                continue
            today_new = today_new_ref.get("n", 0)
            # 创建时间/入池时间回填：素材报表口径（material_create_time_v2），每轮补当天，
            # 历史缺口按冷却时间补；不依赖用户打开素材排行，失败只降级
            try:
                created_sync = sync_report_create_times(db, advertiser_id, token)
            except Exception as exc:  # noqa: BLE001 - 回填失败不影响素材池落库
                created_sync = {"todayFilled": 0, "historyFilled": 0, "error": str(exc)[:120]}
                logger.warning("素材创建时间回填失败 %s：%s", advertiser_id, exc)
            _POOL_STATE[advertiser_id] = {
                "fetchedAt": now,
                "total": len(merged),
                "inPlan": sum(1 for item in merged.values() if item["inPlan"]),
                "unadded": sum(1 for item in merged.values() if not item["inPlan"]),
                "errors": errors,
                "todayNew": today_new,
                "createTimeFilled": created_sync.get("todayFilled", 0)
                + created_sync.get("historyFilled", 0),
            }
            summary["accounts"] += 1
            summary["items"] += len(merged)
            summary["errors"].extend(errors[:2])
        except Exception as exc:  # 单账户失败不影响其它账户
            logger.exception("素材池采集失败：%s", advertiser_id)
            db.rollback()
            summary["errors"].append(f"{advertiser_id}: {str(exc)[:120]}")
            _POOL_STATE[advertiser_id] = {"fetchedAt": None, "total": 0, "errors": [str(exc)[:200]]}
    summary["fetchedAt"] = now.isoformat(timespec="seconds")
    summary["requests"] = _REQUESTS["n"]
    return summary


def _local_create_time(item: dict) -> datetime | None:
    """素材库上传时间（北京时间字符串）→ UTC；解析失败返回 None。"""
    text = str(item.get("createTime") or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt) - timedelta(hours=8)
        except ValueError:
            continue
    return None


def deploy_baseline(db: Session) -> datetime | None:
    """入池时间口径的部署基线（单行，只读）。

    由启动迁移 init_db._migrate_material_pool_join 写入；拿不到时返回 None，
    调用方按「历史行」处理（不做本地入池时间兜底），宁可少算也不放大。
    """
    row = db.get(LiveMaterialPoolDeploy, 1)
    return row.deployed_at if row is not None else None


def _persist(db: Session, advertiser_id: str, merged: dict[str, dict], now: datetime) -> None:
    existing = {
        row.material_id: row
        for row in db.scalars(
            select(LiveMaterialPoolItem).where(LiveMaterialPoolItem.advertiser_id == advertiser_id)
        ).all()
    }
    is_first = not existing
    deploy_at = deploy_baseline(db)
    for row in existing.values():
        row.seen = False
    for material_id, item in merged.items():
        row = existing.get(material_id)
        created = _local_create_time(item)
        if row is None:
            # 新行：first_seen_at 记真实的首次观测时刻（不再用平台创建时间顶替），
            # 它同时是「部署后新入池」的判定依据。
            # 入池时间只写一次：平台创建时间优先；没有就取本次观测（部署后才允许），
            # 且必须确实在计划里（in_plan=1）才算入池。
            if created is not None:
                joined_at, joined_source = created, "report_create_time"
            elif item["inPlan"] and deploy_at is not None:
                joined_at, joined_source = now, "local_observed"
            else:
                joined_at, joined_source = None, ""
            db.add(
                LiveMaterialPoolItem(
                    advertiser_id=advertiser_id,
                    material_id=material_id,
                    source=item["source"],
                    in_plan=bool(item["inPlan"]),
                    material_status=str(item.get("status") or ""),
                    audit_status=str(item.get("auditStatus") or ""),
                    title=str(item.get("title") or "")[:255],
                    cover_url=str(item.get("coverUrl") or "")[:500],
                    duration=item.get("duration") or 0,
                    cost_today=float(item.get("costToday") or 0),
                    first_seen_at=now,
                    last_seen_at=now,
                    # 采集开始后首次出现就在计划里 → 就是「加入计划」的时刻；
                    # 首次采集整池都是历史存量，一律 NULL。
                    plan_joined_at=(now if (not is_first and bool(item["inPlan"])) else None),
                    material_created_at=created,
                    pool_joined_at=joined_at,
                    pool_joined_source=joined_source,
                    is_baseline=bool(is_first),
                    seen=True,
                )
            )
            continue
        row.source = item["source"]
        was_in_plan = bool(row.in_plan)
        row.in_plan = bool(item["inPlan"])
        # 只记录可观测的 0→1 跳变；历史 NULL 不补、不猜
        if row.in_plan and not was_in_plan:
            row.plan_joined_at = now
        if created is not None and row.material_created_at is None:
            row.material_created_at = created
        # 入池时间只写一次，写入后固定（平台创建时间不变，观测时间也不该漂移）：
        # 1) 平台创建时间已知 → 用平台值（老素材的固定创建时间）；
        # 2) 否则仅当本行是部署后首次观测、且现在确实在计划里 → 记首次观测时间；
        # 3) 历史行（first_seen_at < 部署基线）永远不会被盖上「今天」。
        if row.pool_joined_at is None:
            if row.material_created_at is not None:
                row.pool_joined_at = row.material_created_at
                row.pool_joined_source = "report_create_time"
            elif (
                deploy_at is not None
                and row.first_seen_at is not None
                and row.first_seen_at >= deploy_at
                and row.in_plan
            ):
                row.pool_joined_at = now
                row.pool_joined_source = "local_observed"
        row.material_status = str(item.get("status") or "")
        # 平台部分计划不返回审核状态，别用空值抹掉已知的 PASS / REJECT
        row.audit_status = str(item.get("auditStatus") or "") or (row.audit_status or "")
        row.title = str(item.get("title") or "")[:255]
        row.cover_url = str(item.get("coverUrl") or "")[:500]
        row.duration = item.get("duration") or 0
        row.cost_today = float(item.get("costToday") or 0)
        row.last_seen_at = now
        row.seen = True

    # 本轮完整清单里消失的素材（含此前被误判为在投的智选商品素材）不再算已加入投放；
    # 清单缺页时不会走到这里（调用方先按 errors 跳过落库）。
    for row in existing.values():
        if not row.seen:
            row.in_plan = False


def _persist_aweme(
    db: Session,
    advertiser_id: str,
    all_items: dict[str, dict],
    plan_material_ids: set[str],
    plan_aweme_ids: set[str],
    today_new: bool,
    mark_baseline: bool = True,
) -> int:
    """落库主页素材（按 aweme_item_id）。返回「当天新增且未入池」条数。

    日切基线口径：baseline_date == 今天 且 is_day_baseline=True 视为当日基线内；
    today_new=True（5 分钟增量采集）时新出现的记录记 is_day_baseline=False。
    mark_baseline=False 表示本轮是 5 分钟增量、而当天还没有真正跑过全量基线：
    此时不能把亲眼看到的这几页冒充成「当日基线」，否则基线线程会误判已完成，
    当天的全量历史上限就永远补不齐。
    """
    today = _today_cn()
    existing = {
        row.aweme_item_id: row
        for row in db.scalars(
            select(LiveAwemeMaterial).where(LiveAwemeMaterial.advertiser_id == advertiser_id)
        ).all()
    }
    now = utcnow()
    for aweme_item_id, item in all_items.items():
        in_plan = bool(
            (item["materialId"] and item["materialId"] in plan_material_ids)
            or aweme_item_id in plan_aweme_ids
        )
        row = existing.get(aweme_item_id)
        if row is None:
            db.add(
                LiveAwemeMaterial(
                    advertiser_id=advertiser_id,
                    aweme_item_id=aweme_item_id,
                    material_id=item["materialId"],
                    title=item["title"][:255],
                    in_plan=in_plan,
                    is_day_baseline=(not today_new) if mark_baseline else False,
                    baseline_date=today if mark_baseline else None,
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            continue
        row.material_id = item["materialId"] or row.material_id
        row.title = item["title"][:255] or row.title
        row.in_plan = in_plan
        row.last_seen_at = now
        if mark_baseline and row.baseline_date != today:
            # 跨过 00:05 之后第一次见到：要么是基线全量扫到的存量，要么是今天新出现的
            row.is_day_baseline = not today_new
            row.baseline_date = today
    # 不提交，由调用方统一 run_write 提交；先 flush 让本次新增对下面的统计可见
    db.flush()

    return sum(
        1
        for row in db.scalars(
            select(LiveAwemeMaterial).where(
                LiveAwemeMaterial.advertiser_id == advertiser_id,
                LiveAwemeMaterial.baseline_date == today,
                LiveAwemeMaterial.is_day_baseline.is_(False),
                LiveAwemeMaterial.in_plan.is_(False),
            )
        ).all()
    )


def ensure_day_baseline(db: Session, advertiser_ids: list[str] | None = None) -> dict:
    """每天 00:05 后对当天还没建基线的账户做一次主页全量抓取。

    当天任意时刻的全集 − 当日基线 = 当天新发布；不需要依赖发布时间字段
    （实测该接口不返回 create_time/publish_time）。
    """
    now_cn = datetime.now(TZ_CN)
    if (now_cn.hour, now_cn.minute) < (DAY_BASELINE_HOUR, DAY_BASELINE_MINUTE):
        return {"skipped": "未到 00:05", "accounts": 0, "requests": 0}
    today = now_cn.date()
    ids = (
        [str(item) for item in advertiser_ids]
        if advertiser_ids is not None
        else baseline_account_ids(db)
    )

    done, failed = [], []
    _REQUESTS["n"] = 0
    token = mbs._access_token(db)
    if not token:
        return {"skipped": "缺少 access_token", "accounts": 0, "requests": 0}
    for advertiser_id in ids:
        if has_day_baseline(db, advertiser_id, today):
            continue
        try:
            plan, plan_aweme_ids, plan_errors = _plan_materials(advertiser_id, token)
            aweme, aweme_all, aweme_errors = _aweme_videos(advertiser_id, token, known=None)
            errors = plan_errors + aweme_errors
            if errors:
                failed.append(advertiser_id)
                logger.warning("日切基线失败 %s：%s", advertiser_id, errors[:2])
                continue
            def _apply() -> None:
                _persist_aweme(
                    db, advertiser_id, aweme_all, set(plan), plan_aweme_ids, today_new=False
                )

            if not run_write(db, _apply, label=f"日切基线落库 {advertiser_id}"):
                failed.append(advertiser_id)
                logger.error("日切基线落库失败 %s：SQLite 锁冲突重试仍失败", advertiser_id)
                continue
            done.append(advertiser_id)
            logger.info(
                "日切基线完成 %s：主页素材 %s 条", advertiser_id, len(aweme_all)
            )
        except Exception as exc:  # 单账户失败不影响其它账户
            db.rollback()
            failed.append(advertiser_id)
            logger.warning("日切基线异常 %s：%s", advertiser_id, exc)
    return {"accounts": len(done), "failed": failed, "requests": _REQUESTS["n"]}


def today_new_unadded(db: Session, advertiser_id: str) -> list[LiveAwemeMaterial]:
    """当天新增（日切基线差集）且未加入投放的主页素材。"""
    today = _today_cn()
    return list(
        db.scalars(
            select(LiveAwemeMaterial).where(
                LiveAwemeMaterial.advertiser_id == str(advertiser_id),
                LiveAwemeMaterial.baseline_date == today,
                LiveAwemeMaterial.is_day_baseline.is_(False),
                LiveAwemeMaterial.in_plan.is_(False),
            )
        ).all()
    )


def state(db: Session, advertiser_id: str) -> dict:
    """素材池当前状态 + 当天新增分档（纯读库，不发上游请求）。"""
    rows = list(
        db.scalars(
            select(LiveMaterialPoolItem).where(
                LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
                LiveMaterialPoolItem.seen.is_(True),
            )
        ).all()
    )
    meta = _POOL_STATE.get(str(advertiser_id)) or {}
    # 进程重启后内存状态会丢，用库里最近一次 last_seen_at 兜底
    fetched_at = meta.get("fetchedAt") or (max((row.last_seen_at for row in rows), default=None))
    return {
        "available": bool(rows),
        "total": len(rows),
        "inPlan": sum(1 for row in rows if row.in_plan),
        "unadded": sum(1 for row in rows if not row.in_plan),
        "fetchedAt": fetched_at.isoformat(timespec="seconds") if fetched_at else None,
        "errors": meta.get("errors") or [],
        "items": rows,
    }


def flags(db: Session, advertiser_id: str, max_age_seconds: int = 1800) -> dict[str, dict]:
    """material_id → 是否已加入投放 / 是否可调控，给排行与追投候选标注用。

    数据超过 2 个采集周期（30 分钟）未刷新时返回空，宁可显示「未知」也不误标
    「未加入投放」——误标会错误阻断追投。
    """
    rows = db.scalars(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.seen.is_(True),
        )
    ).all()
    if not rows:
        return {}
    fetched_at = max((row.last_seen_at for row in rows), default=None)
    if fetched_at is None or (utcnow() - fetched_at).total_seconds() > max_age_seconds:
        return {}
    result: dict[str, dict] = {}
    for row in rows:
        status = row.material_status if row.in_plan else "UNADDED"
        result[row.material_id] = {
            "inPlan": bool(row.in_plan),
            "adjustable": bool(row.in_plan and row.material_status == "DELIVERY_OK"),
            "materialStatus": status,
            "statusLabel": STATUS_LABELS.get(status, status or "未知"),
            "source": row.source,
            "sourceLabel": SOURCE_LABELS.get(row.source, "来源未知"),
        }
    return result


def new_materials(
    db: Session,
    advertiser_id: str,
    window_start: datetime | None,
    status_flags: dict[str, dict] | None = None,
) -> dict:
    """当天新增素材：入池时间（pool_joined_at）落在北京时间今天的素材，按「已加入投放 / 未加入投放」分档。

    pool_joined_at 是写入一次后固定的值：
    - 老素材（部署基线之前就在池里）：取素材报表 material_create_time_v2 / 素材库 create_time；
    - 部署后首次观测到 in_plan=1 的新素材：取首次观测时间（pool_joined_source=local_observed），
      不依赖素材报表；
    - 两者都拿不到时保持 NULL，计入 unknownJoinCount，绝不用部署前的时间冒充。
    历史行即使被误标 local_observed 也会按部署基线排除。
    first_seen_at / plan_joined_at 保持原有语义，不参与本判定。
    """
    flags_map = status_flags if status_flags is not None else {}
    result = {
        "total": 0,
        "added": 0,
        "unadded": 0,
        "baselineAt": None,
        "available": bool(flags_map),
        # 入池时间未知（历史存量 / 平台未给创建时间）的在投素材，用于界面提示
        "unknownJoinCount": 0,
    }
    if window_start is None or not flags_map:
        return result
    start_utc = window_start - timedelta(hours=8)
    deploy_at = deploy_baseline(db)
    rows = db.scalars(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.pool_joined_source.in_(
                ("report_create_time", "local_observed")
            ),
            LiveMaterialPoolItem.pool_joined_at.is_not(None),
            LiveMaterialPoolItem.pool_joined_at >= start_utc,
        )
    ).all()

    def _usable(row: LiveMaterialPoolItem) -> bool:
        # 已删除的素材不计入「新增」（加入过又被删除，不是可投放素材）
        if row.in_plan and is_deleted_status(row.material_status):
            return False
        # 本地观测口径只认部署基线之后首次观测的行；历史行被误标的一律排除
        if str(row.pool_joined_source or "") == "local_observed":
            return (
                deploy_at is not None
                and row.first_seen_at is not None
                and row.first_seen_at >= deploy_at
            )
        return True

    counted = [row for row in rows if _usable(row)]
    result["total"] = len(counted)
    result["added"] = sum(1 for row in counted if row.in_plan)
    result["unadded"] = sum(1 for row in counted if not row.in_plan)
    joined = [row.pool_joined_at for row in rows if row.pool_joined_at]
    if joined:
        result["baselineAt"] = (min(joined) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
    result["unknownJoinCount"] = len(
        db.scalars(
            select(LiveMaterialPoolItem).where(
                LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
                LiveMaterialPoolItem.in_plan.is_(True),
                LiveMaterialPoolItem.pool_joined_at.is_(None),
                # 已删除素材平台报表里必然没有创建时间，不能进「未知」口径
                not_deleted_filter(),
            )
        ).all()
    )
    return result


def _parse_create_time(text: str) -> datetime | None:
    """平台时间统一解析成北京时间 naive；无法识别的格式返回 None。"""
    raw = str(text or "").strip()
    if not raw or raw in ("-", "None", "null"):
        return None
    # 报表偶尔回时间戳（秒/毫秒），先按数字处理，避免整列解析失败
    if raw.isdigit():
        number = int(raw)
        try:
            moment = datetime.fromtimestamp(
                number / 1000 if number > 10_000_000_000 else number, tz=TZ_CN
            )
            return moment.replace(tzinfo=None)
        except (ValueError, OSError, OverflowError):
            return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def sync_material_create_times(db: Session, advertiser_id: str, rows: list[dict]) -> int:
    """把素材报表里的创建时间（material_create_time_v2）回写素材池（一次性，不覆盖）。

    入参 rows 形如 [{materialId, createTime}]，来源可以是素材排行出数，也可以是采集时
    单独拉的报表（sync_report_create_times）。material_created_at 与 pool_joined_at
    都只在为空时写入，写入后固定：平台创建时间不变，部署后的观测入池时间也不该漂移。
    """
    mapping: dict[str, datetime] = {}
    for item in rows or []:
        material_id = str(item.get("materialId") or "")
        text = str(item.get("createTime") or "").strip()
        if not material_id or not text or text in ("-", "None"):
            continue
        parsed = _parse_create_time(text)
        if parsed is None:
            continue
        # 报表时间是北京时间，本地统一存 UTC
        mapping[material_id] = parsed - timedelta(hours=8)
    if not mapping:
        return 0

    changed = 0

    def _apply() -> None:
        nonlocal changed
        changed = 0
        items = db.scalars(
            select(LiveMaterialPoolItem).where(
                LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
                LiveMaterialPoolItem.material_id.in_(list(mapping.keys())),
            )
        ).all()
        for row in items:
            created = mapping.get(str(row.material_id))
            if created is None:
                continue
            touched = False
            if row.material_created_at is None:
                row.material_created_at = created
                touched = True
            # 入池时间只补一次，写入后固定：已有值（平台值或部署后的观测值）一律不动
            if row.pool_joined_at is None and row.pool_joined_source != "local_observed":
                row.pool_joined_at = created
                row.pool_joined_source = "report_create_time"
                touched = True
            if touched:
                changed += 1

    run_write(db, _apply, label=f"回写素材创建时间 {advertiser_id}")
    return changed


# 素材报表创建时间：当天补最近一轮，历史缺口按冷却时间补一次
_CREATE_BACKFILL_AT: dict[str, float] = {}
CREATE_BACKFILL_INTERVAL_SECONDS = 6 * 3600
CREATE_BACKFILL_DAYS = 90
CREATE_BACKFILL_MAX_PAGES = 30
CREATE_TODAY_MAX_PAGES = 5


def missing_create_time_count(db: Session, advertiser_id: str) -> int:
    """还缺「可展示的固定时间」的素材数。

    入池时间与创建时间都为空才算缺口：部署后新入池的行已经有固定的观测时间，
    不再为它们反复拉报表回写。
    """
    total = db.scalar(
        select(func.count(LiveMaterialPoolItem.id)).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.material_created_at.is_(None),
            LiveMaterialPoolItem.pool_joined_at.is_(None),
        )
    )
    return int(total or 0)


def _report_create_time_rows(
    advertiser_id: str,
    token: str,
    start: datetime,
    end: datetime,
    max_pages: int,
) -> list[dict]:
    """按素材报表口径拉 create_time（material_create_time_v2），返回 [{materialId, createTime}]。"""
    rows: list[dict] = []
    page = 1
    while page <= max_pages:
        body, _error = mbs._get(
            mbs.DATA_PATH,
            {
                "advertiser_id": str(advertiser_id),
                "data_topic": mbs.TOPIC,
                "data_period": settings.report_data_period,
                "dimensions": json.dumps(["material_id", "material_create_time_v2"]),
                "metrics": json.dumps(["stat_cost_for_overall_roi2"]),
                "filters": json.dumps([{"field": "roi2_material_type_v3", "operator": 7, "values": ["3"]}]),
                "start_time": start.strftime("%Y-%m-%d %H:%M:%S"),
                "end_time": end.strftime("%Y-%m-%d %H:%M:%S"),
                "order_by": json.dumps([{"type": 2, "field": "stat_cost_for_overall_roi2"}]),
                "page": page,
                "page_size": 200,
            },
            token,
        )
        _REQUESTS["n"] += 1
        if not body:
            break
        data = body.get("data") or {}
        for item in data.get("rows") or []:
            dims = item.get("dimensions") or {}
            material_id = str(mbs._gv(dims.get("material_id")) or "").strip()
            create_time = str(mbs._gv(dims.get("material_create_time_v2")) or "").strip()
            if not material_id or material_id in ("-", "None"):
                continue
            if not create_time or create_time in ("-", "None"):
                continue
            rows.append({"materialId": material_id, "createTime": create_time})
        total_page = int((data.get("page_info") or {}).get("total_page") or 1)
        if page >= total_page:
            break
        page += 1
    return rows


def sync_report_create_times(db: Session, advertiser_id: str, token: str) -> dict:
    """素材池采集时回填创建时间/入池时间，不依赖用户打开素材排行。

    - 每轮只查「今天」的报表（1-2 页），补齐当天新增素材的创建时间；
    - 仍有缺口时按 6 小时冷却补一次 90 天历史（覆盖更早素材）；
    - 报表只覆盖有消耗的素材，纯新且未消耗的素材要等出消耗后才补上，属平台数据限制。
    """
    result = {"missing": 0, "todayFilled": 0, "historyFilled": 0}
    result["missing"] = missing_create_time_count(db, advertiser_id)
    if result["missing"] <= 0:
        return result
    now_cn = datetime.now(TZ_CN).replace(tzinfo=None)
    day_start = now_cn.replace(hour=0, minute=0, second=0, microsecond=0)
    today_rows = _report_create_time_rows(
        advertiser_id, token, day_start, now_cn, CREATE_TODAY_MAX_PAGES
    )
    result["todayFilled"] = sync_material_create_times(db, advertiser_id, today_rows)
    result["missing"] = missing_create_time_count(db, advertiser_id)
    if result["missing"] <= 0:
        return result
    if time.time() - _CREATE_BACKFILL_AT.get(str(advertiser_id), 0.0) < CREATE_BACKFILL_INTERVAL_SECONDS:
        return result
    history_rows = _report_create_time_rows(
        advertiser_id,
        token,
        day_start - timedelta(days=CREATE_BACKFILL_DAYS),
        now_cn,
        CREATE_BACKFILL_MAX_PAGES,
    )
    result["historyFilled"] = sync_material_create_times(db, advertiser_id, history_rows)
    result["missing"] = missing_create_time_count(db, advertiser_id)
    _CREATE_BACKFILL_AT[str(advertiser_id)] = time.time()
    return result


def backfill_join_times(db: Session, advertiser_id: str, days: int = REPORT_BACKFILL_DAYS) -> dict:
    """用报表素材创建时间回填：material_created_at（所有素材）+ pool_joined_at（入池时间参考）+
    plan_joined_at（仅 NULL 的在投素材）。三个字段各自独立，只补不覆盖。"""
    rows = db.scalars(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.in_plan.is_(True),
            LiveMaterialPoolItem.plan_joined_at.is_(None),
        )
    ).all()
    created_rows = db.scalars(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.material_created_at.is_(None),
        )
    ).all()
    result = {
        "advertiserId": str(advertiser_id),
        "unknown": len(rows),
        "filled": 0,
        "remaining": len(rows),
        "createdUnknown": len(created_rows),
        "createdFilled": 0,
        "createdRemaining": len(created_rows),
        "errors": [],
    }
    if not rows and not created_rows:
        return result
    token = mbs._access_token(db)
    ads, ad_error = mbs._ad_ids(str(advertiser_id), token)
    if ad_error:
        result["errors"].append(f"计划列表读取失败：{ad_error}")
        return result
    end = datetime.now()
    start = end - timedelta(days=days)
    mapping: dict[str, str] = {}
    for _ad_id in ads:
        page = 1
        while page <= MAX_BACKFILL_PAGES:
            body, error = mbs._get(
                mbs.DATA_PATH,
                {
                    "advertiser_id": str(advertiser_id),
                    "data_topic": mbs.TOPIC,
                "data_period": settings.report_data_period,
                    "dimensions": json.dumps(["material_id", "material_create_time_v2"]),
                    "metrics": json.dumps(["stat_cost_for_overall_roi2"]),
                    "filters": json.dumps(
                        [{"field": "roi2_material_type_v3", "operator": 7, "values": ["3"]}]
                    ),
                    "order_by": json.dumps(
                        [{"type": 2, "field": "stat_cost_for_overall_roi2"}]
                    ),
                    "start_time": start.strftime("%Y-%m-%d %H:%M:%S"),
                    "end_time": end.strftime("%Y-%m-%d %H:%M:%S"),
                    "page": page,
                    "page_size": 200,
                },
                token,
            )
            if body is None:
                result["errors"].append(f"报表读取失败：{error}")
                break
            data = body.get("data") or {}
            for item in data.get("rows") or []:
                dims = item.get("dimensions") or {}
                material_id = str(mbs._gv(dims.get("material_id")) or "")
                create_time = str(mbs._gv(dims.get("material_create_time_v2")) or "")
                if (
                    material_id
                    and material_id not in ("-", "None")
                    and create_time
                    and create_time not in ("-", "None")
                ):
                    mapping.setdefault(material_id, create_time)
            total_page = int((data.get("page_info") or {}).get("total_page") or 1)
            if page >= total_page:
                break
            page += 1
    for row in rows:
        create_time = mapping.get(str(row.material_id))
        if not create_time:
            continue
        parsed = _parse_create_time(create_time)
        if parsed is None:
            continue
        # 报表时间是北京时间，本地统一存 UTC
        row.plan_joined_at = parsed - timedelta(hours=8)
        result["filled"] += 1
    result["remaining"] = len(rows) - result["filled"]
    for row in created_rows:
        create_time = mapping.get(str(row.material_id))
        if not create_time:
            continue
        parsed = _parse_create_time(create_time)
        if parsed is None:
            continue
        row.material_created_at = parsed - timedelta(hours=8)
        if row.pool_joined_source != "report_create_time":
            # 入池时间优先取平台创建时间作参考，来源留痕，便于和本地观测口径区分
            row.pool_joined_at = row.material_created_at
            row.pool_joined_source = "report_create_time"
        result["createdFilled"] += 1
    result["createdRemaining"] = len(created_rows) - result["createdFilled"]
    return result


def decorate(db: Session, advertiser_id: str, rows: list[dict]) -> list[dict]:
    """给素材行补「是否已加入投放 / 是否可调控」标记（未采集过时只标 unknown）。"""
    flags_map = flags(db, advertiser_id)
    for row in rows:
        material_id = str(row.get("materialId") or "")
        info = flags_map.get(material_id)
        if info:
            row.update(
                {
                    "inPlan": info["inPlan"],
                    "adjustable": info["adjustable"],
                    "materialStatusLabel": info["statusLabel"],
                    "materialSourceLabel": info["sourceLabel"],
                }
            )
        else:
            row.setdefault("inPlan", None)
            row.setdefault("adjustable", None)
            row.setdefault("materialStatusLabel", "")
            row.setdefault("materialSourceLabel", "")
    return rows


def boost_candidates(
    db: Session,
    advertiser_id: str,
    keyword: str = "",
    start_date: str = "",
    end_date: str = "",
    tag_id: str = "",
    sort: str = "settle_desc",
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """追投候选（对应千川「快速激活素材 - 添加视频」选择器）。

    口径与平台一致，全部用接口真实字段判定：
    1) 自提：material_select_type=CUSTOM（素材池采集时已只保留 CUSTOM，智选素材不入池）；
    2) 全域在投：in_plan=True 且 material_status=DELIVERY_OK（审核通过、投放中）；
    3) 直播业务域：material_id 必须属于**直播计划**的可调控素材（material_board_service
       按 marketing_goal=LIVE_PROM_GOODS 的计划清单逐计划拉取 CUSTOM 素材），
       商品计划素材即便同一 ID 也不会进入。
    日期范围按 plan_joined_at（本地观测的加入计划时间）折算北京时间过滤；
    加入时间未知的历史存量不计入，也不会回退到 first_seen_at。
    """
    from app.services import material_tag_service  # 局部导入避免服务间循环依赖

    allowed, domain_error = mbs.live_plan_material_ids(db, advertiser_id)
    result = {
        "items": [],
        "total": 0,
        "page": max(int(page or 1), 1),
        "pageSize": min(max(int(page_size or 10), 1), 50),
        "domainError": domain_error,
        "metricError": "",
        "unknownJoinTotal": 0,
    }
    if domain_error or not allowed:
        return result

    rows = db.scalars(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.seen.is_(True),
            LiveMaterialPoolItem.in_plan.is_(True),
            LiveMaterialPoolItem.material_status == "DELIVERY_OK",
        )
    ).all()
    rows = [row for row in rows if str(row.material_id) in allowed]
    # DELIVERY_OK 不等于审核通过：平台放审未过的素材仍会给 DELIVERY_OK，必须单独按 audit_status 排除
    rows = [row for row in rows if str(row.audit_status or "").upper() != "REJECT"]
    result["unknownJoinTotal"] = sum(1 for row in rows if row.plan_joined_at is None)

    start = _parse_date(start_date)
    end = _parse_date(end_date)
    if start or end:
        kept = []
        for row in rows:
            # 加入计划时间未知（历史存量）不参与日期筛选，绝不拿 first_seen_at 顶替
            if row.plan_joined_at is None:
                continue
            day = (row.plan_joined_at + timedelta(hours=8)).date()
            if start and day < start:
                continue
            if end and day > end:
                continue
            kept.append(row)
        rows = kept

    keyword = (keyword or "").strip().lower()
    if keyword:
        rows = [
            row
            for row in rows
            if keyword in (row.title or "").lower() or keyword in str(row.material_id)
        ]

    tags_map = material_tag_service.tags_by_material(db, advertiser_id, [row.material_id for row in rows])
    if str(tag_id or "").isdigit():
        tid = int(tag_id)
        rows = [row for row in rows if any(tag["id"] == tid for tag in tags_map.get(str(row.material_id), []))]

    settle_map, metric_error = _hour_settle_map(db, advertiser_id)
    items = []
    for row in rows:
        material_id = str(row.material_id)
        tags = tags_map.get(material_id, [])
        items.append(
            {
                "materialId": material_id,
                "title": row.title or "",
                "coverUrl": row.cover_url or "",
                "source": row.source,
                "sourceLabel": SOURCE_LABELS.get(row.source, "来源未知"),
                # 平台选择器这两枚标识：全域在投 + 自提
                "badges": ["全域流量", "自提"],
                "videoType": "自选投放视频",
                "auditStatus": "审核未通过" if str(row.audit_status or "").upper() == "REJECT" else "审核通过",
                "auditPass": str(row.audit_status or "").upper() != "REJECT",
                "tags": tags,
                "tagNames": ",".join(tag["name"] for tag in tags),
                "settle1h": settle_map.get(material_id),
            }
        )

    if sort == "settle_asc":
        items.sort(key=lambda item: (item["settle1h"] is None, item["settle1h"] or 0))
    else:
        items.sort(key=lambda item: (item["settle1h"] is None, -(item["settle1h"] or 0)))

    total = len(items)
    page = result["page"]
    page_size = result["pageSize"]
    result["items"] = items[(page - 1) * page_size : page * page_size]
    result["total"] = total
    result["metricError"] = metric_error
    return result


def live_library_page(
    db: Session,
    advertiser_id: str,
    keyword: str = "",
    tag_id: str = "",
    sort: str = "",
    order: str = "desc",
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """直播计划全量可追投素材库（对应千川「添加视频」的完整列表，不是本场报表）。

    口径：直播计划内 material_select_type=CUSTOM、material_status=DELIVERY_OK，
    再单独排除 audit_status=REJECT（平台 1866 条自提在投里有 5 条审核未通过，
    DELIVERY_OK 不足以代表审核通过）。审核状态为空视为平台未给出结论，保留。
    """
    from app.services import material_tag_service  # 局部导入避免服务间循环依赖

    allowed, domain_error = mbs.live_plan_material_ids(db, advertiser_id)
    result = {
        "items": [],
        "total": 0,
        "page": max(int(page or 1), 1),
        "pageSize": min(max(int(page_size or 10), 1), 50),
        "domainError": domain_error,
        "auditExcluded": 0,
    }
    if domain_error or not allowed:
        return result

    rows = db.scalars(
        select(LiveMaterialPoolItem).where(
            LiveMaterialPoolItem.advertiser_id == str(advertiser_id),
            LiveMaterialPoolItem.seen.is_(True),
            LiveMaterialPoolItem.in_plan.is_(True),
            LiveMaterialPoolItem.material_status == "DELIVERY_OK",
        )
    ).all()
    rows = [row for row in rows if str(row.material_id) in allowed]

    rejected = [row for row in rows if str(row.audit_status or "").upper() == "REJECT"]
    rows = [row for row in rows if str(row.audit_status or "").upper() != "REJECT"]
    result["auditExcluded"] = len(rejected)

    keyword = (keyword or "").strip()
    if keyword:
        # 精确命中素材 ID 时只返回这一条；否则按 ID / 标题模糊匹配
        exact = [row for row in rows if str(row.material_id) == keyword]
        if exact:
            rows = exact
        else:
            needle = keyword.lower()
            rows = [
                row
                for row in rows
                if needle in str(row.material_id) or needle in (row.title or "").lower()
            ]

    tags_map = material_tag_service.tags_by_material(
        db, advertiser_id, [row.material_id for row in rows]
    )
    tag_ids = {int(part) for part in str(tag_id or "").split(",") if part.strip().isdigit()}
    if tag_ids:
        rows = [
            row
            for row in rows
            if any(tag["id"] in tag_ids for tag in tags_map.get(str(row.material_id), []))
        ]

    if str(sort or "").strip().lower() in ("create_time", "createtime", "created_at"):
        # 创建时间排序必须在全量结果上做，不能只排当前页；空值固定排最后
        def _created(row: LiveMaterialPoolItem):
            return row.pool_joined_at or row.material_created_at

        descending = str(order or "desc").strip().lower() != "asc"
        known = [row for row in rows if _created(row) is not None]
        unknown = [row for row in rows if _created(row) is None]
        known.sort(
            key=lambda row: (_created(row), str(row.material_id)), reverse=descending
        )
        rows = known + unknown
    else:
        rows.sort(key=lambda row: (-(row.cost_today or 0), str(row.material_id)))

    total = len(rows)
    page = result["page"]
    page_size = result["pageSize"]
    items = []
    for row in rows[(page - 1) * page_size : page * page_size]:
        material_id = str(row.material_id)
        tags = tags_map.get(material_id, [])
        audit = str(row.audit_status or "").upper()
        # 创建时间显示固定值：老素材=报表创建时间，部署后新入池=首次入池观测时间，
        # 都冻结在 pool_joined_at；未知时回退平台创建时间，仍未知则为空串
        created_at = row.pool_joined_at or row.material_created_at
        items.append(
            {
                "materialId": material_id,
                "title": row.title or "",
                "coverUrl": row.cover_url or "",
                "createTime": (created_at + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
                if created_at
                else "",
                "source": row.source,
                "sourceLabel": SOURCE_LABELS.get(row.source, "来源未知"),
                "badges": ["全域流量", "自提"],
                "videoType": "自选投放视频",
                "auditStatus": "审核未通过" if audit == "REJECT" else "审核通过",
                "auditPass": audit != "REJECT",
                "tags": tags,
                "tagNames": ",".join(tag["name"] for tag in tags),
                "costToday": round(float(row.cost_today or 0), 2),
            }
        )
    result["items"] = items
    result["total"] = total
    return result


def _parse_date(text: str):
    try:
        return datetime.strptime((text or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _hour_settle_map(db: Session, advertiser_id: str) -> tuple[dict[str, float], str]:
    """当前小时桶的净成交额（平台选择器里的「1小时净成交额」）。取不到不影响列表。"""
    try:
        payload = mbs.get_material_rank(
            db,
            advertiser_id,
            sort="cost",
            limit=200,
            scope="current",
            source_keys={"live_video"},
        )
    except Exception as exc:  # noqa: BLE001 - 指标失败只降级为「-」
        return {}, f"小时指标取数失败：{exc}"
    mapping = {}
    for row in payload.get("rows") or []:
        material_id = str(row.get("materialId") or "")
        if material_id:
            mapping[material_id] = row.get("settleAmount")
    return mapping, payload.get("error") or ""


__all__ = [
    "capture",
    "ensure_day_baseline",
    "active_account_ids",
    "baseline_account_ids",
    "has_day_baseline",
    "baseline_progress",
    "today_new_unadded",
    "state",
    "flags",
    "new_materials",
    "boost_candidates",
    "live_library_page",
    "sync_material_create_times",
    "decorate",
    "POOL_TTL_SECONDS",
    "SOURCE_LABELS",
    "STATUS_LABELS",
]
