"""
日常查询命令：体力 / 开拓力 / 月历 / 绑定状态 / 深渊 / 账号卡片
迁移自原 core/router.py 的 if/elif 分支，行为保持不变
"""
import time
from dataclasses import asdict

from ..bind.cred import LEVEL_NONE, LEVEL_V1, LEVEL_V2, detect_cred_level, record_gate
from ..bind.service import bind_service
from ..character.config import CACHE_TTL
from ..registry import Media, Request, Result, register
from ..render.cards import account_card, stamina_card
from ..render.cards_extra import abyss_card
from ..utils.logger import Logger
from ..utils.store import get_store
from .abyss import format_challenge, get_challenge
from .client import MhyApiError, MhyClient
from .config import DEFAULT_REGION
from .record import (
    format_game_card,
    format_month_info,
    format_note,
    get_game_card,
    get_month_info,
    get_note,
    parse_note,
)

logger = Logger("ApiCmd")

# 身份类命令群聊守卫：会回显昵称 / UID / 等级，群聊一律引导私聊，不在群内展示身份字段
_IDENTITY_PRIVATE_HINT = "这个操作会展示昵称与 UID，请在私聊我操作，避免身份信息进群。"

# 战绩接口失败时的统一补救方式（基础体验 / 纯 UID / 战绩被拒降级卡片复用）
_CARD_REMEDY = (
    "补救方式：想查看体力/月历/深渊等完整体验数据，"
    "可私聊发送 #星铁扫码登录 完成游戏登录绑定；"
    "或 #星铁绑定ck 重新粘贴浏览器 Cookie 后再试。"
)


def _require_bind(user_id: str):
    """取已绑定的客户端，未绑定返回错误文案"""
    client, bind, error = bind_service.get_client(user_id)
    if error:
        return None, None, error
    return client, bind, ""


def _friendly_api_error(e: MhyApiError, prefix: str) -> str:
    """MhyApiError 统一转用户可读文案；-2 非 JSON / -1 网络错误单独兜底"""
    if e.retcode == MhyApiError.RETCODE_NON_JSON:
        return ("这次没查到数据。\n原因：接口返回内容异常，服务暂时不可用。\n"
                "下一步：稍后重发一次。")
    if e.retcode == MhyApiError.RETCODE_NETWORK:
        return ("这次没查到数据。\n原因：网络请求失败。\n"
                "下一步：稍后重发一次；仍不行稍后再试。")
    return f"{prefix}：{e.message}"


def _handle_stamina(req: Request) -> Result:
    client, bind, error = _require_bind(req.user_id)
    if error:
        return Result(False, error)

    # 凭证闸门：v2/无 Cookie 提前拦截，不打记录类接口
    gate = record_gate(bind.cookie, bind.uid)
    if gate:
        return Result(False, gate)

    try:
        raw = get_note(client, bind.uid, bind.region)
    except MhyApiError as e:
        logger.warn(f"查询体力失败 user={req.user_id}: {e.message}")
        # 战绩未公开 / 设备不匹配：给用户兜底指引而不是原始错误码
        if e.retcode in (10041, 10102):
            return Result(False,
                "这次没查到你的开拓力。\n"
                "原因：当前账号没有开放这次查询（战绩未公开，或登录凭证与当前设备不一致）。\n"
                "下一步：到米游社 App-我的-战绩 开启「公开战绩」后重发；"
                "仍不行就私聊 #星铁绑定ck 重新绑定。\n"
                "也可以先发 #星铁角色 查看公开练度。"
            )
        return Result(False, _friendly_api_error(e, "查询失败"))

    note = parse_note(raw)
    text = format_note(note, bind.nickname or "")
    # RC-2/RC-3：便笺走游戏记录接口，来源标签与公开练度源区分；补本次查询时间
    note_dict = asdict(note)
    note_dict.update({
        "data_source": "米游社游戏记录",
        "updated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        "updated_label": "本次查询",
    })
    try:
        png = stamina_card(note_dict, nickname=bind.nickname or "")
        return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"体力卡渲染失败，降级纯文本: {e}")
        return Result(True, text)


def _handle_month_info(req: Request) -> Result:
    client, bind, error = _require_bind(req.user_id)
    if error:
        return Result(False, error)

    month = req.args[0] if req.args else ""
    if month and (len(month) != 6 or not month.isdigit()):
        return Result(False, "月份格式应为 6 位数字 YYYYMM，例如 202611；留空表示当月")

    # 凭证闸门：v2/无 Cookie 提前拦截，不打记录类接口
    gate = record_gate(bind.cookie, bind.uid)
    if gate:
        return Result(False, gate)

    try:
        raw = get_month_info(client, bind.uid, bind.region, month=month)
    except MhyApiError as e:
        logger.warn(f"查询月历失败 user={req.user_id}: {e.message}")
        if e.retcode == 10001:
            return Result(False,
                "这次没查到月历。\n"
                "原因：当前凭证只有基础体验（公开练度），月历需要完整体验凭证。\n"
                "下一步：私聊 #星铁扫码登录 完成游戏登录绑定后再试。"
            )
        return Result(False, _friendly_api_error(e, "查询月历失败"))

    return Result(True, format_month_info(raw, bind.nickname or ""))


def _handle_bind_status(req: Request) -> Result:
    # 身份类命令群聊守卫：状态文案含昵称 / UID，群聊引导私聊，不展示身份字段
    if req.is_group:
        return Result(False, _IDENTITY_PRIVATE_HINT)
    try:
        _status, text = bind_service.check_bind_health(req.user_id)
    except Exception as e:
        logger.error("巡检绑定状态失败", e)
        return Result(False, "检查失败，请稍后重试")
    return Result(True, text)


# ---- R2-10 游戏记录卡片概览 ----

def _card_meta(uid: str) -> dict:
    """卡片数据区口径：缓存未过期用缓存时间标「缓存」，否则本次查询标「本次查询」"""
    store = get_store()
    payload, fetched_at = store.get_character_cache(uid)
    now = int(time.time())
    if payload and fetched_at and (now - fetched_at) < CACHE_TTL:
        updated_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched_at))
        label = "缓存"
    else:
        updated_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
        label = "本次查询"
    return {"updated_at": updated_at, "updated_label": label, "data_source": "公开练度源"}


def _profile_card_dict(profile, meta: dict) -> dict:
    """mihomo 公开 Profile → account_card dict；缺字段兜底「—」"""
    characters = getattr(profile, "characters", []) or []
    owned = getattr(profile, "avatar_count", 0) or len(characters)
    return {
        "nickname": getattr(profile, "nickname", "") or "开拓者",
        "uid": getattr(profile, "uid", ""),
        "level": getattr(profile, "level", 0) or "—",
        "world_level": getattr(profile, "world_level", 0) or "—",
        "character_count": owned,
        "light_cone_count": getattr(profile, "light_cone_count", 0) or "—",
        "relic_count": getattr(profile, "relic_count", 0) or "—",
        "achievement_count": getattr(profile, "achievement_count", 0) or "—",
        "display_characters": [c.name for c in characters[:8]],
        **meta,
    }


def _game_card_dict(bind, card) -> dict:
    """战绩 index 的 GameCard → account_card dict（战绩接口不含等级/光锥/遗器数）"""
    return {
        "nickname": bind.nickname or "开拓者",
        "uid": bind.uid,
        "level": "—",
        "world_level": "—",
        "character_count": card.avatar_num,
        "light_cone_count": "—",
        "relic_count": "—",
        "achievement_count": card.achievement_num,
        "display_characters": card.characters[:8],
        "data_source": "米游社展示",
        "updated_at": time.strftime("%Y-%m-%d %H:%M"),
        "updated_label": "本次查询",
    }


def _render_card(card_dict: dict, text: str) -> Result:
    """出图成功带 media；渲染失败降级纯文本，不炸链路"""
    try:
        png = account_card(card_dict)
        return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"账号卡渲染失败，降级纯文本: {e}")
        return Result(True, text)


def _public_profile_error(e: Exception) -> str:
    """公开数据源异常 → 三段式文案；源消息已含下一步时不重复追加"""
    msg = getattr(e, "message", "") or str(e)
    if "下一步" not in msg and "请" not in msg:
        msg += "\n下一步：稍后重发 #星铁卡片"
    return msg


def _card_public_fallback(bind, reason: str) -> Result:
    """
    降级 mihomo 公开面板（只要 UID），并出账号概览卡。
    reason: LEVEL_V2 / LEVEL_NONE / "record_denied"，决定降级原因文案。
    v2 与纯 UID 绑定不打战绩接口；10041/10102 战绩被拒后也走这里。
    """
    if reason == LEVEL_V2:
        reason_line = "当前只有基础体验（公开练度），部分完整体验字段暂不可用，以下为公开面板数据。"
    elif reason == LEVEL_NONE:
        reason_line = "你只绑定了 UID（暂无完整体验凭证），部分完整体验字段暂不可用，以下为公开面板数据。"
    else:
        reason_line = "战绩接口未开放（战绩未公开或凭证与设备不匹配），以下为公开面板数据。"

    try:
        from ..character.mihomo import MihomoError, get_profile
        profile = get_profile(bind.uid)
    except MihomoError as e:
        return Result(False, _public_profile_error(e))
    except Exception as e:
        logger.error("降级查询游戏卡片失败", e)
        return Result(False,
            "这次没查到账号概览。\n原因：练度数据源暂时连不上。\n"
            "下一步：稍后重发 #星铁卡片。")

    meta = _card_meta(bind.uid)
    card_dict = _profile_card_dict(profile, meta)
    names = [c.name for c in profile.characters[:8]]
    lines = [
        f"开拓者：{profile.nickname}（UID {profile.uid}）",
        f"展示角色：{len(profile.characters)} 个",
    ]
    if names:
        lines.append("展示：" + "、".join(names))
    lines += ["", reason_line, _CARD_REMEDY,
              "下一步：发 #星铁角色 <名字> 查看练度卡"]
    return _render_card(card_dict, "\n".join(lines))


def _handle_card(req: Request) -> Result:
    """
    #星铁卡片 / #星铁主页
    - v1 游戏登录凭证：走米游社战绩 index，给活跃天数/成就/忘却之庭/展示角色并出图
    - v2 网页凭证 / 纯 UID 绑定：不打战绩接口，降级 mihomo 公开面板并出图
    - 战绩接口 10041/10102 被拒：降级公开面板，原因不再静默
    """
    bind = get_store().get_user_bind(req.user_id)
    if not bind or not bind.uid:
        return Result(False,
            "这次还查不到你的账号概览。\n"
            "原因：你还没有绑定 UID。\n"
            "下一步：发送 #星铁绑定uid <你的UID>；完整体验数据可再私聊 #星铁扫码登录。")

    level = detect_cred_level(bind.cookie)
    if level != LEVEL_V1:
        return _card_public_fallback(bind, reason=level)

    try:
        client = MhyClient(bind.cookie, device_id=bind.device_id)
        card = get_game_card(client, bind.uid, bind.region or DEFAULT_REGION)
        text = format_game_card(
            card, nickname=bind.nickname or "", uid=bind.uid)
        text += "\n下一步：发 #星铁角色 <名字> 查看练度卡"
        return _render_card(_game_card_dict(bind, card), text)
    except MhyApiError as e:
        logger.warn(f"查询游戏卡片失败 user={req.user_id}: {e.message}")
        # 战绩未公开 / 设备不匹配：降级到公开面板，而不是直接报错
        if e.retcode in (10041, 10102):
            logger.info("战绩接口不可用，降级 mihomo 公开面板")
            return _card_public_fallback(bind, reason="record_denied")
        return Result(False, _friendly_api_error(e, "查询失败"))
    except Exception as e:
        logger.error("查询游戏卡片时未预期异常", e)
        return Result(False,
            "这次没查到账号概览。\n原因：服务暂时异常。\n下一步：稍后重发 #星铁卡片。")


# ---- R2-7 深渊与挑战 ----

_ABYSS_HELP = """深渊查询用法：
#星铁深渊       查询当期忘却之庭·混沌回忆
#星铁深渊虚构   查询当期虚构叙事
#星铁深渊上期   查询上期忘却之庭记录
#星铁深渊帮助   显示本帮助

说明：
- 混沌回忆 / 虚构叙事 / 末日幻影三类常驻玩法周期性交替更新（官方版本公告口径）；
  当前命令仅接入混沌回忆与虚构叙事，末日幻影暂未接入
- 深渊需要完整体验凭证（游戏登录绑定），只绑 UID 或网页登录态查不到
- 若提示战绩未公开，请去米游社-战绩页开启「公开战绩」
- 注：挑战模式与 schedule_type 的参数语义尚未取得正向样本复核，以实际返回为准"""


def _resolve_abyss(req: Request) -> tuple[str, int, str]:
    """
    解析深渊子命令。
    返回 (mode, schedule_type, help_text)；help_text 非空表示直接回帮助。
    mode: "hall" 忘却之庭 / "story" 虚构叙事
    """
    command = (req.command or "").strip()
    sub = req.args[0] if req.args else ""

    if command == "星铁深渊帮助" or sub in ("帮助", "help"):
        return "", 1, _ABYSS_HELP
    if command == "星铁深渊虚构" or sub in ("虚构", "虚构叙事", "story", "pf"):
        return "story", 1, ""
    if command == "星铁深渊上期" or sub in ("上期", "previous", "prev"):
        return "hall", 2, ""
    return "hall", 1, ""


def _handle_abyss(req: Request) -> Result:
    """深渊/挑战统一入口：当期忘却之庭 / 虚构叙事 / 上期"""
    mode, schedule_type, help_text = _resolve_abyss(req)
    if help_text:
        return Result(True, help_text)

    client, bind, error = _require_bind(req.user_id)
    if error:
        return Result(False, error)

    # 凭证闸门：v2/无 Cookie 提前拦截，不打记录类接口
    gate = record_gate(bind.cookie, bind.uid)
    if gate:
        return Result(False, gate)

    try:
        raw = get_challenge(
            client, bind.uid, bind.region,
            schedule_type=schedule_type, mode=mode,
        )
    except MhyApiError as e:
        logger.warn(f"查询深渊失败 user={req.user_id}: {e.message}")
        if e.retcode in (10041, 10102):
            return Result(False,
                "这次没查到深渊记录。\n"
                "原因：当前账号没有开放这次查询（战绩未公开，或登录凭证与当前设备不一致）。\n"
                "下一步：到米游社 App-我的-战绩 开启「公开战绩」后重发；"
                "仍不行就私聊 #星铁绑定ck 重新绑定。"
            )
        return Result(False, _friendly_api_error(e, "查询深渊失败"))
    except Exception as e:
        logger.error("查询深渊时未预期异常", e)
        return Result(False, "查询深渊时出错了，请稍后重试")

    text = format_challenge(
        raw, bind.nickname or "", schedule_type=schedule_type, mode=mode,
    )
    if not text.strip():
        return Result(False, "本期暂无深渊记录，可能尚未开放或未挑战")
    try:
        png = abyss_card(raw, nickname=bind.nickname or "",
                         schedule_type=schedule_type, mode=mode)
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"深渊卡渲染失败，降级纯文本: {e}")
    return Result(True, text)


# 独立注册名：各自进帮助菜单；同一实现复用 _handle_abyss，避免逻辑分叉
def _handle_abyss_story(req: Request) -> Result:
    return _handle_abyss(req)


def _handle_abyss_prev(req: Request) -> Result:
    return _handle_abyss(req)


register(
    ("星铁深渊", "星铁忘却之庭", "星铁混沌"),
    _handle_abyss,
    help_line="#星铁深渊 [上期|虚构] - 忘却之庭/虚构叙事通关情况（需完整体验凭证）",
    group="其它",
)
register(
    ("星铁深渊虚构", "星铁虚构叙事"),
    _handle_abyss_story,
    help_line="#星铁深渊虚构 - 当期虚构叙事通关情况（需完整体验凭证）",
    group="其它",
)
register(
    ("星铁深渊上期",),
    _handle_abyss_prev,
    help_line="#星铁深渊上期 - 上期忘却之庭记录（需完整体验凭证）",
    group="其它",
)
register(
    ("星铁深渊帮助",),
    lambda req: Result(True, _ABYSS_HELP),
    help_line="#星铁深渊帮助 - 深渊查询用法",
    group="其它",
)
register(
    ("星铁体力", "星铁开拓力"),
    _handle_stamina,
    help_line="#星铁体力 - 开拓力 / 委托 / 实训（需完整体验凭证）",
    group="其它",
)
register(
    ("星铁月历", "星铁开拓月历"),
    _handle_month_info,
    help_line="#星铁月历 [YYYYMM] - 当月星琼收支（需完整体验凭证）",
    group="其它",
)
register(
    ("星铁绑定状态", "星铁状态", "星铁绑定健康"),
    _handle_bind_status,
    help_line="#星铁绑定状态 - 查看当前凭证能用到哪一步",
    group="账号",
)
register(
    ("星铁卡片", "星铁主页", "星铁账号概览", "星铁概览"),
    _handle_card,
    help_line="#星铁卡片 - 账号概览卡：等级/成就/展示角色/更新时间",
    group="练度",
)
