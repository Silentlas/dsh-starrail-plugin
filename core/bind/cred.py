"""
凭证分级（P0-3 修复的共享契约）
==============================

米游社 Cookie 里其实混着两套凭证，权限完全不同：

- v1（游戏登录凭证）：`cookie_token` / `stoken`
  由「游戏扫码」或浏览器登录态换取，记录类接口认这套。
- v2（网页登录凭证）：`ltoken_v2` / `ltuid_v2` / `cookie_token_v2`
  只够调 `getUserGameRolesByCookie`（查 UID/区服/昵称），
  对 `index` / `note` / `challenge` / `month_info` 一律返回 10041。

历史缺陷：旧代码用 `"cookie_token" in cookie` 做子串判断，
`cookie_token_v2` 也算命中，于是 v2-only 的 Cookie 被判「绑定正常」，
用户随后在体力/月历/深渊上反复撞 10041 —— 这就是「绑定正常却什么都不能用」的根因。

本模块只做判断与文案，不落库、不发请求。
`core/api/commands.py`、`core/bind/service.py` 都从这里取，避免各自写一套口径。
"""
import re

LEVEL_NONE = "none"   # 没绑 Cookie（可能只绑了 UID）
LEVEL_V2 = "v2"       # 只有网页登录凭证：只能查公开练度/面板
LEVEL_V1 = "v1"       # 有游戏登录凭证：记录类接口可用

# 界面展示用的短标签（对外只说体验等级，不暴露凭证类型技术词）
LEVEL_LABELS = {
    LEVEL_NONE: "未绑定",
    LEVEL_V2: "基础体验",
    LEVEL_V1: "完整体验",
}


def _has_field(cookie: str, name: str) -> bool:
    """
    精确判断 Cookie 里有没有名为 name 的字段。
    必须是 `name=` 或 `; name=`，不能用子串：否则 cookie_token 会命中 cookie_token_v2。
    """
    if not cookie or not name:
        return False
    pattern = rf"(?:^|;|,)\s*{re.escape(name)}\s*="
    return re.search(pattern, cookie, re.IGNORECASE) is not None


def has_v1(cookie: str) -> bool:
    """是否有游戏登录凭证（cookie_token v1 或 stoken v1）"""
    return _has_field(cookie, "cookie_token") or _has_field(cookie, "stoken")


def has_v2(cookie: str) -> bool:
    """是否有网页登录凭证"""
    return (
        _has_field(cookie, "ltoken_v2")
        or _has_field(cookie, "cookie_token_v2")
        or _has_field(cookie, "ltoken")
    )


def detect_cred_level(cookie: str) -> str:
    """
    判定凭证等级。优先级：v1 > v2 > none。
    v1 同时可能带 v2 字段，但只要拿到 v1 就按 v1 处理（记录类接口可用）。
    """
    if not cookie or not str(cookie).strip():
        return LEVEL_NONE
    if has_v1(cookie):
        return LEVEL_V1
    if has_v2(cookie):
        return LEVEL_V2
    # 有 Cookie 但一个已知凭证字段都没有：按 v2 处理（能过绑定校验的概率极低）
    return LEVEL_V2


def level_label(level: str) -> str:
    return LEVEL_LABELS.get(level, LEVEL_LABELS[LEVEL_NONE])


def can_query_records(level: str) -> bool:
    """记录类接口（体力/月历/深渊/战绩卡片）是否可用"""
    return level == LEVEL_V1


# 需要 v1 才能用的功能统一提示。命令层在请求前就用它提前拦截，
# 不要等接口返回 10041 再解释——那样用户只会觉得「机器人坏了」。
RECORD_FEATURE_HINT = (
    "当前这份绑定只能查看公开练度与角色面板。\n"
    "体力、月历、深渊、签到、战绩卡片需要完整体验登录态，现在这份权限不足。\n"
    "下一步任选其一：\n"
    "1) 私聊发送 #星铁扫码登录，用米游社 App 扫码后 #星铁扫码状态\n"
    "2) 重新复制完整浏览器 Cookie，再 #星铁绑定ck <Cookie>"
)

# 真正未绑定（连 UID 都没绑）的统一引导。注意：仅绑了 UID 的用户
# 不能用这条口径，否则会被误报「还没绑定」。
NOT_BOUND_HINT = "你还没有绑定账号，请先私聊发送 #星铁绑定 查看推荐绑定方式"

# 仅绑 UID（有 UID、无登录凭证）的统一提示：与 v2 基础体验口径一致——
# 可查公开练度，记录类功能需升级完整体验；不得出现「未绑定」字样。
UID_ONLY_HINT = (
    "你目前只绑定了 UID，可以查看公开练度与角色面板。\n"
    "体力、月历、深渊、签到、战绩卡片需要完整体验登录态，当前权限不足。\n"
    "下一步任选其一：\n"
    "1) 私聊发送 #星铁扫码登录，用米游社 App 扫码后 #星铁扫码状态\n"
    "2) #星铁绑定ck <Cookie> 粘贴浏览器登录态"
)


def record_gate(cookie: str, uid: str = "") -> str:
    """
    记录类命令的统一闸门。
    返回空字符串 = 放行；返回文案 = 提前拦截并原样回给用户。

    三态口径：
    - v1 凭证：放行；
    - v2 网页凭证：RECORD_FEATURE_HINT（基础体验，仅公开练度）；
    - 无 Cookie：再按是否已有 UID 区分——有 UID 走 UID_ONLY_HINT（仅绑 UID），
      连 UID 都没有才走 NOT_BOUND_HINT（真正未绑定）。
    """
    level = detect_cred_level(cookie)
    if can_query_records(level):
        return ""
    if level == LEVEL_NONE:
        return UID_ONLY_HINT if uid else NOT_BOUND_HINT
    return RECORD_FEATURE_HINT
