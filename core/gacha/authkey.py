"""
从用户粘贴的抽卡记录链接里解析 authkey / uid / region / game_biz。

链接形态：
  https://webstatic.mihoyo.com/hkrpg/event/e20211215gacha-v2/index.html#/record?authkey=xxx&lang=zh-cn
  https://act.mihoyo.com/.../gacha_record?...&authkey=xxx&lang=zh-cn
  authkey 在链接里常被 urlencode，需要 unquote 一次。
"""
import re
from urllib.parse import unquote

from . import config as gconfig
from .config import AUTHKEY_MIN_LEN
from ..utils.logger import Logger

logger = Logger("GachaAuth")

# authkey 通常是字母数字 + 少量符号（- _ . 之类）
_AUTHKEY_RE = re.compile(r"authkey=([^&#\s\"'<>]+)", re.IGNORECASE)
_UID_RE = re.compile(r"(?:^|[?&])uid=(\d{6,12})")
_REGION_RE = re.compile(r"region=([a-z0-9_]+)", re.IGNORECASE)
_GAME_BIZ_RE = re.compile(r"game_biz=([a-z0-9_]+)", re.IGNORECASE)
# authkey 合法字符（宽松）
_AUTHKEY_CHAR_RE = re.compile(r"^[A-Za-z0-9_\-\.]+$")

# 用户从聊天软件复制链接时，首尾可能带中文引号、< > 等包裹字符
_WRAP_CHARS = "\"'“”‘’<>()【】 \t\r\n"


class AuthkeyParseError(ValueError):
    """链接解析失败，message 是给用户看的人话"""


def _extract_param(link: str, regex: re.Pattern) -> str:
    """从完整链接里取参数（hash 路由和普通 query 都能覆盖）"""
    m = regex.search(link)
    return m.group(1) if m else ""


def parse_link(link: str) -> tuple[str, str, str, str]:
    """
    返回 (authkey, uid, region, game_biz)。
    uid/region/game_biz 可能为空串，缺省时由调用方回落国服默认值。
    失败抛 AuthkeyParseError。
    """
    raw = (link or "").strip()
    if not raw:
        raise AuthkeyParseError("没有收到链接内容，请把米游社抽卡记录页的完整链接发过来")

    # GAC-09：剥掉首尾包裹字符（中文引号、< >、括号等）
    raw = raw.strip(_WRAP_CHARS)

    # 1) unquote 一次（authkey 常被 urlencode）。
    #    不做第二次 unquote，否则字面 % 会被误解。
    decoded = unquote(raw)

    # 2) 提取 authkey（同时在 raw 和 decoded 里找，覆盖各种编码）
    authkey = _extract_param(decoded, _AUTHKEY_RE) or _extract_param(raw, _AUTHKEY_RE)
    if not authkey:
        raise AuthkeyParseError(
            "链接里没找到 authkey 参数。请回到米游社「抽卡记录」页，"
            "点右上角「导出记录/复制链接」后把完整链接发给我"
        )

    # 3) 字符集与长度校验
    if len(authkey) < AUTHKEY_MIN_LEN:
        logger.warn(f"authkey 长度异常: len={len(authkey)}")
        raise AuthkeyParseError(
            "链接里的 authkey 看起来不完整（长度过短）。请重新到米游社复制一次链接"
        )
    if not _AUTHKEY_CHAR_RE.match(authkey):
        logger.warn(f"authkey 字符集异常: len={len(authkey)} head={authkey[:6]}")
        raise AuthkeyParseError("authkey 含非法字符，请重新复制链接")

    # 4) uid / region / game_biz（可选，链接里一般不带）
    uid = _extract_param(decoded, _UID_RE) or _extract_param(raw, _UID_RE)
    region = _extract_param(decoded, _REGION_RE) or _extract_param(raw, _REGION_RE)
    game_biz = _extract_param(decoded, _GAME_BIZ_RE) or _extract_param(raw, _GAME_BIZ_RE)

    # 日志只打长度，绝不打原值（authkey 等价于临时凭证）
    logger.debug(
        f"authkey 解析成功 len={len(authkey)} uid={uid or '(空)'} "
        f"region={region or gconfig.DEFAULT_REGION} game_biz={game_biz or gconfig.DEFAULT_GAME_BIZ}"
    )
    return authkey, uid, region, game_biz
