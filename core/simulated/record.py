"""
模拟宇宙战绩记录接口与解析

端点依据：社区开源 StarRail-plugin 的接口映射（``/game_record/app/hkrpg/api/rogue``）
+ 本仓库 ``core/api/abyss.py`` 同一套 record 请求封装；
schedule_type 沿用社区惯例：1=当期、2=上期，参数语义待真机正向样本复核
（口径与 abyss.py 顶部注释一致，不把未复核结论写成官方事实）。

返回结构参考社区战绩页模板：
  - ``basic_info``：技能树 / 奇物 / 祝福解锁数
  - ``current_record`` / ``last_record``：每期战绩，``basic`` 周期信息 + ``records`` 通关记录
解析层对多种字段命名做兼容，缺字段不崩；不打印 Cookie / authkey。
"""
from dataclasses import dataclass, field

from ..api.client import MhyClient
from ..api.config import DEFAULT_REGION, RECORD_API

# 模拟宇宙战绩端点：host 复用 record 配置，不在本模块硬编码域名
URL_ROGUE = f"{RECORD_API}/game_record/app/hkrpg/api/rogue"


def get_rogue(
    client: MhyClient,
    uid: str,
    region: str = DEFAULT_REGION,
    schedule_type: int = 1,
) -> dict:
    """
    获取模拟宇宙战绩
    接口：GET /game_record/app/hkrpg/api/rogue
    参数：role_id / server / schedule_type（1 当期、2 上期）/ need_detail
    """
    return client.get(
        URL_ROGUE,
        params={
            "role_id": uid,
            "server": region,
            "schedule_type": schedule_type,
            "need_detail": "true",
        },
    )


# ---------- 结构化数据 ----------


@dataclass
class RogueRun:
    """单条通关记录"""

    name: str = ""
    difficulty: str = ""
    score: int = 0
    finish_time: str = ""
    lineup: list[str] = field(default_factory=list)
    blessings: list[str] = field(default_factory=list)
    curios: list[str] = field(default_factory=list)


@dataclass
class RogueData:
    """模拟宇宙整理后的数据"""

    unlocked_skill_points: int = 0
    unlocked_miracle_num: int = 0
    unlocked_buff_num: int = 0
    finish_cnt: int = 0
    period_begin: str = ""
    period_end: str = ""
    runs: list[RogueRun] = field(default_factory=list)
    has_data: bool = True


# ---------- 解析工具 ----------


def _safe_int(v, default: int = 0) -> int:
    if v is None:
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _time_text(t, with_time: bool = True) -> str:
    """时间字段兼容两种形态：米游社时间对象 {year,month,day,hour,minute[,second]} 或 Unix 时间戳。"""
    if not t:
        return ""
    if isinstance(t, dict):
        year = t.get("year")
        month = t.get("month")
        day = t.get("day")
        if not year:
            return ""
        if not with_time:
            return f"{year}.{int(month):02d}.{int(day):02d}"
        hm = ""
        if t.get("hour") is not None:
            hm = f" {int(t['hour']):02d}:{int(t.get('minute', 0)):02d}"
        return f"{year}.{int(month):02d}.{int(day):02d}{hm}"
    try:
        import datetime
        dt = datetime.datetime.fromtimestamp(int(t))
        return dt.strftime("%Y.%m.%d %H:%M") if with_time else dt.strftime("%Y.%m.%d")
    except (TypeError, ValueError, OSError):
        return ""


def _item_name(item) -> str:
    """祝福/奇物条目取名称：dict 取 name，字符串原样返回。"""
    if isinstance(item, dict):
        return str(item.get("name") or item.get("text") or "").strip()
    if item is None:
        return ""
    return str(item).strip()


def _lineup_names(lineup: list) -> list[str]:
    """通关队伍：兼容 final_lineup 里 avatar 嵌套 / 平铺两种结构。"""
    from ..api.abyss import char_name

    names: list[str] = []
    for room in lineup or []:
        if not isinstance(room, dict):
            continue
        avatar = room.get("avatar") or room
        aid = avatar.get("avatar_id") or avatar.get("id") or 0
        lv = avatar.get("level", 0)
        label = char_name(aid) if aid else str(avatar.get("name") or "未知角色")
        names.append(f"{label} Lv{lv}" if lv else label)
    return names


def _blessing_names(buffs: list) -> list[str]:
    """祝福拍平：兼容按命途分组（base_type + items）与平铺条目（{name}）两种社区结构。"""
    names: list[str] = []
    for group in buffs or []:
        if not isinstance(group, dict):
            continue
        path = ""
        base = group.get("base_type")
        if isinstance(base, dict):
            path = str(base.get("name") or "")
        elif isinstance(base, str):
            path = base
        items = group.get("items")
        if items is None:
            # 平铺祝福条目
            name = _item_name(group)
            if name:
                names.append(name)
            continue
        for item in items:
            name = _item_name(item)
            if not name:
                continue
            names.append(f"{path}·{name}" if path else name)
    return names


def _curio_names(miracles: list) -> list[str]:
    return [n for n in (_item_name(m) for m in miracles or []) if n]


# 卡面 / 文本单场祝福、奇物展示上限；超出部分以「等 N 项」提示，不静默截断
TRUNCATE_LIMIT = 12


def join_truncated(items: list[str], limit: int = TRUNCATE_LIMIT) -> str:
    """拍平列表；超出 limit 时保留前 limit 条并附「等 N 项」。"""
    if not items:
        return ""
    shown = items[:limit]
    if len(items) > limit:
        return "、".join(shown) + f" 等 {len(items) - limit} 项"
    return "、".join(shown)


def _parse_run(record: dict) -> RogueRun:
    if not isinstance(record, dict):
        return RogueRun()
    return RogueRun(
        name=str(record.get("name") or ""),
        difficulty=str(record.get("difficulty") or ""),
        score=_safe_int(record.get("score") or record.get("total_score")),
        finish_time=_time_text(record.get("finish_time") or record.get("end_time")),
        lineup=_lineup_names(record.get("final_lineup") or record.get("lineup")),
        blessings=_blessing_names(record.get("buffs") or record.get("blessing_list")),
        curios=_curio_names(record.get("miracles") or record.get("curio_list")),
    )


def parse_rogue(raw: dict, schedule_type: int = 1) -> RogueData:
    """
    把 rogue 接口原始返回转成结构化数据。
    schedule_type=1 优先 current_record；2 优先 last_record；缺哪补哪，兼容两种返回口径。
    """
    raw = raw or {}
    if raw.get("has_data") is False:
        return RogueData(has_data=False)

    basic = raw.get("basic_info") or {}
    record_block = raw.get("current_record") if schedule_type == 1 else raw.get("last_record")
    if not isinstance(record_block, dict):
        record_block = raw.get("last_record") or raw.get("current_record") or {}

    basic_record = record_block.get("basic") or {}
    period = basic_record if isinstance(basic_record, dict) else {}

    runs = [_parse_run(r) for r in (record_block.get("records") or [])]

    data = RogueData(
        unlocked_skill_points=_safe_int(basic.get("unlocked_skill_points")),
        unlocked_miracle_num=_safe_int(basic.get("unlocked_miracle_num")),
        unlocked_buff_num=_safe_int(basic.get("unlocked_buff_num")),
        finish_cnt=_safe_int(period.get("finish_cnt")),
        period_begin=_time_text(period.get("schedule_begin"), with_time=False),
        period_end=_time_text(period.get("schedule_end"), with_time=False),
        runs=runs,
    )

    # 无周期、无解锁数、无记录：视为空态（当期未开放 / 未挑战）
    if not any((
        data.unlocked_skill_points, data.unlocked_miracle_num,
        data.unlocked_buff_num, data.finish_cnt,
        data.period_begin, data.runs,
    )):
        data.has_data = False
    return data


# ---------- 文本格式化 ----------


def format_rogue(data: RogueData, nickname: str = "", schedule_type: int = 1) -> str:
    """把 RogueData 转成 QQ 可读文本。"""
    period_label = "当期" if schedule_type == 1 else "上期"
    lines: list[str] = []
    if nickname:
        lines.append(f"开拓者：{nickname}")
    lines.append(f"模拟宇宙 · {period_label}")

    if not data.has_data:
        lines.append("本期尚未开放模拟宇宙，或暂无通关记录")
        return "\n".join(lines)

    if data.period_begin or data.period_end:
        lines.append(f"周期：{data.period_begin} 至 {data.period_end}")
    if data.finish_cnt:
        lines.append(f"通关次数：{data.finish_cnt}")
    lines.append(
        f"技能树激活：{data.unlocked_skill_points}　"
        f"已解锁奇物：{data.unlocked_miracle_num}　"
        f"已解锁祝福：{data.unlocked_buff_num}"
    )

    for idx, run in enumerate(data.runs[:8], 1):
        title = f"第{idx}场"
        if run.name:
            title += f" {run.name}"
            if run.difficulty:
                title += f" · {run.difficulty}"
        lines.append("—— " + title)
        if run.score:
            lines.append(f"　最高积分：{run.score}")
        if run.finish_time:
            lines.append(f"　挑战时间：{run.finish_time}")
        if run.lineup:
            lines.append("　队伍：" + "、".join(run.lineup))
        blessing_text = join_truncated(run.blessings)
        if blessing_text:
            lines.append("　祝福：" + blessing_text)
        curio_text = join_truncated(run.curios)
        if curio_text:
            lines.append("　奇物：" + curio_text)

    if not data.runs:
        lines.append("（暂无通关记录）")
    # LS-18：宇宙 ↔ 体力跨命令指引（不强行合并数据，仅给入口）
    lines.append("查看开拓力 / 每日实训：#星铁体力")
    return "\n".join(lines)
