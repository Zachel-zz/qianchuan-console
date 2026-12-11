"""千川 access_token 解析与自动续期：配置优先，其次数据库凭据，最后本地 token 文件。

自动续期只作用于 token 文件来源（`.env` 的静态 token 与 credentials 表不参与）：
- 距离 `access_expires_at` 不足 30 分钟时，用 `refresh_token` 换新并原子回写；
- 进程内锁 + 跨进程文件锁，保证同一时刻只有一个进程真正发起刷新，
  避免 KeepAlive 与计划任务同时刷新导致 refresh_token 互相作废；
- 失败不静默：WARNING 日志 + `token_status()` 供 live-board status 暴露，
  并进入 5 分钟冷却，避免把 refresh_token 刷废。
"""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.models.advertising import Credential

logger = logging.getLogger(__name__)

REFRESH_THRESHOLD_SECONDS = 30 * 60
REFRESH_COOLDOWN_SECONDS = 5 * 60
REFRESH_URL = "https://ad.oceanengine.com/open_api/oauth2/refresh_token/"
REFRESH_TIMEOUT_SECONDS = 20
LOCK_STALE_SECONDS = 180
DEFAULT_ACCESS_TTL = 24 * 60 * 60
DEFAULT_REFRESH_TTL = 30 * 24 * 60 * 60

_CACHE = {"at": 0.0, "value": ""}
_REFRESH_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_NEXT_ATTEMPT_AT = 0.0
_STATE: dict = {
    "state": "unknown",  # ok | expiring | refresh_failed | expired | static
    "source": "",  # env | db | file
    "accessExpiresAt": None,
    "refreshExpiresAt": None,
    "lastRefreshAt": None,
    "lastAttemptAt": None,
    "consecutiveFailures": 0,
    "lastError": "",
}


def _set_state(**kwargs) -> None:
    with _STATE_LOCK:
        _STATE.update(kwargs)


def _bump_failure(error: str) -> None:
    with _STATE_LOCK:
        _STATE["state"] = "refresh_failed"
        _STATE["consecutiveFailures"] = int(_STATE["consecutiveFailures"]) + 1
        _STATE["lastAttemptAt"] = datetime.now().isoformat(timespec="seconds")
        _STATE["lastError"] = error


def _iso(ts) -> str | None:
    try:
        value = int(ts)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(value).isoformat(timespec="seconds")


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def token_status() -> dict:
    """供 live-board status 暴露的 token 状态（不含密钥）。"""
    with _STATE_LOCK:
        state = dict(_STATE)
    expires = state.get("accessExpiresAt")
    seconds_left = None
    if expires:
        seconds_left = _int(expires) - int(time.time())
    state["secondsLeft"] = seconds_left
    state["refreshThresholdSeconds"] = REFRESH_THRESHOLD_SECONDS
    return state


def _token_path() -> Path | None:
    if not settings.qc_token_file:
        return None
    return Path(settings.qc_token_file)


def _read_token_file(path: Path | None = None) -> dict:
    path = path or _token_path()
    if path is None:
        return {}
    try:
        # 该文件可能被记事本 / PowerShell 写回带 BOM 的 UTF-8，utf-8-sig 兼容两种情况
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        logger.warning("读取千川 token 文件失败: %s", exc)
        return {}


def _atomic_write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _acquire_file_lock(lock_path: Path) -> bool:
    """O_EXCL 创建锁文件；超过 180 秒视为残留锁并接管。"""
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.close(fd)
        return True
    except FileExistsError:
        try:
            age = time.time() - lock_path.stat().st_mtime
        except OSError:
            return False
        if age <= LOCK_STALE_SECONDS:
            return False
        try:
            lock_path.unlink()
        except OSError:
            return False
        logger.warning("接管过期刷新锁：%s（已存在 %ss）", lock_path.name, int(age))
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            os.close(fd)
            return True
        except OSError:
            return False


def _release_file_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except OSError:
        pass


def _post_refresh(app_id: str, secret: str, refresh_token: str) -> tuple[dict, str]:
    payload = json.dumps(
        {
            "app_id": app_id,
            "secret": secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        REFRESH_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=REFRESH_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return {}, f"HTTP {exc.code}: {raw[:300]}"
    except Exception as exc:  # noqa: BLE001
        return {}, f"{type(exc).__name__}: {exc}"

    code = body.get("code")
    if code != 0:
        message = body.get("message") or body.get("msg") or ""
        return {}, f"code={code} message={message}"
    data = body.get("data") or {}
    if not data.get("access_token") or not data.get("refresh_token"):
        return {}, "code=0 但未返回 access_token / refresh_token"
    return data, ""


def _refresh_file_token(path: Path, current: dict, now: int) -> None:
    """在双重锁保护下真正刷新一次。失败只记状态，不重试。"""
    global _NEXT_ATTEMPT_AT
    if now < _NEXT_ATTEMPT_AT:
        return
    if not settings.qc_app_secret:
        _NEXT_ATTEMPT_AT = now + REFRESH_COOLDOWN_SECONDS
        _bump_failure("缺少 QC_APP_SECRET，无法自动刷新")
        logger.warning("千川 token 即将过期但未配置 QC_APP_SECRET，无法自动续期")
        return

    lock_path = path.with_suffix(path.suffix + ".lock")
    with _REFRESH_LOCK:
        if not _acquire_file_lock(lock_path):
            # 另一个进程正在刷新：本轮直接用文件里的旧 token，下一轮再读新的
            logger.info("另一个进程正在刷新千川 token，本次跳过")
            return
        try:
            fresh = _read_token_file(path) or current
            fresh_exp = _int(fresh.get("access_expires_at"))
            if fresh_exp and fresh_exp - int(time.time()) > REFRESH_THRESHOLD_SECONDS:
                # 拿锁期间别的进程已经刷完了
                return
            refresh_token = str(fresh.get("refresh_token") or "")
            app_id = str(fresh.get("app_id") or settings.qc_app_id or "")
            if not refresh_token or not app_id:
                _NEXT_ATTEMPT_AT = int(time.time()) + REFRESH_COOLDOWN_SECONDS
                _bump_failure("token 文件缺少 refresh_token 或 app_id")
                logger.warning("千川 token 无法刷新：缺少 refresh_token 或 app_id")
                return
            data, error = _post_refresh(app_id, settings.qc_app_secret, refresh_token)
            if error:
                _NEXT_ATTEMPT_AT = int(time.time()) + REFRESH_COOLDOWN_SECONDS
                _bump_failure(error)
                logger.warning("千川 token 自动刷新失败：%s", error)
                return

            now = int(time.time())
            access_ttl = _int(data.get("expires_in")) or DEFAULT_ACCESS_TTL
            refresh_ttl = _int(data.get("refresh_token_expires_in")) or DEFAULT_REFRESH_TTL
            fresh.update(
                {
                    "access_token": str(data["access_token"]),
                    "refresh_token": str(data["refresh_token"]),
                    "access_expires_at": now + access_ttl,
                    "refresh_expires_at": now + refresh_ttl,
                    "updated_at": now,
                }
            )
            _atomic_write(path, fresh)
            _CACHE["at"] = 0.0  # 让下一次取用立刻读到新 token

            with _STATE_LOCK:
                _STATE.update(
                    {
                        "state": "ok",
                        "source": "file",
                        "accessExpiresAt": fresh["access_expires_at"],
                        "refreshExpiresAt": fresh["refresh_expires_at"],
                        "lastRefreshAt": datetime.now().isoformat(timespec="seconds"),
                        "lastAttemptAt": datetime.now().isoformat(timespec="seconds"),
                        "consecutiveFailures": 0,
                        "lastError": "",
                    }
                )
            _NEXT_ATTEMPT_AT = 0.0
            logger.info(
                "千川 token 已自动续期：access 有效 %ss，refresh 有效 %ss",
                access_ttl,
                refresh_ttl,
            )
            return
        finally:
            _release_file_lock(lock_path)


def _update_state_from_file(data: dict) -> None:
    access_exp = _int(data.get("access_expires_at"))
    refresh_exp = _int(data.get("refresh_expires_at"))
    left = access_exp - int(time.time()) if access_exp else None
    if left is None:
        state = "ok"
    elif left <= 0:
        state = "expired"
    elif left <= REFRESH_THRESHOLD_SECONDS:
        state = "expiring"
    else:
        state = "ok"
    with _STATE_LOCK:
        failures = int(_STATE["consecutiveFailures"])
        if failures and state in {"expired", "expiring"}:
            state = "refresh_failed"
        _STATE.update(
            {
                "state": state,
                "source": "file",
                "accessExpiresAt": access_exp or None,
                "refreshExpiresAt": refresh_exp or None,
            }
        )


def _file_token() -> str:
    path = _token_path()
    if path is None:
        return ""
    data = _read_token_file(path)
    if not data:
        return ""
    access_exp = _int(data.get("access_expires_at"))
    if access_exp and access_exp - int(time.time()) <= REFRESH_THRESHOLD_SECONDS:
        _refresh_file_token(path, data, int(time.time()))
        data = _read_token_file(path) or data
    _update_state_from_file(data)
    return str(data.get("access_token") or "")


def resolve_access_token(db) -> str:
    if settings.qc_access_token:
        _set_state(state="static", source="env")
        return settings.qc_access_token
    now = time.time()
    if _CACHE["value"] and now - _CACHE["at"] < 60:
        return _CACHE["value"]
    row = db.scalars(
        select(Credential)
        .where(Credential.platform == "qianchuan")
        .order_by(Credential.id.desc())
    ).first()
    if row and row.access_token:
        expires = row.expires_at
        left = None
        if expires:
            left = int((expires - datetime.now()).total_seconds())
        _set_state(
            state="expired" if (left is not None and left <= 0) else "ok",
            source="db",
            accessExpiresAt=_iso(expires.timestamp()) if expires else None,
            refreshExpiresAt=None,
        )
        _CACHE.update({"at": now, "value": row.access_token})
        return row.access_token
    token = _file_token()
    _CACHE.update({"at": now, "value": token})
    return token
