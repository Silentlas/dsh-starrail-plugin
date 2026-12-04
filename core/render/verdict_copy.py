# -*- coding: utf-8 -*-
"""
评分口径文案（WP-C / P2.12）

本模块只输出「词条量化 + 评分解释」口径的用户可见文案，供竖版/横版模板与
``cards.py`` 组装 context 的 ``verdict_note`` 字段时引用。

口径依据（不许凭印象写，改动时对照源码）：
- 单件评分：``core/character/relic_score.py::score_one``
  每条副词条贡献 = 命途权重 ×（数值 / 五星单次成长基准跳数）；加权和 ÷ 部位
  满分（``slot_max``，六部位统一 9.0）×100；主词条命中推荐列表 +15、未命中
  -10（头/手主词条固定，不判）；最终 0~100 封顶。
- 有效词条：同函数内 ``weight >= 0.7`` 的条数。
- 整套均分：``relic_score.py::average_score``，六件单件得分算术平均，保留 1 位
  小数；无遗器时返回 0.0。
- 单件档位：``core/render/cards.py::_GRADE_BANDS`` / ``grade_letter``，
  ≥80 记 S、≥65 记 A、≥50 记 B、其余 C；``None`` 不画色块。
- 权重表：``core/character/data/relic_weights.json``（命途权重 × 元素微调，
  基准跳数 ``affix_step``），均为经验值，待用实测数据校准。

红线：本模块不含伤害引擎，不产出、不暗示任何预计伤害数值；多语言本轮不做。
"""
from __future__ import annotations

from typing import Optional

# 单件档位阈值（与 cards.py::_GRADE_BANDS 对齐；改阈值必须两处同步）
SCORE_S: float = 80.0
SCORE_A: float = 65.0
SCORE_B: float = 50.0

#: 伤害引擎立项说明（卡面/文案引用；明确本轮不做伤害测算）
DAMAGE_ENGINE_NOTE: str = (
    "本评分只衡量遗器词条的配比与打磨程度，不计算实战伤害；"
    "伤害测算（乘区、行动轴、buff 覆盖等）单独立项，本轮不出任何预计伤害数值。"
)

#: 多语言本轮不做的声明
MULTILINGUAL_NOTE: str = "本轮卡面与文案仅提供中文，多语言适配暂不做。"


def _band(score: float) -> str:
    if score >= SCORE_S:
        return "upstream"
    if score >= SCORE_A:
        return "good"
    if score >= SCORE_B:
        return "fair"
    return "low"


def tier_note(avg_score: Optional[float]) -> str:
    """
    评分口径「一句人话」：按整套均分档位给一句结论。

    ``avg_score`` 为 ``None``（未取到评分）与 0.0（有遗器但得分很低）区分处理；
    非数值容错按 ``None`` 处理，不抛异常。
    """
    if avg_score is None:
        return "暂未取到遗器评分，先看面板属性与装备。"
    try:
        score = float(avg_score)
    except (TypeError, ValueError):
        return "暂未取到遗器评分，先看面板属性与装备。"

    avg_text = f"{score:.1f}".rstrip("0").rstrip(".")
    band = _band(score)
    if band == "upstream":
        return f"遗器均分 {avg_text}，整体属上游水平，有效词条配比优秀。"
    if band == "good":
        return f"遗器均分 {avg_text}，整体良好，个别部位还有刷取空间。"
    if band == "fair":
        return f"遗器均分 {avg_text}，中规中矩，可优先替换评分最低的部位。"
    return f"遗器均分 {avg_text}，打磨不足，建议优先更换低分部位。"


def score_method_note() -> str:
    """
    可展开的短解释（2~3 行）：均分怎么来、哪些词条算、按什么权重。
    模板/消息里作为 ``tier_note`` 的补充说明展示。
    """
    return (
        "均分 = 六件遗器单件得分的算术平均。单件按命途权重给每条副词条加权，"
        "对照五星单次成长基准换算跳数，再按部位满分归一；主词条命中推荐另作加减。"
        "命途权重、元素微调、成长基准跳数与推荐主词条均为经验值（C 推断），"
        "待用实测数据校准。"
    )


def panel_threshold_note() -> str:
    """
    LS-15：区分两套容易混的阈值口径。

    - 面板达标线（优 / 良 / 一般 / 偏低）：对照面板属性的经验基准，非官方标准；
    - 单件遗器档位线（S / A / B / C）：只看单件词条打磨程度，与面板达标线无关。
    """
    return (
        "两套口径勿混：S/A/B/C 是单件遗器词条打磨档位；"
        "优/良/一般/偏低是面板属性对照经验基准的评价，基准为经验参考、非官方标准。"
    )


def grade_bands_note() -> str:
    """单件 S/A/B/C 分档阈值一句说明（与 cards.py 阈值一致）。"""
    return (
        f"单件档位：≥{SCORE_S:.0f} 为 S，≥{SCORE_A:.0f} 为 A，"
        f"≥{SCORE_B:.0f} 为 B，其余为 C；未评分不标色块。"
    )
