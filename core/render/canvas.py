"""
Card 画布：圆角卡片 + 自动排版
所有尺寸以逻辑像素计，高度自适应（to_png 时才裁剪到真实内容高度）
画布不够时动态扩容（paste 旧图到新画布），不静默丢内容；
高度超过 P.MAX_HEIGHT 上限时抛 CardTooLargeError，由调用方降级纯文本
"""
import io
from typing import Optional, Tuple

from PIL import Image, ImageDraw

from . import palette as P
from .fonts import get_font
from ..utils.logger import Logger

logger = Logger("Render.Canvas")

_INIT_HEIGHT = 1600


class CardTooLargeError(RuntimeError):
    """卡片内容高度超过 MAX_HEIGHT 上限。

    渲染链路必须捕获并降级纯文本，不允许继续出一张裁掉尾部的图。
    """

    def __init__(self, needed: int, limit: int):
        self.needed = needed
        self.limit = limit
        super().__init__(
            f"卡片内容需要 {needed}px，超过画布高度上限 {limit}px，"
            "中止渲染，请调用方降级纯文本兜底"
        )


class Card:
    """一张卡片画布的薄封装。默认 720 宽，深色圆角底，高度自适应。"""

    def __init__(self, width: int = P.CARD_WIDTH, height: int = 0, theme: str = "dark"):
        self.width = width
        self._h = max(int(height or 0), _INIT_HEIGHT)
        self._overflow = False
        self.img = Image.new("RGB", (width, self._h), P.BG_CARD)
        self.draw = ImageDraw.Draw(self.img)
        self.y = P.PAD_TOP

    # ---------- 只读观测属性（供测试 / 调用方判断保护状态） ----------

    @property
    def max_height(self) -> int:
        """单张卡片允许的最大逻辑高度（px），来自 palette.MAX_HEIGHT"""
        return P.MAX_HEIGHT

    @property
    def content_height(self) -> int:
        """当前内容的真实逻辑高度（已用游标 + 底部留白）"""
        return int(self.y + P.PAD_BOTTOM)

    @property
    def overflow(self) -> bool:
        """是否已触发高度上限保护（触发后不应再 to_png）"""
        return self._overflow

    def _ensure_space(self, needed: int) -> None:
        """游标超过当前画布时扩容，把旧图 paste 到新画布上，不丢内容；
        需求高度超过 MAX_HEIGHT 时标记 overflow 并抛 CardTooLargeError"""
        if needed <= self._h:
            return
        if needed > P.MAX_HEIGHT:
            if not self._overflow:
                self._overflow = True
                logger.warn(
                    f"卡片内容高度需求 {needed}px 超过上限 {P.MAX_HEIGHT}px，"
                    "中止渲染并降级纯文本兜底"
                )
            raise CardTooLargeError(needed, P.MAX_HEIGHT)
        raw_new_h = max(int(self._h * 1.6), needed + P.PAD_BOTTOM + 200)
        # 1.6 倍放大可能越过上限，钳到 MAX_HEIGHT，避免画布本身超出保护线
        new_h = min(raw_new_h, P.MAX_HEIGHT)
        logger.debug(f"画布扩容 {self._h} -> {new_h}")
        new_img = Image.new("RGB", (self.width, new_h), P.BG_CARD)
        new_img.paste(self.img, (0, 0))
        self.img = new_img
        self._h = new_h
        self.draw = ImageDraw.Draw(self.img)

    # ---------- 基础绘制 ----------

    def _text_width(self, s: str, font) -> int:
        l, t, r, b = self.draw.textbbox((0, 0), s, font=font)
        return r - l

    def _wrap(self, s: str, font, max_width: int) -> list[str]:
        """按像素宽度折行，中文逐字符切，英文尽量不断词"""
        lines: list[str] = []
        cur = ""
        for ch in s:
            if ch == "\n":
                lines.append(cur)
                cur = ""
                continue
            trial = cur + ch
            if self._text_width(trial, font) > max_width and cur:
                lines.append(cur)
                cur = ch
            else:
                cur = trial
        if cur:
            lines.append(cur)
        return lines or [""]

    # ---------- 对外排版方法 ----------

    def section(self, title: str) -> None:
        """小标题（强调色）"""
        if self.y > P.PAD_TOP:
            self.y += P.GAP
        self._ensure_space(self.y + P.SIZE_SECTION + P.SECTION_GAP + P.ROW_H)
        font = get_font(P.SIZE_SECTION, bold=True)
        self.draw.text((P.PAD, self.y), title, font=font, fill=P.ACCENT)
        self.y += P.SIZE_SECTION + P.SECTION_GAP

    def kv(self, key: str, value: str, color: Optional[Tuple[int, int, int]] = None) -> None:
        """左键右值一行"""
        self._ensure_space(self.y + P.ROW_H)
        font_k = get_font(P.SIZE_BODY)
        font_v = get_font(P.SIZE_VALUE, bold=True)
        c = color or P.TEXT_MAIN
        self.draw.text((P.PAD, self.y), key, font=font_k, fill=P.TEXT_SUB)
        vw = self._text_width(value, font_v)
        self.draw.text((self.width - P.PAD - vw, self.y), value, font=font_v, fill=c)
        self.y += P.ROW_H

    def text(self, s: str, size: int = P.SIZE_BODY,
             color: Optional[Tuple[int, int, int]] = None, wrap: bool = True) -> None:
        """一段文字，自动折行"""
        font = get_font(size)
        c = color or P.TEXT_MAIN
        max_w = self.width - 2 * P.PAD
        lines = self._wrap(s, font, max_w) if wrap else s.split("\n")
        line_h = int(size * 1.5)
        self._ensure_space(self.y + len(lines) * line_h)
        for line in lines:
            self.draw.text((P.PAD, self.y), line, font=font, fill=c)
            self.y += line_h

    def bar(self, label: str, cur: int, total: int,
            color: Optional[Tuple[int, int, int]] = None) -> None:
        """一行进度条：左 label，中进度条，右数值（三者不重叠）"""
        self._ensure_space(self.y + P.ROW_H)
        label_font = get_font(P.SIZE_BODY)
        small_font = get_font(P.SIZE_SMALL)
        bar_h = 14
        # 布局：左 label 占 150px，右数值占 70px，中间给进度条
        bar_x0 = P.PAD + 150
        bar_x1 = self.width - P.PAD - 70
        bar_y = self.y + 6

        self.draw.text((P.PAD, self.y), label, font=label_font, fill=P.TEXT_SUB)

        # 进度条底
        self.draw.rounded_rectangle(
            (bar_x0, bar_y, bar_x1, bar_y + bar_h),
            radius=bar_h // 2, fill=P.BG_PROGRESS,
        )
        # 进度填充
        pct = 0.0
        if total and total > 0:
            pct = max(0.0, min(1.0, cur / total))
        fill_w = int((bar_x1 - bar_x0) * pct)
        if fill_w > 0:
            self.draw.rounded_rectangle(
                (bar_x0, bar_y, bar_x0 + fill_w, bar_y + bar_h),
                radius=bar_h // 2, fill=color or P.ACCENT,
            )
        # 右侧数值
        num = f"{cur}/{total}"
        nw = self._text_width(num, small_font)
        self.draw.text((self.width - P.PAD - nw, self.y + 2),
                       num, font=small_font, fill=P.TEXT_SUB)
        self.y += P.ROW_H

    def rule(self) -> None:
        """分隔线"""
        self._ensure_space(self.y + P.GAP)
        self.y += P.GAP // 2
        self.draw.line(
            (P.PAD, self.y, self.width - P.PAD, self.y),
            fill=P.DIVIDER, width=1,
        )
        self.y += P.GAP // 2

    def spacer(self, h: int = P.GAP) -> None:
        self._ensure_space(self.y + h)
        self.y += h

    # ---------- 输出 ----------

    def to_png(self) -> bytes:
        """裁剪到真实内容高度，输出 PNG 字节。已触发上限保护时拒绝出图。"""
        if self._overflow:
            raise CardTooLargeError(self.content_height, P.MAX_HEIGHT)
        final_h = min(self.content_height, self._h)
        cropped = self.img.crop((0, 0, self.width, final_h))
        buf = io.BytesIO()
        cropped.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
