"""
AI 点评相关命令注册
"""
from ..registry import Request, Result, register
from ..utils.logger import Logger
from . import comments

logger = Logger("AICommands")


def handle_comment(req: Request) -> Result:
    """#星铁点评 <角色>"""
    keyword = " ".join(req.args).strip() if req.args else ""
    if not keyword:
        return Result(True, "用法：#星铁点评 <角色名>\n例如：#星铁点评 遐蝶")

    try:
        ok, text = comments.comment_character(req.user_id, keyword,
                                               is_group=req.is_group)
    except Exception as e:
        logger.error(f"点评命令异常: {e}")
        return Result(False, "点评处理出错了，请稍后重试")

    return Result(ok, text)


def handle_diagnose(req: Request) -> Result:
    """#星铁诊断"""
    try:
        ok, text = comments.diagnose_account(req.user_id, is_group=req.is_group)
    except Exception as e:
        logger.error(f"诊断命令异常: {e}")
        return Result(False, "诊断处理出错了，请稍后重试")

    return Result(ok, text)


def handle_gacha_advice(req: Request) -> Result:
    """#星铁抽卡建议"""
    try:
        ok, text = comments.gacha_advice(req.user_id, is_group=req.is_group)
    except Exception as e:
        logger.error(f"抽卡建议命令异常: {e}")
        return Result(False, "建议生成出错了，请稍后重试")

    return Result(ok, text)


def handle_team_diagnose(req: Request) -> Result:
    """#星铁配队诊断"""
    try:
        ok, text = comments.team_diagnose(req.user_id, is_group=req.is_group)
    except Exception as e:
        logger.error(f"配队诊断命令异常: {e}")
        return Result(False, "配队诊断出错了，请稍后重试")

    return Result(ok, text)


register(
    ("星铁点评", "星铁角色点评"),
    handle_comment,
    help_line="#星铁点评 <角色名> - AI 点评单个角色的遗器与面板",
    group="练度",
)
register(
    ("星铁诊断", "星铁号练度"),
    handle_diagnose,
    help_line="#星铁诊断 - AI 诊断账号整体练度与培养优先级（看练度缺口）",
    group="练度",
)
register(
    ("星铁抽卡建议",),
    handle_gacha_advice,
    help_line="#星铁抽卡建议 - 结合账号角色池给出抽取方向建议",
    group="抽卡",
)
register(
    ("星铁配队诊断", "星铁组队", "星铁配队"),
    handle_team_diagnose,
    help_line="#星铁配队诊断 - 结合角色池给出深渊配队建议与组队缺口",
    group="练度",
)
