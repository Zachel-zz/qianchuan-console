"""自动把抖音主页视频加入乘方直播计划（每 5 分钟一轮）。

业务口径（用户 2026-11-15 确认，替换掉「计划素材总数差值」方案）：
1. 每轮只抓抖音主页视频第 1 页（接口固定返回 30 条），取前 20 条，
   顺序即接口返回顺序（发布时间倒序）；
2. 用 `material_select_type=CUSTOM` 拉该计划素材——实测只有这个口径会把 AUTO
   一起带出来（`ALL` 会隐藏 AUTO）；
3. 已入池 = `material_select_type=CUSTOM` **且** `material_status=DELIVERY_OK`，
   按 `aweme_item_id` 精确匹配（`material_id` 可能为空或后生成，不能当主键）；
4. 其余（AUTO、CUSTOM 但 DELETED/DELIVERY_NOT、计划里没有）都算未入池，调
   `uni_promotion/ad/material/add` 加进去；
5. 每次尝试落库 `live_material_add_records`；当日新增 = 当天 add 成功的条数；
6. 按需翻页（2026-11-15 用户确认）：主页前 20 条里出现「本地从未记录过」的
   `aweme_item_id` 才做 33 页全量翻页；否则只读计划第 1 页做轻量核对，
   稳态每轮 3 次请求（1 授权 + 1 主页 + 1 计划第 1 页）。`pagination` 字段
   标明本轮是 `full` 还是 `skipped`。实测该接口不支持按 ID 批量过滤
   （`aweme_item_ids/material_ids/video_ids` 均被静默忽略），无法再压缩。

接口实测（2026-11-15，账户 1721805372122123 / 计划 1765504695170052）：
- add 的 body 只需要 `aweme_item_id` + `video_id` + `image_mode`，`video_cover_id`
  可选；`material_id` 为空照样能加成功，平台会回填 material_id；
- 标题为空的主页视频平台直接拒绝：40000「主页视频标题长度必须为 1-500」。
  这不是 material_id 的问题，所以标题为空的直接记原因、不发请求，避免每轮空打。

安全性（不做的事）：
- 计划素材任一页读取失败，本轮**整条不 add**：缺页会把在投素材误判成未入池，
  导致重复 add / 把同事删掉的素材又加回去；
- 以前 add 成功过、现在又不在 CUSTOM+DELIVERY_OK 的，不自动重加（可能被同事
  删除或下架，自动复活属于越权操作），只计数等人工确认；
- 只处理主页前 20 条，20 条之外不碰。
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import settings
from app.db.session import run_write
from app.models.advertising import Advertiser
from app.models.live import LiveMaterialAddRecord
from app.services import material_board_service as mbs
from app.services import material_pool_service as pool_service

logger = logging.getLogger(__name__)
TZ_CN = timezone(timedelta(hours=8))

# 目标计划不再写死：按当前在播账户（delivery_status=DELIVERY_OK）动态取直播主计划
HOME_PAGE_SIZE = 30  # 接口固定 30 条/页
HOME_TOP_N = 20  # 5 分钟内不可能新发 20 条，前 20 条足够覆盖增量
PLAN_PAGE_SIZE = 100
ADD_MAX_ATTEMPTS = 2  # 单轮单条最多 2 次（首次 + 1 次重试）
ADD_MAX_TOTAL_ATTEMPTS = 5  # 跨轮累计上限，超过不再试，免得每轮空打
ADD_PATH = "/open_api/v1.0/qianchuan/uni_promotion/ad/material/add/"
IMAGE_MODE = "VIDEO_VERTICAL"
PLAN_FILTER_TYPE = "VIDEO"
STATUS_OK = "DELIVERY_OK"
SELECT_CUSTOM = "CUSTOM"

_REQUESTS = {"n": 0}
_STATE: dict = {"lastAt": None, "lastResult": None}


def _today_cn() -> date:
    return datetime.now(TZ_CN).date()


def _get(path: str, params: dict, token: str):
    _REQUESTS["n"] += 1
    return mbs._get(path, params, token)


def _post(path: str, payload: dict, token: str) -> tuple[bool, int | None, str, int]:
    """POST 写接口，返回 (是否成功, code, 原始 message, 本轮尝试次数)。

    与读取接口同一套退避：40100 限频与 5xx/网络异常各重试一次（单轮上限 2 次）；
    业务错误（参数/素材不可用等）不重试，原样回传，便于定位是缺字段还是素材问题。
    """
    url = f"{settings.qc_api_base}{path}"
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last: tuple[bool, int | None, str, int] = (False, None, "", 0)
    for attempt in range(1, ADD_MAX_ATTEMPTS + 1):
        _REQUESTS["n"] += 1
        try:
            request = urllib.request.Request(
                url,
                data=body_bytes,
                headers={"Access-Token": token, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                body = json.loads(response.read().decode("utf-8"))
            code = int(body.get("code", -1))
            message = str(body.get("message") or "").strip()
            if code == 0:
                return True, 0, message or "OK", attempt
            if code == 40100 and attempt < ADD_MAX_ATTEMPTS:
                time.sleep(2 * attempt)
                last = (False, code, message or "40100 系统请求频率超限", attempt)
                continue
            return False, code, message or f"code={code}", attempt
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "ignore")
            code: int | None = None
            message = f"HTTP {exc.code}"
            try:
                body = json.loads(raw)
                code = int(body.get("code", -1))
                message = f"HTTP {exc.code} code={code} {str(body.get('message') or '').strip()}".strip()
            except ValueError:
                message = f"HTTP {exc.code} {raw[:200]}".strip()
            last = (False, code, message, attempt)
            if exc.code >= 500 and attempt < ADD_MAX_ATTEMPTS:
                time.sleep(2 * attempt)
                continue
            return last
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last = (False, None, f"网络异常: {exc}", attempt)
            if attempt < ADD_MAX_ATTEMPTS:
                time.sleep(1 + attempt)
                continue
            return last
    return last


def _home_top(advertiser_id: str, token: str) -> tuple[list[dict], str]:
    """抖音主页视频第 1 页，取前 20 条（接口顺序=发布时间倒序）。"""
    body, error = _get(pool_service.AWEME_AUTH_PATH, {"advertiser_id": advertiser_id}, token)
    if error:
        return [], f"抖音号读取失败：{error}"
    aweme_ids = [
        str(item.get("aweme_id"))
        for item in (((body or {}).get("data") or {}).get("aweme_id_list") or [])
        if item.get("aweme_id")
    ]
    if not aweme_ids:
        return [], "账户下没有授权抖音号"
    body, error = _get(
        pool_service.AWEME_VIDEO_PATH,
        {"advertiser_id": advertiser_id, "aweme_id": aweme_ids[0], "page_size": HOME_PAGE_SIZE},
        token,
    )
    if error:
        return [], f"主页视频第 1 页读取失败：{error}"
    videos = ((body or {}).get("data") or {}).get("video_list") or []
    items: list[dict] = []
    for index, video in enumerate(videos[:HOME_TOP_N]):
        items.append(
            {
                "rank": index + 1,
                "awemeItemId": str(video.get("aweme_item_id") or ""),
                "materialId": str(video.get("material_id") or ""),
                "videoId": str(video.get("video_id") or ""),
                "coverId": str(((video.get("cover_image") or {}).get("id")) or ""),
                "title": str(video.get("title") or ""),
            }
        )
    return items, ""


def _plan_material_page(
    advertiser_id: str, plan_id: str, filtering: str, page: int, token: str
):
    """读一页计划素材；翻页偶发 40000（实测）会让清单不完整，按 2s/5s 退避重试。"""
    params = {
        "advertiser_id": advertiser_id,
        "ad_id": plan_id,
        "marketing_goal": "LIVE_PROM_GOODS",
        "filtering": filtering,
        "page": page,
        "page_size": PLAN_PAGE_SIZE,
    }
    body, error = _get(mbs.MATERIAL_PATH, params, token)
    for wait in (2, 5):
        if not error:
            break
        time.sleep(wait)
        body, error = _get(mbs.MATERIAL_PATH, params, token)
    return body, error


def _parse_pool_infos(infos: list[dict]) -> tuple[set[str], dict[str, str], set[str]]:
    """解析一页计划素材：返回 (已入池 id, material_id 映射, 本页出现过的 id)。"""
    ok_ids: set[str] = set()
    material_map: dict[str, str] = {}
    seen_ids: set[str] = set()
    for info in infos:
        video = (info.get("material_info") or {}).get("video_material") or {}
        aweme_item_id = str(video.get("aweme_item_id") or "")
        if not aweme_item_id:
            continue
        seen_ids.add(aweme_item_id)
        select_type = str(info.get("material_select_type") or "")
        status = str(info.get("material_status") or "")
        if select_type == SELECT_CUSTOM and status == STATUS_OK:
            ok_ids.add(aweme_item_id)
            material_id = str(video.get("material_id") or "")
            if material_id:
                material_map[aweme_item_id] = material_id
    return ok_ids, material_map, seen_ids


def _pool_sets_from_records(
    records: list[dict],
) -> tuple[set[str], dict[str, str], set[str]]:
    """从共享缓存记录得到 (已入池 id, material_id 映射, 出现过的 id)。"""
    ok_ids: set[str] = set()
    material_map: dict[str, str] = {}
    seen_ids: set[str] = set()
    for record in records:
        aweme_item_id = str(record.get("awemeItemId") or "")
        if not aweme_item_id:
            continue
        seen_ids.add(aweme_item_id)
        if str(record.get("status") or "") == STATUS_OK:
            ok_ids.add(aweme_item_id)
            material_id = str(record.get("materialId") or "")
            if material_id:
                material_map[aweme_item_id] = material_id
    return ok_ids, material_map, seen_ids


def _plan_pool_page(
    advertiser_id: str, plan_id: str, token: str, page: int
) -> tuple[set[str], dict[str, str], set[str], str]:
    """读一页并解析；返回 (已入池 id, material_id 映射, 本页出现过的 id, 错误)。"""
    filtering = json.dumps(
        {"material_type": PLAN_FILTER_TYPE, "material_select_type": SELECT_CUSTOM},
        ensure_ascii=False,
    )
    body, error = _plan_material_page(advertiser_id, plan_id, filtering, page, token)
    if error:
        return set(), {}, set(), error
    infos = ((body or {}).get("data") or {}).get("ad_material_infos") or []
    ok_ids, material_map, seen_ids = _parse_pool_infos(infos)
    return ok_ids, material_map, seen_ids, ""


def _in_pool_aweme_ids(
    advertiser_id: str, plan_id: str, token: str
) -> tuple[set[str], dict[str, str], str, int]:
    """计划素材里「CUSTOM 且 DELIVERY_OK」的 aweme_item_id 集合 + material_id 映射。

    必须用 material_select_type=CUSTOM 过滤：ALL 口径会把 AUTO 藏起来，导致
    已经在计划里的 AUTO 素材被误判成未入池、反复重复 add。
    material_id 映射用于回填：新发视频主页 material_id 为空，add 成功后平台才生成，
    不回填的话这条素材永远进不了追投候选。
    逐计划清单走 material_board_service 的共享缓存，素材池刚拉过的同一计划直接命中。
    """
    # 加素材要尽量贴近当前计划状态：只复用 90 秒内的共享缓存；
    # 正常调度里素材池刚跑完（<90s）可命中，延迟过久则回源，避免用过旧清单误判。
    result = mbs.plan_materials(
        advertiser_id, str(plan_id), "LIVE_PROM_GOODS", token, ttl=90
    )
    _REQUESTS["n"] += int(result.get("requests") or 0)
    pages = int(result.get("pages") or 0)
    if not result.get("complete"):
        return (
            set(),
            {},
            str(result.get("error") or f"计划 {plan_id} 素材清单不完整"),
            pages,
        )
    ok_ids: set[str] = set()
    material_map: dict[str, str] = {}
    for record in result.get("records") or []:
        aweme_item_id = str(record.get("awemeItemId") or "")
        if not aweme_item_id:
            continue
        if str(record.get("status") or "") == STATUS_OK:
            ok_ids.add(aweme_item_id)
            material_id = str(record.get("materialId") or "")
            if material_id:
                material_map[aweme_item_id] = material_id
    return ok_ids, material_map, "", pages


def _backfill_material_ids(
    db: Session, advertiser_id: str, plan_id: str, material_map: dict[str, str]
) -> int:
    """把计划清单里的 material_id 回填到 material_id 仍为空的 add 记录。"""
    if not material_map:
        return 0
    filled = 0

    def _apply() -> None:
        nonlocal filled
        filled = 0
        rows = db.scalars(
            select(LiveMaterialAddRecord).where(
                LiveMaterialAddRecord.advertiser_id == advertiser_id,
                LiveMaterialAddRecord.plan_id == plan_id,
                LiveMaterialAddRecord.ok.is_(True),
                LiveMaterialAddRecord.material_id == "",
            )
        ).all()
        for row in rows:
            material_id = material_map.get(row.aweme_item_id)
            if material_id:
                row.material_id = material_id
                filled += 1

    run_write(db, _apply, label=f"回填素材 ID {advertiser_id}")
    return filled


def _save_baselines(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    items: list[dict],
    ok_ids: set[str],
    material_map: dict[str, str],
    now: datetime,
) -> int:
    """给「本地没记录、但已在池」的主页素材补一行基线记录，避免每轮都被当成新素材。

    ok=True 且 stat_date=None：不算当日新增、不进追投候选；同时 _try_add 见到
    ok=True 会跳过，遵守「以前在池、后来被删的不自动重加」。
    """
    known = _known_aweme_ids(
        db, advertiser_id, plan_id, [item["awemeItemId"] for item in items if item["awemeItemId"]]
    )
    saved = 0
    pending: list[dict] = []
    for item in items:
        aweme_item_id = item["awemeItemId"]
        if not aweme_item_id or aweme_item_id in known or aweme_item_id not in ok_ids:
            continue
        pending.append(
            {
                "advertiser_id": advertiser_id,
                "plan_id": plan_id,
                "aweme_item_id": aweme_item_id,
                "material_id": material_map.get(aweme_item_id) or item["materialId"] or "",
                "video_id": item["videoId"] or "",
                "title": (item["title"] or "")[:255],
                "image_mode": IMAGE_MODE,
                "first_attempt_at": now,
                "last_attempt_at": now,
                "attempts": 0,
                "code": None,
                "ok": True,
                "message": "基线：抓取时已在 CUSTOM+DELIVERY_OK，未发起 add",
            }
        )
        known.add(aweme_item_id)
        saved += 1
    if pending:

        def _apply() -> None:
            for payload in pending:
                db.add(LiveMaterialAddRecord(**payload))

        try:
            if not run_write(db, _apply, label=f"加素材基线记录 {advertiser_id}"):
                return 0
        except IntegrityError:
            # 调度进程与手工跑可能同时补基线，唯一键冲突时以先写入的为准
            db.rollback()
            logger.warning("基线记录并发写入冲突，本轮跳过")
            return 0
    return saved


def resolve_targets(db: Session) -> list[dict]:
    """当前在播账户的直播主计划：delivery_status=DELIVERY_OK 的账户取 delivery_plan_id。

    不写死账户/计划；账户下播变 LIVE_ROOM_OFF 后下一轮自然不再处理。
    """
    rows = db.scalars(
        select(Advertiser)
        .where(
            Advertiser.status == "active",
            Advertiser.delivery_status == "DELIVERY_OK",
            Advertiser.delivery_plan_id != "",
        )
        .order_by(Advertiser.advertiser_id.asc())
    ).all()
    return [
        {
            "advertiserId": row.advertiser_id,
            "planId": row.delivery_plan_id,
            "label": row.delivery_plan_name or row.name or row.advertiser_id,
        }
        for row in rows
    ]


def _known_aweme_ids(
    db: Session, advertiser_id: str, plan_id: str, ids: list[str]
) -> set[str]:
    """本地 add 记录里出现过的 aweme_item_id（无论成功失败都算「记录过」）。"""
    if not ids:
        return set()
    rows = db.scalars(
        select(LiveMaterialAddRecord.aweme_item_id).where(
            LiveMaterialAddRecord.advertiser_id == advertiser_id,
            LiveMaterialAddRecord.plan_id == plan_id,
            LiveMaterialAddRecord.aweme_item_id.in_(ids),
        )
    ).all()
    return {str(value) for value in rows}


def _record_row(db: Session, advertiser_id: str, plan_id: str, aweme_item_id: str):
    return db.scalar(
        select(LiveMaterialAddRecord).where(
            LiveMaterialAddRecord.advertiser_id == advertiser_id,
            LiveMaterialAddRecord.plan_id == plan_id,
            LiveMaterialAddRecord.aweme_item_id == aweme_item_id,
        )
    )


def _save_attempt(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    item: dict,
    ok: bool,
    code: int | None,
    message: str,
    attempts: int,
    now: datetime,
) -> None:
    """同一素材只保留一行：失败累加 attempts，成功写 added_at / stat_date。"""

    def _apply() -> None:
        row = _record_row(db, advertiser_id, plan_id, item["awemeItemId"])
        if row is None:
            row = LiveMaterialAddRecord(
                advertiser_id=advertiser_id,
                plan_id=plan_id,
                aweme_item_id=item["awemeItemId"],
                first_attempt_at=now,
                last_attempt_at=now,
                attempts=0,
            )
            db.add(row)
        row.material_id = item["materialId"] or row.material_id or ""
        row.video_id = item["videoId"] or row.video_id or ""
        row.title = (item["title"] or row.title or "")[:255]
        row.image_mode = IMAGE_MODE
        row.attempts = (row.attempts or 0) + max(attempts, 0)
        row.last_attempt_at = now
        row.code = code
        row.message = (message or "")[:500]
        if ok:
            row.ok = True
            row.added_at = now
            row.stat_date = _today_cn()

    run_write(db, _apply, label=f"加素材流水 {advertiser_id}")


def _try_add(
    db: Session,
    advertiser_id: str,
    plan_id: str,
    item: dict,
    token: str,
    now: datetime,
) -> tuple[str, str]:
    """单条素材的 add，返回 (结果, 原因)。结果 ∈ added / failed / skipped。"""
    aweme_item_id = item["awemeItemId"]
    if not item["videoId"]:
        _save_attempt(db, advertiser_id, plan_id, item, False, None, "主页接口未返回 video_id", 0, now)
        return "failed", "缺少 video_id"
    if not item["title"].strip():
        # 实测平台硬限制：标题 1-500 字符，空标题必然 40000，别浪费请求
        _save_attempt(
            db,
            advertiser_id,
            plan_id,
            item,
            False,
            40000,
            "主页视频标题为空，平台要求 1-500 字符，未发起 add",
            0,
            now,
        )
        return "skipped", "标题为空"
    row = _record_row(db, advertiser_id, plan_id, aweme_item_id)
    if row is not None:
        if row.ok:
            # 加过又掉出 CUSTOM+DELIVERY_OK：可能被删除/下架，不自动复活
            return "skipped", "此前已加成功，当前不在 CUSTOM+DELIVERY_OK，等人工确认"
        if (row.attempts or 0) >= ADD_MAX_TOTAL_ATTEMPTS:
            return "skipped", f"累计尝试已达上限 {ADD_MAX_TOTAL_ATTEMPTS} 次"
    video_material = {
        "image_mode": IMAGE_MODE,
        "aweme_item_id": int(aweme_item_id),
        "video_id": item["videoId"],
    }
    if item["coverId"]:
        video_material["video_cover_id"] = item["coverId"]
    payload = {
        "advertiser_id": int(advertiser_id),
        "ad_id": int(plan_id),
        "programmatic_creative_media_list": {"video_material": [video_material]},
    }
    ok, code, message, attempts = _post(ADD_PATH, payload, token)
    _save_attempt(db, advertiser_id, plan_id, item, ok, code, message, attempts, now)
    if ok:
        return "added", message
    return "failed", message


def _cycle_target(db: Session, target: dict, token: str, now: datetime) -> dict:
    advertiser_id = str(target["advertiserId"])
    plan_id = str(target["planId"])
    result = {
        "advertiserId": advertiser_id,
        "planId": plan_id,
        "label": target.get("label") or "",
        "home": 0,
        "inPool": 0,
        "pending": 0,
        "planPages": 0,
        "pagination": "",
        "unknown": 0,
        "missingMaterialId": 0,
        "backfilled": 0,
        "baselines": 0,
        "added": 0,
        "failed": 0,
        "skipped": 0,
        "heldForManual": [],
        "error": "",
        "details": [],
    }
    items, error = _home_top(advertiser_id, token)
    if error:
        result["error"] = error
        return result
    result["home"] = len(items)
    ids = [item["awemeItemId"] for item in items if item["awemeItemId"]]
    unknown = [value for value in ids if value not in _known_aweme_ids(db, advertiser_id, plan_id, ids)]
    result["unknown"] = len(unknown)
    # 今日 add 成功但 material_id 还空着的（add 后平台才生成），下一轮必须全量翻页回填，
    # 否则它永远进不了追投候选
    result["missingMaterialId"] = int(
        db.scalar(
            select(func.count(LiveMaterialAddRecord.id)).where(
                LiveMaterialAddRecord.advertiser_id == advertiser_id,
                LiveMaterialAddRecord.plan_id == plan_id,
                LiveMaterialAddRecord.ok.is_(True),
                LiveMaterialAddRecord.stat_date == _today_cn(),
                LiveMaterialAddRecord.material_id == "",
            )
        )
        or 0
    )
    if not unknown and not result["missingMaterialId"]:
        # 稳态按需跳过全量翻页：优先复用素材池刚拉过的计划清单（0 请求）；
        # 缓存不可用时才只读第 1 页做轻量核对 + 回填 material_id，本轮不 add。
        # 以前加过、现在不在池里的仍不自动重加，只在 heldForManual 里列出等人工确认。
        result["pagination"] = "skipped"
        cached = mbs.peek_plan_materials(
            advertiser_id, plan_id, "LIVE_PROM_GOODS", ttl=90
        )
        if cached and cached.get("complete"):
            page1_ok, page1_map, _ = _pool_sets_from_records(
                cached.get("records") or []
            )
            # 旧轻量核对只取默认 DELIVERY_OK，这里保持同一口径，避免 heldForManual 多出非在投项。
            page1_seen = set(page1_ok)
            result["planPages"] = 0
        else:
            page1_ok, page1_map, page1_seen, page1_error = _plan_pool_page(
                advertiser_id, plan_id, token, 1
            )
            if page1_error:
                result["error"] = f"稳态轻量核对失败（本轮不 add）：{page1_error}"
                return result
            result["planPages"] = 1
        result["backfilled"] = _backfill_material_ids(db, advertiser_id, plan_id, page1_map)
        result["inPool"] = len([value for value in ids if value in page1_ok])
        result["heldForManual"] = [
            value for value in ids if value in page1_seen and value not in page1_ok
        ]
        return result
    result["pagination"] = "full"
    ok_ids, material_map, pool_error, pages = _in_pool_aweme_ids(
        advertiser_id, plan_id, token
    )
    result["planPages"] = pages
    if pool_error:
        # 清单不完整就不 add：缺页会重复加在投素材、或把已删素材复活
        result["error"] = pool_error
        return result
    result["backfilled"] = _backfill_material_ids(db, advertiser_id, plan_id, material_map)
    result["baselines"] = _save_baselines(
        db, advertiser_id, plan_id, items, ok_ids, material_map, now
    )
    pending = [item for item in items if item["awemeItemId"] and item["awemeItemId"] not in ok_ids]
    result["inPool"] = len(items) - len(pending)
    result["pending"] = len(pending)
    for item in pending:
        try:
            outcome, reason = _try_add(db, advertiser_id, plan_id, item, token, now)
        except Exception as exc:  # 单条失败不打断本轮
            db.rollback()
            logger.warning("素材 add 异常 %s：%s", item["awemeItemId"], exc)
            outcome, reason = "failed", str(exc)[:200]
        result[outcome] += 1
        if outcome != "added":
            result["details"].append(
                {"awemeItemId": item["awemeItemId"], "rank": item["rank"], "result": outcome, "reason": reason}
            )
    return result


def cycle(db: Session, force: bool = False) -> dict:
    """跑一轮：主页前 20 条 → 判定 → 未入池的 add。返回本轮统计。"""
    now = utcnow()
    _REQUESTS["n"] = 0
    summary = {
        "at": now.isoformat(timespec="seconds"),
        "targets": [],
        "home": 0,
        "pending": 0,
        "added": 0,
        "failed": 0,
        "skipped": 0,
        "pagination": "",
        "unknown": 0,
        "requests": 0,
        "errors": [],
    }
    token = mbs._access_token(db)
    if not token:
        summary["errors"].append("缺少千川 access_token")
        summary["requests"] = _REQUESTS["n"]
        return summary
    targets = resolve_targets(db)
    _STATE["targets"] = targets
    if not targets:
        summary["errors"].append("当前没有在播（DELIVERY_OK）账户，本轮跳过")
        summary["requests"] = _REQUESTS["n"]
        return summary
    for target in targets:
        try:
            result = _cycle_target(db, target, token, now)
        except Exception as exc:  # 单账户失败不影响其它账户
            db.rollback()
            logger.exception("自动加素材失败：%s", target.get("advertiserId"))
            result = {
                "advertiserId": str(target["advertiserId"]),
                "planId": str(target["planId"]),
                "error": str(exc)[:200],
                "added": 0,
                "failed": 0,
                "skipped": 0,
            }
        summary["targets"].append(result)
        for key in ("home", "pending", "added", "failed", "skipped", "unknown"):
            summary[key] += int(result.get(key) or 0)
        if result.get("pagination") == "full":
            summary["pagination"] = "full"
        elif result.get("pagination") and not summary["pagination"]:
            summary["pagination"] = "skipped"
        if result.get("error"):
            summary["errors"].append(f"{result['advertiserId']}: {result['error']}")
    summary["requests"] = _REQUESTS["n"]
    _STATE["lastAt"] = summary["at"]
    _STATE["lastResult"] = summary
    logger.info(
        "自动加素材：账户 %s 个 / 翻页 %s / 新素材 %s 条 / 主页 %s 条 / 待加 %s / 成功 %s / 失败 %s / 跳过 %s / 请求 %s",
        len(targets),
        summary["pagination"],
        summary["unknown"],
        summary["home"],
        summary["pending"],
        summary["added"],
        summary["failed"],
        summary["skipped"],
        summary["requests"],
    )
    return summary


def today_added(db: Session, advertiser_id: str | None = None, plan_id: str | None = None) -> int:
    """当日新增素材数 = 当天本服务 add 成功的条数（同事手工加的不计入）。"""
    stmt = select(func.count(LiveMaterialAddRecord.id)).where(
        LiveMaterialAddRecord.ok.is_(True),
        LiveMaterialAddRecord.stat_date == _today_cn(),
    )
    if advertiser_id:
        stmt = stmt.where(LiveMaterialAddRecord.advertiser_id == str(advertiser_id))
    if plan_id:
        stmt = stmt.where(LiveMaterialAddRecord.plan_id == str(plan_id))
    return int(db.scalar(stmt) or 0)


def state() -> dict:
    return {**_STATE, "targets": [dict(item) for item in (_STATE.get("targets") or [])]}


__all__ = ["cycle", "today_added", "state", "resolve_targets"]
