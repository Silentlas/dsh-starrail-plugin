"""
模拟宇宙卡片渲染

- HTML 模板：``templates/simulated_universe.html.j2``（card_key 同名）
- 出图统一走 :func:`core.render.cards.dispatch`（HTML 优先，内部失败自动降 Pillow）；
  本模块不自建浏览器调用，渲染层不碰网络与凭证。
- 数据不足时返回 ``None``，命令层保留纯文本，不报错。
"""
from __future__ import annotations

import time
from typing import Callable

from ..render import cards
from ..utils.logger import Logger
from .record import TRUNCATE_LIMIT, RogueData, join_truncated

logger = Logger("Render.Simulated")

DEFAULT_VERSION = getattr(cards, "DEFAULT_VERSION", "未知")
MAX_RUNS = 4  # 卡片最多展示 4 场通关记录


def build_rogue_context(data: RogueData, nickname: str = "", uid: str = "",
                        schedule_type: int = 1) -> dict | None:
    """RogueData → 模板上下文；空态 / 无记录返回 None。"""
    if data is None or not data.has_data:
        return None

    runs: list[dict] = []
    for run in data.runs[:MAX_RUNS]:
        blessing_text = join_truncated(run.blessings)
        curio_text = join_truncated(run.curios)
        runs.append({
            "name": run.name or "模拟宇宙",
            "difficulty": run.difficulty,
            "score": run.score,
            "finish_time": run.finish_time,
            "lineup": "、".join(run.lineup) if run.lineup else "—",
            "blessings": blessing_text or "—",
            "curios": curio_text or "—",
            "blessings_more": max(len(run.blessings) - TRUNCATE_LIMIT, 0),
            "curios_more": max(len(run.curios) - TRUNCATE_LIMIT, 0),
        })

    if not runs and not any((
        data.unlocked_skill_points, data.unlocked_miracle_num,
        data.unlocked_buff_num, data.finish_cnt,
    )):
        return None

    return {
        "nickname": str(nickname or ""),
        "uid": str(uid or ""),
        "period_label": "当期" if schedule_type == 1 else "上期",
        "period_begin": data.period_begin,
        "period_end": data.period_end,
        "finish_cnt": data.finish_cnt,
        "unlocked_skill_points": data.unlocked_skill_points,
        "unlocked_miracle_num": data.unlocked_miracle_num,
        "unlocked_buff_num": data.unlocked_buff_num,
        "runs": runs,
        "cross_hint": "查看开拓力 / 每日实训：#星铁体力",
        "data_source": "米游社模拟宇宙战绩",
        "updated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        "version": DEFAULT_VERSION,
        "card_kind": "SIMULATED_UNIVERSE",
    }


def _pillow_fallback(ctx: dict) -> bytes:
    """Pillow 兜底：标题 + 键值行 + 每场一行；复用 cards.simple_card。"""
    title = f"{ctx.get('nickname') or '开拓者'} · 模拟宇宙"
    rows: list[tuple[str, str]] = []
    if ctx.get("period_begin") or ctx.get("period_end"):
        rows.append(("周期", f"{ctx.get('period_begin', '')} 至 {ctx.get('period_end', '')}"))
    if ctx.get("finish_cnt"):
        rows.append(("通关次数", str(ctx["finish_cnt"])))
    rows.append(("技能树", str(ctx.get("unlocked_skill_points", 0))))
    rows.append(("奇物", str(ctx.get("unlocked_miracle_num", 0))))
    rows.append(("祝福", str(ctx.get("unlocked_buff_num", 0))))
    for run in ctx.get("runs", []):
        meta = f"积分 {run['score']} · {run['finish_time'] or '—'}"
        rows.append((run["name"], meta))
    footer = f"数据源 {ctx.get('data_source', '')} · 更新 {ctx.get('updated_at', '')}"
    simple = getattr(cards, "simple_card", None)
    if simple is not None:
        return simple(title, rows, footer)
    # simple_card 不可用时的最后兜底（理论上不会走到）
    from ..render.canvas import Card
    from ..render import palette as P
    c = Card()
    c.text(title)
    for k, v in rows:
        c.kv(k, v)
    c.text(footer, size=P.SIZE_SMALL, color=P.TEXT_DIM)
    return c.to_png()


def rogue_card(ctx: dict | None) -> bytes | None:
    """模拟宇宙卡；上下文为空返回 None。HTML 失败由 dispatch 内部降 Pillow。"""
    if ctx is None:
        return None
    pill_fn: Callable[[], bytes] = lambda: _pillow_fallback(ctx)
    try:
        return cards.dispatch(
            "simulated_universe", ctx, pill_fn, label="模拟宇宙卡",
        )
    except Exception as e:  # dispatch 硬故障也不让链路炸
        logger.error(f"模拟宇宙卡渲染失败: {e}")
        return None
