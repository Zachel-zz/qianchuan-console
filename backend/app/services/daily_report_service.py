"""每日 07:30（Asia/Shanghai）渠道预算提醒卡片。

表：TW渠道推广日报（3 个 sheet：POP日报 / 自营日报 / 唯品日报）
取值：A 列日期 = 当天，B 列「每日规划消耗_26年」= 当日预算；整数展示，空值显示「未填写」。
发送：抖音投流测试群，卡片 @所有人 + 白名单三人兜底，按钮跳转该表格。
幂等：状态文件记录最后发送日期，同一天只发一次；07:30~09:30 内重启会补发。
"""
from __future__ import annotations

import json
import logging
import re
import threading

from app.datasource import limiter
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)

TZ_CN = timezone(timedelta(hours=8))
SPREADSHEET_TOKEN = "PczAsXjomh98n6thYKac30r5n7f"
SHEET_URL = "https://my.feishu.cn/sheets/PczAsXjomh98n6thYKac30r5n7f?sheet=xunYw1"
# 拼多多渠道：企业微信在线表格分享链接。换表时只改这一行，
# 把企业微信文档「分享」里复制的完整链接（含 ?scode=... 和 &tab=...）粘贴进来。
WECOM_PDD_SHEET_URL = (
    "https://doc.weixin.qq.com/sheet/e3_ASsAVAaKALYCNgFCUMrfFQ9aewX7m"
    "?scode=AFsAvwdCADwxFUnLBLAR4AhwYsANA&tab=BB08J2"
)
SHEET_LABELS = (("POP日报", "POP"), ("自营日报", "自营"), ("唯品日报", "唯品"))
DATE_COL = 0
BUDGET_COL = 1
SCAN_ROWS = 400
SEND_HOUR = 7
SEND_MINUTE = 30
GRACE_MINUTES = 120  # 07:30–09:30 内重启会补发，超过不补
TICK_SECONDS = 30
STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "daily_report_state.json"

_TOKEN_CACHE: dict = {"token": "", "expiresAt": 0.0}
_lock = threading.Lock()
_started = False


def _tenant_token() -> str:
    now = time.time()
    if _TOKEN_CACHE["token"] and now < _TOKEN_CACHE["expiresAt"]:
        return _TOKEN_CACHE["token"]
    payload = json.dumps(
        {"app_id": settings.feishu_app_id, "app_secret": settings.feishu_app_secret}
    ).encode()
    request = urllib.request.Request(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        data = json.loads(response.read().decode("utf-8"))
    token = data.get("tenant_access_token") or ""
    if not token:
        raise RuntimeError(f"获取 tenant token 失败：{data.get('msg')}")
    expire = int(data.get("expire") or 7200)
    _TOKEN_CACHE.update({"token": token, "expiresAt": now + expire - 120})
    return token


def _get(path: str) -> dict:
    token = _tenant_token()
    request = urllib.request.Request(
        f"https://open.feishu.cn/open-apis{path}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode("utf-8") or "{}")
    if int(body.get("code", -1)) != 0:
        raise RuntimeError(f"飞书接口失败 code={body.get('code')} msg={body.get('msg')}")
    return body.get("data") or {}


def _sheet_ids() -> dict[str, str]:
    data = _get(f"/sheets/v3/spreadsheets/{SPREADSHEET_TOKEN}/sheets/query")
    return {item.get("title") or "": item.get("sheet_id") or "" for item in data.get("sheets") or []}


def _cell_date(value) -> date | None:
    """日期单元格：飞书接口对日期型返回 Excel 序列号（1900 起），文本型按 YYYY-MM-DD 解析。"""
    if isinstance(value, (int, float)):
        return (datetime(1899, 12, 30) + timedelta(days=int(value))).date()
    text = str(value or "").strip()
    match = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if not match:
        return None
    return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _cell_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(round(float(str(value).replace(",", "").strip())))
    except (TypeError, ValueError):
        return None


def fetch_budgets(day: date) -> list[dict]:
    """读三个 sheet 当天的预算；缺行/空值返回 None，由卡片显示「未填写」。"""
    sheet_ids = _sheet_ids()
    result: list[dict] = []
    for sheet_name, label in SHEET_LABELS:
        sheet_id = sheet_ids.get(sheet_name)
        item = {"sheet": sheet_name, "label": label, "date": day.isoformat(), "budget": None, "row": None}
        if not sheet_id:
            logger.warning("每日预算：找不到 sheet %s", sheet_name)
            result.append(item)
            continue
        data = _get(
            f"/sheets/v2/spreadsheets/{SPREADSHEET_TOKEN}/values/{sheet_id}!A1:B{SCAN_ROWS}"
        )
        rows = ((data.get("valueRange") or {}).get("values") or [])
        for index, row in enumerate(rows, start=1):
            if not row:
                continue
            if _cell_date(row[DATE_COL] if len(row) > DATE_COL else None) != day:
                continue
            item["row"] = index
            item["budget"] = _cell_int(row[BUDGET_COL] if len(row) > BUDGET_COL else None)
            break
        result.append(item)
    return result


def _mention_line() -> str:
    tags = [f"<at id={open_id}></at>" for open_id in settings.feishu_operators]
    return "，".join(tags)


def _budget_line(budgets: list[dict]) -> str:
    parts: list[str] = []
    for item in budgets:
        if item["budget"] is None:
            parts.append(f"{item['label']}:<font color='grey'>未填写</font>")
        else:
            parts.append(f"{item['label']}:<font color='red'>**{item['budget']}**</font>")
    return "　".join(parts)


def build_card(budgets: list[dict]) -> dict:
    """按用户移动端设计稿还原：浅红标题栏、居中预算、蓝色人员提及、全宽蓝按钮。"""
    summary = (
        "🐔 **今天又是花钱的一天！**\n"
        "今日TW推广预算：\n"
        f"{_budget_line(budgets)}"
    )
    return {
        "schema": "2.0",
        "config": {"update_multi": True},
        "header": {
            "template": "red",
            "title": {"tag": "plain_text", "content": "今日待办提醒"},
        },
        "body": {
            "elements": [
                {"tag": "markdown", "content": summary, "text_align": "center"},
                {"tag": "markdown", "content": _mention_line(), "text_align": "center"},
                {"tag": "hr"},
                {"tag": "markdown", "content": "**每日渠道日报填写**"},
                {
                    "tag": "column_set",
                    "flex_mode": "none",
                    "columns": [
                        {
                            "tag": "column",
                            "width": "weighted",
                            "weight": 1,
                            "elements": [
                                {
                                    "tag": "button",
                                    "text": {"tag": "plain_text", "content": "京东唯品渠道"},
                                    "type": "primary",
                                    "width": "fill",
                                    "behaviors": [
                                        {"type": "open_url", "default_url": SHEET_URL}
                                    ],
                                }
                            ],
                        },
                    ],
                },
            ]
        },
    }


def send_daily_card(day: date | None = None, mark_state: bool = False) -> dict:
    target = day or datetime.now(TZ_CN).date()
    budgets = fetch_budgets(target)
    card = build_card(budgets)
    from app.services import feishu_bot_service

    ok = feishu_bot_service._send_card(settings.feishu_daily_report_chat_id, card)
    if ok and mark_state:
        _save_state({"lastSentDate": target.isoformat(), "sentAt": _now_text()})
    return {"ok": ok, "budgets": budgets, "card": card, "chatId": settings.feishu_daily_report_chat_id}


def _load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _now_text() -> str:
    return datetime.now(TZ_CN).isoformat(timespec="seconds")


def _loop() -> None:
    limiter.mark_background()
    while True:
        try:
            now = datetime.now(TZ_CN)
            today = now.date().isoformat()
            state = _load_state()
            window_start = now.replace(
                hour=SEND_HOUR, minute=SEND_MINUTE, second=0, microsecond=0
            )
            window_end = window_start + timedelta(minutes=GRACE_MINUTES)
            in_window = window_start <= now < window_end
            if in_window and state.get("lastSentDate") != today:
                result = send_daily_card(now.date(), mark_state=True)
                if result.get("ok"):
                    logger.info("每日预算卡片已发送：%s", [b["budget"] for b in result["budgets"]])
                else:
                    logger.warning("每日预算卡片发送失败，下一轮重试")
        except Exception:
            logger.exception("每日预算卡片调度异常")
        time.sleep(TICK_SECONDS)


def start() -> dict:
    global _started
    with _lock:
        if _started:
            return {"started": True, "alreadyStarted": True}
        _started = True
    threading.Thread(target=_loop, name="daily-report", daemon=True).start()
    return {"started": True}
