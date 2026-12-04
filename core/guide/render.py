"""
攻略卡出图层：HTML 模板 ``templates/guide.html.j2``。

出图走既有 :func:`core.render.cards.dispatch`（HTML 优先，内部自动降级 Pillow）；
本模块不自建浏览器调用，不碰网络与凭证。
"""
from __future__ import annotations

from ..render import cards
from ..render.cards import simple_card
from ..utils.logger import Logger

logger = Logger("Guide.Render")

APP_NAME = "星穹铁道助手"
VERSION = cards.DEFAULT_VERSION
DISCLAIMER = "内容由玩家共同维护，仅供参考，不代表官方攻略口径"


def build_guide_context(guide: dict) -> dict:
    """攻略 dict → 卡片上下文；空分区兜底为占位。"""
    return {
        "name": str(guide.get("name") or ""),
        "role": str(guide.get("role") or "—"),
        "lightcones": [str(x) for x in (guide.get("lightcones") or [])],
        "relics": [str(x) for x in (guide.get("relics") or [])],
        "stats": [str(x) for x in (guide.get("stats") or [])],
        "teams": [str(x) for x in (guide.get("teams") or [])],
        "traces": [str(x) for x in (guide.get("traces") or [])],
        "source": str(guide.get("source") or "米游社 wiki（开拓者笔记）"),
        "fetched_at": str(guide.get("fetched_at") or ""),
        "url": str(guide.get("url") or ""),
        "offline": bool(guide.get("offline")),
        "offline_note": ("本条来自本地离线缓存，内容可能不是最新"
                         if guide.get("offline") else ""),
        # 页脚别名：底座模板按 data_source / updated_at 渲染，避免回落成默认官方口径文案
        "data_source": str(guide.get("source") or "米游社 wiki（开拓者笔记）"),
        "updated_at": str(guide.get("fetched_at") or ""),
        "disclaimer": DISCLAIMER,
        "card_kind": "GUIDE",
        "app_name": APP_NAME,
        "version": VERSION,
    }


def _pill_guide(ctx: dict) -> bytes:
    rows = [("定位", ctx.get("role", "—"))]
    mapping = (
        ("光锥推荐", ctx.get("lightcones")),
        ("遗器推荐", ctx.get("relics")),
        ("词条优先级", ctx.get("stats")),
        ("配队思路", ctx.get("teams")),
        ("行迹加点", ctx.get("traces")),
    )
    for label, items in mapping:
        if items:
            rows.append((label, "；".join(items)))
    footer = f"来源：{ctx['source']}"
    if ctx.get("fetched_at"):
        footer += f" · 抓取 {ctx['fetched_at']}"
    footer += f" · {DISCLAIMER}"
    return simple_card(f"攻略 · {ctx['name']}", rows, footer)


def guide_card(guide: dict) -> bytes | None:
    """攻略卡；guide 为空返回 None。"""
    if not guide:
        return None
    ctx = build_guide_context(guide)
    try:
        return cards.dispatch("guide", ctx, lambda: _pill_guide(ctx), label="guide")
    except Exception as e:  # dispatch 硬故障兜底
        logger.warn(f"攻略卡出图失败，降级 simple_card: {e}")
        return _pill_guide(ctx)
