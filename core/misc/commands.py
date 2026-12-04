"""杂项命令：兑换码（F2-5 handler；命令名注册由命令面包统一收口）"""
from ..registry import Request, Result, register
from ..utils.logger import Logger
from .codes import collect_codes, format_codes

logger = Logger("MiscCmd")


def _handle_codes(req: Request) -> Result:
    try:
        result = collect_codes()
    except Exception as e:
        logger.error("查询兑换码失败", e)
        return Result(False, "查询兑换码失败，请稍后重试")
    text = format_codes(
        result["codes"],
        source=result["source"],
        status=result["status"],
        version=result["version"],
    )
    return Result(True, text)


register(
    ("星铁兑换码", "星铁礼包码", "星铁cdk"),
    _handle_codes,
    help_line="#星铁兑换码 - 当前版本可领取的兑换码",
    group="其它",
)
