"""
日常模块配置：体力阈值提醒 + 米游社每日签到

安全口径（开发契约红线）：
- 阈值提醒默认关闭，必须由用户显式开启；
- 签到 / 体力只使用当前账号自己的登录态，不跨账号借用凭证；
- 不做后台高频轮询：提醒只在用户主动查询时顺带核对（拉取式，见 AGENTS.md 坑#8，
  handled 之后 reply 会被丢弃，插件无法事后主动推送）；
- 签到为单次手动触发，失败直接提示，不做自动连续重试。
"""

# ---- 体力阈值提醒（拉取式）----
# 阈值合法区间：开拓力上限 300（3.0 版本起官方调整，见 sr.mihoyo.com/news/127984），
# 下限留足日常余量
THRESHOLD_MIN = 30
THRESHOLD_MAX = 300
# app_setting 键前缀；实际落库键为 ``<前缀>:<qq_id>``，按用户隔离
THRESHOLD_KEY_PREFIX = "sr_stamina_reminder"

# ---- 米游社签到（bbs_sign_reward 家族）----
# 星穹铁道签到活动 act_id：2026-11-30 联网核对，出处为国服官方签到页
# act.mihoyo.com/bbs/event/signin/hkrpg/<act_id>.html（URL 明文，A 级）。
SIGN_ACT_ID = "e202304121516551"

# 端点：2026-11-30 公开探测 info/home 均返回未登录业务错误（-100，非 404），端点存活；
# bbs_sign_reward 家族另有 B 级开源项目文档（Snap.Hutao 系）佐证，/event/luna 家族同存存活。
# sign 正向返回结构、info 连续天数/今日奖励字段需完整体验凭证真机正向样本复核（待真机）。
SIGN_API = "https://api-takumi.mihoyo.com"
URL_SIGN_HOME = f"{SIGN_API}/event/bbs_sign_reward/home"
URL_SIGN_INFO = f"{SIGN_API}/event/bbs_sign_reward/info"
URL_SIGN_DO = f"{SIGN_API}/event/bbs_sign_reward/sign"
