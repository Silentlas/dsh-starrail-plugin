"""
抽卡模块命令：
  #星铁抽卡 <链接>   解析链接 -> 分页拉取 -> 落库
  #星铁抽卡分析      用已落库数据出统计
  #星铁抽卡导出      生成 UIGF v4 JSON，优先通过面板发文件
"""
from pathlib import Path

from ..registry import Media, Request, Result, register
from ..render.cards_extra import gacha_card
from ..render.uploader import send_file
from ..utils.logger import Logger
from ..utils.store import get_store
from . import fetcher, uigf
from . import config as gconfig
from .authkey import AuthkeyParseError, parse_link
from .region import resolve_region_game_biz
from .stats import analyze, format_stats

logger = Logger("GachaCmd")


def _handle_gacha_link(req: Request) -> Result:
    # 群聊拒绝：链接等价于临时凭证
    if req.is_group:
        return Result(False, "抽卡链接等于临时凭证，请私聊我发送，避免在群里泄露")

    link = " ".join(req.args).strip() or req.content.strip()
    # content 里可能仍带 #星铁抽卡 前缀，剥掉
    if link.startswith("#") or link.startswith("/"):
        parts = link.split(None, 1)
        link = parts[1] if len(parts) > 1 else ""

    try:
        authkey, _link_uid, region, game_biz = parse_link(link)
    except AuthkeyParseError as e:
        return Result(False, str(e))

    # 缺省区服回落国服默认（GAC-04）；非法取值兜底国服，合法取值透传
    region, game_biz = resolve_region_game_biz(region, game_biz)

    try:
        added_by_pool, real_uid, truncated, failed_pools, reached_time = fetcher.fetch_all(
            authkey, region=region, game_biz=game_biz
        )
    except fetcher.GachaApiError as e:
        logger.warn(f"抽卡拉取失败 user={req.user_id}: {e}")
        return Result(False, f"拉取失败：{e.message}")

    if not real_uid:
        return Result(
            False,
            "没拉到任何记录。可能是链接里 authkey 已过期，或该账号近期没抽卡。"
            "请回到米游社重新复制一次抽卡记录链接。",
        )

    store = get_store()
    store.bind_gacha_uid(req.user_id, real_uid)

    total_added = sum(added_by_pool.values())

    # 超时截断：明确告知已落库 N 条、未拉全、可再发一次继续（N 来自真实落库计数）
    if truncated:
        oldest = min((t for t in reached_time.values() if t), default="")
        date_part = oldest[:10] if oldest else "更早"
        if total_added > 0:
            text = (
                f"已同步 {total_added} 条，未拉全，再发一次继续"
                f"（已拉取到 {date_part} 的记录）。"
            )
        else:
            text = (
                "本次拉取超时，暂无新增记录，再发一次链接即可继续同步。"
            )
        if failed_pools:
            text += f"\n以下卡池拉取失败（不影响其它池）：{', '.join(failed_pools)}"
        text += "\n发 #星铁抽卡分析 查看保底与欧非统计"
        return Result(True, text)

    lines = [f"已同步 UID {real_uid} 的抽卡记录，本次新增 {total_added} 条："]
    for pool, n in added_by_pool.items():
        lines.append(f"  {pool}: +{n}")

    if failed_pools:
        lines.append("")
        lines.append(f"⚠️ 以下卡池拉取失败（不影响其它池）：{', '.join(failed_pools)}")

    lines.append("")
    lines.append("发 #星铁抽卡分析 查看保底与欧非统计")
    lines.append("发 #星铁抽卡导出 生成 UIGF JSON 文件")
    lines.append("（authkey 有时效，过期后回到米游社重新复制链接即可）")
    return Result(True, "\n".join(lines))


def _handle_gacha_stats(req: Request) -> Result:
    store = get_store()
    uid = store.get_gacha_uid(req.user_id)
    if not uid:
        return Result(
            False,
            "还没有你的抽卡数据。请在私聊发 #星铁抽卡 <米游社抽卡记录链接>"
            "（群里不处理抽卡链接）\n"
            "旧格式记录可发 #星铁导入srgf 导入；已有记录可 #星铁抽卡导出 备份",
        )
    records = store.load_gacha_records(uid)
    if not records:
        if req.is_group:
            return Result(
                False,
                "还没有你的抽卡记录，请先在私聊 #星铁抽卡 <链接>\n"
                "旧格式记录可发 #星铁导入srgf 导入",
            )
        return Result(
            False,
            f"UID {uid} 还没有抽卡记录，请先在私聊 #星铁抽卡 <链接>\n"
            "旧格式记录可发 #星铁导入srgf 导入",
        )

    stats_list = analyze(records)

    # 群聊隐私降级：不列出具体出货角色名、不展示保底胜负，也不发带明细的卡片；
    # 完整分析引导到私聊。
    if req.is_group:
        text = format_stats(stats_list, compact=True)
        text += "\n完整出货角色与保底明细，请私聊我发送 #星铁抽卡分析"
        return Result(True, text)

    text = format_stats(stats_list)
    try:
        png = gacha_card(stats_list)
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:
        logger.warn(f"抽卡卡渲染失败，降级纯文本: {e}")
    return Result(True, text)


def _handle_gacha_export(req: Request) -> Result:
    # GC-2 隐私守卫：抽卡记录含 UID 与全量个人数据，群聊拒收（与拉取 / 导入口径一致）
    if req.is_group:
        return Result(False, "抽卡记录属个人信息，请私聊我发送 #星铁抽卡导出")

    store = get_store()
    uid = store.get_gacha_uid(req.user_id)
    if not uid:
        return Result(False, "还没有你的抽卡数据，请先在私聊 #星铁抽卡 <链接>")

    records = store.load_gacha_records(uid)
    if not records:
        return Result(False, "还没有可导出的抽卡记录，请先在私聊 #星铁抽卡 <链接>")

    # GC-7：联动跃迁 21/22 未收录进现行标准枚举，导出前提示
    linkage = [r for r in records if str(r.get("gacha_type", "")) in gconfig.LINKAGE_GACHA_TYPES]
    linkage_note = ""
    if linkage:
        linkage_note = "\n注：联动跃迁记录暂未收录进现行 UIGF/SRGF 标准枚举，已随文件保留，待标准更新后复核"

    # 生成 JSON 字节
    payload = uigf.export_uigf(uid, records)
    file_bytes = payload.encode("utf-8")
    file_name = f"uigf_hkrpg_{uid}.json"

    # 兜底：永远落一份到本地留档
    out_dir = Path(store.db_path).parent / "uigf_exports"
    path = uigf.save_uigf_file(uid, records, out_dir)
    # 回执只给文件名，不暴露宿主机目录与盘符（P2-6 脱敏）
    local_name = path.name

    # 优先通过面板直接发文件（复用 T2 的 send_file，GAC-07）
    target = req.group_id if req.is_group else req.user_id
    if send_file(req.user_id, target, file_bytes, file_name, is_group=req.is_group):
        return Result(
            True,
            f"已发送 UID {uid} 的 UIGF v4 文件（{len(records)} 条，{len(file_bytes)//1024} KB）。"
            f"{linkage_note}\n本地留档：{local_name}",
        )

    return Result(
        True,
        f"已导出 UID {uid} 的 UIGF v4 文件（{len(records)} 条），本地留档：{local_name}"
        f"{linkage_note}\n（文件直发通道暂不可用，可凭文件名在本地留档目录取）",
    )


register(
    ("星铁抽卡",),
    _handle_gacha_link,
    help_line="#星铁抽卡 <链接> - 私聊粘贴米游社抽卡记录链接",
    group="抽卡",
)
register(
    ("星铁抽卡分析",),
    _handle_gacha_stats,
    help_line="#星铁抽卡分析 - 保底 / 五星数 / 欧非分档",
    group="抽卡",
)
register(
    ("星铁抽卡导出",),
    _handle_gacha_export,
    help_line="#星铁抽卡导出 - 私聊导出 UIGF v4 JSON（含 UID 与全量记录）",
    group="抽卡",
)
