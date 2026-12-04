"""
多语言界面（P2-6）

- 默认中文（向后兼容）；``en`` 仅显式开启；
- 语言解析优先级：环境变量 ``STARRAIL_LANG`` > app_setting 键 ``ui.lang`` > 默认 ``zh``；
- :func:`t` 查表，缺词回退中文；命令名保持中文（翻译会破坏命令匹配）。

本模块不接入 GLM、不依赖 roost_sdk；不写协议 stdout。
"""
from __future__ import annotations

import os
from typing import Optional

from ..utils.logger import Logger
from .strings import STRINGS, DEFAULT_LANG, FALLBACK_LANG, SUPPORTED_LANGS

logger = Logger("I18n")

_SETTING_KEY = "ui.lang"

__all__ = [
    "DEFAULT_LANG",
    "SUPPORTED_LANGS",
    "normalize_lang",
    "get_lang",
    "t",
    "attach_to_context",
]


def normalize_lang(lang: Optional[str]) -> str:
    """归一化语言码：小写、去区域后缀；不支持的语言回落默认 ``zh``。"""
    if not lang:
        return DEFAULT_LANG
    primary = str(lang).strip().lower().replace("-", "_").split("_")[0]
    return primary if primary in SUPPORTED_LANGS else DEFAULT_LANG


def get_lang() -> str:
    """解析当前界面语言：环境变量 > app_setting ``ui.lang`` > 默认 ``zh``。"""
    env = os.environ.get("STARRAIL_LANG")
    if env and env.strip():
        return normalize_lang(env)
    try:
        from ..utils import store
        val = store.get_store().get_setting(_SETTING_KEY)
        if val:
            return normalize_lang(val)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"读取 ui.lang 设置失败: {e}")
    return DEFAULT_LANG


def t(key: str, lang: Optional[str] = None) -> str:
    """取译文；目标语言缺词回退中文，中文也缺词时原样返回 key。"""
    target = normalize_lang(lang or get_lang())
    table = STRINGS.get(target, {})
    if key in table:
        return table[key]
    return STRINGS[FALLBACK_LANG].get(key, key)


def attach_to_context(context: dict) -> dict:
    """把 ``lang`` 与 ``t()`` 注入卡片模板上下文（离线可测，不碰浏览器）。"""
    ctx = dict(context or {})
    lang = normalize_lang(ctx.get("lang") or get_lang())
    ctx["lang"] = lang
    ctx.setdefault("t", lambda key, l=None: t(key, l or lang))
    return ctx
