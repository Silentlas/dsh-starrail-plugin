"""星琼预估命令：离线社区口径估算；抽数折算纯本地计算，不联网。"""
from typing import Optional

from ..registry import Request, Result, register
from ..utils.logger import Logger
from ..utils.store import get_store
from .estimate import build_estimate, format_estimate

logger = Logger("EconomyCmd")

# 本地记录的当前星琼存量落库键（app_setting，按用户隔离）。
# 插件不同步游戏内实时余额；只有本地已记录过存量时才参与保底差额对比，
# 读不到记录则只折算抽数，不臆造余额。
_JADE_BALANCE_KEY = "sr_jade_balance"


def _load_stored_jade(qq_id: str) -> Optional[int]:
    """读取本地记录的星琼存量；无记录 / 损坏 / 负数时返回 None（降级）。"""
    try:
        raw = get_store().get_setting(f"{_JADE_BALANCE_KEY}:{qq_id}")
    except Exception as e:  # noqa: BLE001
        logger.debug(f"读取本地星琼存量失败，按无存量处理: {e}")
        return None
    if raw is None:
        return None
    try:
        value = int(str(raw).strip())
    except (ValueError, TypeError):
        return None
    return value if value >= 0 else None


def _handle_estimate(req: Request) -> Result:
    """#星铁星琼预估 [本版本剩余天数]"""
    days_left: Optional[int] = None
    if req.args:
        raw = str(req.args[0]).strip()
        try:
            days_left = int(raw)
            if days_left < 0:
                raise ValueError
        except (ValueError, TypeError):
            return Result(
                False,
                "剩余天数需要是非负整数，例如 #星铁星琼预估 12；"
                "不带参数则只看下一整版本预估",
            )

    stored_jade = _load_stored_jade(req.user_id)
    result = build_estimate(days_left)
    return Result(True, format_estimate(result, stored_jade))


register(
    ("星铁星琼预估", "星琼预估", "星铁星琼估算"),
    _handle_estimate,
    help_line="#星铁星琼预估 [剩余天数] - 本期剩余/下一版本可获取星琼估算（社区口径，仅供参考）",
    group="其它",
)
