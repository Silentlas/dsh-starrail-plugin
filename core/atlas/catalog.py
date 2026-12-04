"""图鉴目录层：本地索引解析、按名/ID 检索、模糊候选、卡片上下文构造。

索引来源：``asset_store.sync_index("cn")``（镜像 → 上游 index_new，带 6h TTL，
失败沿用旧缓存；全失败返回空 dict）。本层不发网络请求，只做本地解析与匹配。

匹配口径：
  1. ID 精确（索引 key 或 entry.id 与关键字完全相等）；
  2. 名称精确（归一化后相等）；
  3. 否则给模糊候选（名称前缀 / 包含 / ID 前缀 / 编辑距离兜底），
     最多 CANDIDATE_LIMIT 条，不出具体卡片。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from ..render import assets, asset_store
from ..utils.logger import Logger
from . import config

logger = Logger("Atlas.Catalog")

_NORMAL_RE = re.compile(r"[^\w一-龥-]", flags=re.U)

_EP_KEYS = (config.EP_CHARACTERS, config.EP_LIGHTCONES,
            config.EP_RELIC_SETS, config.EP_RELICS)


def _norm(value: object) -> str:
    """归一化匹配键：去空白与符号、转小写。"""
    return _NORMAL_RE.sub("", str(value or "")).lower()


def _levenshtein(a: str, b: str, cap: int) -> int:
    """最小编辑距离；超过 cap 提前返回 cap+1（只用于候选粗排，不追求精确）。"""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        row_min = cur[0]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
            row_min = min(row_min, cur[j])
        if row_min > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def _read_local_index(ep: str) -> dict:
    """读本地缓存索引文件（离线优先）；缺失 / 损坏返回空 dict，不抛。"""
    try:
        path = asset_store.cache_dir() / "index" / f"{ep}.json"
        if path.exists() and path.is_file() and path.stat().st_size > 0:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        logger.debug(f"本地索引读取失败: {ep}")
    return {}


@dataclass
class SearchHit:
    """一次检索的结果：entry 非空表示精确命中；candidates 为模糊候选。"""

    entry: Optional[dict] = None
    candidates: list[dict] = field(default_factory=list)


class AtlasCatalog:
    """四类索引的只读快照。"""

    def __init__(self, indexes: dict | None = None,
                 fetched_at: float | None = None) -> None:
        self._idx: dict[str, dict] = {}
        for ep in (config.EP_CHARACTERS, config.EP_LIGHTCONES,
                   config.EP_RELIC_SETS, config.EP_RELICS):
            raw = indexes.get(ep) if isinstance(indexes, dict) else None
            self._idx[ep] = raw if isinstance(raw, dict) else {}
        self.fetched_at = fetched_at or time.time()

    # ---------- 装载 ----------

    @classmethod
    def load(cls, indexes: dict | None = None) -> "AtlasCatalog":
        """从注入索引装载；未注入时本地缓存索引离线优先，在线索引补全缺口。

        本地 `index/<ep>.json` 先入目录，再用 ``asset_store.sync_index`` 拉到的
        在线 / 旧缓存条目按 key 补缺；任一来源失败都不炸图鉴，回落已有目录。
        """
        if indexes is not None:
            return cls(indexes)

        merged: dict[str, dict] = {ep: {} for ep in _EP_KEYS}
        for ep in _EP_KEYS:
            merged[ep].update(_read_local_index(ep))

        try:
            online = asset_store.sync_index("cn")
        except Exception as e:  # noqa: BLE001 - 索引失败图鉴不炸，回落本地目录
            logger.warn(f"图鉴索引在线装载失败，沿用本地目录: {type(e).__name__}")
            online = {}
        for ep, entries in online.items():
            if not isinstance(entries, dict):
                continue
            for key, value in entries.items():
                merged[ep].setdefault(key, value)
        return cls(merged)

    def ep(self, ep: str) -> dict:
        return self._idx.get(ep, {})

    def counts(self) -> dict[str, int]:
        return {
            ep: sum(1 for v in self._idx.get(ep, {}).values() if isinstance(v, dict))
            for ep in self._idx
        }

    def updated_label(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.fetched_at))

    def boundary_note(self) -> str:
        """版本边界标注：本地索引无版本字段，统一提示以游戏内为准。"""
        return config.BOUNDARY_NOTE

    def version_label(self) -> str:
        """索引版本口径；条目不带版本字段时返回未标注。"""
        return config.INDEX_VERSION_LABEL

    # ---------- 通用检索 ----------

    @staticmethod
    def _search(entries: dict, keyword: str) -> SearchHit:
        kw = _norm(keyword)
        if not kw:
            return SearchHit()

        # 1. ID 精确
        exact = entries.get(keyword.strip())
        if isinstance(exact, dict):
            return SearchHit(entry=exact)

        # 2. 名称精确 + 候选收集
        candidates: list[dict] = []
        exact_name: Optional[dict] = None
        tiers: list[tuple[int, str, dict]] = []
        for _id, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            n_name = _norm(name)
            if exact_name is None and n_name == kw:
                exact_name = entry
            if n_name.startswith(kw):
                tiers.append((0, name, entry))
            elif kw in n_name:
                tiers.append((1, name, entry))
            elif str(_id).startswith(kw):
                tiers.append((2, name, entry))
            elif (len(kw) >= 2 and _levenshtein(
                    n_name, kw, config.EDIT_DISTANCE_MAX)
                    <= config.EDIT_DISTANCE_MAX):
                tiers.append((3, name, entry))

        if exact_name is not None:
            return SearchHit(entry=exact_name)

        tiers.sort(key=lambda t: (t[0], len(t[1]), t[1]))
        for _tier, name, entry in tiers[: config.CANDIDATE_LIMIT]:
            candidates.append({
                "id": str(entry.get("id") or ""),
                "name": name,
                "hint": _entry_hint(entry),
            })
        return SearchHit(candidates=candidates)

    # ---------- 三类入口 ----------

    def find_character(self, keyword: str) -> SearchHit:
        return self._search(self.ep(config.EP_CHARACTERS), keyword)

    def find_lightcone(self, keyword: str) -> SearchHit:
        return self._search(self.ep(config.EP_LIGHTCONES), keyword)

    def find_relic(self, keyword: str) -> dict:
        """遗器检索：先套装后单件。

        返回 dict：branch ∈ ``set`` / ``piece``；未命中时 ``branch=""`` 并带两类候选。
        """
        set_hit = self._search(self.ep(config.EP_RELIC_SETS), keyword)
        if set_hit.entry is not None:
            return {
                "branch": "set",
                "entry": set_hit.entry,
                "pieces": self._pieces_of(str(set_hit.entry.get("id") or "")),
                "parent_set": None,
                "candidates": set_hit.candidates,
            }

        piece_hit = self._search(self.ep(config.EP_RELICS), keyword)
        if piece_hit.entry is not None:
            set_id = str(piece_hit.entry.get("set_id") or "")
            parent = self.ep(config.EP_RELIC_SETS).get(set_id)
            return {
                "branch": "piece",
                "entry": piece_hit.entry,
                "pieces": [],
                "parent_set": parent if isinstance(parent, dict) else None,
                "candidates": piece_hit.candidates,
            }

        candidates = set_hit.candidates + [
            c for c in piece_hit.candidates if c["name"] not in
            {x["name"] for x in set_hit.candidates}
        ]
        return {"branch": "", "entry": None, "pieces": [],
                "parent_set": None, "candidates": candidates[: config.CANDIDATE_LIMIT]}

    def _pieces_of(self, set_id: str) -> list[dict]:
        out: list[dict] = []
        if not set_id:
            return out
        for entry in self.ep(config.EP_RELICS).values():
            if not isinstance(entry, dict):
                continue
            if str(entry.get("set_id") or "") == set_id:
                out.append(_piece_brief(entry))
        out.sort(key=lambda x: x["id"])
        return out

    # ---------- 上下文构造 ----------

    def character_context(self, entry: dict) -> dict:
        char_id = str(entry.get("id") or "")
        ctx = {
            "kind_label": "角色图鉴",
            "name": str(entry.get("name") or "?"),
            "char_id": char_id,
            "rarity": _safe_int(entry.get("rarity")),
            "rarity_stars": config.rarity_stars(entry.get("rarity")),
            "path_name": config.path_name(entry.get("path")),
            "element_name": config.element_name(entry.get("element")),
            "max_sp": entry.get("max_sp"),
            "skill_count": len(entry.get("skills") or []),
            "rank_count": len(entry.get("ranks") or []),
            "tree_count": len(entry.get("skill_trees") or []),
            "icon_uri": assets.get_avatar_uri(char_id),
            "preview_uri": assets.get_preview_uri(char_id),
            "portrait_uri": assets.get_portrait_uri(char_id),
        }
        return self._common(ctx)

    def lightcone_context(self, entry: dict) -> dict:
        lc_id = str(entry.get("id") or "")
        ctx = {
            "kind_label": "光锥图鉴",
            "name": str(entry.get("name") or "?"),
            "lc_id": lc_id,
            "rarity": _safe_int(entry.get("rarity")),
            "rarity_stars": config.rarity_stars(entry.get("rarity")),
            "path_name": config.path_name(entry.get("path")),
            "desc": str(entry.get("desc") or "").strip(),
            "icon_uri": assets.get_lightcone_uri(lc_id),
            "preview_uri": assets.get_prop_uri(entry.get("preview") or ""),
        }
        return self._common(ctx)

    def relic_set_context(self, entry: dict, pieces: list[dict]) -> dict:
        ctx = {
            "branch": "set",
            "kind_label": "遗器套装",
            "name": str(entry.get("name") or "?"),
            "set_id": str(entry.get("id") or ""),
            "desc_lines": [str(x) for x in (entry.get("desc") or []) if x],
            "icon_uri": assets.get_prop_uri(entry.get("icon") or ""),
            "pieces": pieces,
            "parent_set": None,
        }
        return self._common(ctx)

    def relic_piece_context(self, entry: dict, parent_set: dict | None) -> dict:
        ctx = {
            "branch": "piece",
            "kind_label": "遗器单件",
            "name": str(entry.get("name") or "?"),
            "relic_id": str(entry.get("id") or ""),
            "set_id": str(entry.get("set_id") or ""),
            "set_name": str((parent_set or {}).get("name") or "—"),
            "rarity": _safe_int(entry.get("rarity")),
            "rarity_stars": config.rarity_stars(entry.get("rarity")),
            "type_name": config.relic_type_name(entry.get("type")),
            "max_level": entry.get("max_level"),
            "desc_lines": [str(x) for x in ((parent_set or {}).get("desc") or []) if x],
            "icon_uri": assets.get_prop_uri(entry.get("icon") or ""),
            "parent_set": parent_set,
        }
        return self._common(ctx)

    def _common(self, ctx: dict) -> dict:
        ctx.setdefault("data_source", config.DATA_SOURCE)
        ctx.setdefault("updated_at", self.updated_label())
        ctx.setdefault("app_name", "星穹铁道助手")
        ctx.setdefault("boundary_note", self.boundary_note())
        ctx.setdefault("index_version", self.version_label())
        return ctx


# ---------- 辅助 ----------

def _safe_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _entry_hint(entry: dict) -> str:
    parts = []
    if entry.get("path"):
        parts.append(config.path_name(entry.get("path")))
    if entry.get("element"):
        parts.append(config.element_name(entry.get("element")))
    if entry.get("type"):
        parts.append(config.relic_type_name(entry.get("type")))
    if entry.get("rarity"):
        parts.append(config.rarity_stars(entry.get("rarity")))
    return " · ".join(parts)


def _piece_brief(entry: dict) -> dict:
    return {
        "id": str(entry.get("id") or ""),
        "name": str(entry.get("name") or ""),
        "type_name": config.relic_type_name(entry.get("type")),
        "rarity_stars": config.rarity_stars(entry.get("rarity")),
        "icon_uri": assets.get_prop_uri(entry.get("icon") or ""),
    }
