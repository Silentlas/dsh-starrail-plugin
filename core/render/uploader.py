"""
把本地 PNG / 文件直传 QQ 并发出（经 roost 面板的 /api/qq/call），不经图床。

上传失败不抛异常，返回 False；失败原因记在模块级 last_error()，供入口层写日志。

参数约定（对照 roost 源码 src/web/qq-call.js::buildCallArgs）：
  - uploadMedia(scene, target, opts)：__target 传场景 "c2c"/"group"，
    __rest 传 [receiver]，其余键合成 opts 对象；
  - sendC2C(openid, opts) / sendGroup(groupOpenid, opts)：
    __target 直接传接收方 openid / group_openid，其余键合成 opts 对象；
  - 富媒体图片 msgType=7：报文里不要带 content（空格 / 正文都会被判类型不匹配），
    media 是 {"file_info": file_info} 对象，不是裸 file_info 字符串。
"""
import base64
import hashlib
import http.client
import os
import ssl
import time
from collections import deque
from typing import Optional

import requests
from requests.adapters import HTTPAdapter

from ..api.config import RENDER_PANEL_API
from ..utils.logger import Logger

logger = Logger("Render.Uploader")

# 官方 file_data 上限 5MB（指 base64 编码后的字节数，不是原始文件大小）
MAX_DIRECT = 5 * 1024 * 1024

# 面板 /api/qq/call 的 JSON 体实测软上限约 256KB（框架 readBody 默认值，不可配）。
# 直传报文只给 230KB 余量：base64 后超过这个值就改走分片上传，不再硬塞单包。
DIRECT_B64_LIMIT = 230 * 1024

# md5_10m 取前 10002432 字节（官方写死的数字，不是整数 MB）
MD5_10M_SIZE = 10_002_432

# 分片业务错误码（对照 roost src/api.js）：
# 40093001 分片转存通道异常，可重试；40093002 日配额用完，重试无用，立即放弃
CODE_TRANSIENT = 40093001
CODE_QUOTA = 40093002

# 单次面板请求的硬上限；实际超时再按命令预算剩余时间收窄（见 _http_timeout）
HTTP_TIMEOUT_CAP = 8.0

# 幂等上传 / 合并类调用允许一次有界重试；发送类调用绝不重试（防重复消息）
_RETRYABLE_METHODS = {"uploadPrepare", "uploadPartFinish", "uploadMedia"}
# 重试前要求的剩余预算下限：不够就立即失败，不占着预算等
RETRY_MIN_BUDGET = 1.2
# 可重试的 socket 层异常（超时 / 连接中断）；HTTP 业务拒绝不重试
_RETRYABLE_EXC = (
    requests.exceptions.ReadTimeout,
    requests.exceptions.ConnectTimeout,
    requests.exceptions.Timeout,
    requests.exceptions.ConnectionError,
)

# 阶段轨迹：供验收探针 / 日志定位 prepare / PUT / finish / merge / send 耗时与超时。
# 有界：长进程内只保留最近 200 条，避免无限增长吃内存。
_TRACE_MAXLEN = 200
_trace: deque[dict] = deque(maxlen=_TRACE_MAXLEN)


def phase_trace() -> list[dict]:
    """复制当前阶段轨迹（不触网）；测试可清 _trace。"""
    return list(_trace)


def _record_phase(method: str, phase: str, ms: float, timeout: float,
                  ok: bool, left: float, detail: str = "") -> None:
    _trace.append({
        "method": method, "phase": phase, "ms": round(ms * 1000, 1),
        "timeout": round(timeout, 2), "ok": ok,
        "left": round(left, 2), "detail": detail,
    })

# 面板地址与访问密钥：默认值在 config.py，
# 可被环境变量 RENDER_PANEL_API / RENDER_ACCESS_KEY 覆盖，
# 也可由 main.py 在 init 后调 set_panel_api() / set_access_key() 注入
_panel_api: str = (os.environ.get("RENDER_PANEL_API", "").rstrip("/")
                   or RENDER_PANEL_API)
_access_key: Optional[str] = os.environ.get("RENDER_ACCESS_KEY") or None

# 最近一次失败的人可读原因（不含 retcode / 内部字段名，仅供日志）
_last_error: str = ""
# 最近一次成功发送的消息标识（面板 result.id / message_id）
_last_msg_id: str = ""


def last_msg_id() -> str:
    """最近一次成功发送的消息标识；无成功发送时为空串。"""
    return _last_msg_id


class _TLS12Adapter(HTTPAdapter):
    """把会话 TLS 上限钉到 1.2（本机 OpenSSL 到部分 CDN 的 1.3 握手会被中断）。"""

    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        ctx = ssl.create_default_context()
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        kwargs["ssl_context"] = ctx
        return super().init_poolmanager(connections, maxsize, block, **kwargs)


_session_default: Optional[requests.Session] = None
_session_tls12: Optional[requests.Session] = None


def _put_sessions() -> tuple[requests.Session, requests.Session]:
    global _session_default, _session_tls12
    if _session_default is None:
        _session_default = requests.Session()
        _session_tls12 = requests.Session()
        _session_tls12.mount("https://", _TLS12Adapter())
    return _session_default, _session_tls12


def set_panel_api(url: str) -> None:
    """main.py 在 init 后注入真实面板地址（端口可能在 bot.json 里改过）"""
    global _panel_api
    if url:
        _panel_api = url.rstrip("/")
        logger.info(f"面板地址已设置: {_panel_api}")


def set_access_key(key: Optional[str]) -> None:
    """面板若设了访问密钥，从 roost 配置读进来；不要硬编码"""
    global _access_key
    _access_key = key or None


def last_error() -> str:
    """最近一次上传 / 发送失败的人可读原因；成功后为空串。供入口层写日志。"""
    return _last_error


def _set_error(reason: str) -> None:
    global _last_error
    _last_error = reason or ""


def _http_timeout() -> float:
    """
    按命令预算剩余时间收窄单次请求超时：
    不得超过 remaining()，下限 1.0s，避免预算耗尽后仍长时间阻塞。
    预算模块不可用时退回到 HTTP_TIMEOUT_CAP。
    """
    try:
        from ..utils import budget
        left = budget.remaining()
    except Exception:
        left = HTTP_TIMEOUT_CAP
    return max(1.0, min(HTTP_TIMEOUT_CAP, left))


def _budget_left() -> float:
    """命令预算剩余秒数；预算模块不可用时退回单次硬上限。"""
    try:
        from ..utils import budget
        return budget.remaining()
    except Exception:
        return HTTP_TIMEOUT_CAP


def _post_once(payload: dict, timeout: float) -> tuple[Optional[dict], Optional[Exception]]:
    """单次面板调用；返回 (body, exc)，不做重试。"""
    headers = {"Content-Type": "application/json"}
    if _access_key:
        headers["Authorization"] = f"Bearer {_access_key}"
    try:
        r = requests.post(f"{_panel_api}/api/qq/call",
                          json=payload, headers=headers, timeout=timeout)
        return r.json(), None
    except Exception as e:
        return None, e


def _post(payload: dict) -> Optional[dict]:
    method = (payload or {}).get("method", "")
    timeout = _http_timeout()
    t0 = time.monotonic()
    body, exc = _post_once(payload, timeout)
    if exc is None:
        _record_phase(method, "post", time.monotonic() - t0, timeout, True,
                      _budget_left())
        return body
    _record_phase(method, "post", time.monotonic() - t0, timeout, False,
                  _budget_left(), type(exc).__name__)

    # 仅幂等上传/合并类 + 剩余预算 ≥1.2s 时重试一次；发送类绝不重试（防重复消息）
    retryable = method in _RETRYABLE_METHODS
    left = _budget_left()
    if retryable and isinstance(exc, _RETRYABLE_EXC) and left >= RETRY_MIN_BUDGET:
        logger.warn(f"{method} 网络异常 {type(exc).__name__}，剩余 {left:.1f}s，重试一次")
        time.sleep(min(0.1, max(0.0, left)))
        timeout2 = _http_timeout()
        t1 = time.monotonic()
        body2, exc2 = _post_once(payload, timeout2)
        if exc2 is None:
            _record_phase(method, "post-retry", time.monotonic() - t1, timeout2,
                          True, _budget_left())
            return body2
        _record_phase(method, "post-retry", time.monotonic() - t1, timeout2,
                      False, _budget_left(), type(exc2).__name__)
        exc = exc2

    _set_error(f"面板连接失败：{type(exc).__name__}")
    logger.warn(f"面板请求异常: {type(exc).__name__}")
    return None


def _put_part(part_url: str, chunk: bytes, timeout: float) -> requests.Response:
    """
    分片 PUT 到预签名地址；握手类错误自动降级 TLS1.2 重试一次。
    分片路径不带 Content-Type（否则 COS 403），只给 Content-Length。
    """
    default, tls12 = _put_sessions()
    headers = {"Content-Length": str(len(chunk)), "Content-Type": None}
    try:
        return default.put(part_url, data=chunk, headers=headers, timeout=timeout)
    except (ssl.SSLError, http.client.RemoteDisconnected,
            requests.ConnectionError) as exc:
        logger.warn(f"分片 PUT 握手失败，降级 TLS1.2 重试: {type(exc).__name__}")
        return tls12.put(part_url, data=chunk, headers=headers, timeout=timeout)


def _panel_result(method: str, args: dict) -> Optional[dict]:
    """调面板能力并取出 result；失败写 last_error 返回 None。"""
    body = _post({"method": method, "args": args})
    if body is None:
        return None
    if not body.get("ok"):
        reason = str(body.get("error") or "面板拒绝了素材上传")
        _set_error(reason)
        logger.warn(f"{method} 被拒: {reason}")
        return None
    return body.get("result") or {}


def _md5_hex(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


def _sha1_hex(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()


def _upload_direct(receiver: str, data: bytes, b64: bytes, file_type: int,
                   is_group: bool, file_name: str = "") -> Optional[str]:
    """小图直传：整包 base64 走 uploadMedia（报文格式勿再改）。"""
    if len(b64) > MAX_DIRECT:
        reason = f"上传内容体积超过直传上限（base64 后 {len(b64)} 字节）"
        _set_error(reason)
        logger.warn(reason)
        return None
    args = {
        "__target": "group" if is_group else "c2c",
        "__rest": [receiver],
        "fileType": file_type,
        "fileData": b64.decode(),
    }
    if file_name:
        args["fileName"] = file_name
    result = _panel_result("uploadMedia", args)
    if result is None:
        return None
    file_info = result.get("file_info")
    if not file_info:
        reason = "上传成功但结果里没有素材标识"
        _set_error(reason)
        logger.warn(f"{reason}: keys={list(result.keys())}")
        return None
    logger.debug(f"直传成功 file_info 长度={len(str(file_info))}")
    return file_info


def _put_one_part(scene: str, receiver: str, upload_id: str, part: dict,
                   chunk: bytes, retry_timeout: float, retry_delay: float) -> bool:
    """单片：PUT 到预签名地址 → uploadPartFinish 确认；带可重试错误码处理。"""
    idx = int(part.get("index", 0))
    presigned = str(part.get("presigned_url") or "")
    chunk_md5 = _md5_hex(chunk)
    # 重试总时长同时受服务端 retry_timeout 与命令预算约束
    deadline = time.monotonic() + min(retry_timeout, _budget_left())
    last_reason = "未知错误"

    while True:
        if _budget_left() <= 0:
            _set_error(f"分片 {idx} 上传中断：命令预算已耗尽")
            logger.warn("分片上传预算耗尽")
            return False
        try:
            put_t0 = time.monotonic()
            pr = _put_part(presigned, chunk, _http_timeout())
            _record_phase("uploadPartPut", f"part{idx}",
                          time.monotonic() - put_t0, _http_timeout(),
                          bool(pr.ok), _budget_left())
            if not pr.ok:
                last_reason = f"分片 {idx} PUT 失败 HTTP {pr.status_code}"
                logger.warn(last_reason)
            else:
                finish_args = {
                    "__target": scene,
                    "__rest": [receiver],
                    "uploadId": upload_id,
                    "partIndex": idx,
                    "blockSize": len(chunk),
                    "md5": chunk_md5,
                }
                body = _post({"method": "uploadPartFinish", "args": finish_args})
                if body is not None and body.get("ok"):
                    return True
                code = body.get("code") if body else None
                if code == CODE_QUOTA:
                    reason = "今天发送文件的容量用完了，稍后再试"
                    _set_error(reason)
                    logger.warn(reason)
                    return False
                last_reason = (str(body.get("error") or "分片确认被拒")
                               if body else "分片确认无响应")
                logger.warn(f"分片 {idx} 确认未受理: {last_reason}")
        except Exception as e:
            last_reason = f"分片 {idx} 网络错误: {type(e).__name__}: {str(e)[:80]}"
            logger.warn(last_reason)

        if time.monotonic() >= deadline:
            _set_error(f"分片 {idx} 上传失败: {last_reason}")
            return False
        # 退避时长同样不能突破预算
        sleep_s = min(retry_delay, max(0.0, deadline - time.monotonic()))
        if sleep_s > 0:
            time.sleep(sleep_s)


def _upload_sharded(receiver: str, data: bytes, file_type: int, is_group: bool,
                    file_name: str = "") -> Optional[str]:
    """大图分片：prepare → 逐片 PUT + finish → 合并拿 file_info。"""
    scene = "group" if is_group else "c2c"
    prep_args = {
        "__target": scene,
        "__rest": [receiver],
        "fileType": file_type,
        "fileSize": len(data),
        "fileName": file_name,
        "md5": _md5_hex(data),
        "sha1": _sha1_hex(data),
        "md5_10m": _md5_hex(data[:MD5_10M_SIZE]),
    }
    prep = _panel_result("uploadPrepare", prep_args)
    if prep is None:
        return None
    upload_id = prep.get("upload_id")
    parts = prep.get("parts") or []
    if not upload_id or not parts:
        reason = "分片准备未返回可用标识"
        _set_error(reason)
        logger.warn(f"{reason}: keys={list(prep.keys())}")
        return None

    conf = prep.get("upload_config") or {}
    retry_timeout = max(1.0, float(conf.get("retry_timeout") or 30))
    retry_delay = max(0.0, float(conf.get("retry_delay") or 1))

    # 按 index 排序后，区间偏移靠累加 block_size，不能拿 index 当下标
    parts_sorted = sorted(parts, key=lambda p: int(p.get("index", 0)))
    offsets: list[tuple[dict, int, int]] = []
    acc = 0
    for p in parts_sorted:
        size = int(p.get("block_size") or 0)
        start = acc
        end = start + size if size else len(data)
        offsets.append((p, start, end))
        acc += size

    for part, start, end in offsets:
        chunk = data[start:end]
        if not _put_one_part(scene, receiver, str(upload_id), part, chunk,
                             retry_timeout, retry_delay):
            return None

    merge_args = {
        "__target": scene,
        "__rest": [receiver],
        "fileType": file_type,
        "uploadId": str(upload_id),
        "fileName": file_name,
    }
    merge = _panel_result("uploadMedia", merge_args)
    if merge is None:
        return None
    file_info = merge.get("file_info")
    if not file_info:
        reason = "分片合并成功但结果里没有素材标识"
        _set_error(reason)
        logger.warn(f"{reason}: keys={list(merge.keys())}")
        return None
    logger.debug(f"分片上传成功 file_info 长度={len(str(file_info))}")
    return file_info


def _upload(receiver: str, data: bytes, file_type: int, is_group: bool,
            file_name: str = "") -> Optional[str]:
    """
    通用上传：返回 file_info；失败返回 None。
    file_type: 1=图片, 4=普通文件。
    自动选路：base64 后 ≤230KB 走直传，超过走分片。
    """
    b64 = base64.b64encode(data)
    if len(b64) <= DIRECT_B64_LIMIT:
        return _upload_direct(receiver, data, b64, file_type, is_group, file_name)
    return _upload_sharded(receiver, data, file_type, is_group, file_name)


def upload_image(receiver: str, png: bytes, is_group: bool) -> Optional[str]:
    """上传本地 PNG，返回 file_info；失败返回 None"""
    return _upload(receiver, png, file_type=1, is_group=is_group)


def _send(receiver: str, file_info: str, msg_type: int,
          text: str = "", is_group: bool = False) -> bool:
    """
    通用发送：msg_type 7=富媒体图片, 4=文件。
    成功清空上次失败原因；失败写 _last_error 并返回 False。
    """
    args: dict = {
        # 发送接口第一位置参数就是接收方 openid / group_openid
        "__target": receiver,
        "msgType": msg_type,
        # media 必须是对象，裸 file_info 字符串会被官方丢弃
        "media": {"file_info": file_info},
    }
    # msgType=7 富媒体图片：不带 content；文件消息有正文时才带上
    if msg_type != 7 and text:
        args["content"] = text
    method = "sendGroup" if is_group else "sendC2C"
    payload = {"method": method, "args": args}
    t0 = time.monotonic()
    data = _post(payload)
    if not data:
        _record_phase(method, "send", time.monotonic() - t0, _http_timeout(),
                      False, _budget_left(), "无响应")
        return False
    if not data.get("ok"):
        reason = str(data.get("error") or "面板拒绝了这次发送")
        _set_error(reason)
        logger.warn(f"发送被拒: {reason}")
        _record_phase(method, "send", time.monotonic() - t0, _http_timeout(),
                      False, _budget_left(), reason)
        return False
    result = data.get("result") or {}
    msg_id = str(result.get("id") or result.get("message_id") or "")
    global _last_msg_id
    _last_msg_id = msg_id
    _set_error("")
    _record_phase(method, "send", time.monotonic() - t0, _http_timeout(),
                  True, _budget_left(), msg_id)
    return True


def send_media(openid: str, target: str, png: bytes, name: str = "card.png",
               text: str = "", is_group: bool = False) -> bool:
    """
    上传并发送一条富媒体图片消息（图文同一条，避免超群聊被动回复额度）
    返回 True 表示面板已受理；False 表示上传或发送失败，调用方应降级纯文本。
    """
    receiver = target if is_group else openid
    t_up = time.monotonic()
    file_info = upload_image(receiver, png, is_group)
    ms_up = (time.monotonic() - t_up) * 1000
    if not file_info:
        return False
    route = "分片" if len(base64.b64encode(png)) > DIRECT_B64_LIMIT else "直传"
    t_sd = time.monotonic()
    ok = _send(receiver, file_info, msg_type=7, text=text, is_group=is_group)
    ms_sd = (time.monotonic() - t_sd) * 1000
    if ok:
        logger.info(f"图片已发送: receiver={receiver[:6]}*** png={len(png)}B "
                    f"route={route} 上传={ms_up:.0f}ms 发送={ms_sd:.0f}ms "
                    f"msg_id={last_msg_id() or '—'}")
    return ok


def send_file(openid: str, target: str, data: bytes, file_name: str,
              is_group: bool = False) -> bool:
    """
    上传并发送一个文件（msgType=4，用于 UIGF JSON 等导出）。
    失败返回 False，调用方降级落本地。
    """
    receiver = target if is_group else openid
    file_info = _upload(receiver, data, file_type=4, is_group=is_group,
                        file_name=file_name)
    if not file_info:
        return False
    ok = _send(receiver, file_info, msg_type=4, text=file_name,
               is_group=is_group)
    if ok:
        logger.info(f"文件已发送: {file_name} ({len(data)}B)")
    return ok
