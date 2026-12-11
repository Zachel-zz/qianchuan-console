"""飞书群「店铺关键字 + 动作 + 预算 + 时长」指令：解析 + 真实执行。

支持的说法（店铺关键字必填）：
- 一店 任务1 200 4小时      → 按卡片第 1 个调控中任务的素材建放量追投
- 一店 起量 100 3小时       → 一键起量
- 一店 控量 100             → 一键控量（平台固定 0.5 小时，到点自动结束）
- 一店 画面 100 4小时       → 直播间画面追投
- 一店 飞鱼 100 4小时       → 该标签素材放量追投（近三天 ROI 降序取前 10，≤10 全选）

执行边界：
- 只有 FEISHU_OPERATOR_WHITELIST 里的人能执行，其他人只回无权限；
- 执行前先做只读预演（取计划/素材/标签），校验不过不发单；
- 真实建任务在后台线程执行，完成后把结果和任务 ID 回到群里。
控制成本（控本追投）不在飞书实现：需要选定向，参数复杂。
"""
from __future__ import annotations

import re
import threading
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.advertising import Advertiser
from app.schemas import BoostExecuteRequest, LiveSpeedBoostRequest, LiveSpeedControlRequest
from app.services import (
    batch_service,
    boost_service,
    live_board_service,
    live_plan_edit_service,
    live_speed_service,
    material_board_service,
    material_pool_service,
    material_tag_service,
    tag_keyword_service,
)
from app.services.audit_service import write_audit

# 关键词 → 店铺名（用名称片段匹配，避免账户改名后失效）
STORE_KEYWORDS: dict[str, str] = {
    "一店": "开间KEIGAN旗舰店",
    "二店": "开间KEIGAN服饰旗舰店",
    "独束": "独束女装",
    "小花": "Flower says wonderful",
    "男装": "NANS STUDIO男装旗舰店",
}
# 账户正式名与群内叫法不一致的店铺按账户 ID 直连，名称匹配找不到：
# 男装账户在系统里叫「上海桉牧诗实业发展有限公司」，群内叫 NANS STUDIO男装旗舰店。
STORE_ACCOUNT_IDS: dict[str, str] = {"男装": "1772821825448963"}
STORE_ORDER = ("一店", "二店", "独束", "小花", "男装")

_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:小时|h|H)")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_MENTION_RE = re.compile(r"@_user_\d+")


@dataclass
class CommandPlan:
    store_key: str
    store_name: str
    advertiser_id: str
    action: str  # task / boost / control / screen / tag
    budget: float = 0
    duration: float = 0
    task_index: int = 0
    tag_keyword: str = ""
    error: str = ""
    details: dict = field(default_factory=dict)


def parse(text: str) -> CommandPlan | None:
    """解析指令；不是这类指令时返回 None（交给其它意图处理）。

    注意：数字之间必须保留空格再解析，否则「任务1 200 4小时」会被粘成 12004。
    """
    raw = _MENTION_RE.sub(" ", text or "").strip()
    store_match = re.match(r"^(一店|二店|独束|小花|男装)\s*", raw)
    if not store_match:
        return None
    matched_key = store_match.group(1)
    rest = raw[store_match.end():].strip()
    if not rest:
        return None

    plan = CommandPlan(
        store_key=matched_key,
        store_name=STORE_KEYWORDS[matched_key],
        advertiser_id="",
        action="",
    )

    task_match = re.match(r"^任务\s*(\d+)", rest)
    if task_match:
        plan.action = "task"
        plan.task_index = int(task_match.group(1))
        rest = rest[task_match.end():]
    elif rest.startswith("起量"):
        plan.action = "boost"
        rest = rest[2:]
    elif rest.startswith("控量"):
        plan.action = "control"
        rest = rest[2:]
    elif rest.startswith("画面"):
        plan.action = "screen"
        rest = rest[2:]
    else:
        # 标签关键字允许以数字开头（如「899」「18针」），按第一个空格切分
        tag_match = re.match(r"^(\S+)", rest)
        if not tag_match:
            return None
        plan.action = "tag"
        plan.tag_keyword = tag_match.group(1)
        rest = rest[tag_match.end():]

    duration_match = _DURATION_RE.search(rest)
    if duration_match:
        plan.duration = float(duration_match.group(1))
    elif "半小时" in rest:
        plan.duration = 0.5
    elif "30分钟" in rest:
        plan.duration = 0.5
    numbers = _NUMBER_RE.findall(_DURATION_RE.sub("", rest))
    if numbers:
        plan.budget = float(numbers[0])
    return plan


def _resolve_store(plan: CommandPlan, db=None) -> None:
    own = db is None
    db = db or SessionLocal()
    try:
        explicit_id = STORE_ACCOUNT_IDS.get(plan.store_key)
        if explicit_id:
            row = db.scalar(
                select(Advertiser).where(Advertiser.advertiser_id == explicit_id)
            )
            if row is None or row.status != "active":
                plan.error = f"账户 {explicit_id}（{plan.store_name}）不存在或未启用"
                return
            plan.advertiser_id = str(row.advertiser_id)
            # 保留群内叫法：账户正式名（上海桉牧诗实业发展有限公司）对群里没意义
            plan.store_name = STORE_KEYWORDS[plan.store_key]
            return
        rows = db.scalars(select(Advertiser).where(Advertiser.status == "active")).all()
        target = plan.store_name
        for row in rows:
            name = row.name or ""
            if target in name or name in target:
                plan.advertiser_id = str(row.advertiser_id)
                plan.store_name = name
                return
        for row in rows:
            if target[:4] and target[:4] in (row.name or ""):
                plan.advertiser_id = str(row.advertiser_id)
                plan.store_name = row.name or target
                return
        plan.error = f"未找到店铺「{plan.store_name}」对应的投放账户"
    finally:
        if own:
            db.close()


def _tag_last3_rank(db, advertiser_id: str) -> list[dict]:
    payload = material_board_service.get_material_rank(
        db,
        advertiser_id,
        sort="cost",
        limit=500,
        scope="session",
        source_keys={"live_video", "live_screen"},
        period="last3",
    )
    return payload.get("rows") or []


def _tag_materials(db, advertiser_id: str, tag_id: int) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        payload = material_pool_service.live_library_page(
            db, advertiser_id, page=page, page_size=50, tag_id=str(tag_id)
        )
        chunk = payload.get("items") or []
        items.extend(chunk)
        if len(items) >= int(payload.get("total") or 0) or not chunk:
            break
        page += 1
    return items


def _match_tag(tags: list[dict], store_key: str, keyword: str) -> tuple[dict | None, list[str]]:
    """先按导入的关键字映射匹配；没命中再按标签名精确/包含匹配。

    返回 (命中的标签, 候选标签名列表)；候选非空表示命中多个、需要用户说具体名字。
    """
    mapped = tag_keyword_service.lookup(store_key, keyword, tags)
    if mapped is not None:
        return mapped, []
    exact = [item for item in tags if (item.get("name") or "") == keyword]
    if exact:
        return exact[0], []
    partial = [item for item in tags if keyword in (item.get("name") or "")]
    if len(partial) > 1:
        return None, [str(item.get("name") or "") for item in partial]
    if partial:
        return partial[0], []
    # 既非精确也不是包含关系时，用共同前缀（≥3 字）给候选提示。
    # 不自动替用户选：名字相近可能是不同商品（如「星闪蓝牛仔裤」vs「星闪蓝七分裤」）。
    fuzzy: list[tuple[int, str]] = []
    for item in tags:
        name = str(item.get("name") or "")
        prefix = 0
        for left, right in zip(keyword, name):
            if left != right:
                break
            prefix += 1
        if prefix >= 3:
            fuzzy.append((prefix, name))
    if fuzzy:
        fuzzy.sort(key=lambda pair: (-pair[0], pair[1]))
        names: list[str] = []
        for _, name in fuzzy:
            if name not in names:
                names.append(name)
        return None, names[:5]
    return None, []


def dry_run(plan: CommandPlan) -> CommandPlan:
    """补齐店铺、素材数量等信息；只读，不创建任何任务。"""
    db = SessionLocal()
    try:
        _resolve_store(plan, db)
        if plan.error:
            return plan
        advertiser_id = plan.advertiser_id

        if plan.action == "task":
            detail = live_board_service.build_control_tasks(db, advertiser_id)
            items = detail.get("items") or []
            if plan.task_index < 1 or plan.task_index > len(items):
                plan.error = f"该店铺当前有 {len(items)} 个调控中任务，找不到第 {plan.task_index} 个"
                return plan
            task = items[plan.task_index - 1]
            materials = task.get("materials") or []
            material_ids = [
                str(item.get("materialId")) for item in materials if item.get("materialId")
            ]
            count = len(material_ids) if material_ids else int(task.get("materialCount") or 0)
            plan.details = {
                "taskId": task.get("taskId"),
                "taskName": task.get("name"),
                "planId": str(detail.get("planId") or task.get("planId") or ""),
                "materialIds": material_ids,
                "materialCount": count,
            }
            if not plan.details["planId"]:
                plan.details["planId"] = _live_plan_id(db, advertiser_id)
        elif plan.action == "screen":
            plan_id = _live_plan_id(db, advertiser_id)
            material_id = live_board_service.plan_screen_material_id(db, advertiser_id, plan_id) if plan_id else ""
            plan.details = {
                "planId": plan_id,
                "screenMaterialId": material_id,
                "materialIds": [],
                "materialCount": 1,
            }
        elif plan.action == "boost":
            plan.details = {"planId": _live_plan_id(db, advertiser_id), "materialCount": 0}
        elif plan.action == "control":
            plan.duration = 0.5
            plan.details = {"planId": _live_plan_id(db, advertiser_id), "materialCount": 0}
        elif plan.action == "tag":
            tags = material_tag_service.list_tags(db, advertiser_id)
            keyword = plan.tag_keyword
            tag, candidates = _match_tag(tags, plan.store_key, keyword)
            if tag is None and not candidates and tag_keyword_service.refresh_online(db, plan.store_key):
                # 缓存里查不到：重读在线表格对应 sheet 再判断一次（失败回落本地 xlsx）
                tags = material_tag_service.list_tags(db, advertiser_id)
                tag, candidates = _match_tag(tags, plan.store_key, keyword)
            if candidates:
                # 命中多个标签时不替用户挑，列出候选等具体标签名
                plan.details = {"tagCandidates": candidates}
                return plan
            if tag is None:
                plan.error = f"店铺「{plan.store_name}」下没有匹配「{keyword}」的标签"
                return plan
            materials = _tag_materials(db, advertiser_id, int(tag["id"]))
            rank = _tag_last3_rank(db, advertiser_id)
            roi_map = {str(row.get("materialId")): float(row.get("roi") or 0) for row in rank}
            ranked = sorted(
                materials,
                key=lambda item: roi_map.get(str(item.get("materialId")), -1),
                reverse=True,
            )
            selected = ranked[:10]
            plan.details = {
                "planId": _live_plan_id(db, advertiser_id),
                "tagId": tag["id"],
                "tagName": tag.get("name"),
                "tagMaterialCount": len(ranked),
                "selected": len(selected),
                "materialIds": [
                    str(item.get("materialId")) for item in selected if item.get("materialId")
                ],
            }
        if plan.action in ("task", "screen", "tag", "boost", "control") and not plan.details.get("planId"):
            plan.error = "未取到直播主计划 ID（店铺可能未开播或计划未同步），请稍后重试"
    finally:
        db.close()
    return plan


def _find_room(db, advertiser_id: str) -> dict | None:
    board = live_board_service.build_board(db, [advertiser_id], "cost", 5)
    rooms = board.get("rooms") or []
    return rooms[0] if rooms else None


def _live_plan_id(db, advertiser_id: str) -> str:
    """取当前直播主计划 ID，三级兜底，避免某一处状态/缓存不同步就判成未开播。

    1) 大屏在播房间（在播状态与计划绑定同源）；
    2) 账户表里记录的 delivery_plan_id（状态同步会写）；
    3) 实时拉直播计划列表，取投放中的那条。
    """
    room = _find_room(db, advertiser_id)
    plan_id = str((room or {}).get("planId") or "")
    if plan_id:
        return plan_id
    account = db.scalar(select(Advertiser).where(Advertiser.advertiser_id == str(advertiser_id)))
    plan_id = str(getattr(account, "delivery_plan_id", "") or "")
    if plan_id:
        return plan_id
    try:
        plans, _ = live_plan_edit_service.load_plans(db, advertiser_id)
    except Exception:
        return ""
    for plan in plans:
        if plan.get("status") == "DELIVERY_OK":
            return str(plan.get("planId") or "")
    return str((plans[0].get("planId") if plans else "") or "")


def _validate(plan: CommandPlan) -> None:
    if plan.error:
        return
    if plan.action in ("task", "screen", "tag", "boost") and not plan.duration:
        plan.error = "缺少时长，例如「4小时」"
        return
    if plan.action in ("task", "screen", "tag", "boost", "control") and not plan.budget:
        plan.error = "缺少预算，例如「200」"
        return
    if plan.budget < 100:
        plan.error = "预算不能低于 100 元"
        return
    if plan.duration and plan.duration > 24:
        plan.error = "时长不能超过 24 小时"


_ACTION_LABELS = {
    "task": "放量追投（按卡片任务素材）",
    "boost": "一键起量",
    "control": "一键控量",
    "screen": "直播间画面追投",
    "tag": "放量追投（按标签素材）",
}


def format_reply(plan: CommandPlan) -> str:
    head = f"店铺：{plan.store_name}（{plan.store_key}）"
    candidates = plan.details.get("tagCandidates") or []
    if candidates:
        return f"{head}\n目前关键字包含 {'、'.join(candidates)}，请输入具体标签名"
    if plan.error:
        return f"❌ {head}\n{plan.error}"
    lines = [head, f"动作：{_ACTION_LABELS.get(plan.action, plan.action)}"]
    if plan.action == "task":
        detail = plan.details
        lines.append(f"任务：第 {plan.task_index} 个 · {detail.get('taskName') or detail.get('taskId')}")
        lines.append(f"预算：¥{plan.budget:.2f} ｜ 时长：{plan.duration:g} 小时")
        lines.append(f"素材：{detail.get('materialCount', 0)} 个（将按该任务现有素材建放量追投）")
    elif plan.action == "tag":
        detail = plan.details
        lines.append(f"标签：{detail.get('tagName')}（匹配「{plan.tag_keyword}」）")
        lines.append(f"预算：¥{plan.budget:.2f} ｜ 时长：{plan.duration:g} 小时")
        lines.append(
            f"素材：标签下 {detail.get('tagMaterialCount', 0)} 个，按近三天 ROI 降序取前 10 → 本次选中 {detail.get('selected', 0)} 个"
        )
    elif plan.action == "screen":
        lines.append(f"预算：¥{plan.budget:.2f} ｜ 时长：{plan.duration:g} 小时")
        lines.append(f"素材：直播间画面 1 个（{plan.details.get('screenMaterialId') or '取当前直播计划画面'}）")
    elif plan.action == "control":
        lines.append(f"预算：¥{plan.budget:.2f} ｜ 时长：固定 30 分钟，到点自动结束")
    else:
        lines.append(f"预算：¥{plan.budget:.2f} ｜ 时长：{plan.duration:g} 小时")
        lines.append(f"计划：{plan.details.get('planId') or '当前在投直播计划'}")
    return "\n".join(lines)


def format_submitted(plan: CommandPlan) -> str:
    label = _ACTION_LABELS.get(plan.action, plan.action)
    if plan.action == "control":
        params = f"预算 ¥{plan.budget:.2f} ｜ 时长固定 30 分钟（到点自动结束）"
    elif plan.action == "tag":
        params = (
            f"预算 ¥{plan.budget:.2f} ｜ 时长 {plan.duration:g} 小时"
            f" ｜ 标签 {plan.details.get('tagName')}（选中 {plan.details.get('selected', 0)} 个素材）"
        )
    else:
        params = f"预算 ¥{plan.budget:.2f} ｜ 时长 {plan.duration:g} 小时"
    return (
        f"⏳ 已受理，正在调用千川创建…\n"
        f"店铺：{plan.store_name}（{plan.store_key}）\n"
        f"动作：{label}\n{params}\n"
        "结果和任务 ID 会随后发到群里。"
    )


def handle_text(
    text: str,
    operator_open_id: str = "",
    operator_name: str = "",
    on_done=None,
) -> str | None:
    """飞书消息入口：命中追投指令时校验白名单、预演并异步执行。

    on_done(text) 用于执行完成后把结果发回群里；不传则只执行不回执。
    """
    plan = parse(text)
    if plan is None:
        return None
    if not operator_name:
        tail = operator_open_id[-6:] if operator_open_id else "空"
        return f"⚠️ 无权限：追投指令仅白名单成员可用（识别到 {tail}）"
    plan = dry_run(plan)
    _validate(plan)
    if plan.error or plan.details.get("tagCandidates"):
        return format_reply(plan)
    threading.Thread(
        target=_run_execution,
        args=(plan, operator_open_id, operator_name, on_done),
        name="feishu-command-exec",
        daemon=True,
    ).start()
    return format_submitted(plan)


def _run_execution(plan: CommandPlan, operator_open_id: str, operator_name: str, on_done) -> None:
    db = SessionLocal()
    text = ""
    ok = False
    task_ids: list[str] = []
    try:
        actor = _bot_actor(db)
        text, ok, task_ids = _execute(db, plan, actor, operator_name)
    except live_speed_service.LiveSpeedError as exc:
        text = f"❌ {_ACTION_LABELS.get(plan.action, plan.action)}失败：{exc.message}"
    except batch_service.BatchError as exc:
        text = f"❌ {_ACTION_LABELS.get(plan.action, plan.action)}失败：{exc.message}"
    except Exception as exc:  # noqa: BLE001 - 群回执要给出明确原因
        text = f"❌ {_ACTION_LABELS.get(plan.action, plan.action)}失败：{type(exc).__name__}: {exc}"[:300]
    finally:
        try:
            write_audit(
                db,
                _bot_actor(db),
                action="feishu.command.execute",
                resource_type="advertiser",
                resource_id=plan.advertiser_id,
                detail={
                    "operatorOpenId": operator_open_id,
                    "operatorName": operator_name,
                    "storeKey": plan.store_key,
                    "action": plan.action,
                    "budget": plan.budget,
                    "duration": plan.duration,
                    "taskIndex": plan.task_index,
                    "tagKeyword": plan.tag_keyword,
                    "details": plan.details,
                    "taskIds": task_ids,
                    "result": "success" if ok else "failed",
                },
                result="success" if ok else "failed",
                ip="feishu",
            )
        except Exception:
            pass
        db.close()
    if on_done:
        on_done(text + f"\n操作人：{operator_name}")


def _bot_actor(db):
    from app.services.feishu_bot_service import _bot_actor as bot_actor

    return bot_actor(db)


def _execute(db, plan: CommandPlan, actor, operator_name: str) -> tuple[str, bool, list[str]]:
    """真实执行：返回 (回执文案, 是否成功, 任务ID列表)。"""
    if plan.action == "boost":
        request = LiveSpeedBoostRequest(
            advertiserId=plan.advertiser_id,
            planId=plan.details.get("planId") or "",
            budget=plan.budget,
            duration=plan.duration,
            # 唯一后缀由 create_boost 统一追加，这里只给可读主体
            name=f"飞书-{plan.store_key}-起量-{plan.budget:g}-{plan.duration:g}h",
            confirmed=True,
        )
        running = live_speed_service.running_boost(
            db, plan.advertiser_id, plan.details.get("planId") or ""
        )
        if running.get("running") and running.get("taskId"):
            # 已有起量任务：按网站「提交已有任务序列」的逻辑改预算 / 时长，不新建
            result = live_speed_service.update_boost(db, actor, request, ip="feishu", running=running)
            old_budget = float(result.get("previousBudget") or 0)
            old_duration = float(result.get("previousDurationHours") or 0)
            task_id = str(result.get("taskId") or "")
            if result.get("changed"):
                text = (
                    f"✅ 已更新起量任务 {task_id}\n"
                    f"店铺：{plan.store_name}（{plan.store_key}）\n"
                    f"预算：¥{old_budget:.2f} → ¥{float(result['budget']):.2f}\n"
                    f"时长：{old_duration:g} → {float(result['durationHours']):g} 小时（按任务总时长覆盖）"
                )
            else:
                text = (
                    f"ℹ️ 起量任务 {task_id} 的预算和时长没有变化\n"
                    f"店铺：{plan.store_name}（{plan.store_key}）\n"
                    f"预算：¥{old_budget:.2f} ｜ 时长：{old_duration:g} 小时"
                )
            return text, True, [task_id] if task_id else []
        result = live_speed_service.create_boost(db, actor, request, ip="feishu")
        task_id = str(result.get("taskId") or "")
        text = (
            f"✅ 一键起量已创建\n"
            f"店铺：{plan.store_name}（{plan.store_key}）\n"
            f"预算：¥{plan.budget:.2f} ｜ 时长：{plan.duration:g} 小时\n"
            f"任务ID：{task_id or '平台未返回，请在调控任务列表回查'}"
        )
        return text, True, [task_id] if task_id else []

    if plan.action == "control":
        request = LiveSpeedControlRequest(
            advertiserId=plan.advertiser_id,
            planId=plan.details.get("planId") or "",
            budget=plan.budget,
            confirmed=True,
        )
        result = live_speed_service.create_control(db, actor, request, ip="feishu")
        task_id = str(result.get("taskId") or "")
        text = (
            f"✅ 一键控量已创建\n"
            f"店铺：{plan.store_name}（{plan.store_key}）\n"
            f"预算：¥{plan.budget:.2f} ｜ 时长：固定 30 分钟，到点自动结束\n"
            f"任务ID：{task_id or '平台未返回（控量无查询接口，以到点结束为准）'}"
        )
        return text, True, [task_id] if task_id else []

    target_type = "live_screen" if plan.action == "screen" else "video"
    label = _ACTION_LABELS.get(plan.action, plan.action)
    suffix = plan.tag_keyword if plan.action == "tag" else (
        f"任务{plan.task_index}" if plan.action == "task" else "画面"
    )
    payload = BoostExecuteRequest(
        advertiserId=plan.advertiser_id,
        planId=plan.details.get("planId") or "",
        materialIds=plan.details.get("materialIds") or [],
        mode="scale",
        budget=plan.budget,
        duration=plan.duration,
        controlType="live_boost",
        targetType=target_type,
        roomMaterialId=plan.details.get("screenMaterialId") or "",
        namePrefix=f"飞书-{plan.store_key}-{suffix}",
        confirmed=True,
        requestId=f"feishu-{uuid.uuid4().hex[:24]}",
    )
    job, _created = boost_service.create_job(db, actor, payload, False, ip="feishu")
    job_id = job.id
    batch_service.run_job(job_id)
    db.expire_all()
    job = db.get(type(job), job_id)
    items = list(job.items) if job is not None else []
    task_ids = [
        str(item.result_id) for item in items if item.status == "success" and item.result_id
    ]
    failed = [item for item in items if item.status != "success"]
    lines = [
        f"{'✅' if not failed else '⚠️'} {label}已提交",
        f"店铺：{plan.store_name}（{plan.store_key}）",
        f"预算：¥{plan.budget:.2f} ｜ 时长：{plan.duration:g} 小时",
    ]
    if plan.action == "tag":
        lines.append(f"标签：{plan.details.get('tagName')}（{len(plan.details.get('materialIds') or [])} 个素材）")
    if plan.action == "screen":
        lines.append(f"素材：直播间画面 {plan.details.get('screenMaterialId') or ''}")
    if task_ids:
        lines.append(f"任务ID：{'、'.join(task_ids)}")
    elif not failed:
        lines.append("任务ID：平台未返回，请在调控任务列表回查")
    if failed:
        lines.append("失败原因：" + "；".join(str(item.message or "未知错误") for item in failed)[:300])
    return "\n".join(lines), not failed, task_ids
