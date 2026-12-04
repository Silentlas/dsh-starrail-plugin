"""练度模块共享异常（避免 mihomo / enka 适配器循环导入）。"""


class MihomoError(Exception):
    """练度数据源异常，message 已经是给用户看的人话"""

    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.message = message
        self.code = code
