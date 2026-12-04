"""
星铁兑换码：静态库 + 米游社公告帖实时抓取合并（F2-5）

口径：
- 静态库 ``core/misc/codes_static.json``：人工核实、带有效期与来源链接，过期自动隐藏；
  核实不到官方/米游社公告明文码时保持空数组，绝不编造。
- 实时：搜米游社圈子公告帖，最多取前 2 帖，总预算 ≤ 8s；只认正文里的明文码。
- 合并：静态优先，按码去重；实时结果走 app_setting 缓存（6h）。
- 分支：ok / empty / failed / expired，用户文案三段式（发生了什么 + 为什么 + 下一步），
  不含技术禁词。

HTTP 层：优先走 ``core.utils.http``（A 包并行落地）；该模块暂不存在时惰性回退到
``requests``，不在本模块复制任何 TLS / 重试逻辑。
"""
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Optional

from ..utils.logger import Logger
from ..utils.store import get_store

logger = Logger("Misc.Codes")

# 米游社帖子接口（公开页面可用，无需 Cookie）
MIYOUSHE_SEARCH = "https://bbs-api.miyoushe.com/post/wapi/searchPosts"
MIYOUSHE_POST = "https://bbs-api.miyoushe.com/post/wapi/getPostFull"
GIDS_HSR = 6  # 星穹铁道圈子 id

TOTAL_BUDGET = 8.0       # 整条命令联网总预算（秒）
MAX_POSTS = 2            # 最多只取前 2 帖
PER_REQUEST_CAP = 3.0    # 单请求超时上限（秒）
CACHE_KEY = "sr_codes_cache"
CACHE_TTL = 6 * 3600     # 6 小时

STATIC_FILE = Path(__file__).parent / "codes_static.json"

# 静态库码：12~18 位大写字母数字，且必须字母数字混合（挡纯数字噪声）
_STATIC_CODE_RE = re.compile(r"^(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{12,18}$")

# 实时帖正文里的码：兑换码固定 12 位；前后加断言边界，避免从更长串里截一段。
# 至少一个大写字母 + 至少一个数字，过滤图片文件名 / 楼层 ID / 时间戳这类纯数字串。
_LIVE_CODE_RE = re.compile(
    r"(?<![A-Z0-9])"
    r"(?=[A-Z0-9]*[A-Z])"
    r"(?=[A-Z0-9]*\d)"
    r"[A-Z0-9]{12}"
    r"(?![A-Z0-9])"
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.miyoushe.com/",
}


# ---------- 提取与静态库 ----------

def extract_codes(text: str) -> list[str]:
    """从一段正文里提取去重后的兑换码（保持出现顺序）。纯函数，可单测。"""
    if not text:
        return []
    seen: dict[str, None] = {}
    for m in _LIVE_CODE_RE.finditer(text):
        code = m.group(0)
        if code not in seen:
            seen[code] = None
    return list(seen.keys())


def _parse_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat((value or "").strip())
    except (ValueError, TypeError):
        return None


def _is_active(entry: dict, today: date) -> bool:
    vf = _parse_date(entry.get("valid_from", ""))
    vt = _parse_date(entry.get("valid_to", ""))
    if vf and today < vf:
        return False
    if vt and today > vt:
        return False
    return True


def load_static_library() -> dict:
    """
    读取静态库。文件缺失 / 损坏 / 字段异常时返回空骨架，不抛异常。
    返回 ``{"game_version": str, "updated_at": str, "codes": [...]}``，
    codes 已通过格式过滤（无效码不进列表）。
    """
    fallback = {"game_version": "", "updated_at": "", "codes": []}
    try:
        data = json.loads(STATIC_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warn(f"读取静态兑换码库失败: {e}")
        return fallback
    if not isinstance(data, dict):
        return fallback

    codes: list[dict] = []
    for raw in data.get("codes") or []:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("code", "")).strip().upper()
        if not _STATIC_CODE_RE.match(code):
            continue
        codes.append({
            "code": code,
            "name": str(raw.get("name", "") or ""),
            "valid_from": str(raw.get("valid_from", "") or ""),
            "valid_to": str(raw.get("valid_to", "") or ""),
            "source": str(raw.get("source", "") or ""),
            "note": "",
        })
    return {
        "game_version": str(data.get("game_version", "") or "").strip(),
        "updated_at": str(data.get("updated_at", "") or "").strip(),
        "codes": codes,
    }


def _active_static(entries: list[dict], today: Optional[date] = None) -> list[dict]:
    today = today or date.today()
    return [c for c in entries if _is_active(c, today)]


# ---------- HTTP（惰性接入 core.utils.http，缺失时回退 requests） ----------

def _http_get(url: str, *, params: dict, headers: dict, timeout: float):
    try:
        from ..utils import http as _http
        return _http.get(url, params=params, headers=headers, timeout=timeout)
    except ImportError:
        import requests
        return requests.get(url, params=params, headers=headers, timeout=timeout)


# ---------- 实时抓取 ----------

def _fetch_live(deadline: float) -> tuple[list[dict], bool]:
    """
    实时抓取最近公告帖里的明文兑换码。
    返回 ``(码列表, 是否抓取失败)``：失败=True 表示网络/接口异常；
    空列表表示抓到了帖子但正文没有明文码。
    """
    remaining = max(0.5, deadline - time.monotonic())
    search_timeout = min(PER_REQUEST_CAP, remaining)
    try:
        r = _http_get(
            MIYOUSHE_SEARCH,
            params={"keyword": "星铁 兑换码", "gids": GIDS_HSR,
                    "page_size": 15, "page": 1},
            headers=_HEADERS, timeout=search_timeout,
        )
        posts = (r.json().get("data") or {}).get("posts") or []
    except Exception as e:
        logger.warn(f"搜索兑换码帖失败: {e}")
        return [], True

    # 按 created_at 倒序，只看最近 21 天内的帖子
    cutoff = time.time() - 21 * 86400
    candidates: list[tuple[int, str]] = []
    for p in posts:
        post = p.get("post") or {}
        ts = int(post.get("created_at", 0) or 0)
        pid = str(post.get("post_id", "") or "")
        if pid and ts >= cutoff:
            candidates.append((ts, pid))
    candidates.sort(reverse=True)

    live: list[dict] = []
    post_failed = False
    for ts, post_id in candidates[:MAX_POSTS]:
        if time.monotonic() >= deadline:
            break
        remaining = max(0.5, deadline - time.monotonic())
        post_timeout = min(PER_REQUEST_CAP, remaining)
        try:
            pr = _http_get(
                MIYOUSHE_POST, params={"post_id": post_id},
                headers=_HEADERS, timeout=post_timeout,
            )
            content = ((pr.json().get("data") or {}).get("post") or {}) \
                .get("post", {}).get("content", "") or ""
        except Exception as e:
            logger.warn(f"拉取帖子 {post_id} 失败: {e}")
            post_failed = True
            continue
        codes = extract_codes(content)
        if codes:
            logger.info(f"从帖子 {post_id} 抓到 {len(codes)} 个兑换码")
            post_date = time.strftime("%Y-%m-%d", time.localtime(ts))
            live.extend(
                {"code": c, "name": "", "source": "米游社帖子",
                 "note": "", "post_date": post_date}
                for c in codes)
            break  # 拿到一组明文码即止，不再翻帖
    return live, (post_failed and not live)


# ---------- 缓存 ----------

def _read_cache() -> tuple[list[dict], bool]:
    """返回 ``(缓存码列表, 是否命中未过期缓存)``。"""
    try:
        raw = get_store().get_setting(CACHE_KEY)
    except Exception as e:
        logger.warn(f"读兑换码缓存失败: {e}")
        return [], False
    if not raw:
        return [], False
    try:
        payload = json.loads(raw)
        if time.time() - int(payload.get("fetched_at", 0)) < CACHE_TTL:
            return payload.get("codes") or [], True
    except ValueError:
        logger.warn("兑换码缓存损坏，重新抓取")
    return [], False


# ---------- 合并与汇总 ----------

def merge_codes(static: list[dict], live: list[dict]) -> list[dict]:
    """静态优先合并，按码去重（静态条目不被实时覆盖）。"""
    seen: set[str] = set()
    out: list[dict] = []
    for entry in static + live:
        code = str(entry.get("code", "")).strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append({**entry, "code": code})
    return out


def collect_codes() -> dict:
    """
    汇总静态库 + 实时（含缓存）。

    返回 ``{"codes": [...], "source": str, "status": "ok|empty|failed|expired",
    "version": str}``；任何一步异常都降级为可读状态，不向外抛。
    """
    lib = load_static_library()
    version = lib["game_version"] or "当前版本"
    today = date.today()
    static_active = _active_static(lib["codes"], today)
    static_total = len(lib["codes"])

    cached, cache_hit = _read_cache()
    live: list[dict] = []
    fetch_failed = False
    if cache_hit:
        live = cached
    else:
        deadline = time.monotonic() + TOTAL_BUDGET
        live, fetch_failed = _fetch_live(deadline)
        if live:
            try:
                get_store().set_setting(
                    CACHE_KEY,
                    json.dumps({"fetched_at": int(time.time()), "codes": live},
                               ensure_ascii=False),
                )
            except Exception as e:
                logger.warn(f"写兑换码缓存失败: {e}")

    merged = merge_codes(static_active, live)

    if merged:
        if static_active and live:
            source = "静态+实时"
        elif static_active:
            source = "静态"
        else:
            source = "缓存" if cache_hit else "米游社"
        return {"codes": merged, "source": source, "status": "ok", "version": version}

    if static_total > 0 and not static_active:
        status = "expired"
    elif fetch_failed:
        status = "failed"
    else:
        status = "empty"
    return {"codes": [], "source": "", "status": status, "version": version}


def get_codes() -> tuple[list[dict], str]:
    """兼容旧调用：返回 ``(兑换码列表, 来源标签)``。"""
    result = collect_codes()
    return result["codes"], result["source"]


# ---------- 文案 ----------

def _empty_copy(version: str) -> str:
    return (
        f"{version} 暂无公开的明文兑换码。\n"
        "为什么：版本兑换码通常只在直播后一两周内有效，"
        "部分帖子还把码放在图片里，机器人读不到图片文字。\n"
        "时间预期：新码通常在版本前瞻直播后放出，可留意近期直播与官方公告。\n"
        "下一步：等官方公告放出新码后再发 #星铁兑换码 查询；"
        "平时也可以留意米游社星铁圈子的官方帖子。"
    )


def _failed_copy() -> str:
    return (
        "暂时没能连上米游社公告，兑换码列表没有取到。\n"
        "为什么：网络连接不稳定，或公告站点暂时不可用。\n"
        "下一步：稍后重发 #星铁兑换码；若连续几次都失败，"
        "可以先到米游社星铁圈子查看官方帖子。"
    )


def _expired_copy() -> str:
    return (
        "本期收录的兑换码都已过有效期。\n"
        "为什么：版本兑换码一般只保留一两周，过期后无法再领取。\n"
        "下一步：等官方放出新码后，再发 #星铁兑换码 查询。"
    )


def format_codes(codes: list[dict], source: str = "", status: str = "ok",
                 version: str = "") -> str:
    """格式化成 QQ 文本；空 / 失败 / 过期各走独立文案。"""
    version = version or "当前版本"

    if status == "failed":
        return _failed_copy()
    if status == "expired":
        return _expired_copy()
    if not codes:
        return _empty_copy(version)

    lines = [f"星穹铁道兑换码（{version}，复制后到游戏内：左上角手机菜单 → 右上角「…」→ 兑换码 粘贴领取）："]
    for c in codes:
        code = c["code"]
        name = f" {c['name']}" if c.get("name") else ""
        validity = ""
        vf = str(c.get("valid_from") or "")
        vt = str(c.get("valid_to") or "")
        if vf or vt:
            validity = f"（有效期 {vf or '—'} ~ {vt or '—'}）"
        else:
            # 实时抓取码不带有效期字段：标注来源帖日期，临期口径以官方公告为准，不编造过期时间
            post_date = str(c.get("post_date") or "")
            validity = (f"（来源帖 {post_date}，临期以官方公告为准）"
                        if post_date else "（有效期以官方公告为准）")
        lines.append(f"  {code}{name}{validity}")
    if source:
        lines.append("")
        lines.append(f"（来源：{source}，6 小时内重复查询不重新抓取）")
    lines.append("兑换码是否可用及有效期以官方公告 / 游戏内为准，本列表仅供参考。")
    return "\n".join(lines)
