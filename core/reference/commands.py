"""
参考面板 / 强度榜 / 养成材料 命令接入。

命令：
- ``#星铁参考面板 <角色名>``  参考遗器套装 / 主词条 / 副词条优先级 + 达标线
- ``#星铁强度榜 [命途]``       整体或按命途的社区梯队排行（含待补名册）
- ``#星铁养成 <角色名> [等级]`` 角色突破 / 行迹材料清单（材料数据待补）

口径红线：数据为社区经验整理，非官方评级；卡片与纯文本均标注来源、更新时间、
收录截止版本与「仅供参考」提示。本模块不接凭证、不碰线上数据。
"""
from ..registry import Media, Request, Result, register
from ..utils.logger import Logger
from . import data, materials, render

logger = Logger("ReferenceCmd")

_RANK_LABELS = ("首选", "次选", "备选")


def _clean_args(args) -> list[str]:
    out: list[str] = []
    for a in args or []:
        if a is None:
            continue
        s = str(a).strip()
        if s:
            out.append(s)
    return out


def _rarity_label(rarity) -> str:
    try:
        r = int(rarity)
    except (TypeError, ValueError):
        return "—"
    if r <= 0:
        return "—"
    return "★" * r + "☆" * max(0, 5 - r)


def _reference_text(panel: dict) -> str:
    lines = [f"【参考面板 · {panel['name']}】（社区经验，仅供参考，非官方评级）"]
    lines.append(f"档案：{_rarity_label(panel.get('rarity'))} · "
                 f"{panel.get('element', '—')} · {panel.get('path', '—')}")
    lines.append(f"定位：{panel.get('role', '—')}")
    raw_sets = panel.get("relic_sets") or []
    sets = "；".join(
        f"{_RANK_LABELS[min(i, len(_RANK_LABELS) - 1)]}·{s['set']}"
        + (f"（{s['note']}）" if s.get("note") else "")
        for i, s in enumerate(raw_sets)
    )
    if sets:
        lines.append(f"遗器套装：{sets}")
    main = "；".join(f"{part} {stat}" for part, stat in
                    (panel.get("main_stats") or {}).items())
    if main:
        lines.append(f"主词条：{main}")
    if panel.get("substats"):
        lines.append("副词条优先级：" + " > ".join(panel["substats"]))
    thresholds = panel.get("thresholds") or []
    if thresholds:
        lines.append("达标线（社区经验·仅供参考）：" +
                     "；".join(f"{t['metric']} {t['line']}" for t in thresholds))
    if panel.get("superimpose"):
        lines.append(f"光锥叠影：{panel['superimpose']}")
    groups = panel.get("substat_groups") or []
    if groups:
        lines.append("副词条收益分组（社区口径，权重待补）：" +
                     " > ".join(g["label"] for g in groups))
    lines.append(f"收录边界：{data.CUTOFF_LABEL}")
    lines.append(f"来源：{panel.get('source', '')}")
    lines.append(f"更新时间：{panel.get('updated_at', '')}")
    return "\n".join(lines)


def _roster_text(fact: dict) -> str:
    """索引事实命中但无离线配装建议：只给事实，建议与评级显式待补。"""
    lines = [f"【参考面板 · {fact['name']}】（社区经验，仅供参考，非官方评级）"]
    lines.append(f"档案：{_rarity_label(fact.get('rarity'))} · "
                 f"{fact.get('path') or '—'} · {fact.get('element') or '—'}")
    lines.append(f"配装建议：{data.PENDING_LABEL}；{data.CUTOFF_LABEL}")
    lines.append("下一步：#星铁攻略 " + fact["name"] + " 查看精简攻略；"
                 "#星铁强度榜 查看已收录梯队。")
    return "\n".join(lines)


def _tier_text(tiers: list[dict], path: str, pending: list[dict]) -> str:
    title = f"【强度梯队 · {path}】" if path else "【整体强度梯队】"
    lines = [title + "（社区经验，仅供参考，非官方评级）"]
    for t in tiers:
        lines.append(f"{t['tier']} {t.get('label', '')}：" + "、".join(t["chars"]))
    if pending:
        names = "、".join(f["name"] for f in pending)
        lines.append(f"{data.PENDING_LABEL}：{names}")
    if tiers or pending:
        lines.append(f"收录范围：{len(data.all_roster())} 名名册角色；{data.CUTOFF_LABEL}")
        if tiers:
            lines.append(f"来源：{tiers[0]['source']}")
            lines.append(f"更新时间：{tiers[0]['updated_at']}")
    return "\n".join(lines)


def _handle_reference(req: Request) -> Result:
    args = _clean_args(req.args)
    if not args:
        return Result(False, "请指定角色名，格式：#星铁参考面板 <角色名>\n"
                            "例如：#星铁参考面板 卡芙卡")

    keyword = " ".join(args)
    hits = data.match_panels(keyword)
    if hits:
        if len(hits) > 1:
            names = "、".join(h["name"] for h in hits)
            return Result(False, f"「{keyword}」匹配到多个角色：{names}\n请用更完整的角色名重试。")

        panel = hits[0]
        text = _reference_text(panel)
        try:
            png = render.reference_card(panel)
            if png:
                return Result(True, text, media=Media(png=png))
        except Exception as e:  # 渲染失败降级纯文本，不炸命令
            logger.warn(f"参考面板出图失败，降级纯文本: {e}")
        return Result(True, text)

    # 无配装建议时回退索引事实名册：有事实给事实 + 待补标注，无事实再走攻略引导
    fact = data.roster_facts(keyword)
    if fact:
        return Result(True, _roster_text(fact))

    return Result(False,
        f"暂未收录「{keyword}」的参考面板。\n"
        f"下一步：发送 #星铁攻略 {keyword} 查看精简攻略；或 #星铁强度榜 查看当前收录角色；"
        "新角色配装建议以米游社 wiki 攻略为准。")


def _handle_tierlist(req: Request) -> Result:
    args = _clean_args(req.args)
    path = args[0] if args else ""

    if path and path not in data.KNOWN_PATHS:
        return Result(False,
            f"未知命途「{path}」。\n可选命途：" + "、".join(data.KNOWN_PATHS) +
            "\n不带参数则查看整体梯队。")

    tiers = data.tiers_by_path(path) if path else data.overall_tiers()
    pending = data.pending_by_path(path)
    if not tiers and not pending:
        return Result(False,
            f"该命途（{path}）名单尚未收录，暂无梯队排行。\n下一步：发送 #星铁强度榜 查看整体梯队。")

    text = _tier_text(tiers, path, pending)
    try:
        png = render.tierlist_card(tiers, path, pending)
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"强度榜出图失败，降级纯文本: {e}")
    return Result(True, text)


def _handle_materials(req: Request) -> Result:
    args = _clean_args(req.args)
    name, level, err = materials.parse_args(args)
    if err == "缺参":
        return Result(False,
            "请指定角色名，格式：#星铁养成 <角色名> [目标等级]\n"
            "例如：#星铁养成 灵砂 80")
    if err:
        return Result(False, f"目标等级{err}。\n格式：#星铁养成 <角色名> [1–80]")

    plan = materials.build_plan(name, level)
    return Result(True, materials.plan_text(plan))


register(
    ("星铁参考面板", "星铁参考配装", "星铁配装", "星铁参考"),
    _handle_reference,
    help_line="#星铁参考面板 <角色名> - 参考遗器套装/主词条/副词条优先级（社区经验，仅供参考）",
    group="练度",
)
register(
    ("星铁强度榜", "星铁梯队"),
    _handle_tierlist,
    help_line="#星铁强度榜 [命途] - 查看社区梯队排行（社区经验，仅供参考）",
    group="练度",
)
register(
    ("星铁养成",),
    _handle_materials,
    help_line="#星铁养成 <角色名> [目标等级] - 查看角色突破/行迹材料清单（材料数据待补）",
    group="练度",
)
