"""米游社 wiki 文本检索兜底（只读、免凭证、单次不重试）。

口径（红线 §五 / 契约 §二）：
- 本地索引未收录时才调用；任何异常 / 非 200 / 解析为空一律返回 None，不抛给命令层；
- 不重试、不打凭证；站点根地址与角色一览页路径与 guide 模块已验证口径对齐；
- 当前只接角色一览锚点；光锥 / 遗器的 wiki 一览锚点 ID 待补，返回 None。

注意：本模块不编造检索结果；解析不到标题即视为未收录。
"""
from __future__ import annotations

import html
import re
import time

from ..utils import http as http_layer
from ..utils.logger import Logger

logger = Logger("Atlas.Wiki")

# 浏览器 UA（避免被站点默认拦截）
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# WIKI 站点根地址（与 core.guide.config 同一已验证站点）
WIKI_BASE = "https://www.miyoushe.com"
# 角色一览词条：页面内含角色名 → 词条 ID 锚点表
WIKI_LISTING_PATH = "/sr/wiki/content/814/detail"
WIKI_DETAIL_PATH = "/sr/wiki/content/{cid}/detail"

REQUEST_TIMEOUT = 4.0
INDEX_CACHE_TTL = 30 * 60

_ANCHOR_RE = re.compile(
    r'<a[^>]+href="[^"]*?/sr/wiki/content/(\d+)/detail[^"]*"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")

_index: dict[str, str] = {}
_index_at = 0.0


def _strip_fragment(fragment: str) -> str:
    text = _TAG_RE.sub("", fragment)
    return html.unescape(text).strip()


def _load_listing() -> dict[str, str]:
    """拉取角色一览页，返回 {角色名: 词条 ID}；失败抛异常由调用方兜底。"""
    global _index, _index_at
    if _index and (time.monotonic() - _index_at) < INDEX_CACHE_TTL:
        return _index

    url = WIKI_BASE + WIKI_LISTING_PATH
    resp = http_layer.get(url, headers={"User-Agent": BROWSER_UA,
                                        "Accept": "text/html,*/*"},
                          timeout=REQUEST_TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"wiki 一览页 HTTP {resp.status_code}")

    mapping: dict[str, str] = {}
    for cid, fragment in _ANCHOR_RE.findall(resp.text or ""):
        name = _strip_fragment(fragment)
        if name and cid:
            mapping.setdefault(name, cid)
    if not mapping:
        raise RuntimeError("wiki 一览页锚点解析为空")

    _index, _index_at = mapping, time.monotonic()
    return _index


def lookup(keyword: str, kind: str = "") -> dict | None:
    """按关键字检索 wiki 词条；命中返回 {"title", "url", "kind"}，否则 None。

    目前仅角色类目接一览锚点；光锥 / 遗器待补锚点后返回 None。
    """
    target = str(keyword or "").strip()
    if not target:
        return None
    if kind != "character":
        return None

    try:
        mapping = _load_listing()
    except Exception as e:  # noqa: BLE001 - 兜底检索不许外抛
        logger.debug(f"wiki 一览页跳过: {type(e).__name__}")
        return None

    cid = mapping.get(target)
    if not cid:
        contains = [n for n in mapping if target in n or n in target]
        if len(contains) == 1:
            cid = mapping[contains[0]]
            target = contains[0]
    if not cid:
        return None

    return {
        "title": target,
        "url": WIKI_BASE + WIKI_DETAIL_PATH.format(cid=cid),
        "kind": kind,
    }
