"""
中文字体加载：按平台回退查找可用 CJK 字体
都找不到就抛明确异常——绝不能用 Pillow 默认位图字体画中文（会全是方块）
"""
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from ..utils.logger import Logger

logger = Logger("Render.Fonts")

# 候选字体路径，按优先级排列
_FONT_CANDIDATES = [
    # Windows
    r"C:\Windows\Fonts\msyh.ttc",        # 微软雅黑
    r"C:\Windows\Fonts\msyhbd.ttc",      # 微软雅黑 Bold
    r"C:\Windows\Fonts\simhei.ttf",      # 黑体
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
]

# Bold 候选（优先用粗体文件，找不到就用常规字体放大模拟）
_BOLD_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]

_font_path: str | None = None
_bold_path: str | None = None


def _pick(candidates: list[str]) -> str | None:
    for p in candidates:
        if Path(p).exists():
            return p
    return None


def _ensure_fonts() -> None:
    global _font_path, _bold_path
    if _font_path is not None:
        return
    _font_path = _pick(_FONT_CANDIDATES)
    if _font_path is None:
        raise RuntimeError(
            "找不到任何中文字体（msyh/PingFang/NotoSansCJK），"
            "请在系统里装一款 CJK 字体，否则卡片中文会渲染成方块"
        )
    _bold_path = _pick(_BOLD_CANDIDATES) or _font_path
    logger.debug(f"使用字体: {_font_path} / bold={_bold_path}")


@lru_cache(maxsize=64)
def get_font(size: int, bold: bool = False):
    """获取指定字号的字体对象（带缓存）。找不到中文字体直接抛，不画豆腐块"""
    _ensure_fonts()
    path = _bold_path if bold else _font_path
    try:
        return ImageFont.truetype(path, size=size)
    except OSError as e:
        raise RuntimeError(f"中文字体 {path} 加载失败: {e}") from e
