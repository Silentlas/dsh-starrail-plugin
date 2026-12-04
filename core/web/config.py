"""面板监听配置：默认回环地址，端口可被环境变量 / 运行时注入覆盖。

优先级（resolve 时从高到低）：
  显式入参 > 运行时 configure() 注入 > 环境变量 > 默认值。

环境变量：
  STARRAIL_PANEL_HOST  监听地址，默认 127.0.0.1（仅本机回环，不对外暴露）
  STARRAIL_PANEL_PORT  监听端口，默认 8765；0 表示由系统分配临时端口（测试用）
"""
import os

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

_runtime_host: "str | None" = None
_runtime_port: "int | None" = None


def _norm_port(port) -> "int | None":
    """端口归一化；非法返回 None。0 保留（系统分配临时端口，仅测试/特殊场景）。"""
    try:
        p = int(port)
    except (TypeError, ValueError):
        return None
    if p == 0 or 1024 <= p <= 65535:
        return p
    return None


def configure(host: "str | None" = None, port: "int | None" = None) -> None:
    """供插件入口在 init 后注入面板配置（与 roost config 接线用）。"""
    global _runtime_host, _runtime_port
    if host is not None:
        _runtime_host = str(host).strip() or None
    if port is not None:
        _runtime_port = _norm_port(port)


def resolve(host: "str | None" = None, port: "int | None" = None) -> "tuple[str, int]":
    h = host or _runtime_host or os.environ.get("STARRAIL_PANEL_HOST") or DEFAULT_HOST
    p = _norm_port(port)
    if p is None:
        p = _norm_port(_runtime_port)
    if p is None:
        p = _norm_port(os.environ.get("STARRAIL_PANEL_PORT"))
    if p is None:
        p = DEFAULT_PORT
    return str(h).strip(), p
