"""
游戏登录二维码（combo/panda）流程
与扫码网页登录的区别：
- 这里扫的是「登录游戏」的二维码，扫完拿到的是 game_token
- game_token 可以换到 stoken，再换出 ltoken / cookie_token（v1 凭证）
- v1 凭证才是战绩类接口（note/index/角色练度）认的，网页扫码给的 ltoken_v2 权限不够

契约：
1. fetch 与 query 必须用同一个 device（就是 body 里的 device 字段）
2. ticket 在 data 里可能为 null，得从 url 尾部截 24 位
3. 查询返回 Confirmed 时，data.payload.raw 是 JSON 字符串，含 uid 与 token
"""
import json
import random
import string
import time
import uuid
from urllib.parse import quote

import requests

from .ds_sign import generate_passport_ds, generate_game_token_ds, generate_ds2
from .config import (
    GAME_QR_APP_ID, URL_GAME_QR_FETCH, URL_GAME_QR_QUERY,
    URL_S_TOKEN_BY_GAME_TOKEN, URL_S_TOKEN_BY_GAME_TOKEN_V1,
    URL_COOKIE_BY_GAME_TOKEN,
    URL_LTOKEN_BY_STOKEN, URL_COOKIE_BY_STOKEN,
    URL_STOKEN_V2_BY_V1, REQUEST_TIMEOUT,
)

BBS_APP_VERSION = "2.118.1"  # 米游社官网下载页当前版本（2026-11）
UA = f"Mozilla/5.0 (Linux; Android 12) Mobile miHoYoBBS/{BBS_APP_VERSION}"
BBS_UA = UA

GAME_QR_STATUS_WAIT = "Init"
GAME_QR_STATUS_SCANNED = "Scanned"
GAME_QR_STATUS_CONFIRMED = "Confirmed"
GAME_QR_STATUS_CANCELLED = "Cancelled"
GAME_QR_STATUS_EXPIRED = "Expired"


class GameQrError(Exception):
    def __init__(self, retcode, message):
        self.retcode = retcode
        self.message = message
        super().__init__(f"[{retcode}] {message}")


def new_device_id() -> str:
    return str(uuid.uuid4()).upper()


def bot_device_id() -> str:
    """
    固定的插件设备号。
    米游社对「新设备」有风控（-3503 设备风险），每次换新 device 等于每次都当新设备，
    所以这里持久化一个稳定值，验证过一次之后就是可信设备。
    """
    from ..utils.store import get_store
    key = "qr_device_id"
    try:
        saved = get_store().get_setting(key)
        if saved:
            return saved
    except Exception:
        saved = None
    value = new_device_id()
    try:
        get_store().set_setting(key, value)
    except Exception:
        pass
    return value


def bot_device_fp() -> str:
    """固定设备指纹（13 位十六进制）。优先环境变量，其次落库，最后随机。"""
    import os
    env = os.environ.get("STARRAIL_DEVICE_FP", "").strip()
    if env:
        return env
    from ..utils.store import get_store
    key = "qr_device_fp"
    try:
        saved = get_store().get_setting(key)
        if saved:
            return saved
    except Exception:
        saved = None
    value = "".join(random.choices("0123456789abcdef", k=13))
    try:
        get_store().set_setting(key, value)
    except Exception:
        pass
    return value


def _post(url: str, body: dict, headers: dict | None = None) -> dict:
    h = {"Content-Type": "application/json", "User-Agent": UA}
    if headers:
        h.update(headers)
    try:
        resp = requests.post(url, json=body, headers=h, timeout=REQUEST_TIMEOUT)
        return resp.json()
    except Exception as e:
        raise GameQrError(-1, f"请求失败：{e}")


def _post_query(url: str, params: dict, headers: dict | None = None) -> dict:
    """POST，但业务参数走 query string（getTokenByGameToken 的实际口径）。"""
    h = {"Content-Type": "application/json", "User-Agent": UA}
    if headers:
        h.update(headers)
    try:
        resp = requests.post(url, params=params, headers=h, timeout=REQUEST_TIMEOUT)
        return resp.json()
    except Exception as e:
        raise GameQrError(-1, f"请求失败：{e}")


def _get(url: str, params: dict | None = None, headers: dict | None = None) -> dict:
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    try:
        resp = requests.get(url, params=params or {}, headers=h, timeout=REQUEST_TIMEOUT)
        return resp.json()
    except Exception as e:
        raise GameQrError(-1, f"请求失败：{e}")


def fetch_qr(device_id: str) -> tuple[str, str]:
    """取游戏登录二维码，返回 (二维码内容 url, ticket)"""
    data = _post(URL_GAME_QR_FETCH,
                 {"app_id": GAME_QR_APP_ID, "device": device_id, "bbs": False},
                 {"x-rpc-app_id": "bll8iq97cem8"})
    if data.get("retcode") != 0:
        raise GameQrError(data.get("retcode"), data.get("message") or "获取二维码失败")

    payload = data.get("data") or {}
    qr_url = payload.get("url")
    if not qr_url:
        raise GameQrError(-1, "接口没有返回二维码链接")
    # ticket 有时为空，从 url 尾部取 24 位
    ticket = payload.get("ticket") or qr_url[-24:]
    return qr_url, ticket


def query_status(ticket: str, device_id: str) -> tuple[str, dict]:
    """
    查询扫码状态，返回 (status, data)
    注意：接口返回的字段名是 stat（不是 status），未扫码时值是 "Init"
    """
    data = _post(URL_GAME_QR_QUERY,
                 {"app_id": GAME_QR_APP_ID, "device": device_id, "ticket": ticket},
                 {"x-rpc-app_id": "bll8iq97cem8"})
    if data.get("retcode") != 0:
        raise GameQrError(data.get("retcode"), data.get("message") or "查询扫码状态失败")
    payload = data.get("data") or {}
    status = payload.get("stat") or payload.get("status") or GAME_QR_STATUS_WAIT
    return status, payload


def _decode_jsonish(raw):
    """把可能被 JSON 编码一次/两次、或被 URL 编码的字符串解成对象。"""
    from urllib.parse import unquote
    for decoder in (lambda s: s, unquote):
        try:
            val = json.loads(decoder(raw))
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if isinstance(val, str):
            try:
                val = json.loads(val)
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        return val
    return raw


def parse_payload(payload: dict) -> tuple[str, str, dict]:
    """从 Confirmed 的 payload 里取出 (uid, game_token, 原始字段)

    实测返回有两层：data.payload.payload.raw。旧代码只读 data.raw，拿到 None
    就报「登录凭证格式异常」。这里先下钻一层，再兼容 raw 为 dict / JSON 字符串 /
    URL 编码 / 二次编码。
    """
    inner = payload.get("payload") if isinstance(payload, dict) else None
    if isinstance(inner, dict):
        payload = inner

    raw = payload.get("raw")
    if raw is None:
        raw = payload.get("data")
    if isinstance(raw, str):
        raw = _decode_jsonish(raw)
    if not isinstance(raw, dict):
        raise GameQrError(-1, "登录凭证格式异常")

    uid = str(raw.get("uid") or raw.get("account_id") or raw.get("mid") or "")
    token = raw.get("token") or raw.get("game_token") or ""
    if not uid or not token:
        raise GameQrError(-1, "登录凭证缺少 uid 或 token")
    return uid, token, raw


def exchange_stoken(account_id: str, game_token: str,
                    device_id: str | None = None,
                    device_fp: str | None = None) -> tuple[str, str, str]:
    """用 game_token 换 (aid, mid, stoken)

    实测口径（2026-11-14，对照 jiarui666/mihoyo_qr_login）：
    - 端点是 api-takumi 的 getTokenByGameToken（v1 游戏码只认它）
    - DS 用 K2 salt（OvOIsZRXrUbXoUlpQuhEx4tgAwNVUMmp），不是 passport salt
    - 必须带 x-rpc-client_type=2、x-rpc-game_biz=bbs_cn
    - x-rpc-device_id 必须与 fetch/query 二维码时用的 device 一致

    account_id 是「米游社账号 UID」，通常是数字；mid 是字母串不能 int()。
    """
    raw_id = str(account_id)
    body_id = int(raw_id) if raw_id.isdigit() else raw_id
    body = {"account_id": body_id, "game_token": game_token}
    dev_id = device_id or bot_device_id()
    dev_fp = device_fp or bot_device_fp()
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": BBS_UA,
        "x-rpc-aigis": "",
        "x-rpc-app_id": "bll8iq97cem8",
        "x-rpc-app_version": BBS_APP_VERSION,
        "x-rpc-client_type": "2",
        "x-rpc-game_biz": "bbs_cn",
        "x-rpc-device_id": dev_id,
        "x-rpc-device_fp": dev_fp,
        "x-rpc-device_model": "Chrome 108.0.0.0",
        "x-rpc-device_name": "Windows 11 64-bit",
        "x-rpc-sys_version": "11",
        "x-rpc-sdk_version": "1.3.1.2",
        "ds": generate_passport_ds(body),
    }
    data = None
    last_err = None
    attempts = []
    for url in (URL_S_TOKEN_BY_GAME_TOKEN, URL_S_TOKEN_BY_GAME_TOKEN_V1):
        try:
            # 参数走 query、body 为空；DS 仍按 body 的 json.dumps 计算
            resp = _post_query(url, body, headers)
        except GameQrError as e:
            attempts.append(f"{url} -> {e.retcode}/{e.message}")
            last_err = e
            continue
        attempts.append(f"{url} -> {resp.get('retcode')}/{resp.get('message') or ''}")
        if resp.get("retcode") == 0:
            data = resp
            break
        last_err = GameQrError(resp.get("retcode"), resp.get("message") or "登录凭证换取失败")
    if data is None:
        from ..utils.logger import Logger
        Logger("GameQr").warn("game_token 换 SToken 两次尝试均失败: " + " | ".join(attempts))
        raise last_err or GameQrError(-1, "登录凭证换取失败")
    payload = data.get("data") or {}
    info = payload.get("user_info") or {}
    aid = str(info.get("aid") or "")
    if not aid and raw_id.isdigit():
        aid = raw_id
    mid = str(info.get("mid") or "")
    stoken = ((payload.get("token") or {}).get("token") or "")
    if not stoken:
        raise GameQrError(-1, "登录凭证换取不完整")
    return aid, mid, stoken


def get_cookie_by_game_token(account_id: str, game_token: str) -> tuple[str, str]:
    """
    game_token 直接换 cookie_token（GET，不需要 SToken）。

    实测背景（2026-11-14）：新版客户端扫出来的 game_token 带 is_v2_token=True，
    getTokenByGameToken 会返回 -5300「请升级应用版本」，但
    getCookieAccountInfoByGameToken 仍可用。cookie_token 足够让
    record 系列接口（note/index/challenge）通过校验。

    返回 (account_id, cookie_token)。
    """
    raw_id = str(account_id)
    params = {
        "game_token": game_token,
        "account_id": int(raw_id) if raw_id.isdigit() else raw_id,
    }
    data = _get(URL_COOKIE_BY_GAME_TOKEN, params, {
        "Accept": "application/json",
        "User-Agent": BBS_UA,
        "x-rpc-app_version": BBS_APP_VERSION,
        "x-rpc-client_type": "5",
        "x-rpc-device_id": bot_device_id(),
        "x-rpc-device_fp": bot_device_fp(),
    })
    if data.get("retcode") != 0:
        raise GameQrError(data.get("retcode"), data.get("message") or "登录凭证换取失败")
    payload = data.get("data") or {}
    cookie_token = payload.get("cookie_token") or ""
    aid = str(payload.get("uid") or payload.get("account_id") or raw_id)
    if not cookie_token:
        raise GameQrError(-1, "登录凭证换取不完整")
    return aid, cookie_token


def _stoken_headers(mid: str, stoken: str, extra: dict | None = None) -> dict:
    """
    实测口径：Cookie 里带 mid+stoken，DS 用 X4 + client_type=5，q=stoken=xxx。
    """
    h = {
        "Cookie": f"mid={mid};stoken={stoken}",
        "x-rpc-app_version": BBS_APP_VERSION,
        "x-rpc-client_type": "5",
        "X-Requested-With": "com.mihoyo.hyperion",
        "Referer": "https://webstatic.mihoyo.com",
        "x-rpc-device_id": bot_device_id(),
        "x-rpc-device_fp": bot_device_fp(),
        "ds": generate_ds2(params={"stoken": stoken}),
        "User-Agent": BBS_UA,
    }
    if extra:
        h.update(extra)
    return h


def stoken_to_cookie(aid: str, mid: str, stoken: str) -> str:
    """
    用 SToken 换 ltoken / cookie_token，拼出 v1 版 Cookie。
    v1 凭证（ltoken + cookie_token + stoken）才是战绩类接口认的。

    aid 是米游社账号 UID（数字，用于 uid/ltuid/account_id）；
    mid 是 MiHoYo ID（字母串，单独作为 mid 字段）。
    """
    uid = aid or ""
    parts = []
    if mid:
        parts.append(f"mid={mid}")

    headers = _stoken_headers(mid, stoken)
    ltoken = ""
    ltoken_data = _get(URL_LTOKEN_BY_STOKEN, {"stoken": stoken}, headers)
    if ltoken_data.get("retcode") == 0:
        ltoken = (ltoken_data.get("data") or {}).get("ltoken") or ""
    if not ltoken:
        raise GameQrError(ltoken_data.get("retcode", -1),
                          ltoken_data.get("message") or "登录凭证换取失败")

    cookie_token = ""
    ct_data = _get(URL_COOKIE_BY_STOKEN, {"stoken": stoken}, headers)
    if ct_data.get("retcode") == 0:
        data = ct_data.get("data") or {}
        cookie_token = data.get("cookie_token") or (data.get("token") or {}).get("token") or ""
    else:
        # 方向 A 的隐性坑：换不到 cookie_token 不抛异常，但拼出来的 Cookie
        # 去打 note/index 会被 10041。这里打 warn，让运维能从日志定位。
        from ..utils.logger import Logger
        Logger("GameQr").warn(
            f"stoken 换 cookie_token 失败 retcode={ct_data.get('retcode')} "
            f"msg={ct_data.get('message') or ''}；该绑定的 Cookie 缺 cookie_token，note 类接口会被拒"
        )

    parts.append(f"ltoken={ltoken}")
    parts.append(f"ltuid={uid}")
    if cookie_token:
        parts.append(f"cookie_token={cookie_token}")
    parts.append(f"stoken={stoken}")
    if uid:
        parts.append(f"account_id={uid}")

    # 顺手换一份 stoken_v2，部分新接口只认 v2（这里要传字母串 mid，不是 aid）
    try:
        v2 = _post(URL_STOKEN_V2_BY_V1, {"stoken": stoken, "mid": mid or uid},
                   {"x-rpc-app_id": "bll8iq97cem8", "Referer": "https://app.mihoyo.com"})
        if v2.get("retcode") == 0:
            token = ((v2.get("data") or {}).get("token") or {}).get("token") or ""
            if token:
                parts.append(f"stoken_v2={token}")
    except GameQrError:
        pass

    return "; ".join(parts)


def qr_expire_at(qr_content: str) -> float:
    """从二维码链接的 expire 参数取「登录链接」的过期时间（unix 秒），失败返回 0。

    注意：这是链接的有效期（实测约 5 天），**不是**二维码 ticket 的 TTL。
    要判断二维码还能不能扫，用 qr_deadline()。
    """
    from urllib.parse import parse_qs, unquote, urlparse
    try:
        query = parse_qs(urlparse(unquote(qr_content)).query)
        return float(query["expire"][0])
    except (KeyError, IndexError, TypeError, ValueError):
        return 0.0


def qr_deadline(qr_content: str, ttl: float, now: float = None) -> float:
    """二维码真实可用截止时间（unix 秒）：ticket TTL 与登录链接 expire 取较小者。

    实测（2026-11-16）：游戏码 fetch 后约 120 秒 query 就返回 -106，
    而链接里的 expire 是登录链接的 5 天有效期。只看 expire 会把会话误判成长期有效，
    并让「有效期约 X 分钟」的文案失真。
    """
    now = time.time() if now is None else now
    cap = now + max(float(ttl), 1.0)
    expire = qr_expire_at(qr_content)
    return min(cap, expire) if expire > 0 else cap


def qr_image_url(qr_content: str) -> str:
    """把二维码内容渲染成公网图片（roost 只能发远程图片）"""
    from .config import QR_IMAGE_API
    return QR_IMAGE_API.format(data=quote(qr_content, safe=""))
