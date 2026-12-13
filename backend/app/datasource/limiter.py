"""千川出站请求全局限流 + 接口级错峰 + 本地调用统计。

2026-12-07 实测结论（见 `.trae/rules/evidence.md`）：
- 40100 的原文是「接口总频控」：所有开发者请求同一接口的总量达到平台动态上限，
  不是账户级、也不是 token 级；
- 同一账户同接口 5 并发只被拒 1 次，2 次间隔 0.3 秒均成功；
- 账户级频控是另一个错误码 40130，本系统近期未出现。
因此闸门按「接口」而不是「账户」错峰：同一接口跨账户有最小间隔，
同账户同接口允许并发；全局 QPS 与并发数由配置控制（默认 20 QPS / 8 并发）。

40100 冷却（2026-12-08 调整）：
- 按接口独立计数，固定 1.5 秒 ± 0.5 秒抖动；旧版 1/2/4/8 秒递增已移除；
- 同一接口连续 3 次撞线后，只暂停该接口 45 秒（30~60 秒区间），其它接口照常；
- 旧版「全局 streak + 连续 100 次全局熔断」已移除，避免一个接口拖停全部链路；
- 40110（开发者级、5 分钟惩罚）不走这里，保持独立。

另外记录本地调用账本（按天 × 接口：调用数、失败数、滚动 1 秒峰值），
持久化到 `backend/data/interface_usage.json`，供 `/api/v1/meta/rate-limit`
对照平台配额展示近 30 天用量占比。只统计真实发车，不含本地库查询。
"""
from __future__ import annotations

import collections
import json
import logging
import os
import random
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import Future, TimeoutError as FuturesTimeoutError
from datetime import date, timedelta
from pathlib import Path

from app.core.config import settings
from app.datasource import http_pool

logger = logging.getLogger(__name__)

# 平台返回的限流错误码（40100 接口总频控 / 429）由调用方调用 note_rate_limited()
RATE_LIMIT_CODES = (40100, 429)


class CircuitOpenError(RuntimeError):
    """平台限流熔断中：非必要回源请求被拒绝，调用方应稍后重试或跳过本轮。"""


class WaitBudgetExceeded(RuntimeError):
    """本线程的等待预算不足以等到接口冷却结束：立即放弃，不再阻塞请求线程。

    交互式读路径（直播大屏「在投调控任务」）用它把等待封顶在预算内，
    避免撞上 45 秒接口暂停时把前端 30 秒超时打满；后台链路不传预算，行为不变。
    """


_LOCK = threading.RLock()
_MAX_CONCURRENCY = max(1, int(getattr(settings, "qc_request_max_concurrency", 8)))
_SEMAPHORE = threading.BoundedSemaphore(_MAX_CONCURRENCY)

_BASE_INTERVAL = 1.0 / max(0.1, float(getattr(settings, "qc_request_qps", 20.0)))

# 前后台分通道（P1）：
# 后台补采 / 整点快照 / 任务对账在独立线程里调 mark_background() 标记，
# 它们额外受「后台 QPS 上限」与「后台并发上限」约束，前台（交互式读/写）不受这层限制，
# 从而在后台成批回源时仍保留至少 (全局 - 后台上限) 的配额与并发给页面。
_BACKGROUND_QPS_RATIO = min(
    0.9, max(0.1, float(getattr(settings, "qc_background_qps_ratio", 0.6)))
)
_BACKGROUND_INTERVAL = _BASE_INTERVAL / _BACKGROUND_QPS_RATIO
_BACKGROUND_MAX_CONCURRENCY = max(
    1, min(_MAX_CONCURRENCY, int(getattr(settings, "qc_background_max_concurrency", 4)))
)
_BG_SEMAPHORE = threading.BoundedSemaphore(_BACKGROUND_MAX_CONCURRENCY)
_BG_NEXT = 0.0

# 同一接口（跨账户）最小发车间隔；0 表示关闭接口级错峰
_INTERFACE_MIN_INTERVAL = max(
    0.0, float(getattr(settings, "qc_interface_min_interval_seconds", 0.05))
)
# 40100 冷却：固定 1.5 秒 ± 0.5 秒抖动；旧版 1/2/4/8 秒指数递增已移除。
# 固定短冷却用于扛平台瞬时总频控，抖动避免多线程在同一时刻齐步重试。
_COOLDOWN_SECONDS = max(0.5, float(getattr(settings, "qc_rate_limit_cooldown_seconds", 1.5)))
_COOLDOWN_JITTER = max(0.0, float(getattr(settings, "qc_rate_limit_cooldown_jitter_seconds", 0.5)))
# 单接口连续撞线达到 N 次后，只暂停该接口 30~60 秒，不拖停其它接口。
_STREAK_LIMIT = max(1, int(getattr(settings, "qc_rate_limit_interface_streak_limit", 3)))
_INTERFACE_PAUSE_SECONDS = min(
    60.0,
    max(30.0, float(getattr(settings, "qc_rate_limit_interface_pause_seconds", 45.0))),
)
# 该接口连续 N 秒不再撞线后，连续计数归零（成功响应 note_ok() 也会立即归零）。
_RECOVER_SECONDS = max(30, int(getattr(settings, "qc_rate_limit_recover_seconds", 60)))
# 接口目标 QPS 上限 = min(平台配额 × 比例, 全局 QPS)；未知配额接口用保守值
_QUOTA_RATIO = min(0.8, max(0.05, float(getattr(settings, "qc_interface_quota_ratio", 0.2))))
_UNKNOWN_INTERFACE_QPS = max(
    1.0, float(getattr(settings, "qc_unknown_interface_qps", 5.0))
)

_KNOWN_ACCOUNTS = {
    item.strip()
    for item in str(getattr(settings, "qc_known_advertiser_ids", "") or "").split(",")
    if item.strip()
}

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_QUOTA_PATH = _DATA_DIR / "platform_quotas.json"
_USAGE_PATH = _DATA_DIR / "interface_usage.json"
_USAGE_KEEP_DAYS = 35
_USAGE_FLUSH_EVERY = 30
_USAGE_FLUSH_SECONDS = 15.0

_STATE = {
    "next_at": 0.0,
    "last_hit": 0.0,
    "circuit_until": 0.0,
    "interval": _BASE_INTERVAL,
    "hits": 0,
    "circuit_opens": 0,
    "last_log": 0.0,
}

# 未知账户共用一个锁：它们之间串行，不与已登记账户抢占并发
_UNKNOWN_ACCOUNT_LOCK = threading.Lock()
# 同一接口跨账户的最小发车时间
_INTERFACE_NEXT: dict[str, float] = {}
# 40100 只冷却本接口：其它接口不受影响（平台总频控是接口维度的）
_INTERFACE_COOLDOWN: dict[str, float] = {}
# 40100 连续撞线按接口独立计数；成功/长时间未撞线后归零
_INTERFACE_STREAK: dict[str, int] = {}
_INTERFACE_LAST_HIT: dict[str, float] = {}

# 计时账本：闸门等待 / 真实请求 / 重试 sleep / 冷却等待，供提速前后对比
_METRICS = {
    "waitSeconds": 0.0,
    "requestSeconds": 0.0,
    "retrySleepSeconds": 0.0,
    "cooldownSeconds": 0.0,
    "backgroundGateSeconds": 0.0,
    "calls": 0,
    "foregroundCalls": 0,
    "backgroundCalls": 0,
    "rateLimited": 0,
}

# 诊断：记录实际发车时间，撞线时把「最近 1/5 秒真实请求数 + 账户」写进日志
_THREAD = threading.local()
_CALL_TIMES: collections.deque[float] = collections.deque(maxlen=20000)
_ACCOUNT_TIMES: dict[str, collections.deque[float]] = {}
_INTERFACE_TIMES: dict[str, collections.deque[float]] = {}

# coalesce：同键进行中的请求共享一个 Future；成功后可选短期复用
_INFLIGHT: dict[tuple, Future] = {}
_RECENT: dict[tuple, tuple[float, object]] = {}

# 本地调用账本：{"days": {"YYYY-MM-DD": {interface: {calls, failures, peak1s}}}}
_USAGE = {"days": {}}
_USAGE_DIRTY = 0
_USAGE_LAST_FLUSH = 0.0


def _canonical_interface(label: str) -> str:
    """把完整路径归一成配额表里的 key：去掉 /open_api/v1.0/ 前缀与首尾斜杠。"""
    _load_quota_config()  # 按 mtime 热更新别名，改 JSON 不用重启
    value = str(label or "").strip()
    for prefix in (
        "/open_api/v1.0/",
        "open_api/v1.0/",
        "/open_api/v2/",
        "open_api/v2/",
        "/open_api/v3.0/",
        "open_api/v3.0/",
        "/open_api/2/",
        "open_api/2/",
        "/open_api/3/",
        "open_api/3/",
    ):
        if value.startswith(prefix):
            value = value[len(prefix) :]
            break
    value = value.lstrip("/").rstrip("/")
    if not value:
        return "unknown"
    return _ALIASES.get(value, value)


_QUOTA_CACHE: dict = {"mtime": None, "data": {"interfaces": {}, "aliases": {}}}
_ALIASES: dict[str, str] = {}


def _load_quota_config() -> dict:
    """读取平台配额配置（JSON），按 mtime 热更新，改文件不需要重启。"""
    global _ALIASES
    try:
        mtime = _QUOTA_PATH.stat().st_mtime
    except OSError:
        mtime = None
    if mtime is not None and _QUOTA_CACHE["mtime"] != mtime:
        try:
            raw = json.loads(_QUOTA_PATH.read_text("utf-8"))
            if isinstance(raw, dict):
                _QUOTA_CACHE["data"] = raw
                aliases = raw.get("aliases") or {}
                _ALIASES = {str(k): str(v) for k, v in aliases.items()} if isinstance(aliases, dict) else {}
        except (OSError, ValueError):
            logger.exception("读取平台配额配置失败：%s", _QUOTA_PATH)
        _QUOTA_CACHE["mtime"] = mtime
    return _QUOTA_CACHE["data"]


def _quota_map() -> dict[str, float]:
    interfaces = (_load_quota_config().get("interfaces") or {})
    result: dict[str, float] = {}
    for key, item in interfaces.items():
        if not isinstance(item, dict):
            continue
        try:
            qps = item.get("qps")
            if qps is not None:
                result[str(key)] = float(qps)
        except (TypeError, ValueError):
            continue
    return result


def _load_usage() -> dict:
    try:
        raw = json.loads(_USAGE_PATH.read_text("utf-8"))
        days = raw.get("days") if isinstance(raw, dict) else None
        if isinstance(days, dict):
            cutoff = (date.today() - timedelta(days=_USAGE_KEEP_DAYS)).isoformat()
            # 旧标签（如短名 uni_promotion/list）按别名并入统一接口 key，避免重复计数
            merged: dict[str, dict] = {}
            for day_key, items in days.items():
                if day_key < cutoff or not isinstance(items, dict):
                    continue
                target_day = merged.setdefault(day_key, {})
                for interface, item in items.items():
                    if not isinstance(item, dict):
                        continue
                    key = _canonical_interface(interface)
                    target = target_day.setdefault(key, {"calls": 0, "failures": 0, "peak1s": 0})
                    target["calls"] += int(item.get("calls") or 0)
                    target["failures"] += int(item.get("failures") or 0)
                    target["peak1s"] = max(target["peak1s"], int(item.get("peak1s") or 0))
            return {"days": merged}
    except (OSError, ValueError):
        pass
    return {"days": {}}


def _flush_usage(force: bool = False) -> None:
    """把内存账本原子写盘；调用方必须持有 _LOCK。"""
    global _USAGE_DIRTY, _USAGE_LAST_FLUSH
    now = time.monotonic()
    if not force:
        if _USAGE_DIRTY < _USAGE_FLUSH_EVERY and now - _USAGE_LAST_FLUSH < _USAGE_FLUSH_SECONDS:
            return
    payload = {"updatedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "days": _USAGE["days"]}
    tmp = _USAGE_PATH.with_suffix(".json.tmp")
    try:
        _USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), "utf-8")
        os.replace(tmp, _USAGE_PATH)
    except OSError:
        logger.exception("写入本地接口调用统计失败：%s", _USAGE_PATH)
    _USAGE_DIRTY = 0
    _USAGE_LAST_FLUSH = now


def _bump_usage(
    interface: str, failed: bool = False, peak: int | None = None, count_call: bool = True
) -> None:
    """累加当天接口调用计数；调用方必须持有 _LOCK。"""
    global _USAGE_DIRTY
    day = date.today().isoformat()
    item = _USAGE["days"].setdefault(day, {}).setdefault(
        interface, {"calls": 0, "failures": 0, "peak1s": 0}
    )
    if count_call:
        item["calls"] = int(item.get("calls") or 0) + 1
    if failed:
        item["failures"] = int(item.get("failures") or 0) + 1
    if peak is not None and peak > int(item.get("peak1s") or 0):
        item["peak1s"] = int(peak)
    _USAGE_DIRTY += 1
    _flush_usage()


def _wait_turn(essential: bool, deadline: float | None = None) -> None:
    """等待全局 QPS 间隔；40100 的冷却由 _wait_interface 按接口处理。"""
    while True:
        with _LOCK:
            now = time.monotonic()
            if _STATE["circuit_until"] > now and not essential:
                remaining = int(_STATE["circuit_until"] - now)
                raise CircuitOpenError(
                    f"千川接口连续限流，已熔断约 {remaining} 秒；"
                    "后台正在降速恢复，请稍后再试"
                )
            wait_until = _STATE["next_at"]
            if wait_until <= now:
                _STATE["next_at"] = now + _STATE["interval"]
                return
            delay = wait_until - now
        if deadline is not None and now + delay > deadline:
            raise WaitBudgetExceeded("全局 QPS 排队已超出本次请求的等待预算")
        time.sleep(min(delay, 0.2))


def _interface_ratio(interface: str) -> float:
    """接口可用的配额比例；默认 20%，个别高用量接口可在 JSON 里写 ratio=0.4。"""
    meta = (_load_quota_config().get("interfaces") or {}).get(interface) or {}
    try:
        value = float(meta.get("ratio") or _QUOTA_RATIO)
    except (TypeError, ValueError):
        value = _QUOTA_RATIO
    return min(0.8, max(0.05, value))


def _interface_interval(interface: str) -> float:
    """接口目标间隔：已知配额按 ratio（默认 20%）使用，未知配额保守 5 QPS。"""
    quota = _quota_map().get(interface)
    target = quota * _interface_ratio(interface) if quota else _UNKNOWN_INTERFACE_QPS
    target = min(target, 1.0 / _BASE_INTERVAL) if _BASE_INTERVAL > 0 else target
    return max(_INTERFACE_MIN_INTERVAL, 1.0 / max(0.1, target))


def _wait_interface(interface: str, deadline: float | None = None) -> None:
    """同一接口跨账户最小间隔 + 本接口 40100 冷却；不同接口互不阻塞。"""
    if _INTERFACE_MIN_INTERVAL <= 0:
        return
    interval = _interface_interval(interface)
    while True:
        with _LOCK:
            now = time.monotonic()
            cooldown_until = _INTERFACE_COOLDOWN.get(interface, 0.0)
            wait_until = max(
                _INTERFACE_NEXT.get(interface, 0.0),
                cooldown_until,
            )
            if wait_until <= now:
                _INTERFACE_NEXT[interface] = now + interval
                return
            delay = wait_until - now
            if cooldown_until > now:
                _METRICS["cooldownSeconds"] += min(delay, 0.2)
        if deadline is not None and now + delay > deadline:
            raise WaitBudgetExceeded(
                f"千川接口 {interface} 冷却中还剩 {delay:.0f} 秒，"
                "超过本次请求的等待预算"
            )
        time.sleep(min(delay, 0.2))


def set_label(label: str) -> None:
    """诊断：标记当前线程即将发出的请求属于哪条链路/接口。"""
    _THREAD.label = str(label or "")


def mark_background(flag: bool = True) -> None:
    """把当前线程标记为后台通道（补采/快照/对账等批量回源）。

    后台通道多一层 QPS 与并发闸门，确保成批回源时前台页面仍有配额可用。
    只作用于当前线程；线程池 worker 需要在 worker 内部（或 initializer）调用。
    """
    _THREAD.background = bool(flag)


def is_background() -> bool:
    return bool(getattr(_THREAD, "background", False))


def _wait_background_gate(deadline: float | None = None) -> None:
    """后台通道限速：后台请求按 ratio 分到的 QPS 排队，不占用前台预留额度。"""
    global _BG_NEXT
    while True:
        with _LOCK:
            now = time.monotonic()
            if _BG_NEXT <= now:
                _BG_NEXT = now + _BACKGROUND_INTERVAL
                return
            delay = _BG_NEXT - now
        if deadline is not None and now + delay > deadline:
            raise WaitBudgetExceeded("后台通道排队已超出本次请求的等待预算")
        time.sleep(min(delay, 0.2))
        with _LOCK:
            _METRICS["backgroundGateSeconds"] += min(delay, 0.2)


def _record_call(account: str, interface: str) -> None:
    """记录一次真实发车（已通过冷却、全局 QPS 与接口间隔），供统计与撞线还原。"""
    now = time.monotonic()
    _THREAD.account = account
    background = is_background()
    with _LOCK:
        _METRICS["backgroundCalls" if background else "foregroundCalls"] += 1
        _CALL_TIMES.append(now)
        queue = _ACCOUNT_TIMES.setdefault(account or "-", collections.deque(maxlen=5000))
        queue.append(now)
        iface_times = _INTERFACE_TIMES.setdefault(interface, collections.deque(maxlen=5000))
        iface_times.append(now)
        cutoff = now - 60.0
        while _CALL_TIMES and _CALL_TIMES[0] < cutoff:
            _CALL_TIMES.popleft()
        while queue and queue[0] < cutoff:
            queue.popleft()
        while iface_times and iface_times[0] < cutoff:
            iface_times.popleft()
        # 滚动 1 秒内的接口请求数（当前请求包含在内）
        peak = 0
        for item in reversed(iface_times):
            if item < now - 1.0:
                break
            peak += 1
        _bump_usage(interface, peak=peak)


def note_error(code: int | None) -> None:
    """记录一次业务失败（成功码 0 与 40100/429 不重复记账）。"""
    if not code or code in RATE_LIMIT_CODES:
        return
    interface = _canonical_interface(getattr(_THREAD, "label", "") or "")
    with _LOCK:
        _bump_usage(interface, failed=True, count_call=False)
        _flush_usage()


def note_rate_limited() -> None:
    """命中 40100/429：按接口独立计数，固定短冷却；连续 3 次只暂停本接口。

    旧版行为（1/2/4/8 秒指数退避 + 全局 streak + 连续 100 次全局熔断）已移除：
    40100 是接口总频控，一个接口撞线不应该让其它接口一起排队。
    """
    account = str(getattr(_THREAD, "account", "") or "")
    label = _canonical_interface(getattr(_THREAD, "label", "") or "")
    with _LOCK:
        now = time.monotonic()
        calls_1s = sum(1 for item in _CALL_TIMES if item >= now - 1.0)
        calls_5s = sum(1 for item in _CALL_TIMES if item >= now - 5.0)
        calls_60s = len(_CALL_TIMES)
        account_times = _ACCOUNT_TIMES.get(account or "-") or ()
        account_1s = sum(1 for item in account_times if item >= now - 1.0)
        account_5s = sum(1 for item in account_times if item >= now - 5.0)
        account_60s = len(account_times)
        interface_1s = sum(
            1 for item in (_INTERFACE_TIMES.get(label) or ()) if item >= now - 1.0
        )
        _bump_usage(label, failed=True, count_call=False)
        last_hit = _INTERFACE_LAST_HIT.get(label, 0.0)
        streak = _INTERFACE_STREAK.get(label, 0)
        if last_hit and now - last_hit >= _RECOVER_SECONDS:
            streak = 0  # 该接口长时间未撞线，连续计数归零
        streak += 1
        _INTERFACE_STREAK[label] = streak
        _INTERFACE_LAST_HIT[label] = now
        _STATE["hits"] += 1
        _STATE["last_hit"] = now
        if streak >= _STREAK_LIMIT:
            # 连续撞线达到上限：只暂停本接口，其它接口继续跑
            cooldown = _INTERFACE_PAUSE_SECONDS
        else:
            cooldown = max(
                0.1, _COOLDOWN_SECONDS + random.uniform(-_COOLDOWN_JITTER, _COOLDOWN_JITTER)
            )
        _INTERFACE_COOLDOWN[label] = now + cooldown
        _METRICS["rateLimited"] += 1
        qps = 1.0 / _STATE["interval"]

    logger.warning(
        "千川限流：只冷却本接口 %.1f 秒（该接口连续第 %s 次，全局 QPS≈%.1f，"
        "连续 %s 次后暂停该接口 %.0f 秒）"
        " label=%s account=%s interface1s=%s calls1s=%s calls5s=%s calls60s=%s"
        " account1s=%s account5s=%s account60s=%s",
        cooldown,
        streak,
        qps,
        _STREAK_LIMIT,
        _INTERFACE_PAUSE_SECONDS,
        label or "-",
        account or "-",
        interface_1s,
        calls_1s,
        calls_5s,
        calls_60s,
        account_1s,
        account_5s,
        account_60s,
    )


def note_ok() -> None:
    """成功响应：本接口的连续撞线计数立即归零，不影响其它接口。

    连续撞线触发的 45 秒长暂停也一并解除：既然此刻已有请求被平台正常受理，
    就不该再让其它线程（尤其是前台面板）为这段暂停空等 45 秒。
    短冷却（1.5 秒级）不在这里解除，仍按原节奏到期。
    """
    label = _canonical_interface(getattr(_THREAD, "label", "") or "")
    if not label:
        return
    lifted = 0.0
    with _LOCK:
        previous = _INTERFACE_STREAK.pop(label, 0)
        _INTERFACE_LAST_HIT.pop(label, None)
        until = _INTERFACE_COOLDOWN.get(label, 0.0)
        now = time.monotonic()
        if until - now > _COOLDOWN_SECONDS + _COOLDOWN_JITTER:
            lifted = until - now
            _INTERFACE_COOLDOWN.pop(label, None)
    if previous:
        logger.info("千川限流恢复：接口 %s 连续撞线计数归零（原为 %s 次）", label, previous)
    if lifted:
        logger.info(
            "千川限流提前解除：接口 %s 已有成功响应，撤销剩余 %.0f 秒暂停", label, lifted
        )


class slot:
    """占用一个回源名额；离开时释放。

    `account` 传入千川账户 ID；未知账户会与其它未知账户串行。
    `essential=False` 时，熔断期间直接抛 CircuitOpenError，不发请求。
    同账户同接口允许并发：40100 是接口总频控，不是账户级；并发由全局
    semaphore（8）与接口级 QPS（20）共同约束，分页 worker 才能真正并行。
    `max_wait` 为本次请求的等待预算（秒）：排队或冷却会超过预算时抛
    WaitBudgetExceeded，避免交互式读请求被 45 秒接口暂停拖到前端超时。
    """

    def __init__(self, account: str = "", essential: bool = False, max_wait: float | None = None):
        self.account = str(account or "").strip()
        self.essential = essential
        self.label = _canonical_interface(getattr(_THREAD, "label", "") or "")
        self._unknown_locked = False
        self._bg_slot = False
        # 后台线程（补采/快照/对账）走额外闸门；前台交互式请求只受全局 + 接口闸门约束
        self.background = is_background()
        # 交互式读路径的等待预算：排队/冷却会超过预算时直接抛错，不再阻塞请求线程
        self.deadline = (
            time.monotonic() + max(0.0, float(max_wait)) if max_wait is not None else None
        )

    def __enter__(self):
        started = time.perf_counter()
        if self.background:
            # 后台先过后台闸门与后台并发上限，再抢全局并发：前台永远有 4 个名额可用
            _wait_background_gate(self.deadline)
            _BG_SEMAPHORE.acquire()
            self._bg_slot = True
        if self.account and self.account not in _KNOWN_ACCOUNTS:
            _UNKNOWN_ACCOUNT_LOCK.acquire()
            self._unknown_locked = True
        try:
            _SEMAPHORE.acquire()
            try:
                _wait_turn(self.essential, self.deadline)
                _wait_interface(self.label, self.deadline)
                _record_call(self.account, self.label)
            except BaseException:
                _SEMAPHORE.release()
                raise
        except BaseException:
            if self._unknown_locked:
                _UNKNOWN_ACCOUNT_LOCK.release()
            if self._bg_slot:
                _BG_SEMAPHORE.release()
                self._bg_slot = False
            raise
        waited = time.perf_counter() - started
        with _LOCK:
            _METRICS["waitSeconds"] += waited
        return self

    def __exit__(self, exc_type, exc, tb):
        _SEMAPHORE.release()
        if self._unknown_locked:
            _UNKNOWN_ACCOUNT_LOCK.release()
        if self._bg_slot:
            _BG_SEMAPHORE.release()
            self._bg_slot = False
        return False


def open_url(
    request,
    timeout: float = 20,
    account: str = "",
    essential: bool = False,
    max_wait: float | None = None,
):
    """限流后的 urllib.urlopen，语义与原调用一致。"""
    if not getattr(_THREAD, "label", ""):
        set_label(urllib.parse.urlparse(request.full_url).path)
    with slot(account=account, essential=essential, max_wait=max_wait):
        started = time.perf_counter()
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        finally:
            _note_request_time(time.perf_counter() - started)


def open_keepalive(
    request,
    timeout: float = 20,
    account: str = "",
    essential: bool = False,
    max_wait: float | None = None,
):
    """限流后的长连接请求（走 http_pool），语义与 http_pool.open_url 一致。"""
    if not getattr(_THREAD, "label", ""):
        set_label(urllib.parse.urlparse(request.full_url).path)
    with slot(account=account, essential=essential, max_wait=max_wait):
        started = time.perf_counter()
        try:
            return http_pool.open_url(request, timeout=timeout)
        finally:
            _note_request_time(time.perf_counter() - started)


def _note_request_time(seconds: float) -> None:
    with _LOCK:
        _METRICS["requestSeconds"] += seconds
        _METRICS["calls"] += 1


def sleep_backoff(attempt: int, base: float = 0.5, cap: float = 8.0) -> float:
    """带抖动的指数退避；把重试等待计入计时账本。"""
    delay = min(cap, max(0.0, base) * (2 ** max(0, attempt - 1)))
    delay *= random.uniform(0.8, 1.2)
    if delay > 0:
        time.sleep(delay)
    with _LOCK:
        _METRICS["retrySleepSeconds"] += delay
    return delay


def metrics_snapshot(reset: bool = False) -> dict:
    """闸门等待 / 真实请求 / 重试 sleep / 发车数 / 40100 次数。"""
    with _LOCK:
        data = dict(_METRICS)
        if reset:
            for key in _METRICS:
                _METRICS[key] = 0
    return {key: (round(value, 3) if isinstance(value, float) else value) for key, value in data.items()}


def p95_snapshot(window_seconds: int = 3600) -> dict:
    """本地「每秒请求数」的 P95，与平台近30天频控用量同口径。

    平台口径（用户确认）：近30天每秒请求次数的 P95 ÷ 开发者 QPS 配额。
    本地只保留进程内滚动时间戳，因此这里算的是「最近 window_seconds 内、
    有请求的秒」的 P95；样本 <20 秒时标记 insufficient，不能当作 30 天结论。
    """
    now = time.monotonic()
    cutoff = now - max(60, int(window_seconds))
    result: dict[str, dict] = {}
    with _LOCK:
        quotas = _quota_map()
        for interface, times in _INTERFACE_TIMES.items():
            recent = [int(item) for item in times if item >= cutoff]
            if not recent:
                continue
            counts: dict[int, int] = {}
            for second in recent:
                counts[second] = counts.get(second, 0) + 1
            values = sorted(counts.values())
            n = len(values)
            index = max(0, min(n - 1, int(0.95 * n + 0.999999) - 1))
            p95 = values[index] if values else 0
            quota = quotas.get(interface)
            result[interface] = {
                "quota": quota,
                "p95RequestsPerSecond": p95,
                "p95Pct": round(p95 / quota * 100, 2) if quota else None,
                "peakRequestsPerSecond": max(values) if values else 0,
                "activeSeconds": n,
                "sufficient": n >= 20,
                "windowSeconds": max(60, int(window_seconds)),
            }
    return result


def circuit_open() -> bool:
    """当前是否处于熔断期；定时任务据此跳过本轮非必要回源。"""
    with _LOCK:
        return _STATE["circuit_until"] > time.monotonic()


def interface_cooldown_remaining(interface: str) -> float:
    """指定接口剩余的 40100 冷却秒数；用于调度器跳过长冷却、避免 worker 空睡。"""
    label = _canonical_interface(interface)
    with _LOCK:
        return max(0.0, _INTERFACE_COOLDOWN.get(label, 0.0) - time.monotonic())


def snapshot() -> dict:
    """供日志/接口展示当前闸门状态。"""
    with _LOCK:
        now = time.monotonic()
        active_cooldowns = {
            label: round(until - now, 1)
            for label, until in _INTERFACE_COOLDOWN.items()
            if until > now
        }
        return {
            "circuitOpen": _STATE["circuit_until"] > now,
            "circuitRemainingSeconds": round(max(0.0, _STATE["circuit_until"] - now), 1),
            "maxConcurrency": _MAX_CONCURRENCY,
            "backgroundQpsCap": round(1.0 / _BACKGROUND_INTERVAL, 2),
            "backgroundMaxConcurrency": _BACKGROUND_MAX_CONCURRENCY,
            "baseQps": round(1.0 / _BASE_INTERVAL, 2),
            "qps": round(1.0 / _STATE["interval"], 2),
            "interfaceMinIntervalSeconds": _INTERFACE_MIN_INTERVAL,
            "sameAccountInterfaceConcurrency": _MAX_CONCURRENCY,
            "cooldownSeconds": _COOLDOWN_SECONDS,
            "cooldownJitterSeconds": _COOLDOWN_JITTER,
            "interfaceStreakLimit": _STREAK_LIMIT,
            "interfacePauseSeconds": _INTERFACE_PAUSE_SECONDS,
            "interfaceCooldownSeconds": round(
                max([0.0] + list(active_cooldowns.values())), 1
            ),
            "interfaceCooldowns": active_cooldowns,
            "streak": max(_INTERFACE_STREAK.values(), default=0),
            "interfaceStreaks": dict(_INTERFACE_STREAK),
            "rateLimitHits": _STATE["hits"],
            "circuitOpens": _STATE["circuit_opens"],
            "knownAccountCount": len(_KNOWN_ACCOUNTS),
            "metrics": {
                "waitSeconds": round(_METRICS["waitSeconds"], 1),
                "requestSeconds": round(_METRICS["requestSeconds"], 1),
                "retrySleepSeconds": round(_METRICS["retrySleepSeconds"], 1),
                "cooldownSeconds": round(_METRICS["cooldownSeconds"], 1),
                "backgroundGateSeconds": round(_METRICS["backgroundGateSeconds"], 1),
                "calls": _METRICS["calls"],
                "foregroundCalls": _METRICS["foregroundCalls"],
                "backgroundCalls": _METRICS["backgroundCalls"],
            },
        }


def alerts() -> list[dict]:
    """当前限流健康告警，供监控/巡检直接消费。

    - critical：某接口正在 40100 冷却（含 45 秒接口暂停）；
    - warning：连续撞线接近阈值、或今日 1 秒峰值逼近该接口目标 QPS。
    """
    now = time.monotonic()
    items: list[dict] = []
    with _LOCK:
        cooldowns = {
            label: round(until - now, 1)
            for label, until in _INTERFACE_COOLDOWN.items()
            if until > now
        }
        streaks = dict(_INTERFACE_STREAK)
        usage_today = dict((_USAGE.get("days") or {}).get(date.today().isoformat()) or {})
    for label, remaining in sorted(cooldowns.items()):
        items.append(
            {
                "level": "critical",
                "kind": "cooldown",
                "interface": label,
                "remainingSeconds": remaining,
                "message": f"{label} 冷却中，剩余 {remaining:.0f} 秒",
            }
        )
    for label, streak in sorted(streaks.items()):
        if label in cooldowns or streak < max(1, _STREAK_LIMIT - 1):
            continue
        items.append(
            {
                "level": "warning",
                "kind": "streak",
                "interface": label,
                "streak": int(streak),
                "message": f"{label} 连续撞 40100 {streak} 次（{_STREAK_LIMIT} 次将暂停接口 {_INTERFACE_PAUSE_SECONDS:.0f} 秒）",
            }
        )
    for label, stat in sorted(usage_today.items()):
        peak = int(stat.get("peak1s") or 0)
        interval = _interface_interval(label)
        target = round(1.0 / interval, 1) if interval > 0 else 0
        if target and peak >= max(2.0, target * 0.8):
            items.append(
                {
                    "level": "warning",
                    "kind": "peak",
                    "interface": label,
                    "peak1s": peak,
                    "targetQps": target,
                    "message": f"{label} 今日 1 秒峰值 {peak}，已接近目标 {target} QPS",
                }
            )
    return items


def usage_snapshot(days: int = 30) -> dict:
    """每接口：平台配额 QPS、本地滚动 1 秒峰值、近 N 天调用数与用量占比。"""
    global _USAGE
    with _LOCK:
        _flush_usage(force=True)
        today = date.today()
        start = (today - timedelta(days=max(1, days) - 1)).isoformat()
        totals: dict[str, dict] = {}
        for day_key, items in _USAGE["days"].items():
            if day_key < start:
                continue
            for interface, item in items.items():
                target = totals.setdefault(
                    interface,
                    {"calls": 0, "failures": 0, "peak1s": 0, "callsToday": 0},
                )
                target["calls"] += int(item.get("calls") or 0)
                target["failures"] += int(item.get("failures") or 0)
                target["peak1s"] = max(target["peak1s"], int(item.get("peak1s") or 0))
                if day_key == today.isoformat():
                    target["callsToday"] += int(item.get("calls") or 0)

    quota_config = _load_quota_config()
    quota_items = quota_config.get("interfaces") or {}
    quotas = _quota_map()
    p95_map = p95_snapshot(3600)
    rows = []
    for interface in sorted(set(totals) | set(quotas) | set(quota_items)):
        meta = quota_items.get(interface) if isinstance(quota_items.get(interface), dict) else {}
        quota = quotas.get(interface)
        stat = totals.get(interface) or {"calls": 0, "failures": 0, "peak1s": 0, "callsToday": 0}
        usage_pct = None
        if quota and quota > 0:
            usage_pct = round(stat["calls"] / (quota * 86400 * max(1, days)) * 100, 4)
        target_qps = (
            min(1.0 / _BASE_INTERVAL, quota * _interface_ratio(interface))
            if quota
            else _UNKNOWN_INTERFACE_QPS
        )
        p95 = p95_map.get(interface) or {}
        rows.append(
            {
                "interface": interface,
                "platformQps": quota,
                "targetQps": round(target_qps, 2),
                "platformUsage30dPct": meta.get(
                    "platformUsage30dPct", meta.get("usage30dPct")
                ),
                "platformUsage30dPctAsOf": meta.get(
                    "platformUsage30dPctAsOf", meta.get("usage30dPctAsOf")
                ),
                "previousPlatformUsage30dPct": meta.get(
                    "previousPlatformUsage30dPct",
                    meta.get("previousUsage30dPct"),
                ),
                "raised": bool(meta.get("raised")),
                "ambiguous": bool(meta.get("ambiguous")),
                "note": meta.get("note") or "",
                "localPeak1s": stat["peak1s"],
                "localP95RequestsPerSecond": p95.get("p95RequestsPerSecond"),
                "localP95Pct": p95.get("p95Pct"),
                "p95ActiveSeconds": p95.get("activeSeconds", 0),
                "p95Sufficient": bool(p95.get("sufficient")),
                "callsToday": stat["callsToday"],
                "calls30d": stat["calls"],
                "failures30d": stat["failures"],
                "localUsage30dPct": usage_pct,
            }
        )
    return {
        "usageWindowDays": max(1, days),
        "usageStartDate": start,
        "usageNote": (
            "平台「近30天频控用量」= 每秒请求数 P95 / QPS 配额，每日10点更新；"
            "本地 localP95Pct 是最近1小时有请求秒的 P95，样本<20秒时不可比较。"
        ),
        "interfaces": rows,
    }


def coalesce(
    key: tuple, fn, ttl: float = 0.0, cache_if=None, max_wait: float | None = None
):
    """同键请求合并：并发调用只执行一次 fn，其它调用等待并共享结果。

    `ttl > 0` 时成功后短期复用；`cache_if(result)` 可进一步过滤（例如只缓存成功态），
    避免把失败结果缓存下来。`max_wait` 是跟随者等待共享结果的上限，超时抛
    WaitBudgetExceeded，交互式读路径用它避免被别的长请求连带拖住。
    """
    now = time.monotonic()
    with _LOCK:
        if ttl > 0:
            cached = _RECENT.get(key)
            if cached:
                expires_at, value = cached
                if expires_at > now:
                    return value
                _RECENT.pop(key, None)
        future = _INFLIGHT.get(key)
        leader = future is None
        if leader:
            future = Future()
            _INFLIGHT[key] = future

    if not leader:
        try:
            return future.result(
                timeout=float(max_wait) if max_wait is not None else 180
            )
        except FuturesTimeoutError as exc:
            raise WaitBudgetExceeded("等待同一上游查询的合并结果超出本次等待预算") from exc

    try:
        result = fn()
    except BaseException as exc:
        with _LOCK:
            _INFLIGHT.pop(key, None)
        future.set_exception(exc)
        raise
    with _LOCK:
        _INFLIGHT.pop(key, None)
        if ttl > 0 and (cache_if is None or cache_if(result)):
            _RECENT[key] = (time.monotonic() + ttl, result)
            # 简单清理，避免键无限增长
            if len(_RECENT) > 512:
                expired = [k for k, (exp, _) in _RECENT.items() if exp <= time.monotonic()]
                for k in expired:
                    _RECENT.pop(k, None)
    future.set_result(result)
    return result


_load_quota_config()
_USAGE = _load_usage()
