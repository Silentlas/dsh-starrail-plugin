"""
AI 点评业务编排
流程：额度检查 → 缓存 → 数据获取 → prompt → 调用 → 扣额度 → 写缓存
"""
import traceback
from typing import Optional

from ..bind.service import bind_service
from ..utils.logger import Logger
from . import client, config, prompt, quota

logger = Logger("AIComments")

# T3/T4 延迟导入
try:
    from core.character.mihomo import get_profile as _get_profile
    from core.character.panel import evaluate as _panel_evaluate
    from core.character.panel import Character as _PanelChar
    from core.character.relic_score import (
        Relic as _ScoreRelic,
        SubAffix as _SubAffix,
    )
    _T3_READY = True
except ImportError:
    _get_profile = None
    _panel_evaluate = None
    _PanelChar = None
    _ScoreRelic = None
    _SubAffix = None
    _T3_READY = False


# 遗器部位数字编号 → T4 relic_score 的字符串编号
_SLOT_TO_STR = {1: "HEAD", 2: "HANDS", 3: "CHEST", 4: "BOOT", 5: "SPHERE", 6: "ROPE"}

# 这类错误属于「AI 侧暂时不可用」：文案统一，且本次不扣额度
_BUSY_KINDS = {"timeout", "server_error", "empty_response", "unknown"}


def _friendly_error(e: client.AIError) -> str:
    """把 AIError 转成可读中文文案；忙/超时类统一提示不扣额度"""
    if e.kind in _BUSY_KINDS:
        return "AI 忙，稍后再试（本次不扣额度）"
    return e.message


def _deliver(qq_id: str, fingerprint: str, body: str) -> tuple[bool, str]:
    """
    交付前最后一步：扣额度 + 写缓存。
    只有走到这里才说明生成成功、准备交付；写缓存失败则回滚额度。
    """
    quota.consume_quota(qq_id)
    try:
        quota.set_cached(fingerprint, body)
    except Exception as e:
        quota.refund_quota(qq_id)
        logger.error(f"点评缓存写入失败，已回滚额度: {e}")
        return False, "AI 点评出错了，请稍后重试"
    return True, body


def _resolve_uid(qq_id: str) -> tuple[Optional[str], str]:
    """从绑定记录拿 UID，返回 (uid, 错误提示)"""
    bind = bind_service.get_user_bind(qq_id)
    if not bind or not bind.uid:
        return None, ("你还没有绑定账号，请先发送 #星铁绑定uid <UID>\n"
                      "绑定后可发 #星铁角色列表 查看公开练度")
    return bind.uid, ""


def _gacha_summary(qq_id: str) -> Optional[dict]:
    """读取本地已落库的抽卡记录，压成保底 / 垫抽 / 胜负计数摘要（GC-3）。

    无绑定抽卡 UID 或无记录时返回 None；prompt 层据此明确说明「未找到抽卡记录」，
    不得由模型编造保底状态。统计口径与 #星铁抽卡分析 同源（core.gacha.stats）。
    """
    from ..utils.store import get_store
    from ..gacha.stats import analyze

    store = get_store()
    gacha_uid = store.get_gacha_uid(qq_id)
    if not gacha_uid:
        return None
    records = store.load_gacha_records(gacha_uid)
    if not records:
        return None

    pools: list[dict] = []
    for ps in analyze(records):
        if ps.total <= 0:
            continue
        pools.append({
            "pool": ps.pool,
            "total": ps.total,
            "rank5": ps.rank5,
            "current_pity": ps.current_pity,
            "hard_pity": ps.hard_pity,
            "guaranteed": ps.guaranteed,
            "win_up": ps.win_up,
            "lose_up": ps.lose_up,
        })
    if not pools:
        return None
    return {"available": True, "pools": pools}


def _stat_value(character, field: str) -> float:
    """从 statistics 面板取数值，找不到返回 0"""
    for a in getattr(character, "statistics", []) or []:
        if getattr(a, "field", "") == field:
            return float(getattr(a, "value", 0) or 0)
    return 0.0


def _stat_display(character, field: str) -> str:
    """从 statistics 面板取展示串"""
    for a in getattr(character, "statistics", []) or []:
        if getattr(a, "field", "") == field:
            return getattr(a, "display", "") or ""
    return ""


def _panel_key(character) -> str:
    """从角色面板提取关键值用于缓存指纹（数据变了缓存就失效）"""
    parts = []
    for f in ["crit_rate", "crit_dmg", "spd", "atk"]:
        v = _stat_value(character, f)
        if v:
            parts.append(f"{f}={v:.1f}")
    return "|".join(parts)


def _to_panel_character(character):
    """
    T3 model.Character → T4 panel.Character
    面板数值从 statistics 取；遗器转换为 relic_score.Relic
    AI-01 修复：复用 character.commands 的 _map_to_score_relics，
    确保点评与面板评分同源（field→key 映射、百分比 ×100、元素校验都一致）
    """
    # 延迟导入避免循环依赖
    from core.character.commands import _map_to_score_relics

    relics = _map_to_score_relics(character)

    return _PanelChar(
        name=getattr(character, "name", ""),
        rarity=getattr(character, "rarity", 5),
        rank=getattr(character, "rank", 0),
        element=getattr(character, "element", ""),
        path=getattr(character, "path", ""),
        level=getattr(character, "level", 0),
        relics=relics,
        atk=_stat_value(character, "atk"),
        hp=_stat_value(character, "hp"),
        def_=_stat_value(character, "def"),
        speed=_stat_value(character, "spd"),
        crit_rate=_stat_value(character, "crit_rate") * 100,
        crit_dmg=_stat_value(character, "crit_dmg") * 100,
    )


def comment_character(qq_id: str, keyword: str,
                      is_group: bool = False) -> tuple[bool, str]:
    """单角色点评，返回 (是否成功, 文案)。

    P1-3：先判绑定（未绑定给绑 UID 引导），再判 AI 开关；
    点评头部只显示被点评角色名，不暴露账号昵称/UID。
    """
    # 1. 先判绑定：未绑定给绑 UID 引导，不先抛 AI 未开放
    uid, err = _resolve_uid(qq_id)
    if not uid:
        return False, err

    if not client.is_enabled():
        return False, "AI 点评暂未开放，先看 #星铁角色 <名字> 的练度卡"
    if not _T3_READY:
        return False, "练度数据模块尚未就绪，AI 点评暂不可用"

    # 2. 额度检查
    ok, reason = quota.check_quota(qq_id)
    if not ok:
        return False, reason

    # 3. 拉数据
    try:
        profile = _get_profile(uid)
    except Exception as e:
        logger.warn(f"拉取练度数据失败 uid={uid}: {e}")
        return False, "获取练度数据失败，请稍后重试"

    # 4. 找角色
    character = profile.find(keyword)
    if character is None:
        chars = getattr(profile, "characters", []) or []
        names = "、".join(getattr(c, "name", "?") for c in chars[:10])
        return False, f"未找到角色「{keyword}」\n公开展示的角色：{names or '无'}\n（需在米游社「角色展示」中放出该角色）"

    # 5. T4 面板总评
    verdict = None
    try:
        panel_char = _to_panel_character(character)
        verdict = _panel_evaluate(panel_char)
    except Exception as e:
        logger.warn(f"面板总评计算失败（降级为纯数据点评）: {e}")

    # 6. 缓存指纹
    c_name = getattr(character, "name", keyword)
    fingerprint = quota.make_fingerprint(uid, c_name, _panel_key(character))
    cached = quota.get_cached(fingerprint)
    if cached:
        logger.debug(f"点评缓存命中: {fingerprint[:12]}...")
        return True, cached

    # 7. 构建 prompt 并调用（超时/异常/空结果一律不扣额度）
    try:
        relic_scores = getattr(verdict, "relic_scores", None) if verdict else None
        messages = prompt.build_character_prompt(character, verdict, relic_scores)
        reply = client.chat(messages)
    except client.AIError as e:
        logger.warn(f"AI 点评调用失败 kind={e.kind}: {e.message}")
        return False, _friendly_error(e)
    except Exception as e:
        logger.error("AI 点评调用异常", e)
        logger.debug(traceback.format_exc(limit=3))
        return False, "AI 忙，稍后再试（本次不扣额度）"

    # 8. 组装输出
    header = f"{c_name} · 点评"
    body = f"{header}\n────────────\n{reply}\n{config.DISCLAIMER}"

    # 9. 生成成功、准备交付时才扣额度 + 写缓存
    return _deliver(qq_id, fingerprint, body)


def diagnose_account(qq_id: str, is_group: bool = False) -> tuple[bool, str]:
    """账号整体诊断，返回 (是否成功, 文案)。

    P1-3：先判绑定再判 AI 开关；P1-4：群聊头部不显游戏昵称/UID，降级为「当前账号」。
    """
    # 1. 先判绑定：未绑定给绑 UID 引导，不先抛 AI 未开放
    uid, err = _resolve_uid(qq_id)
    if not uid:
        return False, err

    if not client.is_enabled():
        return False, "AI 诊断暂未开放，先看 #星铁角色列表 查看公开练度"
    if not _T3_READY:
        return False, "练度数据模块尚未就绪，AI 诊断暂不可用"

    # 2. 额度检查
    ok, reason = quota.check_quota(qq_id)
    if not ok:
        return False, reason

    # 3. 拉数据
    try:
        profile = _get_profile(uid)
    except Exception as e:
        logger.warn(f"拉取练度数据失败 uid={uid}: {e}")
        return False, "获取练度数据失败，请稍后重试"

    chars = getattr(profile, "characters", []) or []
    if not chars:
        return False, "该账号没有公开展示任何角色，请先在米游社设置角色展示"

    # 4. 缓存指纹
    panel_key = "|".join(
        f"{getattr(c, 'name', '?')}L{getattr(c, 'level', 0)}"
        for c in chars
    )
    fingerprint = quota.make_fingerprint(uid, "diagnose", panel_key)
    cached = quota.get_cached(fingerprint)
    if cached:
        logger.debug(f"诊断缓存命中: {fingerprint[:12]}...")
        return True, cached

    # 5. 构建 prompt 并调用（超时/异常/空结果一律不扣额度）
    try:
        messages = prompt.build_diagnose_prompt(profile)
        reply = client.chat(messages)
    except client.AIError as e:
        logger.warn(f"AI 诊断调用失败 kind={e.kind}: {e.message}")
        return False, _friendly_error(e)
    except Exception as e:
        logger.error("AI 诊断调用异常", e)
        logger.debug(traceback.format_exc(limit=3))
        return False, "AI 忙，稍后再试（本次不扣额度）"

    # 6. 组装输出（P1-4：群聊不显游戏昵称/UID，降级为「当前账号」）
    owner = "当前账号" if is_group else getattr(profile, "nickname", "开拓者")
    header = f"{owner} · 账号诊断"
    body = f"{header}\n────────────\n{reply}\n{config.DISCLAIMER}"

    # 7. 生成成功、准备交付时才扣额度 + 写缓存
    return _deliver(qq_id, fingerprint, body)


def _run_account_ai(qq_id: str, role_tag: str, builder, header: str,
                    gacha_summary: Optional[dict] = None,
                    is_group: bool = False) -> tuple[bool, str]:
    """
    账号级 AI 功能通用编排（抽卡建议 / 配队诊断共用）。
    流程与 diagnose_account 对齐：绑定 → 开关 → 额度 → 拉数据 → 缓存 → 调用 → 交付扣额度。
    超时/异常/空结果一律不扣额度；输入口径与面板评分同源（同一 mihomo profile）。
    gacha_summary: GC-3 本地抽卡记录摘要（仅抽卡建议传入，配队诊断为 None）。
    is_group: P1-4 群聊时头部不显游戏昵称/UID，降级为「当前账号」。
    """
    # 1. 先判绑定：未绑定给绑 UID 引导，不先抛 AI 未开放
    uid, err = _resolve_uid(qq_id)
    if not uid:
        return False, err

    if not client.is_enabled():
        return False, "AI 功能暂未开放，先看 #星铁角色列表 查看公开练度"
    if not _T3_READY:
        return False, "练度数据模块尚未就绪，AI 功能暂不可用"

    # 2. 额度检查
    ok, reason = quota.check_quota(qq_id)
    if not ok:
        return False, reason

    # 3. 拉数据
    try:
        profile = _get_profile(uid)
    except Exception as e:
        logger.warn(f"拉取练度数据失败 uid={uid}: {e}")
        return False, "获取练度数据失败，请稍后重试"

    chars = getattr(profile, "characters", []) or []
    if not chars:
        return False, "该账号没有公开展示任何角色，请先在米游社设置角色展示"

    # 4. 缓存指纹（角色名 + 等级 + 抽卡摘要，数据变了指纹就变）
    panel_key = "|".join(
        f"{getattr(c, 'name', '?')}L{getattr(c, 'level', 0)}"
        for c in chars
    )
    if gacha_summary:
        import hashlib
        import json as _json
        digest = hashlib.md5(
            _json.dumps(gacha_summary, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()[:10]
        panel_key = f"{panel_key}|gacha={digest}"
    fingerprint = quota.make_fingerprint(uid, role_tag, panel_key)
    cached = quota.get_cached(fingerprint)
    if cached:
        logger.debug(f"{role_tag}缓存命中: {fingerprint[:12]}...")
        return True, cached

    # 5. 构建 prompt 并调用（超时/异常/空结果一律不扣额度）
    try:
        messages = builder(profile, gacha_summary=gacha_summary)
        reply = client.chat(messages)
    except client.AIError as e:
        logger.warn(f"AI {role_tag} 调用失败 kind={e.kind}: {e.message}")
        return False, _friendly_error(e)
    except Exception as e:
        logger.error(f"AI {role_tag} 调用异常", e)
        logger.debug(traceback.format_exc(limit=3))
        return False, "AI 忙，稍后再试（本次不扣额度）"

    # 6. 组装输出（P1-4：群聊不显游戏昵称/UID，降级为「当前账号」）
    owner = "当前账号" if is_group else getattr(profile, "nickname", "开拓者")
    body = f"{owner} · {header}\n────────────\n{reply}\n{config.DISCLAIMER}"

    # 7. 生成成功、准备交付时才扣额度 + 写缓存
    return _deliver(qq_id, fingerprint, body)


def gacha_advice(qq_id: str, is_group: bool = False) -> tuple[bool, str]:
    """抽卡建议：结合账号练度、角色池与本地保底进度给抽取方向（不接当期卡池名单，不点名 UP）。"""
    summary = _gacha_summary(qq_id)
    ok, text = _run_account_ai(
        qq_id, "gacha_advice", prompt.build_gacha_advice_prompt, "抽卡建议",
        gacha_summary=summary, is_group=is_group,
    )
    if ok:
        if summary is None:
            text += "\n（本次未结合本地抽卡保底进度，可先 #星铁抽卡 <链接> 同步记录）"
        text += "\n资源盘子可查 #星铁星琼预估，保底进度可查 #星铁抽卡分析"
    return ok, text


def team_diagnose(qq_id: str, is_group: bool = False) -> tuple[bool, str]:
    """深渊配队诊断：结合角色池给配队建议与缺口。"""
    return _run_account_ai(
        qq_id, "team_diagnose", prompt.build_team_diagnose_prompt, "配队诊断",
        is_group=is_group,
    )
