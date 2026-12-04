"""
星穹铁道接口配置
数据来源规范：UIGF-org mihoyo-api-collection
"""
# 崩坏：星穹铁道 国服标识
GAME_BIZ = "hkrpg_cn"
# 国服常用区服标识
DEFAULT_REGION = "prod_gf_cn"

# 账号类接口（api-takumi.mihoyo.com）
BINDING_API = "https://api-takumi.mihoyo.com"
# 游戏记录类接口（api-takumi-record.mihoyo.com）
RECORD_API = "https://api-takumi-record.mihoyo.com"

# 通过 LToken 获取绑定的游戏账号
URL_GET_ROLES_BY_COOKIE = f"{BINDING_API}/binding/api/getUserGameRolesByCookie"

# 星铁首页（玩家基础信息 + 角色列表）
URL_INDEX = f"{RECORD_API}/game_record/app/hkrpg/api/index"

# 星铁实时便笺（开拓力、派遣、每日实训）
# 注：UIGF 文档未收录该接口，但为社区广泛使用的稳定端点
URL_NOTE = f"{RECORD_API}/game_record/app/hkrpg/api/note"

# ---- T7 体力与月历（本模块独占区块）----
# widget 便笺端点：社区 nonebot-plugin-mystool 在用，对 cookie_token 敏感
URL_NOTE_WIDGET = f"{RECORD_API}/game_record/app/hkrpg/aapi/widget"

# 开拓月历（星琼收入/支出）：需要 cookie_token，v2 凭证不够
# host 在 api-takumi.mihoyo.com，参数 region/uid/month=YYYYMM
TAKUMI_API = "https://api-takumi.mihoyo.com"
URL_MONTH_INFO = f"{TAKUMI_API}/event/srledger/month_info"

# 深渊/挑战记录（忘却之庭·混沌回忆 / 虚构叙事 / 末日幻影）
#
# 2026-11-13 真机实测（同一 v2-only Cookie、同一 device_id，只读各打一次）：
#   /game_record/app/hkrpg/api/challenge_index  -> HTTP 404「404 page not found」
#   /game_record/app/hkrpg/api/challenge        -> HTTP 200 retcode=10041（端点存在，凭证权限不足）
#   /game_record/app/hkrpg/api/challenge_story  -> HTTP 200 retcode=10041（端点存在，疑似虚构叙事）
#   /game_record/app/hkrpg/api/challenge_boss_raid -> HTTP 404（端点已改名或下线，暂不接）
# 因此主端点由 challenge_index 改为 challenge。
#
# schedule_type 语义说明（未验证）：UIGF 文档「获取忘却之庭信息」小节为空（标注未知），
# 官方未收录该参数的取值定义；社区惯例按「1=当期、2=上期」周期选择，本项目沿用。
# 「1=忘却/2=虚构」这类按玩法类型区分的说法，在官方文档与现有样本中均未证实，不采用。
# 端点与玩法的对应关系同样待拿到正向 JSON 样本后复核。
# 参数：role_id / server / schedule_type / version=2
URL_CHALLENGE = f"{RECORD_API}/game_record/app/hkrpg/api/challenge"
# 虚构叙事（社区实现中的 story 端点；2026-11-13 实测可达，10041 为凭证权限问题）
URL_CHALLENGE_STORY = f"{RECORD_API}/game_record/app/hkrpg/api/challenge_story"
# 旧导出名保留，避免其它模块 import 断裂；与 URL_CHALLENGE 指向同一端点
URL_CHALLENGE_INDEX = URL_CHALLENGE

# ---- 扫码登录（passport-api.miyoushe.com）----
# 规范：https://uigf.org/zh/mihoyo-api-collection/hoyolab/login/qrcode_hoyolab.html
# 这两个接口不需要 Cookie，也不需要 DS 签名，只要 x-rpc-app_id + x-rpc-device_id
PASSPORT_API = "https://passport-api.miyoushe.com"
URL_QR_CREATE = f"{PASSPORT_API}/account/ma-cn-passport/web/createQRLogin"
URL_QR_QUERY = f"{PASSPORT_API}/account/ma-cn-passport/web/queryQRLoginStatus"
QR_APP_ID = "bll8iq97cem8"
QR_REFERER = "https://user.mihoyo.com/"

# 扫码状态
QR_STATUS_CREATED = "Created"
QR_STATUS_SCANNED = "Scanned"
QR_STATUS_CONFIRMED = "Confirmed"
QR_RETCODE_EXPIRED = -3501
QR_RETCODE_CANCELLED = -3505

# 二维码有效期（秒）
# 2026-11-16 实测：游戏码（hkrpg_cn + app_id=8）fetch 后 120 秒 query 即返回 -106，
# 而二维码链接里的 expire 参数是「登录链接」的有效期（约 5 天），不能当 ticket TTL 用。
QR_TTL_GAME = 120
# 网页扫码（passport login-platform）尚未实测到真实失效点，保守按 5 分钟
QR_TTL_WEB = 300
QR_TTL = QR_TTL_GAME  # 兼容旧引用（会话兜底 TTL）
# 轮询间隔（秒），太密集会被风控
QR_POLL_INTERVAL = 3

# ---- 游戏登录二维码（combo/panda）----
# 扫的是「登录游戏」的码，换到的是 stoken / ltoken(v1) / cookie_token，
# 战绩类接口（note、index、角色练度）只认这套凭证
GAME_QR_APP_ID = 8  # 崩坏：星穹铁道（唯一能稳定扫码确认的码；代价是服务端下发 v2 token）
# 实测结论（2026-11-16，逐个 fetch 对 url 的 app_name/bbs/biz_key 核实，勿凭注释）：
#   1  崩坏3      bbs=true   bh3_cn
#   2  未定事件簿   bbs=false  nxx_cn   ← 只有 bbs=false 才可能给 v1，但要求账号有未定角色
#   4  原神       bbs=true   hk4e_cn
#   7  崩坏学园2    bbs=false  bh2_cn   ← 同上，要求账号有崩学2角色
#   8  星铁       bbs=true   hkrpg_cn
#   12 绝区零      bbs=true   nap_cn
#   13 星布谷地    bbs=true   hyg_cn
#   app_id=5「平台应用」-> bbs=false，但扫一扫不解析非游戏码，手机端直接报断网。
# bbs=true 的码一律下发 is_v2_token=true，旧换票端点固定 -5300（星铁/原神/崩3/绝区零都一样）。
# 另：host 与 app_id 必须成对——hk4e_cn 源配 app_id=8 会持续 -3503（设备/网络风险），
# 同设备换成 hkrpg_cn 源立即恢复 Init。所以「把二维码源换成 hk4e_cn」并不能救星铁账号。
URL_GAME_QR_FETCH = "https://api-sdk.mihoyo.com/hkrpg_cn/combo/panda/qrcode/fetch"
URL_GAME_QR_QUERY = "https://api-sdk.mihoyo.com/hkrpg_cn/combo/panda/qrcode/query"
URL_S_TOKEN_BY_GAME_TOKEN = "https://passport-api.mihoyo.com/account/ma-cn-session/app/getTokenByGameToken"
# 旧端点：v1 game_token 仍可用；v2 token 优先走上面的 passport-api
URL_S_TOKEN_BY_GAME_TOKEN_V1 = "https://api-takumi.mihoyo.com/account/ma-cn-session/app/getTokenByGameToken"
# game_token -> cookie_token（GET，不需要 stoken；v2 游戏码换取 SToken 被 -5300 拒绝时的兜底）
URL_COOKIE_BY_GAME_TOKEN = "https://api-takumi.mihoyo.com/auth/api/getCookieAccountInfoByGameToken"
URL_LTOKEN_BY_STOKEN = "https://passport-api.miyoushe.com/account/auth/api/getLTokenBySToken"
URL_COOKIE_BY_STOKEN = "https://passport-api.miyoushe.com/account/auth/api/getCookieAccountInfoBySToken"
URL_STOKEN_V2_BY_V1 = "https://passport-api.miyoushe.com/account/ma-cn-session/app/getTokenBySToken"

# 把登录链接渲染成二维码图片的公网服务（roost 只能发远程图片 URL，本地文件发不出去）
# {data} 会被替换成 urlencode 后的登录链接
QR_IMAGE_API = "https://api.pwmqr.com/qrcode/create/?url={data}"

# 请求间隔下限（秒），避免触发风控
REQUEST_INTERVAL = 1.5

# 查询结果本地缓存时长（秒）
CACHE_TTL = 15 * 60

# 首次请求超时（秒）
# F0-1：单请求 ≤8s，给渲染/上传留余量（roost 15s 释放 pending）
REQUEST_TIMEOUT = 8

# ---- 频率限制（每分钟次数，0 表示该维度不限流）----
RATE_LIMIT_USER_PER_MIN = 60
RATE_LIMIT_GROUP_PER_MIN = 10

# ---- 短信验证登录（passport.mihoyo.com，R1-0）----
# 与扫码并列的第三种绑定方式：手机号 + 短信验证码
# sendSmsCode 与 loginBySms 必须用同一个 deviceId
#
# 坑#19（2026-11-07 实测）：
#   旧版 host passport.mihoyo.com 是 NXDOMAIN，路径全 404。
#   正确 host 是 webapi.account.mihoyo.com，流程是三步：
#     1. GET  /Api/create_mmt          拿 mmt_key（mmt_type=1 时要过极验滑块）
#     2. POST /Api/create_mobile_captcha 发码（带 geetest_v4_data）
#     3. POST /Api/login_by_mobilecaptcha 换 weblogin_token
#   极验滑块是硬门槛，机器人过不了，需要打码平台或人工介入。
#   当前 sms_login.py 走降级 stub，命令提示用户改用扫码/Cookie；
#   未来接极验时再启这些常量。
PASSPORT_MIYOYO = "https://webapi.account.mihoyo.com"
URL_SMS_CREATE_MMT = f"{PASSPORT_MIYOYO}/Api/create_mmt"
URL_SMS_SEND = f"{PASSPORT_MIYOYO}/Api/create_mobile_captcha"
URL_SMS_LOGIN = f"{PASSPORT_MIYOYO}/Api/login_by_mobilecaptcha"
# 会话 TTL（秒）：5 分钟内必须完成验证码输入
SMS_SESSION_TTL = 300
# 每 QQ 每天最多发短信次数（防刷）
SMS_DAILY_LIMIT = 3

# ---- 图片通道（T2）----
# roost 面板地址，本地插件通过它调 /api/qq/call 直传本地 PNG；
# 实际端口可能在 config/bot.json 里改过，main.py 会在 init 后调 set_panel_api() 覆盖
RENDER_PANEL_API = "http://127.0.0.1:8080"
