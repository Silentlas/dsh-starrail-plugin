"""本地只读 HTTP 面板服务（标准库，无重依赖）。

- 默认绑定 127.0.0.1 回环；端口经 config.resolve 解析；
- 只暴露 GET 只读路由；POST/PUT/DELETE/PATCH 一律 405；
- 服务在后台 daemon 线程运行，与 NDJSON 协议通道互不干扰；
- 访问日志走 logger（stderr），不写 stdout。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from ..utils.logger import Logger
from . import config
from .snapshot import collect_snapshot, render_html

logger = Logger("WebPanel")

_PLUGIN_META = Path(__file__).resolve().parent.parent.parent / "plugin.json"


def _plugin_version() -> str:
    """版本号动态读取 plugin.json，避免在代码里硬编码导致版本漂移。"""
    try:
        meta = json.loads(_PLUGIN_META.read_text(encoding="utf-8"))
        return str(meta.get("version", "未知"))
    except Exception:
        return "未知"


_server: Optional[ThreadingHTTPServer] = None
_thread: Optional[threading.Thread] = None
_lock = threading.Lock()


class _PanelHandler(BaseHTTPRequestHandler):
    server_version = f"StarrailPanel/{_plugin_version()}"
    protocol_version = "HTTP/1.0"

    # ---- 日志重定向到 stderr logger，绝不写 stdout ----
    def log_message(self, fmt, *args):
        logger.debug("panel http: " + fmt % args)

    def log_error(self, fmt, *args):
        logger.warn("panel http error: " + fmt % args)

    # ---- 响应工具 ----
    def _send_json(self, obj: dict, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, body: str, status: int = 200) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _readonly(self) -> None:
        self._send_json(
            {"error": "read-only panel: 写操作已禁用，面板默认只读且未开放管理操作"},
            405,
        )

    # ---- 路由 ----
    def _route_get(self, path: str) -> None:
        snap = collect_snapshot()
        if path == "/":
            self._send_html(render_html(snap))
            return
        if path == "/api/summary":
            self._send_json(snap)
            return
        if path == "/api/accounts":
            self._send_json({"accounts": snap["accounts"]})
            return
        if path == "/api/usage":
            self._send_json({"usage": snap["usage"]})
            return
        if path == "/api/cache":
            self._send_json({"cache": snap["cache"]})
            return
        if path == "/api/status":
            self._send_json({"meta": snap["meta"], "selfcheck": snap["selfcheck"]})
            return
        self._send_json({"error": "not found"}, 404)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            self._route_get(path)
        except Exception as e:
            logger.error("面板路由处理失败", e)
            self._send_json({"error": "internal error"}, 500)

    def do_HEAD(self) -> None:
        self._route_get(self.path.split("?", 1)[0])

    def do_POST(self) -> None:
        self._readonly()

    def do_PUT(self) -> None:
        self._readonly()

    def do_DELETE(self) -> None:
        self._readonly()

    def do_PATCH(self) -> None:
        self._readonly()

    def do_OPTIONS(self) -> None:
        self._readonly()


# ---- 生命周期 ----

def start_panel(host: Optional[str] = None, port: Optional[int] = None) -> dict:
    """启动面板（幂等）。返回 ``{ok, url, host, port, already_running}``。"""
    global _server, _thread
    with _lock:
        if _server is not None:
            h, p = _server.server_address[:2]
            return {"ok": True, "already_running": True,
                    "url": f"http://{h}:{p}/", "host": h, "port": p}

        h, p = config.resolve(host, port)
        try:
            httpd = ThreadingHTTPServer((h, p), _PanelHandler)
        except OSError as e:
            logger.warn(f"面板端口绑定失败 {h}:{p}: {e}")
            return {"ok": False, "already_running": False,
                    "error": f"端口 {p} 绑定失败：{type(e).__name__}"}

        httpd.daemon_threads = True
        _server = httpd
        _thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True,
        )
        _thread.start()
        actual_host, actual_port = httpd.server_address[:2]
        url = f"http://{actual_host}:{actual_port}/"
        logger.info(f"只读管理面板已启动: {url}")
        return {"ok": True, "already_running": False,
                "url": url, "host": actual_host, "port": actual_port}


def stop_panel() -> None:
    """停止面板（测试 / 插件 shutdown 用）。"""
    global _server, _thread
    with _lock:
        if _server is None:
            return
        httpd, thread = _server, _thread
        _server, _thread = None, None
    try:
        httpd.shutdown()
        httpd.server_close()
        if thread is not None:
            thread.join(timeout=3)
    except Exception as e:
        logger.warn(f"面板停止异常: {e}")


def is_running() -> bool:
    return _server is not None


def panel_url() -> Optional[str]:
    if _server is None:
        return None
    h, p = _server.server_address[:2]
    return f"http://{h}:{p}/"
