"""
F2-6 运行状态自检（``#星铁自检``）

只读：不写库、不发业务请求；任何异常都降级成「不适用」，绝不向外抛。
输出五段：TLS 运行模式 / 练度数据源 / 凭证等级 / 面板缓存 / 版本与命令数。
红线：不读取、不打印 Cookie、authkey 或其长度；技术禁词不进用户文案。
"""
import json
import sqlite3
from pathlib import Path
from typing import Optional

from .registry import Request, Result, list_commands
from .utils.logger import Logger

logger = Logger("SelfCheck")

_PLUGIN_META = Path(__file__).resolve().parent.parent / "plugin.json"

# 用户文案禁词（仅用于内部兜底扫描，不对外输出）
_FORBIDDEN_WORDS = (
    "retcode", "cookie_token", "ltoken", "stoken", "cookie_token_v2",
    "deepseekApiKey", "mihomo.me", "10041", "10001", "-10001",
    "Traceback",
)


def _tls_section() -> str:
    """TLS 最近握手版本 / 降级次数；http 层未接入时如实标注。"""
    try:
        from .utils import http as _http
        stats = _http.stats() or {}
        last_version = stats.get("last_tls_version") or "未知"
        fallbacks = stats.get("tls12_fallbacks", 0)
        failures = stats.get("tls13_failures", 0)
        return (f"TLS 连接：{last_version}；TLS1.3 失败 {failures} 次，"
                f"降级 TLS1.2 {fallbacks} 次")
    except ImportError:
        return "TLS 连接：TLS 层未接入"
    except Exception as e:
        logger.warn(f"读取 TLS 状态失败: {e}")
        return "TLS 连接：不适用"


def _source_section() -> str:
    """练度首选数据源（只输出源名，不暴露第三方域名禁词）。"""
    try:
        from .character import config as char_cfg
        from .character.mihomo import get_source_priority
        enabled = [s["name"] for s in char_cfg.DATA_SOURCES if s.get("enabled")]
        names = "、".join(enabled) if enabled else "无"
        preferred = get_source_priority()
        if preferred:
            return f"练度数据源：首选 {preferred}（可用：{names}）"
        return f"练度数据源：{names}"
    except Exception as e:
        logger.warn(f"读取数据源状态失败: {e}")
        return "练度数据源：不适用"


def _cred_section(req: Request) -> str:
    """凭证等级：对外只说 基础体验 / 完整体验 / 未绑定，不读不出 Cookie 内容。"""
    try:
        from .bind import cred as cred_mod
        from .utils.store import get_store
        store = get_store()
        cookie: Optional[str] = None
        account = store.get_chosen_account(req.user_id)
        if account is not None:
            cookie = account.cookie
        else:
            bind = store.get_user_bind(req.user_id)
            if bind is not None:
                cookie = bind.cookie

        level = cred_mod.detect_cred_level(cookie)
        if level == cred_mod.LEVEL_V1:
            label = "完整体验"
        elif level == cred_mod.LEVEL_V2:
            label = "基础体验"
        else:
            label = "未绑定"
        return f"当前账号：{label}"
    except Exception as e:
        logger.warn(f"读取凭证状态失败: {e}")
        return "当前账号：不适用"


def _cache_section() -> str:
    """面板缓存：已缓存份数可取则给数字；命中率未统计则标注不适用。"""
    try:
        from .utils.store import get_store
        store = get_store()
        conn = sqlite3.connect(store.db_path)
        try:
            row = conn.execute("SELECT COUNT(*) FROM character_cache").fetchone()
            cached = int(row[0]) if row else 0
        finally:
            conn.close()
        return f"面板缓存：已缓存 {cached} 份；命中率：不适用（未统计命中/拉取次数）"
    except Exception as e:
        logger.warn(f"读取缓存状态失败: {e}")
        return "面板缓存：不适用"


def _meta_section() -> str:
    """版本号（plugin.json）+ 注册表命令数。"""
    try:
        meta = json.loads(_PLUGIN_META.read_text(encoding="utf-8"))
        version = str(meta.get("version", "未知"))
    except Exception as e:
        logger.warn(f"读取插件版本失败: {e}")
        version = "未知"
    try:
        count = len(list_commands())
        count_text = f"{count} 条"
    except Exception as e:
        logger.warn(f"读取命令数失败: {e}")
        count_text = "不适用"
    return f"版本：{version}；已注册命令：{count_text}"


def _sanitize(text: str) -> str:
    """兜底：禁词若意外进入文案，替换为占位，绝不把技术词发给用户。"""
    out = text
    for word in _FORBIDDEN_WORDS:
        if word and word in out:
            out = out.replace(word, "***")
    return out


def run(req: Request) -> Result:
    """自检入口（签名固定）：逐段兜底，任何异常都返回可读 Result，不抛给路由层。"""
    try:
        sections = [
            ("TLS 连接", _tls_section),
            ("练度数据源", _source_section),
            ("当前账号", lambda: _cred_section(req)),
            ("面板缓存", _cache_section),
            ("版本", _meta_section),
        ]
        lines = ["=== 运行状态自检 ==="]
        for label, fn in sections:
            try:
                lines.append(fn())
            except Exception as e:
                logger.warn(f"自检段落 {label} 异常: {e}")
                lines.append(f"{label}：不适用")
        return Result(True, _sanitize("\n".join(lines)))
    except Exception as e:
        logger.error("自检失败", e)
        return Result(True, "自检遇到异常，部分信息不可用，请稍后再试")
