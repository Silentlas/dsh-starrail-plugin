"""
模拟宇宙查询命令：``#星铁宇宙 [上期]``

- 凭证闸门：v2 / 无 Cookie 在打记录接口前由 ``record_gate`` 拦截
- 出图：复用深渊卡风格的独立模板；渲染失败降级纯文本，不炸链路
- 记录类接口只认 v1 游戏登录凭证；10041 单独给可读提示
"""
from ..bind.cred import record_gate
from ..bind.service import bind_service
from ..registry import Media, Request, Result, register
from ..api.client import MhyApiError
from ..api.config import DEFAULT_REGION
from ..utils.logger import Logger
from .record import format_rogue, get_rogue, parse_rogue
from .render import build_rogue_context, rogue_card

logger = Logger("SimCmd")

_PREV_TOKENS = ("上期", "previous", "prev", "上周")


def _resolve_schedule(req: Request) -> int:
    sub = (req.args[0] or "").strip() if req.args else ""
    command = req.command or ""
    if sub in _PREV_TOKENS or command.endswith("上期"):
        return 2
    return 1


def _friendly_api_error(e: MhyApiError, prefix: str) -> str:
    if e.retcode == MhyApiError.RETCODE_NON_JSON:
        return ("这次没查到数据。\n原因：接口返回内容异常，服务暂时不可用。\n"
                "下一步：稍后重发一次。")
    if e.retcode == MhyApiError.RETCODE_NETWORK:
        return ("这次没查到数据。\n原因：网络请求失败。\n"
                "下一步：稍后重发一次；仍不行稍后再试。")
    return f"{prefix}：{e.message}"


def _handle_rogue(req: Request) -> Result:
    schedule_type = _resolve_schedule(req)

    client, bind, error = bind_service.get_client(req.user_id)
    if error:
        return Result(False, error)

    gate = record_gate(bind.cookie)
    if gate:
        return Result(False, gate)

    try:
        raw = get_rogue(client, bind.uid, bind.region or DEFAULT_REGION, schedule_type)
    except MhyApiError as e:
        logger.warn(f"查询模拟宇宙失败 user={req.user_id}: {e.message}")
        if e.retcode in (10041, 10102):
            return Result(False,
                "这次没查到模拟宇宙记录。\n"
                "原因：当前账号没有开放这次查询（战绩未公开，或登录凭证与当前设备不一致）。\n"
                "下一步：到米游社 App-我的-战绩 开启「公开战绩」后重发；"
                "仍不行就私聊 #星铁绑定ck 重新绑定。"
            )
        return Result(False, _friendly_api_error(e, "查询模拟宇宙失败"))
    except Exception as e:
        logger.error("查询模拟宇宙时未预期异常", e)
        return Result(False, "查询模拟宇宙时出错了，请稍后重试")

    data = parse_rogue(raw, schedule_type)
    text = format_rogue(data, bind.nickname or "", schedule_type)
    if not data.has_data:
        return Result(False, text)

    try:
        ctx = build_rogue_context(data, bind.nickname or "", bind.uid, schedule_type)
        png = rogue_card(ctx)
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"模拟宇宙卡渲染失败，降级纯文本: {e}")
    return Result(True, text)


register(
    ("星铁宇宙", "星铁模拟宇宙", "星铁宇宙上期", "星铁差分宇宙"),
    _handle_rogue,
    help_line="#星铁宇宙 [上期] - 模拟宇宙通关记录/祝福/奇物（需完整体验凭证）",
    group="练度",
)
