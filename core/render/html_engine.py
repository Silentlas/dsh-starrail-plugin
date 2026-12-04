"""
HTML 渲染引擎：Playwright + 系统 Edge（channel="msedge"），浏览器单例复用。

契约：docs/0.3.0-渲染引擎接口约定.md 3.1。
- 禁止 `playwright install`、禁止下载 Chromium；只用本机已装的 Edge
- 单例：首次调用启动，后续复用；崩溃 / 超时后 reset 一次，由下次调用重建
- 页面：每次 new_page(viewport 720x1280, device_scale_factor=scale)，用完 close
- 内容：临时 html 落盘后 goto(file://) 导航（set_content 会拦 file:// 子资源）→ screenshot
- 超时阈值：min(12.0, budget.remaining() - 0.3)；budget 模块缺失容错为 12.0
- 超时 / 崩溃后不重试；任何失败不得让进程退出、不得写 stdout
"""
import os
import tempfile
import threading
import time
from pathlib import Path

from ..utils.logger import Logger
from .. import i18n
from . import assets

logger = Logger("Render.HTMLEngine")

HTML_TIMEOUT = 12.0
TOTAL_TIMEOUT = 13.5
CARD_W, CARD_H = 720, 1280
DEFAULT_SCALE = 2

# 卡型默认视口（契约 §5）：显式 size 覆盖优先，缺省按卡型表，再缺省 720×1280
SIZE_TABLE: dict[str, tuple[int, int]] = {
    "character": (720, 1280),
    "character_landscape": (1950, 813),
}
DEFAULT_SIZE: tuple[int, int] = (CARD_W, CARD_H)

# 图片等候上限（秒）：只等 <img> 解码，超时继续出占位，不拖命令预算
_IMG_WAIT_CAP = 0.5

# 体积口径（与契约二节对齐）：1x ≤1MB；2x 原始 PNG ≤3.7MB；base64 ≤5MB
PNG_LIMIT_1X = 1 * 1024 * 1024
PNG_LIMIT_2X = int(3.7 * 1024 * 1024)

# ---- 异常类型（契约冻结） ----


class RenderError(RuntimeError):
    """HTML 渲染失败的基类"""


class EngineUnavailable(RenderError):
    """playwright / jinja2 未装，或本机找不到 Edge"""


class EngineTimeout(RenderError):
    """HTML 渲染超过预算阈值"""


class AssetMissing(RenderError):
    """assets_required=True 时必需素材在本地缓存中缺失"""


class RenderSizeError(RenderError):
    """出图尺寸 / 体积异常（引擎侧兜底，超限降 scale 由 cards.dispatch 负责）"""


# ---- 单例状态 ----

_lock = threading.RLock()
_pw = None
_browser = None
_jinja_env = None
# 脏标记：超时/崩溃后不同步回收浏览器，仅标记，延后到下次渲染前有预算时再重建
_dirty = False
# 重建单例所需的最小剩余预算（秒）；低于此值本次直接走降级，不阻塞渲染线程
_REBUILD_MIN_BUDGET = 2.0
_stats = {"calls": 0, "last_ms": -1, "browser_reuse": False, "resets": 0}


def _templates_dir() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "templates"


def _edge_executable() -> str | None:
    """本机 Edge 路径；EDGE_PATH 环境变量可覆盖（测试指到不存在文件模拟无 Edge）。

    显式设置了 EDGE_PATH 即以它为准，不再回退默认路径；未设置时按常见安装位查找。
    """
    env = os.environ.get("EDGE_PATH")
    if env:
        return env if Path(env).exists() else None
    for candidate in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def _import_playwright():
    try:
        import playwright.sync_api as pw  # type: ignore
        return pw
    except ImportError as e:
        raise EngineUnavailable(f"playwright 未安装: {e}") from e


def _import_jinja():
    try:
        import jinja2  # type: ignore
        return jinja2
    except ImportError as e:
        raise EngineUnavailable(f"jinja2 未安装: {e}") from e


def available() -> tuple[bool, str]:
    """(可用, 不可用原因)；可用时原因串为空"""
    try:
        _import_jinja()
    except EngineUnavailable as e:
        return False, str(e)
    try:
        _import_playwright()
    except EngineUnavailable as e:
        return False, str(e)
    if _edge_executable() is None:
        return False, "未找到系统 Edge"
    return True, ""


def _get_env():
    global _jinja_env
    if _jinja_env is None:
        jinja2 = _import_jinja()
        _jinja_env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(_templates_dir())),
            autoescape=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )
    return _jinja_env


def _render_template(card_key: str, context: dict) -> str:
    env = _get_env()
    template = env.get_template(f"{card_key}.html.j2")
    return template.render(**context)


def _resolve_size(card_key: str, size: tuple[int, int] | None) -> tuple[int, int]:
    """视口尺寸：显式 size > 卡型表 > 默认 720×1280。"""
    if size:
        w, h = int(size[0]), int(size[1])
        if w > 0 and h > 0:
            return w, h
    return SIZE_TABLE.get(card_key, DEFAULT_SIZE)


def _write_temp_html(html: str) -> Path:
    """把渲染结果落到临时 html 文件，供 file:// 导航加载。

    set_content 注入的页面会把 file:// 子资源拦成空图（实测 naturalWidth=0），
    goto(file://) 下 <img> 与 CSS 背景图均可正常解码；临时目录用完即清。
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="sr_render_"))
    page_file = tmp_dir / "card.html"
    page_file.write_text(html, encoding="utf-8")
    return page_file


def _cleanup_temp(page_file: Path | None) -> None:
    if page_file is None:
        return
    try:
        page_file.unlink(missing_ok=True)
        page_file.parent.rmdir()
    except OSError:
        pass


_IMG_WAIT_JS = """() => new Promise(resolve => {
  const imgs = [...document.images];
  if (!imgs.length) return resolve();
  let n = imgs.length;
  const done = () => { if (--n <= 0) resolve(); };
  imgs.forEach(i => {
    if (i.complete) { done(); return; }
    i.addEventListener('load', done);
    i.addEventListener('error', done);
  });
  setTimeout(resolve, 500);
})"""


def _await_images(page: object, timeout_s: float) -> None:
    """ bounded 等待 <img> 解码；任何异常都吞掉，缺失素材由模板画占位。"""
    try:
        page.evaluate(_IMG_WAIT_JS, timeout=_IMG_WAIT_CAP * 1000)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"等候素材解码跳过: {e}")


def _resolve_timeout(timeout: float | None) -> float:
    base = HTML_TIMEOUT
    try:
        from ..utils import budget  # type: ignore
        remaining = budget.remaining()
        base = min(base, max(remaining - 0.3, 0.5))
    except Exception:
        # budget 模块尚未落地 / 导入失败：按 12.0s 容错
        pass
    if timeout is not None:
        base = min(base, max(float(timeout), 0.5))
    return base


def _ensure_browser() -> object:
    global _browser
    if _browser is not None:
        if _browser.is_connected():
            _stats["browser_reuse"] = True
            return _browser
        # 进程已崩溃/断开：丢死引用后冷启动，不阻塞关闭旧实例
        _browser = None
    _stats["browser_reuse"] = False
    launch_kwargs = {
        "channel": "msedge",
        "headless": True,
        "args": ["--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage"],
    }
    edge = _edge_executable()
    if edge:
        launch_kwargs["executable_path"] = edge
    _browser = _pw.chromium.launch(**launch_kwargs)
    return _browser


def _reset_browser() -> None:
    """关闭并清空浏览器 / Playwright 单例；resets 计数 +1。下次调用重建。"""
    global _browser, _pw
    _stats["resets"] += 1
    try:
        if _browser is not None:
            _browser.close()
    except Exception as e:  # 关闭失败不影响后续重建
        logger.debug(f"关闭浏览器失败: {e}")
    try:
        if _pw is not None:
            _pw.stop()
    except Exception as e:
        logger.debug(f"停止 playwright 失败: {e}")
    _browser = None
    _pw = None


def _mark_dirty() -> None:
    """超时/崩溃后只标记脏，不在渲染线程同步 close/stop（那一步可达数秒）。"""
    global _dirty
    _dirty = True


def _recover_if_dirty() -> None:
    """脏单例延后处置：不在渲染线程同步 close/stop（那一步可达数秒，违反 <1s 降级）。

    - 预算不足：保留 dirty 标记，本次继续走复用/快速降级；
    - 预算够：只做存活探测。浏览器仍连着就复用；已断开则丢弃死引用（不阻塞 close/
      stop），由 _ensure_browser 冷启动新实例。真正的回收留给 shutdown。
    """
    global _dirty, _browser
    if not _dirty:
        return
    try:
        from ..utils import budget  # type: ignore
        remaining = budget.remaining()
    except Exception:
        remaining = TOTAL_TIMEOUT
    if remaining < _REBUILD_MIN_BUDGET:
        logger.debug(f"预算不足({remaining:.1f}s)，跳过脏单例处置，等待下次渲染")
        return
    if _browser is not None and not _browser.is_connected():
        # 死浏览器：直接丢引用，不阻塞 close；旧进程由系统/下次 shutdown 回收
        _browser = None
    _dirty = False


def _classify_error(e: Exception) -> str:
    name = type(e).__name__
    if "Timeout" in name:
        return "timeout"
    if any(k in name for k in ("TargetClosed", "BrowserCrashed", "ConnectionClosed")):
        return "browser"
    return "other"


def render(card_key: str, context: dict, *, scale: int = DEFAULT_SCALE,
           timeout: float | None = None, assets_required: bool = False,
           size: tuple[int, int] | None = None) -> bytes:
    """渲染一张卡片，返回 PNG bytes。失败抛契约约定的异常类型，不重试。

    ``size`` 为 ``(w, h)`` 显式视口覆盖；缺省按 ``SIZE_TABLE`` 卡型表，
    表内没有再回落 720×1280。
    """
    global _pw
    ok, reason = available()
    if not ok:
        raise EngineUnavailable(reason)

    pw = _import_playwright()

    # 必需素材门禁：assets_required=True 时查不到本地素材直接抛 AssetMissing
    if assets_required:
        avatar_name = (context.get("avatar_name") or context.get("name")
                        or context.get("nickname"))
        if avatar_name and assets.get_avatar(str(avatar_name)) is None:
            assets.record_miss()
            raise AssetMissing(f"素材缺失: {avatar_name}")

    cw, ch = _resolve_size(card_key, size)
    ctx = dict(context or {})
    ctx = i18n.attach_to_context(ctx)
    ctx.setdefault("card_w", cw)
    ctx.setdefault("card_h", ch)
    # 卡片类型对外用中文标签，不外露英文 card key
    _card_kind_labels = {
        "character": "角色练度", "character_landscape": "角色练度",
        "account": "账号概览", "list": "角色列表",
        "reference": "参考面板", "tierlist": "强度榜", "guide": "角色攻略",
        "atlas_character": "角色图鉴", "atlas_lightcone": "光锥图鉴",
        "atlas_relic": "遗器图鉴", "rogue": "模拟宇宙", "abyss": "深渊",
        "gacha": "抽卡统计",
    }
    ctx.setdefault("card_kind", ctx.get("kind_label")
                    or _card_kind_labels.get(card_key, card_key))

    timeout_s = _resolve_timeout(timeout)
    t0 = time.monotonic()
    page = None
    temp_html: Path | None = None
    try:
        html = _render_template(card_key, ctx)
        temp_html = _write_temp_html(html)
        with _lock:
            _recover_if_dirty()
            if _pw is None:
                _pw = pw.sync_playwright().start()
            browser = _ensure_browser()
            page = browser.new_page(
                viewport={"width": cw, "height": ch},
                device_scale_factor=scale,
            )
            # file:// 导航：set_content 会拦 file:// 子资源，goto 临时 html 才可解码
            page.goto(temp_html.resolve().as_uri(), wait_until="load",
                      timeout=timeout_s * 1000)
            _await_images(page, timeout_s)
            png = page.screenshot(type="png", full_page=False)
        if not png:
            raise RenderSizeError("截图结果为空")
        _dirty = False
        _stats["calls"] += 1
        _stats["last_ms"] = int((time.monotonic() - t0) * 1000)
        return png
    except (EngineUnavailable, AssetMissing):
        raise
    except Exception as e:
        kind = _classify_error(e)
        if kind == "timeout":
            # 只标记脏，不同步回收；回收延后到下次渲染前有预算时
            _mark_dirty()
            raise EngineTimeout(f"HTML 渲染超时({timeout_s:.1f}s): {e}") from e
        if kind == "browser":
            _mark_dirty()
            raise RenderError(f"浏览器崩溃: {e}") from e
        raise RenderError(f"HTML 渲染失败: {e}") from e
    finally:
        if page is not None:
            try:
                page.close(timeout=1000)
            except Exception:
                pass
        _cleanup_temp(temp_html)


def stats() -> dict:
    return dict(_stats)


def warmup() -> dict:
    """
    预热：启动 Playwright + 系统 Edge，并开/关一张空白 720×1280 页面。
    目的是把首个命令的浏览器冷启动耗时摊到插件启动期，避免首条卡片卡预算。
    - 必须与后续 render() 跑在同一线程：Playwright 同步 API 对象绑定创建它的
      greenlet，跨线程复用浏览器会报「Cannot switch to a different thread」
    - 失败只记 warn，不影响插件启动；不渲染业务模板、不写 stdout、不碰协议回执
    - 单例与首次命令渲染共用 _lock
    """
    try:
        ok, reason = available()
        if not ok:
            logger.warn(f"渲染引擎预热跳过: {reason}")
            return {"ok": False, "reason": reason}
        pw = _import_playwright()
        global _pw
        with _lock:
            if _pw is None:
                _pw = pw.sync_playwright().start()
            browser = _ensure_browser()
            page = browser.new_page(
                viewport={"width": CARD_W, "height": CARD_H},
                device_scale_factor=1,
            )
            page.close()
        logger.info("渲染引擎预热完成（浏览器已启动）")
        return {"ok": True}
    except Exception as e:
        logger.warn(f"渲染引擎预热失败（不影响启动）: {type(e).__name__}: {e}")
        return {"ok": False, "reason": str(e)}


def shutdown() -> None:
    """关闭浏览器与 Playwright；可重复调用。"""
    global _dirty
    with _lock:
        _reset_browser()
        _dirty = False
