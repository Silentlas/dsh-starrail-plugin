"""
Enka.Network 公开源适配器（P1-7 练度源冗余）。

边界与现状：
- Enka 接口可达（2026-11-30 本机复测 HTTP 200），但返回的角色 / 光锥 / 遗器
  全是数字 ID（avatarId / tid / mainAffixId ...），需要整套游戏数据表才能转成
  中文名；本项目当前不内嵌 gamedata，因此适配器只提取**不依赖转译**的玩家层
  元信息（昵称 / 等级 / 均衡等级 / 收藏计数），角色明细留空并标注未就绪。
- 本模块不臆造角色数据：明细为空时由调用方按空态 / 降级口径处理，不补名字。
- 离线单测用 ``scripts/fixtures/enka_hsr_sample.json`` 这类结构样本驱动，不打网络。
"""
import http.client
import ssl

import requests

from ..utils import http as http_layer
from ..utils.logger import Logger
from .config import BROWSER_UA, REQUEST_TIMEOUT
from .errors import MihomoError

logger = Logger("Character.Enka")

# 角色明细是否可转译为内部 Profile。补齐 gamedata 转译表后置 True。
READY = False

# 明细不可用时的内部原因（进日志与降级判定，不直接拼用户文案）
_NOT_READY_REASON = (
    "角色/光锥/遗器为数字 ID，缺少数据表转译，明细暂不可用"
)


def build_envelope(detail: dict, raw: dict | None = None) -> dict:
    """把 Enka ``detailInfo`` 规整成统一信封（玩家层元信息 + 空角色明细）。

    不做 ID → 中文名转译；``characters`` 恒为空列表，``_enka_ready`` 标未就绪。
    """
    record = detail.get("recordInfo") or {}
    player = {
        "uid": str(detail.get("uid", "") or ""),
        "nickname": str(detail.get("nickname", "") or ""),
        "level": int(detail.get("level", 0) or 0),
        "world_level": int(detail.get("worldLevel", 0) or 0),
        "signature": str(detail.get("signature", "") or ""),
        "avatar_count": int(record.get("avatarCount", 0) or 0),
        "light_cone_count": int(record.get("equipmentCount", 0) or 0),
        "relic_count": int(record.get("relicCount", 0) or 0),
        "achievement_count": int(record.get("achievementCount", 0) or 0),
    }
    return {
        "source": "enka",
        "player": player,
        "characters": [],
        "_enka_ready": READY,
        "_enka_reason": _NOT_READY_REASON,
        "_enka_raw": raw or {"detailInfo": detail},
    }


def fetch_enka(uid: str, url_template: str) -> dict:
    """从 Enka 拉取原始响应并规整为信封；结构不可用抛 :class:`MihomoError`。"""
    url = url_template.format(uid=uid)
    headers = {
        "User-Agent": BROWSER_UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://enka.network/",
    }
    try:
        resp = http_layer.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
    except requests.Timeout:
        raise MihomoError("Enka 公开源响应超时")
    except (requests.ConnectionError, ssl.SSLError,
            http.client.RemoteDisconnected):
        raise MihomoError("Enka 公开源网络连接失败")
    except requests.RequestException as e:
        logger.warn(f"Enka 公开源请求异常: {type(e).__name__}")
        raise MihomoError("Enka 公开源请求异常")

    status = resp.status_code
    if status in (404, 400):
        raise MihomoError(
            "未找到该 UID 的公开角色展示。\n"
            "请确认：1) UID 是否正确；2) 该账号在米游社「我的角色-角色展示」里放了至少 1 个角色。",
            code=status,
        )
    if status == 429:
        raise MihomoError("第三方接口限流了，请 1 分钟后再试", code=status)
    if status != 200:
        logger.warn(f"Enka 公开源返回非 200: status={status} uid={uid}")
        raise MihomoError(f"Enka 公开源返回异常（HTTP {status}）", code=status)

    try:
        data = resp.json()
    except ValueError:
        raise MihomoError("Enka 公开源返回了无法解析的内容")

    detail = data.get("detailInfo")
    if not isinstance(detail, dict):
        raise MihomoError("Enka 公开源返回数据结构异常")
    return build_envelope(detail, raw=data)
