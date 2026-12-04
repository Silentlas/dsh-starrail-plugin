"""
模拟跃迁（0.4.1 功能1）。

纯逻辑与出图都在本模块：
  - :class:`SimEngine` 按卡池概率口径逐抽结算，维护垫抽 / 大保底状态机；
  - :func:`run_sim` 跑出一次模拟并汇总计数；
  - :func:`sim_card` 走现有 HTML 引擎 + 新模板 ``templates/gacha_sim.html.j2``，
    失败由 dispatch 兜底 Pillow；命令层再兜底纯文本，不静默失败。

概率口径见 :mod:`core.gacha.sim_data`；本模块不读写真实抽卡记录库。
"""
import json
import random
import time
from dataclasses import dataclass

from ..registry import Media, Request, Result, register
from ..utils.logger import Logger
from ..utils.store import get_store
from . import config as gconfig
from . import sim_data

logger = Logger("GachaSim")

# 会话状态落库键（GC-8）：保留上一把模拟的垫抽 / 保底 / 卡池，供「接着抽」
_STATE_KEY_PREFIX = "starrail_sim_state:"


@dataclass
class SimPull:
    """一抽的结构化结果。"""

    index: int          # 本次第几抽（1 起）
    rank: int           # 5 / 4 / 3
    name: str
    item_type: str
    is_up: bool | None  # True=UP / False=歪常驻 / None=常驻池无 UP 判定
    pity: int           # 抽前垫抽（距上次五星）
    guaranteed: bool    # 抽前是否处于大保底


@dataclass
class SimResult:
    pool_key: str
    pool_name: str
    gacha_type: str
    hard_pity: int
    pulls: list[SimPull]
    pity_after: int
    guaranteed: bool
    r5: int = 0
    r4: int = 0
    r3: int = 0


def _classify(name: str, default_type: str) -> str:
    """按名单归属判物品类型；归不回退默认类型。"""
    if name in gconfig.STANDARD_R5_ROLES or name in sim_data.R4_ROLES:
        return "角色"
    if name in gconfig.STANDARD_R5_LIGHTCONES or name in sim_data.R4_LIGHTCONES:
        return "光锥"
    return default_type if default_type != "混合" else "角色"


class SimEngine:
    """单卡池抽卡状态机。``rng`` 可注入便于离线断言。"""

    def __init__(self, pool_key: str, rng: random.Random | None = None,
                 pity: int = 0, guaranteed: bool = False):
        if pool_key not in sim_data.POOL_META:
            raise ValueError(f"未知卡池: {pool_key}")
        self.pool_key = pool_key
        self.meta = sim_data.POOL_META[pool_key]
        self.rng = rng or random.Random()
        self.pity = max(0, int(pity))
        self.guaranteed = bool(guaranteed)

    def _pick(self, seq: list[str]) -> str:
        return seq[self.rng.randrange(len(seq))]

    def _roll_r5(self) -> tuple[str, str, bool | None]:
        """结算五星：返回 (名称, 物品类型, is_up)，并推进保底状态机。"""
        m = self.meta
        if not m["has_up"]:
            name = self._pick(m["r5_standard"])
            return name, _classify(name, m["item_type"]), None

        if self.guaranteed:
            # 大保底：必 UP，状态重置为小保底
            name = self._pick(m["r5_up"])
            self.guaranteed = False
            return name, m["item_type"], True

        if self.rng.random() < m["up_rate"]:
            name = self._pick(m["r5_up"])
            self.guaranteed = False
            return name, m["item_type"], True

        # 小保底歪常驻：下次进入大保底
        name = self._pick(m["r5_standard"])
        self.guaranteed = True
        return name, _classify(name, m["item_type"]), False

    def _roll_r4(self) -> tuple[str, str]:
        name = self._pick(self.meta["r4"])
        return name, _classify(name, self.meta["item_type"])

    def pull_one(self) -> SimPull:
        m = self.meta
        pity_before = self.pity
        forced_gold = pity_before + 1 >= m["hard_pity"]

        if forced_gold or self.rng.random() < m["p5"]:
            name, item_type, is_up = self._roll_r5()
            self.pity = 0
            rank, badge_up = 5, is_up
        elif self.rng.random() < m["p4"]:
            name, item_type = self._roll_r4()
            self.pity += 1
            rank, badge_up = 4, None
        else:
            # 常驻池角色 / 光锥混排，三星无名单可归属，类型留空由模板隐藏（GC-10）
            name = "三星"
            item_type = "" if m["item_type"] == "混合" else m["item_type"]
            self.pity += 1
            rank, badge_up = 3, None

        return SimPull(
            index=0, rank=rank, name=name, item_type=item_type,
            is_up=badge_up, pity=pity_before, guaranteed=self.guaranteed,
        )

    def pull(self, count: int) -> list[SimPull]:
        pulls = [self.pull_one() for _ in range(max(0, int(count)))]
        # 十连保底：整批没有四星及以上时，最后一抽抬为四星
        if len(pulls) >= 10 and all(p.rank == 3 for p in pulls):
            name, item_type = self._roll_r4()
            last = pulls[-1]
            last.rank, last.name, last.item_type = 4, name, item_type
        for i, p in enumerate(pulls, 1):
            p.index = i
        return pulls


def run_sim(pool_key: str, amount: int, rng: random.Random | None = None,
            pity: int = 0, guaranteed: bool = False) -> SimResult:
    """跑一次模拟，返回汇总结果。"""
    engine = SimEngine(pool_key, rng=rng, pity=pity, guaranteed=guaranteed)
    pulls = engine.pull(amount)
    meta = sim_data.POOL_META[pool_key]
    result = SimResult(
        pool_key=pool_key,
        pool_name=meta["pool_name"],
        gacha_type=meta["gacha_type"],
        hard_pity=meta["hard_pity"],
        pulls=pulls,
        pity_after=engine.pity,
        guaranteed=engine.guaranteed,
    )
    result.r5 = sum(p.rank == 5 for p in pulls)
    result.r4 = sum(p.rank == 4 for p in pulls)
    result.r3 = sum(p.rank == 3 for p in pulls)
    return result


# ---------- 上下文与出图 ----------

def build_context(result: SimResult, continued: bool = False,
                  pity_in: int = 0, guaranteed_in: bool = False) -> dict:
    """模板上下文；纯 dict，缺字段兜底，便于离线单测。"""
    from ..render import cards

    pulls_view: list[dict] = []
    for p in result.pulls:
        if p.rank == 5:
            if p.is_up is True:
                badge, badge_cls = "UP", "up"
            elif p.is_up is False:
                badge, badge_cls = "歪常驻", "lose"
            else:
                badge, badge_cls = "常驻", "std"
        elif p.rank == 4:
            badge, badge_cls = "四星", "r4"
        else:
            badge, badge_cls = "", "r3"
        pulls_view.append({
            "index": p.index,
            "rank": p.rank,
            "name": p.name,
            "item_type": p.item_type,
            "badge": badge,
            "badge_cls": badge_cls,
            "pity": p.pity,
        })

    return {
        "pool_name": result.pool_name,
        "gacha_type": result.gacha_type,
        "amount": len(result.pulls),
        "r5": result.r5,
        "r4": result.r4,
        "r3": result.r3,
        "pity_after": result.pity_after,
        "hard_pity": result.hard_pity,
        "guaranteed": result.guaranteed,
        "continued": continued,
        "pity_in": pity_in,
        "guaranteed_in": guaranteed_in,
        "pulls": pulls_view,
        "data_source": "本地模拟跃迁（娱乐）",
        "updated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
        "version": cards.DEFAULT_VERSION,
        "card_kind": "GACHA_SIM",
    }


def _pill_fallback(ctx: dict) -> bytes:
    """Pillow 兜底卡：复用现有 simple_card，不自建浏览器调用。"""
    from ..render import cards

    rows: list[tuple[str, str]] = []
    for p in ctx["pulls"]:
        tag = {"UP": "UP", "歪常驻": "歪", "常驻": "常驻"}.get(p["badge"], "")
        meta = f"{p['item_type']} · {p['rank']}★" + (f" · {tag}" if tag else "")
        rows.append((f"{p['index']}. {p['name']}", meta))
    title = f"{ctx['pool_name']} · {ctx['amount']} 抽"
    return cards.simple_card(title, rows, "本地模拟跃迁，结果仅供娱乐")


def sim_card(result: SimResult, continued: bool = False,
             pity_in: int = 0, guaranteed_in: bool = False) -> bytes | None:
    """模拟抽卡卡；渲染链路全失败时 dispatch 回 Pillow，仍失败返回 None。"""
    from ..render import cards

    ctx = build_context(result, continued=continued, pity_in=pity_in,
                        guaranteed_in=guaranteed_in)
    return cards.dispatch("gacha_sim", ctx, lambda: _pill_fallback(ctx),
                          label="模拟抽卡")


def _amount_label(amount: int) -> str:
    """纯文本抽数标签：1=单抽，10=十连，其余 N 抽（与卡片标题口径一致）。"""
    if amount == 1:
        return "单抽"
    if amount == 10:
        return "十连"
    return f"{amount} 抽"


def format_sim_text(result: SimResult, continued: bool = False,
                    pity_in: int = 0, guaranteed_in: bool = False) -> str:
    """纯文本兜底文案（不出图时 / 测试可读）。"""
    amount_label = _amount_label(len(result.pulls))
    lines = [f"【{result.pool_name} · {amount_label}】"]
    lines.append(f"五星 {result.r5} · 四星 {result.r4} · 三星 {result.r3}")

    golds = [p for p in result.pulls if p.rank == 5]
    if golds:
        g = golds[-1]
        tag = "UP" if g.is_up is True else ("歪常驻" if g.is_up is False else "")
        lines.append(f"本次出金：{g.name}" + (f"（{tag}）" if tag else ""))

    if continued:
        init_state = "大保底" if guaranteed_in else "小保底"
        lines.append(f"接着上一把进度：垫抽 {pity_in} · {init_state}")

    pity_line = f"当前垫抽：{result.pity_after} / {result.hard_pity}"
    if result.guaranteed:
        pity_line += " · 大保底（下次必 UP）"
    lines.append(pity_line)
    # GC-9：软保底递增曲线未建模，差异注脚（B 级社区口径，非官方）
    lines.append("（未模拟软保底递增曲线，长期出金节奏仅供参考；递增细则官方未公开）")
    lines.append("（模拟结果仅供娱乐，不代表真实抽卡概率）")
    return "\n".join(lines)


# ---------- 会话状态（GC-8：延续上一把垫抽 / 保底） ----------

def _state_key(user_id: str) -> str:
    return f"{_STATE_KEY_PREFIX}{user_id}"


def _load_state(store, user_id: str) -> dict:
    """读取上一把模拟状态；缺库 / 损坏时返回空 dict，不阻断命令。"""
    try:
        raw = store.get_setting(_state_key(user_id))
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.debug(f"读取模拟会话状态失败: {e}")
        return {}


def _save_state(store, user_id: str, pool_key: str, pity: int,
                guaranteed: bool) -> None:
    """落库本次模拟结束状态；失败只记日志，不影响本次回复。"""
    try:
        store.set_setting(_state_key(user_id), json.dumps({
            "pool": pool_key, "pity": pity, "guaranteed": bool(guaranteed),
        }, ensure_ascii=False))
    except Exception as e:
        logger.debug(f"写入模拟会话状态失败: {e}")


# ---------- 命令接入 ----------

def _parse_args(args: list[str], content: str):
    """解析卡池 / 抽数 / 垫抽 / 保底；返回 (pool, amount, pity, guaranteed, err)。

    pity / guaranteed 为 None 表示命令未显式指定（由会话状态或默认值兜底）。
    """
    tokens = list(args or [])
    rest = (content or "").strip()
    if rest:
        for pref in ("#", "/", "！", "!"):
            if rest.startswith(pref):
                rest = rest[len(pref):].strip()
                break
        parts = rest.split()
        if parts and parts[0].startswith("星铁"):
            parts = parts[1:]
        tokens.extend(parts)

    pool = "角色"
    amount = 10
    pity: int | None = None
    guaranteed: bool | None = None
    expect_pity = False  # 上一 token 是「垫抽 / 垫」，下一 token 为垫抽数

    for tok in tokens:
        resolved_pool = sim_data.resolve_pool(tok)
        if resolved_pool:
            pool = resolved_pool
            expect_pity = False
            continue

        if tok in ("大保底", "大保", "必up", "必UP"):
            guaranteed = True
            expect_pity = False
            continue
        if tok in ("小保底", "小保"):
            guaranteed = False
            expect_pity = False
            continue

        if expect_pity:
            if tok.isdigit():
                pity = min(int(tok), 89)
                expect_pity = False
                continue
            return "", 10, None, None, f"无法识别参数「{tok}」"

        resolved_pity = sim_data.resolve_pity(tok)
        if resolved_pity is not None:
            pity = resolved_pity
            continue
        if tok in ("垫抽", "垫"):
            expect_pity = True
            continue

        resolved_amount = sim_data.resolve_amount(tok)
        if resolved_amount is not None:
            amount = resolved_amount
            continue
        return "", 10, None, None, f"无法识别参数「{tok}」"

    if expect_pity:
        return "", 10, None, None, "垫抽参数缺少抽数，写法：垫抽 30"
    return pool, amount, pity, guaranteed, None


def _handle_sim(req: Request) -> Result:
    pool_key, amount, pity, guaranteed, err = _parse_args(req.args, req.content)
    if err:
        return Result(
            False,
            f"参数有误：{err}\n"
            "用法：#星铁模拟抽卡 [角色|光锥|常驻] [单抽|十连|N抽] [垫抽N] [大保底|小保底]",
        )

    store = get_store()
    continued = False
    if pity is None and guaranteed is None:
        # 未显式指定保底进度：同池延续上一把会话状态（GC-8）
        state = _load_state(store, req.user_id)
        if state.get("pool") == pool_key:
            pity = int(state.get("pity", 0) or 0)
            guaranteed = bool(state.get("guaranteed", False))
            continued = True
    if pity is None:
        pity = 0
    if guaranteed is None:
        guaranteed = False

    result = run_sim(pool_key, amount, pity=pity, guaranteed=guaranteed)
    _save_state(store, req.user_id, pool_key, result.pity_after, result.guaranteed)

    text = format_sim_text(result, continued=continued, pity_in=pity,
                           guaranteed_in=guaranteed)

    try:
        png = sim_card(result, continued=continued, pity_in=pity,
                       guaranteed_in=guaranteed)
        if png:
            return Result(True, text, media=Media(png=png, name="gacha_sim.png"))
    except Exception as e:  # 渲染失败必须降级纯文本，不静默吞掉
        logger.warn(f"模拟抽卡渲染失败，降级纯文本: {e}")
    return Result(True, text)


register(
    ("星铁模拟抽卡",),
    _handle_sim,
    help_line="#星铁模拟抽卡 [角色|光锥|常驻] [单抽|十连|N抽] [垫抽N] [大保底|小保底] - 模拟跃迁抽卡（娱乐，仅供参考）",
    group="抽卡",
)
