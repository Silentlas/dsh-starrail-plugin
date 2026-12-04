"""
深渊好友排名（0.4.1 工作包）

数据边界（重要）：
- 米游社 record 接口不开放「好友战绩列表」，本仓库也不保存他人凭证，
  因此当前版本实现为 **本 QQ 已绑定的多个账号之间** 的深渊对比排名。
- 不编造任何好友 / 他人数据；若后续拿到官方好友战绩接口或额外凭证，
  再在本模块扩展外部账号接入，排名口径（``rank_entries``）保持不变。

排名口径：当期忘却之庭，先按总星数降序，再按积分降序，回合数少者靠前；
凭证不足 / 查询失败的账号排在末尾并写明原因，不参与名次。
"""
from dataclasses import dataclass

from ..api.abyss import get_challenge
from ..api.client import MhyApiError, MhyClient
from ..api.config import DEFAULT_REGION
from ..bind.cred import can_query_records, detect_cred_level
from ..registry import Request, Result, register
from ..utils.logger import Logger
from ..utils.store import Account, get_store

logger = Logger("AbyssFriends")


@dataclass
class FriendEntry:
    """一个参与排名的账号条目"""

    nickname: str
    uid: str
    stars: int = 0
    max_stars: int = 0
    score: int = 0
    rounds: int = 0
    eligible: bool = True
    reason: str = ""


def _safe_int(v, default: int = 0) -> int:
    if v is None:
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def rank_entries(entries: list[FriendEntry]) -> list[FriendEntry]:
    """
    排名：可排名账号在前，按 星数↓ → 积分↓ → 回合↑ 排序；
    不可比账号保持原顺序附在末尾。返回新列表，不改入参。
    """
    eligible = [e for e in entries if e.eligible]
    blocked = [e for e in entries if not e.eligible]
    eligible.sort(key=lambda e: (-e.stars, -e.score, e.rounds))
    return eligible + blocked


def _entry_from_raw(nickname: str, uid: str, raw: dict) -> FriendEntry:
    raw = raw or {}
    stars = _safe_int(raw.get("total_stars") or raw.get("star"))
    max_stars = _safe_int(raw.get("max_stars") or raw.get("max_total_stars"))
    score = raw.get("score")
    if score is None:
        score = raw.get("total_score")
    rounds = _safe_int(raw.get("total_round") or raw.get("round_num"))
    return FriendEntry(
        nickname=nickname, uid=uid,
        stars=stars, max_stars=max_stars,
        score=_safe_int(score), rounds=rounds,
    )


def _friendly_abyss_error(e: MhyApiError) -> str:
    if e.retcode in (10041, 10102):
        return "战绩未公开，或登录凭证与当前设备不一致"
    if e.retcode == MhyApiError.RETCODE_NETWORK:
        return "网络请求失败，请稍后重试"
    if e.retcode == MhyApiError.RETCODE_NON_JSON:
        return "接口返回内容异常，暂时不可用"
    return e.message or "查询失败"


def format_friend_ranking(entries: list[FriendEntry]) -> str:
    """排名结果 → QQ 文本。"""
    lines = ["深渊好友排名（当期忘却之庭）"]
    rank = 0
    for entry in entries:
        if not entry.eligible:
            continue
        rank += 1
        head = f"{rank}. {entry.nickname}"
        if entry.uid:
            head += f"（UID {entry.uid}）"
        detail_parts = []
        if entry.max_stars:
            detail_parts.append(f"{entry.stars}/{entry.max_stars} 星")
        elif entry.stars:
            detail_parts.append(f"{entry.stars} 星")
        if entry.score:
            detail_parts.append(f"积分 {entry.score}")
        if entry.rounds:
            detail_parts.append(f"回合 {entry.rounds}")
        lines.append(f"{head}：" + (" · ".join(detail_parts) or "暂无战绩"))

    blocked = [e for e in entries if not e.eligible]
    if blocked:
        lines.append("—— 暂不可比 ——")
        for entry in blocked:
            lines.append(f"· {entry.nickname}" + (f"（UID {entry.uid}）" if entry.uid else "")
                         + f"：{entry.reason}")

    lines.append("")
    lines.append("数据边界：当前版本仅对比本 QQ 已绑定的账号；米游社未开放好友战绩接口，"
                 "暂不支持查询 QQ 好友或他人深渊数据，未编造外部数据。")
    return "\n".join(lines)


def _list_bind_accounts(qq_id: str) -> list[Account]:
    """取本 QQ 全部绑定账号；老库只有 user_bind 镜像时包成单账号列表。"""
    store = get_store()
    accounts = store.list_accounts(qq_id)
    if accounts:
        return accounts
    bind = store.get_user_bind(qq_id)
    if bind and bind.uid:
        return [Account(
            qq_id=qq_id, seq=1, cookie=bind.cookie, uid=bind.uid,
            region=bind.region, nickname=bind.nickname,
            device_id=bind.device_id, cred_level=bind.cred_level,
        )]
    return []


def _handle_abyss_friends(req: Request) -> Result:
    accounts = _list_bind_accounts(req.user_id)
    if not accounts:
        return Result(False,
            "你还没有绑定账号，暂无可对比的深渊记录。\n"
            "下一步：发送 #星铁绑定uid <UID>；完整体验数据可再私聊 #星铁扫码登录。")

    entries: list[FriendEntry] = []
    for acc in accounts:
        level = detect_cred_level(acc.cookie or "")
        if not can_query_records(level):
            entries.append(FriendEntry(
                nickname=acc.nickname or "未命名开拓者", uid=acc.uid or "",
                eligible=False, reason="基础体验凭证，查不到战绩记录",
            ))
            continue
        try:
            client = MhyClient(acc.cookie, device_id=acc.device_id)
            raw = get_challenge(
                client, acc.uid, acc.region or DEFAULT_REGION,
                schedule_type=1, mode="hall",
            )
            entries.append(_entry_from_raw(
                acc.nickname or "未命名开拓者", acc.uid or "", raw,
            ))
        except MhyApiError as e:
            logger.warn(f"好友排名查询失败 uid={acc.uid}: {e.message}")
            entries.append(FriendEntry(
                nickname=acc.nickname or "未命名开拓者", uid=acc.uid or "",
                eligible=False, reason=_friendly_abyss_error(e),
            ))
        except Exception as e:
            logger.error("好友排名未预期异常", e)
            entries.append(FriendEntry(
                nickname=acc.nickname or "未命名开拓者", uid=acc.uid or "",
                eligible=False, reason="查询失败，请稍后重试",
            ))

    ranked = rank_entries(entries)
    return Result(True, format_friend_ranking(ranked))


register(
    ("星铁深渊好友", "星铁深渊排行", "星铁好友深渊"),
    _handle_abyss_friends,
    help_line="#星铁深渊好友 - 已绑定账号之间的深渊星级/回合排名（暂不支持外部好友数据）",
    group="练度",
)
