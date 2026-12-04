"""
星琼预估（社区估算口径，纯本地计算，不联网）

口径说明：
- 所有数值为社区玩家攻略汇总的经验区间，不是官方公布数据；
- 输出必须带来源、更新时间与「估算仅供参考」声明，不冒充官方；
- 静态基线见 ``estimate_static.json``，版本活动节奏变化时人工更新该文件。

本模块只做区间折算与文案拼装，不读取登录态、不发起网络请求。
"""
import json
import math
from pathlib import Path
from typing import Optional

from ..utils.logger import Logger

logger = Logger("Economy")

STATIC_FILE = Path(__file__).parent / "estimate_static.json"

DISCLAIMER = "以上为估算区间，仅供参考；实际可获取星琼以游戏内邮件、玩法与活动为准。"

# 跃迁折算口径：1 抽 = 160 星琼（星穹铁道官方固定价格）
JADE_PER_WARP = 160
# 角色活动跃迁硬保底抽数（与 gacha/config HARD_PITY 角色池口径一致）
ROLE_PITY = 90

_FALLBACK_STATIC = {
    "updated_at": "",
    "source": "",
    "version_days": 42,
    "daily": {"low": 0, "high": 0, "note": ""},
    "weekly": {"low": 0, "high": 0, "note": ""},
    "version_oneoff": {"low": 0, "high": 0, "note": ""},
}


def _range(pair: dict) -> tuple[int, int]:
    """从基线条目取 (low, high)，缺失/异常归 0。"""
    try:
        low = int(pair.get("low", 0) or 0)
        high = int(pair.get("high", 0) or 0)
    except (ValueError, TypeError):
        return 0, 0
    if low < 0:
        low = 0
    if high < low:
        high = low
    return low, high


def load_static() -> dict:
    """读取静态基线；文件缺失 / 损坏时返回兜底骨架，不抛异常。"""
    static = json.loads(json.dumps(_FALLBACK_STATIC))
    try:
        data = json.loads(STATIC_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warn(f"读取星琼估算静态库失败: {e}")
        return static
    if not isinstance(data, dict):
        return static
    for key in ("updated_at", "source"):
        if isinstance(data.get(key), str):
            static[key] = data[key]
    try:
        static["version_days"] = max(1, int(data.get("version_days", 42)))
    except (ValueError, TypeError):
        pass
    for key in ("daily", "weekly", "version_oneoff"):
        if isinstance(data.get(key), dict):
            low, high = _range(data[key])
            static[key] = {"low": low, "high": high,
                           "note": str(data[key].get("note", "") or "")}
    return static


def estimate_remaining(days_left: int, daily: dict, weekly: dict) -> dict:
    """
    估算剩余天数可拿星琼区间。
    日常按天折算，周常按 ceil(天数/7) 周折算；纯函数，边界可单测。
    """
    days_left = max(0, int(days_left))
    d_low, d_high = _range(daily)
    w_low, w_high = _range(weekly)
    weeks = math.ceil(days_left / 7) if days_left > 0 else 0
    daily_part = (days_left * d_low, days_left * d_high)
    weekly_part = (weeks * w_low, weeks * w_high)
    return {
        "days_left": days_left,
        "daily": daily_part,
        "weekly": weekly_part,
        "low": daily_part[0] + weekly_part[0],
        "high": daily_part[1] + weekly_part[1],
    }


def estimate_next_version(static: dict) -> dict:
    """按静态基线估算下一整版本可拿星琼区间。"""
    version_days = int(static.get("version_days", 42))
    daily = static["daily"]
    weekly = static["weekly"]
    oneoff = static["version_oneoff"]
    base = estimate_remaining(version_days, daily, weekly)
    o_low, o_high = _range(oneoff)
    return {
        "version_days": version_days,
        "daily": base["daily"],
        "weekly": base["weekly"],
        "oneoff": (o_low, o_high),
        "low": base["low"] + o_low,
        "high": base["high"] + o_high,
    }


def warps_from_jade(jade: int) -> int:
    """星琼折算抽数（向下取整）；负数按 0 处理。纯函数。"""
    try:
        value = int(jade)
    except (ValueError, TypeError):
        return 0
    return max(0, value // JADE_PER_WARP)


def warp_range(low: int, high: int) -> tuple[int, int]:
    """星琼区间折算抽数区间 (低抽数, 高抽数)。"""
    return warps_from_jade(low), warps_from_jade(high)


def shortfall_to_pity(stored_jade: int, est_low: int, est_high: int,
                      pity: int = ROLE_PITY) -> dict:
    """
    结合本地存量与预估收入，算距硬保底的抽数差额。

    返回：
    - ``current_warps``：仅按存量折算的现有抽数；
    - ``warps_low`` / ``warps_high``：计入预估收入后的抽数区间；
    - ``pity``：保底抽数；
    - ``shortfall``：距保底还差的抽数（已够保底时为 0）。

    纯函数；存量为 None（读不到本地记录）时不要调用本函数。
    """
    current = warps_from_jade(stored_jade)
    warps_low = warps_from_jade(stored_jade + est_low)
    warps_high = warps_from_jade(stored_jade + est_high)
    shortfall = max(0, pity - warps_high)
    return {
        "current_warps": current,
        "warps_low": warps_low,
        "warps_high": warps_high,
        "pity": pity,
        "shortfall": shortfall,
    }


def build_estimate(days_left: Optional[int] = None) -> dict:
    """
    汇总估算结果。

    返回 ``{"static": 基线, "next_version": 下版本估算, "remaining": 本期剩余估算|None}``；
    ``days_left`` 为 None 时不估算本期剩余（命令未传剩余天数）。
    """
    static = load_static()
    next_version = estimate_next_version(static)
    remaining = None
    if days_left is not None:
        remaining = estimate_remaining(days_left, static["daily"], static["weekly"])
    return {"static": static, "next_version": next_version, "remaining": remaining}


def _warp_text(low: int, high: int) -> str:
    """星琼区间 → 抽数括注，如「≈28~52 抽」。"""
    w_low, w_high = warp_range(low, high)
    if w_low == w_high:
        return f"≈{w_low} 抽"
    return f"≈{w_low}~{w_high} 抽"


def format_estimate(result: dict, stored_jade: Optional[int] = None) -> str:
    """
    把估算结果拼成 QQ 文本；带来源、更新时间与免责声明。

    ``stored_jade``：本地记录的当前星琼存量；``None`` 表示读不到本地存量，
    此时只折算抽数、不做保底差额对比，也不臆造余额。
    """
    static = result["static"]
    nxt = result["next_version"]
    lines = ["【星琼预估（社区估算口径）】"]

    remaining = result.get("remaining")
    if remaining:
        lines.append(
            f"本期剩余约 {remaining['days_left']} 天："
            f"预估 {remaining['low']}~{remaining['high']} 星琼"
            f"（{_warp_text(remaining['low'], remaining['high'])}，"
            f"按 {JADE_PER_WARP} 星琼/抽）"
        )
    else:
        lines.append(
            "提示：带上本期剩余天数可估算剩余可拿星琼，"
            "例如 #星铁星琼预估 12"
        )

    lines.append(
        f"下一整版本（约 {nxt['version_days']} 天）："
        f"预估 {nxt['low']}~{nxt['high']} 星琼"
        f"（{_warp_text(nxt['low'], nxt['high'])}，"
        f"按 {JADE_PER_WARP} 星琼/抽）"
    )

    if stored_jade is not None:
        gap = shortfall_to_pity(stored_jade, nxt["low"], nxt["high"])
        lines.append("")
        lines.append(
            f"按本地记录存量 {stored_jade} 星琼，当前约 {gap['current_warps']} 抽；"
            f"计入预估收入后约 {gap['warps_low']}~{gap['warps_high']} 抽。"
        )
        if gap["shortfall"] > 0:
            lines.append(
                f"距 {gap['pity']} 抽硬保底还差约 {gap['shortfall']} 抽。"
            )
        else:
            lines.append(f"已够 {gap['pity']} 抽硬保底。")
        lines.append("注：存量为本地记录值，与游戏内实时余额可能有出入。")

    d = static["daily"]
    w = static["weekly"]
    lines.append("")
    lines.append(
        f"估算基线：日常 {d['low']}~{d['high']} 星琼/天，"
        f"周常 {w['low']}~{w['high']} 星琼/周，"
        f"版本一次性收益 {nxt['oneoff'][0]}~{nxt['oneoff'][1]} 星琼"
    )
    if static.get("source"):
        lines.append(f"来源：{static['source']}")
    if static.get("updated_at"):
        lines.append(f"数据更新时间：{static['updated_at']}")
    lines.append(DISCLAIMER)
    return "\n".join(lines)
