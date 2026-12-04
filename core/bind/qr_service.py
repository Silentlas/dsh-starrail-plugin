"""
扫码登录会话管理（拉取式 + 持久化）
roost 插件处理完消息后上下文立刻释放，无法事后主动推送，
所以扫码不靠后台线程，而是让用户发 #星铁扫码状态 来查询。

两种模式：
- game：扫「登录游戏」的二维码（combo/panda），换到 stoken + v1 凭证，战绩类接口认这套
- web ：扫米游社网页登录二维码（passport-api），只拿到 v2 凭证，权限较低

R2-5：会话不只放内存 dict，同时写入 app_setting（key=qr_session::<user_id>），
插件重启（新进程）后 #星铁扫码状态 仍能从库里恢复。会话里只存 ticket / 设备号 /
二维码链接等流程字段，不存任何 Cookie / stoken 等凭证。
"""
import json
import time
from dataclasses import dataclass, field
from typing import Optional

from ..api import game_qr
from ..api.qr_login import (
    QrLoginError, build_cookie_string, create_qr, new_device_id, qr_image_url, query_qr,
)
from ..api.config import (
    GAME_QR_APP_ID, QR_APP_ID, QR_POLL_INTERVAL, QR_RETCODE_CANCELLED,
    QR_RETCODE_EXPIRED, QR_STATUS_CONFIRMED, QR_STATUS_SCANNED,
    QR_TTL, QR_TTL_GAME, QR_TTL_WEB,
)
from ..utils.logger import Logger
from ..utils.store import get_store
from .service import bind_service

logger = Logger("QrService")

MODE_GAME = "game"
MODE_WEB = "web"

SESSION_KEY_PREFIX = "qr_session::"


@dataclass
class QrSession:
    user_id: str
    mode: str
    ticket: str
    device_id: str
    login_url: str
    image_url: Optional[str]
    created_at: float = field(default_factory=time.time)
    last_poll_at: float = 0.0
    status: str = "Init"
    expire_at: float = 0.0

    def expired(self) -> bool:
        deadline = self.expire_at or (self.created_at + QR_TTL)
        return time.time() > deadline

    def minutes_left(self) -> int:
        deadline = self.expire_at or (self.created_at + QR_TTL)
        return max(1, int(round((deadline - time.time()) / 60)))


class QrService:
    def __init__(self):
        self._sessions: dict[str, QrSession] = {}

    # ---------- 持久化（R2-5）----------
    @staticmethod
    def _session_key(user_id: str) -> str:
        return f"{SESSION_KEY_PREFIX}{user_id}"

    def _persist(self, session: QrSession) -> None:
        app_id = GAME_QR_APP_ID if session.mode == MODE_GAME else QR_APP_ID
        data = {
            "user_id": session.user_id,
            "mode": session.mode,
            "app_id": app_id,
            "ticket": session.ticket,
            "device_id": session.device_id,
            "qr_url": session.login_url,
            "image_url": session.image_url,
            "created_at": session.created_at,
            "expire_at": session.expire_at or (session.created_at + QR_TTL),
            "last_poll_at": session.last_poll_at,
            "status": session.status,
        }
        get_store().set_setting(self._session_key(session.user_id), json.dumps(data))

    def _restore(self, user_id: str) -> Optional[QrSession]:
        raw = get_store().get_setting(self._session_key(user_id))
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
        if not data.get("ticket") or not data.get("device_id"):
            return None
        session = QrSession(
            user_id=data["user_id"],
            mode=data.get("mode", MODE_GAME),
            ticket=data["ticket"],
            device_id=data["device_id"],
            login_url=data.get("qr_url") or data.get("login_url", ""),
            image_url=data.get("image_url"),
        )
        session.created_at = float(data.get("created_at") or time.time())
        session.last_poll_at = float(data.get("last_poll_at") or 0.0)
        session.status = data.get("status", "Init")
        session.expire_at = float(data.get("expire_at") or 0.0)
        return session

    def _clear(self, user_id: str) -> None:
        self._sessions.pop(user_id, None)
        get_store().set_setting(self._session_key(user_id), "")

    # ---------- 发起 ----------
    def start(self, user_id: str, mode: str = MODE_GAME) -> tuple[bool, str, Optional[QrSession]]:
        """创建二维码会话"""
        if mode == MODE_GAME:
            return self._start_game(user_id)
        return self._start_web(user_id)

    def _start_game(self, user_id: str) -> tuple[bool, str, Optional[QrSession]]:
        device_id = game_qr.bot_device_id()
        try:
            qr_content, ticket = game_qr.fetch_qr(device_id)
        except game_qr.GameQrError as e:
            return False, f"获取二维码失败：{e.message}", None

        session = QrSession(
            user_id=user_id, mode=MODE_GAME, ticket=ticket, device_id=device_id,
            login_url=qr_content, image_url=game_qr.qr_image_url(qr_content),
            expire_at=game_qr.qr_deadline(qr_content, QR_TTL_GAME),
        )
        self._sessions[user_id] = session
        self._persist(session)
        logger.info(f"用户 {user_id} 发起游戏扫码登录")

        text = (
            "请先长按二维码图片保存到相册，再用【米游社 App】扫码，并在手机上点「确认登录」：\n"
            "「我的」→ 左上角扫码 → 相册 → 选刚保存的二维码图片\n"
            f"二维码只有 {session.minutes_left()} 分钟有效期，扫到后请立刻点「确认登录」，"
            "再发送 #星铁扫码状态 完成绑定\n"
            "（若 App 提示「没有对应游戏账号」，说明手机里登录的米游社账号没绑星铁角色，"
            "换用玩星铁的那个账号，或改用 Cookie 绑定：发 #星铁ck帮助）"
        )
        return True, text, session

    def _start_web(self, user_id: str) -> tuple[bool, str, Optional[QrSession]]:
        device_id = new_device_id()
        try:
            login_url, ticket = create_qr(device_id)
        except QrLoginError as e:
            return False, f"获取二维码失败：{e.message}", None

        session = QrSession(
            user_id=user_id, mode=MODE_WEB, ticket=ticket, device_id=device_id,
            login_url=login_url, image_url=qr_image_url(login_url),
            expire_at=game_qr.qr_deadline(login_url, QR_TTL_WEB),
        )
        self._sessions[user_id] = session
        self._persist(session)
        logger.info(f"用户 {user_id} 发起网页扫码登录")

        text = (
            "请用【米游社 App】扫码并在手机上确认登录：\n"
            "「我的」→ 左上角扫码 → 相册 → 选刚保存的二维码图片\n"
            f"二维码只有 {session.minutes_left()} 分钟有效期，扫到后请立刻确认，"
            "再发送 #星铁扫码状态 完成绑定"
        )
        return True, text, session

    # ---------- 查询 ----------
    def check(self, user_id: str) -> tuple[bool, str]:
        """查询一次扫码状态；确认后直接完成绑定。内存缺失时从库里恢复（R2-5）。"""
        session = self._sessions.get(user_id)
        if not session:
            session = self._restore(user_id)
            if session:
                self._sessions[user_id] = session
        if not session:
            return False, "没有进行中的扫码，请先发送 #星铁扫码登录"

        if session.expired():
            self._clear(user_id)
            return False, "二维码已过期，请重新发送 #星铁扫码登录"

        elapsed = time.time() - session.last_poll_at
        if session.last_poll_at and elapsed < QR_POLL_INTERVAL:
            return False, "查询太频繁，请几秒后再试"
        session.last_poll_at = time.time()

        if session.mode == MODE_GAME:
            return self._check_game(session)
        return self._check_web(session)

    def _check_game(self, session: QrSession) -> tuple[bool, str]:
        try:
            status, payload = game_qr.query_status(session.ticket, session.device_id)
        except game_qr.GameQrError as e:
            logger.warn(f"用户 {session.user_id} 查询游戏扫码状态失败: [{e.retcode}] {e.message}")
            if e.retcode in (-105, -106, -3501, -3505):
                self._clear(session.user_id)
                return False, f"{e.message}\n二维码已失效，请重新发送 #星铁扫码登录"
            if e.retcode == -3503:
                self._clear(session.user_id)
                return False, (
                    "这次扫码被平台判定为设备 / 网络风险，触发了风控。\n"
                    "请更换网络（如手机热点）或换一台设备后，重新发送 #星铁扫码登录；\n"
                    "如需稳定绑定，建议直接 Cookie 绑定：发 #星铁ck帮助 查看步骤"
                )
            return False, e.message
        logger.info(f"游戏扫码状态: {status}")

        session.status = status

        if status == game_qr.GAME_QR_STATUS_CANCELLED:
            self._clear(session.user_id)
            return False, "已在手机上取消登录，请重新发送 #星铁扫码登录"
        if status == game_qr.GAME_QR_STATUS_EXPIRED:
            self._clear(session.user_id)
            return False, "二维码已过期，请重新发送 #星铁扫码登录"
        if status == game_qr.GAME_QR_STATUS_SCANNED:
            return True, "已扫码，请在手机上点击「确认登录」"
        if status != game_qr.GAME_QR_STATUS_CONFIRMED:
            return True, "还没有扫码，请用米游社 App 扫描二维码"

        # 已确认：game_token → stoken → v1 Cookie → 绑定
        try:
            uid, game_token, raw = game_qr.parse_payload(payload)
            logger.info(f"确认 raw 字段: {sorted(raw.keys())} uid={uid} mid={raw.get('mid')} "
                        f"v2={raw.get('is_v2_token')}")
            # 星铁码（app_id=8）必然下发 v2 token，旧换票端点固定 -5300；
            # 其他游戏的码又要求账号里有该游戏角色。这里直接给出可执行的补救，
            # 不再浪费一次性的 game_token 去撞 -5300。
            if raw.get("is_v2_token"):
                raise game_qr.GameQrError(
                    -5300,
                    "本次扫码拿到的登录态权限不足，无法绑定完整体验。\n"
                    "建议改用 Cookie 绑定：发 #星铁ck帮助 查看步骤，或 #星铁绑定 获取推荐路径。",
                )
            # account_id 只认数字（米游社账号 UID）；字母 mid 传给该端点会直接消耗掉
            # 一次性的 game_token，因此不再遍历 candidates。
            numeric_id = ""
            for k in ("aid", "uid", "account_id", "account_id_v2"):
                v = str(raw.get(k) or "")
                if v.isdigit():
                    numeric_id = v
                    break
            if not numeric_id:
                raise game_qr.GameQrError(-1, "登录凭证缺少数字账号 UID")

            cookie = ""
            aid, mid, stoken = "", "", ""
            try:
                aid, mid, stoken = game_qr.exchange_stoken(numeric_id, game_token)
                cookie = game_qr.stoken_to_cookie(aid, mid, stoken)
            except game_qr.GameQrError as stoken_err:
                # 新版客户端扫出的是 v2 game_token，getTokenByGameToken 会回 -5300
                # 「请升级应用版本」。此时改走 getCookieAccountInfoByGameToken，
                # cookie_token 足以让 record 系列接口通过。
                logger.warn(
                    f"用户 {session.user_id} 换 SToken 失败（{stoken_err.retcode}: {stoken_err.message}），"
                    f"改用 cookie_token 兜底"
                )
                aid, cookie_token = game_qr.get_cookie_by_game_token(numeric_id, game_token)
                cookie = f"account_id={aid}; ltuid={aid}; cookie_token={cookie_token}"
            if not cookie:
                raise game_qr.GameQrError(-1, "没有拿到任何可用 Cookie")
        except game_qr.GameQrError as e:
            logger.warn(f"用户 {session.user_id} 换取凭证失败: {e.message}")
            return False, f"换取登录凭证失败：{e.message}"

        logger.info(f"游戏扫码换取凭证成功，uid={uid} mid={mid} 字段={sorted(kv.split('=')[0] for kv in cookie.split('; '))}")
        self._clear(session.user_id)
        ok, msg = bind_service.bind_cookie(session.user_id, cookie, device_id=session.device_id)
        if ok:
            logger.info(f"用户 {session.user_id} 游戏扫码登录并绑定成功")
            return True, "扫码登录成功！\n\n" + msg
        return False, msg

    def _check_web(self, session: QrSession) -> tuple[bool, str]:
        try:
            status, cookies = query_qr(session.ticket, session.device_id)
        except QrLoginError as e:
            if e.retcode in (QR_RETCODE_EXPIRED, QR_RETCODE_CANCELLED):
                self._clear(session.user_id)
            logger.warn(f"用户 {session.user_id} 查询扫码状态失败: [{e.retcode}] {e.message}")
            return False, e.message

        session.status = status

        if status == QR_STATUS_SCANNED:
            return True, "已扫码，请在手机上点击「确认登录」"
        if status != QR_STATUS_CONFIRMED:
            return True, "还没有扫码，请用米游社 App 扫描二维码"

        logger.info(f"确认返回的 Cookie 字段: {sorted(cookies.keys())}")
        try:
            cookie = build_cookie_string(cookies)
        except QrLoginError as e:
            self._clear(session.user_id)
            return False, f"获取凭证失败：{e.message}"

        self._clear(session.user_id)
        ok, msg = bind_service.bind_cookie(session.user_id, cookie, device_id=session.device_id)
        if ok:
            logger.info(f"用户 {session.user_id} 扫码登录并绑定成功")
            return True, "扫码登录成功！\n\n" + msg
        return False, msg

    def cancel(self, user_id: str) -> tuple[bool, str]:
        existed = user_id in self._sessions or bool(self._restore(user_id))
        self._clear(user_id)
        if existed:
            return True, "已取消本次扫码登录"
        return False, "当前没有进行中的扫码"


qr_service = QrService()
