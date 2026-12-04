"""
面板总评与短板诊断（panel.py）

输入：T3 model.py 提供的 Character 对象（含命途/元素/遗器/面板属性）
输出：PanelVerdict（各项属性对照达标线 + 一句诊断文案）

注意：
- 诊断文案模板化，不接 AI
- 达标线是经验值，待用实测数据校准
- 不写死任何角色名
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .relic_score import RelicScore, score_relics, average_score, check_sets, Relic

_WEIGHTS_PATH = Path(__file__).parent / "data" / "relic_weights.json"

# 命途分档
_DPS_PATHS = {"毁灭", "巡猎", "智识", "记忆"}
_SUPPORT_PATHS = {"同谐", "丰饶", "存护", "虚无"}


@dataclass
class Character:
    """
    角色面板（T3 model.py 映射成这个结构即可）。
    属性单位：
      - crit_rate / crit_dmg：百分点（54.6 表示 54.6%）
      - atk / hp / def：游戏内数值
      - speed：游戏内数值（含副词条加成后的实际速度）
    """
    name: str
    rarity: int = 5
    rank: int = 0          # 星魂 0~6
    element: str = ""      # 物理/火/冰/雷/风/量子/虚数
    path: str = ""         # 毁灭/存护/丰饶/同谐/虚无/智识/巡猎/记忆
    level: int = 80
    relics: list[Relic] = field(default_factory=list)
    atk: float = 0.0
    hp: float = 0.0
    def_: float = 0.0
    speed: float = 0.0
    crit_rate: float = 0.0   # %
    crit_dmg: float = 0.0    # %
    energy_regen: float = 0.0  # %


@dataclass
class PanelItem:
    """单项指标评价"""
    label: str
    value: str
    grade: str   # 优 / 良 / 一般 / 偏低 / 不评


@dataclass
class PanelVerdict:
    character_name: str
    rarity: int
    rank: int
    element: str
    path: str
    level: int
    main_stat: str          # 主属性：攻击 / 生命 / 防御
    crit_rate: float        # 实际暴击率（百分点）
    crit_dmg: float         # 实际暴击伤害（百分点）
    speed: float            # 实际速度
    relic_avg_score: float
    relic_scores: list[RelicScore]
    items: list[PanelItem]
    weakest: list[str]
    summary: str


@lru_cache(maxsize=1)
def _panel_lines() -> dict:
    with open(_WEIGHTS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["panel_lines"]


def _grade(value: float, excellent: float, good: float, low: float) -> str:
    """三档评级：>=优为优，>=良为良，>=low为一般，否则偏低"""
    if value >= excellent:
        return "优"
    if value >= good:
        return "良"
    if value >= low:
        return "一般"
    return "偏低"


def _is_dps(path: str) -> bool:
    return path in _DPS_PATHS


def _main_stat_label(path: str) -> str:
    """根据命途粗推主属性（攻击/生命/防御）。

    C 推断（待细化）：目前只区分存护→防御、丰饶→生命，其余命途粗推攻击；
    同谐/虚无/记忆/欢愉等按角色定位可能为生命%/速度/效果命中，逐角色定位表
    待 B 级依据补齐后再细化。头部括号已明示为推断项，不作为遗器主词条判定依据。
    """
    if path == "存护":
        return "防御"
    if path == "丰饶":
        return "生命"
    return "攻击"


def _suggest_main(slot: str, path: str, element: str) -> str:
    """给主词条不对的部位一个建议换什么（中文短标签）"""
    # 部位 → 各命途推荐的主词条 key
    suggestion_map = {
        "CHEST": {
            "dps": "暴击率/暴击伤害",
            "support": "生命%/防御%/治疗加成",
        },
        "BOOT": {
            "dps": "速度/攻击%",
            "support": "速度",
        },
        "SPHERE": {
            "dps": f"{element}属性伤害",
            "support": "生命%/防御%",
        },
        "ROPE": {
            "dps": "攻击%",
            "support": "生命%/防御%/能量恢复",
        },
    }
    group = "dps" if _is_dps(path) else "support"
    return suggestion_map.get(slot, {}).get(group, "")


def evaluate(char: Character) -> PanelVerdict:
    """
    面板总评主入口。
    """
    lines = _panel_lines()
    group = lines["dps"] if _is_dps(char.path) else lines["support"]

    items: list[PanelItem] = []
    weakest: list[str] = []

    # ---- 遗器评分 ----
    scores = score_relics(char.relics, char.path, char.element)
    avg = average_score(scores)

    # ---- DPS 面板评价 ----
    if _is_dps(char.path):
        atk_grade = _grade(char.atk,
                           group["atk"]["excellent"],
                           group["atk"]["good"],
                           group["atk"]["low"])
        items.append(PanelItem("攻击", f"{int(char.atk)}", atk_grade))

        cr_grade = _grade(char.crit_rate,
                          group["crit_rate"]["excellent"],
                          group["crit_rate"]["good"],
                          group["crit_rate"]["low"])
        items.append(PanelItem("暴击", f"{char.crit_rate:.0f}%", cr_grade))
        if cr_grade == "偏低":
            weakest.append("暴击率")

        cd_grade = _grade(char.crit_dmg,
                          group["crit_dmg"]["excellent"],
                          group["crit_dmg"]["good"],
                          group["crit_dmg"]["low"])
        items.append(PanelItem("暴伤", f"{char.crit_dmg:.0f}%", cd_grade))
        if cd_grade == "偏低":
            weakest.append("暴击伤害")

        sp_grade = _grade(char.speed,
                          group["speed"]["excellent"],
                          group["speed"]["good"],
                          group["speed"]["low"])
        items.append(PanelItem("速度", f"{int(char.speed)}", sp_grade))
        if sp_grade == "偏低":
            weakest.append("速度")
    else:
        # 辅助型：速度优先，然后攻击（不评暴击）
        sp_grade = _grade(char.speed,
                          group["speed"]["excellent"],
                          group["speed"]["good"],
                          group["speed"]["low"])
        items.append(PanelItem("速度", f"{int(char.speed)}", sp_grade))
        # 辅助只要低于良好线就算"未达标"（回合数吃不满）
        if char.speed < group["speed"]["good"]:
            weakest.append("速度")
        items.append(PanelItem("攻击", f"{int(char.atk)}", "不评"))
        items.append(PanelItem("暴击", "—", "不评"))
        items.append(PanelItem("暴伤", "—", "不评"))

    # ---- 诊断文案 ----
    summary = _build_diagnosis(char, scores, avg, items, weakest)

    # 短板最多 3 条
    weakest = weakest[:3]

    return PanelVerdict(
        character_name=char.name,
        rarity=char.rarity,
        rank=char.rank,
        element=char.element,
        path=char.path,
        level=char.level,
        main_stat=_main_stat_label(char.path),
        crit_rate=char.crit_rate,
        crit_dmg=char.crit_dmg,
        speed=char.speed,
        relic_avg_score=avg,
        relic_scores=scores,
        items=items,
        weakest=weakest,
        summary=summary,
    )


def _build_diagnosis(char: Character, scores: list[RelicScore], avg: float,
                     items: list[PanelItem], weakest: list[str]) -> str:
    """模板化诊断，按规则拼接"""
    parts: list[str] = []

    # 1. 遗器整体欠打磨
    low_relics = [s for s in scores if s.score < 60]
    if len(low_relics) >= 3:
        parts.append(f"遗器欠打磨，优先换评分最低的{len(low_relics)}件")
    elif len(low_relics) >= 1:
        worst = min(scores, key=lambda s: s.score)
        parts.append(f"「{worst.slot_cn}」评分{worst.score:.0f}，建议更换")

    # 2. 主词条错
    wrong_main = [s for s in scores if not s.main_ok]
    if wrong_main:
        for s in wrong_main:
            suggest = _suggest_main(s.slot, char.path, char.element)
            if suggest:
                parts.append(f"{s.slot_cn}主词条换{suggest}")
            else:
                parts.append(f"{s.slot_cn}主词条收益低")

    # 3. 暴击率不足但暴伤高
    cr_item = next((i for i in items if i.label == "暴击"), None)
    cd_item = next((i for i in items if i.label == "暴伤"), None)
    if (cr_item and cd_item and cr_item.grade == "偏低"
            and char.crit_dmg >= 110):
        parts.append("暴伤高但暴击低，先补暴击")

    # 4. 速度未达标
    if "速度" in weakest:
        if _is_dps(char.path):
            parts.append("速度偏低，建议换速度鞋")
        else:
            parts.append("速度不达标，回合数吃不满")

    # 5. 全部达标
    if not parts:
        parts.append("面板健康，可继续刷副词条")

    return "；".join(parts) + "。"


# ---- 文本渲染（输出给 QQ 消息）----

# internal key → 中文短标签（用于 QQ 行内显示，控制行长）
_KEY_CN_SHORT = {
    "atk_pct": "攻%", "hp_pct": "血%", "def_pct": "防%",
    "crit_rate": "暴率", "crit_dmg": "暴伤",
    "speed": "速度", "dmg_boost": "增伤",
    "break_effect": "击破", "effect_hit": "命中", "effect_res": "抵抗",
    "outgoing_heal": "治疗",
    "atk": "攻", "hp": "血", "def": "防",
}


def _short_set(name: str, max_len: int = 6) -> str:
    """套装名截断，避免行长超标"""
    return name if len(name) <= max_len else name[:max_len] + "…"


def render_text(verdict: PanelVerdict) -> str:
    """
    把 PanelVerdict 渲染成 QQ 友好的纯文本。
    约定：文案里不放 Markdown 表格，用缩进对齐，每行不超过 42 字。
    """
    head = (f"{verdict.character_name} {verdict.rarity}★ 星魂{verdict.rank} ｜ "
            f"{verdict.element}·{verdict.path}({verdict.main_stat}) ｜ "
            f"均分 {verdict.relic_avg_score:.0f}")

    lines = [head, "", "【遗器】"]
    for s in verdict.relic_scores:
        valid_labels = [_KEY_CN_SHORT.get(k, k) for k in s.valid_keys]
        valid_str = "/".join(valid_labels) if valid_labels else "无"
        main_flag = "" if s.main_ok else " ⚠主词条"
        lines.append(
            f"  {s.slot_cn} {_short_set(s.set_name)}+{s.level} "
            f"评 {s.score:.0f} 有效{s.valid_count}条({valid_str}){main_flag}"
        )

    lines += ["", "【面板】"]
    item_strs = []
    for it in verdict.items:
        item_strs.append(f"{it.label}{it.value}{it.grade}")
    lines.append(" " + " ｜ ".join(item_strs))

    lines += ["", f"【诊断】{verdict.summary}"]
    return "\n".join(lines)
