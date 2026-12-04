"""本地管理面板命令接入（``#星铁管理面板``）。

与既有 ``#星铁面板源``（练度数据源管理）区分：本命令只返回本机只读面板地址，
不做数据源切换、不写库、不展示凭证明文。
"""
from ..registry import Request, Result, register
from .server import start_panel


def _handle_panel(req: Request) -> Result:
    info = start_panel()
    if not info.get("ok"):
        return Result(
            False,
            "本地面板启动失败：" + info.get("error", "未知原因") +
            "；可稍后重试，或通过环境变量 STARRAIL_PANEL_PORT 更换端口。",
        )
    lines = [
        "本地管理面板（只读）已就绪：",
        info["url"],
        "仅监听本机回环地址；面板只展示脱敏的账号 / 用量 / 缓存 / 自检概况，"
        "不显示 Cookie 等凭证明文，也不会写入数据库。",
    ]
    if req.is_group:
        lines.append("该地址仅机器人所在本机可打开，群内其他成员无法访问。")
    return Result(True, "\n".join(lines))


register(
    ("星铁管理面板",),
    _handle_panel,
    help_line="#星铁管理面板 - 打开本机只读管理面板（账号/用量/缓存/自检概览）",
    group="其它",
)
