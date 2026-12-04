"""
练度数据的结构化模型：外部 API 字段 → 内部统一对象
T4（遗器评分）/ T6（AI 点评）都按本模块的数据契约写，不要直接吃 mihomo 原始 JSON
"""
import re
from dataclasses import dataclass, field
from typing import Optional

# 角色名尾部的等级后缀：LV.999 / Lv.80 / LV80（不区分大小写）
_NAME_SUFFIX_RE = re.compile(r"[Ll][Vv]\.?\s*\d+")


def clean_name_for_match(name: str) -> str:
    """剥离等级后缀用于匹配比较；显示仍用原始名字，本函数不改展示串"""
    return _NAME_SUFFIX_RE.sub("", name or "").strip()


@dataclass
class Affix:
    """一条词条（主词条或副词条）"""
    field: str          # hp / atk / crit_rate / speed ...
    name: str           # 中文名
    value: float
    display: str        # 已格式化的展示串，如 "54.6%"
    percent: bool
    icon: str = ""      # icon/property/IconMaxHP.png，缺省空串


@dataclass
class ElementMeta:
    """元素元信息（0.4.0 契约 §1）；全部带默认值，缺字段不抛"""
    name: str = ""      # 量子
    color: str = ""     # #1C29BA（来自 mihomo element.color）
    icon: str = ""      # icon/element/Quantum.png


@dataclass
class PathMeta:
    """命途元信息（0.4.0 契约 §1）"""
    name: str = ""      # 记忆
    icon: str = ""      # icon/path/Remembrance.png


@dataclass
class SkillInfo:
    """单个行迹（0.4.0 契约 §1），按 普攻/战技/终结技/天赋/秘技/欢愉技 顺序"""
    name: str = ""
    type_text: str = ""  # 普攻 / 战技 / 终结技 / 天赋 / 秘技 / 欢愉技
    level: int = 0
    max_level: int = 0
    type: str = ""       # 原始 type（Normal/BPSkill/.../ElationDamage），供排序用，缺省空串


@dataclass
class Relic:
    slot: int                   # 1-6：头/手/躯/脚/位面球/连结绳
    name: str
    set_id: str
    set_name: str
    rarity: int
    level: int
    main_affix: Optional[Affix]
    sub_affix: list[Affix] = field(default_factory=list)
    icon: str = ""              # icon/relic/124_0.png
    main_icon: str = ""         # 主词条 icon，如 icon/property/IconMaxHP.png


@dataclass
class LightCone:
    name: str
    rarity: int
    rank: int           # 叠影
    level: int
    attributes: list[Affix] = field(default_factory=list)
    id: str = ""               # 光锥 id（素材按 id 精确取图）
    path_name: str = ""        # 命途中文名
    icon: str = ""             # icon/light_cone/23040.png


@dataclass
class Character:
    id: str
    name: str
    rarity: int
    rank: int           # 星魂
    level: int
    promotion: int
    path: str           # 命途：毁灭/存护/巡猎/丰饶/智识/同谐/虚无/记忆/欢愉
    element: str         # 物理/火/冰/雷/风/量子/虚数
    statistics: list[Affix] = field(default_factory=list)   # 最终面板（含基础+加成）
    attributes: list[Affix] = field(default_factory=list)   # 面板基础属性
    additions: list[Affix] = field(default_factory=list)     # 加成（含暴击率/暴伤/元素增伤）
    light_cone: Optional[LightCone] = None
    relics: list[Relic] = field(default_factory=list)
    relic_sets: list[str] = field(default_factory=list)       # 如 ["哀歌覆国的诗人×4", "谧宁拾骨地×2"]
    relic_set_items: list[dict] = field(default_factory=list)  # 契约 §2：[{"name","count"}]
    skill_levels: dict[str, int] = field(default_factory=dict)  # 行迹等级 {"普攻":6,"战技":10,...}
    element_meta: ElementMeta = field(default_factory=ElementMeta)
    path_meta: PathMeta = field(default_factory=PathMeta)
    rank_icons: list[str] = field(default_factory=list)        # 原始相对路径，如 icon/skill/1407_rank1.png
    skills: list[SkillInfo] = field(default_factory=list)


@dataclass
class Profile:
    uid: str
    nickname: str
    level: int
    world_level: int
    signature: str
    avatar_count: int
    light_cone_count: int
    relic_count: int
    achievement_count: int
    characters: list[Character] = field(default_factory=list)
    # P1-7：stale=True 表示本次来自过期缓存兜底（主源暂不可用）；
    # source 记录数据来源标签（公开练度源 / 缓存兜底 / 备源名），不进凭证链路。
    stale: bool = False
    source: str = ""

    def find(self, keyword: str) -> Optional[Character]:
        """按名字模糊查找；匹配前剥离双方的等级后缀，显示名保持原样"""
        if not keyword:
            return None
        kw = clean_name_for_match(keyword).lower()
        if not kw:
            return None
        # 精确匹配优先
        for c in self.characters:
            if clean_name_for_match(c.name).lower() == kw:
                return c
        # 包含匹配
        for c in self.characters:
            if kw in clean_name_for_match(c.name).lower():
                return c
        return None


# ---------- 解析辅助 ----------

def _affix(raw: Optional[dict]) -> Optional[Affix]:
    if not raw:
        return None
    return Affix(
        field=str(raw.get("field", "") or ""),
        name=str(raw.get("name", "") or ""),
        value=float(raw.get("value", 0) or 0),
        display=str(raw.get("display", "") or ""),
        percent=bool(raw.get("percent", False)),
        icon=str(raw.get("icon", "") or ""),
    )


def _affix_list(raw_list: Optional[list]) -> list[Affix]:
    out = []
    for item in raw_list or []:
        a = _affix(item)
        if a:
            out.append(a)
    return out


# 行迹 type → 中文标签（mihomo 的 skills[].type_text）
# ElationDamage 为欢愉命途第 6 类行迹「欢愉技」（A：米游社 wiki 绯英行迹页签；
# B：fixture 1505/1506 实测 type=ElationDamage, type_text=欢愉技, 10/15）
_SKILL_TYPE_LABEL = {
    "Normal": "普攻",
    "BPSkill": "战技",
    "Ultra": "终结",
    "Talent": "天赋",
    "Maze": "秘技",
    "ElationDamage": "欢愉技",
}


def _parse_character(raw: dict) -> Character:
    path = raw.get("path") or {}
    element = raw.get("element") or {}

    light_cone_raw = raw.get("light_cone") or {}
    light_cone = None
    if light_cone_raw and light_cone_raw.get("name"):
        lc_path = light_cone_raw.get("path") or {}
        light_cone = LightCone(
            name=str(light_cone_raw.get("name", "") or ""),
            rarity=int(light_cone_raw.get("rarity", 0) or 0),
            rank=int(light_cone_raw.get("rank", 0) or 0),
            level=int(light_cone_raw.get("level", 0) or 0),
            attributes=_affix_list(light_cone_raw.get("attributes")),
            id=str(light_cone_raw.get("id", "") or ""),
            path_name=str(lc_path.get("name", "") or ""),
            icon=str(light_cone_raw.get("icon", "") or ""),
        )

    relics: list[Relic] = []
    for r in raw.get("relics") or []:
        main_raw = r.get("main_affix") or {}
        relics.append(Relic(
            slot=int(r.get("type", 0) or 0),
            name=str(r.get("name", "") or ""),
            set_id=str(r.get("set_id", "") or ""),
            set_name=str(r.get("set_name", "") or ""),
            rarity=int(r.get("rarity", 0) or 0),
            level=int(r.get("level", 0) or 0),
            main_affix=_affix(r.get("main_affix")),
            sub_affix=_affix_list(r.get("sub_affix")),
            icon=str(r.get("icon", "") or ""),
            main_icon=str(main_raw.get("icon", "") or ""),
        ))

    relic_sets: list[str] = []
    relic_set_items: list[dict] = []
    # mihomo 会把同一套装的 2 件效果和 4 件效果分成两条记录，
    # 展示时只保留 num 最大的那条（如 诗人×4，不要同时出现 诗人×2）
    set_best: dict[str, int] = {}
    for s in raw.get("relic_sets") or []:
        name = s.get("name")
        num = s.get("num")
        if not name or not num:
            continue
        if num > set_best.get(name, 0):
            set_best[name] = int(num)
    relic_sets = [f"{name}×{num}" for name, num in set_best.items()]
    relic_set_items = [{"name": name, "count": num}
                       for name, num in set_best.items()]

    skill_levels: dict[str, int] = {}
    skills: list[SkillInfo] = []
    # 行迹上限透传 mihomo ``max_level``，本地不硬编码星级上限。
    # 待核（0.4.4）：4★ 角色行迹上限尚无真机样本对照；官方 wiki 上限按技能类型
    # （普攻 10 / 战技·终结·天赋 15，星魂加成后上限）而非星级区分，待 4★ 样本复核。
    for sk in raw.get("skills") or []:
        t = sk.get("type")
        label = _SKILL_TYPE_LABEL.get(t or "")
        if label:
            # 同名 type 可能有多条（如遐蝶的战技有普通+连携两个），取最高等级
            lv = int(sk.get("level", 0) or 0)
            if lv > skill_levels.get(label, 0):
                skill_levels[label] = lv
        skills.append(SkillInfo(
            name=str(sk.get("name", "") or ""),
            type_text=str(sk.get("type_text", "") or label or ""),
            level=int(sk.get("level", 0) or 0),
            max_level=int(sk.get("max_level", 0) or 0),
            type=str(t or ""),
        ))

    element_meta = ElementMeta(
        name=str(element.get("name", "") or ""),
        color=str(element.get("color", "") or ""),
        icon=str(element.get("icon", "") or ""),
    )
    path_meta = PathMeta(
        name=str(path.get("name", "") or ""),
        icon=str(path.get("icon", "") or ""),
    )
    rank_icons = [str(x) for x in (raw.get("rank_icons") or []) if x]

    return Character(
        id=str(raw.get("id", "") or ""),
        name=str(raw.get("name", "") or ""),
        rarity=int(raw.get("rarity", 0) or 0),
        rank=int(raw.get("rank", 0) or 0),
        level=int(raw.get("level", 0) or 0),
        promotion=int(raw.get("promotion", 0) or 0),
        path=str(path.get("name", "") or ""),
        element=str(element.get("name", "") or ""),
        statistics=_affix_list(raw.get("statistics")),
        attributes=_affix_list(raw.get("attributes")),
        additions=_affix_list(raw.get("additions")),
        light_cone=light_cone,
        relics=relics,
        relic_sets=relic_sets,
        relic_set_items=relic_set_items,
        skill_levels=skill_levels,
        element_meta=element_meta,
        path_meta=path_meta,
        rank_icons=rank_icons,
        skills=skills,
    )


def parse_profile(raw: dict) -> Profile:
    """
    mihomo sr_info_parsed 原始 JSON → Profile
    对缺字段一律做 or 0 / or "" 兜底，第三方改结构不要让 KeyError 炸到业务层
    """
    player = raw.get("player") or {}
    space = player.get("space_info") or {}

    characters = [_parse_character(c) for c in raw.get("characters") or []]

    return Profile(
        uid=str(player.get("uid", "") or ""),
        nickname=str(player.get("nickname", "") or ""),
        level=int(player.get("level", 0) or 0),
        world_level=int(player.get("world_level", 0) or 0),
        signature=str(player.get("signature", "") or ""),
        avatar_count=int(space.get("avatar_count", 0) or 0),
        light_cone_count=int(space.get("light_cone_count", 0) or 0),
        relic_count=int(space.get("relic_count", 0) or 0),
        achievement_count=int(space.get("achievement_count", 0) or 0),
        characters=characters,
    )
