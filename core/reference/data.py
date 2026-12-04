"""
参考面板 / 强度榜 离线口径数据。

⚠️ 口径声明（红线 §社区口径数据）：
- 本模块配装建议、达标线、梯队划分均为「社区经验整理」，综合当期主流玩家攻略与
  配队讨论，**非官方评级、不代表米哈游官方立场**；
- 每条数据必须带 ``source``（来源）与 ``updated_at``（更新时间）；
- 新角色 / 新版本环境变化后需人工复核再回填，不得由程序自动生成梯队结论。

事实与建议分层（P1-1）：
- **索引事实**（角色名 / 星级 / 命途 / 属性）取自 StarRailRes cn 角色索引快照，
  属 B 级社区索引事实；索引不含版本字段，故不逐人标注上线版本。
- **社区建议**（套装 / 主副词条 / 达标线 / 梯队）只对有可溯源依据的角色回填；
  无依据的条目显式标「社区口径待补」，不臆造评级与数值。

套装槽位规则（B 级依据：Star Rail Station 遗器分类表 / 米游社 wiki 开拓者笔记）：
- 隧洞遗器（外圈）：4 件套 / 2+2 散搭；
- 位面饰品（内圈）：仅有 2 件套，一个角色只能激活一套内圈 2 件效果，
  不存在「饰品 4 件套」，也不能把两套饰品 2+2 混搭。
"""

# ---- 口径元信息（整份数据集共用） ----
SOURCE_LABEL = "社区经验整理（综合当期主流玩家攻略与配队讨论，非官方评级）"
# 梯队分档来源：4.7 当期 MoC/PF/AS 三环境 B 级聚合榜交叉核对
# （hsrtierlist.net 2026-11-11 / Timesaver.GG 2026-11-17 / PlayerAuctions 2026-11-19），
# 分档仍属社区主观整理，非官方排名。
TIER_SOURCE_LABEL = "社区经验整理（4.7 当期三环境聚合榜交叉复核，非官方评级）"
DATA_VERSION = "2026-11-30"

# 配装建议与梯队评级的收录截止版本；索引事实名单以本地素材索引为准。
ADVICE_CUTOFF_VERSION = "4.7"
CUTOFF_LABEL = f"配装建议与梯队评级收录截止版本 {ADVICE_CUTOFF_VERSION}；索引事实名单以本地素材索引为准"

ROSTER_SOURCE_LABEL = "StarRailRes 本地索引 · 角色名/星级/命途/属性为索引事实（非官方）"
# 无评级 / 无建议依据时的统一占位标签
PENDING_LABEL = "社区口径待补"
# 达标线口径注记
THRESHOLD_NOTE = "达标线为社区经验·仅供参考，非官方标准；实测以角色面板为准"
# 通用副词条收益分组口径注记
STAT_GROUP_NOTE = "通用收益分组为社区口径，具体权重待补"

DISCLAIMER = "仅供参考：社区经验口径，非官方强度评级，具体以实战环境与队伍需求为准"

# 星铁命途白名单（用于强度榜参数校验与分组）
KNOWN_PATHS = (
    "毁灭", "巡猎", "智识", "同谐", "虚无", "存护", "丰饶", "记忆", "欢愉",
)

# ---- 达标线（P1-2）----
# 数值复用本仓 core/character/data/relic_weights.json 的 panel_lines 经验线
# （C 级经验值，待用实测校准）；本模块只做引用与分档展示，不新增臆造数值。
_DPS_PATHS = {"毁灭", "巡猎", "智识", "记忆"}
_SUPPORT_PATHS = {"同谐", "丰饶", "存护", "虚无", "欢愉"}

_THRESHOLDS_DPS: list[tuple[str, str]] = [
    ("暴击率", "≥55% 良 / ≥70% 优"),
    ("暴击伤害", "≥110% 良 / ≥140% 优"),
    ("速度", "≥120 良 / ≥134 优"),
    ("攻击力", "≥2500 良 / ≥3000 优"),
]
_THRESHOLDS_SUPPORT: list[tuple[str, str]] = [
    ("速度", "≥145 良 / ≥160 优"),
    ("生命上限", "—"),
    ("防御力", "—"),
]

# 光锥叠影优先级（P1-2）：离线库未取得逐光锥叠影档位依据，统一占位，不臆造。
SUPERIMPOSE_PENDING = "—（叠影优先级按具体光锥评估，离线库暂未收录逐光锥档位）"

# ---- 副词条通用收益分组（P2-1，轻量版；权重无来源，标社区口径待补） ----
STAT_VALUE_GROUPS: list[dict] = [
    {"label": "双暴", "items": ["暴击率", "暴击伤害"], "note": "输出向核心词条"},
    {"label": "速度", "items": ["速度"], "note": "行动顺序 / 循环向"},
    {"label": "攻击 / 生命 / 防御%", "items": ["攻击力%", "生命上限%", "防御力%"],
     "note": "按角色定位选取"},
    {"label": "功能词条", "items": ["效果命中", "效果抵抗", "击破特攻", "能量恢复效率"],
     "note": "按机制需求选取"},
]

# ---- 参考面板：角色配装思路（主词条 / 套装 / 副词条优先级） ----
# 字段说明：
#   role        定位简述
#   relic_sets  推荐遗器套装（含备注，可多套）；外圈隧洞遗器 + 内圈位面饰品
#   main_stats  部位 → 主词条优先级
#   substats    副词条优先级（由高到低）
# 配装口径核对自米游社 wiki 开拓者笔记角色词条（B 级社区攻略源），
# 新版本环境变化后需人工复核回填。
_PANELS_RAW: dict[str, dict] = {
    "卡芙卡": {
        "element": "雷", "path": "虚无",
        "role": "持续伤害（DOT）输出兼弱化辅助；DOT 不吃双暴",
        "relic_sets": [
            {"set": "幽锁深牢的系囚 4 件套", "note": "隧洞遗器·DOT 向主流"},
            {"set": "激奏雷电的乐队 4 件套", "note": "隧洞遗器·过渡主流"},
            {"set": "太空封印站 2 件 / 苍穹战线格拉默 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "攻击力%", "脚部": "速度",
                        "位面球": "雷属性伤害提高", "连结绳": "攻击力% / 能量恢复效率"},
        "substats": ["速度", "攻击力%", "效果命中", "击破特攻"],
    },
    "黄泉": {
        "element": "雷", "path": "虚无",
        "role": "直伤输出，终结技为主爆发手段，残梦充点联动",
        "relic_sets": [
            {"set": "死水深潜的先驱 4 件套", "note": "隧洞遗器·主流"},
            {"set": "出云显世与高天神国 2 件 / 停转的萨尔索图 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "攻击力% / 速度",
                        "位面球": "雷属性伤害提高 / 攻击力%", "连结绳": "攻击力%"},
        "substats": ["速度", "暴击率", "暴击伤害", "攻击力%"],
    },
    "希儿": {
        "element": "量子", "path": "巡猎",
        "role": "单体爆发输出，击杀/再行动联动",
        "relic_sets": [
            {"set": "繁星璀璨的天才 4 件套", "note": "隧洞遗器·双暴向主流"},
            {"set": "繁星竞技场 2 件 / 停转的萨尔索图 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "量子属性伤害提高", "连结绳": "攻击力%"},
        "substats": ["暴击率", "暴击伤害", "攻击力%", "速度"],
    },
    "景元": {
        "element": "雷", "path": "智识",
        "role": "群体爆发输出，依赖神君追加攻击",
        "relic_sets": [
            {"set": "毁烬焚骨的大公 4 件套 / 激奏雷电的乐队 4 件套", "note": "隧洞遗器主流"},
            {"set": "停转的萨尔索图 2 件", "note": "位面饰品"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "雷属性伤害提高", "连结绳": "攻击力% / 能量恢复效率"},
        "substats": ["速度", "暴击率", "暴击伤害", "攻击力%"],
    },
    "刃": {
        "element": "风", "path": "毁灭",
        "role": "消耗生命的站场输出，生命转伤害",
        "relic_sets": [
            {"set": "宝命长存的莳者 4 件套 / 晨昏交界的翔鹰 4 件套", "note": "隧洞遗器主流"},
            {"set": "谧宁拾骨地 2 件", "note": "位面饰品·生命/暴伤向，4.7 复核可用"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "生命上限% / 速度",
                        "位面球": "风属性伤害提高 / 生命上限%", "连结绳": "生命上限%"},
        "substats": ["暴击率", "暴击伤害", "生命上限%", "速度"],
    },
    "克拉拉": {
        "element": "物理", "path": "毁灭",
        "role": "反击型站场输出，受击联动史瓦罗",
        "relic_sets": [
            {"set": "街头出身的拳王 4 件套", "note": "隧洞遗器·反击向主流"},
            {"set": "停转的萨尔索图 2 件", "note": "位面饰品"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度 / 生命上限%",
                        "位面球": "物理属性伤害提高", "连结绳": "攻击力%"},
        "substats": ["暴击率", "暴击伤害", "攻击力%", "生命上限%"],
    },
    "希露瓦": {
        "element": "雷", "path": "智识",
        "role": "群体输出兼减防辅助",
        "relic_sets": [
            {"set": "激奏雷电的乐队 4 件套", "note": "隧洞遗器主流"},
            {"set": "繁星竞技场 2 件 / 太空封印站 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "雷属性伤害提高", "连结绳": "攻击力%"},
        "substats": ["速度", "暴击率", "暴击伤害", "攻击力%"],
    },
    "虎克": {
        "element": "火", "path": "毁灭",
        "role": "单体火属性输出，低命过渡可用",
        "relic_sets": [
            {"set": "熔岩锻铸的火匠 4 件套 / 死水深潜的先驱 4 件套", "note": "隧洞遗器·火伤向主流"},
            {"set": "太空封印站 2 件 / 繁星竞技场 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率", "脚部": "速度",
                        "位面球": "火属性伤害提高", "连结绳": "攻击力% / 能量恢复效率"},
        "substats": ["速度", "暴击率", "暴击伤害", "攻击力%"],
    },
    "阿兰": {
        "element": "雷", "path": "毁灭",
        "role": "低生命高攻的直伤输出，新手过渡",
        "relic_sets": [
            {"set": "激奏雷电的乐队 4 件套", "note": "隧洞遗器·过渡主流"},
            {"set": "太空封印站 2 件 / 繁星竞技场 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "雷属性伤害提高", "连结绳": "攻击力%"},
        "substats": ["暴击率", "暴击伤害", "速度", "攻击力%"],
    },
    "娜塔莎": {
        "element": "物理", "path": "丰饶",
        "role": "单体治疗，兼顾解控与生存",
        "relic_sets": [
            {"set": "戍卫风雪的铁卫 2 件（外圈散搭过渡）", "note": "隧洞遗器·生存向"},
            {"set": "不老者的仙舟 2 件 / 折断的龙骨 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "生命上限% / 治疗量加成", "脚部": "速度",
                        "位面球": "生命上限%", "连结绳": "能量恢复效率"},
        "substats": ["生命上限%", "速度", "效果抵抗", "防御%"],
    },
    "玲可": {
        "element": "量子", "path": "丰饶",
        "role": "群体治疗兼解控辅助",
        "relic_sets": [
            {"set": "云无留迹的过客 4 件套", "note": "隧洞遗器·治疗向主流"},
            {"set": "不老者的仙舟 2 件 / 折断的龙骨 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "生命上限%", "脚部": "速度",
                        "位面球": "生命上限%", "连结绳": "能量恢复效率"},
        "substats": ["生命上限%", "速度", "效果抵抗"],
    },
    "艾丝妲": {
        "element": "火", "path": "同谐",
        "role": "攻速/攻击辅助，充能循环向",
        "relic_sets": [
            {"set": "骇域漫游的信使 4 件套", "note": "隧洞遗器·辅助向主流"},
            {"set": "不老者的仙舟 2 件 / 折断的龙骨 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "生命上限%", "脚部": "速度",
                        "位面球": "生命上限%", "连结绳": "能量恢复效率"},
        "substats": ["速度", "生命上限%", "效果抵抗"],
    },
    "布洛妮娅": {
        "element": "风", "path": "同谐",
        "role": "增伤/拉条辅助，泛用支援核心",
        "relic_sets": [
            {"set": "骇域漫游的信使 4 件套 / 重循苦旅的司铎 4 件套", "note": "隧洞遗器主流"},
            {"set": "折断的龙骨 2 件 / 不老者的仙舟 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击伤害", "脚部": "速度",
                        "位面球": "生命上限% / 防御%", "连结绳": "能量恢复效率"},
        "substats": ["暴击伤害", "速度", "生命上限%", "防御%"],
    },
    "杰帕德": {
        "element": "冰", "path": "存护",
        "role": "群体护盾防护，队伍生存底盘",
        "relic_sets": [
            {"set": "净庭教宗的圣骑士 4 件套", "note": "隧洞遗器·护盾向主流"},
            {"set": "折断的龙骨 2 件", "note": "位面饰品"},
        ],
        "main_stats": {"躯干": "防御力% / 效果命中", "脚部": "速度 / 防御力%",
                        "位面球": "防御力%", "连结绳": "防御力% / 能量恢复效率"},
        "substats": ["效果抵抗", "防御力%", "速度"],
    },
    "佩拉": {
        "element": "冰", "path": "虚无",
        "role": "减防/去益辅助，效果命中向；可兼职辅 C",
        "relic_sets": [
            {"set": "晨昏交界的翔鹰 4 件套", "note": "隧洞遗器·高速辅助向"},
            {"set": "密林卧雪的猎人 4 件套", "note": "隧洞遗器·辅 C 冰伤向"},
            {"set": "折断的龙骨 2 件 / 不老者的仙舟 2 件 / 泛银河商业公司 2 件", "note": "位面饰品三选一"},
        ],
        "main_stats": {"躯干": "效果命中 / 暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "生命上限% / 防御% / 冰属性伤害提高（辅 C）",
                        "连结绳": "能量恢复效率"},
        "substats": ["效果命中", "速度", "暴击率", "暴击伤害", "生命上限%", "防御%"],
    },
    "桑博": {
        "element": "风", "path": "虚无",
        "role": "减防/持续伤害辅助",
        "relic_sets": [
            {"set": "幽锁深牢的系囚 4 件套 / 晨昏交界的翔鹰 4 件套", "note": "隧洞遗器主流"},
            {"set": "苍穹战线格拉默 2 件 / 泛银河商业公司 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "攻击力% / 效果命中", "脚部": "速度",
                        "位面球": "风属性伤害提高", "连结绳": "攻击力% / 能量恢复效率"},
        "substats": ["攻击力%", "速度", "效果命中"],
    },
    "黑塔": {
        "element": "冰", "path": "智识",
        "role": "群体输出，击杀联动追加攻击",
        "relic_sets": [
            {"set": "密林卧雪的猎人 4 件套 / 毁烬焚骨的大公 4 件套", "note": "隧洞遗器主流"},
            {"set": "停转的萨尔索图 2 件", "note": "位面饰品"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "冰属性伤害提高", "连结绳": "攻击力%"},
        "substats": ["速度", "暴击率", "暴击伤害", "攻击力%"],
    },
    "瓦尔特": {
        "element": "虚数", "path": "虚无",
        "role": "减速/压缩控场兼辅助",
        "relic_sets": [
            {"set": "死水深潜的先驱 4 件套 / 晨昏交界的翔鹰 4 件套", "note": "隧洞遗器主流"},
            {"set": "繁星竞技场 2 件 / 生命的翁瓦克 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害 / 效果命中", "脚部": "速度 / 攻击力%",
                        "位面球": "虚数属性伤害提高", "连结绳": "攻击力% / 能量恢复效率"},
        "substats": ["暴击率", "暴击伤害", "效果命中", "速度", "攻击力%"],
    },
    "开拓者（记忆）": {
        "element": "冰", "path": "记忆",
        "role": "召唤忆灵「迷迷」并提供真实伤害的辅助型角色",
        "relic_sets": [
            {"set": "凯歌祝捷的英豪 4 件套", "note": "隧洞遗器·记忆体系主流"},
            {"set": "晨昏交界的翔鹰 4 件套", "note": "隧洞遗器·速度向备选"},
            {"set": "沉陆海域露莎卡 2 件 / 生命的翁瓦克 2 件 / 奇想蕉乐园 2 件", "note": "位面饰品三选一"},
        ],
        "main_stats": {"躯干": "暴击伤害", "脚部": "速度 / 生命上限% / 防御%",
                        "位面球": "冰属性伤害提高 / 攻击力%", "连结绳": "能量恢复效率"},
        "substats": ["暴击伤害", "速度", "效果抵抗"],
    },
    "开拓者（欢愉）": {
        "element": "雷", "path": "欢愉",
        "role": "使队友立即施放欢愉技的辅助型角色",
        "relic_sets": [
            {"set": "应天涉远的卜者 4 件套", "note": "隧洞遗器·欢愉体系主流"},
            {"set": "骇域漫游的信使 4 件套", "note": "隧洞遗器·速度辅助备选"},
            {"set": "生命的翁瓦克 2 件 / 沉陆海域露莎卡 2 件", "note": "位面饰品二选一"},
        ],
        "main_stats": {"躯干": "暴击率 / 暴击伤害", "脚部": "速度",
                        "位面球": "生命上限% / 防御%", "连结绳": "能量恢复效率"},
        "substats": ["速度", "暴击率", "暴击伤害"],
    },
}

# 面板角色星级（StarRailRes cn 索引快照事实；开拓者形态索引未收录 → None 展示 —）
_PANEL_RARITY: dict[str, int | None] = {
    "卡芙卡": 5, "黄泉": 5, "希儿": 5, "景元": 5, "刃": 5, "克拉拉": 5,
    "希露瓦": 4, "虎克": 4, "阿兰": 4, "娜塔莎": 4, "玲可": 4, "艾丝妲": 4,
    "布洛妮娅": 5, "杰帕德": 5, "佩拉": 4, "桑博": 4, "黑塔": 4, "瓦尔特": 5,
    "开拓者（记忆）": None, "开拓者（欢愉）": None,
}

# ---- 索引事实补充名单（无离线配装建议 / 无评级依据） ----
# 事实取自 StarRailRes cn 角色索引快照（2026-11-30）：星级 / 命途 / 属性。
# 索引中 {NICKNAME} 占位条目（8001–8010）、变体 / 联动条目（1504–1513 等）
# 未纳入静态名单；运行时本地索引若含其余条目，评级与配装一律标待补。
_ROSTER_EXTRA: dict[str, dict] = {
    "飞霄": {"rarity": 5, "path": "巡猎", "element": "风"},
    "云璃": {"rarity": 5, "path": "毁灭", "element": "物理"},
    "灵砂": {"rarity": 5, "path": "丰饶", "element": "火"},
    "貊泽": {"rarity": 4, "path": "巡猎", "element": "雷"},
    "忘归人": {"rarity": 5, "path": "虚无", "element": "火"},
    "米沙": {"rarity": 4, "path": "毁灭", "element": "冰"},
    "星期日": {"rarity": 5, "path": "同谐", "element": "虚数"},
    "翡翠": {"rarity": 5, "path": "智识", "element": "量子"},
    "波提欧": {"rarity": 5, "path": "巡猎", "element": "物理"},
    "乱破": {"rarity": 5, "path": "智识", "element": "虚数"},
    "大丽花": {"rarity": 5, "path": "虚无", "element": "火"},
    "大黑塔": {"rarity": 5, "path": "智识", "element": "冰"},
    "阿格莱雅": {"rarity": 5, "path": "记忆", "element": "雷"},
    "缇宝": {"rarity": 5, "path": "同谐", "element": "量子"},
    "万敌": {"rarity": 5, "path": "毁灭", "element": "虚数"},
    "那刻夏": {"rarity": 5, "path": "智识", "element": "风"},
    "赛飞儿": {"rarity": 5, "path": "虚无", "element": "量子"},
    "遐蝶": {"rarity": 5, "path": "记忆", "element": "量子"},
    "白厄": {"rarity": 5, "path": "毁灭", "element": "物理"},
    "风堇": {"rarity": 5, "path": "记忆", "element": "风"},
}

# ---- 强度榜：整体梯队（社区主观划分，仅作参考） ----
# chars 必须出现在 _PANELS_RAW 中；未收录角色不强行入榜。
# 说明：本榜仅覆盖上述离线收录角色；4.7 当期三环境（MoC/PF/AS）聚合榜交叉复核后，
# 老角色按外部榜档位回落；其余 3.x–4.7 新角色未取得 B 级评级依据，列入「社区口径待补」，
# 不代表强度评价。分档为当期社区主观整理，新环境上线后需人工复核。
_TIER_RAW: list[dict] = [
    {"tier": "T0", "label": "泛用核心", "chars": ["黄泉"]},
    {"tier": "T1", "label": "强力主力 / 优质辅助",
     "chars": ["卡芙卡", "希儿", "景元", "瓦尔特", "布洛妮娅",
               "开拓者（欢愉）", "开拓者（记忆）"]},
    {"tier": "T2", "label": "特定配向可用", "chars": ["刃", "艾丝妲", "玲可", "黑塔"]},
    {"tier": "T3", "label": "环境下位 / 特定投资可用",
     "chars": ["杰帕德", "克拉拉", "佩拉", "娜塔莎", "希露瓦", "桑博", "虎克", "阿兰"]},
]


def _thresholds_for(path: str) -> list[dict]:
    """按命途分档给达标线；数值复用仓内经验线，缺失项显式「—」。"""
    rows = _THRESHOLDS_DPS if path in _DPS_PATHS else _THRESHOLDS_SUPPORT
    return [{"metric": m, "line": l} for m, l in rows]


def _stamp(name: str, record: dict) -> dict:
    """给单条面板补上名称、来源、更新时间与派生字段（红线：必填，不得省略）。"""
    out = dict(record)
    out["name"] = name
    out["source"] = SOURCE_LABEL
    out["updated_at"] = DATA_VERSION
    out["rarity"] = _PANEL_RARITY.get(name)
    out["thresholds"] = _thresholds_for(record.get("path", ""))
    out["threshold_note"] = THRESHOLD_NOTE
    out["superimpose"] = SUPERIMPOSE_PENDING
    out["substat_groups"] = STAT_VALUE_GROUPS
    out["stat_group_note"] = STAT_GROUP_NOTE
    out["cutoff_version"] = ADVICE_CUTOFF_VERSION
    return out


def all_panel_names() -> list[str]:
    return sorted(_PANELS_RAW.keys())


def get_panel(name: str) -> dict | None:
    """精确匹配单个角色参考面板；无收录返回 None。"""
    record = _PANELS_RAW.get((name or "").strip())
    return _stamp(name, record) if record else None


def match_panels(keyword: str) -> list[dict]:
    """按关键词匹配参考面板：先精确，再包含；返回去重后的命中列表。"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    exact = _PANELS_RAW.get(kw)
    if exact:
        return [_stamp(kw, exact)]
    hits: list[dict] = []
    seen: set[str] = set()
    for name, record in _PANELS_RAW.items():
        if kw in name or name in kw:
            if name not in seen:
                seen.add(name)
                hits.append(_stamp(name, record))
    return hits


# ---- 索引事实名册（P1-1） ----

# 本地索引联动条目 / 占位条目 id 段（StarRailRes 快照实测口径，见 probe 索引）
_VARIANT_ID_LO, _VARIANT_ID_HI = 1504, 1513
_NICKNAME_ID_LO, _NICKNAME_ID_HI = 8001, 8010
_LOCAL_FACTS_CACHE: dict[str, dict] | None = None


def _local_index_entries() -> dict[str, dict]:
    """只读本地素材索引缓存（命令路径不联网），返回 ``name → {rarity,path,element}``。

    缓存缺失 / JSON 损坏一律返回空 dict，静态名册兜底；占位（``{NICKNAME}``）、
    变体 / 联动条目按 id 段与名称特征过滤，英文代号条目不入册。
    """
    global _LOCAL_FACTS_CACHE
    if _LOCAL_FACTS_CACHE is not None:
        return _LOCAL_FACTS_CACHE

    entries: dict[str, dict] = {}
    try:
        import json  # noqa: PLC0415 - 延迟导入，避免模块加载期依赖渲染包
        from ..render import asset_store  # noqa: PLC0415
        from ..atlas import config as atlas_cfg  # noqa: PLC0415

        idx_path = asset_store.cache_dir() / "index" / "characters.json"
        if idx_path.exists():
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for cid, v in raw.items():
                    if not isinstance(v, dict):
                        continue
                    name = str(v.get("name") or "").strip()
                    if not name or "{" in name:
                        continue
                    if "LV" in name or "★" in name:
                        continue
                    if name.isascii():  # Saber / Archer 等英文代号联动条目
                        continue
                    try:
                        cid_num = int(str(cid))
                    except (TypeError, ValueError):
                        cid_num = 0
                    if (_VARIANT_ID_LO <= cid_num <= _VARIANT_ID_HI or
                            _NICKNAME_ID_LO <= cid_num <= _NICKNAME_ID_HI):
                        continue
                    path_cn = atlas_cfg.path_name(v.get("path"))
                    element_cn = atlas_cfg.element_name(v.get("element"))
                    if path_cn not in KNOWN_PATHS or element_cn == "—":
                        continue
                    entries[name] = {"rarity": v.get("rarity"),
                                     "path": path_cn, "element": element_cn}
    except Exception:  # 本地索引不可用不影响静态名册，降级为空
        entries = {}

    _LOCAL_FACTS_CACHE = entries
    return entries


def _tier_of(name: str) -> str | None:
    for t in _TIER_RAW:
        if name in t["chars"]:
            return t["tier"]
    return None


def roster_facts(name: str) -> dict | None:
    """角色索引事实查询：优先面板库，再补索引事实名单；未收录返回 None。

    返回字段：name / rarity / path / element / has_advice / tier。
    tier 为 None 表示无评级依据，展示层标「社区口径待补」。
    """
    name = (name or "").strip()
    if not name:
        return None
    if name in _PANELS_RAW:
        record = _PANELS_RAW[name]
        return {"name": name, "rarity": _PANEL_RARITY.get(name),
                "path": record.get("path"), "element": record.get("element"),
                "has_advice": True, "tier": _tier_of(name)}
    extra = _ROSTER_EXTRA.get(name)
    if extra:
        return {"name": name, "rarity": extra["rarity"],
                "path": extra["path"], "element": extra["element"],
                "has_advice": False, "tier": None}
    local = _local_index_entries().get(name)
    if local:
        return {"name": name, "rarity": local["rarity"],
                "path": local["path"], "element": local["element"],
                "has_advice": False, "tier": None}
    return None


def all_roster() -> list[dict]:
    """全量索引事实名册（面板 + 静态补充 + 本地索引），按名称排序。"""
    out: list[dict] = []
    seen: set[str] = set()
    for name in _PANELS_RAW:
        fact = roster_facts(name)
        if fact:
            out.append(fact)
            seen.add(name)
    for name, extra in _ROSTER_EXTRA.items():
        out.append({"name": name, "rarity": extra["rarity"],
                    "path": extra["path"], "element": extra["element"],
                    "has_advice": False, "tier": None})
        seen.add(name)
    for name, local in _local_index_entries().items():
        if name in seen:
            continue
        out.append({"name": name, "rarity": local["rarity"],
                    "path": local["path"], "element": local["element"],
                    "has_advice": False, "tier": None})
    out.sort(key=lambda f: f["name"])
    return out


def pending_by_path(path: str = "") -> list[dict]:
    """无评级依据的角色（社区口径待补）；可按命途过滤。"""
    rows = [f for f in all_roster() if f["tier"] is None]
    if path:
        rows = [f for f in rows if f["path"] == path]
    return rows


def overall_tiers() -> list[dict]:
    """整体梯队榜（带来源/更新时间）。"""
    return [
        {"tier": t["tier"], "label": t["label"], "chars": list(t["chars"]),
         "source": TIER_SOURCE_LABEL, "updated_at": DATA_VERSION}
        for t in _TIER_RAW
    ]


def tiers_by_path(path: str) -> list[dict]:
    """按命途过滤整体梯队；该命途无收录时返回空列表。"""
    path = (path or "").strip()
    if path not in KNOWN_PATHS:
        return []
    tiers: list[dict] = []
    for t in _TIER_RAW:
        chars = [c for c in t["chars"]
                 if _PANELS_RAW.get(c, {}).get("path") == path]
        if chars:
            tiers.append({"tier": t["tier"], "label": t["label"], "chars": chars,
                          "source": TIER_SOURCE_LABEL, "updated_at": DATA_VERSION})
    return tiers
