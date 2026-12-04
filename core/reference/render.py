"""
参考面板 / 强度榜 出图层。

- HTML 模板：``templates/reference.html.j2`` / ``templates/tierlist.html.j2``；
- 出图统一走既有 :func:`core.render.cards.dispatch`（HTML 优先，内部自动降级 Pillow），
  本模块不自建浏览器调用；dispatch 硬故障时再用 ``simple_card`` 兜底；
- 上下文缺字段由命令层保证；本层只做规整与截断，不碰网络与凭证。
"""
from __future__ import annotations

from ..render import cards
from ..render.cards import simple_card
from ..utils.logger import Logger
from . import data

logger = Logger("Reference.Render")

APP_NAME = "星穹铁道助手"
VERSION = cards.DEFAULT_VERSION

# 单张卡内套装 / 词条展示上限，防止长列表撑爆版面
MAX_SETS = 4
MAX_SUBSTATS = 6

# 套装推荐序号（按离线数据内顺序：首选 / 次选 / 备选），呈现层标注，不改离线数据结构
_RANK_LABELS = ("首选", "次选", "备选")


def _rank_label(index: int) -> str:
    return _RANK_LABELS[min(index, len(_RANK_LABELS) - 1)]


def _rarity_label(rarity) -> str:
    """星级展示：5/4 → ★ 串；未知 → —。"""
    try:
        r = int(rarity)
    except (TypeError, ValueError):
        return "—"
    if r <= 0:
        return "—"
    return "★" * r + "☆" * max(0, 5 - r)


def build_reference_context(panel: dict) -> dict:
    """参考面板 dict → 卡片上下文；缺字段兜底为「—」。"""
    main_stats = [
        {"part": part, "stat": stat}
        for part, stat in (panel.get("main_stats") or {}).items()
    ]
    relic_sets = [
        {"rank": _rank_label(i), "set": str(s.get("set", "")),
         "note": str(s.get("note", ""))}
        for i, s in enumerate((panel.get("relic_sets") or [])[:MAX_SETS])
    ]
    substats = [str(s) for s in (panel.get("substats") or [])[:MAX_SUBSTATS]]
    thresholds = [
        {"metric": str(t.get("metric", "")), "line": str(t.get("line", "—"))}
        for t in (panel.get("thresholds") or [])
    ]
    substat_groups = [
        {"label": str(g.get("label", "")), "items": " / ".join(g.get("items", [])),
         "note": str(g.get("note", ""))}
        for g in (panel.get("substat_groups") or [])
    ]
    return {
        "name": str(panel.get("name") or ""),
        "rarity": _rarity_label(panel.get("rarity")),
        "element": str(panel.get("element") or "—"),
        "path": str(panel.get("path") or "—"),
        "role": str(panel.get("role") or "—"),
        "relic_sets": relic_sets,
        "main_stats": main_stats,
        "substats": substats,
        "thresholds": thresholds,
        "threshold_note": str(panel.get("threshold_note") or data.THRESHOLD_NOTE),
        "superimpose": str(panel.get("superimpose") or data.SUPERIMPOSE_PENDING),
        "substat_groups": substat_groups,
        "stat_group_note": str(panel.get("stat_group_note") or data.STAT_GROUP_NOTE),
        "data_source": str(panel.get("source") or data.SOURCE_LABEL),
        "updated_at": str(panel.get("updated_at") or data.DATA_VERSION),
        "cutoff_label": data.CUTOFF_LABEL,
        "disclaimer": data.DISCLAIMER,
        "card_kind": "REFERENCE",
        "app_name": APP_NAME,
        "version": VERSION,
    }


def build_tier_context(tiers: list[dict], path_filter: str = "",
                       pending: list[dict] | None = None) -> dict:
    """梯队榜 dict → 卡片上下文；pending 为无评级依据的名册角色。"""
    rows = [
        {"tier": t["tier"], "label": t.get("label", ""),
         "chars": list(t.get("chars", []))}
        for t in tiers
    ]
    pending_rows = [
        {"name": str(f.get("name", "")),
         "rarity": _rarity_label(f.get("rarity")),
         "path": str(f.get("path") or "—"),
         "element": str(f.get("element") or "—")}
        for f in (pending or [])
    ]
    source = tiers[0]["source"] if tiers else data.SOURCE_LABEL
    updated_at = tiers[0]["updated_at"] if tiers else data.DATA_VERSION
    return {
        "title": "命途梯队 · " + path_filter if path_filter else "整体强度梯队",
        "path_filter": path_filter,
        "tiers": rows,
        "pending": pending_rows,
        "pending_label": data.PENDING_LABEL,
        "data_source": source,
        "updated_at": updated_at,
        "cutoff_label": data.CUTOFF_LABEL,
        "disclaimer": data.DISCLAIMER,
        "card_kind": "TIERLIST",
        "app_name": APP_NAME,
        "version": VERSION,
    }


def _pill_reference(ctx: dict) -> bytes:
    rows = [("定位", ctx.get("role", "—"))]
    for s in ctx.get("relic_sets", []):
        label = f"{s.get('rank', '')} · {s['set']}".strip(" ·")
        rows.append(("遗器套装", label + (f"（{s['note']}）" if s.get("note") else "")))
    for m in ctx.get("main_stats", []):
        rows.append((m["part"], m["stat"]))
    if ctx.get("substats"):
        rows.append(("副词条优先级", " > ".join(ctx["substats"])))
    for t in ctx.get("thresholds", []):
        rows.append((f"达标线·{t['metric']}", t["line"]))
    rows.append(("光锥叠影", ctx.get("superimpose", "—")))
    for g in ctx.get("substat_groups", []):
        rows.append((f"收益分组·{g['label']}", g["items"]))
    footer = (f"来源：{ctx['data_source']} · 更新 {ctx['updated_at']} · "
              f"{ctx['cutoff_label']} · {ctx['disclaimer']}")
    return simple_card(f"参考面板 · {ctx['name']}", rows, footer)


def _pill_tier(ctx: dict) -> bytes:
    rows = []
    for t in ctx.get("tiers", []):
        rows.append((f"{t['tier']} {t['label']}", "、".join(t["chars"]) or "—"))
    if ctx.get("pending"):
        names = "、".join(f["name"] for f in ctx["pending"])
        rows.append((ctx["pending_label"], names or "—"))
    footer = (f"来源：{ctx['data_source']} · 更新 {ctx['updated_at']} · "
              f"{ctx['cutoff_label']} · {ctx['disclaimer']}")
    return simple_card(ctx["title"], rows, footer)


def reference_card(panel: dict) -> bytes | None:
    """参考面板卡；面板数据为空返回 None（命令层保留纯文本）。"""
    if not panel:
        return None
    ctx = build_reference_context(panel)
    try:
        return cards.dispatch("reference", ctx, lambda: _pill_reference(ctx),
                               label="reference")
    except Exception as e:  # dispatch 硬故障兜底，不让链路炸
        logger.warn(f"参考面板卡出图失败，降级 simple_card: {e}")
        return _pill_reference(ctx)


def tierlist_card(tiers: list[dict], path_filter: str = "",
                  pending: list[dict] | None = None) -> bytes | None:
    """梯队榜卡；梯队与待补名册均为空返回 None。"""
    if not tiers and not pending:
        return None
    ctx = build_tier_context(tiers, path_filter, pending)
    try:
        return cards.dispatch("tierlist", ctx, lambda: _pill_tier(ctx),
                              label="tierlist")
    except Exception as e:  # dispatch 硬故障兜底，降级 simple_card
        logger.warn(f"强度榜卡出图失败，降级 simple_card: {e}")
        return _pill_tier(ctx)
