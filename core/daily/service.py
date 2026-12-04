"""
日常业务层：体力阈值提醒配置 + 米游社签到调用

分层：
- 阈值配置读写走 app_setting 键值表；阈值判定为纯逻辑，不联网、可单测。
- 签到复用 ``core.api.client.MhyClient``（DS 签名 / 节流 / 错误映射），
  单次请求、不重试；凭证闸门在命令层用 ``record_gate`` 提前拦截。
"""
import json
from dataclasses import dataclass
from typing import Optional

from ..api.client import MhyClient
from ..api.record import get_note, parse_note
from ..utils.logger import Logger
from ..utils.store import get_store
from . import config

logger = Logger("Daily")


# ---------- 阈值提醒配置 ----------

@dataclass
class ReminderSetting:
    """单个用户的体力阈值提醒配置"""
    enabled: bool = False
    threshold: Optional[int] = None


def _setting_key(qq_id: str) -> str:
    return f"{config.THRESHOLD_KEY_PREFIX}:{qq_id}"


def get_reminder_setting(qq_id: str) -> ReminderSetting:
    """读取提醒配置；无配置或记录损坏时返回默认（关闭）。"""
    raw = get_store().get_setting(_setting_key(qq_id))
    if not raw:
        return ReminderSetting()
    try:
        payload = json.loads(raw)
        return ReminderSetting(
            enabled=bool(payload.get("enabled", False)),
            threshold=payload.get("threshold"),
        )
    except (ValueError, TypeError):
        logger.warn(f"提醒配置记录损坏，按默认关闭处理: qq={qq_id}")
        return ReminderSetting()


def set_threshold(qq_id: str, threshold: int) -> ReminderSetting:
    """开启提醒并写入阈值。"""
    setting = ReminderSetting(enabled=True, threshold=threshold)
    get_store().set_setting(
        _setting_key(qq_id),
        json.dumps({"enabled": True, "threshold": threshold}, ensure_ascii=False),
    )
    return setting


def disable_reminder(qq_id: str) -> None:
    """关闭提醒，保留一条关闭记录便于查状态。"""
    get_store().set_setting(
        _setting_key(qq_id),
        json.dumps({"enabled": False, "threshold": None}, ensure_ascii=False),
    )


def validate_threshold(text: str) -> tuple[Optional[int], str]:
    """
    解析阈值文本。返回 ``(阈值, 错误文案)``；非法时阈值为 None。
    纯函数，不触碰存储。
    """
    try:
        value = int(str(text).strip())
    except (ValueError, TypeError):
        return None, "阈值需要是整数，例如 #星铁体力推送 180"
    if value < config.THRESHOLD_MIN or value > config.THRESHOLD_MAX:
        return None, (
            f"阈值需在 {config.THRESHOLD_MIN}~{config.THRESHOLD_MAX} 之间"
            "（开拓力上限为 300）"
        )
    return value, ""


# ---------- 阈值判定（纯逻辑）----------

@dataclass
class ThresholdCheck:
    reached: bool
    current: int
    max_stamina: int
    threshold: Optional[int]
    message: str = ""


def evaluate_threshold(current: int, max_stamina: int,
                       threshold: Optional[int]) -> ThresholdCheck:
    """
    判断当前开拓力是否达到提醒阈值。阈值为 None（未开启）时不提醒。
    纯函数：不联网、不读库，便于离线单测覆盖边界。
    """
    if threshold is None:
        return ThresholdCheck(False, current, max_stamina, None)
    reached = current >= threshold
    if reached:
        message = (
            f"开拓力已到 {current}/{max_stamina}，达到提醒阈值 {threshold}，记得及时消耗"
        )
    else:
        message = (
            f"开拓力 {current}/{max_stamina}，距离阈值 {threshold} 还差 {threshold - current}"
        )
    return ThresholdCheck(reached, current, max_stamina, threshold, message)


# ---------- 签到 / 便笺接口调用 ----------

def fetch_note(client: MhyClient, uid: str, region: str):
    """拉取实时便笺并解析为 NoteData（复用 record 既有封装）。"""
    return parse_note(get_note(client, uid, region))


def sign_in(client: MhyClient, uid: str, region: str) -> dict:
    """
    触发一次米游社每日签到。

    单次请求：失败抛出 ``MhyApiError`` 由命令层转文案，本函数内部不做重试循环。
    请求体同时带 ``uid`` 与 ``game_uid`` 字段以兼容不同时期的网关口径；
    字段名最终以完整体验凭证真机正向样本复核为准（见交付回报未决问题）。
    """
    body = {
        "act_id": config.SIGN_ACT_ID,
        "uid": uid,
        "game_uid": uid,
        "region": region,
    }
    return client.post(config.URL_SIGN_DO, body=body)
