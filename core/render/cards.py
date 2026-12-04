"""
具体卡片：账号总览卡、练度卡、体力卡（卡片 2.0）

渲染优先级（dispatch 唯一出图入口）：
  HTML(Playwright+Edge) → 体积超限降 1x 重绘一次 → Pillow → simple_card 兜底

dict 契约见各函数 docstring；数据由 core/character/commands.py 拼装，
渲染层不直接碰网络与凭证。头像/图标本期不下载远程图，只用色块 + 文字。
"""
import json
import time
from pathlib import Path
from typing import Callable

from . import palette as P
from .canvas import Card
from .fonts import get_font
from ..utils.logger import Logger
from . import html_engine, assets, layout as layout_mod, verdict_copy, compress

logger = Logger("Render.Cards")

APP_NAME = "星穹铁道助手"


def _load_plugin_version() -> str:
    """版本号动态读取 plugin.json（唯一事实源）；读取失败兜底「未知」，不硬编码版本。"""
    try:
        meta = json.loads(
            (Path(__file__).resolve().parent.parent.parent / "plugin.json")
            .read_text(encoding="utf-8")
        )
        return str(meta.get("version", "未知"))
    except Exception:
        return "未知"


DEFAULT_VERSION = _load_plugin_version()
FOOTER_SUFFIX = "数据来自米游社公开信息"

# 遗器单件评分档位：分数 → 字母（色块 + 字母双编码，色弱可辨）
_GRADE_BANDS = ((80.0, "S"), (65.0, "A"), (50.0, "B"))


def grade_letter(score) -> str | None:
    """0~100 分映射 S/A/B/C；None/非数值返回 None（不画色块）"""
    if score is None:
        return None
    try:
        s = float(score)
    except (TypeError, ValueError):
        return None
    for low, letter in _GRADE_BANDS:
        if s >= low:
            return letter
    return "C"


def _fmt_recover(seconds: int) -> str:
    if seconds <= 0:
        return "已恢复满"
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    if h:
        return f"约 {h} 小时 {m} 分后回满"
    return f"约 {m} 分钟后回满"


def _footer(c: Card, version: str) -> None:
    """统一页脚：应用名 + 版本 + 数据来源声明"""
    c.spacer(P.GAP)
    c.rule()
    c.text(f"{APP_NAME} v{version} · {FOOTER_SUFFIX}",
           size=P.SIZE_SMALL, color=P.TEXT_DIM, wrap=False)


def _relic_row(c: Card, part: str, main_stat: str, grade: str | None) -> None:
    """一件遗器的主行：左侧档位色块（含字母）+ 部位 + 右侧主词条"""
    c._ensure_space(c.y + P.ROW_H)
    x = P.PAD
    if grade:
        s = P.GRADE_BADGE_SIZE
        color = P.GRADE_COLORS.get(grade, P.BG_PROGRESS)
        c.draw.rounded_rectangle(
            (x, c.y + 4, x + s, c.y + 4 + s), radius=6, fill=color,
        )
        badge_font = get_font(16, bold=True)
        bw = c._text_width(grade, badge_font)
        c.draw.text((x + (s - bw) // 2, c.y + 8),
                    grade, font=badge_font, fill=P.BG_CARD)
        x += s + 10
    font_k = get_font(P.SIZE_BODY)
    c.draw.text((x, c.y), part, font=font_k, fill=P.TEXT_SUB)
    font_v = get_font(P.SIZE_VALUE, bold=True)
    vw = c._text_width(main_stat, font_v)
    c.draw.text((c.width - P.PAD - vw, c.y), main_stat,
                font=font_v, fill=P.ACCENT_2)
    c.y += P.ROW_H


# ---------------- Pillow 兜底实现（保留为降级路径） ----------------


def _account_pillow(profile: dict) -> bytes:
    c = Card()

    title_font = get_font(P.SIZE_TITLE, bold=True)
    c.draw.text((P.PAD, c.y), profile.get("nickname", "开拓者"),
                font=title_font, fill=P.TEXT_MAIN)
    c.y += P.SIZE_TITLE + P.SECTION_GAP

    uid = str(profile.get("uid", "--------"))
    c.text(f"UID {uid}", size=P.SIZE_SMALL, color=P.TEXT_DIM, wrap=False)
    c.rule()

    c.section("账号")
    c.kv("开拓等级", str(profile.get("level", "-")))
    c.kv("均衡等级", str(profile.get("world_level", "-")))
    c.kv("成就（项）", str(profile.get("achievement_count", "-")))

    c.section("收藏")
    c.kv("角色（个）", str(profile.get("character_count", "-")))
    c.kv("光锥（件）", str(profile.get("light_cone_count", "-")))
    c.kv("遗器（件）", str(profile.get("relic_count", "-")))

    # 展示角色区
    c.section("展示角色")
    chars = [str(x) for x in (profile.get("display_characters") or []) if x]
    if chars:
        shown = chars[:8]
        line = "、".join(shown)
        if len(chars) > 8:
            line += f" 等 {len(chars)} 个"
        c.text(line, color=P.TEXT_MAIN)
        # LS-8：展示角色等级聚合（仅用已拉取字段，不额外联网）
        if profile.get("display_max_level") is not None:
            c.text(f"平均 Lv.{profile.get('display_avg_level')} · 最高 Lv.{profile.get('display_max_level')}",
                   size=P.SIZE_SMALL, color=P.TEXT_SUB)
    else:
        c.text("尚未公开角色展示", color=P.TEXT_DIM)
        c.text("下一步：到米游社 App「我的-我的角色-角色展示」把角色放出来",
               size=P.SIZE_SMALL, color=P.TEXT_SUB)

    # 数据区：数据源 + 更新时间
    c.section("数据")
    data_source = profile.get("data_source")
    if data_source:
        c.kv("数据源", str(data_source))
    updated_at = profile.get("updated_at")
    if updated_at:
        label = str(profile.get("updated_label") or "").strip()
        c.kv("更新", f"{label} {updated_at}".strip())

    _footer(c, str(profile.get("version") or DEFAULT_VERSION))
    return c.to_png()


def _character_pillow(char: dict) -> bytes:
    c = Card()

    # 顶部：头像占位色块 + 角色名/等级
    avatar_size = 72
    ax, ay = P.PAD, c.y
    c.draw.rounded_rectangle(
        (ax, ay, ax + avatar_size, ay + avatar_size),
        radius=12, fill=P.BG_PANEL,
    )
    name = char.get("name", "?")
    font_avatar = get_font(32, bold=True)
    ch = name[0] if name else "?"
    tw = c._text_width(ch, font_avatar)
    c.draw.text((ax + (avatar_size - tw) // 2, ay + 16),
                ch, font=font_avatar, fill=P.ACCENT)

    tx = ax + avatar_size + 16
    name_font = get_font(P.SIZE_TITLE, bold=True)
    c.draw.text((tx, ay), name, font=name_font, fill=P.TEXT_MAIN)
    sub_parts = [f"Lv.{char.get('level', '-')}", f"星魂 {char.get('eidolon', 0)}"]
    element = char.get("element")
    path = char.get("path")
    if element or path:
        sub_parts.append(f"{element or '-'}·{path or '-'}")
    sub_font = get_font(P.SIZE_BODY)
    c.draw.text((tx, ay + 40), "  ".join(sub_parts),
                font=sub_font, fill=P.TEXT_SUB)
    c.y = ay + avatar_size + P.GAP

    c.rule()

    # 光锥
    lc = char.get("light_cone")
    c.section("光锥")
    if lc:
        c.kv(lc.get("name", "-"), f"Lv.{lc.get('level', '-')}")
    else:
        c.text("（未装备）", color=P.TEXT_DIM)

    # 面板：契约 §2 的 stats 列表优先；旧 panel 字典仅作离线兼容回退，缺项 —
    panel = char.get("panel") or {}
    c.section("面板")
    stat_rows = char.get("stats") or []
    if stat_rows:
        for row in stat_rows:
            c.kv(str(row.get("label", "")), str(row.get("value") or "—"))
    else:
        for label, key in (
            ("攻击", "atk"), ("生命", "hp"), ("防御", "def"),
            ("速度", "speed"), ("暴击率", "crit_rate"), ("暴击伤害", "crit_dmg"),
        ):
            value = panel.get(key)
            c.kv(label, str(value) if value not in (None, "") else "—")

    # 技能：普攻/战技/终结/天赋/秘技/欢愉技，等级口径 现/上限（XS-14）
    skills = char.get("skills") or []
    if skills:
        c.section("技能（现/上限）")
        for sk in skills[:6]:
            c.kv(str(sk.get("label") or "技能"),
                 f"{sk.get('level', '-')}/{sk.get('max', '-')}")

    # 遗器：每件主词条 + 副词条 + 单件档位；头部给均分
    c.section("遗器")
    relics = char.get("relics") or []
    avg = char.get("relic_avg_score")
    if avg is not None:
        c.kv("遗器均分", f"{float(avg):.0f}")
    if not relics:
        c.text("（暂无遗器数据）", color=P.TEXT_DIM)
    for r in relics:
        grade = r.get("grade") or grade_letter(r.get("score"))
        main_stat = r.get("main_stat")
        if not main_stat:
            main_stat = " ".join(x for x in (r.get("main_label"), r.get("main_value")) if x) or "-"
        _relic_row(c, r.get("part", "遗器"), main_stat, grade)
        # 副词条：新形读 sub_texts 字符串列表；旧形 sub_stats 可能是字符串或 dict，
        # 统一归一为纯文本，避免把 dict repr 画进降级图。
        sub_texts = r.get("sub_texts")
        if sub_texts is None:
            sub_texts = [
                (s.get("text") if isinstance(s, dict) else str(s))
                for s in (r.get("sub_stats") or [])
            ]
        for sub in sub_texts:
            c.text("  · " + str(sub), size=P.SIZE_SMALL, color=P.TEXT_SUB, wrap=False)
        c.spacer(4)

    # 结论：面板总评一行（技术词已在业务层清洗）
    conclusion = (char.get("conclusion") or "").strip()
    if conclusion:
        c.section("结论")
        c.text(conclusion, color=P.TEXT_SUB)
    panel_note = (char.get("panel_note") or "").strip()
    if panel_note:
        c.text(panel_note, size=P.SIZE_SMALL, color=P.TEXT_DIM)

    # 数据区 + 统一页脚
    data_source = char.get("data_source")
    updated_at = char.get("updated_at")
    if data_source or updated_at:
        c.section("数据")
        if data_source:
            c.kv("数据源", str(data_source))
        if updated_at:
            label = str(char.get("updated_label") or "").strip()
            c.kv("更新", f"{label} {updated_at}".strip())

    _footer(c, str(char.get("version") or DEFAULT_VERSION))
    return c.to_png()


# ---------------- 公共入口（签名冻结） ----------------


def account_card(profile: dict) -> bytes:
    """
    账号总览卡。profile 字段：
      nickname, uid, level(开拓等级), world_level(均衡等级),
      character_count, light_cone_count, relic_count, achievement_count,
      display_characters: list[str]（展示角色名，最多 8 个由渲染层截断）,
      data_source: str（数据源标签，可空）,
      updated_at: str（YYYY-MM-DD HH:MM，可空）,
      updated_label: str（缓存 / 本次查询，可空）,
      version: str（可空，缺省动态取自 plugin.json）
    """
    profile = profile or {}
    context = dict(profile)
    context.setdefault("app_name", APP_NAME)
    context.setdefault("version", DEFAULT_VERSION)
    if not str(context.get("app_name") or "").strip():
        context["app_name"] = APP_NAME
    if not str(context.get("version") or "").strip():
        context["version"] = DEFAULT_VERSION
    context["avatar_uri"] = assets.get_avatar(profile.get("nickname") or "")
    return dispatch("account", context, lambda: _account_pillow(profile),
                    label="账号卡")


def character_card(char: dict) -> bytes:
    """
    练度卡。context 契约见 docs/0.4.0-卡面改造契约.md §2：
      name, char_id, level, promotion, eidolon, element, element_color, path,
      avatar_uri/preview_uri/portrait_uri,
      stats: [{label, value}], skills: [{label, level, max}], rank_icons: [uri],
      light_cone: {name, level, rank, path_name, icon_uri, hp, atk, def} | None,
      relics: [{part, slot, level, set_name, set_id, icon_uri, main_label,
                main_value, main_icon_uri, sub_stats: [{text, active}],
                grade, score}],
      relic_sets: [{name, count}], relic_avg_score, conclusion, verdict_note,
      data_source, updated_at, updated_label, version, app_name, layout

    渲染层只做透传与版面选择，不判断有效词条 / 属性取舍；缺项由模板画占位。
    Pillow 兜底仍读旧版字段（panel / main_stat / sub_texts），仅作降级路径。
    """
    char = char or {}
    context = dict(char)
    context.setdefault("app_name", APP_NAME)
    context.setdefault("version", DEFAULT_VERSION)
    if not str(context.get("app_name") or "").strip():
        context["app_name"] = APP_NAME
    if not str(context.get("version") or "").strip():
        context["version"] = DEFAULT_VERSION
    if not context.get("avatar_uri"):
        context["avatar_uri"] = assets.get_avatar(char.get("name") or "")

    layout = str(context.get("layout") or "").strip() or layout_mod.get_layout()
    context["layout"] = layout
    # 均分档位字母（与遗器单件同一阈值）；verdict_note 缺失时用 tier_note 兜底，
    # 保证「均分怎么来的」一句人话上卡（P2.12）。
    context["avg_grade"] = grade_letter(context.get("relic_avg_score"))
    if not context.get("verdict_note") and context.get("relic_avg_score") is not None:
        context["verdict_note"] = verdict_copy.tier_note(context["relic_avg_score"])
    card_key = "character_landscape" if layout == "landscape" else "character"
    return dispatch(card_key, context, lambda: _character_pillow(char),
                    label="角色卡")


def stamina_card(note: dict, nickname: str = "", version: str = DEFAULT_VERSION) -> bytes:
    """
    体力便笺卡：开拓力 + 派遣委托 + 每日实训，三条进度条 + 统一页脚。
    note 字段（与 core.api.record.NoteData 对齐，调用方用 dataclasses.asdict 转 dict）：
      current_stamina, max_stamina, stamina_recover_time,
      expeditions_finished, expeditions_total,
      current_train_score, max_train_score
    可选页脚字段（命令层注入，RC-2/RC-3）：
      data_source 数据源标签, updated_at 更新时间, updated_label 本次查询/缓存
    """
    c = Card()

    title = f"{nickname or '开拓者'} · 开拓力"
    title_font = get_font(P.SIZE_TITLE, bold=True)
    c.draw.text((P.PAD, c.y), title, font=title_font, fill=P.TEXT_MAIN)
    c.y += P.SIZE_TITLE + P.SECTION_GAP

    c.section("实时便笺")
    c.bar("开拓力",
          int(note.get("current_stamina", 0)),
          int(note.get("max_stamina", 0)))
    c.text("　" + _fmt_recover(note.get("stamina_recover_time", 0)),
           size=P.SIZE_SMALL, color=P.TEXT_DIM, wrap=False)

    c.bar("派遣委托",
          int(note.get("expeditions_finished", 0)),
          int(note.get("expeditions_total", 0)))

    c.bar("每日实训",
          int(note.get("current_train_score", 0)),
          int(note.get("max_train_score", 0)))

    # RC-2/RC-3：来源标签按命令来源区分；补本次查询时间（无本地缓存，label 恒「本次查询」）
    data_source = note.get("data_source")
    if data_source:
        c.kv("数据源", str(data_source))
    updated_at = note.get("updated_at")
    if updated_at:
        label = str(note.get("updated_label") or "").strip()
        c.kv("更新", f"{label} {updated_at}".strip())

    _footer(c, str(version or DEFAULT_VERSION))
    return c.to_png()


def simple_card(title: str, rows: list[tuple[str, str]], footer: str = "") -> bytes:
    """通用 Pillow 兜底卡：标题 + 键值行 + 页脚。"""
    c = Card()
    title_font = get_font(P.SIZE_TITLE, bold=True)
    c.draw.text((P.PAD, c.y), title, font=title_font, fill=P.TEXT_MAIN)
    c.y += P.SIZE_TITLE + P.SECTION_GAP
    for k, v in rows:
        c.kv(str(k), str(v))
    if footer:
        c.text(footer, size=P.SIZE_SMALL, color=P.TEXT_DIM)
    return c.to_png()


def dispatch(card_key: str, context: dict, pill_fn: Callable[[], bytes], *,
             label: str, scale: int = 2, assets_required: bool = False,
             size: tuple[int, int] | None = None) -> bytes:
    """唯一出图入口：HTML → 降 1x 重绘 → Pillow → simple_card。

    其它模块不得自己写 try/except 调浏览器。
    返回值始终是 PNG bytes。
    """
    t0 = time.monotonic()
    png: bytes | None = None
    reason = ""
    used_scale = scale
    context.setdefault("kind_label", label)

    available, avail_reason = html_engine.available()
    if not available:
        reason = "unavailable"
    else:
        try:
            png = html_engine.render(card_key, context, scale=scale,
                                     assets_required=assets_required, size=size)
            # P2-5 / P1-8：截图后做安全后处理。热路径只在超过 3.7MB 硬天花板时
            # 才进入救援压缩（无损/调色板）；2MB 是模块可选目标线，不在每张热卡上
            # 触发二次编码，避免 2x 出图多出 ~300ms 以上的后处理耗时。
            if scale == 2:
                png = compress.optimize_bytes(
                    png, limit=html_engine.PNG_LIMIT_2X)
            else:
                png = compress.optimize_bytes(png, limit=html_engine.PNG_LIMIT_1X)
            # 体积超限：2x 超 3.7MB 硬天花板先降 1x 重绘一次；1x 仍超 1MB 才降 Pillow
            if scale == 2 and len(png) > html_engine.PNG_LIMIT_2X:
                used_scale = 1
                png = html_engine.render(card_key, context, scale=1,
                                         assets_required=assets_required, size=size)
                png = compress.optimize_bytes(png, limit=html_engine.PNG_LIMIT_1X)
            if card_key == "character_landscape":
                # 宽幅横版（1950×813）自然体积大于 1MB，按 2x 口径上限放行
                limit = html_engine.PNG_LIMIT_2X
            elif used_scale == 1:
                limit = html_engine.PNG_LIMIT_1X
            else:
                limit = html_engine.PNG_LIMIT_2X
            if len(png) > limit:
                reason = "too_large"
                png = None
        except html_engine.EngineUnavailable:
            reason = "unavailable"
            png = None
        except html_engine.EngineTimeout:
            reason = "timeout"
            png = None
        except html_engine.AssetMissing:
            reason = "asset_missing"
            png = None
        except html_engine.RenderSizeError:
            reason = "too_large"
            png = None
        except Exception as e:  # 模板 / 浏览器等其它异常
            reason = "exception"
            png = None
            logger.error(f"HTML 渲染异常，降级 Pillow: {e}")

    if png is not None:
        ms = int((time.monotonic() - t0) * 1000)
        logger.info(f"card={card_key} engine=html ms={ms} scale={used_scale} bytes={len(png)}")
        return png

    # Pillow 兜底；Pillow 自身失败再退 simple_card（硬故障允许抛出）
    try:
        png = pill_fn()
    except Exception as e:
        logger.error(f"Pillow 兜底失败: {e}")
        png = simple_card(label, [("提示", "卡片渲染失败，请稍后再试")], "")

    ms = int((time.monotonic() - t0) * 1000)
    logger.info(f"card={card_key} engine=pillow ms={ms} reason={reason}")
    return png
