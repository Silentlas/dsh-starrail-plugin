"""
养成材料计算器（P1-9）离线数据路径。

现状口径（诚实披露，不臆造）：
- StarRailRes cn 角色索引只含角色名 / 星级 / 命途 / 属性 / 技能与行迹 ID，
  **不含突破 / 行迹掉落材料条目**；米游社 wiki 材料表需联网解析，本轮未接入。
- 因此本模块先落地：角色事实查询路径 + 离线夹具槽位 + 空态「材料数据待补」。
  材料条目表 ``_MATERIALS_FIXTURE`` 结构已就位，后续索引 / wiki 可取数后按角色回填，
  不在缺依据时生成材料名与数量。

夹具 schema（供后续回填，当前为空）::

    {
      "角色名": {
        "ascension": [{"name": "材料名", "count": 数量}],   # 突破材料
        "traces":    [{"name": "材料名", "count": 数量}],   # 行迹材料
      }
    }
"""
from __future__ import annotations

from . import data

# 角色等级上限（游戏内角色等级 1–80）
LEVEL_MIN = 1
LEVEL_MAX = 80

MATERIAL_PENDING = "材料数据待补"

# 离线材料夹具：当前无取得可溯源依据的条目，保持空表；结构见模块 docstring。
_MATERIALS_FIXTURE: dict[str, dict] = {}


def parse_args(args: list[str]) -> tuple[str, int | None, str | None]:
    """解析命令参数：末尾可带目标等级，其余拼接为角色名。

    返回 ``(name, target_level, error)``；error 非空表示参数非法。
    """
    tokens = [str(a).strip() for a in (args or []) if str(a).strip()]
    if not tokens:
        return "", None, "缺参"

    target_level: int | None = None
    if tokens[-1].isdigit():
        raw = tokens.pop()
        target_level = int(raw)
        if not (LEVEL_MIN <= target_level <= LEVEL_MAX):
            return "", None, f"等级需在 {LEVEL_MIN}–{LEVEL_MAX} 之间"

    name = " ".join(tokens).strip()
    if not name:
        return "", None, "缺参"
    return name, target_level, None


def _rarity_label(rarity) -> str:
    try:
        r = int(rarity)
    except (TypeError, ValueError):
        return "—"
    if r <= 0:
        return "—"
    return "★" * r + "☆" * max(0, 5 - r)


def build_plan(name: str, target_level: int | None) -> dict:
    """组装养成材料计划；材料不可得时各段为空态，不生成条目。

    返回字段：
      name / target_level / fact(索引事实 dict 或 None) /
      ascension(材料段) / traces(材料段) / available(bool)。
    """
    fact = data.roster_facts(name)
    fixture = _MATERIALS_FIXTURE.get(name)

    ascension: list[dict] = []
    traces: list[dict] = []
    if fixture:
        ascension = list(fixture.get("ascension") or [])
        traces = list(fixture.get("traces") or [])

    available = bool(ascension or traces)
    return {
        "name": name,
        "target_level": target_level,
        "fact": fact,
        "ascension": ascension,
        "traces": traces,
        "available": available,
        "pending_label": MATERIAL_PENDING,
    }


def plan_text(plan: dict) -> str:
    """纯文本结果编排；无材料条目时给空态说明与下一步命令。"""
    fact = plan.get("fact")
    lines = [f"【养成材料 · {plan['name']}】（索引事实；材料清单待补）"]

    if fact:
        rarity = _rarity_label(fact.get("rarity"))
        lines.append(f"档案：{rarity} · {fact.get('path') or '—'} · "
                     f"{fact.get('element') or '—'}")
    else:
        lines.append("档案：索引名册暂未收录该角色，事实信息以游戏内为准")

    if plan.get("target_level"):
        lines.append(f"目标等级：{plan['target_level']}")
    else:
        lines.append(f"目标等级：未指定（参考上限 {LEVEL_MAX}）")

    if plan["available"]:
        lines.append("突破材料：" + "；".join(
            f"{m['name']}×{m['count']}" for m in plan["ascension"]))
        lines.append("行迹材料：" + "；".join(
            f"{m['name']}×{m['count']}" for m in plan["traces"]))
    else:
        lines.append(f"突破材料：{MATERIAL_PENDING}")
        lines.append(f"行迹材料：{MATERIAL_PENDING}")
        lines.append("说明：离线库暂未收录逐角色突破 / 行迹掉落材料，"
                     "后续接入 StarRailRes 索引或米游社 wiki 后回填，本清单不臆造数量。")
    return "\n".join(lines)
