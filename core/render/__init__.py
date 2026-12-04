"""
图片通道公共出口
其他模块只需要：
    from core.render.cards import account_card, character_card, stamina_card
    from core.render.uploader import send_media, set_panel_api, set_access_key
不要直接碰 canvas.palette/fonts 内部细节
"""
from .canvas import Card
from .cards import account_card, character_card, stamina_card
from .uploader import send_media, set_panel_api, set_access_key

__all__ = [
    "Card",
    "account_card",
    "character_card",
    "stamina_card",
    "send_media",
    "set_panel_api",
    "set_access_key",
]
