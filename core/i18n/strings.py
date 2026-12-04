"""
界面文案翻译表（P2-6）

- ``zh`` 为默认语言与缺词回退源；``en`` 仅显式开启时使用；
- 命令名 / 命令匹配串保持中文，不在此表翻译；
- 新增译文只补本表，不动命令分发逻辑；不接入 GLM。
"""

DEFAULT_LANG = "zh"
FALLBACK_LANG = "zh"
SUPPORTED_LANGS = ("zh", "en")

STRINGS: dict[str, dict[str, str]] = {
    "zh": {
        # 帮助菜单
        "help.title": "星穹铁道助手",
        "help.group.steps": "3 步上手",
        "help.group.stats": "查练度",
        "help.group.gacha": "抽卡与工具",
        "help.desc.bind": "绑定账号：按你的当前状态给唯一推荐",
        "help.desc.binduid": "只绑 UID 查练度，不需要 Cookie",
        "help.desc.charlist": "查看米游社公开的展示角色",
        "help.desc.char": "查看单个角色的练度卡",
        "help.desc.card": "账号概览卡：等级/成就/展示角色/更新时间",
        "help.desc.review": "AI 点评单个角色的遗器与面板",
        "help.desc.warp": "私聊粘贴米游社抽卡记录链接",
        "help.desc.warpanalysis": "保底 / 五星数 / 欧非分档",
        "help.desc.codes": "当前版本可领取的兑换码",
        "help.desc.bindstatus": "查看当前凭证能用到哪一步",
        "help.desc.atlas": "角色/光锥/遗器资料索引",
        "help.desc.warpio": "跨工具导入 / 导出抽卡记录（私聊）",
        "help.desc.all": "查看全部命令",
        # 帮助分组（注册表 GROUP_ORDER）
        "group.账号": "账号",
        "group.练度": "练度",
        "group.抽卡": "抽卡",
        "group.其它": "其它",
        # 卡片通用标签
        "card.data_source": "数据源",
        "card.updated": "更新",
        "card.data_note": "数据来自米游社公开信息",
        "section.light_cone": "光锥",
        "section.relics": "遗器",
        "section.stats": "面板",
        "section.skills_eidolon": "技能 · 星魂",
        "section.account": "账号",
        "section.collection": "收藏",
        "section.display_characters": "展示角色",
        "section.data": "数据",
        "empty.no_light_cone": "未装备光锥",
        "empty.no_relics": "暂无遗器数据",
        "empty.no_characters": "尚未公开角色展示",
        # 高频用户文案
        "copy.private_hint": "绑定/扫码/Cookie 请私聊我操作，群里不处理敏感信息",
    },
    "en": {
        # 帮助菜单
        "help.title": "Honkai: Star Rail Assistant",
        "help.group.steps": "Quick Start",
        "help.group.stats": "Character Builds",
        "help.group.gacha": "Warp & Tools",
        "help.desc.bind": "Bind account: unique recommendation based on your status",
        "help.desc.binduid": "Bind UID only to check builds, no Cookie needed",
        "help.desc.charlist": "View publicly displayed characters on HoYoverse",
        "help.desc.char": "View the build card of one character",
        "help.desc.card": "Account overview: level / achievements / display characters / update time",
        "help.desc.review": "AI review of one character's relics and stats",
        "help.desc.warp": "Paste the HoYoverse warp record link in private chat",
        "help.desc.warpanalysis": "Pity / 5-star count / luck rating",
        "help.desc.codes": "Redeem codes available in the current version",
        "help.desc.bindstatus": "Check how far your credentials can go",
        "help.desc.atlas": "Character / Light Cone / Relic index",
        "help.desc.warpio": "Import / export warp records between tools (private chat)",
        "help.desc.all": "View all commands",
        # 帮助分组
        "group.账号": "Accounts",
        "group.练度": "Builds",
        "group.抽卡": "Warps",
        "group.其它": "Others",
        # 卡片通用标签
        "card.data_source": "Source",
        "card.updated": "Updated",
        "card.data_note": "Data from public HoYoverse info",
        "section.light_cone": "Light Cone",
        "section.relics": "Relics",
        "section.stats": "Stats",
        "section.skills_eidolon": "Skills · Eidolon",
        "section.account": "Account",
        "section.collection": "Collection",
        "section.display_characters": "Displayed Characters",
        "section.data": "Data",
        "empty.no_light_cone": "No light cone equipped",
        "empty.no_relics": "No relic data",
        "empty.no_characters": "No public character display",
        # 高频用户文案
        "copy.private_hint": "Bind / QR login / Cookie: please contact me in private chat; sensitive info is not handled in groups.",
    },
}
