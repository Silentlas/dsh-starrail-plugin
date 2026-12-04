"""
账号绑定服务
Cookie 校验 → 自动拉取星铁 UID/区服/昵称 → 持久化
支持多账号（R2-4）：一个 QQ 可绑多个星铁账号，is_chosen 标当前选中；
user_bind 表作为当前选中账号的镜像，保证老命令 / 老库兼容。
"""
import re
import time
import uuid
from typing import Optional

from ..api import token_exchange
from ..api.client import MhyApiError, MhyClient
from ..api.record import get_game_roles
from ..utils.logger import Logger
from ..utils.store import Account, UserBind, get_store
from . import cred

logger = Logger("BindService")

# 记录类命令（需要 v1 凭证）的统一清单，绑定状态文案与不可用提示共用
RECORD_FEATURES = "体力（#星铁体力）、月历（#星铁月历）、深渊（#星铁深渊）、签到（#星铁签到）、战绩卡片的战绩部分"

# 真正未绑定（无 UID）引导；仅绑 UID 的场景不得使用这条口径
NOT_BOUND_HINT = "你还没有绑定账号，请私聊发送 #星铁绑定 查看推荐绑定方式"


def _extract_device_id_from_cookie(cookie: str) -> str:
    """
    BIND-03 修复：从 Cookie 里提取 _MHYUUID / device_fp，
    这才是米游社认定的设备号；取不到再生成随机 UUID。
    """
    if not cookie:
        return ""
    # 常见的设备标识字段
    for key in ("_MHYUUID", "device_fp", "MHYUUID"):
        m = re.search(rf"{key}=([^;,\s]+)", cookie, re.IGNORECASE)
        if m and m.group(1):
            return m.group(1).strip()
    return ""


def validate_cookie(cookie: str, device_id: Optional[str] = None) -> tuple[bool, str]:
    """
    绑定前校验：调 getUserGameRolesByCookie，明确区分三种失效。
    返回 (是否有效, 提示文案)。
    不在日志里打印 Cookie，只打长度/前 6 位。
    """
    cookie = (cookie or "").strip()
    if not cookie:
        return False, "Cookie 为空，请重新复制完整 Cookie"

    # P0-3：用凭证分级替代子串判断——cookie_token_v2 不能命中 cookie_token。
    if cred.detect_cred_level(cookie) == cred.LEVEL_NONE:
        return False, "Cookie 内容不完整，没能识别出有效登录字段。\n请重新复制完整 Cookie 后再发 #星铁绑定ck <Cookie>"

    try:
        client = MhyClient(cookie, device_id=device_id)
        roles = get_game_roles(client)
    except MhyApiError as e:
        code = e.retcode
        if code == 10001:
            return False, "登录态已失效，请重新登录米游社后复制完整 Cookie，再 #星铁绑定ck"
        if code == -100:
            return False, "登录凭证已失效，请重新获取完整 Cookie"
        if code == 1034:
            return False, "操作被平台风控限制，请稍后再试"
        if code == -1:
            return False, "网络请求失败，请稍后重试"
        return False, f"Cookie 校验失败：{e.message}"
    except Exception as e:
        logger.error("校验 Cookie 时发生未预期错误", e)
        return False, "校验失败，请稍后重试"

    if not roles:
        return False, "该 Cookie 下没有查询到星铁角色，请确认已绑定星铁账号"

    role = next((r for r in roles if r.is_chosen), roles[0])
    return True, f"ok::{role.game_uid}::{role.region}::{role.nickname}::{len(roles)}"


class BindService:
    @property
    def store(self):
        """
        每次现取：store 由插件入口在收到 init（拿到 dataDir）后才切到正确路径。
        如果在 __init__ 里缓存 get_store()，就会一直用 import 时的兜底库，
        表现为「绑定成功但数据写进了插件目录下的 data/，而不是 roost 下发的 dataDir」。
        """
        return get_store()

    # ---------- 内部工具 ----------
    @staticmethod
    def _account_to_bind(account: Account) -> UserBind:
        return UserBind(
            qq_id=account.qq_id, cookie=account.cookie, uid=account.uid,
            region=account.region, nickname=account.nickname,
            device_id=account.device_id, cred_level=account.cred_level,
            bind_time=account.updated_at,
        )

    def _sync_mirror(self, qq_id: str) -> None:
        """把当前选中账号同步进 user_bind 镜像，兼容只认老表的命令与老库。"""
        chosen = self.store.get_chosen_account(qq_id)
        if not chosen:
            self.store.remove_user_bind(qq_id)
            return
        self.store.set_user_bind(qq_id, {
            "cookie": chosen.cookie,
            "uid": chosen.uid,
            "region": chosen.region,
            "nickname": chosen.nickname,
            "device_id": chosen.device_id,
            "cred_level": chosen.cred_level,
        })

    # ---------- 绑定 ----------
    def bind_cookie(self, qq_id: str, cookie: str, device_id: Optional[str] = None) -> tuple[bool, str]:
        """
        绑定米游社 Cookie
        会先校验 Cookie 并拉取绑定的星铁角色，再落库
        device_id：扫码登录时那次会话用的设备号，后续查询必须沿用，否则 record 接口会被拒
        """
        cookie = (cookie or "").strip()
        # BIND-03 修复：设备号优先级
        # 1. 扫码路径传入的 device_id（最优先）
        # 2. Cookie 里的 _MHYUUID / device_fp（浏览器 Cookie 自带的设备标识）
        # 3. 都取不到，才生成随机 UUID
        if not device_id:
            device_id = _extract_device_id_from_cookie(cookie)
        if not device_id:
            device_id = str(uuid.uuid4())
        ok, msg = validate_cookie(cookie, device_id=device_id)
        if not ok:
            logger.warn(f"用户 {qq_id} Cookie 校验未通过: {msg[:60]}")
            return False, msg

        # v1 补全：Cookie 里带 stoken / stoken_v2 时，本地换出缺失的 ltoken / cookie_token。
        # 只补不覆盖、失败不影响绑定，所以放在校验通过之后、落库之前。
        cookie, filled = token_exchange.fill_v1_from_stoken(cookie, device_id=device_id)
        if filled:
            logger.info(f"用户 {qq_id} 绑定补全 v1 字段: {', '.join(filled)}")

        # msg 形如 "ok::<uid>::<region>::<nickname>::<role_count>"
        try:
            _, uid, region, nickname, role_count = msg.split("::", 4)
            role_count = int(role_count)
        except ValueError:
            return False, "校验返回数据异常，请重试"

        level = cred.detect_cred_level(cookie)
        self.store.upsert_account(qq_id, uid, region, nickname, cookie, device_id, level)
        self._sync_mirror(qq_id)
        logger.info(f"用户 {qq_id} 绑定成功: uid={uid} region={region} level={level}")

        extra = ""
        if role_count > 1:
            extra = f"\n（检测到 {role_count} 个角色，已默认绑定 {nickname}）"

        head = (
            f"绑定成功！\n开拓者：{nickname}\nUID：{uid}\n"
            f"区服：{region}{extra}"
        )
        if cred.can_query_records(level):
            topup = "\n（已自动补全缺失的登录字段）" if filled else ""
            return True, head + topup + "\n\n可查体力 / 月历 / 深渊 / 战绩卡片"

        # 基础体验：明确告知权限边界，不要让用户在体力/深渊上反复撞墙
        return True, (
            head + "\n\n"
            "当前仅可查公开练度；体力/月历/深渊需要完整体验登录态，可改用游戏扫码绑定。\n"
            + cred.RECORD_FEATURE_HINT
        )

    # ---------- 巡检 ----------
    def check_bind_health(self, qq_id: str) -> tuple[str, str]:
        """
        巡检：返回 (status, text)
        status ∈ {ok, limited, expired, error, not_bound, uid_only}
        - ok：v1 游戏登录凭证，记录类接口可用
        - limited：凭证有效但只有 v2 网页凭证，只能查公开练度
        - uid_only：只绑了 UID、没有登录凭证，可查公开练度，不算未绑定
        - not_bound：连 UID 都没绑
        会真实打一次 getUserGameRolesByCookie 判断 Cookie 是否还有效。
        """
        bind = self.get_user_bind(qq_id)
        if not bind or not bind.uid:
            return "not_bound", NOT_BOUND_HINT

        if not bind.cookie:
            # 仅绑 UID：没有 Cookie 可验，也不能报「未绑定」；
            # 口径与 v2 基础体验一致：公开练度可查，记录类功能需升级完整体验。
            base = (
                f"UID：{bind.uid or '-'}\n"
                f"区服：{bind.region or '-'}"
            )
            return "uid_only", (
                f"绑定状态：仅绑 UID（暂无完整体验凭证）\n{base}\n"
                "当前可查：公开练度 / 角色面板\n"
                f"当前不可用：{RECORD_FEATURES}\n"
                f"{cred.UID_ONLY_HINT}"
            )

        ok, msg = validate_cookie(bind.cookie, device_id=bind.device_id)

        # 剩余可用天数：Cookie 有效期官方未公布精确天数，30 天为社区惯例估算
        # （约一个月，以官方为准）；仅用于提前提醒，不作为失效判定依据
        cookie_ttl_days = 30
        days_left = ""
        if bind.bind_time:
            elapsed_days = (time.time() - bind.bind_time) / 86400
            remain = cookie_ttl_days - int(elapsed_days)
            if remain <= 0:
                days_left = "\n距绑定已超约一个月，Cookie 大概率已过期，建议重新绑定"
            elif remain <= 7:
                days_left = f"\nCookie 剩余有效期约 {remain} 天（估算，以官方为准），请提前准备重新绑定"
            else:
                days_left = f"\nCookie 剩余有效期约 {remain} 天（估算，以官方为准）"

        if not ok:
            # 失效文案直接透传，由 validate_cookie 区分 10001 / -100 / 网络错误
            if "10001" in msg or "-100" in msg:
                return "expired", f"绑定状态：已失效\n{msg}{days_left}"
            return "error", f"绑定状态：检查失败\n{msg}"

        level = bind.cred_level or cred.detect_cred_level(bind.cookie)
        base = (
            f"开拓者：{bind.nickname or '-'}\n"
            f"UID：{bind.uid or '-'}\n"
            f"区服：{bind.region or '-'}"
        )

        if cred.can_query_records(level):
            return "ok", (
                f"绑定状态：正常\n{base}\n"
                f"凭证：{cred.level_label(level)}，{RECORD_FEATURES}可用"
                f"{days_left}"
            )

        # v2：不再用「正常」误导，列清不可用功能与补救步骤
        return "limited", (
            f"绑定状态：凭证有效，但仅可查公开练度（{cred.level_label(level)}）\n"
            f"{base}\n"
            f"凭证等级：{cred.level_label(level)}\n"
            f"当前不可用：{RECORD_FEATURES}\n"
            f"可查：公开练度 / 角色面板\n"
            f"{cred.RECORD_FEATURE_HINT}"
            f"{days_left}"
        )

    # ---------- 查询 / 切换 / 解绑 ----------
    def get_user_bind(self, qq_id: str) -> Optional[UserBind]:
        """返回当前选中账号；账号表为空时回退 user_bind 老库镜像。"""
        account = self.store.get_chosen_account(qq_id)
        if account:
            return self._account_to_bind(account)
        return self.store.get_user_bind(qq_id)

    @staticmethod
    def _account_label(level: str, uid: str) -> str:
        """列表等级标签：纯 UID 绑定不显示「未绑定」，避免误以为没绑上。"""
        if level == cred.LEVEL_NONE and uid:
            return "仅绑 UID"
        return cred.level_label(level)

    def list_accounts_text(self, qq_id: str) -> tuple[bool, str]:
        accounts = self.store.list_accounts(qq_id)
        if not accounts:
            bind = self.store.get_user_bind(qq_id)
            if bind and bind.uid:
                level = bind.cred_level or cred.detect_cred_level(bind.cookie)
                return True, (
                    "已绑定账号：\n"
                    f"1. {bind.nickname or '开拓者'}（UID {bind.uid or '-'}）（当前）"
                    f"｜{self._account_label(level, bind.uid)}"
                )
            return False, "你还没有绑定账号，私聊发送 #星铁绑定 查看推荐绑定方式"

        lines = ["已绑定账号："]
        for account in accounts:
            mark = "（当前）" if account.is_chosen else ""
            lines.append(
                f"{account.seq}. {account.nickname or '开拓者'}（UID {account.uid or '-'}）"
                f"{mark}｜{self._account_label(account.cred_level, account.uid)}"
            )
        lines.append("\n切换：#星铁切换账号 <序号>")
        return True, "\n".join(lines)

    def switch_account(self, qq_id: str, raw_seq: str) -> tuple[bool, str]:
        accounts = self.store.list_accounts(qq_id)
        if not accounts:
            return False, "你还没有绑定账号，私聊发送 #星铁绑定 查看推荐绑定方式"
        try:
            seq = int(str(raw_seq).strip())
        except (ValueError, TypeError):
            return False, "序号格式不正确：#星铁切换账号 <序号>，例如 #星铁切换账号 1"
        if not any(a.seq == seq for a in accounts):
            return False, f"序号越界：当前共 {len(accounts)} 个账号，序号 1~{len(accounts)}"

        self.store.choose_account(qq_id, seq)
        self._sync_mirror(qq_id)
        chosen = self.store.get_chosen_account(qq_id)
        return True, f"已切换到：{chosen.nickname or '-'}（UID {chosen.uid or '-'}）"

    def unbind(self, qq_id: str) -> tuple[bool, str]:
        """解绑当前选中账号；其余账号保留。"""
        accounts = self.store.list_accounts(qq_id)
        if not accounts:
            if not self.store.get_user_bind(qq_id):
                return False, "你还没有绑定账号，私聊发送 #星铁绑定 查看推荐绑定方式"
            self.store.remove_user_bind(qq_id)
            logger.info(f"用户 {qq_id} 解绑成功（老库镜像）")
            return True, "解绑成功，绑定信息已删除"

        chosen = self.store.get_chosen_account(qq_id) or accounts[0]
        self.store.remove_account(qq_id, chosen.seq)
        remaining = self.store.list_accounts(qq_id)
        if remaining:
            self._sync_mirror(qq_id)
            logger.info(f"用户 {qq_id} 解绑账号 seq={chosen.seq}，剩余 {len(remaining)} 个")
            return True, (
                f"已解绑当前账号：{chosen.nickname or '-'}（UID {chosen.uid or '-'}）\n"
                f"其余 {len(remaining)} 个账号仍保留，可用 #星铁账号列表 查看"
            )
        self.store.remove_user_bind(qq_id)
        logger.info(f"用户 {qq_id} 解绑最后一个账号 seq={chosen.seq}")
        return True, "解绑成功，绑定信息已删除"

    def unbind_all(self, qq_id: str) -> tuple[bool, str]:
        count = self.store.remove_all_accounts(qq_id)
        self.store.remove_user_bind(qq_id)
        if count == 0:
            return False, "你还没有绑定账号，私聊发送 #星铁绑定 查看推荐绑定方式"
        logger.info(f"用户 {qq_id} 解绑全部账号，共 {count} 个")
        return True, f"已删除全部 {count} 个绑定账号"

    def get_client(self, qq_id: str) -> tuple[Optional[MhyClient], Optional[UserBind], str]:
        """
        获取已绑定的客户端
        返回 (client, bind, 错误提示)；成功时错误提示为空字符串。
        三态口径：
        - 无 UID：真正未绑定，回未绑定引导；
        - 有 UID 无 Cookie：仅绑 UID，回凭证不足提示（bind 仍返回，便于命令层取 UID），
          不得报「未绑定」；
        - 有 Cookie：构造客户端。
        BIND-04 修复：device_id 为空时从 Cookie 提取或生成随机 UUID，并回写数据库，
        避免每次请求设备号都变导致 record 接口 10041。
        """
        bind = self.get_user_bind(qq_id)
        if not bind or not bind.uid:
            return None, None, NOT_BOUND_HINT
        if not bind.cookie:
            return None, bind, cred.UID_ONLY_HINT

        device_id = bind.device_id
        if not device_id:
            # 老库 device_id 为 NULL 的行：优先从 Cookie 提取，取不到再生成随机
            device_id = _extract_device_id_from_cookie(bind.cookie) or str(uuid.uuid4())
            self.store.set_user_bind(qq_id, {"device_id": device_id})
            account = self.store.get_chosen_account(qq_id)
            if account:
                self.store.update_account_device(qq_id, account.seq, device_id)
            bind.device_id = device_id
            logger.info(f"用户 {qq_id} 回填 device_id（老库 NULL 修复）")

        return MhyClient(bind.cookie, device_id=device_id), bind, ""


bind_service = BindService()
