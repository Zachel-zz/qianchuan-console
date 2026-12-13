"""直播盯盘：调控任务直接编辑（预算/时长/出价/ROI/状态）。

平台能力均以实测为准：
- 预算：control_task/budget/update，预算需 ≥100 元且大于任务已消耗，可增可减；
- 时长：control_task/duration/update，0.5~24 小时、0.5 小时步进，仅放量追投/一键起量；
- 出价/ROI：control_task/update，回传 name + budget；仅素材变化时才带 material_ids；
- 状态：control_task/status/update，一次 ≤10 条；控成本追投不支持 DISABLE。

预算与时长各自独立提交：任改其一即可，不再要求「两项同时改」或「单次变动 ≥10 元」；
平台若不接受（例如只改时长 / 下调预算），按平台原话返回，不在本地额外拦截。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core import singleflight
from app.core.clock import utcnow
from app.datasource import limiter
from app.datasource.base import SourceStatus
from app.datasource.factory import get_metrics_source
from app.datasource.qianchuan import CONTROL_TASK_PATH
from app.models.advertising import Advertiser
from app.models.ops import AuditLog, ControlTaskMaterialSnapshot
from app.models.rbac import User
from app.schemas import ControlTaskEditRequest, ControlTaskStatusRequest
from app.services import live_board_service, material_board_service
from app.services import control_task_reconcile_service
from app.services.audit_service import write_audit
from app.services.scope_service import get_visible_advertiser_ids

MARKETING_GOAL = "LIVE_PROM_GOODS"
BUDGET_MIN = 100.0
DURATION_MIN = 0.5
DURATION_MAX = 24.0
DURATION_STEP = 0.5
STATUS_MAX_BATCH = 10
MATERIAL_MAX = 20
TARGET_BID = "BID"
TARGET_ROI = "ROI"

STATUS_LABELS = {
    "PROCESSING": "调控中",
    "DISABLE": "已暂停",
    "FROZEN": "调控结束",
    "DELETED": "已删除",
    "OFFLINE_BUDGET": "预算已花完",
    "OFFLINE_TIME": "已到投放结束时间",
    "OFFLINE_BALANCE": "账户余额不足",
    "ROI2_DISABLE": "全域投放已暂停",
}

SCENE_LABELS = {
    "SMART_BOOST": "一键起量",
    "MATERIAL_ADD_BUDGET": "素材追投",
}

# 编辑面板读路径缓存键：与任务列表共用 live_board_service 的 _TASK_CACHE 和 300 秒 TTL。
# 列表缓存只存「调控中」，编辑面板还要看暂停/结束任务，因此按
# include_inactive / only_disabled 分键单独存一份，但失效入口完全一致。
def _task_items_cache_key(
    advertiser_id: str, ad_id: str, include_inactive: bool, only_disabled: bool
) -> str:
    # key 定义收敛到 live_board_service：面板写快照与编辑读快照必须完全同一把 key
    return live_board_service.task_items_cache_key(
        advertiser_id, ad_id, include_inactive, only_disabled
    )


# 编辑面板读路径：最多等 12 秒接口冷却，超过就直接降级/报错，不把前端 30 秒超时打满。
EDIT_OPTIONS_WAIT_BUDGET_SECONDS = 12
# 冷却降级允许使用的最旧快照；再旧就明确报错，不拿过期状态当可编辑依据。
EDIT_OPTIONS_STALE_MAX_AGE_SECONDS = 900
_COOLDOWN_ERROR_HINTS = ("冷却", "等待预算", "40100", "限流", "频率超限")


def _is_cooldown_message(message: str) -> bool:
    return any(hint in str(message or "") for hint in _COOLDOWN_ERROR_HINTS)


def _stale_or_error(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    cache_key: str,
    *,
    stale_reason: str,
    error_message: str,
    meta: dict | None,
) -> list[dict]:
    """冷却兜底：有近期快照就返回并标明 stale/时间，没有就快速报明确错误。"""
    cached = live_board_service.cached_task_items(
        cache_key, max_age=EDIT_OPTIONS_STALE_MAX_AGE_SECONDS
    )
    if cached is None:
        raise ControlTaskEditError(error_message, 503)
    items = cached["items"]
    _inject_screen_material(db, advertiser_id, ad_id, items)
    if meta is not None:
        meta.update(
            {
                "cacheHit": True,
                "cacheAgeSeconds": cached["cacheAgeSeconds"],
                "generatedAt": cached["generatedAt"],
                "stale": True,
                "staleReason": stale_reason,
                "dataSource": "stale-cache",
            }
        )
    return items


class ControlTaskEditError(Exception):
    """可直接展示给用户的校验/平台错误。"""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        platform_code: int | None = None,
        platform_message: str = "",
        uncertain: bool = False,
        conflicts: list[dict] | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.platform_code = platform_code
        self.platform_message = platform_message
        self.uncertain = uncertain
        # 写前回源发现平台值已变化时，逐字段给出「前端看到的值 / 平台当前值」
        self.conflicts = conflicts or []

    def to_detail(self) -> dict:
        return {
            "message": self.message,
            "platformCode": self.platform_code,
            "platformMessage": self.platform_message,
            "uncertain": self.uncertain,
            "conflict": bool(self.conflicts),
            "conflicts": self.conflicts,
        }


def _ensure_visible(db: Session, user: User, advertiser_id: str) -> None:
    if advertiser_id not in get_visible_advertiser_ids(db, user):
        raise ControlTaskEditError("无权操作该账户", 403)


def _ensure_confirmed(confirmed: bool) -> None:
    if not confirmed:
        raise ControlTaskEditError("该操作会直接修改线上调控任务，请二次确认后再提交", 400)


def _target_type(task: dict) -> str:
    """控成本任务的调控目标：deep 有值=净成交ROI；否则按 bid 判断成交出价。"""
    if task.get("smartBidType") != "SMART_BID_CUSTOM":
        return ""
    if task.get("deepExternalActionName"):
        return TARGET_ROI
    if task.get("bid") is not None:
        return TARGET_BID
    if task.get("roi2Goal") is not None:
        return TARGET_ROI
    return ""


def _is_custom(task: dict) -> bool:
    return task.get("smartBidType") == "SMART_BID_CUSTOM"


def _duration_editable(task: dict) -> bool:
    return not _is_custom(task)


def _status_actions(task: dict) -> list[str]:
    status = task.get("status")
    if status == "PROCESSING":
        actions = ["PAUSE", "DELETE"]
        if not _is_custom(task):
            actions.insert(1, "DISABLE")
        return actions
    if status == "DISABLE":
        # 暂停与手动结束在平台都表现为 DISABLE；可恢复，也可进一步结束
        actions = ["ENABLE", "DELETE"]
        if not _is_custom(task):
            actions.insert(1, "DISABLE")
        return actions
    if status == "DELETED":
        return []
    # FROZEN / OFFLINE_*：平台已结束，只保留删除
    return ["DELETE"]


def _task_view(task: dict) -> dict:
    target = _target_type(task)
    duration = task.get("durationHours") if _duration_editable(task) else None
    return {
        "taskId": task.get("taskId"),
        "name": task.get("name"),
        "scene": task.get("scene"),
        "sceneLabel": task.get("sceneLabel"),
        "status": task.get("status"),
        "statusLabel": STATUS_LABELS.get(task.get("status"), task.get("statusLabel") or ""),
        "budget": task.get("budget"),
        "durationHours": duration,
        "durationLabel": "长期有效" if _is_custom(task) else None,
        "bid": task.get("bid") if target == TARGET_BID else None,
        "roi2Goal": task.get("roi2Goal") if target == TARGET_ROI else None,
        "smartBidType": task.get("smartBidType"),
        "targetType": target,
        "createTime": task.get("createTime"),
        "startTime": task.get("startTime"),
        "endTime": task.get("endTime"),
        "isLongTerm": _is_custom(task),
        "cost": task.get("cost"),
        "materialIds": [str(item) for item in (task.get("materialIds") or [])],
        # 该计划唯一的直播画面素材 ID：前端据此在 materialIds 中识别画面素材行
        "screenMaterialId": str(task.get("screenMaterialId") or ""),
        # 任务自带素材标题：前端展开编辑时按 id 兜底取名，避免「未取到素材名」
        "materialTitles": {
            str(key): str(value or "")
            for key, value in (task.get("materialTitles") or {}).items()
        },
    }


def _fetch_task_items(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    include_inactive: bool,
    only_disabled: bool,
    max_wait: float | None = None,
    scene: str = "",
) -> list[dict]:
    source = get_metrics_source(db)
    if not hasattr(source, "fetch_control_tasks"):
        raise ControlTaskEditError("当前数据源不支持调控任务", 400)
    # 编辑/状态回查需要能看到非在投任务（暂停后恢复、结束后删除），故默认并入近 7 天；
    # 暂停这类只作用于调控中任务的操作可只查在投，恢复这类只作用于已暂停任务的操作
    # 可只查 DISABLE，省掉整段 7 天大分页上游请求。
    kwargs = {"include_inactive": include_inactive}
    if max_wait is not None:
        kwargs["max_wait"] = max_wait
    if only_disabled:
        kwargs["only_disabled"] = True
    # 展开任务时已知所属 scene 且仍为调控中：只查该 scene 的 PROCESSING（1 条查询），
    # 不再为「近 7 天 + DISABLE + PROCESSING」翻三段历史
    if scene:
        kwargs["scene"] = scene
    result = source.fetch_control_tasks(
        advertiser_id, ad_id, MARKETING_GOAL, **kwargs
    )
    status = result.get("status")
    message = result.get("message") or ""
    if status not in (SourceStatus.OK, SourceStatus.EMPTY):
        raise ControlTaskEditError(
            f"读取调控任务失败：{message or '平台无响应'}", 503 if _is_cooldown_message(message) else 502
        )
    data = result.get("data") or {}
    # EMPTY 也可能是「冷却中查不了」；partial 也可能是某一段撞冷却，
    # 都不能当成「没有任务/任务已删除」静默吞掉。
    messages = [str(item) for item in data.get("messages") or []]
    if status == SourceStatus.EMPTY and _is_cooldown_message(message):
        raise ControlTaskEditError(f"读取调控任务失败：{message}", 503)
    if data.get("partial") and any(_is_cooldown_message(item) for item in messages):
        raise ControlTaskEditError(
            "读取调控任务失败：" + "；".join(messages), 503
        )
    return data.get("items") or []


def _inject_screen_material(db: Session, advertiser_id: str, ad_id: str, items: list[dict]) -> None:
    # 画面追投判定用计划级 LIVE_ROOM 素材 ID；room_info.material_id 是另一个标识，不能用
    screen_id = live_board_service.plan_screen_material_id(db, advertiser_id, ad_id)
    for item in items:
        if screen_id:
            item["screenMaterialId"] = screen_id
        else:
            # 计划换过画面素材时清掉缓存里的旧 ID，避免把视频素材误判成画面追投
            item.pop("screenMaterialId", None)


def _load_tasks(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    include_inactive: bool = True,
    only_disabled: bool = False,
    use_cache: bool = False,
    meta: dict | None = None,
    force_refresh: bool = False,
) -> list[dict]:
    """读任务明细。

    use_cache=True 仅供编辑面板读路径复用 300 秒缓存；所有写操作必须保持默认
    use_cache=False，保证提交前实时回源校验。meta 回填数据时间，供接口透传给前端。
    force_refresh=True 表示编辑面板缓存里没找到目标任务，需要在同一等待预算内重新回源。
    """
    cache_key = _task_items_cache_key(
        advertiser_id, ad_id, include_inactive, only_disabled
    )
    if use_cache:
        cached = None if force_refresh else live_board_service.cached_task_items(cache_key)
        if cached is not None:
            items = cached["items"]
            _inject_screen_material(db, advertiser_id, ad_id, items)
            if meta is not None:
                meta.update(
                    {
                        "cacheHit": True,
                        "cacheAgeSeconds": cached["cacheAgeSeconds"],
                        "generatedAt": cached["generatedAt"],
                        "stale": False,
                        "staleReason": "",
                        "dataSource": "cache",
                    }
                )
            return items

        # 缓存未命中且接口正在长冷却：不要进 limiter 一直 sleep，
        # 有 15 分钟内快照就先降级展示，否则立即给出明确错误。
        cooling = limiter.interface_cooldown_remaining(CONTROL_TASK_PATH)
        if cooling > EDIT_OPTIONS_WAIT_BUDGET_SECONDS:
            return _stale_or_error(
                db,
                advertiser_id,
                ad_id,
                cache_key,
                stale_reason=f"千川接口冷却中（约 {int(cooling)} 秒），展示上次成功快照",
                error_message=f"千川接口 control_task/list 冷却中（约 {int(cooling)} 秒），请稍后重试",
                meta=meta,
            )
        # 同一计划并发展开多个任务：合并成一次回源，后到者拿到锁后直接读快照
        lock = singleflight.lock_for(f"control-task-items:{cache_key}")
        if not lock.acquire(timeout=EDIT_OPTIONS_WAIT_BUDGET_SECONDS):
            return _stale_or_error(
                db,
                advertiser_id,
                ad_id,
                cache_key,
                stale_reason="同一计划的任务快照正在回源，先展示上次成功快照",
                error_message="同一计划的任务快照正在回源，请稍后重试",
                meta=meta,
            )
        try:
            # force_refresh 表示上一份快照里没有目标任务，必须重新回源；
            # 并发合并时也不能拿同一份旧快照糊弄，只对普通读路径复用。
            cached = (
                None if force_refresh else live_board_service.cached_task_items(cache_key)
            )
            if cached is not None:
                items = cached["items"]
                _inject_screen_material(db, advertiser_id, ad_id, items)
                if meta is not None:
                    meta.update(
                        {
                            "cacheHit": True,
                            "cacheAgeSeconds": cached["cacheAgeSeconds"],
                            "generatedAt": cached["generatedAt"],
                            "stale": False,
                            "staleReason": "",
                            "dataSource": "cache",
                        }
                    )
                return items
            try:
                generated_at = utcnow().isoformat(timespec="seconds")
                items = _fetch_task_items(
                    db,
                    advertiser_id,
                    ad_id,
                    include_inactive,
                    only_disabled,
                    max_wait=EDIT_OPTIONS_WAIT_BUDGET_SECONDS,
                )
            except ControlTaskEditError as exc:
                if exc.status_code == 503 or _is_cooldown_message(exc.message):
                    return _stale_or_error(
                        db,
                        advertiser_id,
                        ad_id,
                        cache_key,
                        stale_reason="千川接口等待超预算，展示上次成功快照",
                        error_message=exc.message,
                        meta=meta,
                    )
                raise
            # 只存平台原始字段；画面素材 ID 单独按 600 秒缓存注入，避免缓存里再嵌一层陈旧值
            live_board_service.cache_task_items(cache_key, items, generated_at)
            _inject_screen_material(db, advertiser_id, ad_id, items)
            if meta is not None:
                meta.update(
                    {
                        "cacheHit": False,
                        "cacheAgeSeconds": 0,
                        "generatedAt": generated_at,
                        "stale": False,
                        "staleReason": "",
                        "dataSource": "live",
                    }
                )
            return items
        finally:
            lock.release()

    # 写路径：必须实时回源，不允许任何缓存/快照降级。
    generated_at = utcnow().isoformat(timespec="seconds")
    items = _fetch_task_items(db, advertiser_id, ad_id, include_inactive, only_disabled)
    # 只存平台原始字段；画面素材 ID 单独按 600 秒缓存注入，避免缓存里再嵌一层陈旧值
    live_board_service.cache_task_items(cache_key, items, generated_at)
    _inject_screen_material(db, advertiser_id, ad_id, items)
    if meta is not None:
        meta.update(
            {
                "cacheHit": False,
                "cacheAgeSeconds": 0,
                "generatedAt": generated_at,
                "stale": False,
                "staleReason": "",
                "dataSource": "live",
            }
        )
    return items


def _try_narrowed_active_task(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    task_id: str,
    scene: str,
    meta: dict | None = None,
) -> dict | None:
    """展开行已知 scene 且任务是调控中：只查该 scene 的 PROCESSING（1 条上游查询）。

    不写缓存（只覆盖单个 scene / 在投状态，不能当成完整近 7 天快照）；
    查不到或撞冷却时返回 None，由调用方回退完整查询。
    """
    try:
        items = _fetch_task_items(
            db,
            advertiser_id,
            ad_id,
            include_inactive=False,
            only_disabled=False,
            max_wait=EDIT_OPTIONS_WAIT_BUDGET_SECONDS,
            scene=scene,
        )
    except ControlTaskEditError:
        return None
    for item in items:
        if str(item.get("taskId")) == str(task_id):
            _inject_screen_material(db, advertiser_id, ad_id, items)
            if meta is not None:
                meta.update(
                    {
                        "cacheHit": False,
                        "cacheAgeSeconds": 0,
                        "generatedAt": utcnow().isoformat(timespec="seconds"),
                        "stale": False,
                        "staleReason": "",
                        "dataSource": "live",
                    }
                )
            return item
    return None


def _find_task(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    task_id: str,
    use_cache: bool = False,
    meta: dict | None = None,
    scene: str = "",
    active_only: bool = False,
) -> dict:
    if use_cache:
        # ① 先读任务快照：面板刚回源时已按同一 key 写入，展开直接命中（0 条上游请求）
        cache_key = _task_items_cache_key(advertiser_id, ad_id, True, False)
        cached = live_board_service.cached_task_items(cache_key)
        if cached is not None:
            cached_items = cached["items"]
            _inject_screen_material(db, advertiser_id, ad_id, cached_items)
            for item in cached_items:
                if str(item.get("taskId")) == str(task_id):
                    if meta is not None:
                        meta.update(
                            {
                                "cacheHit": True,
                                "cacheAgeSeconds": cached["cacheAgeSeconds"],
                                "generatedAt": cached["generatedAt"],
                                "stale": False,
                                "staleReason": "",
                                "dataSource": "cache",
                            }
                        )
                    return item
        # ①.5 大屏轮询刚拉的「仅调控中」快照（同一份 key，由 live_board_service 写入）：
        #      在投任务能直接命中，不必为了一个在投任务再打 control_task/list。
        active_key = live_board_service.task_items_cache_key(advertiser_id, ad_id, False, False)
        active_cached = live_board_service.cached_task_items(active_key)
        if active_cached is not None:
            active_items = active_cached["items"]
            _inject_screen_material(db, advertiser_id, ad_id, active_items)
            for item in active_items:
                if str(item.get("taskId")) == str(task_id):
                    if meta is not None:
                        meta.update(
                            {
                                "cacheHit": True,
                                "cacheAgeSeconds": active_cached["cacheAgeSeconds"],
                                "generatedAt": active_cached["generatedAt"],
                                "stale": False,
                                "staleReason": "",
                                "dataSource": "cache",
                            }
                        )
                    return item
        # ② 快照里没有（例如刚在千川后台新建）：先按展开提示窄查 1 条，
        #    仍找不到才回退完整「近 7 天 + DISABLE + PROCESSING」查询
        if scene and active_only:
            narrowed = _try_narrowed_active_task(
                db, advertiser_id, ad_id, task_id, scene, meta=meta
            )
            if narrowed is not None:
                return narrowed
        # ③ 完整回源一次并回填缓存；冷却中则明确报错，不无限等
        items = _load_tasks(
            db, advertiser_id, ad_id, use_cache=True, force_refresh=True, meta=meta
        )
        for item in items:
            if str(item.get("taskId")) == str(task_id):
                return item
        if meta and meta.get("stale"):
            raise ControlTaskEditError(
                f"接口冷却中，当前快照未包含该任务：{meta.get('staleReason') or '请稍后重试'}",
                503,
            )
    else:
        items = _load_tasks(db, advertiser_id, ad_id, use_cache=False)
        for item in items:
            if str(item.get("taskId")) == str(task_id):
                return item
    raise ControlTaskEditError("未找到该调控任务（可能已删除或不在近 7 天范围）", 404)


def get_edit_options(
    db: Session,
    user: User,
    advertiser_id: str,
    ad_id: str,
    task_id: str,
    scene: str = "",
    active_only: bool = False,
) -> dict:
    _ensure_visible(db, user, advertiser_id)
    # 读路径复用任务列表的 300 秒缓存：打开面板不再每次回源。
    # 写操作仍强制回源（见 update_task / update_status），缓存只影响展示。
    meta: dict = {}
    task = _find_task(
        db,
        advertiser_id,
        ad_id,
        task_id,
        use_cache=True,
        meta=meta,
        scene=scene,
        active_only=active_only,
    )
    target = _target_type(task)
    return {
        "task": _task_view(task),
        # 数据时间：generatedAt 为平台拉取时刻（缓存命中时保留原值），前端显示「数据更新于 xx:xx」
        "cacheHit": meta.get("cacheHit", False),
        "cacheAgeSeconds": meta.get("cacheAgeSeconds", 0),
        "generatedAt": meta.get("generatedAt", ""),
        "dataSource": meta.get("dataSource") or ("cache" if meta.get("cacheHit") else "live"),
        # 冷却降级标记：stale=true 时前端必须展示 staleReason，不能把旧状态当刚刚回源
        "stale": bool(meta.get("stale")),
        "staleReason": meta.get("staleReason", ""),
        "editable": {

            "budget": True,
            "duration": _duration_editable(task),
            "bid": _is_custom(task) and target == TARGET_BID,
            "roi2Goal": _is_custom(task) and target == TARGET_ROI,
            "materials": task.get("scene") == "MATERIAL_ADD_BUDGET",
        },
        "statusActions": _status_actions(task),
        "constraints": {
            "budget": {
                "min": BUDGET_MIN,
                "note": "预算不低于 100 元，且必须大于该任务已消耗金额；可增加也可减少",
                "lockedReason": "",
            },
            "duration": {
                "min": DURATION_MIN,
                "max": DURATION_MAX,
                "step": DURATION_STEP,
                "note": "控成本追投为长期有效，不支持修改时长",
            },
            "bid": {"note": "成交出价修改以平台校验为准"},
            "roi2Goal": {"min": 0.01, "note": "净成交 ROI 目标，最多两位小数"},
            "materials": {
                "max": MATERIAL_MAX,
                "note": "追投素材为整份替换，仅支持视频，至少保留 1 个、最多 20 个",
            },
        },
    }


def _is_timeout(result: dict) -> bool:
    return result.get("code") == 51010 or "超时" in str(result.get("message") or "")


def _platform_error(result: dict, prefix: str) -> ControlTaskEditError:
    code = result.get("code")
    message = result.get("message") or "平台未返回错误信息"
    return ControlTaskEditError(
        f"{prefix}：{message}",
        502,
        platform_code=code if isinstance(code, int) else None,
        platform_message=str(message),
    )


def _check_result(result: dict, prefix: str) -> None:
    if result.get("status") != SourceStatus.OK:
        raise _platform_error(result, prefix)
    data = result.get("data") or {}
    failed = data.get("failed_infos")
    if isinstance(failed, list) and failed:
        raise ControlTaskEditError(
            f"{prefix}：平台返回失败信息 {failed}", 502, platform_code=result.get("code")
        )
    results = data.get("results")
    if isinstance(results, list):
        for item in results:
            if isinstance(item, dict) and item.get("status") is False:
                raise ControlTaskEditError(
                    f"{prefix}：{item.get('error_message') or '平台返回失败'}",
                    502,
                    platform_code=result.get("code"),
                )
    if isinstance(results, dict):
        for item in results.get("errors") or []:
            if isinstance(item, dict):
                raise ControlTaskEditError(
                    f"{prefix}：{item.get('error_message') or '平台返回失败'}",
                    502,
                    platform_code=result.get("code"),
                )


def _audit(
    db: Session,
    user: User,
    action: str,
    task: dict,
    detail: dict,
    result: str,
    resource_id: str,
    ip: str = "",
) -> None:
    write_audit(
        db,
        user,
        action=action,
        resource_type="control_task",
        resource_id=resource_id,
        detail={
            "advertiserId": detail.get("advertiserId"),
            "adId": detail.get("adId"),
            "scene": task.get("scene"),
            "taskName": task.get("name"),
            "before": detail.get("before"),
            "requested": detail.get("requested"),
            "after": detail.get("after"),
            "platform": detail.get("platform"),
        },
        result=result,
        ip=ip,
    )


def _collect_changes(task: dict, req: ControlTaskEditRequest) -> dict:
    """校验并计算变更项；不合法组合直接抛可展示错误。"""
    target = _target_type(task)
    custom = _is_custom(task)
    current_budget = float(task.get("budget") or 0)

    changes: dict[str, dict] = {}

    if req.budget is not None:
        new_budget = round(float(req.budget), 2)
        if new_budget < BUDGET_MIN:
            raise ControlTaskEditError(
                f"调控预算不能低于 {BUDGET_MIN:g} 元（当前 {current_budget:g} 元）"
            )
        consumed = task.get("cost")
        if consumed is not None and new_budget <= float(consumed):
            raise ControlTaskEditError(
                f"调控预算必须大于该任务已消耗金额（已消耗 {float(consumed):g} 元）"
            )
        # 与当前值一致则不提交；只改时长也能单独走通，不再要求预算同时变化
        if abs(new_budget - current_budget) >= 0.005:
            changes["budget"] = {"from": current_budget, "to": new_budget}

    if req.duration is not None:
        if not _duration_editable(task):
            raise ControlTaskEditError("控成本追投为长期有效，不支持修改调控时长")
        new_duration = float(req.duration)
        if new_duration < DURATION_MIN or new_duration > DURATION_MAX:
            raise ControlTaskEditError(
                f"调控时长需在 {DURATION_MIN:g}~{DURATION_MAX:g} 小时之间"
            )
        if abs(new_duration / DURATION_STEP - round(new_duration / DURATION_STEP)) > 1e-6:
            raise ControlTaskEditError(f"调控时长需为 {DURATION_STEP:g} 小时的整数倍")
        old_duration = task.get("durationHours")
        if old_duration is None or abs(new_duration - float(old_duration)) >= 0.05:
            changes["duration"] = {"from": old_duration, "to": new_duration}

    if req.bid is not None:
        if not custom:
            raise ControlTaskEditError("放量追投/一键起量不支持修改出价")
        if target != TARGET_BID:
            raise ControlTaskEditError("该任务不是成交出价目标，不能修改出价")
        new_bid = round(float(req.bid), 2)
        if new_bid <= 0:
            raise ControlTaskEditError("出价必须大于 0")
        if task.get("bid") is None or abs(new_bid - float(task["bid"])) >= 0.005:
            changes["bid"] = {"from": task.get("bid"), "to": new_bid}

    if req.roi2Goal is not None:
        if not custom:
            raise ControlTaskEditError("放量追投/一键起量不支持修改 ROI 目标")
        if target != TARGET_ROI:
            raise ControlTaskEditError("该任务不是净成交 ROI 目标，不能修改 ROI")
        new_roi = round(float(req.roi2Goal), 2)
        if new_roi <= 0:
            raise ControlTaskEditError("ROI 目标必须大于 0")
        if task.get("roi2Goal") is None or abs(new_roi - float(task["roi2Goal"])) >= 0.005:
            changes["roi2Goal"] = {"from": task.get("roi2Goal"), "to": new_roi}

    if req.materialIds is not None:
        if task.get("scene") != "MATERIAL_ADD_BUDGET":
            raise ControlTaskEditError("仅素材追投任务支持修改追投素材")
        ids: list[str] = []
        seen: set[str] = set()
        for item in req.materialIds:
            value = str(item).strip()
            if not value:
                continue
            if not value.isdigit():
                raise ControlTaskEditError("素材 ID 必须是数字")
            if value in seen:
                continue
            seen.add(value)
            ids.append(value)
        if not ids:
            raise ControlTaskEditError("追投素材不能为空，至少保留 1 个视频")
        if len(ids) > MATERIAL_MAX:
            raise ControlTaskEditError(f"最多支持 {MATERIAL_MAX} 个追投素材")
        current_ids = [str(item) for item in (task.get("materialIds") or [])]
        # 实测结论（2026-11-22，任务 1882547690438681）：
        # control_task/update 传更少的 material_ids 时平台返回 code=0，但 control_task/list
        # 的 material_list 不会减少（暂停后再改也一样），即该接口只增不删。
        # 因此这里只允许「保持原素材 + 新增」，任何移除都明确报错，不伪造成功。
        removed = [item for item in current_ids if item not in seen]
        if removed:
            raise ControlTaskEditError(
                "平台接口不支持从调控任务中移除已追投素材：control_task/update 传更少素材时"
                "平台仍会保留原素材（返回成功但清单不变）。请到千川后台移除，"
                "或结束该任务后按新素材清单重新创建。"
            )
        if len(ids) != len(current_ids) or set(ids) != set(current_ids):
            changes["materialIds"] = {"from": current_ids, "to": ids}

    if not changes:
        raise ControlTaskEditError("没有需要修改的字段（新值与当前值一致）")
    return changes


def _apply_changes(db: Session, req: ControlTaskEditRequest, task: dict, changes: dict, platform: dict) -> tuple[bool, dict | None]:
    """调用平台并回读；platform 原地写入，便于失败审计带上平台码。"""
    source = get_metrics_source(db)
    current_budget = float(task.get("budget") or 0)
    uncertain = False

    # 预算/时长走专用批量接口；出价/ROI/素材只能走 update（必须回传名称、预算）。
    # 实测（2026-11-22，控本任务 1870148894956580）：只改出价时不传 material_ids 可成功；
    # 若回传 material_ids 且其中含直播间画面 ID，平台会报 40000「素材追投不支持修改直播间画面」。
    # 因此仅在素材清单确实变化时才携带 material_ids。
    if "bid" in changes or "roi2Goal" in changes or "materialIds" in changes:
        payload = {
            "advertiser_id": int(req.advertiserId),
            "task_id": int(req.taskId),
            "name": task.get("name") or "",
            "budget": float(changes.get("budget", {}).get("to", current_budget)),
        }
        if "materialIds" in changes:
            material_ids = changes["materialIds"]["to"]
            if not material_ids:
                raise ControlTaskEditError("追投素材不能为空，至少保留 1 个视频")
            payload["material_ids"] = [int(item) for item in material_ids]
        if "bid" in changes:
            payload["bid"] = changes["bid"]["to"]
        if "roi2Goal" in changes:
            payload["roi2_goal"] = changes["roi2Goal"]["to"]
        if "duration" in changes:
            payload["duration"] = changes["duration"]["to"]
        result = source.update_control_task(payload)
        platform.update(
            {
                "code": result.get("code"),
                "message": result.get("message"),
                "requestId": result.get("requestId"),
            }
        )
        _check_result(result, "修改失败")
    else:
        if "budget" in changes:
            result = source.update_control_task_budget(
                req.advertiserId,
                [{"task_id": int(req.taskId), "budget": changes["budget"]["to"]}],
            )
            platform.update(
                {
                    "code": result.get("code"),
                    "message": result.get("message"),
                    "requestId": result.get("requestId"),
                }
            )
            uncertain = _is_timeout(result)
            if not uncertain:
                _check_result(result, "修改预算失败")
        if "duration" in changes:
            result = source.update_control_task_duration(
                req.advertiserId,
                [{"task_id": int(req.taskId), "duration": changes["duration"]["to"]}],
            )
            platform.update(
                {
                    "code": result.get("code"),
                    "message": result.get("message"),
                    "requestId": result.get("requestId"),
                }
            )
            uncertain = uncertain or _is_timeout(result)
            if not _is_timeout(result):
                _check_result(result, "修改时长失败")

    after = None
    try:
        after = _task_view(_find_task(db, req.advertiserId, req.adId, req.taskId))
    except ControlTaskEditError:
        pass
    if uncertain and after is not None:
        confirmed_fields = {
            "budget": after.get("budget"),
            "duration": after.get("durationHours"),
            "bid": after.get("bid"),
            "roi2Goal": after.get("roi2Goal"),
        }
        numeric_ok = all(
            confirmed_fields.get(key) is None
            or abs(float(confirmed_fields[key]) - float(value["to"])) < 0.005
            for key, value in changes.items()
            if key != "materialIds"
        )
        materials_ok = True
        if "materialIds" in changes:
            after_ids = [str(item) for item in (after.get("materialIds") or [])]
            materials_ok = set(after_ids) == set(changes["materialIds"]["to"])
        if numeric_ok and materials_ok:
            uncertain = False
    return uncertain, after


def _fmt_value(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _detect_conflicts(task: dict, req: ControlTaskEditRequest) -> list[dict]:
    """写前回源后，比对前端看到的值与平台实时值。

    只比对前端本次实际要改的字段（expectedXxx 为空表示该字段未参与本次提交），
    状态则始终参与比对：状态一变，任何写操作都应先让用户确认。
    """
    conflicts: list[dict] = []
    if req.expectedBudget is not None:
        current = task.get("budget")
        if current is None or abs(float(req.expectedBudget) - float(current)) >= 0.005:
            conflicts.append(
                {
                    "field": "budget",
                    "label": "预算",
                    "expected": req.expectedBudget,
                    "current": current,
                }
            )
    if req.expectedDuration is not None:
        current = task.get("durationHours")
        if current is None or abs(float(req.expectedDuration) - float(current)) >= 0.05:
            conflicts.append(
                {
                    "field": "duration",
                    "label": "时长（小时）",
                    "expected": req.expectedDuration,
                    "current": current,
                }
            )
    if req.expectedStatus and str(task.get("status") or "") != str(req.expectedStatus):
        conflicts.append(
            {
                "field": "status",
                "label": "状态",
                "expected": req.expectedStatus,
                "expectedLabel": STATUS_LABELS.get(req.expectedStatus, req.expectedStatus),
                "current": task.get("status"),
                "currentLabel": STATUS_LABELS.get(
                    task.get("status"), task.get("status") or ""
                ),
            }
        )
    return conflicts


def _conflict_error(conflicts: list[dict]) -> ControlTaskEditError:
    parts: list[str] = []
    for item in conflicts:
        if item["field"] == "status":
            parts.append(
                f"{item['label']}「{item.get('expectedLabel') or item['expected']}」→"
                f"「{item.get('currentLabel') or _fmt_value(item['current'])}」"
            )
        else:
            parts.append(
                f"{item['label']} {_fmt_value(item['expected'])} → {_fmt_value(item['current'])}"
            )
    return ControlTaskEditError(
        "平台上的任务已被抢先修改，本次提交已取消："
        + "；".join(parts)
        + "。请以平台当前值为准（面板已刷新）后重试。",
        409,
        conflicts=conflicts,
    )


def update_task(
    db: Session, user: User, req: ControlTaskEditRequest, ip: str = ""
) -> dict:
    _ensure_visible(db, user, req.advertiserId)
    _ensure_confirmed(req.confirmed)
    # 写前强制实时回源，不吃编辑面板的 300 秒缓存：宁可多一次上游请求，
    # 也不能拿旧值去改预算/时长/状态。
    read_meta: dict = {}
    task = _find_task(db, req.advertiserId, req.adId, req.taskId, meta=read_meta)

    changes: dict[str, dict] = {}
    platform: dict = {}
    try:
        conflicts = _detect_conflicts(task, req)
        if conflicts:
            live_board_service.invalidate_task_cache(req.advertiserId)
            raise _conflict_error(conflicts)
        if task.get("status") in ("FROZEN", "DELETED") or task.get("status", "").startswith("OFFLINE_"):
            raise ControlTaskEditError(
                f"任务当前为「{STATUS_LABELS.get(task.get('status'), task.get('status'))}」，不能再修改",
                400,
            )
        changes = _collect_changes(task, req)
        uncertain, after = _apply_changes(db, req, task, changes, platform)
    except ControlTaskEditError as exc:
        requested = {key: value["to"] for key, value in changes.items()}
        if not requested:
            for field in ("budget", "duration", "bid", "roi2Goal", "materialIds"):
                value = getattr(req, field)
                if value is not None:
                    requested[field] = value
        _audit(
            db,
            user,
            action="control_task.update",
            task=task,
            detail={
                "advertiserId": req.advertiserId,
                "adId": req.adId,
                "before": _task_view(task),
                "requested": requested,
                "after": None,
                "platform": {
                    **platform,
                    "errorCode": exc.platform_code,
                    "errorMessage": exc.platform_message or exc.message,
                    "conflict": exc.conflicts,
                },
            },
            result="failed",
            resource_id=str(req.taskId),
            ip=ip,
        )
        raise

    live_board_service.invalidate_task_cache(req.advertiserId)
    _audit(
        db,
        user,
        action="control_task.update",
        task=task,
        detail={
            "advertiserId": req.advertiserId,
            "adId": req.adId,
            "before": _task_view(task),
            "requested": {key: value["to"] for key, value in changes.items()},
            "after": after,
            "platform": platform,
        },
        result="success",
        resource_id=str(req.taskId),
        ip=ip,
    )
    # 写后即时更新：任务缓存与嵌套素材小时行一起失效，并落本地快照供下一屏立即读到新值
    material_board_service.invalidate_day_cache(req.advertiserId)
    control_task_reconcile_service.record_local_change(
        db,
        req.advertiserId,
        req.adId,
        _task_view(task),
        {**(after or {}), "taskId": str(req.taskId)},
    )
    return {
        "taskId": str(req.taskId),
        "scene": task.get("scene"),
        "changes": changes,
        "task": after,
        "platform": platform,
        "uncertain": uncertain,
        # 写前校验证据：本次提交读的是平台实时值（cacheHit 恒为 False）
        "validation": {
            "cacheHit": False,
            "generatedAt": read_meta.get("generatedAt", ""),
            "budget": task.get("budget"),
            "durationHours": task.get("durationHours"),
            "status": task.get("status"),
        },
        "message": "平台处理超时，请刷新后确认是否生效" if uncertain else "修改成功",
    }


def _validate_status(task: dict, opt_type: str) -> None:
    status = task.get("status")
    label = STATUS_LABELS.get(status, status)
    if opt_type == "PAUSE":
        if status != "PROCESSING":
            raise ControlTaskEditError(f"任务当前为「{label}」，不能暂停")
    elif opt_type == "ENABLE":
        if status != "DISABLE":
            raise ControlTaskEditError(f"任务当前为「{label}」，不能恢复")
    elif opt_type == "DISABLE":
        if _is_custom(task):
            raise ControlTaskEditError("控成本追投不支持手动结束，请使用暂停或删除")
        if status not in ("PROCESSING", "DISABLE"):
            raise ControlTaskEditError(f"任务当前为「{label}」，不能结束")
    elif opt_type == "DELETE":
        if status == "DELETED":
            raise ControlTaskEditError("任务已删除，不能重复删除")
    else:
        raise ControlTaskEditError("不支持的状态操作")


def _audit_status_failures(
    db: Session,
    user: User,
    req: ControlTaskStatusRequest,
    opt_type: str,
    tasks: dict[str, dict],
    reasons: dict[str, str],
    platform: dict,
    ip: str = "",
) -> None:
    """批量操作整体失败时，为可定位的任务逐条补写失败审计。"""
    for task_id, reason in reasons.items():
        task = tasks.get(task_id)
        if task is None:
            continue
        _audit(
            db,
            user,
            action=f"control_task.status.{opt_type.lower()}",
            task=task,
            detail={
                "advertiserId": req.advertiserId,
                "adId": req.adId,
                "before": _task_view(task),
                "requested": {"optType": opt_type},
                "after": None,
                "platform": {**platform, "taskError": reason},
            },
            result="failed",
            resource_id=task_id,
            ip=ip,
        )


def _set_pool_state(
    db: Session,
    advertiser_id: str,
    ad_id: str,
    task: dict,
    state: str,
    username: str,
) -> None:
    """维护可恢复池状态；只写本地，不调平台。"""
    task_id = str(task.get("taskId") or "")
    if not task_id:
        return
    row = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
            ControlTaskMaterialSnapshot.task_id == task_id,
        )
        .first()
    )
    if row is None:
        if state != "paused":
            return
        row = ControlTaskMaterialSnapshot(
            advertiser_id=str(advertiser_id),
            plan_id=str(ad_id or ""),
            task_id=task_id,
            material_ids="[]",
        )
        db.add(row)
    row.pool_state = state
    if state == "paused":
        row.paused_at = utcnow()
        row.paused_by = username or ""
        screen_id = str(task.get("screenMaterialId") or "")
        if screen_id:
            row.screen_material_id = screen_id
        material_ids = [str(item) for item in (task.get("materialIds") or []) if str(item)]
        row.current_material_ids = json.dumps(material_ids, ensure_ascii=False)
        if not row.task_name:
            row.task_name = str(task.get("name") or "")
        if not row.scene:
            row.scene = str(task.get("scene") or "")
        row.budget = task.get("budget")
        row.duration_hours = task.get("durationHours")
        row.smart_bid_type = str(task.get("smartBidType") or "")
        row.bid = task.get("bid")
        row.roi2_goal = task.get("roi2Goal")
        row.start_time = str(task.get("startTime") or task.get("createTime") or "")
        row.end_time = str(task.get("endTime") or "")
    db.commit()


def update_status(
    db: Session, user: User, req: ControlTaskStatusRequest, ip: str = ""
) -> dict:
    started = time.perf_counter()
    _ensure_visible(db, user, req.advertiserId)
    _ensure_confirmed(req.confirmed)
    opt_type = (req.optType or "").upper()
    if opt_type not in ("PAUSE", "ENABLE", "DISABLE", "DELETE"):
        raise ControlTaskEditError("不支持的状态操作")
    task_ids = [str(item) for item in (req.taskIds or []) if str(item).strip()]
    if not task_ids:
        raise ControlTaskEditError("请选择要操作的任务")
    if len(task_ids) > STATUS_MAX_BATCH:
        raise ControlTaskEditError(f"一次最多操作 {STATUS_MAX_BATCH} 条任务")

    # 读任务：ENABLE 的目标一定在非在投池，直接带 inactive；
    # 暂停只作用于调控中任务，只查在投（一次小请求）；
    # 结束/删除先在在投池找，找不到再回退含近 7 天的完整列表。
    # 全部走实时回源：状态写操作不允许吃编辑面板的 300 秒缓存。
    read_started = time.perf_counter()
    read_meta: dict = {}
    tasks = {
        item["taskId"]: item
        for item in _load_tasks(
            db,
            req.advertiserId,
            req.adId,
            include_inactive=opt_type == "ENABLE",
            only_disabled=opt_type == "ENABLE",
            meta=read_meta,
        )
    }
    missing = [tid for tid in task_ids if tid not in tasks]
    # 前端带了期望状态但任务不在当前口径时（例如刚从在投变为暂停），
    # 回源完整列表确认真实状态，避免只报「未找到」而给不出平台当前值。
    if missing and req.expectedStatuses:
        tasks = {
            item["taskId"]: item
            for item in _load_tasks(
                db, req.advertiserId, req.adId, include_inactive=True, meta=read_meta
            )
        }
    elif opt_type not in ("ENABLE", "PAUSE") and missing:
        tasks = {
            item["taskId"]: item
            for item in _load_tasks(
                db, req.advertiserId, req.adId, include_inactive=True, meta=read_meta
            )
        }

    # 写前冲突校验：平台状态已变化时直接拒绝，并给出平台当前值
    if req.expectedStatuses:
        conflicts: list[dict] = []
        for task_id in task_ids:
            expected = req.expectedStatuses.get(task_id)
            if not expected:
                continue
            task = tasks.get(task_id)
            current = task.get("status") if task else None
            if str(current or "") != str(expected):
                conflicts.append(
                    {
                        "field": "status",
                        "taskId": task_id,
                        "label": "状态",
                        "expected": expected,
                        "expectedLabel": STATUS_LABELS.get(expected, expected),
                        "current": current,
                        "currentLabel": STATUS_LABELS.get(current, "未找到")
                        if current
                        else "未找到",
                    }
                )
        if conflicts:
            live_board_service.invalidate_task_cache(req.advertiserId)
            raise _conflict_error(conflicts)

    read_ms = round((time.perf_counter() - read_started) * 1000)
    failures: list[dict] = []
    valid: list[str] = []
    for task_id in task_ids:
        task = tasks.get(task_id)
        if task is None:
            failures.append({"taskId": task_id, "message": "未找到该调控任务"})
            continue
        try:
            _validate_status(task, opt_type)
        except ControlTaskEditError as exc:
            failures.append({"taskId": task_id, "message": exc.message})
            continue
        valid.append(task_id)

    if not valid:
        _audit_status_failures(
            db,
            user,
            req,
            opt_type,
            tasks,
            {item["taskId"]: item["message"] for item in failures},
            {},
            ip,
        )
        first = failures[0]["message"] if failures else "没有可操作的任务"
        raise ControlTaskEditError(first)

    source = get_metrics_source(db)
    platform_started = time.perf_counter()
    result = source.update_control_tasks_status(req.advertiserId, valid, opt_type)
    platform_ms = round((time.perf_counter() - platform_started) * 1000)
    platform = {
        "code": result.get("code"),
        "message": result.get("message"),
        "requestId": result.get("requestId"),
    }
    if result.get("status") != SourceStatus.OK:
        reasons = {item["taskId"]: item["message"] for item in failures}
        for task_id in valid:
            reasons[task_id] = result.get("message") or "平台无响应"
        _audit_status_failures(db, user, req, opt_type, tasks, reasons, platform, ip)
        raise _platform_error(result, "修改状态失败")
    data = result.get("data") or {}
    success_ids = [str(item) for item in (data.get("task_ids") or [])]
    for item in data.get("errors") or []:
        if isinstance(item, dict):
            failures.append(
                {
                    "taskId": str(item.get("task_id")),
                    "message": item.get("error_message") or "平台返回失败",
                }
            )
    # 平台未逐个回传时，按请求内有效的 ID 兜底
    if not success_ids and not data.get("errors"):
        success_ids = valid

    # 写后回读整张任务列表曾经再花 1~3 秒，而这里只是为审计记录 after 视图；
    # 平台状态机固定（暂停→DISABLE / 恢复→PROCESSING / 结束→FROZEN / 删除→DELETED），
    # 直接用写前视图派生，不再二次回源。
    after_status = {
        "PAUSE": "DISABLE",
        "ENABLE": "PROCESSING",
        "DISABLE": "FROZEN",
        "DELETE": "DELETED",
    }[opt_type]
    after_map: dict[str, dict] = {}
    for task_id in success_ids:
        task = tasks.get(task_id)
        if not task:
            continue
        view = _task_view(task)
        view["status"] = after_status
        view["statusLabel"] = STATUS_LABELS.get(after_status, after_status)
        after_map[task_id] = view
    live_board_service.invalidate_task_cache(req.advertiserId)
    material_board_service.invalidate_day_cache(req.advertiserId)

    for task_id in task_ids:
        task = tasks.get(task_id)
        if task is None:
            continue
        if task_id in success_ids:
            _audit(
                db,
                user,
                action=f"control_task.status.{opt_type.lower()}",
                task=task,
                detail={
                    "advertiserId": req.advertiserId,
                    "adId": req.adId,
                    "before": _task_view(task),
                    "requested": {"optType": opt_type},
                    "after": after_map.get(task_id)
                    or ({"taskId": task_id, "status": "DELETED"} if opt_type == "DELETE" else None),
                    "platform": platform,
                },
                result="success",
                resource_id=task_id,
                ip=ip,
            )
            # 写后即时更新本地快照，页面下一屏无需等对账周期即可看到新状态
            control_task_reconcile_service.record_local_change(
                db,
                req.advertiserId,
                req.adId,
                _task_view(task),
                after_map.get(task_id) or {"taskId": task_id, "status": after_status},
            )
            if opt_type == "PAUSE":
                _set_pool_state(
                    db, req.advertiserId, req.adId, task, "paused", user.username
                )
            else:
                _set_pool_state(
                    db,
                    req.advertiserId,
                    req.adId,
                    task,
                    "restored" if opt_type == "ENABLE" else opt_type.lower(),
                    user.username,
                )
        else:
            reason = next(
                (f["message"] for f in failures if f.get("taskId") == task_id),
                "平台未返回该任务结果",
            )
            _audit(
                db,
                user,
                action=f"control_task.status.{opt_type.lower()}",
                task=task,
                detail={
                    "advertiserId": req.advertiserId,
                    "adId": req.adId,
                    "before": _task_view(task),
                    "requested": {"optType": opt_type},
                    "after": None,
                    "platform": {**platform, "taskError": reason},
                },
                result="failed",
                resource_id=task_id,
                ip=ip,
            )

    return {
        "optType": opt_type,
        "successIds": success_ids,
        "failures": failures,
        "platform": platform,
        # 写前校验证据：状态操作同样强制实时回源，cacheHit 恒为 False
        "validation": {
            "cacheHit": False,
            "generatedAt": read_meta.get("generatedAt", ""),
            "statuses": {
                task_id: (tasks.get(task_id) or {}).get("status") for task_id in task_ids
            },
        },
        # 耗时分解：read=写前读任务 / platform=千川 status update / total=接口总耗时
        "timing": {
            "readMs": read_ms,
            "platformMs": platform_ms,
            "totalMs": round((time.perf_counter() - started) * 1000),
        },
        "message": (
            f"成功 {len(success_ids)} 条"
            + (f"，失败 {len(failures)} 条" if failures else "")
        ),
    }


def _all_status_audits(db: Session, advertiser_id: str) -> dict[str, dict]:
    """本系统对该账户调控任务的全部状态操作，按任务取最近一条（仅用于池首次回填）。"""
    logs = (
        db.query(AuditLog)
        .filter(
            AuditLog.resource_type == "control_task",
            AuditLog.action.like("control_task.status.%"),
        )
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        .all()
    )
    latest: dict[str, dict] = {}
    for log in logs:
        try:
            detail = json.loads(log.detail_json or "{}")
        except (TypeError, ValueError):
            detail = {}
        if str(detail.get("advertiserId") or "") != str(advertiser_id):
            continue
        task_id = str(log.resource_id or "")
        if not task_id:
            continue
        latest[task_id] = {
            "action": log.action,
            "optType": log.action.rsplit(".", 1)[-1],
            "result": log.result,
            "username": log.username or "",
            "createdAt": log.created_at,
            "adId": str(detail.get("adId") or ""),
            "before": detail.get("before") or {},
        }
    return latest


def _pool_item(row: ControlTaskMaterialSnapshot, plan_id: str) -> dict:
    try:
        material_ids = [
            str(item) for item in json.loads(row.current_material_ids or "[]") if str(item)
        ]
    except (TypeError, ValueError):
        material_ids = []
    screen_id = str(row.screen_material_id or "")
    is_room = bool(screen_id and screen_id in material_ids)
    pending = ""
    if row.task_status == "GONE":
        pending = "平台对账显示任务已结束或消失，恢复前会实时校验"
    elif row.task_status and row.task_status != "DISABLE":
        label = STATUS_LABELS.get(row.task_status, row.task_status)
        pending = f"平台对账显示任务当前为「{label}」，恢复前会实时校验"
    return {
        "taskId": row.task_id,
        "adId": row.plan_id or plan_id,
        "name": row.task_name or "",
        "scene": row.scene or "",
        "sceneLabel": SCENE_LABELS.get(row.scene or "", ""),
        "status": "DISABLE",
        "statusLabel": "已暂停",
        "statusType": "warn",
        "budget": row.budget,
        "durationHours": row.duration_hours,
        "isLongTerm": row.smart_bid_type == "SMART_BID_CUSTOM",
        "bid": row.bid,
        "roi2Goal": row.roi2_goal,
        "smartBidType": row.smart_bid_type or "",
        "createTime": row.create_time or "",
        "startTime": row.start_time or row.create_time or "",
        "endTime": row.end_time or "",
        "materialIds": material_ids,
        "materials": [{"materialId": mid, "name": ""} for mid in material_ids],
        "screenMaterialId": screen_id,
        "isRoomMaterial": is_room,
        "pausedAt": _beijing_text(row.paused_at),
        "pausedBy": row.paused_by or "",
        "pendingCheck": pending,
        "pendingChange": row.pending_change or "",
        "metricsAvailable": False,
        "cost": 0,
        "roi": None,
        "payOrderCount": 0,
        "gmv": 0,
        "settleAmount": 0,
        "settleOrderCount": 0,
        "hasDeal": False,
    }


def _beijing_text(value: datetime | None) -> str:
    if value is None:
        return ""
    return (value + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")


def _backfill_pool(db: Session, advertiser_id: str) -> None:
    """首次读池时，用历史审计把「最近一次操作是暂停」的任务补进本地池。

    只跑一次：池里已有任何记录（paused/restored/deleted）都不再回填，
    避免用户删除后又被旧审计重新塞回来。
    """
    exists = (
        db.query(ControlTaskMaterialSnapshot.id)
        .filter(ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id))
        .filter(ControlTaskMaterialSnapshot.pool_state != "")
        .first()
    )
    if exists:
        return
    latest = _all_status_audits(db, advertiser_id)
    for task_id, meta in latest.items():
        if meta["optType"] != "pause" or meta["result"] != "success":
            continue
        before = meta.get("before") or {}
        row = (
            db.query(ControlTaskMaterialSnapshot)
            .filter(
                ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
                ControlTaskMaterialSnapshot.task_id == task_id,
            )
            .first()
        )
        if row is None:
            row = ControlTaskMaterialSnapshot(
                advertiser_id=str(advertiser_id),
                plan_id=str(meta.get("adId") or ""),
                task_id=task_id,
                material_ids="[]",
            )
            db.add(row)
        row.pool_state = "paused"
        row.paused_at = meta["createdAt"]
        row.paused_by = meta["username"]
        if not row.task_name:
            row.task_name = str(before.get("name") or "")
        if not row.scene:
            row.scene = str(before.get("scene") or "")
        if row.budget is None:
            row.budget = before.get("budget")
        if row.duration_hours is None:
            row.duration_hours = before.get("durationHours")
        if not row.screen_material_id:
            row.screen_material_id = str(before.get("screenMaterialId") or "")
        if row.smart_bid_type == "":
            row.smart_bid_type = str(before.get("smartBidType") or "")
        if row.bid is None:
            row.bid = before.get("bid")
        if row.roi2_goal is None:
            row.roi2_goal = before.get("roi2Goal")
        if not row.current_material_ids or row.current_material_ids == "[]":
            row.current_material_ids = json.dumps(
                [str(item) for item in (before.get("materialIds") or [])], ensure_ascii=False
            )
    db.commit()


def build_recoverable_tasks(db: Session, advertiser_id: str) -> dict:
    """本系统手动暂停的任务池：纯读本地，不做任何上游调用。

    池语义：只有用户在本系统手动暂停才进入；长期保留，只有用户点「恢复」或
    「删除」才离开。平台状态不一致不阻塞列表，行上给「待校验」标记，
    真正执行恢复时再实时回源确认。
    """
    advertiser_id = str(advertiser_id)
    _backfill_pool(db, advertiser_id)
    account = db.query(Advertiser).filter(Advertiser.advertiser_id == advertiser_id).first()
    plan_id = str(getattr(account, "delivery_plan_id", "") or "")
    rows = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == advertiser_id,
            ControlTaskMaterialSnapshot.pool_state == "paused",
        )
        .order_by(ControlTaskMaterialSnapshot.paused_at.desc())
        .all()
    )
    items = [_pool_item(row, plan_id) for row in rows]
    material_ids = {material["materialId"] for item in items for material in item["materials"]}
    return {
        "available": True,
        "advertiserId": advertiser_id,
        "advertiserName": getattr(account, "name", "") or "",
        "anchorAvatar": getattr(account, "delivery_anchor_avatar", "") or "",
        "anchorName": getattr(account, "delivery_anchor_name", "") or "",
        "planId": plan_id,
        "retention": "long_term",
        "items": items,
        "activeCount": len(items),
        "materialCount": len(material_ids),
        "reason": "" if items else "本系统还没有手动暂停的任务",
        "notes": {
            "source": "本地池 + 本系统操作审计；列表不逐条回源，恢复时实时校验平台状态。",
            "retention": "长期保留，只有点「恢复」或「删除」才离开池子。",
            "boundary": "在千川后台手动结束的任务平台同样返回 DISABLE；池内会保留，"
            "恢复时实时校验后提示不可恢复，可点「删除」移除本地记录。",
            "delete": "「删除」只删本地池记录，不会暂停、结束或删除平台任务。",
        },
    }


def refresh_recoverable_pool(db: Session, advertiser_id: str) -> dict:
    """刷新可恢复池：全量回源平台，把平台已不存在（GONE）的任务移出池。

    千川 control_task/list 只支持按计划全量查询（无单任务查询接口），
    单任务按钮的实时校验本就要拉全量再筛选；「刷新」复用同一份全量结果，
    一次性清理所有已删除任务，避免逐个点击才逐个移除。
    """
    advertiser_id = str(advertiser_id)
    rows = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == advertiser_id,
            ControlTaskMaterialSnapshot.pool_state == "paused",
        )
        .all()
    )
    if not rows:
        return {"removed": 0, "removedTaskIds": []}
    source = get_metrics_source(db)
    # 按计划分组回源（正常每账户一条直播主计划，分组仅为稳健）
    by_plan: dict[str, list[ControlTaskMaterialSnapshot]] = {}
    for row in rows:
        by_plan.setdefault(str(row.plan_id or ""), []).append(row)
    removed: list[str] = []
    skipped_reasons: list[str] = []
    for plan_id, plan_rows in by_plan.items():
        if not plan_id:
            skipped_reasons.append("部分任务缺少计划ID")
            continue
        fetched = source.fetch_control_tasks(
            advertiser_id, plan_id, MARKETING_GOAL, include_inactive=True,
            max_wait=EDIT_OPTIONS_WAIT_BUDGET_SECONDS,
        )
        if fetched.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
            skipped_reasons.append(fetched.get("message") or "平台无响应")
            continue
        data = fetched.get("data") or {}
        if data.get("partial"):
            skipped_reasons.append("未取到完整任务列表")
            continue
        platform_task_ids = {str(item.get("taskId")) for item in (data.get("items") or [])}
        for row in plan_rows:
            if str(row.task_id) not in platform_task_ids:
                row.pool_state = "restored_gone"
                removed.append(str(row.task_id))
    if removed:
        db.commit()
    return {
        "removed": len(removed),
        "removedTaskIds": removed,
        "skippedReason": "；".join(skipped_reasons),
    }


def get_recoverable_tasks(
    db: Session, user: User, advertiser_id: str, refresh: bool = False
) -> dict:
    _ensure_visible(db, user, advertiser_id)
    if not refresh:
        return build_recoverable_tasks(db, advertiser_id)
    # refresh=true：先回源平台清理已删除任务，再返回更新后的池
    refresh_result = refresh_recoverable_pool(db, advertiser_id)
    result = build_recoverable_tasks(db, advertiser_id)
    result["refreshRemoved"] = refresh_result.get("removed", 0)
    result["refreshRemovedTaskIds"] = refresh_result.get("removedTaskIds", [])
    if refresh_result.get("skippedReason"):
        result["refreshSkippedReason"] = refresh_result["skippedReason"]
    return result


def delete_recoverable_task(
    db: Session, user: User, advertiser_id: str, task_id: str, ip: str = ""
) -> dict:
    """只移除本地池记录，不对平台任务做任何操作。"""
    _ensure_visible(db, user, advertiser_id)
    row = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
            ControlTaskMaterialSnapshot.task_id == str(task_id),
            ControlTaskMaterialSnapshot.pool_state == "paused",
        )
        .first()
    )
    if row is None:
        raise ControlTaskEditError("该任务不在可恢复池中", 404)
    _audit(
        db,
        user,
        action="control_task.pool.delete",
        task={"taskId": row.task_id, "name": row.task_name, "status": "DISABLE"},
        detail={
            "advertiserId": str(advertiser_id),
            "adId": row.plan_id,
            "localOnly": True,
            "message": "仅删除本地池记录，平台任务未做任何操作",
        },
        result="success",
        resource_id=str(task_id),
        ip=ip,
    )
    row.pool_state = "deleted_local"
    db.commit()
    return {
        "taskId": str(task_id),
        "removed": True,
        "platformTouched": False,
        "message": "已从可恢复池移除；平台任务未做任何操作",
    }


def restore_recoverable_task(
    db: Session,
    user: User,
    advertiser_id: str,
    ad_id: str,
    task_id: str,
    confirmed: bool,
    ip: str = "",
) -> dict:
    """恢复前实时校验平台状态，再决定是否调用平台恢复。"""
    _ensure_visible(db, user, advertiser_id)
    _ensure_confirmed(confirmed)
    row = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
            ControlTaskMaterialSnapshot.task_id == str(task_id),
            ControlTaskMaterialSnapshot.pool_state == "paused",
        )
        .first()
    )
    if row is None:
        raise ControlTaskEditError("该任务不在可恢复池中", 404)
    ad_id = str(ad_id or row.plan_id or "")
    source = get_metrics_source(db)
    fetched = source.fetch_control_tasks(
        advertiser_id, ad_id, MARKETING_GOAL, include_inactive=True,
        max_wait=EDIT_OPTIONS_WAIT_BUDGET_SECONDS,
    )
    if fetched.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
        raise ControlTaskEditError(
            f"恢复前校验失败：{fetched.get('message') or '平台无响应'}，本地池记录已保留"
        )
    data = fetched.get("data") or {}
    if data.get("partial"):
        # 分页不完整时不能把「没查到」当成「已删除」，保留池记录
        raise ControlTaskEditError("恢复前校验未取到完整任务列表，请稍后重试；本地池记录已保留")
    tasks = {str(item.get("taskId")): item for item in (data.get("items") or [])}
    task = tasks.get(str(task_id))
    if task is None:
        row.pool_state = "restored_gone"
        db.commit()
        _audit(
            db,
            user,
            action="control_task.pool.restore",
            task={"taskId": task_id, "name": row.task_name, "status": "DISABLE"},
            detail={"advertiserId": advertiser_id, "adId": ad_id, "platformStatus": "GONE"},
            result="success",
            resource_id=str(task_id),
            ip=ip,
        )
        return {
            "taskId": str(task_id),
            "removed": True,
            "restored": False,
            "platformTouched": False,
            "message": "该任务在平台已不存在（已结束、已删除或超出近 7 天范围），已移出可恢复池",
        }
    if task.get("status") == "PROCESSING":
        row.pool_state = "restored_elsewhere"
        db.commit()
        _audit(
            db,
            user,
            action="control_task.pool.restore",
            task={**task, "taskId": task_id},
            detail={"advertiserId": advertiser_id, "adId": ad_id, "platformStatus": "PROCESSING"},
            result="success",
            resource_id=str(task_id),
            ip=ip,
        )
        return {
            "taskId": str(task_id),
            "removed": True,
            "restored": False,
            "platformTouched": False,
            "message": "任务已是调控中，无需恢复，已移出可恢复池",
        }
    if task.get("status") != "DISABLE":
        label = STATUS_LABELS.get(task.get("status"), task.get("status") or "不可恢复")
        raise ControlTaskEditError(
            f"任务当前为「{label}」，无法恢复；本地池记录已保留，可点「删除」移除"
        )
    source = get_metrics_source(db)
    result = source.update_control_tasks_status(advertiser_id, [str(task_id)], "ENABLE")
    if result.get("status") != SourceStatus.OK:
        raise _platform_error(result, "恢复失败")
    data = result.get("data") or {}
    errors = data.get("errors") or []
    if errors:
        message = errors[0].get("error_message") if isinstance(errors[0], dict) else "平台返回失败"
        raise ControlTaskEditError(message or "恢复失败")
    before = _task_view(task)
    after = {**before, "status": "PROCESSING", "statusLabel": STATUS_LABELS["PROCESSING"]}
    control_task_reconcile_service.record_local_change(
        db, advertiser_id, ad_id, before, after
    )
    row.pool_state = "restored"
    row.pending_change = ""
    row.pending_at = None
    db.commit()
    # 恢复也是一次状态写：清掉编辑面板/列表缓存，下一屏直接读平台新状态
    live_board_service.invalidate_task_cache(advertiser_id)
    _audit(
        db,
        user,
        action="control_task.pool.restore",
        task={**task, "taskId": task_id},
        detail={
            "advertiserId": advertiser_id,
            "adId": ad_id,
            "before": before,
            "after": after,
            "platform": {
                "code": result.get("code"),
                "message": result.get("message"),
                "requestId": result.get("requestId"),
            },
        },
        result="success",
        resource_id=str(task_id),
        ip=ip,
    )
    return {
        "taskId": str(task_id),
        "removed": True,
        "restored": True,
        "platformTouched": True,
        "task": after,
        "message": "已恢复调控并移出可恢复池",
    }


def get_recoverable_task_platform_status(
    db: Session, user: User, advertiser_id: str, task_id: str, ad_id: str = ""
) -> dict:
    """查询可恢复池内任务在平台的实时状态，供前端点击按钮前校验。

    返回 platformStatus：
    - GONE        平台已不存在该任务（已结束/已删除/超出近 7 天）
    - DISABLE     平台仍为手动暂停（可继续编辑/删除/恢复）
    - PROCESSING  平台已是调控中
    - OTHER       其它不可操作状态（FROZEN / DELETED / OFFLINE_* 等）
    """
    _ensure_visible(db, user, advertiser_id)
    row = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
            ControlTaskMaterialSnapshot.task_id == str(task_id),
            ControlTaskMaterialSnapshot.pool_state == "paused",
        )
        .first()
    )
    if row is None:
        raise ControlTaskEditError("该任务不在可恢复池中", 404)
    ad_id = str(ad_id or row.plan_id or "")
    source = get_metrics_source(db)
    fetched = source.fetch_control_tasks(
        advertiser_id, ad_id, MARKETING_GOAL, include_inactive=True,
        max_wait=EDIT_OPTIONS_WAIT_BUDGET_SECONDS,
    )
    if fetched.get("status") not in (SourceStatus.OK, SourceStatus.EMPTY):
        raise ControlTaskEditError(
            f"查询平台状态失败：{fetched.get('message') or '平台无响应'}，请稍后重试"
        )
    data = fetched.get("data") or {}
    if data.get("partial"):
        raise ControlTaskEditError("未取到完整任务列表，请稍后重试")
    tasks = {str(item.get("taskId")): item for item in (data.get("items") or [])}
    task = tasks.get(str(task_id))
    if task is None:
        return {
            "taskId": str(task_id),
            "platformStatus": "GONE",
            "message": "该任务在平台已不存在（已结束、已删除或超出近 7 天范围）",
        }
    status = task.get("status") or ""
    if status == "DISABLE":
        return {
            "taskId": str(task_id),
            "platformStatus": "DISABLE",
            "message": "任务仍处于手动暂停状态",
        }
    if status == "PROCESSING":
        return {
            "taskId": str(task_id),
            "platformStatus": "PROCESSING",
            "message": "任务已是调控中",
        }
    return {
        "taskId": str(task_id),
        "platformStatus": "OTHER",
        "label": STATUS_LABELS.get(status, status or "未知"),
        "message": f"任务当前为「{STATUS_LABELS.get(status, status or '未知')}」",
    }


SNAPSHOT_RETAIN_DAYS = 30


def paused_task_ids(db: Session, advertiser_id: str) -> set[str]:
    """可恢复池内的任务 ID（与池同口径，纯本地）。"""
    rows = (
        db.query(ControlTaskMaterialSnapshot.task_id)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == str(advertiser_id),
            ControlTaskMaterialSnapshot.pool_state == "paused",
        )
        .all()
    )
    return {str(row[0]) for row in rows if row[0]}


def sync_material_snapshots(
    db: Session, advertiser_id: str, plan_id: str, items: list[dict]
) -> list[str]:
    """落库本次任务素材清单，返回「已从任务里移除」的素材 ID。

    平台不返回素材在任务内的状态，也没有「移除」标记：只能每次拉取时把
    task → material_ids 落库，与历史快照比对。若某素材只出现在旧快照里、
    本次所有任务的素材清单都不再包含它，即判定「已从任务移除」。
    必须只在「近 7 天 + 全部调控中」的全量口径下调用，否则会把暂停/结束任务
    里的素材误判成已移除。

    快照按任务累计并集写入（而不是只存本次清单），这样素材被移出任务后，
    后续每次拉取都能持续命中「已移除」，不会只闪一次就掉回「未追投」。
    """
    advertiser_id = str(advertiser_id)
    plan_id = str(plan_id)
    now = utcnow()
    since = now - timedelta(days=SNAPSHOT_RETAIN_DAYS)
    rows = (
        db.query(ControlTaskMaterialSnapshot)
        .filter(
            ControlTaskMaterialSnapshot.advertiser_id == advertiser_id,
            ControlTaskMaterialSnapshot.plan_id == plan_id,
            ControlTaskMaterialSnapshot.seen_at >= since,
        )
        .all()
    )
    existing = {str(row.task_id): row for row in rows}
    previous: set[str] = set()
    for row in rows:
        try:
            previous.update(str(material) for material in json.loads(row.material_ids or "[]"))
        except (TypeError, ValueError):
            continue

    current: set[str] = set()
    for item in items:
        task_id = str(item.get("taskId") or "")
        if not task_id:
            continue
        material_ids = [str(material) for material in (item.get("materialIds") or []) if str(material)]
        current.update(material_ids)
        status = str(item.get("status") or "")
        row = existing.get(task_id)
        if row is None:
            seen: set[str] = set()
        else:
            try:
                seen = {str(material) for material in json.loads(row.material_ids or "[]")}
            except (TypeError, ValueError):
                seen = set()
        payload = json.dumps(sorted(seen | set(material_ids)), ensure_ascii=False)
        if row is None:
            db.add(
                ControlTaskMaterialSnapshot(
                    advertiser_id=advertiser_id,
                    plan_id=plan_id,
                    task_id=task_id,
                    material_ids=payload,
                    task_status=status,
                    seen_at=now,
                )
            )
        else:
            row.material_ids = payload
            row.task_status = status
            row.seen_at = now

    db.query(ControlTaskMaterialSnapshot).filter(
        ControlTaskMaterialSnapshot.advertiser_id == advertiser_id,
        ControlTaskMaterialSnapshot.plan_id == plan_id,
        ControlTaskMaterialSnapshot.seen_at < since,
    ).delete(synchronize_session=False)
    db.commit()
    return sorted(previous - current)
