"""
v1 凭证补全：Cookie 里带 stoken 就能换出缺失的 ltoken / cookie_token
=====================================================================

背景
----
米游社的用户 Cookie 实际混着两套凭证（分级见 core/bind/cred.py）：
- v1：cookie_token / ltoken / ltuid / stoken —— 记录类接口（note/index/challenge）认这套
- v2：ltoken_v2 / ltuid_v2 / cookie_token_v2 —— 只能查 UID/区服/昵称

不少用户从浏览器或旧客户端复制的 Cookie 是 v2-only，但里面往往还留着
stoken 或 stoken_v2。只要 stoken 还在，就不必让用户重新扫码或重新抓包：
服务端提供换票接口，可以把 stoken 换回 v1 的 ltoken 与 cookie_token。

换票口径（与 core/api/game_qr.py 扫码换票一致，已实测可用）
------------------------------------------------------------
- GET {passport-api}/account/auth/api/getLTokenBySToken            → data.ltoken
- GET {passport-api}/account/auth/api/getCookieAccountInfoBySToken → data.cookie_token / data.uid
- Cookie: mid=<mid>; <原字段名>=<token>（原来叫 stoken 就发 stoken，叫 stoken_v2 就发 stoken_v2）
- DS：client_type=5 + 4X salt，q=stoken=xxx（generate_ds2）
- x-rpc-device_id 沿用该账号绑定时的设备号，否则会被判成非本人设备

契约
----
1. 没有 stoken / stoken_v2 时**不发任何请求**，原样返回
2. 失败不抛异常：绑定不能因为补全失败而失败，只记 warn 并返回原 Cookie
3. 已存在的字段一律不覆盖，只补缺失项
4. 日志只打字段名与 retcode，不打 token 值
"""
import re

import requests

from ..utils.logger import Logger
from .config import REQUEST_TIMEOUT, URL_COOKIE_BY_STOKEN, URL_LTOKEN_BY_STOKEN
from .ds_sign import generate_ds2
from .game_qr import BBS_APP_VERSION, BBS_UA, bot_device_fp, bot_device_id

logger = Logger("TokenExchange")


class TokenExchangeError(Exception):
    def __init__(self, retcode, message):
        self.retcode = retcode
        self.message = message
        super().__init__(f"[{retcode}] {message}")


# ---------- Cookie 字段读写 ----------
def _get_field(cookie: str, name: str) -> str:
    """
    精确取字段值。必须是 `name=` / `; name=` / `, name=`，
    不能用子串：否则 stoken 会命中 stoken_v2。
    """
    if not cookie or not name:
        return ""
    m = re.search(rf"(?:^|;|,)\s*{re.escape(name)}\s*=\s*([^;,]*)", cookie, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _set_field(cookie: str, name: str, value: str) -> str:
    """按「; 」规整后写入字段：已存在则替换值，不存在则追加。"""
    parts: list[str] = []
    hit = False
    for seg in re.split(r"[;,]", cookie or ""):
        seg = seg.strip()
        if not seg or "=" not in seg:
            continue
        key, val = seg.split("=", 1)
        key = key.strip()
        if key.lower() == name.lower():
            parts.append(f"{key}={value}")
            hit = True
        else:
            parts.append(f"{key}={val.strip()}")
    if not hit:
        parts.append(f"{name}={value}")
    return "; ".join(parts)


def _read_stoken(cookie: str) -> tuple[str, str]:
    """返回 (token 值, 原字段名)；v1 优先，没有再看 v2。"""
    v1 = _get_field(cookie, "stoken")
    if v1:
        return v1, "stoken"
    v2 = _get_field(cookie, "stoken_v2")
    if v2:
        return v2, "stoken_v2"
    return "", ""


def _read_mid(cookie: str) -> str:
    for name in ("mid", "ltmid_v2", "account_mid_v2", "mid_v2"):
        value = _get_field(cookie, name)
        if value:
            return value
    return ""


def _read_uid(cookie: str) -> str:
    for name in ("ltuid", "account_id", "ltuid_v2"):
        value = _get_field(cookie, name)
        if value:
            return value
    return ""


# ---------- 请求 ----------
def _build_headers(token: str, token_field: str, mid: str,
                   device_id: str, device_fp: str) -> dict:
    cookie_parts = []
    if mid:
        cookie_parts.append(f"mid={mid}")
    cookie_parts.append(f"{token_field}={token}")
    return {
        "Cookie": "; ".join(cookie_parts),
        "x-rpc-app_version": BBS_APP_VERSION,
        "x-rpc-client_type": "5",
        "X-Requested-With": "com.mihoyo.hyperion",
        "Referer": "https://webstatic.mihoyo.com",
        "x-rpc-device_id": device_id,
        "x-rpc-device_fp": device_fp,
        "ds": generate_ds2(params={"stoken": token}),
        "User-Agent": BBS_UA,
    }


def _request(url: str, params: dict, headers: dict) -> dict:
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
        return resp.json()
    except Exception as e:  # noqa: BLE001 —— 网络/JSON 都归为一次失败，不冒泡
        raise TokenExchangeError(-1, f"请求失败：{type(e).__name__}")


def _exchange_ltoken(token: str, token_field: str, mid: str,
                     device_id: str, device_fp: str) -> tuple[int, str, str]:
    """返回 (retcode, message, ltoken)"""
    headers = _build_headers(token, token_field, mid, device_id, device_fp)
    data = _request(URL_LTOKEN_BY_STOKEN, {"stoken": token}, headers)
    retcode = data.get("retcode")
    if retcode != 0:
        return retcode, data.get("message") or "", ""
    return 0, "", ((data.get("data") or {}).get("ltoken") or "")


def _exchange_cookie_token(token: str, token_field: str, mid: str,
                           device_id: str, device_fp: str) -> tuple[int, str, str, str]:
    """返回 (retcode, message, cookie_token, uid)"""
    headers = _build_headers(token, token_field, mid, device_id, device_fp)
    data = _request(URL_COOKIE_BY_STOKEN, {"stoken": token}, headers)
    retcode = data.get("retcode")
    if retcode != 0:
        return retcode, data.get("message") or "", "", ""
    payload = data.get("data") or {}
    cookie_token = payload.get("cookie_token") or (payload.get("token") or {}).get("token") or ""
    return 0, "", cookie_token, str(payload.get("uid") or "")


# ---------- 对外入口 ----------
def fill_v1_from_stoken(cookie: str, device_id: str | None = None,
                        device_fp: str | None = None) -> tuple[str, list[str]]:
    """
    尝试用 Cookie 内的 stoken 补齐 v1 字段。

    返回 (新 Cookie, 本次补齐的字段名列表)。
    - 没有 stoken / 已经齐全 → 返回原串与空列表，且不发请求
    - 换票失败 → 返回原串（可能的其它补全结果）与已补字段，绝不抛异常
    """
    cookie = (cookie or "").strip()
    if not cookie:
        return cookie, []

    need_ltoken = not _get_field(cookie, "ltoken")
    need_cookie_token = not _get_field(cookie, "cookie_token")
    if not (need_ltoken or need_cookie_token):
        return cookie, []

    token, token_field = _read_stoken(cookie)
    if not token:
        return cookie, []

    mid = _read_mid(cookie)
    dev_id = device_id or bot_device_id()
    dev_fp = device_fp or bot_device_fp()

    filled: list[str] = []
    uid = ""

    if need_cookie_token:
        try:
            retcode, message, cookie_token, uid = _exchange_cookie_token(
                token, token_field, mid, dev_id, dev_fp)
            if retcode == 0 and cookie_token:
                cookie = _set_field(cookie, "cookie_token", cookie_token)
                filled.append("cookie_token")
            elif retcode == 0:
                logger.warn("stoken 换 cookie_token 接口返回空值，跳过")
            else:
                logger.warn(
                    f"stoken 换 cookie_token 失败 retcode={retcode} "
                    f"msg={(message or '')[:60]}")
        except Exception as e:  # noqa: BLE001
            logger.warn(f"stoken 换 cookie_token 异常: {type(e).__name__}")

    if need_ltoken:
        try:
            retcode, message, ltoken = _exchange_ltoken(
                token, token_field, mid, dev_id, dev_fp)
            if retcode == 0 and ltoken:
                cookie = _set_field(cookie, "ltoken", ltoken)
                filled.append("ltoken")
            elif retcode == 0:
                logger.warn("stoken 换 ltoken 接口返回空值，跳过")
            else:
                logger.warn(
                    f"stoken 换 ltoken 失败 retcode={retcode} "
                    f"msg={(message or '')[:60]}")
        except Exception as e:  # noqa: BLE001
            logger.warn(f"stoken 换 ltoken 异常: {type(e).__name__}")

    # 换票接口会顺带返回米游社账号 UID：缺 ltuid/account_id 时补上，供后续签名使用
    if uid.isdigit():
        if not _get_field(cookie, "ltuid"):
            cookie = _set_field(cookie, "ltuid", uid)
            filled.append("ltuid")
        if not _get_field(cookie, "account_id"):
            cookie = _set_field(cookie, "account_id", uid)
            filled.append("account_id")

    return cookie, filled
