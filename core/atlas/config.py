"""图鉴模块本地配置：枚举映射、来源口径、候选上限。

红线：不硬编码业务接口 URL；wiki 兜底端点见 wiki.py（预留、免凭证、单次不重试）。
索引枚举值与 StarRailRes index_new 口径对齐（characters / light_cones /
relic_sets / relics 四类索引样本见 scripts/out/poc/assets_probe/_index/）。
"""

# ---- 命途：StarRailRes 内部 key → 中文 ----
PATH_MAP: dict[str, str] = {
    "Warrior": "毁灭",
    "Rogue": "巡猎",
    "Mage": "智识",
    "Shaman": "同谐",
    "Priest": "丰饶",
    "Knight": "存护",
    "Warlock": "虚无",
    "Memory": "记忆",
    "Elation": "欢愉",
}

# ---- 属性：StarRailRes 内部 key → 中文 ----
ELEMENT_MAP: dict[str, str] = {
    "Physical": "物理",
    "Fire": "火",
    "Ice": "冰",
    "Thunder": "雷",
    "Wind": "风",
    "Quantum": "量子",
    "Imaginary": "虚数",
}

# ---- 遗器部位：内部 type → 中文 ----
RELIC_TYPE_MAP: dict[str, str] = {
    "HEAD": "头部",
    "HAND": "手部",
    "BODY": "躯干",
    "FOOT": "脚部",
    "OBJECT": "位面球",
    "NECK": "连结绳",
}

# 模糊候选最多回显条数
CANDIDATE_LIMIT = 8

# 编辑距离兜底阈值：归一化后与候选名的最小编辑距离 ≤ 该值才进候选
EDIT_DISTANCE_MAX = 2

# 来源口径标注（社区 / wiki 数据，非官方）
DATA_SOURCE = "StarRailRes 社区索引 · 米游社 wiki 口径（非官方）"

# 版本边界标注（P1-1）：本地索引条目不带版本字段，无法逐人标注收录版本；
# 因此不臆造具体版本号，统一声明「以本地索引与游戏内为准」。
INDEX_VERSION_LABEL = "社区索引版本未标注"
BOUNDARY_NOTE = "收录范围以本地社区索引为准；未收录的角色 / 光锥 / 遗器请以游戏内资料为准。"

# 索引四类端点（与 asset_store.INDEX_EPS 对齐）
EP_CHARACTERS = "characters"
EP_LIGHTCONES = "light_cones"
EP_RELIC_SETS = "relic_sets"
EP_RELICS = "relics"


def path_name(key: str) -> str:
    return PATH_MAP.get(str(key or ""), str(key or "—"))


def element_name(key: str) -> str:
    return ELEMENT_MAP.get(str(key or ""), str(key or "—"))


def relic_type_name(key: str) -> str:
    return RELIC_TYPE_MAP.get(str(key or ""), str(key or "—"))


def rarity_stars(rarity) -> str:
    """星级数字 → ★/☆ 串；未知返回 —。"""
    try:
        r = int(rarity)
    except (TypeError, ValueError):
        return "—"
    if r <= 0:
        return "—"
    return "★" * r + "☆" * max(0, 5 - r)
