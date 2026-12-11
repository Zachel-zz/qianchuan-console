"""千川 HTTP 长连接复用（标准库，无需新增依赖）。

标准库 urllib 每次 urlopen 都会新建 TCP + TLS；直播大屏一次首屏要打 20+ 次
千川接口，光握手就占几百毫秒。这里用 http.client 按线程缓存连接：同一线程内
连续请求复用同一条 keep-alive 连接，空闲或被服务端关闭时自动重连一次。

对外暴露 `open_url(request, timeout)`，签名与 `urllib.request.urlopen` 一致：
- 返回带 read()/status/headers 的响应对象，支持 with 语句；
- 非 2xx 依旧抛 `urllib.error.HTTPError`，连接级异常统一包成 `urllib.error.URLError`，
  这样调用方既有的 except 分支（HTTPError / URLError / TimeoutError）语义不变。
"""
from __future__ import annotations

import http.client
import io
import ssl
import threading
import urllib.error
import urllib.parse

_local = threading.local()


def _make_connection(parsed: urllib.parse.ParseResult, timeout: float):
    host = parsed.hostname
    if parsed.scheme == "https":
        return http.client.HTTPSConnection(
            host, parsed.port or 443, timeout=timeout, context=ssl.create_default_context()
        )
    return http.client.HTTPConnection(host, parsed.port or 80, timeout=timeout)


def _drop_connection() -> None:
    conn = getattr(_local, "conn", None)
    _local.conn = None
    _local.key = None
    if conn is not None:
        try:
            conn.close()
        except Exception:  # 关闭旧连接失败不影响后续请求
            pass


def _connection(parsed: urllib.parse.ParseResult, timeout: float):
    key = (parsed.scheme, parsed.hostname, parsed.port)
    conn = getattr(_local, "conn", None)
    if conn is not None and getattr(_local, "key", None) != key:
        _drop_connection()
        conn = None
    if conn is None:
        conn = _make_connection(parsed, timeout)
        _local.conn = conn
        _local.key = key
    conn.timeout = timeout
    return conn


class _Response:
    """已读完的响应：read() 可重复调用（调用方只会读一次）。"""

    def __init__(self, data: bytes, status: int, headers: dict, url: str):
        self._data = data
        self.status = status
        self.headers = headers
        self.url = url

    def read(self, *args, **kwargs) -> bytes:
        return self._data

    def getheaders(self):
        return list(self.headers.items())

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def close(self) -> None:
        return None


def open_url(request, timeout: float = 20):
    """与 urllib.request.urlopen 同语义，但复用同线程的 HTTP 长连接。"""
    url = request.full_url
    parsed = urllib.parse.urlparse(url)
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    headers = {key: value for key, value in request.header_items()}
    body = request.data
    method = request.get_method()

    last_error: Exception | None = None
    for attempt in range(2):
        conn = _connection(parsed, timeout)
        try:
            conn.request(method, target, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read()
            break
        except (http.client.HTTPException, OSError) as exc:
            # 复用的连接可能已被服务端静默关闭：丢掉它重建一次
            _drop_connection()
            last_error = exc
            if attempt == 1:
                raise urllib.error.URLError(str(exc)) from exc

    status = response.status
    response_headers = dict(response.getheaders())
    if not 200 <= status < 300:
        raise urllib.error.HTTPError(
            url,
            status,
            response.reason,
            response_headers,
            io.BytesIO(data),
        )
    return _Response(data, status, response_headers, url)


def close_thread_connection() -> None:
    """释放当前线程的连接（进程退出/线程结束时可选调用）。"""
    _drop_connection()
