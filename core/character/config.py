"""
练度数据源配置
数据源：mihomo.me 的公开解析接口（第三方服务，只读、无凭证）
预留 avocado.wiki / enka.network 作为 fallback，待接入
"""

# 浏览器 UA（避免第三方把默认 Python UA 当爬虫风控）
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

MIHOMO_BASE = "https://api.mihomo.me"
URL_SR_INFO_PARSED = f"{MIHOMO_BASE}/sr_info_parsed/{{uid}}?lang=chs"
URL_SR_INFO_RAW = f"{MIHOMO_BASE}/sr_info/{{uid}}?lang=chs"  # 兜底：原始结构

# F0-1：单请求 ≤8s，角色列表命令最坏耗时给渲染/上传留 ≥3s 余量
REQUEST_TIMEOUT = 8

# 缓存时长：面板数据变动不频繁，30 分钟足够，也避免打爆第三方
CACHE_TTL = 30 * 60

# UID 格式：星铁国服 UID 通常 9~10 位数字
UID_MIN_LEN = 9
UID_MAX_LEN = 10

# ---- 多数据源 fallback（R2-8 / P1-7）----
# 按顺序尝试；第一个成功即返回。每个源是 dict：
#   {name, label, url_template, enabled, adapter, ready, note}
#
# 2026-11-07 实测勘误（任务书 R2-8 原假设不成立）：
#   - avocado.wiki / api.avocado.wiki:443 连接被拒（域名已死），不可用，勿再启用
#   - enka.network 存活（2026-11-30 本机复测 HTTP 200），但返回的是
#     「未解析原始 ID」（detailInfo/avatarDetailList），角色/光锥/遗器全是数字 ID，
#     需要整套游戏数据表才能转成名字，不是任务书说的「格式类似」。
# P1-7 落地口径：enka 适配器代码路径已就位（结构校验 + 玩家层元信息提取 +
# 空态降级），但角色明细缺少数据表转译，故 enabled=False、ready=False；
# 将来补齐 gamedata 转译表后，把 enabled 置 True 即可进入 fallback 顺序。
# 当前可用冗余：主源失败时回退「过期缓存兜底」（见 mihomo.get_profile）。
DATA_SOURCES = [
    {
        "name": "mihomo",
        "label": "公开面板源",
        "url_template": URL_SR_INFO_PARSED,
        "enabled": True,
        "adapter": "mihomo",
        "ready": True,
    },
    {
        "name": "enka",
        "label": "Enka 公开源",
        "url_template": "https://enka.network/api/hsr/uid/{uid}/",
        "enabled": False,
        "adapter": "enka",
        "ready": False,
        "note": "原始数字 ID 待数据表转译，明细暂不可用",
    },
]

# 过期缓存兜底：主源全部不可用时，超过 TTL 的旧缓存仍可作为降级数据返回，
# 并在 Profile 上标记 stale；无缓存或缓存解析失败才按失败处理。
STALE_CACHE_ALLOW_FALLBACK = True

# 用户手动指定的首选源落 app_setting 表的 key（R2-8 验收#3：重启仍生效）
SOURCE_PRIORITY_KEY = "panel_source_priority"
