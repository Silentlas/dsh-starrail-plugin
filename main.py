"""
dsh-starrail-plugin —— dsh-roost 外部 Python 插件入口
协议：stdin 一行一个 JSON / stdout 一行一个 JSON（NDJSON）
调试输出一律走 stderr 或 log 协议消息，绝不能打到 stdout
"""
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Dict

# ENV-01 纵深防御：Windows GBK 环境下中文 dataDir 会解码崩溃，启动时强制 UTF-8
try:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from roost_sdk import Msg, Plugin, _send

from core.router import Request, handle
from core.registry import _HELP
from core.utils import budget
from core.utils.logger import Logger
from core.utils.store import init_store

logger = Logger("StarRail")

PLUGIN_ID = "dsh-starrail"


class StarrailPlugin(Plugin):
    """
    在原 SDK 基础上补两件事：
    1. ready 里声明 listen — SDK 没暴露这个字段，不声明的话 roost 不会
       把非命令消息转发过来，被动监听形同虚设
    2. 命令别名用独立装饰器注册，不要用 SDK 的 alias：alias 条目上报的
       pattern 仍是原始命令名，roost 按 pattern 解析命令名会判定重复注册
    """

    def _ready(self) -> None:
        _send({
            "t": "ready",
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "commands": [
                {"name": k, "desc": v["desc"], "pattern": v["pattern"]}
                for k, v in self._commands.items()
            ],
            "menus": self._menus,
            "levels": self.levels,
            "listen": ["message"],
        })

    def _handle(self, obj: Dict[str, Any]) -> None:
        """
        覆写 SDK 的 _handle（不改 roost_sdk.py）：

        - 每条 msg 恰好回一条 handled，无论命令是否被本插件认领；
          SDK 原版只在 handled=True 时才发 handled，未认领的闲聊消息
          会让 roost 一直等到 15s msgTimeout 才 finish，整机空等。
        - 顺序保证：业务 reply 先发出；异常路径先 error 后 handled；
          handled 是本条消息最后一条协议消息，之后不再发任何 reply。
        """
        seq = obj.get("seq", 0)
        raw = obj.get("msg") or {}
        m = Msg(
            seq=seq,
            id=raw.get("id", ""),
            kind=raw.get("kind", ""),
            group=raw.get("group", ""),
            user=raw.get("user", ""),
            name=raw.get("name", ""),
            content=raw.get("content", ""),
            command=raw.get("command", ""),
            args=raw.get("args") or [],
            is_command=bool(raw.get("isCommand")),
            mentioned=bool(raw.get("mentioned")),
            at=raw.get("at", 0),
            raw=raw,
        )

        try:
            # 每条消息开启一次端到端预算（13.5s），下游渲染 / 上传按剩余时间收窄超时
            budget.begin()
            if m.is_command and m.command in self._commands:
                self._commands[m.command]["fn"](m)
            else:
                for fn in self._listeners:
                    if fn(m) is True:
                        break
        except Exception:
            self._log("error", traceback.format_exc(limit=3))
            _send({"t": "error", "seq": seq, "msg": "插件处理消息时出错，详见日志"})
        finally:
            # 认领与否、成功与否都回一条 handled；到这里本条消息的 reply 已发完
            _send({"t": "handled", "seq": seq})


# 版本号唯一事实源是 plugin.json，入口层不再写死版本字符串
_PLUGIN_META = json.loads(
    (Path(__file__).parent / "plugin.json").read_text(encoding="utf-8")
)
p = StarrailPlugin(
    id=PLUGIN_ID,
    name="星穹铁道助手",
    version=_PLUGIN_META.get("version", "0.2.0"),
)


def _run(user: str, group: str, command: str, args=None, content: str = ""):
    return handle(Request(
        user_id=user, group_id=group or "", is_group=bool(group),
        command=command, args=args or [], content=content,
    ))


def _reply(m, result) -> None:
    # 本地 PNG（卡片）：上传 + 图文合成一条富媒体消息
    # 图片通道由 T2 提供 core.render.uploader.send_media；未就绪时优雅降级
    if result.media is not None:
        try:
            from core.render.uploader import last_error, send_media
        except ImportError:
            send_media = None
            last_error = None
        if send_media is not None:
            scene = m.group if m.group else m.user
            ok = send_media(
                m.user, scene,
                result.media.png, result.media.name, result.text,
                is_group=bool(m.group),
            )
            if not ok:
                # 直传失败不得静默降级：先落一条带接收方前缀与原因的 error 日志，
                # 再给用户明确文案（图片没出去，先按文字看结果）。
                # 技术原因只进日志，用户文案不带任何接口 / 凭证字段名。
                reason = last_error() if callable(last_error) else ""
                logger.error(
                    f"图片发送失败 receiver={scene[:6]}*** 原因={reason or '未知原因'}"
                )
                fallback = (
                    f"图片暂时发不出去，先按文字看结果：\n{result.text}"
                    if result.text else "图片暂时发不出去，请稍后重发一次"
                )
                m.reply(fallback)
            return
        # T2 未就绪：退化成纯文本
        if result.text:
            m.reply(result.text)
        return
    if result.image:
        m.reply_image(result.image)
    if result.text:
        m.reply(result.text)


def _desc_from_registry(name: str) -> str:
    """命令描述取注册表帮助行的后半段，避免菜单与帮助两处文案漂移。"""
    entry = _HELP.get(name)
    if not entry:
        return ""
    line = entry[1]
    return line.split(" - ", 1)[-1] if " - " in line else line


# 规范名 + 高频别名；别名与规范名共用同一 handler 语义，帮助里不单独成行。
# 与 docs/命令清单-0.2.0.md 第二节保持一致。
_MOUNTS: list[tuple[str, list[str]]] = [
    ("星铁帮助", ["星铁help", "星铁"]),
    ("星铁绑定", []),
    # 注意：宿主下发前会把命令名 toLowerCase()，纯大小写别名（UID/CK）匹配不到，
    # 且会在宿主命令注册表撞键（大小写归一后重名），不要再加。
    ("星铁绑定uid", ["星铁绑uid"]),
    ("星铁扫码登录", ["星铁扫码", "星铁游戏扫码登录"]),
    ("星铁扫码状态", ["星铁登录状态", "星铁扫码查询"]),
    ("星铁取消扫码", ["星铁扫码取消"]),
    ("星铁绑定ck", []),
    ("星铁绑定状态", ["星铁状态", "星铁绑定健康"]),
    ("星铁ck帮助", ["星铁cookie帮助", "ck帮助", "cookie帮助"]),
    ("星铁解绑", []),
    ("星铁解绑全部", ["星铁全部解绑"]),
    ("星铁账号列表", ["星铁多账号", "星铁我的账号"]),
    ("星铁切换账号", ["星铁切换"]),
    ("星铁角色列表", ["星铁展示角色", "星铁角色列表查询"]),
    ("星铁角色", ["星铁练度", "星铁面板"]),
    ("星铁面板源", ["星铁数据源"]),
    ("星铁点评", ["星铁角色点评"]),
    ("星铁诊断", ["星铁号练度"]),
    ("星铁抽卡", []),
    ("星铁抽卡分析", []),
    ("星铁抽卡导出", []),
    ("星铁卡片", ["星铁主页", "星铁账号概览", "星铁概览"]),
    ("星铁体力", ["星铁开拓力"]),
    ("星铁月历", ["星铁开拓月历"]),
    ("星铁深渊", ["星铁忘却之庭", "星铁混沌", "星铁深渊虚构", "星铁虚构叙事", "星铁深渊上期"]),
    ("星铁深渊帮助", []),
    ("星铁兑换码", ["星铁礼包码", "星铁cdk"]),
    ("星铁自检", []),
    ("星铁模拟抽卡", []),
    ("星铁导入srgf", []),
    ("星铁图鉴", []),
    ("星铁角色图鉴", ["星铁角色百科"]),
    ("星铁光锥图鉴", ["星铁光锥百科"]),
    ("星铁遗器图鉴", ["星铁遗器百科"]),
    ("星铁参考面板", ["星铁参考配装", "星铁配装", "星铁参考"]),
    ("星铁强度榜", ["星铁梯队"]),
    ("星铁攻略", ["星铁角色攻略", "星铁wiki", "星铁打法"]),
    ("星铁宇宙", ["星铁模拟宇宙", "星铁宇宙上期", "星铁差分宇宙"]),
    ("星铁深渊好友", ["星铁深渊排行", "星铁好友深渊"]),
    ("星铁体力推送", ["星铁体力提醒", "星铁阈值提醒"]),
    ("星铁签到", ["星铁每日签到", "星铁米游社签到"]),
    ("星铁星琼预估", ["星琼预估", "星铁星琼估算"]),
    ("星铁抽卡建议", []),
    ("星铁配队诊断", ["星铁组队", "星铁配队"]),
    ("星铁养成", []),
    ("星铁管理面板", []),
]


def _mount(name: str, aliases: list[str]) -> None:
    desc = _desc_from_registry(name) or "星穹铁道助手命令"

    def _cmd(m) -> None:
        # args 必须透传：#星铁帮助 全部 这类参数在 / 链路同样要生效
        _reply(m, _run(m.user, m.group, name, m.args))

    p.command(name, desc=desc)(_cmd)
    for alias in aliases:
        p.command(alias, desc=desc)(_cmd)


for _canonical, _aliases in _MOUNTS:
    _mount(_canonical, _aliases)


def _build_menu_items() -> list[dict]:
    """从默认帮助首屏生成 QQ 菜单项，避免手写菜单与注册表漂移。"""
    from core.help import render

    items = []
    for line in render("default").splitlines():
        if not line.startswith("#"):
            continue
        if " - " in line:
            text, desc = line.split(" - ", 1)
        else:
            text, desc = line, ""
        items.append({"text": text.strip(), "desc": desc.strip()})
    return items


p.menu("星穹铁道", _build_menu_items())


def on_any_message(m):
    """
    被动兜底：roost 命令前缀默认是 /，而星铁社区习惯用 #
    - 前缀 #/！/!：按命令内容走路由（#星铁体力 这种写法）；
    - 无前缀：走 core.intent 规则意图解析（R4-4），领域词命中才接管；
    - 都不命中返回 False 交给别的插件。_handle 的 finally 仍会回 handled，
      未认领也不会再让整机空等 15s。
    """
    content = m.content or ""
    has_prefix = bool(content.lstrip().startswith(("#", "！", "!")))

    try:
        if has_prefix:
            result = _run(m.user, m.group, "", content=content)
        else:
            # 函数内 import，避免 import 期依赖问题
            from core.intent import parse_intent
            parsed = parse_intent(content)
            if parsed is None:
                return False
            command, args = parsed
            result = _run(m.user, m.group, command, args)
    except Exception:
        # 处理出错必须给用户一句，否则这条消息会被 ai-chat 之类的插件接走，
        # 用户看到的是「机器人不认识这个命令」，根本查不到真实原因
        logger.error("处理被动消息异常:\n" + traceback.format_exc(limit=3))
        m.reply("命令处理出错了，请稍后重试；若持续出现请把这条提示发给我")
        return True

    if not result.text and not result.image and result.media is None:
        return False
    # 必须走 _reply：这里直接 m.reply(text) 会把 result.image 丢掉，
    # 表现为「被动分支不发图、命令分支能发图」这种一半好用的故障
    _reply(m, result)
    return True


def _warmup_engine() -> None:
    """在当前（主）线程预热 HTML 引擎（启动浏览器 + 空白页）。

    Playwright 同步 API 对象绑定创建它的线程/greenlet，不能跨线程共享；
    预热必须和后续渲染跑在同一线程，因此这里不开后台线程。
    失败只 warn，不影响启动；不写 stdout、不改协议回执。
    """
    try:
        from core.render import html_engine
        html_engine.warmup()
    except Exception as e:
        logger.warn(f"渲染引擎预热失败（不影响启动）: {e}")


def _on_init(info: dict) -> None:
    """roost 下发运行信息后，把数据库指到插件专属目录"""
    data_dir = info.get("dataDir")
    if data_dir:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        init_store(data_dir)
        logger.info(f"数据目录已设置: {data_dir}")
    else:
        init_store(None)
        logger.warn("未收到 dataDir，使用项目内 data/ 目录")

    # 注入 DeepSeek API key（roost config 字段 deepseekApiKey）
    config = info.get("config") or {}
    api_key = config.get("deepseekApiKey") or p.config.get("deepseekApiKey")
    try:
        from core.ai.client import set_api_key
        set_api_key(api_key)
        if api_key:
            logger.info("DeepSeek API key 已注入")
    except Exception as e:
        logger.warn(f"DeepSeek 密钥注入失败（不影响其他功能）: {e}")

    # 注入 roost 面板地址与访问密钥（图片通道直传用）。
    # 默认 http://127.0.0.1:8080；端口改过的话在 bot.json / 环境变量里覆盖。
    try:
        from core.render.uploader import set_panel_api, set_access_key
        panel = config.get("panelApi") or p.config.get("panelApi")
        if panel:
            set_panel_api(panel)
            logger.info(f"图片通道面板地址已注入: {panel}")
        key = config.get("panelAccessKey") or p.config.get("panelAccessKey")
        if key:
            set_access_key(key)
            logger.info("图片通道面板密钥已注入")
    except Exception as e:
        logger.warn(f"图片通道面板注入失败（不影响其他功能）: {e}")

    # 主线程预热渲染引擎：把浏览器冷启动摊到启动期，首条卡片不再吃冷启动耗时
    _warmup_engine()


def main() -> None:
    """接管主循环，以便在 init 时捕获 dataDir"""
    p.on_message(on_any_message)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            logger.warn(f"收到无法解析的行: {line[:80]}")
            continue

        t = obj.get("t")
        try:
            if t == "init":
                if isinstance(obj.get("config"), dict):
                    p.config.update(obj["config"])
                _on_init(obj)
                p._ready()
            elif t == "msg":
                p._handle(obj)
            elif t == "shutdown":
                logger.info("收到 shutdown，插件退出")
                try:
                    from core.render import html_engine
                    html_engine.shutdown()
                except Exception:
                    pass
                if os.environ.get("STARRAIL_TRACE") == "1":
                    try:
                        from core.render import uploader
                        for item in uploader.phase_trace():
                            logger.info(f"trace {item}")
                    except Exception:
                        pass
                break
        except Exception:
            logger.error("处理消息异常:\n" + traceback.format_exc(limit=3))
            if t == "msg" and "seq" in obj:
                _send({"t": "handled", "seq": obj["seq"]})


if __name__ == "__main__":
    # init 之前先建默认库，避免消息先到时存储未初始化
    init_store(None)
    main()
