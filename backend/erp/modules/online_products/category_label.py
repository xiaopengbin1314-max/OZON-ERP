"""Ozon 类目 ID → 中文类目路径。

Ozon 商品详情只带 ``description_category_id`` / ``type_id``，前端要展示的是
「住宅和花园 > 节庆商品 > 照片拍摄配件」这种中文路径，而不是 ``Ozon类目#17028733``。

类目树有数千节点，同步循环里逐条走 ``get_category_tree_bilingual`` 会退化成
O(N*M)。这里在进程内建一次扁平索引（带 TTL），之后 O(1) 查表；索引构建失败
（本地类目库为空且 Ozon 拉取失败）时返回空串，由调用方退回编号展示，不阻断同步。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from sqlalchemy.orm import Session

from ..category import sync as category_sync

# 类目树本身极少变动（30 天才同步一次），5 分钟 TTL 足够，且能让手动同步后很快生效。
_INDEX_TTL_SECONDS = 300
_SEPARATOR = " > "

_lock = threading.Lock()
_index: dict[str, Any] = {
    "built_at": 0.0,
    "by_pair": {},   # (description_category_id, type_id) -> "L1 > L2 > L3"
    "by_dcid": {},   # description_category_id -> "L1 > L2"
    "by_type": {},   # type_id -> "L1 > L2 > L3"（type_id 全局唯一时兜底）
    "type_ambiguous": set(),
}


def _zh(node: dict[str, Any], zh_key: str, fallback_key: str) -> str:
    """优先纯中文名，回退「中文（俄文）」合并名。"""
    value = node.get(zh_key) or node.get(fallback_key) or ""
    return str(value).strip()


def _build(tree: list[dict[str, Any]]) -> dict[str, Any]:
    by_pair: dict[tuple[int, int], str] = {}
    by_dcid: dict[int, str] = {}
    by_type: dict[int, str] = {}
    type_ambiguous: set[int] = set()

    for l1 in tree or []:
        l1_name = _zh(l1, "category_name_zh", "category_name")
        l1_id = l1.get("description_category_id")
        for l2 in l1.get("children") or []:
            l2_name = _zh(l2, "category_name_zh", "category_name")
            l2_id = l2.get("description_category_id")
            path2 = _SEPARATOR.join(part for part in (l1_name, l2_name) if part)
            if l2_id:
                try:
                    by_dcid[int(l2_id)] = path2
                except (TypeError, ValueError):
                    pass
            for l3 in l2.get("children") or []:
                l3_name = _zh(l3, "type_name_zh", "type_name")
                path3 = _SEPARATOR.join(part for part in (l1_name, l2_name, l3_name) if part)
                type_id = l3.get("type_id")
                if not type_id:
                    continue
                try:
                    type_key = int(type_id)
                except (TypeError, ValueError):
                    continue
                if l2_id:
                    try:
                        by_pair[(int(l2_id), type_key)] = path3
                    except (TypeError, ValueError):
                        pass
                if type_key in by_type and by_type[type_key] != path3:
                    type_ambiguous.add(type_key)
                else:
                    by_type[type_key] = path3

    for key in type_ambiguous:
        by_type.pop(key, None)

    return {
        "built_at": time.time(),
        "by_pair": by_pair,
        "by_dcid": by_dcid,
        "by_type": by_type,
        "type_ambiguous": type_ambiguous,
    }


def _ensure_index(session: Session) -> dict[str, Any]:
    if time.time() - float(_index.get("built_at") or 0) < _INDEX_TTL_SECONDS:
        return _index
    with _lock:
        if time.time() - float(_index.get("built_at") or 0) < _INDEX_TTL_SECONDS:
            return _index
        try:
            tree = category_sync.get_category_tree_bilingual(session, use_cache=True) or []
        except Exception as exc:  # noqa: BLE001 - 类目名只是展示信息
            print(f"[在线商品] 类目树加载失败，本次退回编号展示: {exc}")
            return _index
        fresh = _build(tree)
        # 空树不覆盖已有索引：宁可展示旧路径，也不要因为一次抖动全站退化成编号。
        if fresh["by_pair"] or fresh["by_dcid"]:
            _index.clear()
            _index.update(fresh)
        else:
            _index["built_at"] = time.time()
        return _index


def invalidate() -> None:
    """类目树重新同步后调用，强制下次查询重建索引。"""
    with _lock:
        _index["built_at"] = 0.0


def resolve(session: Session, description_category_id: Any, type_id: Any = None) -> str:
    """返回中文类目路径；定位不到返回空串（调用方自行决定回退文案）。"""
    if session is None:
        return ""
    index = _ensure_index(session)

    dcid: int | None = None
    if description_category_id not in (None, ""):
        try:
            dcid = int(description_category_id)
        except (TypeError, ValueError):
            dcid = None
    tid: int | None = None
    if type_id not in (None, ""):
        try:
            tid = int(type_id)
        except (TypeError, ValueError):
            tid = None

    if dcid is not None and tid is not None:
        hit = index["by_pair"].get((dcid, tid))
        if hit:
            return hit
    if tid is not None:
        hit = index["by_type"].get(tid)
        if hit:
            return hit
    if dcid is not None:
        hit = index["by_dcid"].get(dcid)
        if hit:
            return hit
    return ""


def resolve_or_number(session: Session, description_category_id: Any, type_id: Any = None) -> str:
    """中文路径优先，取不到时保留旧行为 ``Ozon类目#<id>``。"""
    label = resolve(session, description_category_id, type_id)
    if label:
        return label
    if description_category_id not in (None, ""):
        return f"Ozon类目#{description_category_id}"
    return ""
