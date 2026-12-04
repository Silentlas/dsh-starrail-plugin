"""
账号绑定相关命令：绑定向导 / 扫码登录 / Cookie 绑定 / 解绑 / 多账号切换

命令名与帮助行以 ``docs/命令清单-0.2.0.md`` 第二节为准；
短信登录已下线（极验滑块硬门槛），不在本模块注册。
"""
from ..registry import Request, Result, register, help_only
from ..utils.logger import Logger
from . import cred
from .qr_service import qr_service
from .service import bind_service

logger = Logger("BindCmd")


def _private_chat_hint(cmd: str) -> str:
    """群聊敏感操作统一引导：告诉用户去哪条私聊路径继续。"""
    return f"这个操作涉及账号信息，请点我头像私聊后发送 {cmd}"


def _identity_private_hint() -> str:
    """身份类命令群聊守卫：列表/切换/解绑/状态会回显昵称与 UID，群聊引导私聊，不在群内展示身份字段。"""
    return "这个操作会展示昵称与 UID，请在私聊我操作，避免身份信息进群。"


def _handle_bind_wizard(req: Request) -> Result:
    """#星铁绑定：按当前绑定状态给唯一推荐路径（UX-2）。"""
    if req.is_group:
        return Result(False, _private_chat_hint("#星铁绑定"))

    bind = bind_service.get_user_bind(req.user_id)
    if not bind or not bind.uid:
        return Result(
            True,
            "你还没有绑定星铁账号。\n"
            "三种方式：UID 只查公开练度；Cookie 是手动粘贴登录态（进阶）；扫码走米游社 App 授权登录。\n"
            "推荐：私聊发送 #星铁绑定uid <你的游戏 UID>，只绑 UID 就能查公开练度，不需要任何凭证。\n"
            "次选：#星铁扫码登录 扫码绑定完整体验；#星铁绑定ck 手动粘贴凭证（进阶）。",
        )

    level = cred.detect_cred_level(bind.cookie)
    if cred.can_query_records(level):
        return Result(
            True,
            f"已绑定完整体验：开拓者 {bind.nickname or '-'}（UID {bind.uid}）。\n"
            "下一步：发 #星铁角色列表 查看展示角色，或 #星铁卡片 看账号概览。",
        )

    return Result(
        True,
        "当前是基础体验，只能查看公开练度与面板。\n"
        "要查体力 / 月历 / 深渊 / 战绩卡片，私聊发送 #星铁扫码登录 升级完整体验。\n"
        "下一步：先发 #星铁角色列表 看看当前公开角色。",
    )


def _handle_qr_login(req: Request) -> Result:
    if req.is_group:
        return Result(False, _private_chat_hint("#星铁扫码登录"))
    ok, text, session = qr_service.start(req.user_id, mode="game")
    image = session.image_url if session else None
    return Result(ok, text, image=image)


def _handle_qr_status(req: Request) -> Result:
    ok, text = qr_service.check(req.user_id)
    return Result(ok, text)


def _handle_qr_cancel(req: Request) -> Result:
    ok, text = qr_service.cancel(req.user_id)
    return Result(ok, text)


def _handle_bind_cookie(req: Request) -> Result:
    if req.is_group:
        return Result(False, _private_chat_hint("#星铁绑定ck"))
    cookie = " ".join(req.args).strip()
    if not cookie:
        return Result(
            False,
            "请提供 Cookie，格式：#星铁绑定ck <你的Cookie>\n"
            "不清楚怎么复制：发送 #星铁ck帮助 查看图文获取步骤",
        )
    ok, msg = bind_service.bind_cookie(req.user_id, cookie)
    return Result(ok, msg)


def _handle_unbind(req: Request) -> Result:
    # 身份类命令群聊守卫：回执含昵称 / UID，群聊引导私聊
    if req.is_group:
        return Result(False, _identity_private_hint())

    store = bind_service.store
    accounts = store.list_accounts(req.user_id)
    mirror = store.get_user_bind(req.user_id)
    if not accounts and not mirror:
        return Result(False, "你还没有绑定账号，私聊发送 #星铁绑定 查看推荐绑定方式")

    # 老库镜像单账号：没有多账号列表可回执，沿用直解绑
    if not accounts:
        ok, msg = bind_service.unbind(req.user_id)
        return Result(ok, msg)

    chosen = store.get_chosen_account(req.user_id) or accounts[0]
    # GC-11 同款 pending-confirm 会话状态：首次只落待确认标记并回执，
    # 同一用户再发一次本命令才真正解绑；标记与当前账号 (seq, uid) 绑定，换号后需重新确认。
    pending_key = f"unbind_pending:{req.user_id}"
    pending = store.get_setting(pending_key)
    expected = f"{chosen.seq}:{chosen.uid or ''}"
    if pending != expected:
        store.set_setting(pending_key, expected)
        remaining = len(accounts) - 1
        keep = (f"其余 {remaining} 个账号仍保留，可用 #星铁账号列表 查看"
                if remaining > 0 else "这是当前唯一绑定的账号")
        return Result(
            False,
            f"将解绑当前账号：{chosen.nickname or '-'}（UID {chosen.uid or '-'}）。\n"
            f"{keep}\n确认解绑请再发一次 #星铁解绑；取消请忽略本条消息。",
        )

    store.set_setting(pending_key, "")
    ok, msg = bind_service.unbind(req.user_id)
    return Result(ok, msg)


def _handle_unbind_all(req: Request) -> Result:
    # 身份类命令群聊守卫：回执含账号数量与身份信息，群聊引导私聊
    if req.is_group:
        return Result(False, _identity_private_hint())

    store = bind_service.store
    accounts = store.list_accounts(req.user_id)
    mirror = store.get_user_bind(req.user_id)
    if not accounts and not mirror:
        return Result(False, "你还没有绑定账号，私聊发送 #星铁绑定 查看推荐绑定方式")

    # 两步确认：首次回执待确认标记，同一用户再发一次才删除全部账号
    pending_key = f"unbind_all_pending:{req.user_id}"
    pending = store.get_setting(pending_key)
    count = len(accounts) + (1 if mirror else 0)
    if pending != "1":
        store.set_setting(pending_key, "1")
        return Result(
            False,
            f"将删除该 QQ 下全部 {count} 个绑定账号，此操作不可恢复。\n"
            "确认请再发一次 #星铁解绑全部；取消请忽略本条消息。",
        )

    store.set_setting(pending_key, "")
    ok, msg = bind_service.unbind_all(req.user_id)
    return Result(ok, msg)


def _handle_account_list(req: Request) -> Result:
    # 身份类命令群聊守卫：列表回显昵称 / UID / 等级，群聊引导私聊
    if req.is_group:
        return Result(False, _identity_private_hint())
    ok, msg = bind_service.list_accounts_text(req.user_id)
    return Result(ok, msg)


def _handle_account_switch(req: Request) -> Result:
    # 身份类命令群聊守卫：切换结果回显昵称 / UID，群聊引导私聊
    if req.is_group:
        return Result(False, _identity_private_hint())
    raw_seq = req.args[0].strip() if req.args else ""
    if not raw_seq:
        return Result(False, "用法：#星铁切换账号 <序号>，序号见 #星铁账号列表")
    ok, msg = bind_service.switch_account(req.user_id, raw_seq)
    return Result(ok, msg)


# ---- 注册（规范名 + 高频别名；别名共用同一帮助行，菜单不单独成行）----
register(
    ("星铁绑定",),
    _handle_bind_wizard,
    help_line="#星铁绑定 - 绑定账号：按你的当前状态给唯一推荐",
    group="账号",
)
register(
    ("星铁扫码登录", "星铁扫码", "星铁游戏扫码登录"),
    _handle_qr_login,
    help_line="#星铁扫码登录 - 米游社扫码绑定（推荐，私聊）",
    group="账号",
)
register(
    ("星铁扫码状态", "星铁登录状态", "星铁扫码查询"),
    _handle_qr_status,
    help_line="#星铁扫码状态 - 查看扫码结果并完成绑定",
    group="账号",
)
register(
    ("星铁取消扫码", "星铁扫码取消"),
    _handle_qr_cancel,
    help_line="#星铁取消扫码 - 取消本次扫码登录",
    group="账号",
)
register(
    ("星铁绑定ck", "星铁绑定CK"),
    _handle_bind_cookie,
    help_line="#星铁绑定ck <Cookie> - 手动粘贴 Cookie 绑定（进阶）",
    group="账号",
)
register(
    ("星铁解绑",),
    _handle_unbind,
    help_line="#星铁解绑 - 解绑当前选中的账号（其余账号保留）",
    group="账号",
)
register(
    ("星铁解绑全部", "星铁全部解绑"),
    _handle_unbind_all,
    help_line="#星铁解绑全部 - 删除该 QQ 下所有绑定账号",
    group="账号",
)
register(
    ("星铁账号列表", "星铁多账号", "星铁我的账号"),
    _handle_account_list,
    help_line="#星铁账号列表 - 查看已绑定的全部星铁账号",
    group="账号",
)
register(
    ("星铁切换账号", "星铁切换"),
    _handle_account_switch,
    help_line="#星铁切换账号 <序号> - 切换当前使用的账号",
    group="账号",
)

# 内置命令的帮助行（分发仍由 router 处理）
help_only(
    ("星铁ck帮助", "星铁cookie帮助", "ck帮助", "cookie帮助"),
    "#星铁ck帮助 - Cookie 获取教程",
    group="账号",
)
