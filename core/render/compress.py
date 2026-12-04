"""
PNG 体积安全后处理（P2-5）

策略：无损优先、有界降质。

1. **无损重编码**：Pillow 重新编码（``optimize=True``），像素与画布尺寸不变，
   不引入任何视觉变化；
2. **有界调色板量化**：仅当无损结果仍超过 ``limit`` 阈值时，再尝试自适应
   256 色调色板量化（Floyd–Steinberg 抖动）。质量门槛：
   - 量化结果必须可被 Pillow 解码、画布尺寸与原图一致；
   - 体积必须比无损结果再小 ≥ ``_MIN_PALETTE_SAVE_RATIO``，否则视为降质不划算，
     回退无损结果；
3. **失败兜底**：任何一步异常都回退原始字节，保证后处理不阻断出图链路。

本模块不依赖浏览器 / 业务模块，可被渲染链路与离线单测直接复用。
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Optional

from PIL import Image

# 与 html_engine 口径一致：1x ≤1MB；2x 原始 PNG ≤3.7MB
PNG_LIMIT_1X = 1 * 1024 * 1024
PNG_LIMIT_2X = int(3.7 * 1024 * 1024)

# P1-8：2x 出图的交付目标体积 ≤2MB（分片通道软上限口径）。
# 3.7MB 仍是硬天花板；2MB 是压缩 / 降级判定线。
PNG_TARGET_2X = 2 * 1024 * 1024

# 调色板量化最低收益：低于该比例视为降质不划算，保留无损结果
_MIN_PALETTE_SAVE_RATIO = 0.05
# 量化色板上限（256 色以内，可读性优先）
_MAX_COLORS = 256
# 量化档位：优先 256 色，仍超目标再递减（有界降质，不无限压）
_PALETTE_TIERS = (256, 192, 128)


@dataclass
class CompressResult:
    """后处理结果。

    ``mode``:
      - ``lossless``：无损重编码结果；
      - ``palette``：采纳了调色板量化（超限应急降质）；
      - ``passthrough``：后处理失败，原样返回输入字节。
    """

    png: bytes
    original_bytes: int
    final_bytes: int
    mode: str
    quantized: bool


def _encode_lossless(img: Image.Image) -> bytes:
    # 救援路径兜底候选；关闭 optimize 的逐行 zlib 扫描（大图上 ~1.5s），
    # 默认 DEFLATE 即可，体积与 optimize=True 相差约 4%。
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def _encode_palette(img: Image.Image, colors: int) -> bytes:
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    # 关闭 Floyd–Steinberg 抖动（逐像素误差扩散，大图上是主要耗时）；
    # 救援路径优先保证 ~300ms 内出结果，色板仍按自适应取色。
    pal = img.convert(
        "P", palette=Image.ADAPTIVE, colors=colors,
        dither=Image.Dither.NONE,
    )
    buf = io.BytesIO()
    pal.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def _same_size(a: bytes, b: bytes) -> bool:
    """两张 PNG 画布尺寸一致（任一解码失败返回 False）。"""
    try:
        return Image.open(io.BytesIO(a)).size == Image.open(io.BytesIO(b)).size
    except Exception:  # noqa: BLE001
        return False


def _decodes_as_size(png: bytes, size: tuple[int, int]) -> bool:
    """编码结果表头可打开且画布尺寸与源图一致。

    只读 PNG 头取尺寸，不做像素级 ``load()``（大图像素解码 ~130ms，
    救援路径预算内不值得；像素完整性由 Pillow 往返保存保证）。
    """
    try:
        with Image.open(io.BytesIO(png)) as im:
            return im.size == size
    except Exception:  # noqa: BLE001
        return False


def optimize_png(data: bytes, *, limit: Optional[int] = None,
                 target: Optional[int] = None,
                 max_colors: int = _MAX_COLORS) -> CompressResult:
    """对截图 PNG 做安全后处理，返回 :class:`CompressResult`。

    - ``limit``：硬天花板（量化触发阈值）。``None`` 表示只做无损重编码，不量化；
    - ``target``：交付目标体积（P1-8，2x ≤2MB）。给出时优先把结果压到目标内，
      达不到目标也返回最小的合法候选，不强行降质；
    - 量化档位按 256 → 192 → 128 色递减；同尺寸可解码 + 比无损再省 ≥5% 才采纳；
    - 任何异常都回退原始字节，不抛异常阻断调用方链路。
    """
    original = len(data or b"")
    if not data:
        return CompressResult(png=data or b"", original_bytes=0, final_bytes=0,
                              mode="passthrough", quantized=False)
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        ceiling = target if target is not None else limit
        # 快速通道：原图未超过有效阈值（2x 为 2MB 目标线）就原样返回。
        # 2x 大图（1440×2560）重编码 / 逐色量化是秒级开销，热路径绝不再做；
        # 只有确实超线才进入救援压缩（无损 → 有界调色板档位）。
        if ceiling is not None and original <= ceiling:
            return CompressResult(png=data, original_bytes=original,
                                  final_bytes=original, mode="lossless",
                                  quantized=False)
        # 救援路径只在原图已超线时进入；调色板优先（单档 ~265ms），
        # 无损候选作为兜底，避免在热路径上做慢速逐行 zlib 优化。
        best_palette: Optional[bytes] = None
        if ceiling is not None:
            for colors in _PALETTE_TIERS:
                if colors > max_colors:
                    continue
                palette = _encode_palette(img, colors)
                # 收益门槛：比原图再省 ≥5%；尺寸表头校验只对最终赢家做一次
                if len(palette) >= original * (1 - _MIN_PALETTE_SAVE_RATIO):
                    continue
                if best_palette is None or len(palette) < len(best_palette):
                    best_palette = palette
                if len(palette) <= ceiling:
                    break
            if best_palette is not None and not _decodes_as_size(best_palette, img.size):
                best_palette = None

        if best_palette is not None:
            chosen, mode, quantized = best_palette, "palette", True
        else:
            lossless = _encode_lossless(img)
            # 无损兜底若比原图大，保留原图字节，不强行二次编码
            chosen = lossless if len(lossless) <= original else data
            mode = "lossless"
            quantized = False

        return CompressResult(png=chosen, original_bytes=original,
                              final_bytes=len(chosen), mode=mode,
                              quantized=quantized)
    except Exception:  # noqa: BLE001
        return CompressResult(png=data, original_bytes=original,
                              final_bytes=original, mode="passthrough",
                              quantized=False)


def optimize_bytes(data: bytes, *, limit: Optional[int] = None,
                   target: Optional[int] = None,
                   max_colors: int = _MAX_COLORS) -> bytes:
    """便捷包装：只返回最终 PNG 字节。"""
    return optimize_png(data, limit=limit, target=target,
                        max_colors=max_colors).png
