"""
星铁深渊/挑战记录接口
- 忘却之庭·混沌回忆（mode="hall"，端点 /api/challenge）
- 虚构叙事（mode="story"，端点 /api/challenge_story）
- 末日幻影：端点 challenge_boss_raid 2026-11-13 实测 404，暂未接入

端点与参数依据：2026-11-13 真机只读探测 + 社区实现；
UIGF 文档该小节为空（标注未知），schedule_type 与玩法端点对应关系均未取得正向样本复核，
详见 core/api/config.py 顶部注释。
"""
from typing import Optional

from .client import MhyClient
from .config import (
    DEFAULT_REGION,
    URL_CHALLENGE,
    URL_CHALLENGE_STORY,
)

# 挑战模式 → 记录端点
_CHALLENGE_URLS = {
    "hall": URL_CHALLENGE,          # 忘却之庭·混沌回忆
    "story": URL_CHALLENGE_STORY,   # 虚构叙事
}

# 回合数缺省上限：社区玩法口径为 30 回合；未取得官方字段样本，
# 服务端未回 max_round 时按此兜底，待 v1 真机正向样本复核（0.4.1 §6.23）。
DEFAULT_MAX_ROUND = 30

# 队伍行标签：忘却之庭双层按上半/下半；虚构叙事按波次；其余兜底队 N
_HALL_TEAM_TAGS = ("上半", "下半")
_STORY_TEAM_TAGS = ("波次1", "波次2")

# 环境增益 / 难度条目可能出现的字段名（社区结构兼容；服务端不返回则不臆造）
_ENV_KEYS = ("environment", "buff", "affix", "wave_buff", "bonus", "enemy_buff")

# 角色 ID → 名称映射（星铁全角色，按 avatar_id）
# 来源：米游社官方资料，持续补充新角色
CHARACTER_NAMES: dict[int, str] = {
    # 毁灭
    1001: "开拓者·毁灭",
    1101: "杰帕德",
    1102: "阿兰",
    1103: "姬子",
    1104: "瓦尔特",
    1105: "布洛妮娅",
    1106: "克拉拉",
    1107: "桑博",
    1108: "希露瓦",
    1109: "娜塔莎",
    1110: "佩拉",
    1111: "三月七",
    1112: "丹恒",
    1113: "青雀",
    1114: "虎克",
    1115: "艾丝妲",
    1116: "盖格",
    1117: "卢卡",
    1118: "托帕",
    1119: "景元",
    1120: "罗刹",
    1121: "银狼",
    1122: "饮月",
    1123: "符玄",
    1124: "玲可",
    1125: "卡芙卡",
    1126: "刃",
    1127: "卢佩",
    1128: "米沙",
    1129: "霍尔多",
    1130: "镜流",
    1131: "素裳",
    1132: "彦卿",
    1133: "黑塔",
    1134: "杰帕德·跃迁",
    1135: "桂妮薇尔",
    1136: "菲比",
    1137: "赛飞儿",
    1138: "风堇",
    1139: "万敌",
    1140: "刹那",
    1141: "阿格莱雅",
    1142: "缇宝",
    1143: "遐蝶",
    1144: "那刻夏",
    1145: "白厄",
    1146: "托普拉",
    1147: "赛飞儿",
    1148: "莫瑟",
    1149: "海瑟音",
    # 巡猎
    1201: "希儿",
    1202: "卡芙卡",
    1203: "丹恒·饮月",
    1204: "镜流",
    1205: "托帕&账账",
    1206: "藿藿",
    1207: "黑塔",
    1208: "景元",
    1209: "刃",
    1210: "卡芙卡",
    1211: "黄泉",
    1212: "砂金",
    1213: "波提欧",
    1214: "真理医生",
    1215: "椒丘",
    1216: "飞霄",
    1217: "灵砂",
    1218: "翡翠",
    1219: "银枝",
    1220: "寒鸦",
    1221: "黑塔",
    1222: "青雀",
    1223: "停云",
    1224: "驭空",
    1225: "艾丝妲",
    1226: "娜塔莎",
    1227: "桑博",
    1228: "佩拉",
    1229: "希露瓦",
    1230: "虎克",
    1231: "卢卡",
    1232: "玲可",
    1233: "米沙",
    1234: "开拓者·巡猎",
    1235: "开拓",
    1236: "飞霄",
    1237: "乱破",
    1238: "貊泽",
    1239: "忘归人",
    1240: "灵砂",
    1241: "青雀",
    1242: "驭空",
    1243: "停云·伪",
    1244: "幻胧",
    1245: "风堇",
    1246: "无名人",
    # 存护 / 丰饶 / 同谐 / 智识 / 虚无
    1301: "三月七·存护",
    1302: "火主",
    1303: "杰帕德",
    1304: "罗刹",
    1305: "符玄",
    1306: "白露",
    1307: "藿藿",
    1308: "灵砂",
    1309: "加拉赫",
    1310: "阮·梅",
    1311: "布洛妮娅",
    1312: "停云",
    1313: "艾丝妲",
    1314: "同谐主",
    1315: "黑塔",
    1316: "姬子",
    1317: "瓦尔特",
    1318: "银狼",
    1319: "卡芙卡",
    1320: "卢卡",
    1321: "佩拉",
    1322: "桑博",
    1323: "希露瓦",
    1324: "开拓者·同谐",
    1325: "记忆主",
    1326: "迷思主",
    # 5 星同谐新角色
    1327: "知更鸟",
    1328: "觉金",
    1329: "遐蝶",
    1330: "刻律涅娅",
}


def char_name(avatar_id: int) -> str:
    """角色 ID 转名称，未知 ID 返回 角色{id}"""
    return CHARACTER_NAMES.get(int(avatar_id), f"角色{avatar_id}")


def get_challenge(
    client: MhyClient,
    uid: str,
    region: str = DEFAULT_REGION,
    schedule_type: int = 1,
    mode: str = "hall",
    need_detail: bool = True,
) -> dict:
    """
    获取深渊/挑战记录
    - mode="hall"：忘却之庭·混沌回忆；mode="story"：虚构叙事
    - schedule_type=1：当期；2：上期（社区惯例，语义未经官方文档验证）
    - need_detail=True 时加 version=2，返回详细出战角色
    """
    url = _CHALLENGE_URLS.get(mode, URL_CHALLENGE)
    params = {
        "role_id": uid,
        "server": region,
        "schedule_type": schedule_type,
    }
    if need_detail:
        params["version"] = 2
    return client.get(url, params=params)


def _ts_to_date(ts: Optional[int]) -> str:
    """Unix 时间戳转 MM-DD"""
    if not ts:
        return "?"
    import datetime
    try:
        dt = datetime.datetime.fromtimestamp(int(ts))
        return dt.strftime("%m-%d")
    except (ValueError, OSError):
        return "?"


def _format_rooms(rooms: list[dict]) -> str:
    """格式化一队出战角色"""
    names = []
    for room in rooms or []:
        if not isinstance(room, dict):
            continue
        avatar = room.get("avatar") or room
        aid = avatar.get("avatar_id") or avatar.get("id") or 0
        lv = avatar.get("level", 0)
        names.append(f"{char_name(aid)} Lv{lv}")
    return "、".join(names) if names else "—"


def _mission_env(mission: dict) -> str:
    """
    提取关卡环境增益 / 难度条目（若服务端返回）。
    兼容 dict {name/affix_name} 与字符串两种形态；字段全部缺失返回空串，不臆造。
    """
    for key in _ENV_KEYS:
        val = mission.get(key)
        if isinstance(val, dict):
            name = val.get("name") or val.get("affix_name") or val.get("text")
            if name:
                return str(name)
        elif isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_teams(mission: dict) -> list[list[dict]]:
    """
    从一个关卡节点里抽出出战队伍列表。
    兼容三种社区结构：
    - 忘却之庭双层：game_rooms[i].game_rooms[j] 是一队
    - 单层波次：game_rooms / rooms / teams 直接是队
    - 虚构叙事 levels/nodes：每个 level 里再带 teams/rooms
    - 末日幻影 boss_raid：条目内 boss/raid/avatar 单角色
    """
    if not isinstance(mission, dict):
        return []

    # 单角色条目（boss_raid）
    for key in ("boss", "raid", "avatar", "avatar_info"):
        av = mission.get(key)
        if isinstance(av, dict):
            return [[av]]

    rooms = mission.get("game_rooms") or mission.get("rooms") or mission.get("teams") or []
    if rooms and isinstance(rooms[0], dict) and "game_rooms" in rooms[0]:
        # 双层嵌套（忘却之庭）：rooms[i].game_rooms 是一队
        return [r.get("game_rooms") or [] for r in rooms if isinstance(r, dict)]

    if rooms:
        return [rooms]

    # 虚构叙事：levels / nodes 数组，每个 level 一队
    levels = mission.get("levels") or mission.get("nodes") or []
    teams = []
    for lv in levels:
        if isinstance(lv, dict):
            teams.append(lv.get("teams") or lv.get("game_rooms") or lv.get("rooms") or [])
        else:
            teams.append([])
    return teams


def format_challenge(raw: dict, nickname: str = "", schedule_type: int = 1,
                    mode: str = "hall") -> str:
    """
    把 challenge 原始返回转成 QQ 可读文本
    兼容多种字段命名（社区不同版本）；mode="story" 按虚构叙事口径渲染
    """
    raw = raw or {}
    lines = []
    if nickname:
        lines.append(f"开拓者：{nickname}")

    # 挑战名称（忘却之庭 / 虚构叙事 / 末日幻影）
    default_name = "虚构叙事" if mode == "story" else "忘却之庭"
    challenge_name = (
        raw.get("challenge_type")
        or raw.get("name")
        or raw.get("schedule_name")
        or default_name
    )
    # 兼容 data 嵌套
    if not challenge_name and isinstance(raw.get("data"), dict):
        challenge_name = raw["data"].get("challenge_type", default_name)

    period_label = "当期" if schedule_type == 1 else "上期"
    lines.append(f"{challenge_name} · {period_label}")

    # 周期时间
    begin = raw.get("begin_time") or raw.get("begin_time_str", "")
    end = raw.get("end_time") or raw.get("end_time_str", "")
    if begin and end:
        if isinstance(begin, int):
            begin = _ts_to_date(begin)
        if isinstance(end, int):
            end = _ts_to_date(end)
        lines.append(f"周期：{begin} 至 {end}")

    # 星数（忘却之庭）
    total_stars = raw.get("total_stars") or raw.get("star", 0)
    max_stars = raw.get("max_stars") or raw.get("max_total_stars", 0)
    if max_stars:
        star_icon = " ✅" if total_stars >= max_stars else ""
        lines.append(f"星数：{total_stars}/{max_stars}{star_icon}")
    elif total_stars:
        lines.append(f"星数：{total_stars}")

    # 回合数（仅忘却之庭有）；max_round 缺省走社区口径 DEFAULT_MAX_ROUND，待真机复核
    total_round = raw.get("total_round") or raw.get("round_num")
    if total_round:
        max_round = raw.get("max_round") or DEFAULT_MAX_ROUND
        lines.append(f"回合：{total_round}/{max_round}")

    # 积分（虚构叙事 / 末日幻影）：score / total_score
    score = raw.get("score")
    if score is None:
        score = raw.get("total_score")
    if score is not None and not total_round:
        lines.append(f"积分：{score}")

    # 关卡列表：mission_list / boss_raid / levels / groups / nodes
    missions = (
        raw.get("mission_list")
        or raw.get("boss_raid")
        or raw.get("levels")
        or raw.get("groups")
        or raw.get("nodes")
        or []
    )

    # 服务端显式标注无数据，或连周期都没有：当期未开放 / 未挑战
    has_period = bool(begin or end)
    if raw.get("has_data") is False:
        missions = []
    if not missions:
        if not has_period:
            lines.append("本期尚未开放该挑战，或暂无挑战记录")
        else:
            lines.append("（暂无挑战记录）")
        return "\n".join(lines)

    lines.append("—— 出战队伍 ——")
    # 忘却之庭双层按上半/下半；虚构叙事逐波次；末日幻影按 boss 条目
    tags = _STORY_TEAM_TAGS if mode == "story" else _HALL_TEAM_TAGS
    for idx, mission in enumerate(missions[:15], 1):
        mission_dict = mission if isinstance(mission, dict) else {}
        star = mission_dict.get("star_num") or mission_dict.get("stars", 0)
        teams = _extract_teams(mission_dict)

        star_text = f"{'★' * star}{'☆' * (3 - star) if star < 3 else ''}"
        lines.append(f"第{idx}间 {star_text}")
        env_text = _mission_env(mission_dict)
        if env_text:
            lines.append(f"  环境：{env_text}")
        for team_i, team in enumerate(teams):
            line = _format_rooms(team)
            if not line:
                continue
            # 双队节点才套上半/下半（波次）标签；单队节点用中性 队N
            if len(teams) >= 2 and team_i < len(tags):
                tag = tags[team_i]
            else:
                tag = f"队{team_i + 1}"
            lines.append(f"  [{tag}] {line}")

    return "\n".join(lines)
