r"""生成「乘方直播间实时数据」飞书卡片 JSON 2.0 预览（不发消息）。

用法（backend 目录下）：
    .\.venv\Scripts\python.exe scripts\card2_preview.py

产物：
    docs/飞书卡片2.0.json        卡片 2.0 JSON（头像为 img_key 占位，见下）
    docs/飞书卡片2.0预览.html    自包含预览页，浏览器直接打开即可看效果

任务右侧带「暂停 / 结束」按钮（控本追投只有暂停）：按钮 value 里带 taskId /
advertiserId / adId，点击后由 feishu_bot_service 的 card.action 回调处理，
白名单 + 二次点击确认后才真正调用千川。预览页点击只弹提示，不会执行。

数据口径与 feishu_bot_service 一致：live_board_service.build_board +
build_control_tasks（control_task/list，5 分钟缓存）。
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from app.db.session import SessionLocal
from app.services import feishu_bot_service as bot
from app.services import live_board_service

DOCS_DIR = Path(__file__).resolve().parents[2] / "docs"
JSON_PATH = DOCS_DIR / "飞书卡片2.0.json"
HTML_PATH = DOCS_DIR / "飞书卡片2.0预览.html"
TASK_INDENT = "\u3000"

# 飞书卡片 2.0 单卡最多 200 个元素/组件（plain_text 等文本元素也算），
# 超限时飞书返回 230099 / ErrCode 11310 "element exceeds the limit"。
# 按 190 拆卡，留 10 个余量，避免与客户端计数口径的细微差异撞线；
# 达到 150 就在发送前打 WARNING，作为「快到上限」的早期信号。
CARD2_ELEMENT_BUDGET = 190
CARD2_WARN_ELEMENTS = 150

# P1 口径命名：数据源已切乘方（OVER_ALL_DATA），卡片标题统一用「乘方直播间」，
# 与前端「乘方直播间 / 乘方商品 / 乘方合计」三区命名保持一致。
SCOPE_LIVE_LABEL = "乘方直播间"
CARD_TITLE = f"{SCOPE_LIVE_LABEL}实时数据"

# 头像：卡片 2.0 的 img 只认 img_key（要先调 im/v1/images 上传）。
# 本版只做预览，JSON 里写占位 key，预览页用占位 key → 抖音号头像 URL 的映射直接展示。
AVATAR_KEY_PREFIX = "preview_avatar_"


def _load_task_details(rooms: list[dict]) -> dict[str, dict]:
    """按账户并行取调控中任务，每个线程独立会话（与机器人卡片同一口径）。"""
    def _one(room: dict) -> tuple[str, dict]:
        advertiser_id = str(room.get("advertiserId") or "")
        db = SessionLocal()
        try:
            return advertiser_id, live_board_service.build_control_tasks(db, advertiser_id)
        except Exception as exc:  # 单账户失败不影响其它直播间
            return advertiser_id, {
                "available": False,
                "reason": f"任务数据获取失败：{str(exc)[:80]}",
                "items": [],
                "activeCount": 0,
            }
        finally:
            db.close()

    if not rooms:
        return {}
    with ThreadPoolExecutor(max_workers=min(len(rooms), live_board_service.MAX_BOARD_ACCOUNTS)) as pool:
        return {advertiser_id: detail for advertiser_id, detail in pool.map(_one, rooms)}


def _task_count(room: dict, task_map: dict[str, dict]) -> int:
    detail = task_map.get(str(room.get("advertiserId") or "")) or {}
    return len(detail.get("items") or [])


def _room_name(room: dict) -> str:
    # 店铺名用抖音号名字，不用千川账户名
    return room.get("anchorName") or room.get("advertiserName") or room.get("advertiserId") or "未命名直播间"


def _red_bold(text: str) -> str:
    """只给数值加红加粗，标签文字保持默认样式。"""
    return f"<font color='red'>**{text}**</font>"


def _task_markdown(index: int, task: dict) -> str:
    """手机优先：任务固定三行，避免长句在窄屏折成两截。

    1. 序号 + ID（画面追投不带 ID）+ 调控方式
    2. 预算 + 时长；控本追投换成 ROI目标 / 出价
    3. 消耗 + ROI + 成交单数
    序号用 ** 包住，避免被 markdown 当成有序列表改写编号。
    """
    mode = bot._boost_mode_label(task)
    if task.get("isRoomMaterial"):
        head = f"**{index}.** 直播间画面追投 | {mode}"
    else:
        head = f"**{index}.** ID:{task.get('taskId') or '—'} | {mode}"

    second: list[str] = []
    if task.get("budget") is not None:
        second.append(f"预算 {bot._money(task.get('budget'))}")
    if mode == "控本追投":
        if task.get("roi2Goal") is not None:
            second.append(f"ROI目标 {float(task['roi2Goal']):.2f}")
        if task.get("bid") is not None:
            second.append(f"出价 {bot._money(task.get('bid'))}")
    else:
        duration = bot._task_duration_label(task)
        if duration:
            second.append(duration)

    third: list[str] = []
    if task.get("cost") is not None:
        third.append(f"消耗 {_red_bold(bot._money(task.get('cost')))}")
    if task.get("roi") is not None:
        third.append(f"ROI {_red_bold(bot._ratio_text(task.get('roi')))}")
    pay_orders = int(task.get("payOrderCount") or 0)
    third.append(f"成交 {_red_bold(str(pay_orders))}单")

    lines = [head]
    if second:
        lines.append(TASK_INDENT + " | ".join(second))
    # 只有数值标红加粗，「消耗 / ROI / 成交」保持正常颜色
    lines.append(TASK_INDENT + " | ".join(third))
    return "\n".join(lines)


def _task_buttons(task: dict, advertiser_id: str) -> list[dict]:
    """任务操作按钮：暂停；控本追投平台不支持结束，只给暂停。"""
    base_value = {
        "taskId": str(task.get("taskId") or ""),
        "advertiserId": advertiser_id,
        "adId": str(task.get("adId") or ""),
        "name": str(task.get("name") or "")[:40],
    }
    buttons = [
        _task_button("pause", "暂停", "default", {**base_value, "action": "pause"}),
    ]
    if task.get("smartBidType") != "SMART_BID_CUSTOM":
        buttons.append(
            _task_button(
                "end",
                "结束",
                "danger",
                {**base_value, "action": "end", "custom": False},
            )
        )
    return buttons


def _task_button(key: str, label: str, btn_type: str, value: dict) -> dict:
    return {
        "tag": "button",
        "element_id": f"{key}_{value.get('taskId') or ''}",
        "text": {"tag": "plain_text", "content": label},
        "type": btn_type,
        "width": "default",
        "behaviors": [{"type": "callback", "value": value}],
    }


def _task_row(index: int, task: dict, advertiser_id: str) -> dict:
    """一道任务：三行文字占满整行，按钮单独一行右对齐。

    手机上（375px）如果按钮和文字同排，文字会被压到换行；所以按钮永远
    放在文字下方，靠右侧排列，宽度不够也不会挤到文案。
    """
    buttons = _task_buttons(task, advertiser_id)
    button_row = {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "6px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "elements": [],
            },
            *[
                {"tag": "column", "width": "auto", "elements": [button]}
                for button in buttons
            ],
        ],
    }
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "margin": "0px 0px 6px 0px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "vertical_spacing": "2px",
                "elements": [
                    {"tag": "markdown", "content": _task_markdown(index, task)},
                    button_row,
                ],
            }
        ],
    }


def _room_task_elements(detail: dict | None, advertiser_id: str) -> list[dict]:
    if not detail:
        return [{"tag": "markdown", "content": "**调控中任务**：—（任务数据未取到）"}]
    items = detail.get("items") or []
    if detail.get("available") is False:
        return [
            {
                "tag": "markdown",
                "content": f"**调控中任务**：—（{detail.get('reason') or '任务数据暂不可用'}）",
            }
        ]
    if not items:
        return [{"tag": "markdown", "content": "**调控中任务 0 个** | 合计消耗 ¥0"}]
    total_cost = sum(float(item.get("cost") or 0) for item in items)
    elements: list[dict] = [
        {
            "tag": "markdown",
            "content": f"**调控中任务 {len(items)} 个** | 合计消耗 {bot._money(total_cost)}",
        }
    ]
    elements.extend(
        _task_row(index, task, advertiser_id) for index, task in enumerate(items, start=1)
    )
    return elements


def _metric_column(label: str, value: str) -> dict:
    # width=auto + flow：手机端按内容宽度整块排列，不会把标签/数值拆开；PC 宽度够时自然排成一行
    return {
        "tag": "column",
        "width": "auto",
        "elements": [
            {
                "tag": "markdown",
                "content": f"<font color='grey'>{label}</font>\n**{value}**",
                "text_align": "center",
            }
        ],
    }


def _room_block(
    room: dict, detail: dict | None, include_avatar: bool = True, avatar_key: str = ""
) -> dict:
    name = _room_name(room)
    avatar = str(room.get("roomAvatar") or "")
    head_elements: list[dict] = []
    if avatar and include_avatar:
        head_elements.append(
            {
                "tag": "img",
                "element_id": f"avatar_{str(room.get('advertiserId') or '')[-8:]}",
                # 真正发群时传上传后的 img_key；预览页用占位键映射到抖音头像
                "img_key": avatar_key or f"{AVATAR_KEY_PREFIX}{room.get('advertiserId')}",
                # 2.0 的 size 只在 scale_type=crop_center/crop_top 时生效；small 对应头像尺寸
                "scale_type": "crop_center",
                "size": "32px 32px",
                "corner_radius": "50%",
                "preview": False,
                "alt": {"tag": "plain_text", "content": name},
            }
        )

    info_column = {
        "tag": "column",
        "width": "weighted",
        "weight": 3,
        "vertical_spacing": "2px",
        "elements": [
            {"tag": "markdown", "content": f"**{name}**"},
            {
                "tag": "markdown",
                # 在线时长整行绿色（含时长数字与 小时/分）
                "content": f"<font color='green'>在线时长 {bot._duration_text(room.get('liveDurationSeconds'))}</font>",
            },
        ],
    }

    metrics = {
        "tag": "column_set",
        "flex_mode": "flow",
        "horizontal_spacing": "8px",
        "margin": "2px 0px 2px 0px",
        "columns": [
            _metric_column("本场消耗", bot._money(room.get("sessionCost"))),
            _metric_column("净ROI", bot._ratio_text(room.get("sessionRoi"))),
            _metric_column("1h净成交额", bot._money(room.get("sessionSettleAmount"))),
        ],
    }

    header_row = {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "8px",
        "columns": (
            [
                {"tag": "column", "width": "auto", "elements": head_elements},
                info_column,
            ]
            if head_elements
            else [info_column]
        ),
    }

    return {
        "tag": "column_set",
        "flex_mode": "none",
        "margin": "0px 0px 8px 0px",
        "horizontal_spacing": "8px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "padding": "10px",
                "background_style": "grey",
                "vertical_spacing": "6px",
                "elements": [
                    header_row,
                    metrics,
                    *_room_task_elements(detail, str(room.get("advertiserId") or "")),
                ],
            }
        ],
    }


def build_card(
    rooms: list[dict],
    task_map: dict[str, dict],
    include_avatar: bool = True,
    avatar_keys: dict[str, str] | None = None,
    live_total: int | None = None,
    room_total: int | None = None,
) -> tuple[dict, dict[str, str]]:
    # 拆卡时每张只放部分直播间，但头部仍要显示全局「在播 X / 共 Y」，
    # 所以允许调用方把总数传进来
    live_count = live_total if live_total is not None else sum(1 for room in rooms if room.get("isLive"))
    total_rooms = room_total if room_total is not None else len(rooms)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    now_short = datetime.now().strftime("%m-%d %H:%M")
    images = (
        {
            f"{AVATAR_KEY_PREFIX}{room.get('advertiserId')}": str(room.get("roomAvatar") or "")
            for room in rooms
            if room.get("roomAvatar")
        }
        if include_avatar
        else {}
    )
    card = {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            # fill：PC 端撑满聊天窗口，移动端本来就是全宽；通栏即可两端自适应
            "width_mode": "fill",
            "summary": {"content": f"{CARD_TITLE} · {len(rooms)} 个直播间 · {now}"},
        },
        "header": {
            "title": {"tag": "plain_text", "content": CARD_TITLE},
            "subtitle": {
                "tag": "plain_text",
                # 手机宽度有限：副标题压到一行，完整时间放 summary
                "content": f"在播 {live_count} / 共 {total_rooms} 个直播间 · {now_short}",
            },
            "template": "blue",
        },
        "body": {
            "direction": "vertical",
            "padding": "12px",
            "vertical_spacing": "4px",
            "elements": [
                _room_block(
                    room,
                    task_map.get(str(room.get("advertiserId") or "")),
                    include_avatar=include_avatar,
                    avatar_key=(avatar_keys or {}).get(str(room.get("advertiserId") or ""), ""),
                )
                for room in rooms
            ],
        },
    }
    if not card["body"]["elements"]:
        # 没有在播直播间时 body 不能为空（空卡片会被飞书拒收）
        card["body"]["elements"] = [
            {"tag": "markdown", "content": "当前没有在播的直播间。"}
        ]
    return card, images


def count_elements(node) -> int:
    """按飞书口径数元素/组件：凡带 tag 的节点都算 1 个（plain_text 文本元素也算）。"""
    if isinstance(node, dict):
        return (1 if "tag" in node else 0) + sum(count_elements(v) for v in node.values())
    if isinstance(node, (list, tuple)):
        return sum(count_elements(item) for item in node)
    return 0


def _fits(card: dict) -> bool:
    return count_elements(card) <= CARD2_ELEMENT_BUDGET


def _page_note(index: int, total: int) -> dict:
    return {
        "tag": "markdown",
        "content": f"<font color='grey'>分 {total} 条发送，本条为第 {index} 条</font>",
    }


def build_cards(
    rooms: list[dict],
    task_map: dict[str, dict],
    include_avatar: bool = True,
    avatar_keys: dict[str, str] | None = None,
) -> list[dict]:
    """按卡片 2.0 的 200 元素上限自动拆卡，版式与按钮不降级。

    优先一张卡放全部直播间；放不下就按直播间顺延到下一张；单间任务太多、
    自己一张仍超限时，再把这间店的任务按顺序分页，任务一律不丢。
    """
    live_total = sum(1 for room in rooms if room.get("isLive"))
    room_total = len(rooms)
    cards: list[dict] = []
    pending_rooms: list[dict] = []
    pending_map: dict[str, dict] = {}

    def render(sub_rooms: list[dict], sub_map: dict[str, dict]) -> dict:
        return build_card(
            sub_rooms, sub_map, include_avatar, avatar_keys, live_total, room_total
        )[0]

    def flush() -> None:
        nonlocal pending_rooms, pending_map
        if pending_rooms:
            cards.append(render(pending_rooms, pending_map))
        pending_rooms, pending_map = [], {}

    for room in rooms:
        advertiser_id = str(room.get("advertiserId") or "")
        detail = task_map.get(advertiser_id)
        if _fits(render(pending_rooms + [room], {**pending_map, advertiser_id: detail})):
            pending_rooms = pending_rooms + [room]
            pending_map = {**pending_map, advertiser_id: detail}
            continue
        if pending_rooms:
            flush()
            if _fits(render([room], {advertiser_id: detail})):
                pending_rooms, pending_map = [room], {advertiser_id: detail}
                continue
        cards.extend(
            _split_room_cards(
                room, detail, include_avatar, avatar_keys, live_total, room_total
            )
        )

    flush()
    if not cards:
        cards.append(render([], {}))
    if len(cards) > 1:
        for index, card in enumerate(cards, start=1):
            card["body"]["elements"].append(_page_note(index, len(cards)))
    return cards


def _split_room_cards(
    room: dict,
    detail: dict | None,
    include_avatar: bool,
    avatar_keys: dict[str, str] | None,
    live_total: int,
    room_total: int,
) -> list[dict]:
    """单个直播间自己就超限时，把它的任务按顺序分页，每页一张完整卡片。"""
    advertiser_id = str(room.get("advertiserId") or "")
    items = list((detail or {}).get("items") or [])
    if not items:
        return [
            build_card(
                [room], {advertiser_id: detail}, include_avatar, avatar_keys, live_total, room_total
            )[0]
        ]

    def render(subset: list[dict]) -> dict:
        page_detail = {**(detail or {}), "items": subset}
        return build_card(
            [room], {advertiser_id: page_detail}, include_avatar, avatar_keys, live_total, room_total
        )[0]

    pages: list[list[dict]] = []
    current: list[dict] = []
    for item in items:
        trial = current + [item]
        if current and not _fits(render(trial)):
            pages.append(current)
            current = [item]
        else:
            current = trial
    pages.append(current)
    return [render(page) for page in pages]


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>乘方直播间实时数据 · 飞书卡片 2.0 预览</title>
<style>
  * { box-sizing: border-box; }
  body { margin: 0; padding: 24px 12px 48px; background: #eef0f4;
         font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
  .toolbar { max-width: 680px; margin: 0 auto 10px; display: flex; gap: 8px;
             justify-content: center; }
  .toolbar button { border: 1px solid #d0d3d9; background: #fff; color: #1f2329;
                    border-radius: 6px; padding: 4px 12px; font-size: 12px; cursor: pointer; }
  .toolbar button.active { background: #3370ff; border-color: #3370ff; color: #fff; }
  .meta { width: var(--card-w, 375px); max-width: 100%; margin: 0 auto 10px;
          font-size: 12px; color: #646a73; display: flex; justify-content: space-between; }
  .phone { width: var(--card-w, 375px); max-width: 100%; margin: 0 auto; background: #fff;
           border-radius: 8px; overflow: hidden; box-shadow: 0 2px 12px rgba(31,35,41,.12); }
  .card-header { background: #3370ff; padding: 12px 14px; color: #fff; }
  .card-header .title { font-size: 17px; font-weight: 600; line-height: 24px; }
  .card-header .subtitle { font-size: 12px; opacity: .85; margin-top: 2px; line-height: 18px; }
  .card-body { padding: 12px; }
  .block { background: #f5f6f7; border-radius: 6px; padding: 10px; margin-bottom: 8px; }
  .block:last-child { margin-bottom: 0; }
  .row { display: flex; gap: 8px; align-items: flex-start; }
  .row.flow { flex-wrap: wrap; }
  .avatar { width: 32px; height: 32px; border-radius: 50%; object-fit: cover; flex: 0 0 32px; background:#dfe2e8; }
  .room-info { flex: 1; min-width: 0; }
  .room-name { font-size: 15px; font-weight: 600; color: #1f2329; line-height: 21px; }
  .muted { color: #8f959e; font-size: 12px; line-height: 18px; }
  .metrics { display: flex; flex-wrap: wrap; gap: 8px; margin: 6px 0 4px; }
  .metric { text-align: center; }
  .metric .label { font-size: 11px; color: #8f959e; line-height: 16px; }
  .metric .value { font-size: 14px; font-weight: 600; color: #1f2329; line-height: 20px; }
  .tasks { font-size: 13px; color: #1f2329; line-height: 20px; white-space: normal; }
  .tasks strong { font-weight: 600; }
  .hr { height: 1px; background: #e5e6eb; margin: 8px 0; }
  .task-actions { display: flex; flex-direction: column; gap: 4px; }
  .btn { border: 1px solid #d0d3d9; background: #fff; color: #1f2329; border-radius: 4px;
         padding: 4px 10px; font-size: 12px; line-height: 18px; cursor: pointer; white-space: nowrap; }
  .btn:hover { border-color: #3370ff; color: #3370ff; }
  .btn.danger { border-color: #f54a45; color: #f54a45; }
  .btn.danger:hover { background: #fef0f0; }
  .toast { position: fixed; left: 50%; bottom: 36px; transform: translateX(-50%);
           max-width: 420px; background: rgba(31,35,41,.92); color: #fff; font-size: 13px;
           line-height: 20px; padding: 10px 14px; border-radius: 6px; opacity: 0;
           pointer-events: none; transition: opacity .18s; z-index: 9; }
  .toast.show { opacity: 1; }
  .json-box { width: var(--card-w, 375px); max-width: 100%; margin: 14px auto 0; font-size: 12px; }
  .json-box summary { cursor: pointer; color: #3370ff; }
  pre { background: #fff; border-radius: 8px; padding: 12px; overflow: auto;
        max-height: 480px; font-size: 11px; line-height: 1.5; }
</style>
</head>
<body>
  <div class="toolbar">
    <button id="btn-mobile" class="active" onclick="setWidth('375px', this)">移动端 375px</button>
    <button id="btn-pc" onclick="setWidth('640px', this)">PC 640px</button>
  </div>
  <div class="meta">
    <span>本地预览 · 按飞书卡片 JSON 2.0 结构近似渲染</span>
    <span id="size"></span>
  </div>
  <div class="phone">
    <div class="card-header">
      <div class="title" id="card-title"></div>
      <div class="subtitle" id="card-subtitle"></div>
    </div>
    <div class="card-body" id="card-body"></div>
  </div>
  <details class="json-box">
    <summary>查看卡片 JSON（2.0）</summary>
    <pre id="json"></pre>
  </details>
  <div class="toast" id="toast"></div>

<script>
const CARD = __CARD_JSON__;
const IMAGES = __IMAGE_MAP__;

function md(text) {
  return String(text == null ? "" : text)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/&lt;font color='([^']+)'&gt;/g, "<font color='$1'>")
    .replace(/&lt;font color="([^"]+)"&gt;/g, "<font color='$1'>")
    .replace(/&lt;\\/font&gt;/g, "</font>")
    .replace(/\\*\\*(.+?)\\*\\*/g, "<strong>$1</strong>")
    .replace(/\\n/g, "<br>");
}

function renderMarkdown(el) {
  const align = el.text_align ? `text-align:${el.text_align};` : "";
  return `<div class="tasks" style="${align}">${md(el.content)}</div>`;
}

function renderImg(el) {
  const src = IMAGES[el.img_key] || "";
  const size = (el.size || "32px 32px").split(" ");
  const radius = el.corner_radius && el.corner_radius.indexOf("%") >= 0 ? "50%" : "4px";
  if (!src) return `<div class="avatar" title="${el.alt ? el.alt.content : ""}"></div>`;
  return `<img class="avatar" src="${src}" alt="${el.alt ? el.alt.content : ""}"
    style="width:${size[0]};height:${size[1] || size[0]};border-radius:${radius}">`;
}

function bg(style) {
  if (!style || style === "default") return "transparent";
  // 飞书里的 grey 是浅灰底，CSS 关键字 grey 是深灰，这里映射一下
  const map = { grey: "#f5f6f7", "grey-50": "#f7f8fa", white: "#ffffff" };
  return map[style] || style;
}

function pad(v) { return v ? `padding:${v};` : ""; }
function margin(v) { return v ? `margin:${v};` : ""; }

function renderColumn(el) {
  const flex = el.width === "weighted" ? `flex:${el.weight || 1};min-width:0;` : "flex:0 0 auto;";
  const onlyButtons = (el.elements || []).length && el.elements.every(e => e.tag === "button");
  const cls = onlyButtons ? ' class="task-actions"' : "";
  return `<div${cls} style="${flex}${pad(el.padding)}${margin(el.margin)}background:${bg(el.background_style)};">`
    + renderElements(el.elements || []) + `</div>`;
}

function renderColumnSet(el) {
  const gap = el.horizontal_spacing || "8px";
  const radius = el.background_style && el.background_style !== "default" ? "6px" : "0";
  const flow = el.flex_mode === "flow" ? " flow" : "";
  return `<div class="row${flow}" style="${pad(el.padding)}${margin(el.margin)}gap:${gap};`
    + `background:${bg(el.background_style)};border-radius:${radius};">`
    + (el.columns || []).map(renderColumn).join("") + `</div>`;
}

function renderButton(el) {
  const behavior = (el.behaviors || []).find(b => b.type === "callback") || {};
  const value = behavior.value || {};
  const cls = el.type === "danger" ? "btn danger" : "btn";
  return `<button class="${cls}" data-value='${JSON.stringify(value).replace(/'/g, "&#39;")}'>`
    + `${el.text.content}</button>`;
}

function bindButtons() {
  document.querySelectorAll("#card-body button[data-value]").forEach(btn => {
    btn.addEventListener("click", () => {
      const value = JSON.parse(btn.dataset.value);
      const label = value.action === "end" ? "结束" : "暂停";
      showToast(`预览环境，不会真正执行。飞书内点击会走 card.action 回调：`
        + `白名单校验 → 二次点击确认 → ${label}任务 ${value.taskId}`);
    });
  });
}

let toastTimer = null;
function showToast(text) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 4000);
}

function setWidth(width, btn) {
  document.documentElement.style.setProperty("--card-w", width);
  document.querySelectorAll(".toolbar button").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
}

function renderElements(elements) {
  return elements.map(el => {
    if (el.tag === "markdown") return renderMarkdown(el);
    if (el.tag === "img") return renderImg(el);
    if (el.tag === "hr") return `<div class="hr"></div>`;
    if (el.tag === "column_set") return renderColumnSet(el);
    if (el.tag === "button") return renderButton(el);
    return "";
  }).join("");
}

document.getElementById("card-title").textContent = CARD.header.title.content;
document.getElementById("card-subtitle").textContent = CARD.header.subtitle.content;
document.getElementById("card-body").innerHTML = renderElements(CARD.body.elements);
bindButtons();
document.getElementById("json").textContent = JSON.stringify(CARD, null, 2);
document.getElementById("size").textContent =
  new Blob([JSON.stringify(CARD)]).size + " bytes · " + CARD.body.elements.length + " 个顶层元素";
</script>
</body>
</html>
"""


def main() -> None:
    db = SessionLocal()
    try:
        board = live_board_service.build_board(
            db, None, "cost", live_board_service.DEFAULT_MATERIAL_LIMIT
        )
    finally:
        db.close()

    base_rooms = board.get("rooms") or []
    task_map = _load_task_details(base_rooms)
    # 排序：调控中任务数降序，0 个排最后；同数量按本场消耗降序
    rooms = sorted(
        base_rooms,
        key=lambda room: (_task_count(room, task_map), room.get("sessionCost") or 0),
        reverse=True,
    )

    cards = build_cards(rooms, task_map)
    card = cards[0]
    images = {
        f"{AVATAR_KEY_PREFIX}{room.get('advertiserId')}": str(room.get("roomAvatar") or "")
        for room in rooms
        if room.get("roomAvatar")
    }
    raw = json.dumps(card, ensure_ascii=False, indent=2)
    payload = json.dumps(card, ensure_ascii=False).encode("utf-8")

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    JSON_PATH.write_text(raw + "\n", encoding="utf-8")
    HTML_PATH.write_text(
        HTML_TEMPLATE.replace("__CARD_JSON__", json.dumps(card, ensure_ascii=False)).replace(
            "__IMAGE_MAP__", json.dumps(images, ensure_ascii=False)
        ),
        encoding="utf-8",
    )

    print(
        f"cards: {len(cards)}  preview=第 1 条  bytes={len(payload)}  "
        f"elements={count_elements(card)}  buttons={raw.count('\"tag\": \"button\"')}"
    )
    for index, item in enumerate(cards, start=1):
        print(
            f"  - 第 {index}/{len(cards)} 条  elements={count_elements(item)}  "
            f"bytes={len(json.dumps(item, ensure_ascii=False).encode('utf-8'))}"
        )
    for room in rooms:
        detail = task_map.get(str(room.get("advertiserId") or "")) or {}
        print(
            f"- {_room_name(room)}  任务 {len(detail.get('items') or [])} 个  "
            f"本场消耗 {bot._money(room.get('sessionCost'))}  头像={'有' if room.get('roomAvatar') else '无'}"
        )
    print(f"json -> {JSON_PATH}")
    print(f"html -> {HTML_PATH}")


if __name__ == "__main__":
    main()
