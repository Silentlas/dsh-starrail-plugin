"""
0.3.0 WP3 附加卡片：角色列表 / 抽卡统计 / 深渊挑战。

上下文契约见 ``docs/0.3.0-渲染引擎接口约定.md`` 4.2 / 4.3 / 4.4；
出图统一走 :func:`cards.dispatch`（HTML 优先、Pillow 兜底），本模块不自建浏览器调用。
数据不足时返回 ``None``，命令层保留现有纯文本，不报错。
"""
from __future__ import annotations

import time
from typing import Any, Callable

from ..utils.logger import Logger
from . import cards
from . import palette as P
from .canvas import Card
from .fonts import get_font

logger = Logger("Render.CardsExtra")

# 与 cards.py 口径保持一致（版本动态读 plugin.json）；常量缺失时回落「未知」
DEFAULT_VERSION = getattr(cards, "DEFAULT_VERSION", "未知")

MAX_LIST = 12          # 列表卡 4×3，最多 12 个角色
MAX_POOLS = 4          # 抽卡卡 2×2，最多 4 个池
MAX_R5_NAMES = 3       # 每池最近五星最多显示 3 个
MAX_FLOORS = 4         # 深渊卡最多 4 层
MAX_TEAMS = 2          # 每层最多 2 行队伍
MAX_TEAM_NAMES = 8     # 每行最多 8 个角色名


# ---------- 工具 ----------

def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _footer_line(ctx: dict) -> str:
    """Pillow 兜底卡的页脚行：数据源 + 更新时间"""
    parts = []
    if ctx.get("data_source"):
        parts.append(str(ctx["data_source"]))
    if ctx.get("updated_at"):
        parts.append(f"更新 {ctx['updated_at']}")
    return " · ".join(parts)


# ---------- 上下文构造（纯 dict，缺字段兜底，便于离线单测） ----------

def build_list_context(profile: dict) -> dict | None:
    """角色列表卡上下文。``characters`` 最多 12 个；空列表返回 None。"""
    raw_chars = profile.get("characters") or []
    items: list[dict] = []
    for c in raw_chars[:MAX_LIST]:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        items.append({
            "name": name[:12],
            "level": _safe_int(c.get("level")),
            "element": str(c.get("element") or ""),
            "path": str(c.get("path") or ""),
            "rank": _safe_int(c.get("rank")),
        })
    if not items:
        return None

    total = _safe_int(profile.get("total"), len(items))
    return {
        "nickname": str(profile.get("nickname") or "开拓者"),
        "uid": str(profile.get("uid") or ""),
        "total": total,
        "filter_label": str(profile.get("filter_label") or ""),
        "characters": items,
        "page_count": len(items),
        "page": _safe_int(profile.get("page"), 1),
        "pages": _safe_int(profile.get("pages"), 1),
        "data_source": str(profile.get("data_source") or ""),
        "updated_at": str(profile.get("updated_at") or ""),
        "updated_label": str(profile.get("updated_label") or ""),
        "version": str(profile.get("version") or DEFAULT_VERSION),
        "card_kind": "LIST",
    }


def build_gacha_context(stats_list: list, nickname: str = "",
                         version: str = "", uid: str = "") -> dict | None:
    """抽卡卡上下文。输入 :class:`core.gacha.stats.PoolStats` 列表；无有效池返回 None。"""
    from ..gacha import config as gconfig

    pools: list[dict] = []
    total_all = 0
    r5_all = 0
    for ps in (stats_list or [])[:MAX_POOLS]:
        total = _safe_int(getattr(ps, "total", 0))
        if total <= 0:
            continue
        total_all += total
        rank5 = _safe_int(getattr(ps, "rank5", 0))
        r5_all += rank5

        pool_name = str(getattr(ps, "pool", ""))
        if pool_name in gconfig.ROLE_POOLS_5050:
            judge = "50/50"
        elif pool_name in gconfig.LC_POOLS_7525:
            judge = "75/25"
        else:
            judge = ""

        names = [str(n) for n in (getattr(ps, "rank5_names", []) or [])]
        current = _safe_int(getattr(ps, "current_pity", 0))
        hard = _safe_int(getattr(ps, "hard_pity", 90))
        pity_ratio = min(round(current / hard * 100), 100) if hard else 0
        pity_left = max(hard - current, 0)
        pools.append({
            "pool": pool_name,
            "total": total,
            "rank5": rank5,
            "rank4": _safe_int(getattr(ps, "rank4", 0)),
            "avg_rank5": getattr(ps, "avg_rank5", 0.0),
            "current_pity": current,
            "hard_pity": hard,
            "pity_ratio": pity_ratio,
            "pity_left": pity_left,
            "luck": str(getattr(ps, "luck", "") or ""),
            "win_up": _safe_int(getattr(ps, "win_up", 0)),
            "lose_up": _safe_int(getattr(ps, "lose_up", 0)),
            "judge": judge,
            "guaranteed": bool(getattr(ps, "guaranteed", False)),
            "rank5_names": names[-MAX_R5_NAMES:],
        })

    if not pools:
        return None

    avg_overall = round(total_all / r5_all, 1) if r5_all else 0
    guaranteed_count = sum(1 for p in pools if p["guaranteed"])

    return {
        "nickname": str(nickname or ""),
        "uid": str(uid or ""),
        "total_all": total_all,
        "r5_all": r5_all,
        "pool_count": len(pools),
        "avg_overall": avg_overall,
        "guaranteed_count": guaranteed_count,
        "pools": pools,
        "data_source": "米游社抽卡记录",
        "updated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        "version": str(version or DEFAULT_VERSION),
        "card_kind": "GACHA",
    }


def _abyss_team_line(rooms: list[dict], abyss_mod) -> str:
    """一行出战角色：最多 8 个，未知 ID 回落「角色{id}」"""
    names: list[str] = []
    for room in (rooms or [])[:MAX_TEAM_NAMES]:
        if not isinstance(room, dict):
            continue
        avatar = room.get("avatar") or room
        aid = avatar.get("avatar_id") or avatar.get("id") or 0
        lv = avatar.get("level", 0)
        label = abyss_mod.char_name(aid)
        names.append(f"{label} Lv{lv}" if lv else label)
    return "、".join(names) if names else "—"


def build_abyss_context(raw: dict, nickname: str = "", schedule_type: int = 1,
                        mode: str = "hall", version: str = "") -> dict | None:
    """深渊卡上下文。兼容 abyss.py 现有多种字段命名；抽不到楼层返回 None。"""
    from ..api import abyss as abyss_mod

    raw = raw or {}
    nested = raw.get("data") if isinstance(raw.get("data"), dict) else {}

    default_name = "虚构叙事" if mode == "story" else "忘却之庭"
    challenge_name = (
        raw.get("challenge_type") or raw.get("name") or raw.get("schedule_name")
        or nested.get("challenge_type") or default_name
    )
    period_label = "当期" if schedule_type == 1 else "上期"

    # P1-1：队伍标签按 mode 分流（与文本路径 abyss.py 常量一致）；
    # 模板按 team_tags 取标签，超出长度回退「队N」。
    team_tags = list(
        abyss_mod._STORY_TEAM_TAGS if mode == "story" else abyss_mod._HALL_TEAM_TAGS
    )

    begin = raw.get("begin_time") or raw.get("begin_time_str", "")
    end = raw.get("end_time") or raw.get("end_time_str", "")
    if isinstance(begin, int):
        begin = abyss_mod._ts_to_date(begin)
    if isinstance(end, int):
        end = abyss_mod._ts_to_date(end)

    total_stars = _safe_int(raw.get("total_stars") or raw.get("star", 0))
    max_stars = _safe_int(raw.get("max_stars") or raw.get("max_total_stars", 0))
    total_round = raw.get("total_round") or raw.get("round_num")
    max_round = raw.get("max_round") or 30
    score = raw.get("score")
    if score is None:
        score = raw.get("total_score")

    missions = (
        raw.get("mission_list") or raw.get("boss_raid") or raw.get("levels")
        or raw.get("groups") or raw.get("nodes") or []
    )
    if raw.get("has_data") is False:
        missions = []

    floors: list[dict] = []
    for idx, mission in enumerate(missions[:MAX_FLOORS], 1):
        if not isinstance(mission, dict):
            continue
        star = _safe_int(mission.get("star_num") or mission.get("stars", 0))
        teams_raw = abyss_mod._extract_teams(mission)
        team_lines: list[str] = []
        for team in teams_raw[:MAX_TEAMS]:
            team_lines.append(_abyss_team_line(team, abyss_mod))
        if not team_lines:
            team_lines = ["—"]
        floors.append({
            "name": f"第{idx}间",
            "stars": star,
            "max_stars": 3,
            "missing": max(3 - star, 0),
            "stars_text": "★" * star + "☆" * max(0, 3 - star),
            "teams": team_lines,
        })

    if not floors:
        return None

    return {
        "nickname": str(nickname or ""),
        "challenge_name": str(challenge_name),
        "period_label": period_label,
        "begin": str(begin or ""),
        "end": str(end or ""),
        "total_stars": total_stars,
        "max_stars": max_stars,
        "rounds": _safe_int(total_round) if total_round else 0,
        "max_rounds": _safe_int(max_round),
        "score": score,
        "floors": floors,
        "team_tags": team_tags,
        "data_source": "米游社挑战记录",
        "updated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        "version": str(version or DEFAULT_VERSION),
        "card_kind": "ABYSS",
    }


# ---------- 出图（dispatch 唯一入口；Pillow 兜底） ----------

def _dispatch(card_key: str, ctx: dict, pill_fn: Callable[[], bytes], label: str) -> bytes:
    """
    复用 cards.dispatch：HTML 优先，内部失败由 dispatch 切 Pillow。
    WP2 的 dispatch 尚未就位 / 抛异常时，本层直接走 Pillow 兜底，不自建浏览器调用。
    """
    dispatch = getattr(cards, "dispatch", None)
    if dispatch is None:
        logger.debug(f"cards.dispatch 未就位，直接 Pillow 兜底: {card_key}")
        return pill_fn()
    try:
        return dispatch(card_key, ctx, pill_fn, label=label)
    except Exception as e:  # dispatch 硬故障也兜底 Pillow，不让链路炸
        logger.warn(f"dispatch 异常，降级 Pillow: {card_key} ({e})")
        return pill_fn()


def _pill_simple(title: str, rows: list[tuple[str, str]], footer: str = "") -> bytes:
    """通用 Pillow 兜底卡：标题 + 键值行 + 页脚。优先复用 cards.simple_card。"""
    simple = getattr(cards, "simple_card", None)
    if simple is not None:
        return simple(title, rows, footer)

    c = Card()
    title_font = get_font(P.SIZE_TITLE, bold=True)
    c.draw.text((P.PAD, c.y), title, font=title_font, fill=P.TEXT_MAIN)
    c.y += P.SIZE_TITLE + P.SECTION_GAP
    for k, v in rows:
        c.kv(k, str(v))
    c.spacer(P.GAP)
    c.rule()
    if footer:
        c.text(footer, size=P.SIZE_SMALL, color=P.TEXT_DIM, wrap=False)
    return c.to_png()


def _pill_list(ctx: dict) -> bytes:
    rows: list[tuple[str, str]] = []
    for i, c in enumerate(ctx["characters"], 1):
        meta = f"Lv.{c['level']} · {c['element']}·{c['path']} · 星魂 {c['rank']}"
        rows.append((f"{i}. {c['name']}", meta))
    title = f"{ctx['nickname']} · 公开角色 {ctx['total']}"
    return _pill_simple(title, rows, _footer_line(ctx))


def _pill_gacha(ctx: dict) -> bytes:
    rows: list[tuple[str, str]] = []
    for p in ctx["pools"]:
        rows.append((p["pool"], f"{p['total']} 抽 · 五星 {p['rank5']}"))
        avg = p["avg_rank5"] if p["avg_rank5"] else "—"
        rows.append(("  平均/垫抽", f"{avg} 抽/金 · {p['current_pity']}/{p['hard_pity']}"))
    title = f"{ctx['nickname'] or '开拓者'} · 抽卡 {ctx['total_all']} 抽"
    return _pill_simple(title, rows, _footer_line(ctx))


def _pill_abyss(ctx: dict) -> bytes:
    rows: list[tuple[str, str]] = []
    for f in ctx["floors"]:
        rows.append((f"{f['name']} {f['stars_text']}", " / ".join(f["teams"])))
    title = f"{ctx['challenge_name']} · {ctx['period_label']}"
    return _pill_simple(title, rows, _footer_line(ctx))


# ---------- 对外契约（3.4 冻结签名） ----------

def list_card(profile: dict) -> bytes | None:
    """角色列表卡；数据不足返回 None。"""
    ctx = build_list_context(profile)
    if ctx is None:
        return None
    return _dispatch("list", ctx, lambda: _pill_list(ctx), label="list")


def gacha_card(stats_list: list, nickname: str = "",
               version: str = DEFAULT_VERSION) -> bytes | None:
    """抽卡统计卡；无有效池返回 None。"""
    ctx = build_gacha_context(stats_list, nickname=nickname, version=version)
    if ctx is None:
        return None
    return _dispatch("gacha", ctx, lambda: _pill_gacha(ctx), label="gacha")


def abyss_card(raw: dict, nickname: str = "", schedule_type: int = 1,
               mode: str = "hall", version: str = DEFAULT_VERSION) -> bytes | None:
    """深渊/挑战卡；抽不到楼层返回 None。"""
    ctx = build_abyss_context(
        raw, nickname=nickname, schedule_type=schedule_type,
        mode=mode, version=version,
    )
    if ctx is None:
        return None
    return _dispatch("abyss", ctx, lambda: _pill_abyss(ctx), label="abyss")
