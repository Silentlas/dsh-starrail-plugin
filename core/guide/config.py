"""
攻略卡数据源配置（本地配置，不在业务代码里硬编码 URL）。

数据源：米游社「开拓者笔记」WIKI 公开词条页（玩家共同维护），只读、无需凭证。
页面为 HTML，本模块只抽取文本整理成攻略卡；抓取失败 / 内容缺失时明确兜底，
不编造攻略条目。
"""

# 浏览器 UA（避免被站点默认拦截）
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# WIKI 站点根地址
WIKI_BASE = "https://www.miyoushe.com"

# 角色一览词条：页面内包含全部角色名 → 词条 ID 的锚点表，用于按名字解析词条
WIKI_LISTING_PATH = "/sr/wiki/content/814/detail"

# 角色详情词条页路径模板（{cid} 为词条 ID）
WIKI_DETAIL_PATH = "/sr/wiki/content/{cid}/detail"

# 单请求超时（秒）；攻略命令要给渲染留余量，不做重试风暴
REQUEST_TIMEOUT = 6.0

# 命令预算内预留给渲染 / 上传 / 发送的余量（秒）；
# 冷路径两次 GET（索引页 + 详情页）都按 budget.remaining() 收窄超时，
# 保证最坏耗时不顶满命令预算、迟到 reply 不被静默丢弃。
BUDGET_RESERVE = 1.0

# 角色名索引内存缓存时长（秒）：一览页变动不频繁，避免每条命令重复拉全量表
INDEX_CACHE_TTL = 30 * 60

# 卡片各分区最多展示条数，防止长文本撑爆版面
MAX_LINES = 6

# ---- SPA 降级链（P0-3）----
# 一览页已改为客户端渲染：静态 HTML 只返回空壳、0 锚点。
# 代码保留「HTML 锚点表 → wiki 接口」两级降级；接口契约（路径前缀 / 签名参数）
# 本轮未在离线环境取证成功，直连探测返回未找到，故接口解析为空时按解析失败降级，
# 不把空壳误报成「连不上」。
WIKI_API_BASE = "https://act-api-takumi.mihoyo.com/hoyowiki"
WIKI_API_LIST_PATH = "/v1/home/content/list"
WIKI_API_SEARCH_PATH = "/v1/search/content"

# ---- 离线兜底（P0-3）----
# 成功解析的攻略正文落本地快照；网络 / 解析故障时，本地快照在该 TTL 内直接返回，
# 标注「离线缓存」，不补写编造条目。快照随 dataDir 隔离，不进仓库。
OFFLINE_CACHE_TTL = 24 * 3600
OFFLINE_CACHE_DIR = "cache/guide"

# 快照目录隔离钩子：显式指定时优先采用；未指定则按运行态 / 回退态自动判定。
GUIDE_CACHE_DIR_ENV = "STARRAIL_GUIDE_CACHE_DIR"
