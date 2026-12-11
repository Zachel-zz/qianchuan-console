"""飞书群机器人。

作用：在飞书群里 @机器人 说「查看当前直播间数据」，机器人回一张直播间汇总卡片。
链路：飞书长连接（WebSocket，无需公网地址）→ 事件入队 → 后台线程调现有
live_board_service → 发交互卡片。

写操作边界：
- 卡片任务行的「暂停 / 结束」按钮走 card.action 回调，只有
  FEISHU_OPERATOR_WHITELIST 里的 open_id 能执行；白名单外只回无权限 toast。
- 同一按钮需在 30 秒内点第二次才真正执行（二次确认）；执行后写操作审计
  （含操作人 open_id / 姓名），并回执到群。
- 控本追投平台不支持结束，卡片上不渲染「结束」按钮。

消息边界：
- 只处理群聊里 @机器人 的文字消息；@ 过滤依赖应用权限
  im:message.group_at_msg:readonly（未申请群全部消息权限）。
- 语音/图片等非文字消息只回提示。

线程模型：
- ws 线程：跑 lark-oapi 的长连接客户端，只做去重/白名单校验/入队，毫秒级
  返回，保证飞书 3 秒内收到 ack；业务失败不会触发飞书重推。
- worker 线程：串行处理队列里的指令和卡片操作，查数据、发卡片、调千川。
- 单实例锁：backend/data/feishu_bot.lock 文件锁，避免多个后端进程重复消费。
  注意 lark-cli 用的是另一个应用（App ID 不同），不会抢本应用的事件。
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from app.core.config import BACKEND_DIR, settings
from app.db.session import SessionLocal
from app.services import feishu_command_service, live_board_service

logger = logging.getLogger(__name__)

# 支持的说法：命中任意一条即可；都是只读查询，不会产生写操作
_COMMAND_ALIASES = (
    "查看当前直播间数据",
    "当前直播间数据",
    "直播间数据",
    "直播大屏",
    "直播盯盘",
    "直播数据",
    "直播间情况",
    "看一下直播间",
    "看看直播间",
)
# 兜底：同时出现「直播」和这些词也算查询意图
_COMMAND_KEYWORDS = ("数据", "情况", "大屏", "盯盘")
# 更宽的模糊命中：@机器人 后只要出现这些词就认为是在查直播间
_LIVE_INTENT_WORDS = ("直播间", "直播数据", "直播大屏", "直播盯盘", "直播情况", "查直播", "看直播", "在播")
# 写操作词优先于查询：命中这些词时不当成查数据，避免和暂停/结束/建任务抢
_WRITE_INTENT_WORDS = (
    "暂停", "结束", "恢复", "开启", "关闭", "创建", "新建", "建任务",
    "改预算", "调整预算", "加预算", "删除",
)

_MENTION_PATTERN = re.compile(r"@_user_\d+")
_SEEN_TTL_SECONDS = 600
_SEEN_MAX = 2000

# 飞书卡片 JSON 上限 30KB、单卡元素数也有上限；超限就按直播间拆成多条卡片，任务不截断
CARD_MAX_BYTES = 28000
CARD_MAX_ELEMENTS = 40
# 任务块第 2、3 行的缩进：全角空格不会被飞书 markdown 折叠掉
TASK_INDENT = "\u3000"

# 卡片按钮：先点一次记状态，30 秒内再点一次才真正调千川（二次确认）
CONFIRM_TTL_SECONDS = 30
ACTION_LABELS = {"pause": "暂停", "end": "结束"}
_pending_actions: dict[tuple[str, str, str], float] = {}
_pending_lock = threading.Lock()
_card2_cache = None

_lock = threading.Lock()
_started = False
_stop = threading.Event()
_worker: threading.Thread | None = None
_ws_thread: threading.Thread | None = None
_queue: "queue.Queue[dict]" = queue.Queue(maxsize=200)
_lock_handle = None
_api_client = None
_api_client_lock = threading.Lock()

_seen: dict[str, float] = {}
_seen_lock = threading.Lock()

_state: dict = {
    "running": False,
    "lastEventAt": None,
    "lastMessageAt": None,
    "events": 0,   # 通过过滤、已入队的消息
    "ignored": 0,  # 去重 / 非群聊 / 非用户 / 白名单外
    "replies": 0,  # 成功发出的消息或卡片
    "cards": 0,    # 收到的卡片按钮回调
    "actions": 0,  # 白名单用户确认后成功执行的暂停/结束
    "errors": 0,
    "lastError": None,
}


# ---------------- 对外入口 ----------------


def start() -> dict:
    """启动长连接（幂等）。凭证缺失、开关关闭、锁被占用时只记日志，不影响后端启动。"""
    global _started, _worker, _ws_thread
    with _lock:
        if _started:
            return {"started": False, "reason": "already running"}
        if not settings.feishu_bot_enabled:
            return {"started": False, "reason": "FEISHU_BOT_ENABLED=false"}
        if not settings.feishu_app_id or not settings.feishu_app_secret:
            reason = "缺少 FEISHU_APP_ID / FEISHU_APP_SECRET，飞书机器人未启动"
            logger.warning(reason)
            _state["lastError"] = reason
            return {"started": False, "reason": reason}
        if not _acquire_instance_lock():
            reason = "飞书长连接锁被其他进程占用（单实例），本进程跳过"
            logger.warning(reason)
            _state["lastError"] = reason
            return {"started": False, "reason": reason}

        _stop.clear()
        _worker = threading.Thread(
            target=_worker_loop, name="feishu-bot-worker", daemon=True
        )
        _worker.start()
        _ws_thread = threading.Thread(target=_ws_loop, name="feishu-bot-ws", daemon=True)
        _ws_thread.start()
        _started = True
        logger.info(
            "飞书机器人已启动：app_id=%s，群白名单 %s 个",
            _mask(settings.feishu_app_id),
            len(settings.feishu_chat_whitelist),
        )
        return {"started": True, "whitelistChatCount": len(settings.feishu_chat_whitelist)}


def stop() -> None:
    """后端退出时释放锁。ws 线程是 daemon，随进程结束。"""
    global _started, _lock_handle
    _stop.set()
    _started = False
    if _lock_handle is None:
        return
    try:
        if os.name == "nt":
            import msvcrt

            _lock_handle.seek(0)
            msvcrt.locking(_lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    try:
        _lock_handle.close()
    except OSError:
        pass
    _lock_handle = None


def snapshot() -> dict:
    """连接状态，供 /system/meta/feishu-bot 直接查看，不需要翻日志。"""
    return {
        "enabled": settings.feishu_bot_enabled,
        "configured": bool(settings.feishu_app_id and settings.feishu_app_secret),
        "started": _started,
        "running": _state["running"],
        "lockHeld": _lock_handle is not None,
        "whitelistChatCount": len(settings.feishu_chat_whitelist),
        "operatorCount": len(settings.feishu_operators),
        "events": _state["events"],
        "ignored": _state["ignored"],
        "replies": _state["replies"],
        "cards": _state["cards"],
        "actions": _state["actions"],
        "errors": _state["errors"],
        "lastEventAt": _state["lastEventAt"],
        "lastMessageAt": _state["lastMessageAt"],
        "lastError": _state["lastError"],
    }


# ---------------- 长连接线程 ----------------


def _ws_loop() -> None:
    """在当前线程 import 并启动 lark-oapi 长连接。

    lark-oapi 在模块导入时创建全局 event loop，并把它绑定到导入线程；
    所以必须在 ws 线程里 import，否则 run_until_complete 会跨线程使用主线程的 loop。
    """
    try:
        import lark_oapi as lark

        handler = (
            lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(_on_message_event)
            .register_p2_card_action_trigger(_on_card_action)
            .build()
        )
        client = lark.ws.Client(
            settings.feishu_app_id,
            settings.feishu_app_secret,
            event_handler=handler,
            log_level=lark.LogLevel.WARNING,
        )
        _state["running"] = True
        logger.info("飞书长连接客户端已创建，等待 im.message.receive_v1 / card.action.trigger")
        client.start()  # 阻塞，内部自动重连
    except Exception as exc:
        _state["running"] = False
        _state["errors"] += 1
        _state["lastError"] = f"{type(exc).__name__}: {exc}"[:300]
        logger.error("飞书长连接启动失败（检查 App ID / Secret / 事件订阅方式）: %s", exc)


def _on_message_event(data) -> None:
    """事件回调：只做过滤 + 去重 + 入队，毫秒级返回，保证 3 秒内 ack。"""
    try:
        event = getattr(data, "event", None)
        message = getattr(event, "message", None)
        sender = getattr(event, "sender", None)
        if message is None:
            return
        _state["lastEventAt"] = _now()

        message_id = message.message_id or ""
        if not _remember(message_id):
            _state["ignored"] += 1
            return

        sender_type = getattr(sender, "sender_type", "") or ""
        if sender_type and sender_type != "user":
            _state["ignored"] += 1
            return

        chat_id = message.chat_id or ""
        if (message.chat_type or "") != "group":
            _state["ignored"] += 1
            return
        if not _chat_allowed(chat_id):
            _state["ignored"] += 1
            logger.info("飞书群不在白名单，忽略：%s", chat_id)
            return

        job = {
            "type": "message",
            "chat_id": chat_id,
            "message_id": message_id,
            "message_type": message.message_type or "",
            "text": _extract_text(message),
            "sender_open_id": getattr(getattr(sender, "sender_id", None), "open_id", "") or "",
        }
        try:
            _queue.put_nowait(job)
        except queue.Full:
            _state["errors"] += 1
            _state["lastError"] = "指令队列已满，本条消息丢弃"
            logger.warning("飞书指令队列已满，丢弃 message_id=%s", message_id)
            return
        _state["events"] += 1
        _state["lastMessageAt"] = _now()
    except Exception:
        _state["errors"] += 1
        logger.exception("飞书消息事件处理失败")


def _on_card_action(data):
    """卡片按钮回调：白名单校验 + 二次点击确认，确认后入队执行（毫秒级返回）。"""
    try:
        _state["cards"] += 1
        _state["lastEventAt"] = _now()
        event = getattr(data, "event", None)
        operator_obj = getattr(event, "operator", None)
        operator = getattr(operator_obj, "open_id", "") or ""
        action = getattr(event, "action", None)
        value = getattr(action, "value", None) or {}
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = {}
        act = str(value.get("action") or "").lower()
        logger.info(
            "卡片操作：action=%s open_id=%s user_id=%s union_id=%s tenant_key=%s advertiserId=%s taskId=%s",
            act,
            operator,
            getattr(operator_obj, "user_id", "") or "",
            getattr(operator_obj, "union_id", "") or "",
            getattr(operator_obj, "tenant_key", "") or "",
            value.get("advertiserId"),
            value.get("taskId"),
        )
        if act not in ACTION_LABELS:
            return _toast("info", "未识别的操作")

        operator_name = settings.feishu_operators.get(operator)
        if not operator_name:
            _state["ignored"] += 1
            logger.info(
                "飞书卡片操作被拒绝：open_id=%s 不在白名单（名单 %d 人：%s）",
                operator,
                len(settings.feishu_operators),
                list(settings.feishu_operators),
            )
            tail = operator[-6:] if operator else "空"
            return _toast("error", f"无权限：仅白名单成员可以操作（识别到 {tail}）")

        if act == "end" and value.get("custom"):
            return _toast("error", "控本追投任务平台不支持结束，请使用暂停")

        task_id = str(value.get("taskId") or "")
        if not task_id:
            return _toast("error", "缺少任务 ID，请刷新卡片后重试")
        if not _take_confirm(operator, task_id, act):
            return _toast(
                "info",
                f"再点一次「{ACTION_LABELS[act]}」确认：将{ACTION_LABELS[act]}任务 {task_id}（30 秒内有效）",
            )

        context = getattr(event, "context", None)
        job = {
            "type": "card_action",
            "chat_id": getattr(context, "open_chat_id", "") or "",
            "operator": operator,
            "operator_name": operator_name,
            "value": value,
        }
        try:
            _queue.put_nowait(job)
        except queue.Full:
            _state["errors"] += 1
            return _toast("error", "操作队列已满，请稍后重试")
        logger.info(
            "飞书卡片操作已受理：%s(%s) %s 任务 %s",
            operator_name, operator, act, task_id,
        )
        return _toast("info", f"已提交：正在{ACTION_LABELS[act]}任务 {task_id}，结果稍后在本群回执")
    except Exception:
        _state["errors"] += 1
        logger.exception("飞书卡片回调处理失败")
        return _toast("error", "处理失败，请稍后再试")


def _toast(toast_type: str, content: str) -> dict:
    return {"toast": {"type": toast_type, "content": content}}


def _take_confirm(operator: str, task_id: str, action: str) -> bool:
    """首次点击返回 False（只记录），同一人 30 秒内再点同一按钮返回 True。"""
    now = time.time()
    key = (operator, task_id, action)
    with _pending_lock:
        for stale in [k for k, ts in _pending_actions.items() if now - ts > CONFIRM_TTL_SECONDS]:
            _pending_actions.pop(stale, None)
        ts = _pending_actions.get(key)
        if ts is not None:
            _pending_actions.pop(key, None)
            return True
        _pending_actions[key] = now
        return False


def _run_task_action(job: dict) -> None:
    """工作线程里真正调用千川改状态，并写操作审计、回执到群。"""
    from app.schemas import ControlTaskStatusRequest
    from app.services import control_task_edit_service, live_board_service
    from app.services.audit_service import write_audit

    value = job.get("value") or {}
    act = str(value.get("action") or "")
    opt_type = "PAUSE" if act == "pause" else "DISABLE"
    label = ACTION_LABELS.get(act, act)
    task_id = str(value.get("taskId") or "")
    advertiser_id = str(value.get("advertiserId") or "")
    operator = job.get("operator") or ""
    operator_name = job.get("operator_name") or ""

    db = SessionLocal()
    ok = False
    message = ""
    if not advertiser_id:
        message = "卡片里缺少账户 ID，请刷新卡片后重试"
        db.close()
        if job.get("chat_id"):
            _send_text(job["chat_id"], f"❌ {label}任务 {task_id}：{message}")
        return
    try:
        actor = _bot_actor(db)
        req = ControlTaskStatusRequest(
            advertiserId=advertiser_id,
            adId=str(value.get("adId") or ""),
            taskIds=[task_id],
            optType=opt_type,
            confirmed=True,
        )
        result = control_task_edit_service.update_status(db, actor, req, ip="feishu")
        live_board_service.invalidate_task_cache(advertiser_id)
        ok = True
        message = str(result.get("message") or "已生效")
    except control_task_edit_service.ControlTaskEditError as exc:
        message = exc.message
    except Exception as exc:  # 平台异常也要给群里一个明确回执
        _state["errors"] += 1
        message = f"{type(exc).__name__}: {exc}"[:120]
        logger.exception("飞书卡片操作执行失败")
    try:
        write_audit(
            db,
            _bot_actor(db),
            action=f"feishu.control_task.status.{act}",
            resource_type="control_task",
            resource_id=task_id,
            detail={
                "operatorOpenId": operator,
                "operatorName": operator_name,
                "advertiserId": advertiser_id,
                "adId": value.get("adId"),
                "taskName": value.get("name"),
                "optType": opt_type,
                "via": "feishu_card",
                "result": "success" if ok else "failed",
                "message": message,
            },
            result="success" if ok else "failed",
            ip="feishu",
        )
    except Exception:
        logger.exception("飞书写入操作审计失败")
    finally:
        db.close()

    _state["actions"] = _state.get("actions", 0) + (1 if ok else 0)
    prefix = "✅" if ok else "❌"
    text = f"{prefix} {label}任务 {task_id}：{message}\n操作人：{operator_name}（飞书卡片）"
    if job.get("chat_id"):
        _send_text(job["chat_id"], text)


def _bot_actor(db):
    """飞书操作使用的审计账号：没有就建一个随机密码、不可登录的服务账号。"""
    from app.core.security import hash_password
    from app.models.rbac import Role, User

    actor = db.query(User).filter(User.username == "feishu_bot").first()
    if actor is not None:
        return actor
    role = db.query(Role).filter(Role.code == "buyer").first()
    if role is None:
        role = db.query(Role).filter(Role.code == "admin").first()
    if role is None:
        raise RuntimeError("缺少可用的系统角色，飞书操作无法执行")
    actor = User(
        username="feishu_bot",
        name="飞书机器人",
        password_hash=hash_password(os.urandom(18).hex()),
        role_id=role.id,
        data_scope="all",
        status="active",
        must_change_password=False,
    )
    db.add(actor)
    db.commit()
    db.refresh(actor)
    logger.info("已创建飞书操作审计账号 feishu_bot（role=%s）", role.code)
    return actor


# ---------------- 业务线程 ----------------


def _worker_loop() -> None:
    while not _stop.is_set():
        try:
            job = _queue.get(timeout=1)
        except queue.Empty:
            continue
        try:
            _handle_job(job)
        except Exception as exc:
            _state["errors"] += 1
            _state["lastError"] = f"{type(exc).__name__}: {exc}"[:300]
            logger.exception("飞书指令处理失败")
        finally:
            _queue.task_done()


def _handle_job(job: dict) -> None:
    if job.get("type") == "card_action":
        _run_task_action(job)
        return
    chat_id = job["chat_id"]
    if job["message_type"] != "text" or not job["text"]:
        _send_text(chat_id, "当前只支持文字指令。试试：@机器人 查看当前直播间数据")
        return
    operator = job.get("sender_open_id") or ""
    operator_name = settings.feishu_operators.get(operator, "")
    reply = feishu_command_service.handle_text(
        job["text"],
        operator,
        operator_name,
        on_done=lambda text: _send_text(chat_id, text),
    )
    if reply:
        _send_text(chat_id, reply)
        return
    if _is_write_intent(job["text"]):
        _send_text(
            chat_id,
            "暂停 / 结束 / 改预算请在直播间卡片对应任务的按钮上操作，文字指令目前只支持查询。",
        )
        return
    if _match_live_board(job["text"]):
        _reply_live_board(chat_id)
        return
    _send_text(
        chat_id,
        "没听懂这句。当前支持：查看当前直播间数据（例：@机器人 查看当前直播间数据）",
    )


def _reply_live_board(chat_id: str) -> None:
    db = SessionLocal()
    try:
        board = live_board_service.build_board(db, None, "cost", live_board_service.DEFAULT_MATERIAL_LIMIT)
    finally:
        db.close()
    base_rooms = board.get("rooms") or []
    task_map = _load_task_details(base_rooms)
    # 排序：调控中任务数从多到少（0 个的自然排在最后），任务数相同再按本场消耗降序
    rooms = sorted(
        base_rooms,
        key=lambda room: (_task_count(room, task_map), room.get("sessionCost") or 0),
        reverse=True,
    )
    # 头像：抖音头像要先经飞书上传换 img_key，卡片 2.0 的 img 只认 img_key。
    avatar_keys: dict[str, str] = {}
    for room in rooms:
        advertiser_id = str(room.get("advertiserId") or "")
        key = _ensure_avatar_key(str(room.get("roomAvatar") or ""))
        if advertiser_id and key:
            avatar_keys[advertiser_id] = key
    try:
        card, _ = _card2_module().build_card(
            rooms, task_map, include_avatar=True, avatar_keys=avatar_keys
        )
        if _send_card(chat_id, card):
            return
        logger.warning("卡片 2.0 发送失败，回退到 1.0 卡片")
    except Exception:
        logger.exception("构建卡片 2.0 失败，回退到 1.0 卡片")
    for card in _build_board_cards(board, rooms, task_map):
        _send_card(chat_id, card)


def _card2_module():
    """按需加载 docs 卡片 2.0 的构建脚本（同一份版式，避免两套实现）。"""
    global _card2_cache
    if _card2_cache is None:
        import importlib.util
        from pathlib import Path

        script = Path(__file__).resolve().parents[2] / "scripts" / "card2_preview.py"
        spec = importlib.util.spec_from_file_location("card2_preview", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _card2_cache = module
    return _card2_cache


def _task_count(room: dict, task_map: dict[str, dict]) -> int:
    detail = task_map.get(str(room.get("advertiserId") or "")) or {}
    return len(detail.get("items") or [])


def _load_task_details(rooms: list[dict]) -> dict[str, dict]:
    """按账户并行取「调控中任务」。每个线程独立会话：SQLAlchemy Session 不能跨线程复用。

    直接复用大屏二级页的 build_control_tasks（含任务级指标、5 分钟缓存），不另造口径。
    """
    if not rooms:
        return {}

    def _one(room: dict) -> tuple[str, dict]:
        advertiser_id = str(room.get("advertiserId") or "")
        thread_db = SessionLocal()
        try:
            return advertiser_id, live_board_service.build_control_tasks(thread_db, advertiser_id)
        except Exception as exc:  # 单账户失败不影响其它直播间
            logger.exception("查询账户 %s 调控中任务失败", advertiser_id)
            return advertiser_id, {
                "available": False,
                "reason": f"任务数据获取失败：{str(exc)[:80]}",
                "items": [],
                "activeCount": 0,
            }
        finally:
            thread_db.close()

    with ThreadPoolExecutor(
        max_workers=min(len(rooms), live_board_service.MAX_BOARD_ACCOUNTS)
    ) as pool:
        return {advertiser_id: detail for advertiser_id, detail in pool.map(_one, rooms)}


def _build_board_cards(board: dict, rooms: list[dict], task_map: dict[str, dict]) -> list[dict]:
    """优先一张卡片放全部直播间；放不下就拆卡：1 张汇总 + 每间有任务的直播间各一张。

    任务一律不截断：单间任务太多导致单卡超限时，同一间继续拆成（1/2）（2/2）… 连续编号。
    """
    single = _render_board_card(board, rooms, task_map)
    if _card_fits(single):
        return [single]
    logger.info("飞书卡片超限，按直播间拆卡：%s 个直播间", len(rooms))
    cards = [_render_summary_card(board, rooms, task_map)]
    for room in rooms:
        detail = task_map.get(str(room.get("advertiserId") or ""))
        if not (detail or {}).get("items"):
            continue  # 0 个任务的直播间已在汇总卡里列出，不再单发空卡
        cards.extend(_render_room_cards(room, detail))
    return cards


def _render_board_card(board: dict, rooms: list[dict], task_map: dict[str, dict]) -> dict:
    live_count = sum(1 for room in rooms if room.get("isLive"))
    elements: list[dict] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": (
                    f"**在播 {live_count} 个 / 共 {len(rooms)} 个直播间**\n"
                    f"统计时间 {_beijing_now()}（按调控中任务数排序，本场口径）"
                ),
            },
        }
    ]
    if not rooms:
        elements.append(
            {"tag": "div", "text": {"tag": "lark_md", "content": "当前没有在播的直播间。"}}
        )
    for room in rooms:
        detail = task_map.get(str(room.get("advertiserId") or ""))
        content = _room_markdown(room) + "\n" + _room_tasks_markdown(detail)
        elements.append({"tag": "hr"})
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": content}})

    note = _skipped_note(board)
    if note:
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": note}]})
    return _card("直播间实时数据", elements)


def _render_summary_card(board: dict, rooms: list[dict], task_map: dict[str, dict]) -> dict:
    live_count = sum(1 for room in rooms if room.get("isLive"))
    lines = [
        f"**在播 {live_count} 个 / 共 {len(rooms)} 个直播间**",
        f"统计时间 {_beijing_now()}（按调控中任务数排序，本场口径）",
    ]
    for index, room in enumerate(rooms, start=1):
        status = "在播" if room.get("isLive") else (room.get("deliveryStatusLabel") or "未在播")
        lines.append(
            f"{index}. {_room_name(room)} · {status} ｜ 调控中 {_task_count(room, task_map)} 个任务"
        )
    elements = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}},
        {
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": "内容较多，任务明细从下一条起按直播间逐条发送，每间一张；0 个任务的直播间只在上面的汇总里",
                }
            ],
        },
    ]
    note = _skipped_note(board)
    if note:
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": note}]})
    return _card("直播间实时数据 · 汇总", elements)


def _render_room_cards(room: dict, detail: dict) -> list[dict]:
    head = _room_markdown(room) + "\n" + _room_tasks_header(detail)
    blocks = [
        _task_markdown(index, task)
        for index, task in enumerate(detail.get("items") or [], start=1)
    ]
    chunks = _pack_task_blocks(room, head, blocks)
    total = len(chunks)
    return [
        _render_room_card(room, head, "\n".join(chunk), index, total)
        for index, chunk in enumerate(chunks, start=1)
    ]


def _pack_task_blocks(room: dict, head: str, blocks: list[str]) -> list[list[str]]:
    """按字节贪心装箱：一张卡放不下的任务顺延到下一张，绝不丢任务。"""
    chunks: list[list[str]] = []
    current: list[str] = []
    for block in blocks:
        trial = current + [block]
        if current and not _card_fits(_render_room_card(room, head, "\n".join(trial), 1, 1)):
            chunks.append(current)
            current = [block]
        else:
            current = trial
    if current:
        chunks.append(current)
    return chunks


def _render_room_card(room: dict, head: str, tasks_text: str, page: int, pages: int) -> dict:
    title = f"直播间实时数据 · {_room_name(room)}"
    if pages > 1:
        title += f"（{page}/{pages}）"
    content = head + ("\n" + tasks_text if tasks_text else "")
    elements = [
        {"tag": "div", "text": {"tag": "lark_md", "content": content}},
        {
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": f"统计时间 {_beijing_now()} ｜ 本场口径"}],
        },
    ]
    return _card(title, elements)


def _card(title: str, elements: list[dict]) -> dict:
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "blue", "title": {"tag": "plain_text", "content": title}},
        "elements": elements,
    }


def _skipped_note(board: dict) -> str:
    skipped = board.get("skipped") or []
    if not skipped:
        return ""
    return (
        f"另有 {len(skipped)} 个账户未展示"
        f"（大屏单次最多返回 {live_board_service.MAX_BOARD_ACCOUNTS} 个直播间）"
    )


def _room_name(room: dict) -> str:
    return room.get("advertiserName") or room.get("advertiserId") or "未命名账户"


def _room_markdown(room: dict) -> str:
    status = "在播" if room.get("isLive") else (room.get("deliveryStatusLabel") or "未在播")
    lines = [
        f"**{room.get('advertiserName') or room.get('advertiserId') or '未命名账户'}** · {status}"
        f" · 在线时长 {_duration_text(room.get('liveDurationSeconds'))}",
        f"本场消耗 {_money(room.get('sessionCost'))} ｜ "
        f"1h净成交 {_money(room.get('sessionSettleAmount'))}",
        f"净ROI {_ratio_text(room.get('sessionRoi'))} ｜ "
        f"日预算使用率 {_budget_text(room)}",
    ]
    return "\n".join(lines)


def _room_tasks_markdown(detail: dict | None) -> str:
    if not detail:
        return "**调控中任务**：—（任务数据未取到）"
    header = _room_tasks_header(detail)
    items = detail.get("items") or []
    if detail.get("available") is False or not items:
        return header
    # 编号按直播间独立、从 1 起连续，任务全部展示，不截断
    blocks = [_task_markdown(index, task) for index, task in enumerate(items, start=1)]
    return "\n".join([header] + blocks)


def _room_tasks_header(detail: dict) -> str:
    items = detail.get("items") or []
    if detail.get("available") is False:
        reason = detail.get("reason") or "任务数据暂不可用"
        return f"**调控中任务**：—（{reason}）"
    if not items:
        return "**调控中任务**：0 个"
    total_cost = sum(float(item.get("cost") or 0) for item in items)
    return f"**调控中任务 {len(items)} 个** ｜ 合计消耗 {_money(total_cost)}"


def _task_markdown(index: int, task: dict) -> str:
    """单个任务固定三行，字段不存则整段省略，不用「—」占位：

    1. 序号 + ID + 调控方式（直播间画面追投用「序号 + 直播间画面追投 + 调控方式」）
    2. 预算 + 时长（控本追投改为 ROI目标 / 出价）
    3. 消耗 + ROI + 成交单数（无成交时用极短标记）
    """
    mode = _boost_mode_label(task)
    # 直播间画面追投没有可读的视频素材 ID，首行改用固定名称；普通素材追投仍显示任务 ID
    if task.get("isRoomMaterial"):
        lines = [f"{index}. 直播间画面追投 ｜ {mode}"]
    else:
        lines = [f"{index}. ID:{task.get('taskId') or '—'} ｜ {mode}"]

    second: list[str] = []
    if task.get("budget") is not None:
        second.append(f"预算 {_money(task.get('budget'))}")
    if mode == "控本追投":
        if task.get("roi2Goal") is not None:
            second.append(f"ROI目标 {float(task['roi2Goal']):.2f}")
        if task.get("bid") is not None:
            second.append(f"出价 {_money(task.get('bid'))}")
    else:
        duration = _task_duration_label(task)
        if duration:
            second.append(duration)
    if second:
        lines.append(TASK_INDENT + " ｜ ".join(second))

    third: list[str] = []
    if task.get("cost") is not None:
        third.append(f"消耗 {_money(task.get('cost'))}")
    pay_orders = int(task.get("payOrderCount") or 0)
    if pay_orders > 0:
        if task.get("roi") is not None:
            third.append(f"ROI {_ratio_text(task.get('roi'))}")
        third.append(f"成交 {pay_orders}单")
    else:
        third.append("成交 0单")
        third.append("零成交")
    lines.append(TASK_INDENT + " ｜ ".join(third))
    return "\n".join(lines)


def _boost_mode_label(task: dict) -> str:
    """与批量调控页 boostModeLabel 同一口径。"""
    if task.get("scene") == "SMART_BOOST":
        return "一键起量"
    if task.get("scene") != "MATERIAL_ADD_BUDGET":
        return task.get("sceneLabel") or "—"
    custom = (
        task.get("smartBidType") == "SMART_BID_CUSTOM"
        or task.get("bid") is not None
        or task.get("roi2Goal") is not None
    )
    return "控本追投" if custom else "放量追投"


def _task_duration_label(task: dict) -> str:
    """调控时长：长期投放 / N小时；字段缺失返回空串，调用方直接省略。"""
    if task.get("isLongTerm"):
        return "长期投放"
    hours = task.get("durationHours")
    if hours is None:
        return ""
    try:
        return f"{float(hours):g}小时"
    except (TypeError, ValueError):
        return ""


def _card_fits(card: dict) -> bool:
    return (
        len(card.get("elements") or []) <= CARD_MAX_ELEMENTS
        and _card_bytes(card) <= CARD_MAX_BYTES
    )


def _card_bytes(card: dict) -> int:
    return len(json.dumps(card, ensure_ascii=False).encode("utf-8"))


# ---------------- 发送 ----------------


def _send_text(chat_id: str, text: str) -> bool:
    return _send(chat_id, "text", json.dumps({"text": text}, ensure_ascii=False))


def _send_card(chat_id: str, card: dict) -> bool:
    return _send(chat_id, "interactive", json.dumps(card, ensure_ascii=False))


def _send(chat_id: str, msg_type: str, content: str) -> bool:
    """以应用身份（tenant token）发到群里。SDK 内部会缓存 token。"""
    try:
        import lark_oapi as lark
        from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

        request = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type(msg_type)
                .content(content)
                .build()
            )
            .build()
        )
        response = _get_api_client(lark).im.v1.message.create(request)
        if not response.success():
            _state["errors"] += 1
            _state["lastError"] = f"发送失败 code={response.code} msg={response.msg}"[:300]
            logger.error("飞书发送消息失败 code=%s msg=%s", response.code, response.msg)
            return False
        _state["replies"] += 1
        return True
    except Exception as exc:
        _state["errors"] += 1
        _state["lastError"] = f"{type(exc).__name__}: {exc}"[:300]
        logger.exception("飞书发送消息异常")
        return False


def _get_api_client(lark):
    global _api_client
    if _api_client is None:
        with _api_client_lock:
            if _api_client is None:
                _api_client = (
                    lark.Client.builder()
                    .app_id(settings.feishu_app_id)
                    .app_secret(settings.feishu_app_secret)
                    .log_level(lark.LogLevel.WARNING)
                    .build()
                )
    return _api_client


# 头像 img_key 缓存：同一 URL 只上传一次（进程内有效，重启后重传）
_AVATAR_KEYS: dict[str, tuple[str, float]] = {}
_AVATAR_KEY_TTL_SECONDS = 7 * 24 * 3600


def _ensure_avatar_key(url: str) -> str:
    """抖音头像 URL → 飞书 img_key。失败返回空串，卡片就不带头像，不影响发送。"""
    if not url:
        return ""
    now = time.time()
    cached = _AVATAR_KEYS.get(url)
    if cached and now - cached[1] < _AVATAR_KEY_TTL_SECONDS:
        return cached[0]
    try:
        import io

        import lark_oapi as lark
        import requests
        from lark_oapi.api.im.v1 import CreateImageRequest, CreateImageRequestBody

        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        request = (
            CreateImageRequest.builder()
            .request_body(
                CreateImageRequestBody.builder()
                .image_type("message")
                .image(io.BytesIO(resp.content))
                .build()
            )
            .build()
        )
        result = _get_api_client(lark).im.v1.image.create(request)
        if not result.success():
            logger.warning("头像上传失败 code=%s msg=%s", result.code, result.msg)
            return ""
        key = (result.data.image_key if result.data else "") or ""
        if key:
            _AVATAR_KEYS[url] = (key, now)
        return key
    except Exception:
        logger.warning("头像上传异常，卡片暂不带头像", exc_info=True)
        return ""


# ---------------- 工具 ----------------


def _acquire_instance_lock() -> bool:
    """文件排他锁：进程异常退出时由操作系统自动释放，不会留下死锁。"""
    global _lock_handle
    path = _lock_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+", encoding="utf-8")
    except OSError as exc:
        logger.warning("飞书机器人锁文件无法打开：%s", exc)
        return False
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()} {_now()}")
        handle.flush()
    except OSError:
        pass
    _lock_handle = handle
    return True


def _lock_path() -> Path:
    if settings.feishu_lock_file:
        return Path(settings.feishu_lock_file)
    return BACKEND_DIR / "data" / "feishu_bot.lock"


def _remember(message_id: str) -> bool:
    """飞书可能重复推送，按 message_id 去重；内存 TTL 10 分钟。"""
    if not message_id:
        return True
    now = _now_ts()
    with _seen_lock:
        expires = _seen.get(message_id)
        if expires and expires > now:
            return False
        if len(_seen) >= _SEEN_MAX:
            for key in [k for k, v in _seen.items() if v <= now]:
                _seen.pop(key, None)
            if len(_seen) >= _SEEN_MAX:
                _seen.clear()
        _seen[message_id] = now + _SEEN_TTL_SECONDS
    return True


def _chat_allowed(chat_id: str) -> bool:
    allowed = settings.feishu_chat_whitelist
    return not allowed or chat_id in allowed


def _extract_text(message) -> str:
    if (message.message_type or "") != "text":
        return ""
    try:
        payload = json.loads(message.content or "{}")
    except (TypeError, ValueError):
        return ""
    text = payload.get("text") or ""
    return _MENTION_PATTERN.sub(" ", text).strip()


def _match_live_board(text: str) -> bool:
    normalized = re.sub(r"\s+", "", text or "")
    if not normalized:
        return False
    if any(kw in normalized for kw in _WRITE_INTENT_WORDS):
        return False  # 写操作优先，不能被当查询
    if any(alias in normalized for alias in _COMMAND_ALIASES):
        return True
    if any(word in normalized for word in _LIVE_INTENT_WORDS):
        return True
    return "直播" in normalized and any(key in normalized for key in _COMMAND_KEYWORDS)


def _is_write_intent(text: str) -> bool:
    normalized = re.sub(r"\s+", "", text or "")
    return any(kw in normalized for kw in _WRITE_INTENT_WORDS)


def _duration_text(seconds) -> str:
    if seconds is None:
        return "—"
    total = max(int(seconds), 0)
    hours, remainder = divmod(total, 3600)
    minutes = remainder // 60
    return f"{hours}小时{minutes}分" if hours else f"{minutes}分"


def _money(value) -> str:
    if value is None:
        return "—"
    return f"¥{float(value):,.2f}"


def _ratio_text(value) -> str:
    if value is None:
        return "—"
    return f"{float(value):.2f}"


def _budget_text(room: dict) -> str:
    if room.get("budgetUnlimited"):
        return "不限"
    usage = room.get("budgetUsage")
    if usage is None:
        return "—"
    return f"{float(usage) * 100:.1f}%"


def _mask(value: str) -> str:
    if not value:
        return ""
    return value[:6] + "***" + value[-4:] if len(value) > 12 else "***"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _now_ts() -> float:
    return datetime.now().timestamp()


def _beijing_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


__all__ = ["start", "stop", "snapshot"]
