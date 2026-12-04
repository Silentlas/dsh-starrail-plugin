"""
练度相关命令：角色列表 / 角色详情 / 纯 UID 绑定
本模块不依赖 Cookie，只要 UID。
"""
import math
import time

from ..registry import Media, Request, Result, register
from ..render import assets, asset_store
from ..render.cards import character_card, grade_letter
from ..render import verdict_copy
from ..render.cards_extra import list_card
from ..utils.logger import Logger
from ..utils.store import get_store
from . import panel as panel_mod
from . import relic_score
from .config import CACHE_TTL, UID_MAX_LEN, UID_MIN_LEN
from .mihomo import (
    MihomoError, get_profile, get_source_priority,
    list_sources, set_source_priority,
)
from .model import Character, Profile
from .relic_score import Relic as ScoreRelic, SubAffix as ScoreSubAffix

logger = Logger("Character")

# 遗器部位编号 → 单字标签（1-6）
_RELIC_SLOT_LABEL = {1: "头", 2: "手", 3: "躯", 4: "脚", 5: "球", 6: "绳"}

# 契约 §2 遗器部位全称（1-6）
_RELIC_PART_FULL = {1: "头部", 2: "手部", 3: "躯干", 4: "脚部", 5: "位面球", 6: "连结绳"}

# 元素 → 对应属性增伤 field（契约 §2.1 第 7 项）
_ELEMENT_TO_DMG_FIELD = {
    "物理": "physical_dmg", "火": "fire_dmg", "冰": "ice_dmg",
    "雷": "lightning_dmg", "风": "wind_dmg", "量子": "quantum_dmg",
    "虚数": "imaginary_dmg",
}

# 行迹类型 → 固定展示顺序（普攻/战技/终结技/天赋/秘技/欢愉技，最多 6 位）
_SKILL_TYPE_ORDER = ("Normal", "BPSkill", "Ultra", "Talent", "Maze",
                     "ElationDamage")

# 契约 §2.2 通用有效词条（固定视为有效，不看权重表）
_GENERIC_SUBSTAT_KEYS = {"atk", "hp", "def", "crit_rate", "crit_dmg", "speed"}

# 遗器部位编号 → relic_score internal slot key（1-6 → HEAD/HANDS/...）
_SLOT_TO_KEY = {1: "HEAD", 2: "HANDS", 3: "CHEST", 4: "BOOT", 5: "SPHERE", 6: "ROPE"}

# 元素增伤字段白名单（crit_dmg 以 _dmg 结尾但不是元素增伤，必须显式排除）
_ELEMENT_DMG_FIELDS = {
    "physical_dmg", "fire_dmg", "ice_dmg", "lightning_dmg",
    "wind_dmg", "quantum_dmg", "imaginary_dmg", "elation_dmg",
}

# mihomo 增伤 field → relic_score dmg_boost（elation_dmg 为欢愉命途增伤，
# 同样按增伤计入球主词条识别与评分，不留在映射外被当成未登记字段）
_DMG_FIELD_MAP = {
    "physical_dmg": "dmg_boost", "fire_dmg": "dmg_boost",
    "ice_dmg": "dmg_boost", "lightning_dmg": "dmg_boost",
    "wind_dmg": "dmg_boost", "quantum_dmg": "dmg_boost",
    "imaginary_dmg": "dmg_boost", "elation_dmg": "dmg_boost",
}

# CHR-03 修复：元素增伤 field → 元素中文名，用于校验球主词条是否匹配角色元素
_DMG_FIELD_TO_ELEMENT = {
    "physical_dmg": "物理",
    "fire_dmg": "火",
    "ice_dmg": "冰",
    "lightning_dmg": "雷",
    "wind_dmg": "风",
    "quantum_dmg": "量子",
    "imaginary_dmg": "虚数",
}

# F1-5：列表分页与元素筛选
PAGE_SIZE = 8
_ELEMENT_NAMES = ("火", "冰", "雷", "风", "物理", "量子", "虚数")


def _clean_args(args) -> list[str]:
    """参数规整：过滤 None / 空串（修 P2-3 的 TypeError）"""
    out: list[str] = []
    for a in args or []:
        if a is None:
            continue
        s = str(a).strip()
        if s:
            out.append(s)
    return out


def _affix_field_to_key(field: str, percent: bool) -> str:
    """mihomo affix field → relic_score internal key

    待核（0.4.4，未获 A/B 级样本，不臆测别名）：治疗加成对应 enka 原始 type
    ``HealRatioBase``，但其在 mihomo parsed 里的 field 名（候选 heal_ratio /
    outgoing_heal / heal_rate 均未实测确认）暂未回填别名映射；待含奶妈
    （白露/罗刹/藿藿/灵砂等）真机面板样本确认 field 名后，再在此补映射并对齐
    权重表 ``outgoing_heal`` 键。当前未识别字段原样透传，不会被误记为有效词条。
    """
    if field == "hp":
        return "hp_pct" if percent else "hp"
    if field == "atk":
        return "atk_pct" if percent else "atk"
    if field == "def":
        return "def_pct" if percent else "def"
    if field == "spd":
        return "speed"
    # CHR-01 修复：能量恢复 mihomo 字段是 sp_rate，权重表叫 energy_regen
    if field == "sp_rate":
        return "energy_regen"
    if field in ("crit_rate", "crit_dmg", "effect_res", "effect_hit"):
        return field
    if field == "break_dmg":
        return "break_effect"
    if field in _DMG_FIELD_MAP:
        return _DMG_FIELD_MAP[field]
    return field


def _map_to_score_relics(char: Character) -> list[ScoreRelic]:
    """model.Relic → relic_score.Relic（供 panel.evaluate 使用）"""
    out: list[ScoreRelic] = []
    char_element = getattr(char, "element", "")
    for r in char.relics:
        slot_key = _SLOT_TO_KEY.get(r.slot, "HEAD")
        main_key = ""
        main_value = 0.0
        if r.main_affix:
            main_key = _affix_field_to_key(r.main_affix.field, r.main_affix.percent)
            main_value = r.main_affix.value * 100 if r.main_affix.percent else r.main_affix.value
            # CHR-03 修复：球部位的元素增伤必须匹配角色元素，不匹配则主词条记为无效
            # （main_ok 会因此判 False，提醒用户带错了球）
            if slot_key == "SPHERE" and main_key == "dmg_boost":
                field = r.main_affix.field
                if field == "elation_dmg":
                    # 欢愉命途增伤球：仅欢愉角色认；其他命途带欢愉球记为错球
                    if char.path != "欢愉":
                        main_key = "wrong_element_dmg"
                else:
                    field_element = _DMG_FIELD_TO_ELEMENT.get(field, "")
                    if field_element and char_element and field_element != char_element:
                        main_key = "wrong_element_dmg"
        sub_affixes = []
        for sa in r.sub_affix:
            key = _affix_field_to_key(sa.field, sa.percent)
            value = sa.value * 100 if sa.percent else sa.value
            sub_affixes.append(ScoreSubAffix(key=key, value=value))
        out.append(ScoreRelic(
            slot=slot_key,
            main_key=main_key,
            main_value=main_value,
            sub_affixes=sub_affixes,
            set_name=r.set_name,
            level=r.level,
        ))
    return out


def _build_verdict(char: Character):
    """跑 panel.evaluate 出总评；失败返回 None（不影响主流程）"""
    try:
        stat_map = {a.field: a for a in char.statistics}

        def _num(field: str, pct: bool = False) -> float:
            a = stat_map.get(field)
            if not a:
                return 0.0
            return a.value * 100 if pct else a.value

        panel_char = panel_mod.Character(
            name=char.name,
            rarity=char.rarity,
            rank=char.rank,
            element=char.element,
            path=char.path,
            level=char.level,
            relics=_map_to_score_relics(char),
            atk=_num("atk"),
            hp=_num("hp"),
            def_=_num("def"),
            speed=_num("spd"),
            crit_rate=_num("crit_rate", pct=True),
            crit_dmg=_num("crit_dmg", pct=True),
        )
        return panel_mod.evaluate(panel_char)
    except Exception as e:
        logger.debug(f"面板总评跳过: {e}")
        return None


def _panel_dict(char: Character) -> dict:
    """最终面板 6 项 → 卡片 dict；缺项返回 None，渲染层显示 —"""
    stat_map = {a.field: a for a in char.statistics}

    def _disp(field: str):
        a = stat_map.get(field)
        return a.display if a and a.display else None

    return {
        "atk": _disp("atk"),
        "hp": _disp("hp"),
        "def": _disp("def"),
        "speed": _disp("spd"),
        "crit_rate": _disp("crit_rate"),
        "crit_dmg": _disp("crit_dmg"),
    }


# ---------- 0.4.0 契约 §2 context 拼装辅助 ----------

def _stat_display(stat_map: dict, field: str) -> str | None:
    a = stat_map.get(field)
    return a.display if a and a.display else None


def _build_stats(char: Character) -> list[dict]:
    """契约 §2.1：恒定 8 项 + 至多 2 项可选，总项数 8–10。"""
    stat_map = {a.field: a for a in char.statistics}

    # 增伤行：欢愉命途优先 elation_dmg；其余按角色元素取对应元素增伤字段。
    # 对应增伤值缺失时不展示该行，不再回退成「元素伤害 —」的误导空项。
    dmg_label, dmg_value = "", None
    if char.path == "欢愉":
        # 欢愉命途的增伤字段是 elation_dmg，没有 imaginary/physical 等元素字段；
        # mihomo 解析后的属性名即「欢愉度」（IconJoy.png），有值时按原名展示。
        elation_value = _stat_display(stat_map, "elation_dmg")
        if elation_value:
            dmg_label, dmg_value = "欢愉度", elation_value
    else:
        dmg_field = _ELEMENT_TO_DMG_FIELD.get(char.element, "")
        dmg_value = _stat_display(stat_map, dmg_field) if dmg_field else None
        if dmg_value:
            dmg_label = f"{char.element}伤害" if char.element else "属性伤害"

    rows = [
        ("攻击", _stat_display(stat_map, "atk")),
        ("生命", _stat_display(stat_map, "hp")),
        ("防御", _stat_display(stat_map, "def")),
        ("速度", _stat_display(stat_map, "spd")),
        ("暴击率", _stat_display(stat_map, "crit_rate")),
        ("暴击伤害", _stat_display(stat_map, "crit_dmg")),
    ]
    if dmg_label and dmg_value:
        rows.append((dmg_label, dmg_value))
    rows.append(("效果抵抗", _stat_display(stat_map, "effect_res")))
    out = [{"label": label, "value": value or "—"} for label, value in rows]
    # 可选追加：击破特攻 / 效果命中 / 能量恢复效率，存在才出，最多补到 10 项
    extras = [("击破特攻", "break_dmg"), ("效果命中", "effect_hit"),
              ("能量恢复效率", "sp_rate")]
    for label, field in extras:
        if len(out) >= 10:
            break
        value = _stat_display(stat_map, field)
        if value:
            out.append({"label": label, "value": value})
    return out


def _build_skills(char: Character) -> list[dict]:
    """契约 §2：普攻/战技/终结技/天赋/秘技/欢愉技，最多 6 项；同类取最高等级。"""
    best: dict[str, object] = {}
    for sk in char.skills:
        if sk.type not in _SKILL_TYPE_ORDER:
            continue
        cur = best.get(sk.type)
        if cur is None or sk.level > cur.level:
            best[sk.type] = sk
    out: list[dict] = []
    for t in _SKILL_TYPE_ORDER:
        sk = best.get(t)
        if sk is None:
            continue
        out.append({
            "label": sk.type_text or _SKILL_TYPE_LABEL.get(t, ""),
            "level": sk.level,
            "max": sk.max_level,
        })
    return out[:6]


def _top5_substat_keys(path: str) -> set[str]:
    """命途权重表按权重降序前 5 项（契约 §2.2）。"""
    weights = relic_score._load_weights()
    table = weights["paths"].get(path) or weights["paths"].get("毁灭")
    if not table:
        return set()
    ordered = sorted(table.items(), key=lambda kv: (-kv[1], kv[0]))
    return {k for k, _ in ordered[:5]}


def _is_valid_substat(field: str, percent: bool, path: str, element: str) -> bool:
    """契约 §2.2：通用项恒有效；否则命中命途权重表前 5 项算有效。"""
    key = _affix_field_to_key(field, percent)
    if key in _GENERIC_SUBSTAT_KEYS:
        return True
    return key in _top5_substat_keys(path)


def _build_lightcone(char: Character) -> dict | None:
    lc = char.light_cone
    if not lc:
        return None
    attrs = {a.field: a.display for a in lc.attributes}
    icon_uri = assets.get_prop_uri(lc.icon) if lc.icon else None
    if icon_uri is None:
        icon_uri = assets.get_lightcone_uri(lc.id)
    return {
        "name": lc.name,
        "level": lc.level,
        "rank": lc.rank,
        "path_name": lc.path_name,
        "icon_uri": icon_uri,
        "hp": attrs.get("hp") or "—",
        "atk": attrs.get("atk") or "—",
        "def": attrs.get("def") or "—",
    }


def _build_relics(char: Character, verdict) -> list[dict]:
    score_by_slot = {s.slot: s for s in (verdict.relic_scores if verdict else [])}
    out: list[dict] = []
    for r in char.relics:
        key = _SLOT_TO_KEY.get(r.slot, "HEAD")
        sc = score_by_slot.get(key)
        main_label = r.main_affix.name if r.main_affix else ""
        main_value = r.main_affix.display if r.main_affix else ""
        icon_uri = assets.get_prop_uri(r.icon) if r.icon else None
        if icon_uri is None:
            icon_uri = assets.get_relic_uri(r.set_id, r.slot)
        main_icon_uri = assets.get_prop_uri(r.main_icon) if r.main_icon else None

        sub_rich: list[dict] = []
        sub_texts: list[str] = []
        for sa in r.sub_affix:
            text = (f"{sa.name} {sa.display}".strip() if sa.name else sa.display)
            sub_texts.append(text)
            active = _is_valid_substat(sa.field, sa.percent, char.path, char.element)
            sub_rich.append({
                "text": text,
                "active": active,
                "icon_uri": assets.get_prop_uri(sa.icon) if sa.icon else None,
            })

        main_stat = (f"{main_label} {main_value}".strip()
                     if main_label else main_value) or "-"
        out.append({
            "part": _RELIC_PART_FULL.get(r.slot, str(r.slot)),
            "slot": r.slot,
            "level": r.level,
            "set_name": r.set_name,
            "set_id": r.set_id,
            "icon_uri": icon_uri,
            "main_label": main_label,
            "main_value": main_value,
            "main_icon_uri": main_icon_uri,
            "sub_stats": sub_rich,
            "sub_texts": sub_texts,
            "grade": grade_letter(sc.score) if sc else None,
            "score": sc.score if sc else None,
            # 旧 Pillow 兜底兼容字段
            "main_stat": main_stat,
        })
    return out


def _profile_meta(uid: str, profile: "Profile | None" = None) -> dict:
    """
    卡片数据区口径：有缓存时间就用缓存时间并标「缓存」，
    否则用本次查询时间并标「本次查询」；不伪造成历史时间。
    P1-7：主源不可用回退过期缓存时，标「缓存（源暂不可用）」并注明兜底来源。
    """
    store = get_store()
    payload, fetched_at = store.get_character_cache(uid)
    now = int(time.time())
    if profile is not None and profile.stale:
        updated_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched_at or now))
        label = "缓存（源暂不可用）"
        data_source = profile.source or "缓存兜底"
    elif payload and fetched_at and (now - fetched_at) < CACHE_TTL:
        updated_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched_at))
        label = "缓存"
        data_source = "公开练度源"
    else:
        updated_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
        label = "本次查询"
        data_source = "公开练度源"
    return {"updated_at": updated_at, "updated_label": label, "data_source": data_source}


def _resolve_uid(req: Request) -> tuple[str, str]:
    """
    取用户绑定的 UID。
    返回 (uid, error_msg)；成功时 error_msg 为空串。
    不要求 Cookie——纯 UID 绑定也能查练度。
    """
    bind = get_store().get_user_bind(req.user_id)
    if not bind or not bind.uid:
        return "", "你还没有绑定 UID。请发送 #星铁绑定uid <你的UID>（例如 #星铁绑定uid 100000001）"
    return bind.uid, ""


def _handle_bind_uid(req: Request) -> Result:
    """#星铁绑定uid <uid>：纯 UID 绑定，不需要 Cookie"""
    args = _clean_args(req.args)
    if not args:
        return Result(False, "请提供 UID，格式：#星铁绑定uid 100000001")
    uid = args[0].strip()
    if not (uid.isdigit() and UID_MIN_LEN <= len(uid) <= UID_MAX_LEN):
        return Result(False, f"UID 格式不正确，应为 {UID_MIN_LEN}-{UID_MAX_LEN} 位纯数字")

    store = get_store()
    old = store.get_user_bind(req.user_id)
    if old and old.cookie:
        # 已有 Cookie 绑定，只更新 uid，不动 cookie / device_id
        store.set_user_bind(req.user_id, {"uid": uid})
        return Result(True, f"已更新绑定 UID：{uid}\n（原有 Cookie 绑定保留）")

    store.set_user_bind(req.user_id, {"uid": uid})
    return Result(
        True,
        f"绑定成功！\nUID：{uid}\n现在可以发送 #星铁角色列表 查看公开展示角色",
    )


def _parse_list_args(args: list[str]) -> tuple[str, int, bool]:
    """解析列表参数：元素筛选 / 页码 / 全部"""
    element = ""
    page = 1
    show_all = False
    for a in args:
        if a == "全部":
            show_all = True
        elif a.isdigit():
            page = max(1, int(a))
        elif a in _ELEMENT_NAMES:
            element = a
        else:
            element = element or a
    return element, page, show_all


def _format_list_text(profile: Profile, filtered: list[Character],
                      page_chars: list[Character], element: str,
                      page: int, show_all: bool, total_pages: int) -> str:
    lines = [
        f"开拓者：{profile.nickname}（UID {profile.uid}）",
        f"等级 {profile.level} ｜ 均衡 {profile.world_level} ｜ 成就 {profile.achievement_count}",
    ]
    if profile.avatar_count:
        lines.append(
            f"已拥有 {profile.avatar_count} 个角色；公开展示 {len(profile.characters)} 个"
            "（没出现的去米游社角色展示添加）"
        )
    else:
        lines.append(
            f"已展示 {len(profile.characters)} 个角色"
            "（来源限制：只统计米游社展示放出的角色）"
        )

    if element:
        lines += ["", f"【{element}】"]
    for i, c in enumerate(page_chars, 1):
        lines.append(
            f"{i}. {c.name}  {c.rarity}★  星魂{c.rank}  Lv.{c.level}  {c.element}·{c.path}"
        )

    lines.append("")
    if show_all or total_pages <= 1:
        lines.append(f"共 {len(filtered)} 个角色")
    elif page < total_pages:
        lines.append(f"共 {len(filtered)} 个，发 #星铁角色列表 {page + 1} 看下一页")
    else:
        lines.append(f"共 {len(filtered)} 个角色，已到最后一页")
    lines.append("发送 #星铁角色 <名字> 查看角色详情")
    return "\n".join(lines)


def _format_character_detail(c: Character) -> str:
    lines = [
        f"{c.name}  {c.rarity}★  星魂（命座）{c.rank}  等级{c.level}  "
        f"{c.element}·{c.path}（命途）"
    ]

    if c.light_cone:
        lc = c.light_cone
        lines.append(f"  光锥（装备）：{lc.name}  {lc.rarity}★ 叠影{lc.rank}  等级{lc.level}")

    if c.relic_sets:
        lines.append("  遗器（套装）：" + " ＋ ".join(c.relic_sets))

    # 遗器部位等级概览：［头15 手15 躯15 脚15 球15 绳15］
    slot_level = {}
    for r in c.relics:
        slot_level[r.slot] = r.level
    if slot_level:
        parts = []
        for slot in sorted(slot_level.keys()):
            label = _RELIC_SLOT_LABEL.get(slot, str(slot))
            parts.append(f"{label}{slot_level[slot]}")
        lines.append("  ［" + " ".join(parts) + "］")

    if c.skill_levels:
        parts = [f"{k}{v}" for k, v in c.skill_levels.items()]
        lines.append("  行迹（技能树）：" + " ".join(parts))

    # 面板：从 statistics 里挑关键字段
    stat_map = {a.field: a for a in c.statistics}

    def _pick(field: str) -> str:
        a = stat_map.get(field)
        return a.display if a else "-"

    core = [
        f"生命 {_pick('hp')}",
        f"攻击 {_pick('atk')}",
        f"防御 {_pick('def')}",
        f"速度 {_pick('spd')}",
    ]
    lines.append("  面板：" + " ｜ ".join(core))

    crit = [f"暴击 {_pick('crit_rate')}", f"暴伤 {_pick('crit_dmg')}"]
    # 元素增伤：从 statistics 里找元素增伤字段（白名单，避免把 crit_dmg 误判）
    dmg = [a for a in c.statistics if a.field in _ELEMENT_DMG_FIELDS]
    if dmg:
        label = dmg[0].name.replace("属性伤害提高", "增伤")
        crit.append(f"{label} {dmg[0].display}")
    lines.append("  " + " ｜ ".join(crit))
    lines.append("名词小词典：星魂=角色命座；命途=职业定位；遗器=装备套装；光锥=角色装备；行迹=技能树（更多见 #星铁帮助 全部）")

    return "\n".join(lines)


def _profile_to_card(profile: Profile, meta: dict) -> dict:
    """Profile dataclass → cards.account_card 期望的 dict"""
    # LS-8 概览聚合（只用已拉取到的展示角色字段，不额外联网、不跨命令拼接）：
    # 展示角色平均等级 / 最高等级；练度均分需逐角色跑评分，预算内不聚合，留待后续。
    levels = [c.level for c in profile.characters if c.level]
    display_max_level = max(levels) if levels else None
    display_avg_level = round(sum(levels) / len(levels), 1) if levels else None
    return {
        "nickname": profile.nickname,
        "uid": profile.uid,
        "level": profile.level,
        "world_level": profile.world_level,
        # 已获取角色总数用 avatar_count（space_info），不能用展示角色数（只会是 8 个）
        "character_count": profile.avatar_count or len(profile.characters),
        "light_cone_count": profile.light_cone_count,
        "relic_count": profile.relic_count,
        "achievement_count": profile.achievement_count,
        "display_characters": [c.name for c in profile.characters[:8]],
        "display_max_level": display_max_level,
        "display_avg_level": display_avg_level,
        **meta,
    }


def _char_to_card(c: Character, verdict, meta: dict) -> dict:
    """Character dataclass → 契约 §2 角色卡 context（同时保留旧 Pillow 兼容字段）"""
    # 后台预热立绘（非阻塞；命令线程绝不下载 portrait）
    try:
        asset_store.prepare_portrait(c.id)
    except Exception as e:
        logger.debug(f"portrait 预热跳过: {e}")

    relics = _build_relics(c, verdict)
    rank_icons = [
        u for u in (assets.get_prop_uri(rel) for rel in c.rank_icons[:6]) if u
    ]
    return {
        "name": c.name,
        "char_id": c.id,
        "level": c.level,
        "promotion": c.promotion,
        "eidolon": c.rank,
        "element": c.element,
        "element_color": c.element_meta.color,
        "path": c.path,
        "avatar_uri": assets.get_avatar_uri(c.id),
        "preview_uri": assets.get_preview_uri(c.id),
        "portrait_uri": assets.get_portrait_uri(c.id),
        "stats": _build_stats(c),
        "skills": _build_skills(c),
        "rank_icons": rank_icons,
        "light_cone": _build_lightcone(c),
        "relics": relics,
        "relic_sets": c.relic_set_items,
        "relic_avg_score": verdict.relic_avg_score if verdict else None,
        "conclusion": verdict.summary if verdict else "",
        "verdict_note": "",
        # LS-15：面板达标线与单件遗器档位线是两套口径，卡面注里分别点明
        "panel_note": verdict_copy.panel_threshold_note() if verdict else "",
        "data_source": meta.get("data_source", ""),
        "updated_at": meta.get("updated_at", ""),
        "updated_label": meta.get("updated_label", ""),
        "version": meta.get("version", ""),
        "app_name": meta.get("app_name", ""),
        "layout": "portrait",
        # 旧 Pillow / 0.3.0 模板兼容字段
        "panel": _panel_dict(c),
    }


def _maybe_card(draw, text: str) -> Result:
    """try 出图，失败降级纯文本；draw 是无参函数返回 PNG bytes"""
    try:
        png = draw()
        return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"卡片渲染失败，降级纯文本: {e}")
        return Result(True, text)


def _mihomo_error_result(e: MihomoError, command: str) -> Result:
    """练度数据源异常 → 三段式文案；源消息已含下一步时不重复追加"""
    msg = e.message
    if "下一步" not in msg and "请" not in msg:
        msg += f"\n下一步：稍后重发 {command}"
    return Result(False, msg)


def _handle_list(req: Request) -> Result:
    uid, err = _resolve_uid(req)
    if err:
        return Result(False, err)

    element, page, show_all = _parse_list_args(_clean_args(req.args))

    try:
        profile = get_profile(uid)
    except MihomoError as e:
        return _mihomo_error_result(e, "#星铁角色列表")
    except Exception as e:
        logger.error("角色列表查询失败", e)
        return Result(False, "这次没查到你的角色列表。\n原因：练度数据源暂时连不上。\n下一步：稍后重发 #星铁角色列表。")

    filtered = profile.characters
    if element:
        filtered = [x for x in filtered if x.element == element]

    if not filtered:
        return Result(False,
            f"没有找到「{element}」元素的公开角色。\n"
            "下一步：发 #星铁角色列表 查看全部公开角色；没出现的角色请到米游社 App「角色展示」添加。")

    total_pages = 1 if show_all else max(1, math.ceil(len(filtered) / PAGE_SIZE))
    if show_all:
        page_chars = filtered
    else:
        start = (page - 1) * PAGE_SIZE
        page_chars = filtered[start:start + PAGE_SIZE]
        if not page_chars:
            return Result(False,
                f"第 {page} 页没有角色。\n下一步：发 #星铁角色列表 1 从第一页看起。")

    meta = _profile_meta(uid, profile)
    text = _format_list_text(profile, filtered, page_chars,
                              element, page, show_all, total_pages)
    list_ctx = {
        "nickname": profile.nickname,
        "uid": profile.uid,
        "total": profile.avatar_count or len(profile.characters),
        "filter_label": element,
        "characters": [
            {"name": c.name, "level": c.level, "element": c.element,
             "path": c.path, "rank": c.rank}
            for c in page_chars
        ],
        "page": page,
        "pages": total_pages,
        **meta,
    }
    try:
        png = list_card(list_ctx)
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"列表卡渲染失败，降级纯文本: {e}")
    return Result(True, text)


def _handle_character(req: Request) -> Result:
    uid, err = _resolve_uid(req)
    if err:
        return Result(False, err)

    keyword = " ".join(_clean_args(req.args)).strip()
    if not keyword:
        return Result(False, "请指定要查询的角色，格式：#星铁角色 <名字>\n发送 #星铁角色列表 查看已展示角色")

    try:
        profile = get_profile(uid)
    except MihomoError as e:
        return _mihomo_error_result(e, "#星铁角色")
    except Exception as e:
        logger.error("角色详情查询失败", e)
        return Result(False, "这次没查到角色详情。\n原因：练度数据源暂时连不上。\n下一步：稍后重发 #星铁角色列表。")

    c = profile.find(keyword)
    if not c:
        names = "、".join(x.name for x in profile.characters)
        return Result(False,
            f"在公开角色展示里找不到「{keyword}」。\n"
            f"已展示：{names}\n"
            "下一步：发 #星铁角色列表 查看全部公开角色。")

    header = (
        f"开拓者：{profile.nickname}（UID {profile.uid}）\n"
        f"等级 {profile.level} ｜ 均衡 {profile.world_level} ｜ 成就 {profile.achievement_count}\n"
    )
    text = header + "\n" + _format_character_detail(c)

    verdict = _build_verdict(c)
    if verdict:
        parts = [f"遗器均分 {verdict.relic_avg_score:.0f}"]
        if verdict.weakest:
            parts.append("最弱：" + "/".join(verdict.weakest))
        text += "\n  ── " + "  ".join(parts)
        text += "\n" + verdict_copy.grade_bands_note()
        text += "\n" + verdict_copy.score_method_note()
        text += "\n" + verdict_copy.DAMAGE_ENGINE_NOTE

    meta = _profile_meta(uid, profile)
    return _maybe_card(lambda: character_card(_char_to_card(c, verdict, meta)), text)


def _handle_sources(req: Request) -> Result:
    """
    #星铁面板源            查看数据源与当前首选
    #星铁面板源 <源名>     手动指定首选源并持久化（重启仍生效）
    #星铁面板源 默认        清除手动指定，恢复默认顺序
    """
    sources = list_sources()
    enabled = [s for s in sources if s["enabled"]]
    disabled = [s for s in sources if not s["enabled"]]
    saved = get_source_priority()

    args = _clean_args(req.args)
    if args:
        target = args[0].strip()
        if target in ("默认", "重置", "reset", "default"):
            set_source_priority("")
            return Result(True, "已恢复默认数据源顺序。")
        valid = {s["name"]: s for s in sources}
        if target not in valid:
            names = "、".join(s["name"] for s in sources)
            return Result(False, f"未知数据源：{target}\n可选：{names}")
        if not valid[target]["enabled"]:
            return Result(False,
                f"{valid[target]['label']} 尚未启用（接口未实现），暂不可切换。\n"
                f"当前可用：{enabled[0]['label'] if enabled else '无'}")
        set_source_priority(target)
        return Result(True, f"已把首选练度数据源设为：{valid[target]['label']}（重启后仍生效）")

    lines = ["练度数据源（按尝试顺序）："]
    for i, s in enumerate(enabled, 1):
        mark = " ⭐首选" if (saved and s["name"] == saved) else ""
        lines.append(f"  {i}. {s['label']}{mark}")
    for s in disabled:
        note = s.get("note") or "预留，未启用"
        lines.append(f"  · {s['label']}（预留，{note}）")
    lines.append("")
    if len(enabled) == 1:
        lines.append(f"当前仅 {enabled[0]['label']} 一个可用源；主源不可用时，"
                     "若本地有近期缓存会先回退缓存数据，否则提示稍后再试。")
    else:
        lines.append("主源失败时自动切下一个；用 #星铁面板源 <源名> 可手动指定首选。")
    return Result(True, "\n".join(lines))


# ---- 注册 ----
register(
    ("星铁绑定uid", "星铁绑定UID", "星铁绑uid"),
    _handle_bind_uid,
    help_line="#星铁绑定uid <UID> - 只绑 UID 查练度，不需要 Cookie",
    group="账号",
)
register(
    ("星铁角色列表", "星铁展示角色", "星铁角色列表查询"),
    _handle_list,
    help_line="#星铁角色列表 - 查看米游社公开的展示角色",
    group="练度",
)
register(
    ("星铁角色", "星铁练度", "星铁面板"),
    _handle_character,
    help_line="#星铁角色 <名字> - 查看单个角色的练度卡",
    group="练度",
)
register(
    ("星铁面板源", "星铁数据源"),
    _handle_sources,
    help_line="#星铁面板源 - 查看/指定练度数据源",
    group="练度",
)
