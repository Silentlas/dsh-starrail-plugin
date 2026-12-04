"""
自然语言意图解析（R4-4）：纯规则 / 正则 / 关键词，不调模型、不新增依赖。

parse_intent(text) -> (command, args) | None

接线口径（见 core/router.py）：
- 只有 parse_command 解析不出「星铁*」命令时才走到这里；
- 文本不含星铁领域关键词时直接返回 None，普通闲聊不被劫持；
- 解析不出具体角色名时返回 None，不瞎编参数。

命令名与 core.registry 注册的 key 保持一致：
  星铁角色 / 星铁点评 / 星铁体力 / 星铁深渊 / 星铁诊断 / 星铁抽卡分析
  星铁模拟抽卡 / 星铁签到 / 星铁兑换码 / 星铁月历 / 星铁星琼预估
  星铁宇宙 / 星铁帮助 / 星铁角色列表
"""
import re

COMMAND_PREFIXES = ("#", "/", "！", "!")

# 领域关键词：命中其一才进入意图解析；都不命中视为闲聊，返回 None
DOMAIN_KEYWORDS = (
    "星铁", "崩铁", "开拓者", "体力", "开拓力", "练度", "练得怎么样", "练得咋样",
    "练得如何", "面板", "遗器", "深渊", "混沌", "虚构", "抽卡", "卡池", "点评",
    "角色", "忘却之庭", "末日幻影", "光锥", "保底", "这个号", "账号", "几抽出",
    "绑定", "登录", "配装", "组队", "配队", "编队", "队伍", "教程", "新手",
    # P0-4 扩覆盖：签到 / 兑换码 / 月历 / 星琼 / 宇宙 / 模拟抽 / 上手引导 / 角色列表
    "签到", "打卡", "兑换码", "礼包码", "cdk", "月历", "星琼", "宇宙",
    "模拟抽", "模拟十连", "抽个十连", "怎么用", "我的角色", "我的号",
)

# ---- 各意图的触发词 ----
# 模拟跃迁（娱乐）必须排在真实抽卡记录之前，避免「模拟抽卡」被劫持到抽卡分析
_SIM_GACHA_KEYWORDS = ("模拟抽卡", "模拟抽", "模拟十连", "抽个十连", "模拟跃迁")
_STAMINA_KEYWORDS = ("体力", "开拓力")
_ABYSS_KEYWORDS = ("深渊", "混沌", "虚构", "忘却之庭", "末日幻影")
_GACHA_KEYWORDS = ("抽卡记录", "抽卡分析", "抽卡统计", "几抽出", "保底", "卡池", "抽卡")
_COMMENT_KEYWORDS = ("点评", "评价")
_CHARACTER_KEYWORDS = ("练度", "练得怎么样", "练得咋样", "练得如何", "面板", "遗器")
_SIGN_KEYWORDS = ("签到", "打卡", "米游社签到")
_CODE_KEYWORDS = ("兑换码", "礼包码", "cdk")
_CALENDAR_KEYWORDS = ("月历", "开拓月历")
_STARJADE_KEYWORDS = ("星琼",)
_UNIVERSE_KEYWORDS = ("差分宇宙", "模拟宇宙", "宇宙")
_HELP_KEYWORDS = ("怎么用", "新手", "教程", "玩什么", "怎么玩")
# 角色列表入口：查自己公开角色 / 看自己账号整体
_ROSTER_KEYWORDS = ("我的角色", "查一下我的角色", "看看我的号", "看看我的账号", "我的号")

# 绑定 / 登录上手口语（XS-8）：只认显式登录问句，避免劫持普通闲聊
_BIND_KEYWORDS = (
    "怎么绑定", "如何绑定", "怎么绑", "如何绑", "绑定账号", "怎么登录", "如何登录",
    "怎么登录账号",
)
# 配队 / 组队口语（LS-11）
_TEAM_KEYWORDS = ("组队", "配队", "编队", "队伍搭配", "队伍建议")
# 配装 / 参考口语（LS-11）
_BUILD_KEYWORDS = ("配装", "遗器搭配", "怎么搭配", "装备搭配")

# 诊断类说法（不需要角色名）
_DIAGNOSE_PATTERNS = (
    r"诊断一下", r"诊断下", r"诊断这个号", r"诊断账号", r"账号诊断",
    r"看看?这个号", r"看看?账号", r"这个号(?:怎么样|如何|练得咋样|练得怎么样)",
    r"账号(?:整体)?(?:怎么样|如何|评估|练得咋样|练得怎么样)",
)

# 角色名提取时要剥掉的填充词 / 领域词（长词先剥，避免子串残留）
_STOP_PHRASES = (
    "帮我看看", "帮我查一下", "帮我", "看看一下", "看一下", "看看", "查询一下",
    "请问", "我的", "我", "那个", "这个", "一下", "怎么样", "如何", "咋样",
    "练得怎么样", "练得咋样", "练得如何", "练度", "面板", "遗器", "点评", "评价",
    "角色", "星铁", "崩铁", "开拓者", "还有多少", "还有", "多少", "满了没", "满了",
    "抽卡记录", "抽卡分析", "抽卡统计", "抽卡", "卡池", "保底", "深渊", "混沌",
    "虚构", "忘却之庭", "末日幻影", "体力", "开拓力", "光锥", "吗", "呢", "啊",
    "呀", "啦", "怎么", "打满", "通关", "满星", "几层", "的", "了",
    "配装", "配队", "组队", "编队", "队伍", "参考面板",
)

# 提取后仍属于通用词、不能当作角色名的集合
_STOP_NAMES = {"角色", "遗器", "面板", "练度", "光锥", "开拓者", "角色名", "配装", "配队", "组队", "编队", "队伍"}

# 长词先剥，避免「怎么样」先于「练得怎么样」被替换造成残留
_STOP_PHRASES = tuple(sorted(_STOP_PHRASES, key=len, reverse=True))

_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff0-9]+")
_PUNCT_RE = re.compile(r"[^\u4e00-\u9fff0-9]+")


def _strip_prefix(text: str) -> str:
    t = (text or "").strip()
    for p in COMMAND_PREFIXES:
        if t.startswith(p):
            t = t[len(p):].strip()
            break
    return t


def _extract_role(text: str) -> str:
    """
    从句子里提取候选角色名；提取不出返回空串。
    纯规则：剥掉填充词与领域词，取剩下最长的中文/数字串（2~8 字）。
    """
    t = text
    for phrase in _STOP_PHRASES:
        t = t.replace(phrase, " ")
    t = _PUNCT_RE.sub(" ", t)

    candidates = [run for run in _CN_RUN_RE.findall(t) if run]
    if not candidates:
        return ""
    # 最长候选优先；过滤通用词与过短/过长串
    candidates.sort(key=len, reverse=True)
    for name in candidates:
        if name in _STOP_NAMES:
            continue
        if 2 <= len(name) <= 8:
            return name
    return ""


def parse_intent(text: str) -> tuple[str, list[str]] | None:
    """
    解析自然语言说法。
    命中返回 (命令名, 参数列表)；未命中领域词或解析不出参数时返回 None。
    """
    t = _strip_prefix(text)
    if not t:
        return None

    # 领域词门槛：不命中一律视为闲聊，不劫持
    if not any(k in t for k in DOMAIN_KEYWORDS):
        return None

    # 1) 模拟跃迁（娱乐）→ 星铁模拟抽卡；必须先于真实抽卡记录规则
    if any(k in t for k in _SIM_GACHA_KEYWORDS):
        return ("星铁模拟抽卡", [])

    # 2) 抽卡记录 / 保底统计 → 星铁抽卡分析（无角色参数）
    if any(k in t for k in _GACHA_KEYWORDS):
        return ("星铁抽卡分析", [])

    # 3) 体力 / 开拓力
    if any(k in t for k in _STAMINA_KEYWORDS):
        return ("星铁体力", [])

    # 4) 深渊 / 混沌 / 虚构 / 忘却之庭
    if any(k in t for k in _ABYSS_KEYWORDS):
        return ("星铁深渊", [])

    # 5) 模拟宇宙 / 差分宇宙 → 星铁宇宙
    if any(k in t for k in _UNIVERSE_KEYWORDS):
        return ("星铁宇宙", [])

    # 6) 开拓月历 → 星铁月历
    if any(k in t for k in _CALENDAR_KEYWORDS):
        return ("星铁月历", [])

    # 7) 星琼预估 → 星铁星琼预估
    if any(k in t for k in _STARJADE_KEYWORDS):
        return ("星铁星琼预估", [])

    # 8) 兑换码 / 礼包码 / cdk → 星铁兑换码
    if any(k in t for k in _CODE_KEYWORDS):
        return ("星铁兑换码", [])

    # 9) 签到 / 打卡 → 星铁签到
    if any(k in t for k in _SIGN_KEYWORDS):
        return ("星铁签到", [])

    # 10) 点评 <角色>
    if any(k in t for k in _COMMENT_KEYWORDS):
        name = _extract_role(t)
        if name:
            return ("星铁点评", [name])
        return None

    # 11) 配队 / 组队口语 → 配队诊断（无角色名参数，LS-11）
    if any(k in t for k in _TEAM_KEYWORDS):
        return ("星铁配队诊断", [])

    # 12) 配装 / 参考口语 → 参考面板（LS-11）
    if any(k in t for k in _BUILD_KEYWORDS):
        return ("星铁参考面板", [])

    # 13) 查自己的角色 / 看自己的号 → 角色列表入口（无角色名参数）
    if any(k in t for k in _ROSTER_KEYWORDS):
        return ("星铁角色列表", [])

    # 14) 练度怎么查 / 如何看练度（无角色名）→ 角色列表入口；
    #     仅认显式问句（怎么/如何）；能提取到角色名时交给规则 15；
    #     「看看我的练度」无显式问句，仍按缺角色名回 None
    if (any(k in t for k in _CHARACTER_KEYWORDS)
            and any(w in t for w in ("怎么", "如何"))
            and not _extract_role(t)):
        return ("星铁角色列表", [])

    # 15) 练度 / 面板 / 遗器 <角色>
    if any(k in t for k in _CHARACTER_KEYWORDS):
        name = _extract_role(t)
        if name:
            return ("星铁角色", [name])
        return None

    # 16) 账号诊断（不需要角色名）
    if any(re.search(p, t) for p in _DIAGNOSE_PATTERNS):
        return ("星铁诊断", [])

    # 17) 怎么用 / 新手 / 教程 → 帮助向导
    if any(k in t for k in _HELP_KEYWORDS):
        return ("星铁帮助", [])

    # 18) 绑定 / 登录上手口语 → 绑定向导（XS-8 兜底）
    if any(k in t for k in _BIND_KEYWORDS):
        return ("星铁绑定", [])

    return None
