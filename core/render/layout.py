"""渲染版面配置（0.4.0 契约 §5）：portrait | landscape。

读取优先级：
  1. app_setting 键 ``render.layout``（插件持久化配置）
  2. 环境变量 ``STARRAIL_RENDER_LAYOUT``（本地调试 / 临时覆盖）
  3. 默认 ``portrait``（竖版不改动现有行为）

本模块只做纯配置解析：不发网络请求、不碰凭证、不写库；
store 尚未初始化 / 读取失败时容错回落，绝不让渲染链路炸在配置读取上。
"""
from __future__ import annotations

import os

from ..utils.logger import Logger

logger = Logger("Render.Layout")

VALID_LAYOUTS = ("portrait", "landscape")
DEFAULT_LAYOUT = "portrait"

SETTING_KEY = "render.layout"
ENV_KEY = "STARRAIL_RENDER_LAYOUT"


def _normalize(value: object) -> str:
    """非法值一律回退默认竖版；不抛异常。"""
    v = str(value or "").strip().lower()
    return v if v in VALID_LAYOUTS else DEFAULT_LAYOUT


def get_layout() -> str:
    """当前版面：app_setting > 环境变量 > 默认竖版。"""
    # 1. 持久化配置（惰性取 store；未初始化 / 导入失败不阻断渲染）
    try:
        from ..utils import store as _store  # type: ignore
        v = _store.get_store().get_setting(SETTING_KEY)
        if v:
            return _normalize(v)
    except Exception as e:  # noqa: BLE001 - 配置读取失败走兜底，不影响出图
        logger.debug(f"读取 app_setting.{SETTING_KEY} 失败，回落环境变量: {e}")

    # 2. 环境变量覆盖
    env = os.environ.get(ENV_KEY)
    if env:
        return _normalize(env)

    return DEFAULT_LAYOUT
