"""
UIGF v4 导出（hkrpg 段）。

规范：https://uigf.org/zh/standards/uigf.html
字段名按 v4 官方 schema（GAC-01 修正）：
  info.export_app / export_app_version / export_timestamp / export_time / version
  list[].gacha_id / gacha_type / item_id / count / time / name / item_type / rank_type
"""
import json
import time
from pathlib import Path

# UIGF 版本（hkrpg 段）
UIGF_VERSION = "v4.0"

_PLUGIN_PATH = Path(__file__).resolve().parent.parent.parent / "plugin.json"


def _plugin_version() -> str:
    """export_app_version 随 plugin.json 动态注入（GC-14）；读取失败兜底 0.1.0。"""
    try:
        meta = json.loads(_PLUGIN_PATH.read_text(encoding="utf-8"))
        return str(meta.get("version", "0.1.0"))
    except Exception:
        return "0.1.0"


def export_uigf(uid: str, records: list[dict], lang: str = "zh-cn") -> str:
    """
    生成 UIGF v4 JSON 字符串。
    records 字段：gacha_type / item_id / gacha_time / item_name / item_type / rank_type / id
    （缺 item_id 时用空串兜底，UIGF 允许）
    """
    ts = int(time.time())
    out_list: list[dict] = []
    for r in records:
        out_list.append({
            # UIGF v4 hkrpg list 必填：gacha_type / gacha_id / time / item_id / id（A 级 schema）
            "id": str(r.get("id", "")),
            "gacha_id": str(r.get("gacha_id") or r.get("id", "")),
            "gacha_type": str(r.get("gacha_type", "")),
            "item_id": str(r.get("item_id", "") or ""),
            "count": str(r.get("count", 1)),
            "time": r.get("gacha_time") or r.get("time", ""),
            "name": r.get("item_name") or r.get("name", ""),
            "item_type": r.get("item_type", ""),
            "rank_type": str(r.get("rank_type", "")),
        })

    payload = {
        "info": {
            "export_app": "dsh-starrail-plugin",
            "export_app_version": _plugin_version(),
            "export_timestamp": ts,
            "export_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
            "version": UIGF_VERSION,
        },
        "hkrpg": [
            {
                "uid": uid,
                "lang": lang,
                "timezone": 8,
                "list": out_list,
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def save_uigf_file(uid: str, records: list[dict], out_dir: Path) -> Path:
    """把 UIGF JSON 写到 out_dir，返回文件路径"""
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"uigf_hkrpg_{uid}_{ts}.json"
    path.write_text(export_uigf(uid, records), encoding="utf-8")
    return path
