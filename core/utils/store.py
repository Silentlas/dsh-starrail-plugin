"""
SQLite 数据存储
数据库位置优先使用 roost 下发的 dataDir（按机器人隔离），
本地调试时无 dataDir 则退化为项目内 data/starrail.db
"""
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..bind.cred import detect_cred_level, LEVEL_NONE
from .logger import Logger

logger = Logger("Store")

_FALLBACK_DB = Path(__file__).resolve().parent.parent.parent / "data" / "starrail.db"


class UserBind:
    """用户的绑定信息（user_bind 镜像行 / 单账号老库兼容结构）"""

    def __init__(self, qq_id: str, cookie: Optional[str] = None, uid: Optional[str] = None,
                 region: Optional[str] = None, nickname: Optional[str] = None,
                 auth_key: Optional[str] = None, bind_time: int = 0,
                 last_query_time: Optional[int] = None, device_id: Optional[str] = None,
                 cred_level: Optional[str] = None):
        self.qq_id = qq_id
        self.cookie = cookie
        self.uid = uid
        self.region = region
        self.nickname = nickname
        self.auth_key = auth_key
        self.bind_time = bind_time
        self.last_query_time = last_query_time
        self.device_id = device_id
        self.cred_level = cred_level or LEVEL_NONE


@dataclass
class Account:
    """多账号表 user_account 的一行：一个 QQ 可绑多个星铁账号，is_chosen 标当前选中"""
    qq_id: str
    seq: int
    cookie: Optional[str] = None
    uid: Optional[str] = None
    region: Optional[str] = None
    nickname: Optional[str] = None
    device_id: Optional[str] = None
    cred_level: Optional[str] = LEVEL_NONE
    is_chosen: bool = False
    updated_at: int = 0


class Store:
    def __init__(self, db_path: Path | str = _FALLBACK_DB):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_bind (
                    qq_id TEXT PRIMARY KEY,
                    cookie TEXT,
                    uid TEXT,
                    region TEXT,
                    nickname TEXT,
                    auth_key TEXT,
                    bind_time INTEGER NOT NULL,
                    last_query_time INTEGER,
                    device_id TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS gacha_record (
                    id TEXT PRIMARY KEY,
                    uid TEXT NOT NULL,
                    gacha_type TEXT NOT NULL,
                    item_name TEXT,
                    item_type TEXT,
                    rank_type TEXT,
                    gacha_time TEXT,
                    pulled_at INTEGER
                )
            """)
            # 老库补列：早期版本没有 device_id
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_bind)")}
            if "device_id" not in cols:
                conn.execute("ALTER TABLE user_bind ADD COLUMN device_id TEXT")
            # P0-3：凭证等级列；老行在迁移时按 Cookie 回填，可重复执行
            if "cred_level" not in cols:
                conn.execute("ALTER TABLE user_bind ADD COLUMN cred_level TEXT")

            # 多账号表（R2-4）：一个 QQ 绑多个星铁账号，is_chosen 标当前选中
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_account (
                    qq_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    cookie TEXT,
                    uid TEXT,
                    region TEXT,
                    nickname TEXT,
                    device_id TEXT,
                    cred_level TEXT,
                    is_chosen INTEGER NOT NULL DEFAULT 1,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (qq_id, seq)
                )
            """)

            # 老库回填 cred_level：空值按 Cookie 重新判定，已有的等级不覆盖
            bind_rows = conn.execute(
                "SELECT qq_id, cookie, cred_level FROM user_bind"
            ).fetchall()
            for row in bind_rows:
                if not row["cred_level"]:
                    level = detect_cred_level(row["cookie"])
                    conn.execute(
                        "UPDATE user_bind SET cred_level = ? WHERE qq_id = ?",
                        (level, row["qq_id"]),
                    )

            # 老库迁移：user_bind 有行而 user_account 无对应账号时，迁入 seq=1、is_chosen=1。
            # 按 (qq_id, seq=1) 判断，可重复执行，不删不改老库既有数据。
            migrated = conn.execute(
                "SELECT b.* FROM user_bind b "
                "LEFT JOIN user_account a ON a.qq_id = b.qq_id AND a.seq = 1 "
                "WHERE a.qq_id IS NULL"
            ).fetchall()
            for row in migrated:
                level = row["cred_level"] or detect_cred_level(row["cookie"])
                conn.execute(
                    """
                    INSERT INTO user_account
                        (qq_id, seq, cookie, uid, region, nickname, device_id,
                         cred_level, is_chosen, updated_at)
                    VALUES (?, 1, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (row["qq_id"], row["cookie"], row["uid"], row["region"],
                     row["nickname"], row["device_id"], level,
                     int(row["bind_time"] or time.time())),
                )
            # 插件级键值配置（如固定的扫码设备号）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_setting (
                    k TEXT PRIMARY KEY,
                    v TEXT
                )
            """)
            # 练度面板缓存（mihomo.me 第三方数据，按 UID 缓存原始 JSON）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS character_cache (
                    uid TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    fetched_at INTEGER NOT NULL
                )
            """)
            # gacha_record 老库补列：UIGF 导出需要 item_id / gacha_id（GAC-01）
            gcols = {r["name"] for r in conn.execute("PRAGMA table_info(gacha_record)")}
            if "item_id" not in gcols:
                conn.execute("ALTER TABLE gacha_record ADD COLUMN item_id TEXT")
            if "gacha_id" not in gcols:
                conn.execute("ALTER TABLE gacha_record ADD COLUMN gacha_id TEXT")
            # 抽卡账号绑定：qq_id <-> uid（发链接时落库，后续分析/导出按此查）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS gacha_binding (
                    qq_id TEXT PRIMARY KEY,
                    uid TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                )
            """)
        logger.debug(f"数据库就绪: {self.db_path}")

    def get_user_bind(self, qq_id: str) -> Optional[UserBind]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM user_bind WHERE qq_id = ?", (qq_id,)).fetchone()
        if not row:
            return None
        return UserBind(
            qq_id=row["qq_id"], cookie=row["cookie"], uid=row["uid"],
            region=row["region"], nickname=row["nickname"], auth_key=row["auth_key"],
            bind_time=row["bind_time"], last_query_time=row["last_query_time"],
            device_id=row["device_id"],
            cred_level=row["cred_level"] if "cred_level" in row.keys() else None,
        )

    def set_user_bind(self, qq_id: str, data: dict):
        allowed = {"cookie", "uid", "region", "nickname", "auth_key", "last_query_time",
                   "device_id", "cred_level"}
        fields = [(k, v) for k, v in data.items() if k in allowed]
        with self._conn() as conn:
            if self.get_user_bind(qq_id):
                if not fields:
                    return
                assignments = ", ".join(f"{k} = ?" for k, _ in fields)
                conn.execute(
                    f"UPDATE user_bind SET {assignments} WHERE qq_id = ?",
                    [v for _, v in fields] + [qq_id],
                )
            else:
                conn.execute("""
                    INSERT INTO user_bind
                        (qq_id, cookie, uid, region, nickname, auth_key, bind_time,
                         device_id, cred_level)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (qq_id, data.get("cookie"), data.get("uid"), data.get("region"),
                      data.get("nickname"), data.get("auth_key"), int(time.time()),
                      data.get("device_id"), data.get("cred_level")))
        logger.debug(f"更新用户绑定: {qq_id}")

    def remove_user_bind(self, qq_id: str):
        with self._conn() as conn:
            conn.execute("DELETE FROM user_bind WHERE qq_id = ?", (qq_id,))
        logger.debug(f"删除用户绑定: {qq_id}")

    # ---------- 多账号（R2-4）----------
    @staticmethod
    def _row_to_account(row) -> Account:
        return Account(
            qq_id=row["qq_id"], seq=row["seq"], cookie=row["cookie"],
            uid=row["uid"], region=row["region"], nickname=row["nickname"],
            device_id=row["device_id"], cred_level=row["cred_level"] or LEVEL_NONE,
            is_chosen=bool(row["is_chosen"]), updated_at=int(row["updated_at"]),
        )

    def list_accounts(self, qq_id: str) -> list[Account]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM user_account WHERE qq_id = ? ORDER BY seq ASC",
                (qq_id,),
            ).fetchall()
        return [self._row_to_account(r) for r in rows]

    def get_account(self, qq_id: str, seq: int) -> Optional[Account]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM user_account WHERE qq_id = ? AND seq = ?",
                (qq_id, seq),
            ).fetchone()
        return self._row_to_account(row) if row else None

    def get_chosen_account(self, qq_id: str) -> Optional[Account]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM user_account WHERE qq_id = ? AND is_chosen = 1 "
                "ORDER BY seq ASC LIMIT 1",
                (qq_id,),
            ).fetchone()
        return self._row_to_account(row) if row else None

    def upsert_account(self, qq_id: str, uid: Optional[str], region: Optional[str],
                       nickname: Optional[str], cookie: str, device_id: str,
                       cred_level: str) -> tuple[int, bool]:
        """
        按 (uid, region) 去重：同号更新（保留原 seq），新号分配 max(seq)+1。
        写入后本账号置为当前选中，其余置灰。返回 (seq, 是否新增)。
        """
        with self._conn() as conn:
            existing = None
            if uid:
                existing = conn.execute(
                    "SELECT seq FROM user_account WHERE qq_id = ? AND uid = ? AND region = ?",
                    (qq_id, uid, region),
                ).fetchone()
            now = int(time.time())
            if existing:
                seq = existing["seq"]
                # 同号刷新只更新凭证，不改变当前选中状态（新号才接管选中）
                conn.execute(
                    """UPDATE user_account SET cookie=?, nickname=?, device_id=?,
                       cred_level=?, updated_at=?
                       WHERE qq_id=? AND seq=?""",
                    (cookie, nickname, device_id, cred_level, now, qq_id, seq),
                )
                return seq, False
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM user_account WHERE qq_id=?",
                (qq_id,),
            ).fetchone()
            seq = int(row["m"]) + 1
            conn.execute(
                """INSERT INTO user_account
                   (qq_id, seq, cookie, uid, region, nickname, device_id,
                    cred_level, is_chosen, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (qq_id, seq, cookie, uid, region, nickname, device_id, cred_level, now),
            )
            conn.execute(
                "UPDATE user_account SET is_chosen=0 WHERE qq_id=? AND seq<>?",
                (qq_id, seq),
            )
            return seq, True

    def choose_account(self, qq_id: str, seq: int) -> bool:
        if not self.get_account(qq_id, seq):
            return False
        with self._conn() as conn:
            conn.execute("UPDATE user_account SET is_chosen=0 WHERE qq_id=?", (qq_id,))
            conn.execute(
                "UPDATE user_account SET is_chosen=1, updated_at=? WHERE qq_id=? AND seq=?",
                (int(time.time()), qq_id, seq),
            )
        return True

    def update_account_device(self, qq_id: str, seq: int, device_id: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE user_account SET device_id=? WHERE qq_id=? AND seq=?",
                (device_id, qq_id, seq),
            )

    def remove_account(self, qq_id: str, seq: int) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM user_account WHERE qq_id=? AND seq=?", (qq_id, seq))
            if cur.rowcount == 0:
                return False
            row = conn.execute(
                "SELECT seq FROM user_account WHERE qq_id=? ORDER BY seq ASC LIMIT 1",
                (qq_id,),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE user_account SET is_chosen=1 WHERE qq_id=? AND seq=?",
                    (qq_id, row["seq"]),
                )
            return True

    def remove_all_accounts(self, qq_id: str) -> int:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM user_account WHERE qq_id=?", (qq_id,))
            return cur.rowcount

    # ---------- 键值配置 ----------
    def get_setting(self, key: str) -> Optional[str]:
        with self._conn() as conn:
            row = conn.execute("SELECT v FROM app_setting WHERE k = ?", (key,)).fetchone()
        return row["v"] if row else None

    def set_setting(self, key: str, value: str):
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO app_setting (k, v) VALUES (?, ?) "
                "ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (key, value),
            )

    # ---------- 练度面板缓存（character_cache）----------
    def get_character_cache(self, uid: str) -> tuple[Optional[str], int]:
        """返回 (payload, fetched_at)；未命中返回 (None, 0)"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT payload, fetched_at FROM character_cache WHERE uid = ?",
                (uid,),
            ).fetchone()
        if not row:
            return None, 0
        return row["payload"], int(row["fetched_at"])

    def set_character_cache(self, uid: str, payload: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO character_cache (uid, payload, fetched_at) VALUES (?, ?, ?) "
                "ON CONFLICT(uid) DO UPDATE SET payload = excluded.payload, fetched_at = excluded.fetched_at",
                (uid, payload, int(time.time())),
            )

    # ---------- 抽卡记录（gacha_record / gacha_binding）----------
    def save_gacha_records(self, uid: str, records: list[dict]) -> int:
        """
        批量写入抽卡记录，按官方 id 去重。返回新增条数。
        records 元素是 getGachaLog 返回的原始 dict：
          id / uid / gacha_type / item_id / count / time / name / item_type / rank_type
        """
        if not uid or not records:
            return 0
        inserted = 0
        with self._conn() as conn:
            for r in records:
                gid = str(r.get("id", "")).strip()
                if not gid:
                    continue
                gacha_time = r.get("time", "")
                pulled_at = 0
                try:
                    pulled_at = int(time.mktime(time.strptime(gacha_time, "%Y-%m-%d %H:%M:%S")))
                except (ValueError, TypeError):
                    pulled_at = 0
                cur = conn.execute(
                    "INSERT OR IGNORE INTO gacha_record "
                    "(id, gacha_id, uid, gacha_type, item_id, item_name, item_type, rank_type, gacha_time, pulled_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        gid, gid, uid, str(r.get("gacha_type", "")),
                        str(r.get("item_id", "") or ""),
                        r.get("name", ""), r.get("item_type", ""),
                        str(r.get("rank_type", "")), gacha_time, pulled_at,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
        logger.debug(f"抽卡落库 uid={uid} 新增={inserted}/{len(records)}")
        return inserted

    def load_gacha_records(self, uid: str) -> list[dict]:
        """按 uid 拉全量抽卡记录，按 gacha_time / id 升序返回"""
        if not uid:
            return []
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, gacha_id, uid, gacha_type, item_id, item_name, item_type, rank_type, gacha_time "
                "FROM gacha_record WHERE uid = ? ORDER BY gacha_time ASC, id ASC",
                (uid,),
            ).fetchall()
        return [dict(r) for r in rows]

    def bind_gacha_uid(self, qq_id: str, uid: str) -> None:
        """把 qq_id 与抽卡 uid 绑定（同一用户换号会覆盖）"""
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO gacha_binding (qq_id, uid, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(qq_id) DO UPDATE SET uid = excluded.uid, updated_at = excluded.updated_at",
                (qq_id, uid, int(time.time())),
            )

    def get_gacha_uid(self, qq_id: str) -> Optional[str]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT uid FROM gacha_binding WHERE qq_id = ?", (qq_id,)
            ).fetchone()
        return row["uid"] if row else None


_store: Optional[Store] = None


def init_store(data_dir: Optional[str] = None) -> Store:
    """由插件入口在收到 init 时调用，指定真正的存储位置"""
    global _store
    db_path = Path(data_dir) / "starrail.db" if data_dir else _FALLBACK_DB
    _store = Store(db_path)
    return _store


def get_store() -> Store:
    """惰性初始化，本地调试时未调用 init_store 也能用"""
    global _store
    if _store is None:
        _store = Store(_FALLBACK_DB)
    return _store
