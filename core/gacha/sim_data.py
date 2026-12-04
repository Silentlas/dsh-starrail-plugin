"""
模拟抽卡名单与卡池配置（0.4.1 模拟跃迁功能）。

口径（官方公示，A/B 级依据见审查表）：
  - 角色活动池：五星基础 0.600%（含保底综合 1.600%），小保底 50% UP / 50% 歪常驻，90 抽硬保底；
  - 光锥活动池：五星基础 0.800%（含保底综合 1.870%），四星基础 6.600%，75% UP，80 抽硬保底；
  - 常驻池：五星 0.600%（角色 / 光锥各 0.300%），四星 5.100%，无 UP，90 抽硬保底；
  - 十连保底至少 1 个四星及以上。

说明：
  - 模拟池 UP 名单为示例样本，不对应任何当期真实 UP 角色/光锥；结果仅供娱乐，不构成真实概率承诺。
  - 本模拟引擎采用基础概率平直至硬保底，未建模软保底递增曲线（官方公示未公开递增细则；
    社区实测口径：角色/常驻池约第 74 抽起递增、光锥池约第 66 抽起递增，属 B 级社区推断，仅供参考）。
  - 上面标注的「含保底综合概率」为官方公示值，不是本模拟引擎的实测产出。
"""

from . import config as gconfig

# ---- 示例 UP 名单（模拟用，随版本漂移不影响真实记录分析）----
SAMPLE_R5_UP_ROLES = ["黄泉", "砂金"]
SAMPLE_R5_UP_LIGHTCONES = ["雨一直下", "梦应归于何处"]

# 四星角色（常驻/活动共用名单，取常见四星）
R4_ROLES = [
    "停云", "佩拉", "娜塔莎", "桑博", "虎克", "艾丝妲", "阿兰", "青雀",
    "素裳", "玲可", "驭空", "卢卡", "桂乃芬", "雪衣", "寒鸦",
]

# 四星光锥（示例样本；名称取自官方跃迁公示的 4★ 光锥名单，A 级依据）
R4_LIGHTCONES = [
    "猎物的视线", "晚安与睡颜", "一场术后对话", "余生的第一天", "唯有沉默",
    "鼹鼠党欢迎你", "「我」的诞生", "朗道的选择", "论剑", "与行星相会",
]

# ---- 卡池元数据 ----
# key 为命令参数规范名；alias 是可识别的口语别名
POOL_META = {
    "角色": {
        "alias": ("角色", "角色池", "活动角色", "up角色"),
        "gacha_type": "11",
        "pool_name": "角色活动跃迁",
        "item_type": "角色",
        "p5": 0.006,          # 五星基础概率 0.600%（官方公示含保底综合 1.600%）
        "p4": 0.051,          # 四星基础概率 5.100%（官方公示）
        "hard_pity": 90,
        "up_rate": 0.50,      # 小保底 UP 概率 50%
        "has_up": True,
        "r5_up": SAMPLE_R5_UP_ROLES,
        "r5_standard": sorted(gconfig.STANDARD_R5_ROLES),
        "r4": R4_ROLES,
    },
    "光锥": {
        "alias": ("光锥", "光锥池", "活动光锥", "up光锥"),
        "gacha_type": "12",
        "pool_name": "光锥活动跃迁",
        "item_type": "光锥",
        "p5": 0.008,          # 五星基础概率 0.800%（官方公示含保底综合 1.870%）
        "p4": 0.066,          # 四星基础概率 6.600%（官方公示，综合 14.800%）
        "hard_pity": 80,
        "up_rate": 0.75,      # 75% UP
        "has_up": True,
        "r5_up": SAMPLE_R5_UP_LIGHTCONES,
        "r5_standard": sorted(gconfig.STANDARD_R5_LIGHTCONES),
        "r4": R4_LIGHTCONES,
    },
    "常驻": {
        "alias": ("常驻", "常驻池", "常驻跃迁"),
        "gacha_type": "1",
        "pool_name": "常驻跃迁",
        "item_type": "混合",
        "p5": 0.006,
        "p4": 0.051,
        "hard_pity": 90,
        "up_rate": 0.0,       # 常驻池无 UP 判定
        "has_up": False,
        "r5_up": [],
        "r5_standard": sorted(gconfig.STANDARD_R5_ROLES)
        + sorted(gconfig.STANDARD_R5_LIGHTCONES),
        "r4": R4_ROLES + R4_LIGHTCONES,
    },
}

# 抽数规格：命令参数名 -> 抽数
AMOUNT_META = {
    "十连": 10,
    "单抽": 1,
}

# 自定义抽数上限（不超过角色池硬保底 90，避免一次性拉太长的模拟）
MAX_CUSTOM_AMOUNT = 90

# 别名归一：小写匹配（宿主会 toLowerCase）
_POOL_ALIAS: dict[str, str] = {}
for _key, _meta in POOL_META.items():
    for _a in _meta["alias"]:
        _POOL_ALIAS[_a.lower()] = _key

_AMOUNT_ALIAS: dict[str, int] = {
    "十连": 10, "单抽": 1,
    "10连": 10, "一抽": 1, "1抽": 1,
}


def resolve_pool(token: str) -> str | None:
    """把参数别名归一到卡池规范 key；识别不了返回 None。"""
    if not token:
        return None
    t = token.strip().lower()
    return _POOL_ALIAS.get(t)


def resolve_amount(token: str) -> int | None:
    """把参数别名归一到抽数；识别不了返回 None。

    支持别名（十连/单抽/10连/一抽/1抽）与自定义 ``N抽`` / ``N连`` / 纯数字，
    自定义抽数上限 :data:`MAX_CUSTOM_AMOUNT`。
    """
    if not token:
        return None
    t = token.strip().lower()
    if t in _AMOUNT_ALIAS:
        return _AMOUNT_ALIAS[t]
    # 去掉「抽 / 连 / 次」后缀后按纯数字解析
    digits = t.rstrip("抽连次")
    if digits.isdigit():
        n = int(digits)
        if 1 <= n <= MAX_CUSTOM_AMOUNT:
            return n
    return None


def resolve_pity(token: str) -> int | None:
    """识别「垫抽 N」「垫 N」「垫抽N」参数；返回垫抽数，识别不了返回 None。"""
    if not token:
        return None
    t = token.strip().lower()
    prefixes = ("垫抽", "垫", "垫次数")
    for pref in prefixes:
        if t.startswith(pref):
            digits = t[len(pref):].strip().rstrip("抽次")
            if digits.isdigit():
                n = int(digits)
                if 0 <= n <= 89:
                    return n
            return None
    return None
