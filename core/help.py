"""
分层帮助（F1-1）

- ``default``：首屏 ≤12 行命令，按「3 步上手 → 查练度 → 抽卡与工具」分组；
- ``all``：按「账号 / 练度 / 抽卡 / 其它」四组展开注册表全部规范命令，别名不出行。

文案事实源：``docs/命令清单-0.2.0.md`` 第三节；本模块不写业务分发逻辑。
"""
import json
from pathlib import Path

from . import registry
from . import i18n

_FOOTER = "绑定/扫码/Cookie 请私聊我操作，群里不处理敏感信息"

# 规格第三节逐字文案（头部版本号在 render 时按 plugin.json 回填，避免版本漂移）
DEFAULT_HELP: list[str] = [
    "=== 星穹铁道助手 v0.2.0 ===",
    "【3 步上手】",
    "① 绑 UID：#星铁绑定uid <UID>；② 查公开练度：#星铁角色列表；③ 扫码 / 绑 Cookie 升级完整体验",
    "三种方式：UID 只查公开练度；Cookie 是手动粘贴登录态；扫码走米游社 App 授权登录",
    "#星铁绑定 - 绑定账号：按你的当前状态给唯一推荐",
    "#星铁绑定uid <UID> - 只绑 UID 查练度，不需要 Cookie",
    "#星铁角色列表 - 查看米游社公开的展示角色",
    "【查练度】",
    "#星铁角色 <名字> - 查看单个角色的练度卡",
    "#星铁卡片 - 账号概览卡：等级/成就/展示角色/更新时间",
    "#星铁点评 <角色名> - AI 点评单个角色的遗器与面板",
    "#星铁图鉴 - 角色/光锥/遗器资料索引",
    "【日常例行】",
    "#星铁体力 / #星铁签到 / #星铁月历 / #星铁兑换码 - 体力核对、每日签到、开拓月历与兑换码（体力/签到/月历需完整体验凭证）",
    "【抽卡与工具】",
    "#星铁抽卡 <链接> - 私聊粘贴米游社抽卡记录链接",
    "#星铁抽卡分析 - 保底 / 五星数 / 欧非分档",
    "#星铁导入srgf / #星铁抽卡导出 - 跨工具导入 / 导出抽卡记录（私聊）",
    "#星铁帮助 全部 - 查看全部命令",
    "",
    _FOOTER,
]

# 高频名词小词典（全量帮助末尾附解释；关键输出文案就地括注时口径与此一致）
GLOSSARY: list[tuple[str, str]] = [
    ("星魂", "角色命座，叠加提升角色强度，0 即未解锁"),
    ("命途", "角色职业定位，如毁灭 / 巡猎 / 同谐 / 虚无 / 存护 / 丰饶等"),
    ("遗器", "角色装备套装，分外圈隧洞遗器与内圈位面饰品"),
    ("行迹", "角色技能树，含普攻 / 战技 / 终结技 / 天赋 / 秘技加点"),
    ("开拓力", "即体力，消耗用于刷本"),
    ("光锥", "角色专属装备（武器）"),
    ("位面球", "遗器内圈饰品部位（第 5 件）"),
    ("击破特攻", "提升击破伤害的词条"),
    ("效果抵抗", "降低被控制概率的词条"),
    ("效果命中", "提升施加减益概率的词条"),
    ("能量恢复效率", "提升终结技充能速度的词条"),
    ("速度", "决定角色行动顺序的词条"),
    ("暴击", "暴击率 / 暴击伤害的合称"),
    ("练度", "角色 / 光锥 / 遗器的养成水平（等级、技能、词条等）"),
    ("面板", "角色攻击 / 生命 / 防御 / 速度 / 暴击率 / 暴击伤害等属性"),
    ("叠影", "光锥精炼等级"),
    ("连结绳", "遗器内圈饰品部位（第 6 件）"),
    ("均衡等级", "账号世界等级，决定掉落与敌人强度"),
    ("UID", "游戏内账号编号（纯数字）；只绑 UID 即可查公开练度，不需要登录凭证"),
    ("Cookie", "浏览器或客户端保存的登录凭证串，手动粘贴给机器人即可绑定（进阶方式）"),
    ("登录态 / 凭证", "证明账号已登录的信息，由扫码授权或粘贴 Cookie 获得；完整体验功能需要它"),
    ("公开练度", "账号在米游社对外展示的角色练度，无需登录凭证即可查询"),
    ("完整体验", "需游戏登录凭证才能使用的功能范围：体力、签到、月历、深渊、战绩卡片等"),
    ("扫码绑定", "用米游社 App 扫描机器人给出的二维码完成授权登录，是升级完整体验的推荐方式"),
]


def _plugin_version() -> str:
    try:
        meta = json.loads(
            (Path(__file__).resolve().parent.parent / "plugin.json").read_text(encoding="utf-8")
        )
        return str(meta.get("version", "未知"))
    except Exception:
        return "未知"


# 默认首屏命令 token → 译文键（命令名保持中文，只翻译 `- ` 后的描述）
_DESC_KEYS: dict[str, str] = {
    "星铁绑定": "help.desc.bind",
    "星铁绑定uid": "help.desc.binduid",
    "星铁角色列表": "help.desc.charlist",
    "星铁角色": "help.desc.char",
    "星铁卡片": "help.desc.card",
    "星铁点评": "help.desc.review",
    "星铁图鉴": "help.desc.atlas",
    "星铁抽卡": "help.desc.warp",
    "星铁抽卡分析": "help.desc.warpanalysis",
    "星铁导入srgf": "help.desc.warpio",
    "星铁兑换码": "help.desc.codes",
    "星铁绑定状态": "help.desc.bindstatus",
    "星铁帮助": "help.desc.all",
}

# 首屏分组标题 → 译文键
_GROUP_KEYS: dict[str, str] = {
    "3 步上手": "help.group.steps",
    "查练度": "help.group.stats",
    "抽卡与工具": "help.group.gacha",
}


def _translate_default_line(line: str, lang: str) -> str:
    """翻译首屏命令行描述；命令 token 保持中文。缺词回退原中文行。"""
    if not line.startswith("#"):
        return line
    head, sep, desc = line.partition(" - ")
    if not sep:
        return line
    token = head[1:].split()[0]
    key = _DESC_KEYS.get(token)
    if not key:
        return line
    return f"{head} - {i18n.t(key, lang)}"


def _render_default(lang: str) -> str:
    lines = list(DEFAULT_HELP)
    lines[0] = f"=== {i18n.t('help.title', lang)} v{_plugin_version()} ==="
    if lang == "zh":
        return "\n".join(lines)
    out = [lines[0]]
    for line in DEFAULT_HELP[1:]:
        if line.startswith("【") and line.endswith("】"):
            key = _GROUP_KEYS.get(line[1:-1])
            out.append(f"【{i18n.t(key, lang)}】" if key else line)
        else:
            out.append(_translate_default_line(line, lang))
    out.extend(["", i18n.t("copy.private_hint", lang)])
    return "\n".join(out)


# 规格表别名 → 规范名（冻结自 docs/命令清单-0.2.0.md 第二节）。
# 注册表可能仍按独立 handler 登记个别别名（跨包收敛前），渲染帮助时一律折叠到规范名。
_ALIAS_OF: dict[str, str] = {
    "星铁绑定UID": "星铁绑定uid",
    "星铁绑uid": "星铁绑定uid",
    "星铁扫码": "星铁扫码登录",
    "星铁游戏扫码登录": "星铁扫码登录",
    "星铁登录状态": "星铁扫码状态",
    "星铁扫码查询": "星铁扫码状态",
    "星铁扫码取消": "星铁取消扫码",
    "星铁绑定CK": "星铁绑定ck",
    "星铁状态": "星铁绑定状态",
    "星铁绑定健康": "星铁绑定状态",
    "星铁cookie帮助": "星铁ck帮助",
    "ck帮助": "星铁ck帮助",
    "cookie帮助": "星铁ck帮助",
    "星铁全部解绑": "星铁解绑全部",
    "星铁多账号": "星铁账号列表",
    "星铁我的账号": "星铁账号列表",
    "星铁切换": "星铁切换账号",
    "星铁展示角色": "星铁角色列表",
    "星铁角色列表查询": "星铁角色列表",
    "星铁练度": "星铁角色",
    "星铁面板": "星铁角色",
    "星铁数据源": "星铁面板源",
    "星铁主页": "星铁卡片",
    "星铁账号概览": "星铁卡片",
    "星铁开拓力": "星铁体力",
    "星铁开拓月历": "星铁月历",
    "星铁忘却之庭": "星铁深渊",
    "星铁混沌": "星铁深渊",
    "星铁深渊虚构": "星铁深渊",
    "星铁虚构叙事": "星铁深渊",
    "星铁深渊上期": "星铁深渊",
    "星铁礼包码": "星铁兑换码",
    "星铁cdk": "星铁兑换码",
    "星铁配装": "星铁参考面板",
    "星铁参考": "星铁参考面板",
    "星铁组队": "星铁配队诊断",
    "星铁配队": "星铁配队诊断",
    "星铁wiki": "星铁攻略",
    "星铁打法": "星铁攻略",
    "星铁角色点评": "星铁点评",
    "星铁号练度": "星铁诊断",
    "星铁差分宇宙": "星铁宇宙",
    "星铁概览": "星铁卡片",
}


# 账号组新人上手路径顺序（XS-11）：向导 → 绑 UID → 扫码 → 状态 → 取消 →
# Cookie 绑定 → 教程 → 多账号 → 切换 → 解绑；未列入的命令排在末尾
_ACCOUNT_ORDER = [
    "星铁绑定", "星铁绑定uid", "星铁扫码登录", "星铁扫码状态", "星铁取消扫码",
    "星铁绑定ck", "星铁ck帮助", "星铁账号列表", "星铁切换账号", "星铁解绑",
    "星铁解绑全部",
]


def _line_token(line: str) -> str:
    """帮助行首的命令 token（去掉 # 与参数）。"""
    head = line.partition(" - ")[0]
    return head[1:].split()[0] if head.startswith("#") else head


def _render_all(lang: str) -> str:
    """四组展开；别名折叠到规范名；同一 handler / 同一帮助行只出一次。

    分组标题按语言翻译；命令帮助行保留中文（冷门命令文案允许回退中文）。
    """
    groups: dict[str, list[str]] = {g: [] for g in registry.GROUP_ORDER}
    seen_lines: set[str] = set()
    seen_handlers: set[int] = set()

    for cmd, (g, line) in registry._HELP.items():
        if not line:
            continue
        if cmd in _ALIAS_OF:
            continue
        handler = registry._HANDLERS.get(cmd)
        if handler is not None:
            hid = id(handler)
            if hid in seen_handlers:
                continue
            seen_handlers.add(hid)
        elif line in seen_lines:
            continue
        seen_lines.add(line)
        groups.setdefault(g, []).append(line)

    # 账号组按新人上手路径重排（XS-11），其余组保持注册顺序
    groups["账号"].sort(
        key=lambda ln: _ACCOUNT_ORDER.index(_line_token(ln))
        if _line_token(ln) in _ACCOUNT_ORDER else len(_ACCOUNT_ORDER)
    )

    lines = [f"=== {i18n.t('help.title', lang)} v{_plugin_version()} ==="]
    for g in registry.GROUP_ORDER:
        entries = groups.get(g)
        if entries:
            lines.append(f"【{i18n.t(f'group.{g}', lang)}】")
            lines.extend(entries)
    # 兜底：未归入已知分组的命令，不重复输出已知分组
    for g, entries in groups.items():
        if g not in registry.GROUP_ORDER:
            lines.append(f"【{i18n.t(f'group.{g}', lang)}】")
            lines.extend(entries)
    # 名词小词典：高频术语解释，仅中文展示（多语言本轮不做）
    lines.append("")
    lines.append("【名词小词典】")
    for term, expl in GLOSSARY:
        lines.append(f"· {term}：{expl}")
    # 按玩家类型推荐命令组合
    lines.append("")
    lines.append("【按场景选命令】")
    lines.append("· 新手：#星铁绑定uid <UID> → #星铁角色列表 → #星铁角色 <名字>")
    lines.append("· 老手：#星铁参考面板 <名字> → #星铁强度榜 → #星铁攻略 <名字>")
    lines.append("· 日常：#星铁体力 / #星铁月历 / #星铁签到 / #星铁兑换码")
    lines.append("· 定时类：体力阈值只在你主动查询时顺带核对，机器人不做后台主动提醒")
    lines.append("· 抽卡：#星铁抽卡 <链接> → #星铁抽卡分析 → #星铁抽卡建议")
    lines.extend(["", i18n.t("copy.private_hint", lang)])
    return "\n".join(lines)


def render(mode: str = "default", lang: str | None = None) -> str:
    """``mode`` 取 ``default`` 或 ``all``；其它值按 default 处理。

    ``lang`` 缺省走 :func:`i18n.get_lang`；默认中文，向后兼容。
    """
    target = i18n.normalize_lang(lang or i18n.get_lang())
    if mode == "all":
        return _render_all(target)
    return _render_default(target)
