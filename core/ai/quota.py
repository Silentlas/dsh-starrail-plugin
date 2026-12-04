"""
AI 额度与缓存
表建在主数据库文件里（ai_quota / ai_comment_cache），不另开文件
注意：不使用模块级全局标记——init_store(data_dir) 切库后，
新库路径下每次连接都需要 CREATE TABLE IF NOT EXISTS，开销极小。
"""
import hashlib
import sqlite3
import time
from datetime import date
from pathlib import Path
from typing import Optional

from ..utils.logger import Logger
from ..utils.store import get_store
from . import config

logger = Logger("AIQuota")


def _db_path() -> Path:
    return get_store().db_path


def _ensure_tables(conn: sqlite3.Connection) -> None:
    """每次连接都执行 CREATE TABLE IF NOT EXISTS（SQLite 快速判断，开销可忽略）"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_quota (
            qq_id TEXT NOT NULL,
            day TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (qq_id, day)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_comment_cache (
            fingerprint TEXT PRIMARY KEY,
            content TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
    """)


def _today() -> str:
    return date.today().isoformat()


# ---------- 额度 ----------

def check_quota(qq_id: str) -> tuple[bool, str]:
    """
    检查该用户今日是否还有额度
    返回 (是否可用, 拒绝原因)
    """
    today = _today()
    with sqlite3.connect(_db_path()) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT used FROM ai_quota WHERE qq_id = ? AND day = ?",
            (qq_id, today),
        ).fetchone()
        used = row[0] if row else 0

        # 全局额度
        g_row = conn.execute(
            "SELECT COALESCE(SUM(used), 0) AS total FROM ai_quota WHERE day = ?",
            (today,),
        ).fetchone()
        global_used = g_row[0] if g_row else 0

    if used >= config.QUOTA_USER_PER_DAY:
        return False, f"今日 AI 功能额度已用完（{config.QUOTA_USER_PER_DAY} 次/天），明天再来"
    if global_used >= config.QUOTA_GLOBAL_PER_DAY:
        return False, "今日 AI 服务额度已用完，请明天再试"
    return True, ""


def consume_quota(qq_id: str) -> None:
    """扣减一次用户额度（调用成功、准备交付时才调）"""
    today = _today()
    with sqlite3.connect(_db_path()) as conn:
        _ensure_tables(conn)
        conn.execute("""
            INSERT INTO ai_quota (qq_id, day, used) VALUES (?, ?, 1)
            ON CONFLICT(qq_id, day) DO UPDATE SET used = used + 1
        """, (qq_id, today))


def refund_quota(qq_id: str) -> None:
    """回滚一次已扣额度（防御性：扣减后交付环节异常时调用，用量不低于 0）"""
    today = _today()
    with sqlite3.connect(_db_path()) as conn:
        _ensure_tables(conn)
        conn.execute("""
            UPDATE ai_quota SET used = MAX(used - 1, 0)
            WHERE qq_id = ? AND day = ?
        """, (qq_id, today))


# ---------- 缓存 ----------

def make_fingerprint(uid: str, role_name: str, panel_key: str) -> str:
    """
    生成缓存指纹：uid + 角色名 + 面板关键值的 sha1
    面板变了指纹就变，避免用旧点评误导
    """
    raw = f"{uid}|{role_name}|{panel_key}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def get_cached(fingerprint: str) -> Optional[str]:
    """读缓存，过期返回 None"""
    with sqlite3.connect(_db_path()) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT content, created_at FROM ai_comment_cache WHERE fingerprint = ?",
            (fingerprint,),
        ).fetchone()
    if not row:
        return None
    content, created_at = row
    if time.time() - created_at > config.COMMENT_TTL:
        return None
    return content


def set_cached(fingerprint: str, content: str) -> None:
    """写入缓存"""
    with sqlite3.connect(_db_path()) as conn:
        _ensure_tables(conn)
        conn.execute("""
            INSERT OR REPLACE INTO ai_comment_cache (fingerprint, content, created_at)
            VALUES (?, ?, ?)
        """, (fingerprint, content, int(time.time())))
