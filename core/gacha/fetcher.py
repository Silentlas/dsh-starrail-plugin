"""
抽卡记录拉取：分页 + 增量去重 + 逐页落库 + 限时断点。

注意：
- 抽卡接口（getGachaLog）只要 authkey，不需要 Cookie 也不需要 DS 签名，
  所以这里不共用 core.api.client.MhyClient，单独用 requests 发。
- 翻页靠 end_id（上一页最后一条记录的 id），不是页码。
- 请求间隔 ≥ REQUEST_INTERVAL（与全局一致）；首页不 sleep（R2-6）。
- 总时长上限 FETCH_TOTAL_TIMEOUT，单页 PAGE_TIMEOUT；超时立即返回已落库部分。
- 单池失败不中断其它池（GAC-08）。
- 断点续拉：以库内已有记录 id 集合为边界——从最新往旧翻，先穿过已同步的
  新前缀，拉到新记录后再撞已知边界才停；下次再发链接补增量，不重复拉全量。
"""
import time
from typing import Optional

import requests

from . import config as gconfig
from .region import resolve_region_game_biz
from ..api.config import REQUEST_INTERVAL
from ..utils.logger import Logger
from ..utils.store import Store, get_store

logger = Logger("GachaFetch")


class GachaApiError(Exception):
    """抽卡接口错误，message 是给用户看的人话"""

    def __init__(self, retcode: int, message: str, fatal: bool = False):
        self.retcode = retcode
        self.message = message
        # fatal=True 表示 authkey 失效类错误，应中断整个拉取
        self.fatal = fatal
        super().__init__(f"[{retcode}] {message}")


def _friendly(retcode: int, message: str) -> str:
    if retcode == 10001:
        return "链接已失效（authkey 过期），请回到米游社重新复制抽卡记录链接"
    if retcode == -110 or retcode == 429:
        return "请求过于频繁，请稍后再试"
    if retcode == -100:
        return "authkey 无效，请重新复制链接"
    return message or f"米游社返回错误码 {retcode}"


def _fetch_page(authkey: str, gacha_type: str, end_id: str,
                region: str, game_biz: str) -> dict:
    """拉一页，返回原始 data 字典"""
    params = {
        "authkey": authkey,
        "authkey_ver": 1,
        "sign_type": 2,
        "game_biz": game_biz,
        "lang": "zh-cn",
        "region": region,
        "gacha_type": gacha_type,
        "size": gconfig.PAGE_SIZE,
    }
    if end_id:
        params["end_id"] = end_id

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": "https://webstatic.mihoyo.com/",
    }

    try:
        resp = requests.get(
            gconfig.URL_GACHA_LOG, params=params, headers=headers,
            timeout=gconfig.PAGE_TIMEOUT,
        )
        data = resp.json()
    except (requests.RequestException, ValueError) as e:
        logger.error(f"抽卡接口请求失败: {e}")
        raise GachaApiError(-1, "网络请求失败，请稍后重试", fatal=False)

    retcode = data.get("retcode", -1)
    if retcode != 0:
        msg = _friendly(retcode, data.get("message", ""))
        logger.warn(f"抽卡接口错误: retcode={retcode}")
        # 10001 / -100 是 authkey 失效，fatal；其它（429 等）单池失败可继续
        fatal = retcode in (10001, -100)
        raise GachaApiError(retcode, msg, fatal=fatal)
    return data.get("data", {}) or {}


def _known_ids(store: Store, uid: str) -> set[str]:
    """库内已有记录 id 集合（断点去重边界）"""
    if not uid:
        return set()
    return {str(r.get("id", "")) for r in store.load_gacha_records(uid)}


def fetch_pool(store: Store, authkey: str, gacha_type: str,
               region: str = gconfig.DEFAULT_REGION,
               game_biz: str = gconfig.DEFAULT_GAME_BIZ,
               deadline: float = 0.0) -> tuple[int, str, bool, str]:
    """
    拉单个卡池，逐页落库。
    deadline: 本次拉取的截止时间戳（time.time() + FETCH_TOTAL_TIMEOUT）；0 表示不限制。
    返回 (本次新增条数, uid, truncated, 本次拉到的最旧记录时间)。
      truncated=True 表示超时截断，数据不完整。
    """
    added = 0
    uid = ""
    known: set[str] = set()
    end_id = ""
    truncated = False
    last_time = ""
    found_new = False  # 本池本次是否已拉到过新记录

    for page in range(gconfig.MAX_PAGES):
        # 总时长上限检查
        if deadline and time.time() > deadline:
            truncated = True
            logger.warn(f"卡池 {gconfig.POOL_NAMES.get(gacha_type, gacha_type)} 超时截断")
            break

        # 首次请求不 sleep；翻页之间才节流（R2-6）
        if page > 0:
            time.sleep(REQUEST_INTERVAL)

        data = _fetch_page(authkey, gacha_type, end_id=end_id,
                           region=region, game_biz=game_biz)
        items = data.get("list") or []
        if not items:
            break

        if not uid:
            uid = next((it.get("uid", "") for it in items if it.get("uid")), "")
            known = _known_ids(store, uid)

        # 整页都已存在：
        # - 若本次已拉到过新记录，说明已追到旧边界，更旧的记录库里也有，提前停止；
        # - 若还在已同步的新前缀里（上次从中间截断），继续往旧翻才能接上断点。
        page_ids = [str(it.get("id", "")) for it in items]
        if known and all(gid in known for gid in page_ids if gid):
            if found_new:
                logger.debug(f"卡池 {gacha_type} 命中已有记录边界，提前停止")
                break
            end_id = items[-1].get("id", "")
            if len(items) < gconfig.PAGE_SIZE:
                break
            continue

        # 逐页落库（INSERT OR IGNORE 按官方 id 去重）
        added += store.save_gacha_records(uid, items)
        known.update(gid for gid in page_ids if gid)
        found_new = True

        last_time = items[-1].get("time", "") or last_time
        end_id = items[-1].get("id", "")
        if not end_id:
            break
        if len(items) < gconfig.PAGE_SIZE:
            break

    logger.debug(
        f"卡池 {gconfig.POOL_NAMES.get(gacha_type, gacha_type)} 新增 {added} 条"
        + ("（超时截断）" if truncated else "")
    )
    return added, uid, truncated, last_time


def fetch_all(authkey: str,
              gacha_types: Optional[tuple[str, ...]] = None,
              region: str = gconfig.DEFAULT_REGION,
              game_biz: str = gconfig.DEFAULT_GAME_BIZ
              ) -> tuple[dict[str, int], str, bool, list[str], dict[str, str]]:
    """
    拉取所有卡池并逐页落库。
    返回 ({pool_name: 新增条数}, uid, any_truncated, failed_pools, reached_time)。
      any_truncated: 任一池超时截断
      failed_pools: 拉取失败的池名列表（authkey 失效类错误会直接抛出，不进此列表）
      reached_time: {pool_name: 本次拉到的最旧记录时间}，用于断点提示文案
    """
    types = gacha_types or gconfig.DEFAULT_GACHA_TYPES
    store = get_store()
    # 防御性规范化：命令层已规范化一次，这里兜底直接调用方传入的脏值；
    # 非法 / 缺省回落国服默认，合法取值透传。
    # 待真机：国际服拉取端点 host（当前为国服 api-takumi 域）尚未按区服切换，
    # 需拿到国际服真机样本后再补 host 选择逻辑，离线不臆造。
    region, game_biz = resolve_region_game_biz(region, game_biz)
    added_by_pool: dict[str, int] = {}
    reached_time: dict[str, str] = {}
    final_uid = ""
    any_truncated = False
    failed_pools: list[str] = []

    deadline = time.time() + gconfig.FETCH_TOTAL_TIMEOUT

    for gt in types:
        pool_name = gconfig.POOL_NAMES.get(gt, gt)
        try:
            added, uid, truncated, last_time = fetch_pool(
                store, authkey, gt, region, game_biz, deadline
            )
        except GachaApiError as e:
            if e.fatal:
                # authkey 失效类错误，中断整个拉取
                raise
            # 单池失败（429/网络抖动等）不影响其它池，记录后继续
            logger.warn(f"卡池 {pool_name} 拉取失败（继续其它池）: {e}")
            failed_pools.append(pool_name)
            added_by_pool[pool_name] = 0
            continue

        if truncated:
            any_truncated = True
        if uid and not final_uid:
            final_uid = uid

        added_by_pool[pool_name] = added
        if last_time:
            reached_time[pool_name] = last_time

    return added_by_pool, final_uid, any_truncated, failed_pools, reached_time
