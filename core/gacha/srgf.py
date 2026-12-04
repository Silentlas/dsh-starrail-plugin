"""
SRGF v1.0（Star Rail GachaLog Format）导入兼容（0.4.1 功能2）。

规范口径：https://uigf.org/zh/standards/srgf
  info.uid / info.lang / info.region_time_zone / info.srgf_version …
  list[].gacha_id / gacha_type / item_id / count / time / name / item_type / rank_type / id

边界（契约 0.4.1 / 0.4.4 §6.7）：
  - SRGF v1.0 已被官方弃用，UIGF v4 是继任标准；本模块**只做导入兼容**，
    导出逻辑维持 UIGF v4 不变（见 :mod:`core.gacha.uigf`，本文件不触碰）；
  - 必填项宽容度（产品决策 0.4.4）：缺 ``gacha_id`` / ``item_id`` 的记录按空值
    兜底保留，不按 schema 强拒；缺 ``id`` / ``gacha_type`` / ``time`` 无法落库
    与排序，跳过计数；
  - 联动跃迁 ``21/22`` 现行标准枚举未收录，记录保留并在提示里标注待标准更新（GC-7）；
  - 转换后走现有存储 :meth:`core.utils.store.Store.save_gacha_records` 落库，
    不新增表结构。
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from ..registry import Request, Result, register
from ..utils.logger import Logger
from ..utils.store import get_store
from . import config as gconfig

logger = Logger("GachaSrgf")

# SRGF v1.0 卡池类型枚举（schema enum）
SRGF_GACHA_TYPES = {"1", "2", "11", "12"}
SRGF_VERSION = "v1.0"


class SrgfParseError(Exception):
    """SRGF 解析失败，message 是给用户看的人话。"""


@dataclass
class ParsedSrgf:
    uid: str
    lang: str
    records: list[dict] = field(default_factory=list)
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    srgf_version: str = ""


def _read_raw_text(raw: str) -> str:
    """入参是粘贴的 JSON 文本；若指向本机已存在的 .json 文件则读文件（本地调试用）。"""
    text = (raw or "").strip()
    if not text:
        return ""
    # 路径形态：去掉包裹引号后后缀为 .json 且文件存在
    candidate = text.strip('"').strip("'")
    if candidate.lower().endswith(".json"):
        p = Path(candidate)
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return text


def _to_str(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_srgf(raw: str) -> ParsedSrgf:
    """
    解析 SRGF v1.0 JSON 文本，转换为插件内部记录结构。

    内部记录字段与 :meth:`Store.save_gacha_records` 口径对齐：
      id / gacha_id / gacha_type / item_id / count / time / name / item_type / rank_type

    抛出 :class:`SrgfParseError`；可恢复的口径问题进 ``warnings``，不中断导入。
    """
    text = _read_raw_text(raw)
    if not text:
        raise SrgfParseError("没有收到内容。请把 SRGF v1.0 导出的 JSON 整段粘贴过来")

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as e:
        raise SrgfParseError(
            "不是有效的 JSON 文本。请复制完整的 SRGF v1.0 导出内容后重发"
        ) from e

    if not isinstance(payload, dict):
        raise SrgfParseError("JSON 结构不对：顶层应为对象")

    # 兼容识别 UIGF v4 包壳：本命令只收旧版 SRGF，不解析 UIGF 导出
    if "hkrpg" in payload or "uigf_version" in payload:
        raise SrgfParseError(
            "这份是 UIGF v4 导出文件。本命令仅兼容旧版 SRGF v1.0 导入；"
            "当前插件导出格式为 UIGF v4，无需在此转换"
        )

    info = payload.get("info")
    if not isinstance(info, dict):
        raise SrgfParseError("缺少 info 段，不是有效的 SRGF 文件")

    raw_list = payload.get("list")
    if not isinstance(raw_list, list):
        raise SrgfParseError("缺少 list 记录数组，不是有效的 SRGF 文件")

    uid = _to_str(info.get("uid"))
    if not uid:
        raise SrgfParseError("info.uid 为空：导入前请确认导出文件里包含游戏 UID")

    lang = _to_str(info.get("lang"))
    srgf_version = _to_str(info.get("srgf_version"))
    warnings: list[str] = []
    if srgf_version and srgf_version != SRGF_VERSION:
        warnings.append(f"标注版本 {srgf_version}，按 SRGF v1.0 口径尝试解析")

    records: list[dict] = []
    skipped = 0
    seen_ids: set[str] = set()

    for entry in raw_list:
        if not isinstance(entry, dict):
            skipped += 1
            continue

        gid = _to_str(entry.get("id"))
        gtype = _to_str(entry.get("gacha_type"))
        gtime = _to_str(entry.get("time"))
        # schema 必填：gacha_id / gacha_type / item_id / time / id；
        # id / gacha_type / time 缺失无法落库与排序，跳过；item_id 允许空串兜底。
        if not gid or not gtype or not gtime:
            skipped += 1
            continue
        if gid in seen_ids:
            skipped += 1
            continue
        seen_ids.add(gid)

        if gtype not in SRGF_GACHA_TYPES:
            if gtype in gconfig.LINKAGE_GACHA_TYPES:
                warnings.append(
                    f"联动跃迁类型 {gtype} 暂未收录进现行 UIGF/SRGF 标准枚举，"
                    "记录已保留，待标准更新后复核"
                )
            else:
                warnings.append(f"记录 {gid} 的卡池类型 {gtype} 不在 SRGF 枚举内，仍保留")

        records.append({
            "id": gid,
            "gacha_id": _to_str(entry.get("gacha_id")) or gid,
            "gacha_type": gtype,
            "item_id": _to_str(entry.get("item_id")),
            "count": _to_str(entry.get("count")) or "1",
            "time": gtime,
            "name": _to_str(entry.get("name")),
            "item_type": _to_str(entry.get("item_type")),
            "rank_type": _to_str(entry.get("rank_type")),
        })

    if not records:
        raise SrgfParseError("list 里没有可导入的有效记录（可能字段缺失或已重复）")

    return ParsedSrgf(
        uid=uid, lang=lang, records=records, skipped=skipped,
        warnings=warnings, srgf_version=srgf_version,
    )


def import_to_store(parsed: ParsedSrgf, user_id: str, store=None) -> int:
    """转换结果落库并绑定 UID，返回新增条数。"""
    target = store or get_store()
    added = target.save_gacha_records(parsed.uid, parsed.records)
    target.bind_gacha_uid(user_id, parsed.uid)
    logger.info(f"SRGF 导入完成 uid={parsed.uid} 新增={added} 跳过={parsed.skipped}")
    return added


# ---------- 命令接入 ----------

def _extract_raw(req: Request) -> str:
    """从 args + content 拼出待解析正文，剥掉命令前缀与首命令词。"""
    tokens = list(req.args or [])
    rest = (req.content or "").strip()
    if rest:
        for pref in ("#", "/", "！", "!"):
            if rest.startswith(pref):
                rest = rest[len(pref):].strip()
                break
        parts = rest.split()
        if parts and parts[0].startswith("星铁"):
            parts = parts[1:]
        tokens.extend(parts)
    return " ".join(tokens).strip()


def _handle_import(req: Request) -> Result:
    # 个人抽卡记录：群聊不接收，避免泄露
    if req.is_group:
        return Result(False, "导入的是个人抽卡记录，请私聊我发送，避免在群里泄露")

    raw = _extract_raw(req)
    if not raw:
        return Result(
            False,
            "用法：#星铁导入srgf <粘贴 SRGF v1.0 JSON>\n"
            "说明：SRGF v1.0 已被官方弃用，本命令仅做旧格式导入兼容；"
            "插件导出仍为 UIGF v4",
        )

    try:
        parsed = parse_srgf(raw)
    except SrgfParseError as e:
        return Result(False, str(e))

    # GC-11：导入异号 UID 前二次确认。原账号记录保留在库内不删除；
    # 首次发现异号只落「待确认」标记并回执，用户再发一次才真正切换绑定。
    store = get_store()
    existing = store.get_gacha_uid(req.user_id)
    pending_key = f"srgf_pending:{req.user_id}"
    if existing and existing != parsed.uid:
        pending = store.get_setting(pending_key)
        if pending != parsed.uid:
            store.set_setting(pending_key, parsed.uid)
            return Result(
                False,
                f"将导入 UID {parsed.uid} 的记录；当前绑定的是 UID {existing}。\n"
                "原账号记录会保留在库内、不会删除；确认切换请再发一次本命令。",
            )
    store.set_setting(pending_key, "")

    added = import_to_store(parsed, req.user_id)

    lines = [
        f"已导入 UID {parsed.uid} 的抽卡记录：本次新增 {added} 条",
    ]
    if parsed.skipped:
        lines.append(f"跳过 {parsed.skipped} 条无效 / 重复记录")
    for w in parsed.warnings[:3]:
        lines.append(f"提示：{w}")
    lines.append("")
    lines.append("说明：缺 gacha_id / item_id 的记录按空值兜底保留，未按标准强拒；"
                 "SRGF v1.0 已被官方弃用，这里只做旧格式导入兼容，导出仍为 UIGF v4")
    lines.append("发 #星铁抽卡分析 查看保底与欧非统计")
    return Result(True, "\n".join(lines))


register(
    ("星铁导入srgf",),
    _handle_import,
    help_line="#星铁导入srgf - 粘贴 SRGF v1.0 JSON 导入抽卡记录（旧格式兼容，导出仍 UIGF v4）",
    group="抽卡",
)
