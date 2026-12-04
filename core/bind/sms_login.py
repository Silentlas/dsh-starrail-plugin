"""
短信验证登录（R1-0）—— 当前状态：降级 stub，暂未实现

背景（坑#19，2026-11-07 实测）：
- 旧版实现用 host passport.mihoyo.com，该域名 NXDOMAIN，路径全 404
- 正确流程在 webapi.account.mihoyo.com，必须先过极验滑块（geetest_v4_data）
- 机器人无法自动通过滑块，需要打码平台或人工介入，成本高

本文件保留函数签名以便未来重写，但 send_sms / login_by_sms 直接返回
"暂未开放"错误，避免用户真发请求撞 404。
"""
import uuid

from ..utils.logger import Logger

logger = Logger("SmsLogin")


class SmsLoginError(Exception):
    def __init__(self, retcode: int, message: str):
        self.retcode = retcode
        self.message = message
        super().__init__(f"[{retcode}] {message}")


def new_device_id() -> str:
    return str(uuid.uuid4())


def _mask_mobile(mobile: str) -> str:
    if len(mobile) != 11 or not mobile.isdigit():
        return "***"
    return f"{mobile[:3]}****{mobile[-4:]}"


SMS_DISABLED_MSG = (
    "短信登录暂未开放（米哈游要求极验滑块，机器人无法自动通过）。\n"
    "请改用以下任一方式：\n"
    "  1) #星铁扫码登录 - 米游社 App 扫码（推荐）\n"
    "  2) #星铁绑定ck - 私聊粘贴浏览器 Cookie"
)


def send_sms(mobile: str, device_id: str) -> tuple[bool, str]:
    """降级 stub：不真发请求，直接提示用户改用其他绑定方式"""
    logger.info(f"短信登录被调用但已降级 mobile={_mask_mobile(mobile)}")
    return False, SMS_DISABLED_MSG


def login_by_sms(mobile: str, code: str, device_id: str) -> tuple[dict, str]:
    """降级 stub：不真发请求"""
    raise SmsLoginError(-1, SMS_DISABLED_MSG)


def build_cookie_string(cookies: dict) -> str:
    order = ("stoken", "stoken_v2", "ltoken", "ltoken_v2", "ltuid", "ltuid_v2",
             "cookie_token", "cookie_token_v2", "account_id", "mid")
    return "; ".join(f"{k}={cookies[k]}" for k in order if cookies.get(k))
