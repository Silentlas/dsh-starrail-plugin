"""
抽卡统计：纯函数，输入记录列表，输出每池统计结果。

记录字段约定（与接口/落库一致）：
  gacha_type / item_name / item_type / rank_type / gacha_time
"""
from dataclasses import dataclass, field

from . import config as gconfig


@dataclass
class PoolStats:
    pool: str
    gacha_type: str = ""
    total: int = 0
    rank5: int = 0
    rank4: int = 0
    avg_rank5: float = 0.0       # 总抽数 / 五星数（含垫抽）
    current_pity: int = 0         # 距上次五星的抽数（最后一条即五星时为 0）
    hard_pity: int = 90
    luck: str = "正常"
    sample_short: bool = False    # GC-5：样本量不足，不打欧/非标签
    win_up: int = 0              # UP 判定胜（角色池 50/50 胜 + 大保底必中）
    lose_up: int = 0             # UP 判定负（歪常驻）
    guaranteed: bool = False      # 当前是否大保底（下次必 UP）
    rank5_names: list[str] = field(default_factory=list)


def _is_standard_r5(item_name: str, item_type: str) -> bool:
    if item_type == "光锥":
        return item_name in gconfig.STANDARD_R5_LIGHTCONES
    return item_name in gconfig.STANDARD_R5_ROLES


def analyze(records: list[dict]) -> list[PoolStats]:
    """
    按 gacha_type 分组统计。
    records 不必预先排序：内部按 gacha_time 升序处理。
    大保底状态机（GAC-05）：
      - 初始 guaranteed=False（小保底）
      - 抽到常驻（歪）：lose_up += 1，guaranteed=True（下次大保底）
      - 抽到非常驻（UP）：win_up += 1；guaranteed 无论原值都重置为 False
    """
    buckets: dict[str, list[dict]] = {}
    for r in records:
        gt = str(r.get("gacha_type", ""))
        buckets.setdefault(gt, []).append(r)

    result: list[PoolStats] = []
    for gt, items in buckets.items():
        pool_name = gconfig.POOL_NAMES.get(gt, f"未知池({gt})")
        items_sorted = sorted(
            items,
            key=lambda x: (x.get("gacha_time", ""), x.get("id", "")),
        )

        ps = PoolStats(pool=pool_name)
        ps.gacha_type = gt
        ps.hard_pity = gconfig.HARD_PITY.get(pool_name, 90)

        last_r5_idx = -1
        r5_intervals: list[int] = []
        guaranteed = False  # 大保底状态机

        for idx, it in enumerate(items_sorted):
            ps.total += 1
            rank = str(it.get("rank_type", ""))
            name = it.get("item_name", "") or "?"
            i_type = it.get("item_type", "")

            if rank == "5":
                ps.rank5 += 1
                ps.rank5_names.append(name)
                if last_r5_idx >= 0:
                    r5_intervals.append(idx - last_r5_idx)
                last_r5_idx = idx

                # UP 判定（角色池 50/50，光锥池 75/25，文案区分）
                if pool_name in gconfig.POOLS_WITH_UP_JUDGE:
                    if _is_standard_r5(name, i_type):
                        # 歪常驻：小保底失败，下次大保底
                        ps.lose_up += 1
                        guaranteed = True
                    else:
                        # 抽到 UP：无论是否大保底都算胜，状态重置为小保底
                        ps.win_up += 1
                        guaranteed = False
            elif rank == "4":
                ps.rank4 += 1

        ps.guaranteed = guaranteed

        # 当前垫抽
        if last_r5_idx >= 0:
            ps.current_pity = (len(items_sorted) - 1) - last_r5_idx
        else:
            ps.current_pity = len(items_sorted)

        # 平均出金
        if ps.rank5 > 0:
            if r5_intervals:
                ps.avg_rank5 = round(sum(r5_intervals) / len(r5_intervals), 1)
            else:
                ps.avg_rank5 = float(ps.total)

        # GC-5 样本量门槛：五星数 / 总抽数不足时不打欧/非标签，避免小样本误判
        ps.sample_short = (
            ps.rank5 < gconfig.LUCK_MIN_R5 or ps.total < gconfig.LUCK_MIN_TOTAL
        )
        if ps.sample_short:
            ps.luck = "样本不足"
        elif ps.avg_rank5 > 0:
            if ps.avg_rank5 <= gconfig.LUCK_GREAT:
                ps.luck = "欧"
            elif ps.avg_rank5 <= gconfig.LUCK_NORMAL:
                ps.luck = "正常"
            else:
                ps.luck = "非"

        result.append(ps)

    order = {name: i for i, name in enumerate(gconfig.POOL_NAMES.values())}
    result.sort(key=lambda p: order.get(p.pool, 999))
    return result


def format_stats(stats_list: list[PoolStats], compact: bool = False) -> str:
    """把统计结果拼成 QQ 可读文本（不用 markdown 表格）。

    ``compact=True`` 用于群聊隐私降级：不列出具体出货角色名，也不展示
    50/50、75/25 的胜负计数；其余总抽数 / 五星数 / 垫抽 / 运气分档保留。
    """
    if not stats_list:
        return "还没有抽卡数据，请先粘贴米游社抽卡记录链接（#星铁抽卡 <链接>）"

    lines: list[str] = []
    total_all = 0
    r5_all = 0
    for ps in stats_list:
        if ps.total == 0:
            continue
        total_all += ps.total
        r5_all += ps.rank5
        lines.append(f"【{ps.pool}】")
        lines.append(f"  总抽数: {ps.total}")
        lines.append(
            f"  五星: {ps.rank5} 个"
            + (f"（平均 {ps.avg_rank5} 抽/金）" if ps.avg_rank5 > 0 else "")
        )
        lines.append(f"  四星: {ps.rank4} 个")
        lines.append(f"  当前垫抽: {ps.current_pity} / {ps.hard_pity}")

        # UP 判定文案按池区分（GAC-06）：角色池 50/50，光锥池 75/25；
        # 群聊精简口径不暴露胜负计数
        if not compact:
            if ps.pool in gconfig.ROLE_POOLS_5050 and (ps.win_up + ps.lose_up) > 0:
                lines.append(f"  50/50: 胜 {ps.win_up}  负 {ps.lose_up}")
            elif ps.pool in gconfig.LC_POOLS_7525 and (ps.win_up + ps.lose_up) > 0:
                lines.append(f"  75/25: 胜 {ps.win_up}  负 {ps.lose_up}")

        # 大保底状态（小保底口径按池区分）；群聊精简口径不展开赔率说明
        if ps.pool in gconfig.POOLS_WITH_UP_JUDGE:
            if ps.guaranteed:
                lines.append("  状态: ⚠️ 当前为大保底（下次五星必 UP）")
            elif ps.rank5 > 0:
                if compact:
                    lines.append("  状态: 小保底")
                elif ps.pool in gconfig.ROLE_POOLS_5050:
                    lines.append("  状态: 小保底（下次五星 50/50）")
                elif ps.pool in gconfig.LC_POOLS_7525:
                    lines.append("  状态: 小保底（下次五星 75/25）")

        if ps.sample_short:
            lines.append("  运气: 样本量不足，仅供参考")
        elif ps.avg_rank5 > 0:
            lines.append(f"  运气: {ps.luck}（经验分档，非官方概率）")
        if ps.gacha_type in gconfig.LINKAGE_GACHA_TYPES:
            lines.append("  注：联动跃迁类型暂未收录进现行标准枚举，记录已保留，待标准更新")
        # 群聊精简口径不列出具体出货角色名
        if not compact and ps.rank5_names:
            show = "、".join(ps.rank5_names[-5:])
            lines.append(f"  近期五星: {show}")
        lines.append("")

    lines.append(f"== 合计: {total_all} 抽 / {r5_all} 个五星 ==")
    return "\n".join(lines).rstrip()
