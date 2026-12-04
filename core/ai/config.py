"""
DeepSeek 接入配置
密钥来源优先级：roost 下发 config（deepseekApiKey）→ 环境变量 DEEPSEEK_API_KEY
不要把密钥写进代码或提交到仓库
"""

AI_BASE = "https://api.deepseek.com"
AI_MODEL = "deepseek-chat"
# 总预算压到 10s：roost 约 15s 释放 pending，超时回复迟到会被静默丢弃
AI_TIMEOUT = 10
# 点评/诊断短文，400~500 token 足够，避免长回复拖慢首字节
AI_MAX_TOKENS = 450
AI_TEMPERATURE = 0.6

# 额度（超出后提示"今日额度已用完"）
QUOTA_USER_PER_DAY = 5
QUOTA_GLOBAL_PER_DAY = 300

# 点评结果缓存（同一 UID + 同一数据指纹，避免重复花钱）
COMMENT_TTL = 24 * 3600

# 免责声明，结尾必须带
DISCLAIMER = "（数据来自公开展示面板，仅供方向参考）"
