"""
命令路由层
与传输方式无关：roost 插件入口、本地测试都调用这里的 handle()
业务命令一律走 core.registry 注册表，本文件只做骨架分发
"""
import re

from . import registry
from . import intent
from .registry import Request, Result
from .utils.logger import Logger
from .utils.ratelimit import rate_limiter

logger = Logger("Router")

COMMAND_PREFIXES = ("#", "/", "！", "!")

# 教程域名口径（2026-11-30 A 级实测）：
# - www.miyoushe.com 官方主域，DNS 解析 + HTTP 200 可达；
# - bbs.miyoushe.com、mys.mihoyo.com 均为 NXDOMAIN，已从教程移除；
# - 抓包请求只按后缀域名泛指，不点名失效主机。
COOKIE_HELP_TEXT = """【如何获取 Cookie】
Cookie 是米游社登录态，仅用于拉取你授权账号的练度数据；请在私聊发送，群里不处理敏感信息。
1. 电脑浏览器打开 www.miyoushe.com 并登录米游社
2. 按 F12 打开开发者工具，切到「网络(Network)」标签
3. 随便点一条发往 miyoushe.com 或 mihoyo.com 域名的请求
4. 在「请求头(Request Headers)」里找到 Cookie 那一行，整行复制
5. 私聊机器人发送：#星铁绑定ck <刚才复制的内容>

Cookie 整行复制即可，不用挑字段；有效期约一个月（社区惯例估算，以官方为准），失效时重新复制一次。"""


def parse_command(content: str) -> tuple[str, list[str]]:
    """
    从正文里解析出「星铁XXX」形式的命令与参数
    支持 #星铁体力、/星铁体力、星铁体力、#星铁角色 黄泉
    """
    text = (content or "").strip()
    for p in COMMAND_PREFIXES:
        if text.startswith(p):
            text = text[len(p):].strip()
            break

    parts = re.split(r"\s+", text) if text else []
    if not parts:
        return "", []

    head = parts[0]
    if not head.startswith("星铁"):
        return "", []
    return head, parts[1:]


def handle(req: Request) -> Result:
    """
    统一入口
    分发顺序：限流 → 内置命令（帮助/Cookie帮助）→ 注册表 → 未知
    """
    command = (req.command or "").strip()
    args = req.args or []

    if not command:
        command, args = parse_command(req.content)
        # 显式命令没解析出来时，再走自然语言意图解析（仅星铁领域词命中才接管）
        if not command:
            hit = intent.parse_intent(req.content)
            if hit:
                command, args = hit
        # 写回 req：handler 里用的是 req.args，不能只改局部变量
        req.command = command
        req.args = args

    if not command:
        return Result(False, "")

    # 频率限制：群聊同时限制群维度
    if req.is_group and req.group_id and not rate_limiter.check_group(req.group_id):
        return Result(False, "本群请求过于频繁，请稍后再试")
    if not rate_limiter.check_user(req.user_id):
        return Result(False, "操作太频繁了，请 1 分钟后再试")

    # 帮助命令：兼容「#星铁帮助 全部」与「#星铁帮助全部」连写（XS-12）
    if command in ("星铁帮助", "星铁help", "星铁") or command.startswith(("星铁帮助", "星铁help")):
        joined = " ".join([command, *[str(a) for a in args]])
        mode = "all" if "全部" in joined else "default"
        return Result(True, registry.help_text(mode))

    if command in ("星铁cookie帮助", "星铁ck帮助", "cookie帮助", "ck帮助"):
        return Result(True, COOKIE_HELP_TEXT)

    if command == "星铁自检":
        # 惰性导入：自检模块由并行工作包提供，未就绪时给降级提示，import 不炸
        try:
            from .selfcheck import run as _selfcheck_run
        except ImportError:
            return Result(False, "自检模块尚未就绪，请稍后再试")
        return _selfcheck_run(req)

    handler = registry.resolve(command)
    if handler is not None:
        try:
            return handler(req)
        except Exception as e:
            logger.error(f"命令 {command} 执行异常: {e}")
            return Result(False, f"{command} 出错了，请稍后重试")

    return Result(False, f"未知指令：{command}\n发 #星铁帮助 查看全部命令，或 #星铁绑定 获取上手引导")


# ---- 触发各业务模块的命令注册 ----
# 放在文件末尾：这些模块 import 时只调 register()，不反向依赖 router，
# 因此不会形成循环导入。新增模块在下面加一行即可。
from .bind import commands as _bind_commands  # noqa: E402,F401
from .api import commands as _api_commands  # noqa: E402,F401
from .character import commands as _character_commands  # noqa: E402,F401
from .ai import commands as _ai_commands  # noqa: E402,F401
from .gacha import commands as _gacha_commands  # noqa: E402,F401
from .misc import commands as _misc_commands  # noqa: E402,F401
from .gacha import sim as _gacha_sim  # noqa: E402,F401
from .gacha import srgf as _gacha_srgf  # noqa: E402,F401
from .atlas import commands as _atlas_commands  # noqa: E402,F401
from .reference import commands as _reference_commands  # noqa: E402,F401
from .guide import commands as _guide_commands  # noqa: E402,F401
from .simulated import commands as _sim_commands  # noqa: E402,F401
from .simulated import abyss_friends as _sim_friends  # noqa: E402,F401
from .daily import commands as _daily_commands  # noqa: E402,F401
from .economy import commands as _economy_commands  # noqa: E402,F401
from .web import commands as _web_commands  # noqa: E402,F401

# 自检命令由 core.selfcheck 提供（惰性分发，见 handle()）；这里只登记帮助行
registry.help_only(
    ("星铁自检",),
    "#星铁自检 - 运行状态自检（TLS/数据源/凭证/缓存/版本）",
    group="其它",
)
