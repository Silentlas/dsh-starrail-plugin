"""
DeepSeek Chat Completions 客户端（OpenAI 兼容协议）
只暴露 chat() 与 set_api_key()，密钥不落盘、不进日志

预算约束：单次请求 timeout=config.AI_TIMEOUT，失败不重试
（重试会把最坏耗时翻倍，迟到回复会被 roost 丢弃，且白扣额度）。
"""
import os
import time
from typing import Optional

import requests

from ..utils.logger import Logger
from . import config

logger = Logger("AI")

_api_key: Optional[str] = None


class AIError(Exception):
    """带人类可读消息的异常：额度不足 / 密钥无效 / 超时 / 内容审核"""

    def __init__(self, message: str, kind: str = "unknown"):
        super().__init__(message)
        self.message = message
        self.kind = kind  # invalid_key / quota_exceeded / rejected / timeout / server_error


def set_api_key(key: Optional[str]) -> None:
    """由 main.py 在 init 时调用；传空则回退到环境变量"""
    global _api_key
    _api_key = key or None
    if _api_key:
        logger.info("DeepSeek API key 已注入（来自 roost config）")
    elif os.getenv("DEEPSEEK_API_KEY"):
        logger.info("DeepSeek API key 来自环境变量")


def _resolve_key() -> Optional[str]:
    if _api_key:
        return _api_key
    env = os.getenv("DEEPSEEK_API_KEY")
    return env or None


def is_enabled() -> bool:
    return _resolve_key() is not None


def chat(
    messages: list[dict],
    temperature: float = None,
    max_tokens: int = None,
) -> str:
    """
    调用 DeepSeek chat，返回模型回复正文；失败抛 AIError（不重试）
    messages: [{"role": "system"|"user", "content": "..."}]
    """
    key = _resolve_key()
    if not key:
        raise AIError("AI 点评暂未开放，先看 #星铁角色 <名字> 的练度卡", "not_enabled")

    url = f"{config.AI_BASE}/chat/completions"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": config.AI_MODEL,
        "messages": messages,
        "temperature": temperature if temperature is not None else config.AI_TEMPERATURE,
        "max_tokens": max_tokens if max_tokens is not None else config.AI_MAX_TOKENS,
        "stream": False,
    }

    try:
        t0 = time.time()
        resp = requests.post(
            url, headers=headers, json=payload, timeout=config.AI_TIMEOUT,
        )
        elapsed = time.time() - t0

        if resp.status_code == 200:
            data = resp.json()
            usage = data.get("usage", {})
            logger.info(
                f"DeepSeek 调用成功，耗时 {elapsed:.1f}s，"
                f"prompt_tokens={usage.get('prompt_tokens', '?')}"
            )
            choices = data.get("choices", [])
            if not choices:
                raise AIError("模型返回为空，请稍后重试", "empty_response")
            choice = choices[0]
            content = (choice.get("message", {}) or {}).get("content") or ""
            # finish_reason=length 表示被 max_tokens 截断
            finish_reason = choice.get("finish_reason", "")
            if finish_reason == "length":
                content = content + "\n\n（注：回复因长度限制被截断）"
            content = content.strip()
            if not content:
                raise AIError("模型返回为空，请稍后重试", "empty_response")
            return content

        # 错误分类（不重试）
        if resp.status_code == 401:
            raise AIError("AI 登录凭证无效，请联系管理员检查配置", "invalid_key")
        if resp.status_code == 402:
            raise AIError("AI 账户余额不足，请联系管理员充值", "quota_exceeded")
        if resp.status_code == 429:
            raise AIError("AI 请求过于频繁或今日额度已用完，请稍后再试", "quota_exceeded")
        if resp.status_code == 400:
            raise AIError("AI 请求被拒绝（可能是内容审核），请换个角色试试", "rejected")
        if 500 <= resp.status_code < 600:
            raise AIError(f"AI 服务暂时不可用（{resp.status_code}），请稍后再试", "server_error")
        raise AIError(f"AI 返回异常状态码 {resp.status_code}", "unknown")

    except requests.Timeout:
        raise AIError("AI 响应超时，请稍后再试", "timeout")
    except requests.ConnectionError:
        raise AIError("AI 服务连接失败，请检查网络", "server_error")
    except AIError:
        raise
    except ValueError as e:
        logger.error(f"AI 响应解析失败: {e}")
        raise AIError("AI 返回内容解析失败，请稍后再试", "unknown")
    except Exception as e:
        logger.error(f"AI 调用出错: {e}")
        raise AIError("AI 调用出错，请稍后再试", "unknown")
