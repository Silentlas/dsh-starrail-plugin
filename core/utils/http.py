"""
统一 HTTP 层（F0-1）

行为契约（见 docs/命令清单-0.2.0.md 第六节）：
- TLS1.3 优先；遇 ``ssl.SSLError`` / ``RemoteDisconnected`` / 连接类
  ``requests.ConnectionError`` 时，用 TLS1.2 会话重试一次，总尝试 ≤ 2；
- 单次调用总预算 ≤ 8s；HTTP 4xx/5xx 是业务响应，不重试、不降级；
- 会话复用；可注入 session 工厂便于离线单测；
- 日志只记主机名 / 异常类型 / 握手版本，绝不记 Cookie、Authorization、完整 query。
"""
import http.client
import ssl
import threading
import time
from typing import Callable, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib.parse import urlparse

from .logger import Logger

logger = Logger("Http")

# 单次调用默认超时（秒）；硬总预算上限（秒）
DEFAULT_TIMEOUT = 6.0
TOTAL_BUDGET = 8.0

# 触发 TLS1.2 降级 / 重试的异常白名单。
# 注意：``requests.Timeout`` 不在白名单内——超时是服务端/链路慢，换 TLS 版本救不了。
_FALLBACK_EXC: tuple[type[BaseException], ...] = (
    ssl.SSLError,
    http.client.RemoteDisconnected,
    requests.ConnectionError,
)

_stats = {
    "requests": 0,
    "tls13_failures": 0,
    "tls12_fallbacks": 0,
    "last_tls_version": "",
    "last_fallback": False,
}
_lock = threading.Lock()

# 注入式 session 工厂：入参 tls12=True 时返回钉住 TLS1.2 的会话。
# 离线单测用它把会话替换成 mock；生产环境为 None，走内置复用会话。
_session_factory: Optional[Callable[[bool], requests.Session]] = None
_sessions: dict[bool, requests.Session] = {}


class _TLS12Adapter(HTTPAdapter):
    """把会话的 TLS 上限钉到 1.2（本机 OpenSSL 3.0.15 到部分 CDN 的 1.3 握手被中断）。"""

    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        ctx = ssl.create_default_context()
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        kwargs["ssl_context"] = ctx
        return super().init_poolmanager(connections, maxsize, block, **kwargs)


def _build_session(tls12: bool) -> requests.Session:
    session = requests.Session()
    if tls12:
        session.mount("https://", _TLS12Adapter())
    return session


def _get_session(tls12: bool) -> requests.Session:
    if _session_factory is not None:
        return _session_factory(tls12)
    with _lock:
        if tls12 not in _sessions:
            _sessions[tls12] = _build_session(tls12)
        return _sessions[tls12]


def _pin_tls12(session: requests.Session) -> requests.Session:
    """给调用方传入的会话挂上 TLS1.2 适配器（复用同一对象，便于离线测试打补丁）。"""
    session.mount("https://", _TLS12Adapter())
    return session


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc or "?"
    except Exception:  # noqa: BLE001 - 日志兜底，不能因解析失败影响主流程
        return "?"


def _negotiated_version(resp: requests.Response) -> str:
    """从响应连接里取实际协商的 TLS 版本；取不到返回空串。"""
    try:
        raw = getattr(resp, "raw", None)
        conn = getattr(raw, "connection", None) if raw is not None else None
        sock = getattr(conn, "sock", None) or getattr(conn, "socket", None)
        if sock is not None and hasattr(sock, "version"):
            version = sock.version()
            if version:
                return version
    except Exception:  # noqa: BLE001
        pass
    return ""


def _bump(key: str, delta: int = 1) -> None:
    with _lock:
        _stats[key] += delta


def request(
    method: str,
    url: str,
    *,
    params: Optional[dict] = None,
    json: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: float = DEFAULT_TIMEOUT,
    allow_tls12_fallback: bool = True,
    session: Optional[requests.Session] = None,
) -> requests.Response:
    """发起一次请求；必要时自动降级 TLS1.2 重试一次。"""
    deadline = time.monotonic() + min(timeout, TOTAL_BUDGET)
    primary = session if session is not None else _get_session(False)
    current = primary
    tls12 = False
    attempts = 0
    used_fallback = False
    last_exc: Optional[BaseException] = None

    with _lock:
        _stats["requests"] += 1

    while attempts < 2:
        if time.monotonic() >= deadline:
            # 总预算已用尽：不再发起第二次尝试，直接抛出最后一次异常
            assert last_exc is not None
            raise last_exc
        attempts += 1
        remaining = max(0.5, deadline - time.monotonic())
        try:
            resp = current.request(
                method, url,
                params=params, json=json, headers=headers, timeout=remaining,
            )
        except _FALLBACK_EXC as exc:
            last_exc = exc
            if not allow_tls12_fallback or attempts >= 2:
                raise
            _bump("tls13_failures")
            used_fallback = True
            tls12 = True
            logger.warn(
                f"TLS 握手失败，降级 TLS1.2 重试: host={_host(url)} "
                f"exc={type(exc).__name__} attempt={attempts}"
            )
            # 复用调用方会话对象（钉适配器）；未传会话则取内置 TLS1.2 会话
            current = _pin_tls12(primary) if session is not None else _get_session(True)
            continue
        except requests.Timeout:
            # 超时不在降级白名单，直接抛出，交由上层归类
            raise

        negotiated = _negotiated_version(resp)
        if not negotiated:
            # 取不到真实版本时，记录本次尝试的 TLS 上限作为兜底标注
            negotiated = "TLSv1.2" if tls12 else "TLSv1.3"

        with _lock:
            _stats["last_tls_version"] = negotiated
            _stats["last_fallback"] = used_fallback
            if used_fallback:
                _stats["tls12_fallbacks"] += 1
        return resp

    # 理论上不会走到这里：循环内要么 return 要么 raise
    assert last_exc is not None
    raise last_exc


def get(
    url: str,
    *,
    params: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: float = DEFAULT_TIMEOUT,
    allow_tls12_fallback: bool = True,
) -> requests.Response:
    return request(
        "GET", url, params=params, headers=headers,
        timeout=timeout, allow_tls12_fallback=allow_tls12_fallback,
    )


def post(
    url: str,
    *,
    json: Optional[dict] = None,
    params: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: float = DEFAULT_TIMEOUT,
    allow_tls12_fallback: bool = True,
) -> requests.Response:
    return request(
        "POST", url, json=json, params=params, headers=headers,
        timeout=timeout, allow_tls12_fallback=allow_tls12_fallback,
    )


def stats() -> dict:
    """返回本次进程内的 HTTP 统计快照（副本）。"""
    with _lock:
        return dict(_stats)


def configure(session_factory: Optional[Callable[[bool], requests.Session]] = None) -> None:
    """注入 / 重置 session 工厂（离线单测用）。"""
    global _session_factory
    _session_factory = session_factory
    with _lock:
        _sessions.clear()


def reset_stats() -> None:
    with _lock:
        for key in ("requests", "tls13_failures", "tls12_fallbacks"):
            _stats[key] = 0
        _stats["last_tls_version"] = ""
        _stats["last_fallback"] = False
