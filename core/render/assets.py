"""
本地素材缓存读取（只读，不发任何网络请求）。

素材来源是 StarRailRes（AGPL-3.0），按红线不进 MIT 仓库；
运行时由其他流程把图片缓存到 dataDir/cache/starrailres（或环境变量
STARRAIL_ASSETS_DIR 指定的目录）。本模块只做本地文件查找：

  - 命中：返回 file:// URI，模板 <img> 直接引用
  - 未命中：返回 None，模板画渐变占位，不阻塞、不降级

目录结构约定（与 StarRailRes 仓库对齐，缺失子目录不报错）：
  cache/starrailres/avatar/<id>.png
  cache/starrailres/lightcone/<id>.png
  cache/starrailres/icon/<key>.png

由于卡片上下文只有中文名/昵称、没有资源 id，这里按文件名 stem 做
不区分大小写的宽松匹配；匹配不到就返回 None。
"""
import os
import re
from pathlib import Path

from ..utils.logger import Logger

logger = Logger("Render.Assets")

_MISS = 0


def cache_dir() -> Path:
    """素材缓存目录。

    优先级：环境变量 STARRAIL_ASSETS_DIR > dataDir/cache/starrailres >
    项目内 data/cache/starrailres。目录不存在不创建（只读语义）。
    """
    env_dir = os.environ.get("STARRAIL_ASSETS_DIR")
    if env_dir:
        return Path(env_dir)

    data_dir: Path | None = None
    try:
        # 惰性读 store 的 dataDir；store 未初始化 / 导入失败时走兜底
        from ..utils import store as _store
        data_dir = Path(_store.get_store().db_path).parent
    except Exception:
        data_dir = None
    if data_dir is None:
        data_dir = Path(__file__).resolve().parent.parent.parent / "data"
    return data_dir / "cache" / "starrailres"


def _normalize(key: str) -> str:
    """归一化匹配键：去空白与符号，保留中英文/数字/连字符，转小写"""
    text = re.sub(r"[^\w一-龥-]", "", str(key or ""), flags=re.U)
    return text.lower()


def _find(name: str, subdir: str | None) -> Path | None:
    base = cache_dir()
    if not base.exists():
        return None
    target = _normalize(name)
    if not target:
        return None
    search_root = base / subdir if subdir else base
    if not search_root.exists():
        return None
    for ext in ("*.png", "*.webp", "*.jpg", "*.jpeg"):
        for path in search_root.rglob(ext):
            if _normalize(path.stem) == target:
                return path
    return None


def _to_uri(path: Path) -> str:
    return path.resolve().as_uri()


def _normalize_rel(rel: str) -> str:
    """素材相对路径规整：反斜杠转正斜杠、去掉开头的 /"""
    return str(rel or "").replace("\\", "/").lstrip("/")


def _existing(path: Path) -> Path | None:
    try:
        if path.exists() and path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        pass
    return None


def _precise_uri(rel: str) -> str | None:
    """按 StarRailRes 原生相对路径精确取本地文件；未命中返回 None"""
    rel = _normalize_rel(rel)
    if not rel:
        return None
    path = _existing(cache_dir() / rel)
    return _to_uri(path) if path else None


def get_avatar(name: str) -> str | None:
    """按角色名查头像缓存；未命中返回 None（模板画渐变占位）"""
    if not name:
        return None
    path = _find(name, "avatar")
    return _to_uri(path) if path else None


def get_icon(key: str) -> str | None:
    """按图标 key 查缓存（属性 / 命途 / 光锥图标等）；未命中返回 None"""
    if not key:
        return None
    path = _find(key, "icon")
    return _to_uri(path) if path else None


# ---------- 0.4.0 契约 §3.4：按 id / 相对路径精确取 URI ----------
# 与上方按名字 stem 的模糊匹配并存：精确路径优先，模糊匹配保留作兜底。

# 遗器部位编号 1-6 → 文件名后缀（4 件套 slot 0-3，位面套 0-1）
_RELIC_SLOT_SUFFIX = {1: 0, 2: 1, 3: 2, 4: 3, 5: 0, 6: 1}


def get_avatar_uri(char_id: str) -> str | None:
    """角色头像 icon/character/<id>.png"""
    if not char_id:
        return None
    return _precise_uri(f"icon/character/{char_id}.png")


def get_preview_uri(char_id: str) -> str | None:
    """角色预览图 image/character_preview/<id>.png"""
    if not char_id:
        return None
    return _precise_uri(f"image/character_preview/{char_id}.png")


def get_portrait_uri(char_id: str) -> str | None:
    """已降采样立绘 image/character_portrait/<id>.jpg；未预热返回 None"""
    if not char_id:
        return None
    return _precise_uri(f"image/character_portrait/{char_id}.jpg")


def get_lightcone_uri(lc_id: str) -> str | None:
    """光锥图标 icon/light_cone/<id>.png"""
    if not lc_id:
        return None
    return _precise_uri(f"icon/light_cone/{lc_id}.png")


def get_relic_uri(set_id: str, slot: int) -> str | None:
    """遗器图标 icon/relic/<set_id>_<suffix>.png；slot 为部位编号 1-6"""
    if not set_id:
        return None
    suffix = _RELIC_SLOT_SUFFIX.get(int(slot), 0)
    return _precise_uri(f"icon/relic/{set_id}_{suffix}.png")


def get_prop_uri(rel_path: str) -> str | None:
    """通用相对路径（属性 / 命途 / 技能 / 遗器本体图标等）"""
    return _precise_uri(rel_path)


def record_miss() -> None:
    """记一次素材未命中（供引擎 stats 观测）"""
    global _MISS
    _MISS += 1


def miss_count() -> int:
    return _MISS


def reset_stats() -> None:
    global _MISS
    _MISS = 0
