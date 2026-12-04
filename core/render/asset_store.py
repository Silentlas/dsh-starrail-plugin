"""
静态素材层（0.4.0 契约 §3）：索引 + 图片三源降级，本地缓存读写。

口径（契约 §3.1 / §3.3）：
- 图片三源顺序：镜像 assets/<rel> → jsDelivr 代理 assets/<rel> → 上游 raw <rel>；
  任一源成功即返回，全失败返回 None（模板画占位，不许抛）。
- 索引两源：镜像 /db/<lang>/<ep>.json → 上游 /index_new/<lang>/<ep>.json；
  索引带 TTL，拉取失败 / 解析失败时沿用旧缓存并 warn。
- 命令路径上只做本地命中判断；联网下载受 deadline 约束，到期立即返回 None。
- portrait（2048×2048，数 MB）只在后台 daemon 线程降采样到宽 ≤1024 存 jpg；
  命令线程只读已降采样的本地文件，读不到就用 preview。

缓存目录：dataDir/cache/starrailres/（环境变量 STARRAIL_ASSETS_DIR 可覆盖），
内部沿用 StarRailRes 原生相对路径布局（icon/...、image/...），素材不进仓库。
"""
import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

from ..utils import budget, http as http_layer
from ..utils.logger import Logger

logger = Logger("Render.AssetStore")

# ---- 三源配置（契约 §3.1）----
MIRROR = "https://vizualabstract.github.io/StarRailStaticAPI"
JSD = "https://cdn.jsdelivr.net/gh/vizualabstract/StarRailStaticAPI@main"
RAW = "https://raw.githubusercontent.com/Mar-7th/StarRailRes/master"

# 图片：镜像 → jsDelivr → raw 上游
_ASSET_SOURCES = (
    ("mirror", MIRROR + "/assets"),
    ("jsdelivr", JSD + "/assets"),
    ("raw", RAW),
)
# 索引：镜像 db/ → 上游 index_new/
_INDEX_SOURCES = (
    ("mirror", MIRROR + "/db"),
    ("raw", RAW + "/index_new"),
)

INDEX_EPS = ("characters", "light_cones", "relic_sets", "relics")
INDEX_TTL = 6 * 3600          # 索引缓存 6 小时
_INDEX_LOCK = threading.Lock()

# ---- portrait 后台策略（契约 §3.3）----
PORTRAIT_MAX_WIDTH = 1024
PORTRAIT_QUALITY = 88
PORTRAIT_TIMEOUT = 30.0       # 后台线程单次超时上限（秒）

# 已在后台处理中的立绘 id，避免重复线程
_PORTRAIT_RUNNING: set[str] = set()
_PORTRAIT_LOCK = threading.Lock()

_UA = "Mozilla/5.0"


def cache_dir() -> Path:
    """素材缓存目录。

    优先级：环境变量 STARRAIL_ASSETS_DIR > dataDir/cache/starrailres >
    项目内 data/cache/starrailres。目录不存在不预创建（读取语义）。
    """
    env_dir = os.environ.get("STARRAIL_ASSETS_DIR")
    if env_dir:
        return Path(env_dir)
    try:
        from ..utils import store as _store
        data_dir = Path(_store.get_store().db_path).parent
    except Exception:
        data_dir = Path(__file__).resolve().parent.parent.parent / "data"
    return data_dir / "cache" / "starrailres"


# ---------- 本地路径 ----------

def _normalize_rel(rel: str) -> str:
    """规整相对路径：反斜杠转正斜杠、去掉开头的 /"""
    return str(rel or "").replace("\\", "/").lstrip("/")


def _local_path(rel: str) -> Path:
    return cache_dir() / _normalize_rel(rel)


def _existing(path: Path) -> Optional[Path]:
    """本地文件存在且非空才返回，否则 None（不抛）"""
    try:
        if path.exists() and path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        pass
    return None


# ---------- 图片素材 ----------

def ensure_asset(rel_path: str, *, deadline: Optional[float] = None) -> Optional[Path]:
    """单个素材落缓存；尊重 deadline，到期立即返回 None。

    本地已有有效文件直接返回（不打网络）。全源失败返回 None。
    """
    path, _meta = ensure_asset_with_meta(rel_path, deadline=deadline)
    return path


def ensure_asset_with_meta(
    rel_path: str, *, deadline: Optional[float] = None
) -> tuple[Optional[Path], dict]:
    """同 ensure_asset，额外返回来源元信息（source/bytes/ms/cached），供验收报告用。"""
    rel = _normalize_rel(rel_path)
    meta = {"source": None, "bytes": 0, "ms": None, "cached": False, "attempts": []}
    if not rel:
        return None, meta

    local = _local_path(rel)
    hit = _existing(local)
    if hit is not None:
        meta.update(source="cache", bytes=hit.stat().st_size, ms=0.0, cached=True)
        return hit, meta

    if deadline is None:
        deadline = time.monotonic() + max(0.5, budget.remaining())
    if time.monotonic() >= deadline:
        logger.debug(f"素材预算已耗尽，跳过下载: {rel}")
        return None, meta

    for src_name, base in _ASSET_SOURCES:
        if time.monotonic() >= deadline:
            logger.debug(f"素材下载预算耗尽: {rel}")
            return None, meta
        url = f"{base}/{rel}"
        timeout = max(0.5, deadline - time.monotonic())
        t0 = time.monotonic()
        attempt = {"source": src_name, "url": url, "status": None,
                   "ms": None, "bytes": None, "error": None}
        try:
            resp = http_layer.get(url, headers={"User-Agent": _UA}, timeout=timeout)
            attempt["status"] = resp.status_code
            attempt["bytes"] = len(resp.content)
            attempt["ms"] = round((time.monotonic() - t0) * 1000, 1)
            if resp.status_code == 200 and resp.content:
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(resp.content)
                meta.update(source=src_name, bytes=len(resp.content),
                            ms=attempt["ms"], cached=False)
                meta["attempts"].append(attempt)
                logger.debug(f"素材命中 {src_name}: {rel} ({len(resp.content)}B)")
                return local, meta
            # 4xx/5xx 不重试，切下一个源
            meta["attempts"].append(attempt)
        except Exception as e:  # noqa: BLE001 - 素材降级不许抛
            attempt["error"] = f"{type(e).__name__}: {e}"
            attempt["ms"] = round((time.monotonic() - t0) * 1000, 1)
            meta["attempts"].append(attempt)
            logger.debug(f"素材源 {src_name} 请求失败: {type(e).__name__} {rel}")

    return None, meta


# ---------- 索引（契约 §3.1 第 1 步） ----------

def _index_cached(ep: str) -> Optional[Path]:
    return cache_dir() / "index" / f"{ep}.json"


def _load_cached_index(path: Path) -> Optional[dict]:
    """读旧缓存；文件缺失 / JSON 损坏一律返回 None（不抛）"""
    if not _existing(path):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (ValueError, OSError):
        return None


def _index_fresh(path: Path) -> bool:
    """缓存未过 TTL；取不到 mtime 视为不新鲜（走网络，失败再兜底旧缓存）"""
    try:
        age = time.time() - path.stat().st_mtime
        return 0 <= age < INDEX_TTL
    except OSError:
        return False


def sync_index(lang: str = "cn") -> dict:
    """拉取四类索引落缓存；带 TTL，失败沿用旧缓存。返回 {ep: dict}。"""
    out: dict[str, dict] = {}
    with _INDEX_LOCK:
        for ep in INDEX_EPS:
            cached = _index_cached(ep)
            old = _load_cached_index(cached)
            if _index_fresh(cached) and old is not None:
                out[ep] = old
                continue

            fetched: Optional[dict] = None
            for src_name, base in _INDEX_SOURCES:
                url = f"{base}/{lang}/{ep}.json"
                try:
                    resp = http_layer.get(url, headers={"User-Agent": _UA}, timeout=6.0)
                    if resp.status_code == 200 and resp.content:
                        parsed = resp.json()
                        if isinstance(parsed, dict):
                            fetched = parsed
                            break
                except Exception as e:  # noqa: BLE001 - 索引降级不许抛
                    logger.debug(f"索引源 {src_name} 失败: {ep} {type(e).__name__}")

            if isinstance(fetched, dict):
                try:
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    cached.write_text(
                        json.dumps(fetched, ensure_ascii=False), encoding="utf-8")
                except OSError as e:
                    logger.warn(f"索引落盘失败: {ep} {e}")
                out[ep] = fetched
            elif old is not None:
                logger.warn(f"索引 {ep} 拉取失败，沿用旧缓存")
                out[ep] = old
            else:
                logger.warn(f"索引 {ep} 不可用且无旧缓存")
                out[ep] = {}
    return out


# ---------- 角色 / 光锥 / 图标本地路径（契约 §3.2 / §3.4） ----------

def avatar_path(char_id: str) -> Optional[Path]:
    """角色头像：icon/character/<id>.png"""
    if not char_id:
        return None
    return _existing(cache_dir() / "icon" / "character" / f"{char_id}.png")


def preview_path(char_id: str) -> Optional[Path]:
    """角色预览图：image/character_preview/<id>.png（1x 允许使用）"""
    if not char_id:
        return None
    return _existing(cache_dir() / "image" / "character_preview" / f"{char_id}.png")


def portrait_path(char_id: str) -> Optional[Path]:
    """已降采样的立绘：image/character_portrait/<id>.jpg；未预热返回 None"""
    if not char_id:
        return None
    return _existing(cache_dir() / "image" / "character_portrait" / f"{char_id}.jpg")


def icon_path(rel_path: str) -> Optional[Path]:
    """光锥 / 遗器 / 属性 / 技能图标通用按相对路径取本地文件"""
    return _existing(_local_path(rel_path))


# ---------- portrait 后台预热（契约 §3.3，命令线程绝不下载立绘） ----------

def prepare_portrait(char_id: str) -> None:
    """后台 daemon 线程：下载（若本地无原图）→ 降采样到宽 ≤1024 → 存 jpg。

    已存在降采样 jpg 直接返回；同一 id 去重；任何异常只记日志，不阻塞命令路径。
    """
    if not char_id or portrait_path(str(char_id)) is not None:
        return
    with _PORTRAIT_LOCK:
        if char_id in _PORTRAIT_RUNNING:
            return
        _PORTRAIT_RUNNING.add(char_id)
    threading.Thread(
        target=_prepare_portrait_worker, args=(str(char_id),),
        daemon=True, name=f"portrait-{char_id}",
    ).start()


def _prepare_portrait_worker(char_id: str) -> None:
    try:
        deadline = time.monotonic() + PORTRAIT_TIMEOUT
        try:
            rel = f"image/character_portrait/{char_id}.png"
            src = ensure_asset(rel, deadline=deadline)
            if src is None or not src.exists():
                logger.debug(f"portrait 无可用素材: {char_id}")
                return
            if time.monotonic() >= deadline:
                logger.debug("portrait 预算耗尽，放弃降采样")
                return

            from PIL import Image
            img = Image.open(src)
            img.load()
            w, h = img.size
            if w > PORTRAIT_MAX_WIDTH:
                ratio = PORTRAIT_MAX_WIDTH / w
                img = img.resize(
                    (PORTRAIT_MAX_WIDTH, max(1, round(h * ratio))), Image.LANCZOS)
            out = (cache_dir() / "image" / "character_portrait" / f"{char_id}.jpg")
            out.parent.mkdir(parents=True, exist_ok=True)
            img.convert("RGB").save(
                out, "JPEG", quality=PORTRAIT_QUALITY, optimize=True)
            logger.debug(f"portrait 降采样完成: {char_id} {img.size} "
                         f"{out.stat().st_size}B")
        except Exception as e:  # noqa: BLE001 - 后台线程不许外抛
            logger.warn(f"portrait 后台处理失败: {char_id} {type(e).__name__}: {e}")
    finally:
        with _PORTRAIT_LOCK:
            _PORTRAIT_RUNNING.discard(char_id)
