"""
遗器评分算法（纯函数，可单测）

输入：mihomo 拉到的原始遗器数据，由 T3 的 model.py 映射成这里的 Relic / SubAffix。
输出：每件遗器的 0~100 分、有效副词条数、主词条是否正确。

注意：
- 本模块不含任何写死角色名的 if 分支，所有差异化都走权重表
- 权重表唯一可调位置在 data/relic_weights.json
- 基准值/达标线是经验值，待用实测数据校准
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

logger = logging.getLogger("relic_score")

# ---- 常量 ----

_SLOT_CN = {
    "HEAD": "头",
    "HANDS": "手",
    "CHEST": "躯",
    "BOOT": "脚",
    "SPHERE": "球",
    "ROPE": "绳",
}

# 兜底命途（权重表查不到时用）
_FALLBACK_PATH = "毁灭"

# 权重表文件路径
_WEIGHTS_PATH = Path(__file__).parent / "data" / "relic_weights.json"


# ---- 输入数据结构（T3 model.py 映射过来即可，字段名保持一致）----

@dataclass
class SubAffix:
    """副词条。value 单位与 affix_step 对齐：
    - 百分比类（crit_rate/atk_pct...）用百分点数值，如 5.832 表示 5.832%
    - 固定值类（atk/hp/def/speed）用游戏内数值
    """
    key: str
    value: float


@dataclass
class Relic:
    """一件遗器"""
    slot: str               # HEAD / HANDS / CHEST / BOOT / SPHERE / ROPE
    main_key: str           # 主词条 internal key
    main_value: float       # 主词条数值（单位同上）
    sub_affixes: list[SubAffix] = field(default_factory=list)
    set_name: str = ""
    level: int = 15

    @property
    def slot_cn(self) -> str:
        return _SLOT_CN.get(self.slot, self.slot)


# ---- 输出数据结构 ----

@dataclass
class RelicScore:
    """单件遗器评分结果"""
    slot: str
    slot_cn: str
    set_name: str
    level: int
    score: float                    # 0~100
    valid_count: int                # 有效副词条数（weight >= 0.7）
    valid_keys: list[str]           # 有效副词条 key 列表
    main_ok: bool                   # 主词条是否在推荐列表内
    main_key: str
    sub_detail: list[tuple[str, float, float]]  # (key, value, weighted_rolls)


# ---- 权重加载 ----

@lru_cache(maxsize=1)
def _load_weights() -> dict:
    with open(_WEIGHTS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _path_weights(path: str) -> dict:
    """取命途权重，查不到用兜底命途并 warn 一次"""
    w = _load_weights()["paths"]
    if path in w:
        return w[path]
    logger.warning("权重表缺少命途「%s」，走兜底「%s」", path, _FALLBACK_PATH)
    return w[_FALLBACK_PATH]


def _effective_weight(field: str, path: str, element: str) -> float:
    """综合权重：命途权重 × 元素微调（元素只影响 dmg_boost）"""
    pw = _path_weights(path)
    base = pw.get(field, 0.0)
    # 元素级覆盖
    elem_table = _load_weights().get("elements", {})
    if element in elem_table and field in elem_table[element]:
        return elem_table[element][field]
    return base


def _affix_step() -> dict:
    return _load_weights()["affix_step"]


def _slot_max() -> dict:
    return _load_weights()["slot_max"]


def _recommended_main() -> dict:
    return _load_weights()["recommended_main"]


# ---- 核心评分 ----

def score_one(relic: Relic, path: str, element: str) -> RelicScore:
    """
    给单件遗器打分。
    公式：
      单条副词条贡献 = weight[field] × (value / affix_step[field])
      单件得分 = Σ贡献 / 部位满分 × 100
      有效副词条数 = weight[field] >= 0.7 的条数
    """
    steps = _affix_step()
    slot_max = _slot_max()
    rec_main = _recommended_main()

    weighted_sum = 0.0
    valid_keys: list[str] = []
    sub_detail: list[tuple[str, float, float]] = []

    for sa in relic.sub_affixes:
        step = steps.get(sa.key, 0.0)
        if step <= 0:
            # 未登记的词条（如能量恢复/盾量）不计分
            rolls = 0.0
        else:
            rolls = sa.value / step
        weight = _effective_weight(sa.key, path, element)
        contribution = weight * rolls
        weighted_sum += contribution
        sub_detail.append((sa.key, sa.value, contribution))
        if weight >= 0.7:
            valid_keys.append(sa.key)

    max_score = slot_max.get(relic.slot, 9.0)
    score = round(weighted_sum / max_score * 100, 1) if max_score > 0 else 0.0

    # 主词条判定与计分（CHR-04 修复）：
    # 命中推荐主词条给固定加成，未命中打折；保证「换主词条分数必变」
    main_recs = rec_main.get(relic.slot, [])
    main_bonus = 0.0
    if main_recs:
        main_ok = relic.main_key in main_recs
        # 命中 +15 分，未命中 -10 分（头/手主词条固定，走这里 main_recs 为空不加减）
        main_bonus = 15.0 if main_ok else -10.0
    else:
        # 头/手/球/绳没有推荐列表时，不判（主词条由部位决定或不做强判定）
        main_ok = True

    score = round(score + main_bonus, 1)
    # 封顶 0~100
    score = max(0.0, min(score, 100.0))

    return RelicScore(
        slot=relic.slot,
        slot_cn=relic.slot_cn,
        set_name=relic.set_name,
        level=relic.level,
        score=score,
        valid_count=len(valid_keys),
        valid_keys=valid_keys,
        main_ok=main_ok,
        main_key=relic.main_key,
        sub_detail=sub_detail,
    )


def score_relics(relics: list[Relic], path: str, element: str) -> list[RelicScore]:
    """给整套遗器打分，按部位固定顺序输出"""
    order = ["HEAD", "HANDS", "CHEST", "BOOT", "SPHERE", "ROPE"]
    by_slot = {r.slot: r for r in relics}
    out: list[RelicScore] = []
    for slot in order:
        if slot in by_slot:
            out.append(score_one(by_slot[slot], path, element))
    return out


def average_score(scores: list[RelicScore]) -> float:
    """整套均分，保留 1 位小数"""
    if not scores:
        return 0.0
    return round(sum(s.score for s in scores) / len(scores), 1)


# ---- 套装校验（数量级）----

@dataclass
class SetCheck:
    set_name: str
    count: int
    verdict: str   # "4件有效" / "2+2可用" / "件数不足"


def check_sets(relics: list[Relic]) -> list[SetCheck]:
    """
    只做数量校验：
    - 同套 >=4 → 4件有效
    - 同套 ==2 → 2件（可能凑 2+2）
    - <2 → 件数不足
    """
    counts: dict[str, int] = {}
    for r in relics:
        if r.set_name:
            counts[r.set_name] = counts.get(r.set_name, 0) + 1
    out: list[SetCheck] = []
    for name, cnt in sorted(counts.items(), key=lambda x: -x[1]):
        if cnt >= 4:
            verdict = "4件有效"
        elif cnt == 2:
            verdict = "2件（凑2+2）"
        else:
            verdict = f"{cnt}件"
        out.append(SetCheck(set_name=name, count=cnt, verdict=verdict))
    return out
