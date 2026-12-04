"""
Prompt 构建：把 Character + PanelVerdict 压成紧凑 messages
原则：模型只做解释和排序，不做数值计算；数字全部由我们给出，禁止模型自己算
"""
from typing import Any, Optional

from . import config

# P2-7 输出字数上限（点评 / 诊断·配队 / 抽卡建议），prompt 文案与离线单测共用同一口径
COMMENT_MAX_CHARS = 200
DIAGNOSE_MAX_CHARS = 250
TEAM_DIAGNOSE_MAX_CHARS = 250
GACHA_ADVICE_MAX_CHARS = 220

SYSTEM_PROMPT = f"""你是《崩坏：星穹铁道》的账号顾问，说话直接、具体、不客套。
规则：
1. 只能引用用户提供的面板数据，禁止编造未给出的数值、遗器或角色。
2. 不要计算伤害期望，不要声称某个配装是唯一最优解。
3. 每条建议必须指向具体部位或具体属性（例：脚部主词条建议换成速度）。
4. 输出 3~5 条，按优先级排序，总长不超过 {COMMENT_MAX_CHARS} 字。
5. 数据不足时直接说"数据不足，无法判断"，不要凑数。
6. 不要使用"最强""必刷""唯一"等绝对化表述，用"建议""优先""可以考虑"。
7. 不要点名当期卡池 UP 角色或光锥；面板或记录里没有的角色、保底状态、垫抽数一律不要编造。"""

# 部位编号 → 中文名
_SLOT_NAMES = {
    1: "头部", 2: "手部", 3: "躯干", 4: "脚部",
    5: "位面球", 6: "连结绳",
}


def _stat_display(character: Any, field: str) -> str:
    """从 statistics（最终面板）里按 field 找展示串"""
    for a in getattr(character, "statistics", []) or []:
        if getattr(a, "field", "") == field:
            return getattr(a, "display", "") or ""
    return ""


def _stat_value(character: Any, field: str) -> float:
    """从 statistics 里取数值"""
    for a in getattr(character, "statistics", []) or []:
        if getattr(a, "field", "") == field:
            return float(getattr(a, "value", 0) or 0)
    return 0.0


# 副词条 internal key → 中文标签（与 relic_score 评分口径同源，只做展示翻译）
_SUBSTAT_LABELS = {
    "atk_pct": "攻击%", "hp_pct": "生命%", "def_pct": "防御%",
    "crit_rate": "暴击率", "crit_dmg": "暴击伤害", "speed": "速度",
    "dmg_boost": "属性增伤", "break_effect": "击破特攻",
    "effect_hit": "效果命中", "effect_res": "效果抵抗",
    "outgoing_heal": "治疗加成", "energy_regen": "能量恢复",
    "atk": "攻击", "hp": "生命", "def": "防御",
}

# 输出型命途（与 core.character.panel._DPS_PATHS 同源；惰性兜底一份避免循环依赖）
_DPS_PATHS = {"毁灭", "巡猎", "智识", "记忆"}


def _role_tag(path: str) -> str:
    """命途 → 职能标签：输出 / 辅助·生存"""
    try:
        from ..character.panel import _DPS_PATHS as _PANEL_DPS
        return "输出" if path in _PANEL_DPS else "辅助·生存"
    except Exception:
        return "输出" if path in _DPS_PATHS else "辅助·生存"


def rank_substat_priority(relic_scores: Optional[list]) -> list[dict]:
    """
    聚合整套遗器副词条的加权贡献，按贡献降序排序。

    口径完全复用 relic_score.score_one：单条贡献 = weight[field] × (value/step)，
    这里只做跨部位汇总与排序，不另算分数。返回
    [{"key", "label", "contribution"}]，contribution 为 0 / 未登记词条不排。
    """
    agg: dict[str, float] = {}
    for rs in relic_scores or []:
        for entry in getattr(rs, "sub_detail", []) or []:
            if not entry or len(entry) < 3:
                continue
            key, _value, contribution = entry[0], entry[1], entry[2]
            try:
                contribution = float(contribution or 0)
            except (TypeError, ValueError):
                contribution = 0.0
            if contribution > 0:
                agg[key] = agg.get(key, 0.0) + contribution
    ranked = sorted(agg.items(), key=lambda x: -x[1])
    return [
        {"key": k, "label": _SUBSTAT_LABELS.get(k, k),
         "contribution": round(v, 2)}
        for k, v in ranked
    ]


def build_character_prompt(
    character: Any,
    verdict: Any = None,
    relic_scores: Optional[list] = None,
) -> list[dict]:
    """
    单角色点评的 messages
    character: core.character.model.Character
    verdict: core.character.panel.PanelVerdict（可选）
    relic_scores: list[RelicScore]（可选，与 verdict.relic_scores 同源，显式传入更清晰）
    """
    lines: list[str] = []

    # --- 角色基础信息 ---
    name = getattr(character, "name", "?")
    rarity = getattr(character, "rarity", 0)
    rank = getattr(character, "rank", 0)
    level = getattr(character, "level", 0)
    path = getattr(character, "path", "?")
    element = getattr(character, "element", "?")

    lines.append(f"角色：{name} {'★' * int(rarity)} 星魂{rank} 等级{level} {element}·{path}")

    # --- 光锥 ---
    lc = getattr(character, "light_cone", None)
    if lc is not None:
        lc_name = getattr(lc, "name", "?")
        lc_rank = getattr(lc, "rank", 0)
        lc_level = getattr(lc, "level", 0)
        lines.append(f"光锥：{lc_name} 叠影{lc_rank} 等级{lc_level}")

    # --- 遗器（从 T3 model.Relic 提取，匹配 T4 评分） ---
    # 数字 slot → 中文字（用于匹配 relic_scores 的 slot_cn）
    _SLOT_NUM_TO_CN = {1: "头", 2: "手", 3: "躯", 4: "脚", 5: "球", 6: "绳"}

    # 建立 slot_cn → RelicScore 索引
    score_map: dict[str, Any] = {}
    for rs in (relic_scores or []):
        cn = getattr(rs, "slot_cn", "")
        if cn:
            score_map[cn] = rs
    # 如果没传 relic_scores，从 verdict 里取
    if not score_map and verdict is not None:
        for rs in (getattr(verdict, "relic_scores", []) or []):
            cn = getattr(rs, "slot_cn", "")
            if cn:
                score_map[cn] = rs

    relics = getattr(character, "relics", []) or []
    if relics:
        lines.append("遗器：")
        for rel in relics:
            slot_num = getattr(rel, "slot", 0)
            slot_name = _SLOT_NAMES.get(slot_num, f"部位{slot_num}")
            slot_cn = _SLOT_NUM_TO_CN.get(slot_num, "")
            set_name = getattr(rel, "set_name", "?")
            level = getattr(rel, "level", 0)

            # 匹配 T4 评分
            score_str = ""
            rs = score_map.get(slot_cn)
            if rs is not None:
                sc = getattr(rs, "score", 0)
                vc = getattr(rs, "valid_count", 0)
                vk = getattr(rs, "valid_keys", []) or []
                main_ok = getattr(rs, "main_ok", True)
                score_str = f" 评分{sc:.0f} 有效{vc}条"
                if vk:
                    score_str += f"({'/'.join(vk[:4])})"
                if not main_ok:
                    score_str += " [主词条建议更换]"

            main = getattr(rel, "main_affix", None)
            main_str = ""
            if main:
                main_name = getattr(main, "name", "")
                main_disp = getattr(main, "display", "")
                main_str = f"主词条{main_name}{main_disp}"

            sub_names = []
            for sa in getattr(rel, "sub_affix", []) or []:
                sn = getattr(sa, "name", "")
                sd = getattr(sa, "display", "")
                if sn:
                    sub_names.append(f"{sn}{sd}")
            sub_str = " 副词条：" + "、".join(sub_names) if sub_names else ""

            # AI-02 修复：主副词条必须拼进 lines，否则模型看不到具体属性
            line = f"  {slot_name} {set_name}+{level}{score_str}"
            if main_str:
                line += f"\n    {main_str}"
            if sub_str:
                line += f"\n    {sub_str}"
            lines.append(line)

    # 套装
    relic_sets = getattr(character, "relic_sets", []) or []
    if relic_sets:
        lines.append(f"套装：{'、'.join(relic_sets)}")

    # --- 面板关键属性（从 statistics 最终面板取） ---
    panel_parts = []
    for f, label in [("hp", "生命"), ("atk", "攻击"), ("def", "防御"),
                     ("spd", "速度"), ("crit_rate", "暴击率"), ("crit_dmg", "暴击伤害")]:
        v = _stat_display(character, f)
        if v:
            panel_parts.append(f"{label} {v}")
    # 元素增伤（AI-03 修复：用显式白名单，避免把 crit_dmg 误判为元素增伤）
    _ELEMENT_DMG_FIELDS = {
        "physical_dmg", "fire_dmg", "ice_dmg", "lightning_dmg",
        "wind_dmg", "quantum_dmg", "imaginary_dmg",
    }
    for a in getattr(character, "statistics", []) or []:
        f = getattr(a, "field", "")
        if f in _ELEMENT_DMG_FIELDS:
            panel_parts.append(f"{getattr(a, 'name', '增伤')} {getattr(a, 'display', '')}")
            break
    if panel_parts:
        lines.append("面板：" + " ｜ ".join(panel_parts))

    # --- T4 面板总评 ---
    if verdict is not None:
        # 遗器均分
        avg = getattr(verdict, "relic_avg_score", 0)
        if avg:
            lines.append(f"遗器均分：{avg:.1f}")
        # 各指标评价
        items = getattr(verdict, "items", []) or []
        if items:
            grade_parts = []
            for it in items:
                label = getattr(it, "label", "")
                value = getattr(it, "value", "")
                grade = getattr(it, "grade", "")
                if grade and grade != "不评":
                    grade_parts.append(f"{label}{value}({grade})")
            if grade_parts:
                lines.append("面板评价：" + " ｜ ".join(grade_parts))
        # 短板
        weakest = getattr(verdict, "weakest", []) or []
        if weakest:
            lines.append("已知短板：" + "、".join(weakest[:3]))
        # 诊断文案
        summary = getattr(verdict, "summary", "")
        if summary:
            lines.append(f"总评：{summary}")

    # --- 副词条优先级量化排序（口径同 relic_score，数字由我们给出，模型只做解释） ---
    rank_source = relic_scores
    if not rank_source and verdict is not None:
        rank_source = getattr(verdict, "relic_scores", None)
    ranked = rank_substat_priority(rank_source)
    if ranked:
        parts = [f"{r['label']} {r['contribution']:.1f}" for r in ranked[:6]]
        lines.append("词条优先级（整套加权贡献降序）：" + "｜".join(parts))

    user_content = "\n".join(lines)

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def build_diagnose_prompt(profile: Any) -> list[dict]:
    """
    账号整体诊断的 messages
    profile: core.character.model.Profile
    """
    lines: list[str] = []

    nickname = getattr(profile, "nickname", "?")
    uid = getattr(profile, "uid", "?")
    level = getattr(profile, "level", 0)
    world_level = getattr(profile, "world_level", 0)
    avatar_count = getattr(profile, "avatar_count", 0)
    achievement = getattr(profile, "achievement_count", 0)

    lines.append(f"玩家：{nickname}（UID {uid}）等级{level} 均衡{world_level}")
    lines.append(f"角色总数：{avatar_count}  成就：{achievement}")

    characters = getattr(profile, "characters", []) or []
    if not characters:
        lines.append("公开展示角色：无")
    else:
        lines.append(f"公开展示角色 {len(characters)} 个：")
        for c in characters:
            c_name = getattr(c, "name", "?")
            c_level = getattr(c, "level", 0)
            c_rank = getattr(c, "rank", 0)
            c_path = getattr(c, "path", "?")
            c_elem = getattr(c, "element", "?")
            # 附带面板核心值
            atk = _stat_display(c, "atk")
            cr = _stat_display(c, "crit_rate")
            lines.append(f"  {c_name} 等级{c_level} 星魂{c_rank} {c_elem}·{c_path} 攻击{atk} 暴击率{cr}")

    lines.append("")
    lines.append("请给出账号整体诊断：")
    lines.append("1. 展示角色的练度分布概览（哪些角色值得继续投入）")
    lines.append("2. 优先培养建议（2~3 条，指向具体角色）")
    lines.append("3. 角色池广度的简短评价")
    lines.append(f"总长不超过 {DIAGNOSE_MAX_CHARS} 字，用'建议'语气，不要绝对化。")

    user_content = "\n".join(lines)

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def _roster_lines(profile: Any) -> tuple[list[str], list[str]]:
    """把公开展示角色压成文本行，返回 (行列表, 职能概览行)"""
    lines: list[str] = []
    characters = getattr(profile, "characters", []) or []
    dps: list[str] = []
    support: list[str] = []
    if not characters:
        lines.append("公开展示角色：无")
        return lines, ["职能概览：无展示角色"]
    lines.append(f"公开展示角色 {len(characters)} 个（仅含米游社「角色展示」放出的角色）：")
    for c in characters:
        c_name = getattr(c, "name", "?")
        c_level = getattr(c, "level", 0)
        c_rank = getattr(c, "rank", 0)
        c_path = getattr(c, "path", "?")
        c_elem = getattr(c, "element", "?")
        tag = _role_tag(c_path)
        atk = _stat_display(c, "atk")
        cr = _stat_display(c, "crit_rate")
        extra = f" 攻击{atk}" if atk else ""
        extra += f" 暴击率{cr}" if cr else ""
        lines.append(f"  [{tag}] {c_name} 等级{c_level} 星魂{c_rank} {c_elem}·{c_path}{extra}")
        (dps if tag == "输出" else support).append(c_name)
    overview = (f"职能概览：输出 {len(dps)} 人（{'、'.join(dps) or '无'}）；"
                f"辅助·生存 {len(support)} 人（{'、'.join(support) or '无'}）")
    return lines, [overview]


def build_gacha_advice_prompt(profile: Any,
                              gacha_summary: Optional[dict] = None) -> list[dict]:
    """
    抽卡建议的 messages。
    注意：本地未接入当期卡池 UP 名单，prompt 必须显式约束模型不得点名具体 UP 角色/光锥。
    profile: core.character.model.Profile
    gacha_summary: GC-3 本地抽卡记录摘要（保底/垫抽/胜负计数）；None = 无记录。
    """
    lines: list[str] = []

    nickname = getattr(profile, "nickname", "?")
    uid = getattr(profile, "uid", "?")
    level = getattr(profile, "level", 0)
    avatar_count = getattr(profile, "avatar_count", 0)
    lines.append(f"玩家：{nickname}（UID {uid}）等级{level} 角色总数{avatar_count}")

    roster, overview = _roster_lines(profile)
    lines.extend(roster)
    lines.extend(overview)

    # GC-3：本地抽卡记录摘要（保底 / 垫抽 / 胜负计数）；无记录时明确声明，禁止编造
    if gacha_summary and gacha_summary.get("pools"):
        lines.append("")
        lines.append("本地抽卡记录（来源：本机已导入/拉取的记录，数字以本条为准）：")
        for p in gacha_summary["pools"]:
            state = "大保底（下次五星必 UP）" if p.get("guaranteed") else "小保底"
            lines.append(
                f"  {p['pool']}：垫抽 {p['current_pity']}/{p['hard_pity']} · {state}"
                f" · 胜 {p['win_up']} 负 {p['lose_up']} · 五星 {p['rank5']}/{p['total']} 抽"
            )
        lines.append("请结合上述保底进度与垫抽评估抽取优先级；不要推算未给出的抽数。")
    else:
        lines.append("")
        lines.append("本地抽卡记录：未找到。本次建议未结合保底进度、垫抽与胜负计数；"
                     "不要编造保底状态或垫抽数。")

    lines.append("")
    lines.append("数据口径说明：当前版本卡池的 UP 角色/光锥名单本插件未接入；"
                 "禁止点名推荐任何具体 UP 角色或光锥，禁止编造未拥有的角色与强度评价。")
    lines.append("请基于已有角色池给出抽取方向建议：")
    lines.append("1. 现有队伍职能覆盖情况（主 C / 同谐 / 虚无 / 存护 / 丰饶是否齐备）")
    lines.append("2. 缺口方向（哪类职能或元素更缺），只给泛化方向，不点名未拥有的角色")
    lines.append("3. 若展示角色过少不足以判断，直接说明数据不足")
    lines.append(f"总长不超过 {GACHA_ADVICE_MAX_CHARS} 字，用'建议''可以考虑'语气，不要绝对化。")

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def build_team_diagnose_prompt(profile: Any,
                               gacha_summary: Optional[dict] = None) -> list[dict]:
    """
    深渊配队诊断的 messages。
    仅依据角色池给配队建议与缺口；未展示角色不得纳入配队。
    profile: core.character.model.Profile；gacha_summary 占位兼容，本命令不使用。
    """
    lines: list[str] = []

    nickname = getattr(profile, "nickname", "?")
    uid = getattr(profile, "uid", "?")
    lines.append(f"玩家：{nickname}（UID {uid}）")

    roster, overview = _roster_lines(profile)
    lines.extend(roster)
    lines.extend(overview)

    lines.append("")
    lines.append("数据口径说明：仅依据米游社公开展示的角色；未展示的角色不要纳入配队，不要编造角色或配装。")
    lines.append("请给出深渊配队诊断：")
    lines.append("1. 从池内已有角色中组 1~2 支队伍（每队 4 人，点名池内角色，标注输出/辅助·生存分工）")
    lines.append("2. 指出队伍缺口（缺生存 / 同谐 / 虚无 / 对应元素等）")
    lines.append("3. 角色不足以组队时直接说明数据不足，不要凑数")
    lines.append(f"总长不超过 {TEAM_DIAGNOSE_MAX_CHARS} 字，用'建议'语气，不要绝对化。")

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def estimate_token_count(text: str) -> int:
    """
    粗略估算 token 数（中文约 1.5 字/token，英文约 4 字符/token）
    用于单测断言，不追求精确
    """
    if not text:
        return 0
    cn_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cn_chars
    return int(cn_chars * 1.5 + other / 4)
