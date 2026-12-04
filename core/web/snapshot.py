"""面板数据快照：只读采集 + 脱敏 + 渲染。

红线：
- 数据库一律以 ``mode=ro`` 打开，只执行 SELECT，不调用任何 Store 写方法；
- 输出只含脱敏 uid / 昵称 / QQ / 区服，绝不带出 cookie / authkey / token / device_id；
- 任何一段采集失败都降级为「不适用」，不向外抛异常。
"""
import html
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..bind import cred as cred_mod
from ..registry import list_commands
from ..utils.logger import Logger

logger = Logger("WebPanel.Snapshot")

_PLUGIN_META = Path(__file__).resolve().parent.parent.parent / "plugin.json"

# 兜底禁词扫描（与自检口径一致）；命中即替换为 ***，不进面板输出
_FORBIDDEN_WORDS = (
    "retcode", "cookie_token", "ltoken", "stoken", "cookie_token_v2",
    "ltoken_v2", "authkey", "deepseekapikey", "mihomo.me",
    "10041", "10001", "-10001", "traceback",
)


# ---------- 脱敏 ----------

def mask_uid(uid: Optional[str]) -> str:
    if not uid or not str(uid).strip():
        return "—"
    s = str(uid).strip()
    if len(s) <= 4:
        return s[:1] + "***"
    return s[:2] + "***" + s[-2:]


def mask_nickname(name: Optional[str]) -> str:
    if not name or not str(name).strip():
        return "—"
    s = str(name).strip()
    if len(s) == 1:
        return s + "**"
    return s[:1] + "**"


def mask_qq(qq: Optional[str]) -> str:
    if not qq or not str(qq).strip():
        return "—"
    s = str(qq).strip()
    if len(s) <= 4:
        return "***"
    if len(s) <= 6:
        return s[:1] + "***" + s[-1:]
    return s[:2] + "***" + s[-2:]


def _sanitize(value):
    """递归兜底：禁词若意外进入字符串，大小写不敏感替换为 ***。"""
    if isinstance(value, str):
        out = value
        for word in _FORBIDDEN_WORDS:
            out = re.sub(re.escape(word), "***", out, flags=re.IGNORECASE)
        return out
    if isinstance(value, list):
        return [_sanitize(v) for v in value]
    if isinstance(value, dict):
        return {k: _sanitize(v) for k, v in value.items()}
    return value


def _iso(epoch: Optional[int]) -> str:
    if not epoch:
        return "—"
    try:
        return datetime.fromtimestamp(int(epoch)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError, TypeError):
        return "—"


# ---------- 只读库连接 ----------

def _resolve_db_path() -> Path:
    try:
        from ..utils.store import get_store
        return Path(get_store().db_path)
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data" / "starrail.db"


def _ro_connect(db_path: Path) -> Optional[sqlite3.Connection]:
    if not db_path.exists():
        return None
    uri = "file:" + str(db_path).replace("\\", "/") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _safe_count(conn: sqlite3.Connection, sql: str, args=()) -> int:
    row = conn.execute(sql, args).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


# ---------- 各段采集 ----------

def _meta_section(db_path: Path, db_available: bool) -> dict:
    version = "未知"
    try:
        meta = json.loads(_PLUGIN_META.read_text(encoding="utf-8"))
        version = str(meta.get("version", "未知"))
    except Exception as e:
        logger.warn(f"读取插件版本失败: {e}")
    try:
        command_count = len(list_commands())
    except Exception as e:
        logger.warn(f"读取命令数失败: {e}")
        command_count = -1
    size = 0
    if db_available:
        try:
            size = db_path.stat().st_size
        except OSError:
            size = 0
    return {
        "plugin": "dsh-starrail",
        "version": version,
        "command_count": command_count,
        "mode": "read-only",
        "write_enabled": False,
        "scope": "本机回环（127.0.0.1）",
        "db_available": db_available,
        "db_file_name": db_path.name,
        "db_file_size_bytes": size,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _read_raw_accounts(conn: Optional[sqlite3.Connection]) -> list[dict]:
    """读取原始账号行（仅供本模块内部聚合，不直接进输出）。"""
    if conn is None:
        return []
    rows = conn.execute(
        "SELECT qq_id, seq, uid, region, nickname, cred_level, is_chosen, updated_at "
        "FROM user_account ORDER BY qq_id ASC, seq ASC"
    ).fetchall()
    raw = []
    for r in rows:
        raw.append({
            "qq_id": r["qq_id"],
            "seq": int(r["seq"]),
            "uid": r["uid"],
            "region": r["region"] or "—",
            "nickname": r["nickname"],
            "cred_level": r["cred_level"] or cred_mod.LEVEL_NONE,
            "is_chosen": bool(r["is_chosen"]),
            "updated_at": int(r["updated_at"] or 0),
        })
    return raw


def _gacha_counts_by_uid(conn: Optional[sqlite3.Connection]) -> dict[str, int]:
    """uid → 抽卡记录条数（只读聚合，不回显原始 UID）。"""
    counts: dict[str, int] = {}
    if conn is not None:
        for r in conn.execute("SELECT uid, COUNT(*) AS n FROM gacha_record GROUP BY uid"):
            counts[str(r["uid"])] = int(r["n"])
    return counts


def _accounts_output(raw: list[dict], gacha_counts: dict[str, int]) -> list[dict]:
    accounts = []
    for a in raw:
        accounts.append({
            "qq_masked": mask_qq(a["qq_id"]),
            "seq": a["seq"],
            "uid_masked": mask_uid(a["uid"]),
            "region": a["region"],
            "nickname_masked": mask_nickname(a["nickname"]),
            "cred_label": cred_mod.level_label(a["cred_level"]),
            "is_chosen": a["is_chosen"],
            "gacha_records": gacha_counts.get(str(a["uid"]), 0),
            "updated_at": a["updated_at"],
            "updated_at_iso": _iso(a["updated_at"]),
        })
    return accounts


def _usage_section(conn: Optional[sqlite3.Connection], raw: list[dict],
                   uid_counts: dict[str, int]) -> dict:
    totals = {"bound_users": 0, "bound_accounts": len(raw),
              "gacha_records": 0, "gacha_bindings": 0}
    by_user: list[dict] = []
    if conn is not None:
        totals["gacha_records"] = _safe_count(conn, "SELECT COUNT(*) FROM gacha_record")
        totals["gacha_bindings"] = _safe_count(conn, "SELECT COUNT(*) FROM gacha_binding")

        # 按原始 QQ 聚合（账号表为准）
        grouped: dict[str, dict] = {}
        for a in raw:
            g = grouped.setdefault(a["qq_id"], {
                "account_count": 0, "chosen_uid": None,
                "cred_label": "—", "gacha_records": 0,
            })
            g["account_count"] += 1
            g["gacha_records"] += uid_counts.get(str(a["uid"]), 0)
            if a["is_chosen"]:
                g["chosen_uid"] = a["uid"]
                g["cred_label"] = cred_mod.level_label(a["cred_level"])

        # 再按 gacha_binding 补全未进账号表的用户
        for r in conn.execute("SELECT qq_id, uid FROM gacha_binding"):
            qq = r["qq_id"]
            g = grouped.setdefault(qq, {
                "account_count": 0, "chosen_uid": str(r["uid"]),
                "cred_label": "—", "gacha_records": 0,
            })
            g["gacha_records"] += uid_counts.get(str(r["uid"]), 0)
            if g["chosen_uid"] is None:
                g["chosen_uid"] = str(r["uid"])

        by_user = [
            {
                "qq_masked": mask_qq(qq),
                "account_count": g["account_count"],
                "chosen_uid_masked": mask_uid(g["chosen_uid"]),
                "cred_label": g["cred_label"],
                "gacha_records": g["gacha_records"],
            }
            for qq, g in sorted(grouped.items())
        ]
        totals["bound_users"] = len(by_user)

    # 会话维度：私聊可按绑定 QQ 统计；群聊标识未落库，如实标注不可用
    by_channel = {
        "private": {
            "available": True,
            "users": totals["bound_users"],
            "note": "按绑定 QQ 统计私聊可查账号",
        },
        "group": {
            "available": False,
            "note": "插件未记录群聊标识，群维度用量暂不统计",
            "groups": [],
        },
    }
    # 兼容旧字段：群维度不可用
    by_group = by_channel["group"]
    return {"totals": totals, "by_user": by_user,
            "by_channel": by_channel, "by_group": by_group}


# 只读面板允许展示的 app_setting 键白名单；不在表内的键一律不读不展示，
# 避免把设备指纹 / 内部开关等配置带出本机。
_SAFE_SETTING_KEYS = {"panel_source_priority"}


def _settings_section(conn: Optional[sqlite3.Connection]) -> list[dict]:
    """只读读取白名单配置项；值不含凭证（源名 / 序号类），原样展示。"""
    out: list[dict] = []
    if conn is None:
        return out
    try:
        for r in conn.execute("SELECT k, v FROM app_setting"):
            key = str(r["k"] or "")
            if key not in _SAFE_SETTING_KEYS:
                continue
            out.append({"key": key, "value": str(r["v"] or "")})
    except sqlite3.Error as e:
        logger.warn(f"读取配置项失败: {e}")
    return out


def _cache_section(conn: Optional[sqlite3.Connection]) -> dict:
    char_cache = {"count": 0, "payload_bytes": 0, "oldest_at": "—", "newest_at": "—"}
    gacha_records = 0
    gacha_bindings = 0
    settings: list[dict] = []
    if conn is not None:
        char_cache["count"] = _safe_count(conn, "SELECT COUNT(*) FROM character_cache")
        row = conn.execute(
            "SELECT COALESCE(SUM(LENGTH(payload)), 0) AS b, "
            "MIN(fetched_at) AS lo, MAX(fetched_at) AS hi FROM character_cache"
        ).fetchone()
        if row:
            char_cache["payload_bytes"] = int(row["b"] or 0)
            char_cache["oldest_at"] = _iso(row["lo"])
            char_cache["newest_at"] = _iso(row["hi"])
        gacha_records = _safe_count(conn, "SELECT COUNT(*) FROM gacha_record")
        gacha_bindings = _safe_count(conn, "SELECT COUNT(*) FROM gacha_binding")
        settings = _settings_section(conn)

    assets = _assets_overview()
    return {
        "character_cache": char_cache,
        "gacha_records": gacha_records,
        "gacha_bindings": gacha_bindings,
        "settings": settings,
        "assets": assets,
    }


def _assets_overview() -> dict:
    try:
        from ..render.asset_store import cache_dir
        d = cache_dir()
        if not d.exists():
            return {"available": True, "dir": d.name, "file_count": 0, "bytes": 0}
        total = 0
        count = 0
        for p in d.rglob("*"):
            if p.is_file():
                count += 1
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return {"available": True, "dir": d.name, "file_count": count, "bytes": total}
    except Exception as e:
        logger.warn(f"素材缓存扫描失败: {e}")
        return {"available": False, "dir": "—", "file_count": 0, "bytes": 0}


def _selfcheck_section() -> dict:
    out = {"tls": "不适用", "source": "不适用", "cache": "不适用", "meta": "不适用"}
    try:
        from .. import selfcheck as sc
        out["tls"] = sc._tls_section()
        out["source"] = sc._source_section()
        out["cache"] = sc._cache_section()
        out["meta"] = sc._meta_section()
    except Exception as e:
        logger.warn(f"自检段落读取失败: {e}")
    return out


def collect_snapshot() -> dict:
    """汇总面板快照；任何段落失败都降级，不抛异常。"""
    db_path = _resolve_db_path()
    conn: Optional[sqlite3.Connection] = None
    db_available = False
    try:
        conn = _ro_connect(db_path)
        db_available = conn is not None
        raw_accounts = _read_raw_accounts(conn)
        gacha_counts = _gacha_counts_by_uid(conn)
        accounts = _accounts_output(raw_accounts, gacha_counts)
        snapshot = {
            "meta": _meta_section(db_path, db_available),
            "accounts": accounts,
            "usage": _usage_section(conn, raw_accounts, gacha_counts),
            "cache": _cache_section(conn),
            "selfcheck": _selfcheck_section(),
        }
    except Exception as e:
        logger.error("面板快照采集失败", e)
        snapshot = {
            "meta": _meta_section(db_path, False),
            "accounts": [],
            "usage": {"totals": {}, "by_user": [],
                      "by_channel": {"private": {"available": False},
                                     "group": {"available": False, "note": "采集失败"}},
                      "by_group": {"available": False, "note": "采集失败"}},
            "cache": {"character_cache": {}, "gacha_records": 0, "gacha_bindings": 0,
                      "settings": [], "assets": {"available": False}},
            "selfcheck": {"tls": "不适用", "source": "不适用", "cache": "不适用", "meta": "不适用"},
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return _sanitize(snapshot)


# ---------- HTML 渲染 ----------

def _esc(v) -> str:
    return html.escape(str(v if v is not None else "—"))


def _kv_rows(items: list[tuple[str, str]]) -> str:
    rows = []
    for k, v in items:
        rows.append(f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>")
    return "\n".join(rows)


def render_html(snap: dict) -> str:
    meta = snap.get("meta", {})
    accounts = snap.get("accounts", [])
    usage = snap.get("usage", {})
    cache = snap.get("cache", {})
    sc = snap.get("selfcheck", {})

    acc_rows = []
    for a in accounts:
        chosen = "✓" if a.get("is_chosen") else ""
        acc_rows.append(
            "<tr>"
            f"<td>{_esc(a.get('qq_masked'))}</td>"
            f"<td>{_esc(a.get('seq'))}</td>"
            f"<td>{_esc(a.get('uid_masked'))}</td>"
            f"<td>{_esc(a.get('region'))}</td>"
            f"<td>{_esc(a.get('nickname_masked'))}</td>"
            f"<td>{_esc(a.get('cred_label'))}</td>"
            f"<td>{_esc(a.get('gacha_records'))}</td>"
            f"<td>{chosen}</td>"
            f"<td>{_esc(a.get('updated_at_iso'))}</td>"
            "</tr>"
        )
    if not acc_rows:
        acc_rows.append('<tr><td colspan="9" class="empty">暂无绑定账号</td></tr>')

    totals = usage.get("totals", {})
    user_rows = []
    for u in usage.get("by_user", []):
        user_rows.append(
            "<tr>"
            f"<td>{_esc(u.get('qq_masked'))}</td>"
            f"<td>{_esc(u.get('account_count'))}</td>"
            f"<td>{_esc(u.get('chosen_uid_masked'))}</td>"
            f"<td>{_esc(u.get('cred_label'))}</td>"
            f"<td>{_esc(u.get('gacha_records'))}</td>"
            "</tr>"
        )
    if not user_rows:
        user_rows.append('<tr><td colspan="5" class="empty">暂无用户用量记录</td></tr>')

    cc = cache.get("character_cache", {})
    assets = cache.get("assets", {})
    sc_lines = "<br>".join(_esc(v) for v in sc.values())

    channel = usage.get("by_channel", {})
    priv = channel.get("private", {}) or {}
    grp = channel.get("group", {}) or {}
    channel_block = (
        "<div style='font-size:13px;line-height:1.8;'>"
        f"私聊：{_esc(priv.get('note') or '按绑定 QQ 统计')}（{_esc(priv.get('users'))} 个绑定用户）<br>"
        f"群聊：{_esc(grp.get('note') or '暂不统计')}"
        "</div>"
    )

    settings = cache.get("settings", [])
    if settings:
        setting_rows = "".join(
            f"<tr><th>{_esc(s.get('key'))}</th><td>{_esc(s.get('value'))}</td></tr>"
            for s in settings
        )
    else:
        setting_rows = '<tr><td class="empty">无可展示配置项</td></tr>'

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>星铁助手 · 本地面板</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin: 0; padding: 24px; font-family: "Microsoft YaHei", system-ui, sans-serif; background: #f5f6f8; color: #1f2329; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  .banner {{ background: #e8f3ff; border: 1px solid #b3d7ff; border-radius: 8px; padding: 10px 14px; margin: 12px 0; font-size: 13px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; margin-top: 16px; }}
  .card {{ background: #fff; border: 1px solid #e5e6eb; border-radius: 10px; padding: 16px; }}
  .card h2 {{ font-size: 15px; margin: 0 0 10px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th, td {{ border-bottom: 1px solid #eee; padding: 6px 8px; text-align: left; }}
  th {{ color: #646a73; font-weight: 600; }}
  .empty {{ color: #8f959e; text-align: center; }}
  .meta th {{ width: 130px; }}
  code {{ background: #f2f3f5; padding: 1px 4px; border-radius: 4px; }}
</style>
</head>
<body>
  <h1>星穹铁道助手 · 本地管理面板</h1>
  <div class="banner">只读面板：仅展示脱敏的账号 / 用量 / 缓存 / 自检概况；不显示 Cookie 等凭证明文，不写入数据库。监听范围：{_esc(meta.get('scope'))}。</div>

  <div class="grid">
    <div class="card">
      <h2>版本与状态</h2>
      <table class="meta">
        {_kv_rows([
            ("插件", meta.get('plugin')),
            ("版本", meta.get('version')),
            ("已注册命令", meta.get('command_count')),
            ("面板模式", "只读" if meta.get('mode') == 'read-only' else meta.get('mode')),
            ("数据库", "可用" if meta.get('db_available') else "不可用"),
            ("库文件", f"{meta.get('db_file_name')}（{meta.get('db_file_size_bytes')} 字节）"),
            ("生成时间", meta.get('generated_at')),
        ])}
      </table>
    </div>
    <div class="card">
      <h2>自检概况</h2>
      <div style="font-size:13px;line-height:1.8;">{sc_lines}</div>
    </div>
  </div>

  <div class="card" style="margin-top:16px;">
    <h2>绑定账号（脱敏）</h2>
    <table>
      <thead><tr><th>QQ</th><th>序号</th><th>UID</th><th>区服</th><th>昵称</th><th>凭证等级</th><th>抽卡条数</th><th>当前</th><th>更新时间</th></tr></thead>
      <tbody>{''.join(acc_rows)}</tbody>
    </table>
  </div>

  <div class="grid">
    <div class="card">
      <h2>用户维度用量</h2>
      <table>
        <tbody>
          <tr><th>绑定用户数</th><td>{_esc(totals.get('bound_users'))}</td></tr>
          <tr><th>绑定账号数</th><td>{_esc(totals.get('bound_accounts'))}</td></tr>
          <tr><th>抽卡记录条数</th><td>{_esc(totals.get('gacha_records'))}</td></tr>
          <tr><th>抽卡绑定数</th><td>{_esc(totals.get('gacha_bindings'))}</td></tr>
        </tbody>
      </table>
      <table style="margin-top:10px;">
        <thead><tr><th>QQ</th><th>账号数</th><th>当前 UID</th><th>凭证等级</th><th>抽卡条数</th></tr></thead>
        <tbody>{''.join(user_rows)}</tbody>
      </table>
    </div>
    <div class="card">
      <h2>会话维度用量</h2>
      {channel_block}
    </div>
  </div>

  <div class="grid">
    <div class="card">
      <h2>练度面板缓存</h2>
      <table class="meta">
        {_kv_rows([
            ("缓存份数", cc.get('count')),
            ("载荷大小", f"{cc.get('payload_bytes')} 字节"),
            ("最早缓存", cc.get('oldest_at')),
            ("最新缓存", cc.get('newest_at')),
        ])}
      </table>
    </div>
    <div class="card">
      <h2>素材与抽卡缓存</h2>
      <table class="meta">
        {_kv_rows([
            ("缓存目录", assets.get('dir')),
            ("文件数", assets.get('file_count')),
            ("总大小", f"{assets.get('bytes')} 字节"),
            ("抽卡记录条数", cache.get('gacha_records')),
            ("抽卡绑定数", cache.get('gacha_bindings')),
        ])}
      </table>
    </div>
    <div class="card">
      <h2>本地配置（只读）</h2>
      <table class="meta">
        <tbody>{setting_rows}</tbody>
      </table>
    </div>
  </div>
</body>
</html>"""
