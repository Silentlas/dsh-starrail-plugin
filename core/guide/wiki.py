"""
米游社 WIKI 攻略词条抓取与文本整理。

- 角色名 → 词条 ID：一览页锚点表解析（内存缓存，TTL 见 config）；
- 词条详情页：HTML 转纯文本后按分区关键词抽取；
- 任何分区抽不到就留空，卡片展示「—」，**不补写编造条目**；

故障三分类（P0-3）：
  - :class:`GuideNetworkError` —— 连接失败 / 超时 / 非 200：网络或站点不可达；
  - :class:`GuideParseError` —— 响应可访问但解析为空（SPA 空壳 / 页面结构变更）；
  - 返回 ``None`` —— 索引内无该角色词条（不是故障）。

离线兜底：成功解析的正文落本地快照；网络 / 解析故障时，快照在 TTL 内直接返回，
标注「离线缓存」，不回源、不编造条目。
"""
from __future__ import annotations

import html
import json
import os
import re
import time
from pathlib import Path

from ..utils import budget, http as http_layer
from ..utils.logger import Logger
from . import config

logger = Logger("Guide.Wiki")

# 单次 GET 超时下限：剩余预算不足该值时不再发起请求，直接走降级
_MIN_GET_TIMEOUT = 1.0


class GuideError(Exception):
    """攻略数据源异常基类（给上层归类用，message 不直接面向用户）。"""


class GuideNetworkError(GuideError):
    """网络 / 站点不可达：连接异常、超时、非 200 响应。"""


class GuideParseError(GuideError):
    """响应可访问但解析不出有效内容（客户端渲染空壳 / 页面结构变更）。"""


# 一览页锚点：<a href=".../sr/wiki/content/1298/detail...">...名字...</a>
_ANCHOR_RE = re.compile(
    r'<a[^>]+href="[^"]*?/sr/wiki/content/(\d+)/detail[^"]*"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_CLOSE_RE = re.compile(r"<br\s*/?>|</p>|</div>|</tr>|</h[1-6]>|</li>", re.I)
_SCRIPT_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.I | re.DOTALL)
# h 标签标题 → Markdown 标题行，便于后续按小节切分
_HEADING_TAG_RE = re.compile(r"<h[1-6][^>]*>(.*?)</h[1-6]>", re.I | re.DOTALL)

# 标题行：Markdown # 标题；或整行仅为【xxx】小节名（带正文的【部位】词条不算标题）
_HEADING_RE = re.compile(r"^(#+\s*|【[^】]+】$)")

_BUCKET_KEYWORDS = (
    ("lightcone", ("光锥",)),
    ("relics", ("遗器", "隧洞", "饰品")),
    ("teams", ("配队", "阵容", "队伍")),
    ("traces", ("行迹", "天赋", "加点")),
)

# 主词条 / 副词条标记行
_STAT_MARK_RE = re.compile(r"※?\s*(主词条|副词条)")
_STAT_LINE_RE = re.compile(r"【[^】]+】")

_index: dict[str, str] = {}
_index_at = 0.0

# 攻略正文短 TTL 内存缓存（秒）：与角色索引缓存同口径，避免同一短窗口内重复拉同一词条；
# 只缓存成功解析的正文，网络 / 解析失败不写入。缓存命中不发起请求、不占用命令预算。
GUIDE_CACHE_TTL = 5 * 60
_guide_cache: dict[str, tuple[float, dict]] = {}


def _strip_fragment(fragment: str) -> str:
    """锚点片段去标签 + 实体反转义，得到角色名。"""
    text = _TAG_RE.sub("", fragment)
    return html.unescape(text).strip()


def _budget_timeout() -> float:
    """按命令剩余预算收窄本次 GET 超时（预留渲染 / 上传余量）。

    返回 0.0 表示预算已耗尽，调用方应直接抛 :class:`GuideError` 降级，
    不再发起网络请求；未走 ``budget.begin()`` 时 ``remaining()`` 回退
    为命令总预算，不会把超时压成 0。
    """
    left = budget.remaining() - config.BUDGET_RESERVE
    if left <= 0:
        return 0.0
    return min(config.REQUEST_TIMEOUT, max(_MIN_GET_TIMEOUT, left))


# ---------- 离线快照（本地兜底） ----------


def _offline_dir() -> Path | None:
    """攻略快照目录解析。

    隔离口径：
      - 环境变量 ``STARRAIL_GUIDE_CACHE_DIR`` 显式指定时优先采用（测试隔离钩子）；
      - 运行态（roost 下发 dataDir，库路径不在项目回退库）→ ``<dataDir>/cache/guide``；
      - 调试 / 测试回退态（库路径等于回退库）→ 返回 ``None``，关闭磁盘快照层，
        避免单测读到上一次运行残留的共享快照、破坏故障分支隔离；
      - 任何解析异常都返回 ``None``，不抛。
    """
    env_dir = os.environ.get(config.GUIDE_CACHE_DIR_ENV)
    if env_dir:
        return Path(env_dir)
    try:
        from ..utils import store
        db_path = Path(store.get_store().db_path)
        if db_path.resolve() == store._FALLBACK_DB.resolve():
            return None
        return db_path.parent / config.OFFLINE_CACHE_DIR
    except Exception:  # noqa: BLE001 - 离线目录兜底不许抛
        return None


def _safe_key(name: str) -> str:
    """角色名 → 快照文件名安全片段。"""
    return re.sub(r"[^\w一-龥-]", "_", (name or "").strip())


def _load_offline(name: str) -> dict | None:
    """读取 TTL 内的本地攻略快照；无快照 / 过期 / 损坏 / 磁盘层关闭返回 None（不抛）。"""
    key = _safe_key(name)
    if not key:
        return None
    dir_path = _offline_dir()
    if dir_path is None:
        return None
    path = dir_path / f"{key}.json"
    try:
        if not (path.exists() and path.is_file() and path.stat().st_size > 0):
            return None
        age = time.time() - path.stat().st_mtime
        if age > config.OFFLINE_CACHE_TTL:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("name"):
            data["offline"] = True
            return data
    except (OSError, ValueError):
        logger.debug("攻略离线快照读取失败，忽略本地副本")
    return None


def _save_offline(guide: dict) -> None:
    """成功解析的正文落本地快照；落盘失败只记日志，不影响主流程。"""
    name = str(guide.get("name") or "").strip()
    key = _safe_key(name)
    if not key:
        return
    dir_path = _offline_dir()
    if dir_path is None:
        return
    try:
        path = dir_path / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = dict(guide)
        snapshot.pop("offline", None)
        path.write_text(
            json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        logger.warn(f"攻略离线快照落盘失败: {type(e).__name__}")


# ---------- 索引：HTML 锚点 → wiki 接口降级 ----------


def _parse_anchors(page: str) -> dict[str, str]:
    """从一览页 HTML 抽取 {角色名: 词条 ID}；空壳页返回空 dict。"""
    mapping: dict[str, str] = {}
    for cid, fragment in _ANCHOR_RE.findall(page):
        name = _strip_fragment(fragment)
        if name and cid:
            mapping.setdefault(name, cid)
    return mapping


def _parse_api_list(data: object) -> dict[str, str]:
    """解析 wiki 列表接口 JSON；兼容常见 {data:{list:[...]}} 形态。

    接口契约（路径前缀 / 鉴权参数）本轮未在离线环境取证成功；解析不出就返回空 dict，
    由上层按解析失败降级，不编造词条。
    """
    mapping: dict[str, str] = {}
    items: list = []
    if isinstance(data, dict):
        payload = data.get("data")
        if isinstance(payload, dict):
            items = payload.get("list") or payload.get("items") or []
        elif isinstance(payload, list):
            items = payload
    for it in items:
        if not isinstance(it, dict):
            continue
        cid = str(it.get("content_id") or it.get("id") or "")
        name = str(it.get("title") or it.get("name") or "").strip()
        if cid and name:
            mapping.setdefault(name, cid)
    return mapping


def _fetch_html_index() -> dict[str, str]:
    """拉取静态一览页；网络 / 非 200 抛 :class:`GuideNetworkError`；解析结果可为空。"""
    url = config.WIKI_BASE + config.WIKI_LISTING_PATH
    headers = {"User-Agent": config.BROWSER_UA, "Accept": "text/html,*/*"}
    timeout = _budget_timeout()
    if timeout <= 0:
        raise GuideError("命令预算已耗尽，跳过索引拉取")
    try:
        resp = http_layer.get(url, headers=headers, timeout=timeout)
    except Exception as e:  # noqa: BLE001 - 网络层各类异常统一归类
        logger.warn(f"攻略角色索引拉取失败: {type(e).__name__}")
        raise GuideNetworkError("wiki 索引拉取失败") from e

    if resp.status_code != 200:
        raise GuideNetworkError(f"wiki 索引返回 HTTP {resp.status_code}")
    return _parse_anchors(resp.text or "")


def _fetch_api_index() -> dict[str, str]:
    """接口降级：HTML 空壳时尝试 wiki 列表接口；任何失败返回空 dict（不抛）。"""
    url = config.WIKI_API_BASE + config.WIKI_API_LIST_PATH
    headers = {"User-Agent": config.BROWSER_UA, "Accept": "application/json,*/*"}
    try:
        resp = http_layer.get(url, headers=headers,
                              timeout=min(config.REQUEST_TIMEOUT, 3.0))
    except Exception as e:  # noqa: BLE001
        logger.debug(f"攻略索引接口降级跳过: {type(e).__name__}")
        return {}
    if resp.status_code != 200:
        return {}
    parse = getattr(resp, "json", None)
    if not callable(parse):
        return {}
    try:
        return _parse_api_list(parse())
    except (ValueError, AttributeError):
        return {}


def _load_index() -> dict[str, str]:
    """拉取角色一览索引；HTML 空壳时走接口降级；两级都空抛 :class:`GuideParseError`。"""
    global _index, _index_at
    if _index and (time.monotonic() - _index_at) < config.INDEX_CACHE_TTL:
        return _index

    html_map = _fetch_html_index()
    if html_map:
        _index, _index_at = html_map, time.monotonic()
        return _index

    api_map = _fetch_api_index()
    if api_map:
        _index, _index_at = api_map, time.monotonic()
        return _index

    raise GuideParseError("wiki 索引解析为空（页面可能为客户端渲染）")


def _resolve(name: str) -> str | None:
    """按名字解析词条 ID：先精确，再唯一包含匹配；无命中返回 None。"""
    mapping = _load_index()
    target = (name or "").strip()
    if not target:
        return None
    if target in mapping:
        return mapping[target]
    contains = [n for n in mapping if target in n or n in target]
    if len(contains) == 1:
        return mapping[contains[0]]
    return None


def _html_to_lines(page: str) -> list[str]:
    """详情页 HTML → 去标签后的非空文本行。"""
    page = _SCRIPT_RE.sub("", page)
    page = _HEADING_TAG_RE.sub(
        lambda m: "\n### " + _strip_fragment(m.group(1)) + "\n", page)
    page = _BLOCK_CLOSE_RE.sub("\n", page)
    page = _TAG_RE.sub("", page)
    page = html.unescape(page)
    lines: list[str] = []
    for raw in page.splitlines():
        line = raw.strip()
        if line:
            lines.append(line)
    return lines


def _parse_detail(page: str, name: str, url: str) -> dict:
    """从详情页文本抽取攻略分区；抽不到的分区留空列表。"""
    lines = _html_to_lines(page)
    buckets: dict[str, list[str]] = {
        "lightcones": [], "relics": [], "stats": [], "teams": [], "traces": [],
    }
    intro: list[str] = []
    current = ""

    for line in lines:
        heading = _HEADING_RE.match(line)
        if heading:
            current = ""
            for bucket, keywords in _BUCKET_KEYWORDS:
                if any(k in line for k in keywords):
                    current = bucket
                    break
            continue

        if _STAT_MARK_RE.search(line):
            current = "stats"
            continue

        if _STAT_LINE_RE.search(line):
            buckets["stats"].append(line)
            continue

        # 跳过纯推荐指数 / 词条评分噪声行
        if "推荐指数" in line or re.fullmatch(r"[★☆☆☆☆]+", line):
            continue

        if current == "lightcone":
            buckets["lightcones"].append(line)
        elif current == "relics":
            buckets["relics"].append(line)
        elif current == "teams":
            buckets["teams"].append(line)
        elif current == "traces":
            buckets["traces"].append(line)
        elif current == "stats":
            buckets["stats"].append(line)
        elif not intro:
            intro.append(line)

    return {
        "name": name,
        "url": url,
        "role": " / ".join(intro[:2]),
        "lightcones": buckets["lightcones"][:config.MAX_LINES],
        "relics": buckets["relics"][:config.MAX_LINES],
        "stats": buckets["stats"][:config.MAX_LINES],
        "teams": buckets["teams"][:config.MAX_LINES],
        "traces": buckets["traces"][:config.MAX_LINES],
    }


def _fetch_detail(cid: str, name: str) -> dict | None:
    """拉取并解析词条正文；网络故障抛 :class:`GuideNetworkError`；空词条返回 None。"""
    url = config.WIKI_BASE + config.WIKI_DETAIL_PATH.format(cid=cid)
    headers = {"User-Agent": config.BROWSER_UA, "Accept": "text/html,*/*"}
    timeout = _budget_timeout()
    if timeout <= 0:
        logger.warn("攻略词条拉取跳过：命令预算已耗尽")
        raise GuideError("命令预算已耗尽，跳过词条拉取")
    try:
        resp = http_layer.get(url, headers=headers, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        logger.warn(f"攻略词条拉取失败: {type(e).__name__}: {e}")
        raise GuideNetworkError("wiki 词条拉取失败") from e

    if resp.status_code != 200:
        raise GuideNetworkError(f"wiki 词条返回 HTTP {resp.status_code}")

    guide = _parse_detail(resp.text or "", name, url)
    # 全部分区为空视为无效词条，不发卡
    if not any((guide["lightcones"], guide["relics"], guide["stats"],
                guide["teams"], guide["traces"], guide["role"])):
        return None

    guide["fetched_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime())
    guide["source"] = "米游社 wiki（开拓者笔记，玩家共同维护）"
    return guide


def fetch_guide(name: str) -> dict | None:
    """
    抓取单个角色的攻略词条。

    返回整理后的 dict；角色在 wiki 无词条时返回 None。
    网络 / 解析失败抛 :class:`GuideError` 子类，由命令层按三分类兜底；
    本地存在 TTL 内离线快照时直接返回快照（``offline=True``），不回源。
    """
    try:
        cid = _resolve(name)
    except (GuideNetworkError, GuideParseError):
        snap = _load_offline(name)
        if snap is not None:
            return snap
        raise

    if not cid:
        return None

    cached = _guide_cache.get(cid)
    if cached is not None and (time.monotonic() - cached[0]) < GUIDE_CACHE_TTL:
        logger.info(f"攻略正文缓存命中: {name} ({cid})")
        return dict(cached[1])

    try:
        guide = _fetch_detail(cid, name)
    except (GuideNetworkError, GuideParseError):
        snap = _load_offline(name)
        if snap is not None:
            return snap
        raise

    if guide is None:
        return None

    _guide_cache[cid] = (time.monotonic(), guide)
    _save_offline(guide)
    return guide
