"""图鉴命令：入口导航 + 角色 / 光锥 / 遗器详情。

handler 签名统一 ``func(req: Request) -> Result``（契约 §三）。
出图走 ``cards.dispatch``（HTML → Pillow 兜底）；命令层再包一层纯文本降级，
渲染硬故障不静默失败、不外抛。
"""
from __future__ import annotations

from ..registry import Media, Request, Result, register
from ..render import cards
from ..utils.logger import Logger
from . import catalog as catalog_mod
from . import config, wiki

logger = Logger("Atlas")

# 测试缝：注入离线目录，避免单测打网络
_override_catalog: catalog_mod.AtlasCatalog | None = None


def _get_catalog() -> catalog_mod.AtlasCatalog:
    if _override_catalog is not None:
        return _override_catalog
    return catalog_mod.AtlasCatalog.load()


def set_catalog_for_test(cat: catalog_mod.AtlasCatalog | None) -> None:
    """单测注入 / 清空离线目录。"""
    global _override_catalog
    _override_catalog = cat


def _clean_args(args) -> list[str]:
    out: list[str] = []
    for a in args or []:
        if a is None:
            continue
        s = str(a).strip()
        if s:
            out.append(s)
    return out


def _candidates_line(candidates: list[dict]) -> str:
    if not candidates:
        return ""
    labels = []
    for c in candidates:
        hint = f"（{c['hint']}）" if c.get("hint") else ""
        labels.append(f"{c['name']}{hint}")
    return "你是不是要找：" + "、".join(labels)


def _wiki_line(keyword: str, kind_key: str) -> str:
    """wiki 文本兜底：命中附一行检索入口；失败静默跳过。"""
    hit = wiki.lookup(keyword, kind_key)
    if not hit:
        return ""
    url = hit.get("url") or ""
    return f"wiki 检索：{hit['title']}" + (f" {url}" if url else "")


def _miss_result(keyword: str, candidates: list[dict],
                 kind_label: str, kind_key: str = "") -> Result:
    text = f"图鉴里找不到「{keyword}」相关的{kind_label}。"
    cand = _candidates_line(candidates)
    if cand:
        text += "\n" + cand
    wiki_line = _wiki_line(keyword, kind_key)
    if wiki_line:
        text += "\n" + wiki_line
    text += "\n可换名字或 ID 重试；未收录内容请以米游社 wiki / 游戏内资料为准。"
    return Result(False, text)


def _maybe_card(card_key: str, ctx: dict, text: str,
                pill_title: str, pill_rows: list[tuple[str, str]]) -> Result:
    """出图：dispatch 内部已做 HTML→Pillow 兜底；本层再兜纯文本，不静默失败。"""
    try:
        png = cards.dispatch(
            card_key, ctx,
            lambda: cards.simple_card(pill_title, pill_rows,
                                      f"{ctx.get('data_source', '')} · 更新 {ctx.get('updated_at', '')}"),
            label=ctx.get("kind_label", "图鉴"),
        )
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:  # noqa: BLE001 - 渲染硬故障降级纯文本
        logger.warn(f"图鉴卡片渲染失败，降级纯文本: {type(e).__name__}: {e}")
    return Result(True, text)


# ---------- 文本拼装 ----------

def _character_text(ctx: dict) -> str:
    lines = [
        f"{ctx['name']}（ID {ctx['char_id']}）{ctx['rarity_stars']}",
        f"命途：{ctx['path_name']} ｜ 属性：{ctx['element_name']}"
        + (f" ｜ 能量：{ctx['max_sp']}" if ctx.get("max_sp") else ""),
        f"来源：{ctx['data_source']} · 更新 {ctx['updated_at']}（社区数据，非官方，仅供参考）",
    ]
    return "\n".join(lines)


def _lightcone_text(ctx: dict) -> str:
    desc = ctx.get("desc") or ""
    if len(desc) > 120:
        desc = desc[:117] + "…"
    lines = [
        f"{ctx['name']}（ID {ctx['lc_id']}）{ctx['rarity_stars']}",
        f"命途：{ctx['path_name']}",
    ]
    if desc:
        lines.append(f"描述：{desc}")
    lines.append(f"来源：{ctx['data_source']} · 更新 {ctx['updated_at']}（社区数据，非官方，仅供参考）")
    return "\n".join(lines)


def _relic_text(ctx: dict) -> str:
    lines = [f"{ctx['name']}（ID {ctx.get('set_id') or ctx.get('relic_id')}）"]
    if ctx["branch"] == "set":
        # 遗器效果按位置：第 1 条=2 件套，第 2 条=4 件套（位面饰品仅 2 件套一条）
        relic_labels = ["2 件套", "4 件套"]
        for i, d in enumerate(ctx.get("desc_lines") or []):
            label = relic_labels[i] if i < len(relic_labels) else f"{i + 1} 件套"
            lines.append(f"{label}：{d}")
        if ctx.get("pieces"):
            lines.append(f"包含单件 {len(ctx['pieces'])} 件："
                         + "、".join(p["name"] for p in ctx["pieces"]))
    else:
        lines.append(f"所属套装：{ctx.get('set_name', '—')} ｜ 部位：{ctx['type_name']}"
                     f" ｜ 稀有度：{ctx['rarity_stars']}")
        for d in ctx.get("desc_lines") or []:
            lines.append(f"套装效果：{d}")
    lines.append(f"来源：{ctx['data_source']} · 更新 {ctx['updated_at']}（社区数据，非官方，仅供参考）")
    return "\n".join(lines)


# ---------- handlers ----------

def _handle_entry(req: Request) -> Result:
    cat = _get_catalog()
    counts = cat.counts()
    text = (
        "【星铁图鉴】角色 / 光锥 / 遗器资料（社区索引，非官方数据）\n"
        "\n"
        "命令：\n"
        "· #星铁角色图鉴 <名字|ID> — 角色：命途 / 属性 / 星级 / 图标\n"
        "· #星铁光锥图鉴 <名字|ID> — 光锥：命途 / 星级 / 描述\n"
        "· #星铁遗器图鉴 <名字|ID> — 遗器：套装效果 / 单件部位\n"
        "\n"
        "分类维度：\n"
        "· 命途：毁灭 / 巡猎 / 同谐 / 智识 / 丰饶 / 存护 / 虚无 / 记忆 / 欢愉\n"
        "· 命途释义：毁灭主输出 / 巡猎单体 / 智识群攻 / 同谐增益 / "
        "丰饶治疗 / 存护护盾 / 虚无减益 / 记忆召唤 / 欢愉为新命途（定位以游戏内为准）\n"
        "· 属性：物理 / 火 / 冰 / 雷 / 风 / 量子 / 虚数\n"
        "· 星级：3–5 星；遗器部位：头 / 手 / 躯 / 脚 / 球 / 绳\n"
        "\n"
        f"当前索引：角色 {counts.get(config.EP_CHARACTERS, 0)} · "
        f"光锥 {counts.get(config.EP_LIGHTCONES, 0)} · "
        f"遗器套装 {counts.get(config.EP_RELIC_SETS, 0)} · "
        f"单件 {counts.get(config.EP_RELICS, 0)}\n"
        f"来源：{config.DATA_SOURCE} · 更新 {cat.updated_label()}\n"
        f"版本口径：{cat.version_label()}。{cat.boundary_note()}"
    )
    return Result(True, text)


def _handle_character(req: Request) -> Result:
    keyword = " ".join(_clean_args(req.args)).strip()
    if not keyword:
        return Result(False, "用法：#星铁角色图鉴 <名字|ID>，例如 #星铁角色图鉴 三月七")

    cat = _get_catalog()
    hit = cat.find_character(keyword)
    if hit.entry is None:
        return _miss_result(keyword, hit.candidates, "角色", "character")

    ctx = cat.character_context(hit.entry)
    pill_rows = [
        ("命途", ctx["path_name"]),
        ("属性", ctx["element_name"]),
        ("星级", ctx["rarity_stars"]),
        ("ID", ctx["char_id"]),
    ]
    return _maybe_card("atlas_character", ctx, _character_text(ctx),
                       ctx["name"], pill_rows)


def _handle_lightcone(req: Request) -> Result:
    keyword = " ".join(_clean_args(req.args)).strip()
    if not keyword:
        return Result(False, "用法：#星铁光锥图鉴 <名字|ID>，例如 #星铁光锥图鉴 锋镝")

    cat = _get_catalog()
    hit = cat.find_lightcone(keyword)
    if hit.entry is None:
        return _miss_result(keyword, hit.candidates, "光锥", "")

    ctx = cat.lightcone_context(hit.entry)
    pill_rows = [
        ("命途", ctx["path_name"]),
        ("星级", ctx["rarity_stars"]),
        ("ID", ctx["lc_id"]),
    ]
    return _maybe_card("atlas_lightcone", ctx, _lightcone_text(ctx),
                       ctx["name"], pill_rows)


def _handle_relic(req: Request) -> Result:
    keyword = " ".join(_clean_args(req.args)).strip()
    if not keyword:
        return Result(False, "用法：#星铁遗器图鉴 <名字|ID>，例如 #星铁遗器图鉴 过客")

    cat = _get_catalog()
    found = cat.find_relic(keyword)
    if found["branch"] == "":
        return _miss_result(keyword, found["candidates"], "遗器", "")

    if found["branch"] == "set":
        ctx = cat.relic_set_context(found["entry"], found["pieces"])
        pill_rows = [("套装", ctx["name"]), ("ID", ctx["set_id"])]
        for d in ctx.get("desc_lines") or []:
            pill_rows.append(("效果", d))
    else:
        ctx = cat.relic_piece_context(found["entry"], found["parent_set"])
        pill_rows = [
            ("套装", ctx.get("set_name", "—")),
            ("部位", ctx["type_name"]),
            ("稀有度", ctx["rarity_stars"]),
            ("ID", ctx["relic_id"]),
        ]

    card_key = "atlas_relic"
    return _maybe_card(card_key, ctx, _relic_text(ctx), ctx["name"], pill_rows)


# ---------- 注册（分组「其它」；集成方统一挂 main.py / check_menu SPEC） ----------

register(
    ("星铁图鉴",),
    _handle_entry,
    help_line="#星铁图鉴 - 角色/光锥/遗器图鉴入口与分类导航",
    group="其它",
)
register(
    ("星铁角色图鉴", "星铁角色百科"),
    _handle_character,
    help_line="#星铁角色图鉴 <名字|ID> - 查角色图鉴（命途/属性/星级/图标）",
    group="其它",
)
register(
    ("星铁光锥图鉴", "星铁光锥百科"),
    _handle_lightcone,
    help_line="#星铁光锥图鉴 <名字|ID> - 查光锥图鉴（命途/星级/描述）",
    group="其它",
)
register(
    ("星铁遗器图鉴", "星铁遗器百科"),
    _handle_relic,
    help_line="#星铁遗器图鉴 <名字|ID> - 查遗器套装或单件图鉴",
    group="其它",
)
