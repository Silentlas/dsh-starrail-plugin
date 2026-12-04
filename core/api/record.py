"""
星铁游戏记录接口
- 账号绑定关系（获取 UID / 区服）
- 实时便笺（开拓力、派遣、每日实训）
字段严格对齐 UIGF-org mihoyo-api-collection 文档
"""
from dataclasses import dataclass, field
from typing import Optional

from .client import MhyClient
from .config import (
    DEFAULT_REGION,
    GAME_BIZ,
    URL_GET_ROLES_BY_COOKIE,
    URL_INDEX,
    URL_MONTH_INFO,
    URL_NOTE,
    URL_NOTE_WIDGET,
)


@dataclass
class GameRole:
    """绑定的游戏角色"""
    game_biz: str
    region: str
    game_uid: str
    nickname: str
    level: int
    region_name: str
    is_official: bool
    is_chosen: bool


def get_game_roles(client: MhyClient) -> list[GameRole]:
    """
    获取 Cookie 对应的星铁绑定角色列表
    接口：GET /binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn
    需要 LToken（ltoken_v2 + ltmid_v2）
    """
    data = client.get(URL_GET_ROLES_BY_COOKIE, params={"game_biz": GAME_BIZ})
    roles = []
    for item in data.get("list", []):
        roles.append(GameRole(
            game_biz=item.get("game_biz", ""),
            region=item.get("region", ""),
            game_uid=str(item.get("game_uid", "")),
            nickname=item.get("nickname", ""),
            level=int(item.get("level", 0)),
            region_name=item.get("region_name", ""),
            is_official=bool(item.get("is_official", False)),
            is_chosen=bool(item.get("is_chosen", False)),
        ))
    return roles


def get_note(client: MhyClient, uid: str, region: str = DEFAULT_REGION) -> dict:
    """
    获取实时便笺（开拓力等）
    接口：GET /game_record/app/hkrpg/api/note?role_id=&server=
    返回原始 data 字典，字段见 format_note
    """
    return client.get(URL_NOTE, params={"role_id": uid, "server": region})


def get_note_widget(client: MhyClient, uid: str, region: str = DEFAULT_REGION) -> dict:
    """
    widget 版实时便笺（社区 nonebot-plugin-mystool 在用）
    接口：GET /game_record/app/hkrpg/aapi/widget
    对 cookie_token 要求更高，v2 凭证常返回 10001
    """
    return client.get(URL_NOTE_WIDGET, params={"role_id": uid, "server": region})


def get_index(client: MhyClient, uid: str, region: str = DEFAULT_REGION) -> dict:
    """
    星铁首页：玩家基础信息 + 角色列表
    接口：GET /game_record/app/hkrpg/api/index?role_id=&server=
    """
    return client.get(URL_INDEX, params={"role_id": uid, "server": region})


def get_month_info(client: MhyClient, uid: str, region: str = DEFAULT_REGION,
                   month: str = "") -> dict:
    """
    开拓月历：当月星琼 / 星轨通票收入与支出构成
    接口：GET /event/srledger/month_info?region=&uid=&month=YYYYMM
    需要 cookie_token；month 留空表示当月
    """
    params = {"region": region, "uid": uid}
    if month:
        params["month"] = month
    return client.get(URL_MONTH_INFO, params=params)


def format_month_info(raw: dict, nickname: str = "") -> str:
    """把月历原始返回转成 QQ 文本。

    字段对齐 UIGF「获取开拓月历」schema：
    - ``month_data.current_hcoin`` 当月星穹、``month_data.current_rails_pass`` 当月通票；
    - ``month_data.group_by[]``：``action`` 来源枚举 / ``action_name`` 中文名 / ``num`` / ``percent``；
    - ``data_month`` 是月份字符串（YYYYMM），不是数据对象；``day_data`` 为当日数据。
    """
    raw = raw or {}
    lines = []
    if nickname:
        lines.append(f"开拓者：{nickname}")
    month = raw.get("month") or raw.get("data_month") or "本月"
    lines.append(f"开拓月历（{month}）")

    month_data = raw.get("month_data") or {}
    if not isinstance(month_data, dict):
        month_data = {}
    hcoin = month_data.get("current_hcoin") or raw.get("current_hcoin") or 0
    rails = month_data.get("current_rails_pass") or raw.get("current_rails_pass") or 0
    lines.append(f"星琼：{hcoin}")
    lines.append(f"星轨通票：{rails}")

    # group_by 是当月收支构成列表；优先展示 action_name 中文名，缺省回退 action 枚举
    group_by = month_data.get("group_by") or raw.get("group_by") or []
    if group_by:
        lines.append("—— 星琼构成 ——")
        # 按 num 降序，最多列 6 条；超出部分提示「其余略」
        items = sorted(group_by, key=lambda x: -(x.get("num") or 0))[:6]
        for item in items:
            if not isinstance(item, dict):
                continue
            action = (item.get("action_name") or item.get("action")
                      or item.get("name") or "未知")
            num = item.get("num") or 0
            lines.append(f"  {action}：{num}")
        if len(group_by) > len(items):
            lines.append("  其余来源略")

    lines.append("注：月历仅支持查询最近 3 个月的数据。")
    return "\n".join(lines)


def _seconds_to_text(seconds: int) -> str:
    """秒数转 X小时Y分钟"""
    if seconds <= 0:
        return "已恢复满"
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    if hours:
        return f"{hours}小时{minutes}分钟"
    return f"{minutes}分钟"


@dataclass
class NoteData:
    """实时便笺整理后的数据"""
    current_stamina: int
    max_stamina: int
    stamina_recover_time: int
    expeditions_finished: int
    expeditions_total: int
    current_train_score: int
    max_train_score: int
    train_score_recover_time: int
    daily_train_finished: Optional[int]
    daily_train_total: Optional[int]
    sim_universe_cur: int = 0
    sim_universe_max: int = 0


def _safe_int(v, default: int = 0) -> int:
    """null 安全的 int 转换：字段存在但值为 None 时不崩"""
    if v is None:
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def parse_note(raw: dict) -> NoteData:
    """把便笺原始返回转成结构化数据"""
    expeditions = raw.get("expeditions") or []
    finished = sum(1 for e in expeditions if e.get("status") == "Finished")
    # BIND-09 修复：current_train_score / max_train_score 在顶层，不在 daily_activity 里
    sim = raw.get("simulation_universe") or {}
    return NoteData(
        current_stamina=_safe_int(raw.get("current_stamina")),
        max_stamina=_safe_int(raw.get("max_stamina")),
        stamina_recover_time=_safe_int(raw.get("stamina_recover_time")),
        expeditions_finished=finished,
        expeditions_total=len(expeditions),
        current_train_score=_safe_int(raw.get("current_train_score")),
        max_train_score=_safe_int(raw.get("max_train_score")),
        train_score_recover_time=_safe_int(raw.get("train_score_recover_time")),
        daily_train_finished=_safe_int(raw.get("current_train_score")),
        daily_train_total=_safe_int(raw.get("max_train_score")),
        sim_universe_cur=_safe_int((sim.get("cur_point") if isinstance(sim, dict) else None)),
        sim_universe_max=_safe_int((sim.get("max_point") if isinstance(sim, dict) else None)),
    )


def format_note(note: NoteData, nickname: str = "") -> str:
    """格式化成 QQ 文本消息。"""
    lines = []
    if nickname:
        lines.append(f"开拓者：{nickname}")
    lines.append(f"开拓力：{note.current_stamina}/{note.max_stamina}")
    lines.append(f"　回复：{_seconds_to_text(note.stamina_recover_time)}")
    lines.append(f"支援委托：{note.expeditions_finished}/{note.expeditions_total} 已完成")
    lines.append(f"每日实训：{note.current_train_score}/{note.max_train_score}")
    lines.append(f"　回复：{_seconds_to_text(note.train_score_recover_time)}")
    if note.sim_universe_max:
        lines.append(f"模拟宇宙积分：{note.sim_universe_cur}/{note.sim_universe_max}")
    # LS-18：体力 ↔ 宇宙跨命令指引（仅给入口，不合并数据）
    lines.append("查看模拟宇宙战绩：#星铁宇宙")
    return "\n".join(lines)


def seconds_to_text(seconds: int) -> str:
    """对外暴露的秒数格式化"""
    return _seconds_to_text(seconds)


# ---------- R2-10 游戏记录卡片概览 ----------

@dataclass
class GameCard:
    """账号概览：hkrpg index 接口整理后的数据"""
    active_days: int = 0
    avatar_num: int = 0
    achievement_num: int = 0
    chest_num: int = 0
    abyss_process: str = ""
    characters: list[str] = field(default_factory=list)   # 展示角色名（前若干）


def get_game_card(client: MhyClient, uid: str, region: str = DEFAULT_REGION) -> GameCard:
    """
    账号概览。复用 hkrpg index 接口（game_record/app/hkrpg/api/index）：
    它一次返回 stats（活跃天数/成就/忘却之庭）+ avatar_list（展示角色名）。
    注：任务书原写 getGameRecordCard，但该接口要的是米游社社区 uid(ltuid)、
    且只给 name/value 二元组、不含角色名；index 用游戏 uid 即可，字段更全。
    """
    data = get_index(client, uid, region)
    stats = data.get("stats") or {}
    avatars = data.get("avatar_list") or []
    return GameCard(
        active_days=_safe_int(stats.get("active_days")),
        avatar_num=_safe_int(stats.get("avatar_num")),
        achievement_num=_safe_int(stats.get("achievement_num")),
        chest_num=_safe_int(stats.get("chest_num")),
        abyss_process=str(stats.get("abyss_process", "") or ""),
        characters=[str(a.get("name", "") or "") for a in avatars if a.get("name")],
    )


def format_game_card(card: GameCard, nickname: str = "", uid: str = "",
                     level: int = 0) -> str:
    lines = []
    title = f"开拓者：{nickname}" if nickname else "星铁账号概览"
    if uid:
        title += f"（UID {uid}）"
    lines.append(title)
    if level:
        lines.append(f"开拓等级：{level}")
    lines.append(f"活跃天数：{card.active_days} 天")
    lines.append(f"获得角色：{card.avatar_num} 个")
    lines.append(f"成就：{card.achievement_num}")
    # #14：接口未返回的可选字段占位「—」，不隐去行也不臆造数值
    lines.append(f"战利品：{card.chest_num or '—'}")
    lines.append(f"忘却之庭：{card.abyss_process or '—'}")
    if card.characters:
        lines.append("展示角色：" + "、".join(card.characters[:8]))
    else:
        lines.append("展示角色：—")
    return "\n".join(lines)
