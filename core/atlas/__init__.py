"""图鉴模块：角色 / 光锥 / 遗器（套装 + 单件）资料查询。

边界（0.4.1 开发契约 §二）：
- 只读本包：本地 StarRailRes 索引（asset_store 两源降级）+ 米游社 wiki 文本兜底；
- 素材复用 core.render.assets 既有通道，缺失返回 None 画占位，不破图、不抛异常；
- 出图走 core.render.cards.dispatch（HTML → Pillow 兜底），命令层再做纯文本降级；
- 社区口径数据必须标注来源与更新时间，不冒充官方。
"""
