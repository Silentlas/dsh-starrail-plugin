"""
公开面板接口：请求、解析、缓存、多源 fallback（P1-7 备源接入点）
本模块不需要任何 Cookie，只要 UID
"""
import http.client
import json
import ssl
import time

import requests

from ..utils import http as http_layer
from ..utils.logger import Logger
from ..utils.store import get_store
from . import enka
from .config import (
    BROWSER_UA, CACHE_TTL, DATA_SOURCES, REQUEST_TIMEOUT,
    SOURCE_PRIORITY_KEY, STALE_CACHE_ALLOW_FALLBACK,
)
from .errors import MihomoError
from .model import Profile, parse_profile

logger = Logger("Character")


def _fetch_mihomo(uid: str, source: dict) -> dict:
    """主源（mihomo 解析后 JSON）：请求与结构校验。"""
    url = source["url_template"].format(uid=uid)
    headers = {
        "User-Agent": BROWSER_UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://mihomo.me/",
    }
    try:
        resp = http_layer.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
    except requests.Timeout:
        raise MihomoError(f"{source['label']} 响应超时")
    except (requests.ConnectionError, ssl.SSLError,
            http.client.RemoteDisconnected):
        raise MihomoError(f"{source['label']} 网络连接失败")
    except requests.RequestException as e:
        logger.warn(f"{source['label']} 请求异常: {type(e).__name__}")
        raise MihomoError(f"{source['label']} 请求异常")

    status = resp.status_code
    if status == 404 or status == 400:
        raise MihomoError(
            "未找到该 UID 的公开角色展示。\n"
            "请确认：1) UID 是否正确；2) 该账号在米游社「我的角色-角色展示」里放了至少 1 个角色。\n"
            "设置入口：https://www.miyoushe.com/starrail/ (登录后「我的-我的角色」)",
            code=status,
        )
    if status == 429:
        raise MihomoError("第三方接口限流了，请 1 分钟后再试", code=status)
    if status != 200:
        logger.warn(f"{source['label']} 返回非 200: status={status} uid={uid}")
        raise MihomoError(f"{source['label']} 返回异常（HTTP {status}）", code=status)

    try:
        data = resp.json()
    except ValueError:
        raise MihomoError(f"{source['label']} 返回了无法解析的内容")

    if not isinstance(data, dict) or "player" not in data:
        raise MihomoError(f"{source['label']} 返回数据结构异常")
    return data


def _fetch_from_source(uid: str, source: dict) -> dict:
    """按适配器名分发到对应备源；默认走主源解析 JSON。"""
    adapter = source.get("adapter") or "mihomo"
    if adapter == "enka":
        return enka.fetch_enka(uid, source["url_template"])
    return _fetch_mihomo(uid, source)


def get_source_priority() -> str:
    """用户手动指定的首选源名；未设置返回空串"""
    try:
        return (get_store().get_setting(SOURCE_PRIORITY_KEY) or "").strip()
    except Exception:
        return ""


def set_source_priority(name: str) -> None:
    """持久化首选源；name 为空表示清除（恢复默认顺序）"""
    store = get_store()
    if name:
        store.set_setting(SOURCE_PRIORITY_KEY, name)
    else:
        # 删 key：app_setting 没有 delete，直接置空串，读取时按空串处理
        store.set_setting(SOURCE_PRIORITY_KEY, "")


def _ordered_sources(preferred: str = None) -> list[dict]:
    """
    计算本次实际尝试的源顺序。
    preferred: 调用方显式指定的源名（如 #星铁角色 黄泉 -源 x），优先级最高。
    否则读 app_setting 里用户持久化的首选源，把它排到最前。
    """
    enabled = [s for s in DATA_SOURCES if s["enabled"]]
    if preferred:
        matched = [s for s in enabled if s["name"] == preferred]
        if not matched:
            raise MihomoError(f"未知或未启用的数据源：{preferred}")
        return matched

    saved = get_source_priority()
    if saved:
        head = [s for s in enabled if s["name"] == saved]
        rest = [s for s in enabled if s["name"] != saved]
        return head + rest
    return enabled


def fetch_raw(uid: str, source: str = None) -> dict:
    """
    拉取原始 JSON，不走缓存。
    source: 指定数据源名（如 "mihomo"）；None 时按（用户首选→默认）顺序 fallback。
    """
    enabled = _ordered_sources(preferred=source)

    errors: list[str] = []
    for src in enabled:
        try:
            data = _fetch_from_source(uid, src)
            # 备源适配器已连通但明细未就绪（缺数据表转译）：按失败处理，继续下一个
            if data.get("_enka_ready") is False:
                raise MihomoError(str(data.get("_enka_reason") or "备源明细暂不可用"))
            if len(enabled) > 1:
                logger.info(f"面板源命中：{src['label']}（uid={uid}）")
            return data
        except MihomoError as e:
            errors.append(f"{src['label']}: {e.message}")
            logger.warn(f"数据源 {src['label']} 失败，尝试下一个: {e.message}")
            continue

    # 单源时文案不说「所有数据源」，避免与实际单源现状矛盾
    if len(enabled) <= 1:
        msg = enabled[0]["label"] + " 暂时不可用：\n  " + errors[0].split(":", 1)[-1].strip()
        msg += "\n请稍后再试。"
        raise MihomoError(msg)
    raise MihomoError(
        "所有练度数据源都不可用：\n  " + "\n  ".join(errors) +
        "\n请稍后再试。"
    )


def fetch_profile(uid: str, source: str = None) -> Profile:
    """拉取并解析面板。不走缓存。"""
    data = fetch_raw(uid, source=source)
    profile = parse_profile(data)
    logger.debug(f"面板拉取成功: uid={uid} chars={len(profile.characters)}")
    return profile


def _read_stale_cache(uid: str) -> dict | None:
    """主源不可用时读取过期缓存；解析失败 / 无缓存返回 None（不抛异常）。"""
    try:
        payload, _ = get_store().get_character_cache(uid)
        if not payload:
            return None
        data = json.loads(payload)
        return data if isinstance(data, dict) else None
    except (ValueError, KeyError, TypeError) as e:
        logger.warn(f"过期缓存解析失败: {e}")
        return None


def get_profile(uid: str, force: bool = False, source: str = None) -> Profile:
    """
    带缓存：先查 store，过期再拉。
    缓存命中不打网络；连续两次调用只打一次请求。
    source: 指定数据源；None 时按优先级自动 fallback。

    P1-7 冗余口径：主源全部不可用时，若存在可解析的过期缓存，降级返回缓存
    数据并在 Profile 上标记 ``stale=True``；无缓存才按失败处理。显式指定源时
    不走缓存兜底（避免把旧数据当成指定源的结果）。
    """
    store = get_store()
    now = int(time.time())

    if not force and not source:
        payload, fetched_at = store.get_character_cache(uid)
        if payload and (now - fetched_at) < CACHE_TTL:
            try:
                return parse_profile(json.loads(payload))
            except (ValueError, KeyError) as e:
                logger.warn(f"缓存解析失败，重新拉取: {e}")

    data: dict | None = None
    stale = False
    try:
        data = fetch_raw(uid, source=source)
    except MihomoError:
        if source or not STALE_CACHE_ALLOW_FALLBACK:
            raise
        data = _read_stale_cache(uid)
        if data is None:
            raise
        stale = True
        logger.warn(f"主源不可用，回退过期缓存: uid={uid}")

    profile = parse_profile(data)
    if not profile.characters:
        # CHR-08 修复：空数据绝不写缓存，否则一次失败会缓存 30 分钟，
        # 用户看到「你没有角色」而不是「查询失败」，且无法重试
        raise MihomoError(
            "该账号没有任何公开角色展示。\n"
            "请在米游社 App「我的-我的角色-角色展示」里把要查的角色放出来，再重新查询。\n"
            "设置入口：https://www.miyoushe.com/starrail/"
        )
    if stale:
        profile.stale = True
        profile.source = "缓存兜底"
    else:
        profile.source = "公开练度源"
    # 只有有效新数据才写缓存；过期缓存兜底不刷新既有缓存
    if not stale:
        try:
            store.set_character_cache(uid, json.dumps(data, ensure_ascii=False))
        except Exception as e:
            logger.warn(f"写缓存失败: {e}")
    logger.debug(f"面板拉取成功: uid={uid} chars={len(profile.characters)} stale={stale}")
    return profile


def list_sources() -> list[dict]:
    """返回当前数据源列表（供 #星铁面板源 命令展示）"""
    return [
        {
            "name": s["name"],
            "label": s["label"],
            "enabled": s["enabled"],
            "ready": bool(s.get("ready", True)),
            "note": s.get("note", ""),
        }
        for s in DATA_SOURCES
    ]
