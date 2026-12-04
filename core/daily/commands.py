"""
日常命令：体力阈值核对（拉取式）+ 米游社每日签到

命令面：
- ``#星铁体力推送 <阈值|关闭|状态>``：配置开拓力阈值核对，默认关闭；
  开启后只在主动查询时顺带核对一次当前开拓力，不做后台轮询、不主动推送。
- ``#星铁签到``：手动触发一次米游社每日签到，使用当前账号自己的登录态，失败不重试。
"""
from ..api.client import MhyApiError
from ..bind.cred import record_gate
from ..bind.service import bind_service
from ..copy import FULL_FEATURE_EXPLAINER
from ..registry import Request, Result, register
from ..utils.logger import Logger
from . import service
from .service import (
    ReminderSetting,
    disable_reminder,
    evaluate_threshold,
    get_reminder_setting,
    set_threshold,
    sign_in,
    validate_threshold,
)

logger = Logger("DailyCmd")

# 机制说明：插件无法在 handled 之后补发消息（AGENTS.md 坑#8），
# 所以阈值核对只能是「用户查询时顺带核对」（拉取式），不存在后台主动推送。
_MECHANISM_NOTE = (
    "机制说明：本插件不在后台定时轮询，也不会主动推送消息；开启后，"
    "只有你主动发送 #星铁体力推送 查询时，才会顺带核对一次当前开拓力是否达到阈值"
    "（拉取式核对）。\n"
    "首次核对需要完整体验登录态；权限不足时会被提前拦截，不会查询记录数据。"
)


def _enrich_blocked(text: str) -> str:
    """拦截文案补完整体验边界说明；已讲透的口径不重复追加。"""
    if not text:
        return FULL_FEATURE_EXPLAINER
    if "完整体验" in text:
        return text
    return f"{text}\n{FULL_FEATURE_EXPLAINER}"


def _status_text(setting: ReminderSetting) -> str:
    if setting.enabled and setting.threshold is not None:
        return f"体力阈值核对（拉取式）：已开启（阈值 {setting.threshold} 开拓力）"
    return "体力阈值核对（拉取式）：已关闭（默认不核对）"


def _friendly_sign_error(e: MhyApiError, prefix: str) -> str:
    """签到接口异常转用户可读文案；技术码只进日志，不进用户文案。"""
    if e.retcode == MhyApiError.RETCODE_NON_JSON:
        return (
            "这次签到没成功。\n"
            "原因：服务返回内容异常，暂时不可用。\n"
            "下一步：稍后重发一次 #星铁签到。"
        )
    if e.retcode == MhyApiError.RETCODE_NETWORK:
        return (
            "这次签到没成功。\n"
            "原因：网络连接失败。\n"
            "下一步：稍后重发一次 #星铁签到。"
        )
    return f"{prefix}：{e.message}"


def _handle_stamina_reminder(req: Request) -> Result:
    """#星铁体力推送 [阈值|关闭|状态]"""
    sub = req.args[0].strip() if req.args else ""
    setting = get_reminder_setting(req.user_id)

    if sub == "关闭":
        disable_reminder(req.user_id)
        return Result(
            True,
            "已关闭体力阈值核对。\n"
            "需要时再发 #星铁体力推送 <阈值> 开启，例如 #星铁体力推送 180",
        )

    if sub == "状态":
        return Result(True, _status_text(setting))

    if sub:
        threshold, err = validate_threshold(sub)
        if err:
            return Result(False, err)
        set_threshold(req.user_id, threshold)
        return Result(
            True,
            f"已开启体力阈值核对：达到 {threshold} 开拓力时，"
            f"在你下次查询时顺带核对并提示。\n{_MECHANISM_NOTE}",
        )

    # 无参数：查看状态；已开启则顺带拉取便笺核对一次（拉取式，单次请求）
    if not setting.enabled:
        return Result(True, f"{_status_text(setting)}\n\n{_MECHANISM_NOTE}")

    client, bind, error = bind_service.get_client(req.user_id)
    if error:
        return Result(False, _enrich_blocked(error))

    # 凭证闸门：基础体验 / 未绑定提前拦截，不打记录类接口
    gate = record_gate(bind.cookie)
    if gate:
        return Result(False, _enrich_blocked(gate))

    try:
        note = service.fetch_note(client, bind.uid, bind.region)
    except MhyApiError as e:
        logger.warn(f"阈值核对查询体力失败 user={req.user_id}: {e.message}")
        return Result(False, _friendly_sign_error(e, "查询体力失败"))

    check = evaluate_threshold(note.current_stamina, note.max_stamina, setting.threshold)
    lines = [f"开拓者：{bind.nickname or ''}", check.message]
    if check.reached:
        lines.append("下一步：消耗开拓力后再查；发 #星铁体力推送 关闭 可关闭核对。")
    return Result(True, "\n".join(lines))


def _handle_checkin(req: Request) -> Result:
    """#星铁签到：手动触发一次米游社每日签到。"""
    client, bind, error = bind_service.get_client(req.user_id)
    if error:
        return Result(False, _enrich_blocked(error))

    # 凭证闸门：基础体验 / 未绑定提前拦截，不打记录类接口
    gate = record_gate(bind.cookie)
    if gate:
        return Result(False, _enrich_blocked(gate))

    try:
        sign_in(client, bind.uid, bind.region)
    except MhyApiError as e:
        logger.warn(f"签到失败 user={req.user_id}: {e.message}")
        return Result(False, _friendly_sign_error(e, "签到失败"))

    return Result(
        True,
        "签到成功，今日签到奖励会通过游戏内邮件发放，可在游戏内查收。\n"
        "提示：本命令只在你手动发送时触发一次，不会自动重复签到。",
    )


register(
    ("星铁体力推送", "星铁体力提醒", "星铁阈值提醒"),
    _handle_stamina_reminder,
    help_line="#星铁体力推送 <阈值|关闭|状态> - 开拓力达到阈值时提醒（需完整体验凭证，无参=查看状态并核对一次，默认关闭）",
    group="其它",
)
register(
    ("星铁签到", "星铁每日签到", "星铁米游社签到"),
    _handle_checkin,
    help_line="#星铁签到 - 手动触发一次米游社每日签到（需完整体验凭证，失败不重试）",
    group="其它",
)
