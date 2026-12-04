"""
用户文案工具（F1-2）

- 三段式错误/空态文案：发生了什么 → 为什么 → 下一步命令；
- 禁词表：技术词只允许进日志，不允许出现在用户可见文案里。

本模块不 import 任何业务模块，可被命令层 / 测试层复用。
"""

from .i18n import t as _i18n_t

# 用户可见文案禁词（小写匹配）。技术词只允许出现在日志与代码内部。
FORBIDDEN_WORDS: tuple[str, ...] = (
    "retcode",
    "cookie_token",
    "ltoken",
    "stoken",
    "cookie_token_v2",
    "deepseekapikey",
    "mihomo.me",
    "v1 凭证",
    "v2 凭证",
    "10041",
    "10001",
    "-10001",
    "traceback",
    "http 4xx",
)

# 群聊敏感操作统一引导语
PRIVATE_CHAT_HINT = "绑定/扫码/Cookie 请私聊我操作，群里不处理敏感信息"

# 完整体验功能边界说明：未绑定 / 凭证不足被拦截时补充，讲透功能清单、
# 凭证类型与可执行下一步；技术词不进用户文案。
FULL_FEATURE_EXPLAINER = (
    "体力、签到、月历、深渊、战绩卡片属于完整体验功能，需要游戏登录凭证"
    "（米游社扫码授权或粘贴 Cookie）。\n"
    "下一步：私聊发送 #星铁绑定 查看推荐绑定方式；绑定后可发 #星铁绑定状态 检查凭证权限。"
)


def private_hint(lang: str | None = None) -> str:
    """私聊敏感操作引导语（随界面语言；默认中文，向后兼容）。"""
    return _i18n_t("copy.private_hint", lang)


def build(what_happened: str, why: str, next_step: str) -> str:
    """
    三段式文案：同一句内包含「发生了什么」「为什么」，第三段必须是可执行命令。

    示例：
        build("这次没查到你的角色列表", "练度数据源暂时连不上",
              "稍后重发 #星铁角色列表")
    """
    parts = [p for p in (what_happened, why, next_step) if p]
    return "\n".join(parts)


def scan_forbidden(text: str) -> list[str]:
    """返回文案里命中的禁词（小写、去重、保持表内顺序）。"""
    low = (text or "").lower()
    hits: list[str] = []
    for word in FORBIDDEN_WORDS:
        if word and word in low and word not in hits:
            hits.append(word)
    return hits
