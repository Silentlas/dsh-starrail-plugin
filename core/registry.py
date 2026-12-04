"""
命令注册表：模块自己注册命令，router 只负责分发
职责边界：这里不写业务，不 import 任何 core.xxx 业务模块
"""
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class Request:
    """一条待处理的用户请求"""
    user_id: str
    group_id: str = ""
    is_group: bool = False
    command: str = ""
    args: list[str] = field(default_factory=list)
    content: str = ""


@dataclass
class Media:
    """本地图片：PNG 字节，由入口层直传 QQ"""
    png: bytes
    name: str = "card.png"


@dataclass
class Result:
    """处理结果"""
    ok: bool
    text: str = ""
    image: Optional[str] = None   # 公网 URL（二维码/兜底）
    media: Optional[Media] = None  # 本地 PNG（卡片）


Handler = Callable[[Request], Result]

# 分组顺序：账号 → 练度 → 抽卡 → 其它
GROUP_ORDER = ["账号", "练度", "抽卡", "其它"]

_HANDLERS: dict[str, Handler] = {}
# 每个命令名对应的帮助条目：(group, help_line)
_HELP: dict[str, tuple[str, str]] = {}


def register(names, func: Handler, help_line: str = "", group: str = "其它") -> None:
    """
    注册命令。
    names: 不带前缀的命令名，如 ("星铁角色", "星铁练度")
    help_line: 帮助菜单里显示的一行文案（不含 # 前缀）
    group: 分组标题，决定帮助菜单里的归类
    """
    for n in names:
        key = str(n).strip()
        if not key:
            continue
        if key in _HANDLERS:
            raise RuntimeError(f"命令重复注册: {key}")
        _HANDLERS[key] = func
        _HELP[key] = (group, help_line)


def resolve(command: str) -> Optional[Handler]:
    return _HANDLERS.get((command or "").strip())


def list_commands() -> list[str]:
    return sorted(_HANDLERS.keys())


def help_only(names, help_line: str, group: str = "其它") -> None:
    """
    只登记帮助文案、不注册 handler（用于 router 内置命令，如 星铁ck帮助）。
    names 里的名字会出现在帮助菜单里，但分发仍由 router 自己处理。
    """
    for n in names:
        key = str(n).strip()
        if not key:
            continue
        _HELP.setdefault(key, (group, help_line))


def help_text(mode: str = "default") -> str:
    """
    拼装帮助菜单。``mode``: ``default`` 首屏分层 / ``all`` 四组全量。
    渲染逻辑在 ``core.help``，这里只保留兼容入口，现有测试与调用方签名不变。
    """
    from . import help as help_mod

    return help_mod.render(mode)
