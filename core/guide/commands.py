"""
角色攻略卡命令接入。

命令：``#星铁攻略 <角色名>`` —— 单档精简版攻略卡
（定位 / 光锥推荐 / 遗器推荐 / 词条优先级 / 配队思路 / 行迹加点）。

口径红线：内容来自米游社 wiki 玩家共同维护词条，卡片与纯文本均标注来源与
抓取时间；无词条 / 抓取失败时明确提示并引导，不编造攻略条目。
"""
from ..registry import Media, Request, Result, register
from ..utils.logger import Logger
from . import render, wiki

logger = Logger("GuideCmd")

_SECTION_LABELS = (
    ("lightcones", "光锥推荐"),
    ("relics", "遗器推荐"),
    ("stats", "词条优先级"),
    ("teams", "配队思路"),
    ("traces", "行迹加点"),
)


def _clean_args(args) -> list[str]:
    out: list[str] = []
    for a in args or []:
        if a is None:
            continue
        s = str(a).strip()
        if s:
            out.append(s)
    return out


def _guide_text(guide: dict) -> str:
    lines = [f"【攻略 · {guide['name']}】（来源：米游社 wiki，仅供参考）"]
    if guide.get("role"):
        lines.append(f"定位：{guide['role']}")
    for key, label in _SECTION_LABELS:
        items = guide.get(key) or []
        if items:
            lines.append(f"{label}：" + "；".join(items))
    if guide.get("offline"):
        lines.append("离线缓存：上次成功抓取于 "
                     f"{guide.get('fetched_at') or '较早前'}，内容可能不是最新")
    elif guide.get("fetched_at"):
        lines.append(f"抓取时间：{guide['fetched_at']}")
    return "\n".join(lines)


def _handle_guide(req: Request) -> Result:
    args = _clean_args(req.args)
    if not args:
        return Result(False, "请指定角色名，格式：#星铁攻略 <角色名>\n"
                            "例如：#星铁攻略 黄泉")

    name = " ".join(args)
    try:
        guide = wiki.fetch_guide(name)
    except wiki.GuideNetworkError:
        return Result(False,
            "攻略数据源暂时连不上。\n下一步：稍后重发 #星铁攻略 <角色名>。")
    except wiki.GuideParseError:
        return Result(False,
            "攻略页面暂时解析不出来（站点页面结构可能有调整）。\n"
            "下一步：可 #星铁参考面板 " + name + " 查看离线配装建议，或稍后重试。")
    except wiki.GuideError:
        return Result(False, "攻略查询出现异常，请稍后重试。")
    except Exception as e:  # noqa: BLE001 - 兜底，不炸命令
        logger.error("攻略查询异常", e)
        return Result(False, "攻略查询出现异常，请稍后重试。")

    if not guide:
        return Result(False,
            f"在米游社 wiki 暂未找到「{name}」的攻略词条。\n"
            f"下一步：可 #星铁参考面板 {name} 查看离线配装建议，"
            "或前往米游社 wiki 手动搜索该角色，核对角色名后重试。")

    text = _guide_text(guide)
    try:
        png = render.guide_card(guide)
        if png:
            return Result(True, text, media=Media(png=png))
    except Exception as e:  # 渲染失败降级纯文本
        logger.warn(f"攻略卡出图失败，降级纯文本: {e}")
    return Result(True, text)


register(
    ("星铁攻略", "星铁角色攻略", "星铁wiki", "星铁打法"),
    _handle_guide,
    help_line="#星铁攻略 <角色名> - 查看精简版角色攻略卡（来源：米游社 wiki，仅供参考）",
    group="练度",
)
