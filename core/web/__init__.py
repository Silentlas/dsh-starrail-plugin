"""本地只读管理面板（0.4.1）

轻量 HTTP 面板（标准库 http.server，无重依赖）：
- 默认只监听 127.0.0.1 回环地址，端口可配置；
- 只读展示：绑定账号（脱敏）、群/用户维度用量、素材缓存概况、版本与自检状态；
- 不写线上 starrail.db，不输出 Cookie / authkey / token 等凭证明文；
- 与 NDJSON 协议无关，独立线程运行；日志一律走 stderr，不往 stdout 打协议外内容。
"""
from . import config, snapshot, server  # noqa: F401

__all__ = ["config", "snapshot", "server"]
