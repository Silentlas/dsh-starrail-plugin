"""
抽卡链路区服（region）/ 业务标识（game_biz）规范化。

背景（P2-5 / 0.4.4 §6.3 #20）：
- 国服抽卡链接缺省走 ``prod_gf_cn`` / ``hkrpg_cn``；国际服链接会在 query 里自带
  region / game_biz，解析后应原样透传给拉取接口。
- 离线环境没有国际服账号：国际服分服 region 的完整取值表、国际服拉取端点 host
  均「待真机」样本复核。本模块只做取值规范化与非法兜底，不臆造未核实的枚举。

取值口径：
- 国服：``prod_gf_cn`` / ``hkrpg_cn``（既有真机链路默认值）。
- 国际服 game_biz：``hkrpg_global``（社区公开约定；本项目待真机样本复核）。
- 国际服分服 region：未拿到本地真机样本，不在此锁死枚举；格式合法但未收录的
  取值保留透传，待真机补录白名单后再收紧。
"""
import re

from . import config as gconfig
from ..utils.logger import Logger

logger = Logger("GachaRegion")

# 已收录的合法 game_biz；国服为真机默认，国际服取值待真机复核
KNOWN_GAME_BIZ = {gconfig.DEFAULT_GAME_BIZ, "hkrpg_global"}
# 已收录的合法 region；国服为真机默认，国际服分服取值待真机补录
KNOWN_REGIONS = {gconfig.DEFAULT_REGION, "prod_gf_global"}

# 空值 / 占位标识：链接解析或历史数据里可能出现的无意义取值
_PLACEHOLDER_TOKENS = {"", "null", "none", "undefined", "-", "nan", "nil"}

# 合法取值字符集：小写字母 / 数字 / 下划线，长度 3~32
_VALUE_RE = re.compile(r"^[a-z0-9_]{3,32}$")


def _normalize_one(value: str, known: set[str], default: str, kind: str) -> str:
    """
    规范化单个取值：
      1. 空 / 占位标识 -> 国服默认；
      2. 字符集非法 -> 国服默认（兜底，不把脏值发给接口）；
      3. 已收录取值 -> 小写化后透传；
      4. 未收录但格式合法 -> 保留透传（多为待补录的国际服分服取值），记调试日志。
    """
    val = (value or "").strip().lower()
    if val in _PLACEHOLDER_TOKENS:
        return default
    if not _VALUE_RE.match(val):
        logger.warn(f"{kind} 取值格式非法，回落国服默认: head={(value or '')[:12]!r}")
        return default
    if val in known:
        return val
    logger.debug(f"{kind} 取值未收录（格式合法，保留透传）: {val}")
    return val


def resolve_region_game_biz(region: str, game_biz: str) -> tuple[str, str]:
    """
    规范化链接解析出的 region / game_biz，返回 (region, game_biz)。

    - 缺省（空串 / 占位标识）回落国服默认 ``prod_gf_cn`` / ``hkrpg_cn``；
    - 非法字符兜底国服默认；
    - 合法取值透传，不在此改写。
    """
    return (
        _normalize_one(region, KNOWN_REGIONS, gconfig.DEFAULT_REGION, "region"),
        _normalize_one(game_biz, KNOWN_GAME_BIZ, gconfig.DEFAULT_GAME_BIZ, "game_biz"),
    )
