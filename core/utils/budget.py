"""
单条命令的端到端预算（0.3.0 约定 3.5 节）。

roost 在 15s 后释放 pending，迟到的 reply 会因 seq 失效被静默丢弃；
内部预算收紧到 13.5s，留给渲染 / 上传 / 发送余量。

用法：
    from core.utils import budget
    budget.begin()              # main.py 每条消息进入时调用
    left = budget.remaining()   # 收窄下游 HTTP / 渲染超时
    if budget.overspent(): ...

线程语义：本模块按「单条消息串行处理」设计，状态是进程内单值；
roost 外部插件每条消息在同一事件循环里顺序处理，不需要按消息隔离。
"""
import time
from typing import Optional

COMMAND_BUDGET = 13.5

_start: Optional[float] = None
_total: float = COMMAND_BUDGET


def begin(total: float = COMMAND_BUDGET) -> None:
    """开启一条新命令的预算计时。main.py 在分发前调用。"""
    global _start, _total
    _start = time.monotonic()
    _total = float(total)


def remaining() -> float:
    """
    距预算耗尽还剩多少秒（下限 0）。
    未调过 begin() 时返回 COMMAND_BUDGET，避免下游拿不到兜底值。
    """
    if _start is None:
        return COMMAND_BUDGET
    left = _total - (time.monotonic() - _start)
    return left if left > 0 else 0.0


def deadline() -> float:
    """预算截止时刻（time.monotonic() 基准）；未 begin 时按 COMMAND_BUDGET 推算。"""
    if _start is None:
        return time.monotonic() + COMMAND_BUDGET
    return _start + _total


def overspent() -> bool:
    """预算是否已耗尽（remaining() <= 0）。"""
    return remaining() <= 0
