"""Ozon rating snapshots; a platform read is not proof of recalculation."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from ...shared import ozon_client


def positive_id(raw: Any) -> int:
    text = str(raw or "")
    return int(text) if re.fullmatch(r"[0-9]{1,20}", text) else 0


def primary_sku(info: dict[str, Any], listed_sku: str = "") -> int:
    if (direct := positive_id(info.get("sku"))):
        return direct
    rows = info.get("sources")
    candidates = {positive_id(row.get("sku")) for row in rows if isinstance(row, dict)} if isinstance(rows, list) else set()
    candidates.update(positive_id(info.get(key)) for key in ("fbo_sku", "fbs_sku"))
    candidates.discard(0)
    listed = positive_id(listed_sku)
    if listed in candidates:
        return listed
    return next(iter(candidates)) if len(candidates) == 1 else 0


def fetch(sku: int, credentials: dict[str, str]) -> dict[str, Any]:
    if not sku:
        return {}
    matches = [row for row in ozon_client.get_product_content_ratings([sku], **credentials)
               if isinstance(row, dict) and positive_id(row.get("sku")) == sku]
    return matches[0] if len(matches) == 1 else {}


def _percent(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if 0 <= value <= 100 else None


def score(row: dict[str, Any]) -> float | None:
    return _percent(row.get("rating"))


def get_group(row: dict[str, Any], key: str) -> dict[str, Any] | None:
    groups = row.get("groups")
    if not isinstance(groups, list):
        return None
    matches = [group for group in groups if isinstance(group, dict) and group.get("key") == key]
    return matches[0] if len(matches) == 1 else None


def attribute_group(row: dict[str, Any]) -> dict[str, Any] | None:
    return get_group(row, "other_attributes")


def group_snapshot(row: dict[str, Any], key: str) -> dict[str, Any] | None:
    group = get_group(row, key)
    if group is None:
        return None
    value, weight = score(group), _percent(group.get("weight"))
    threshold = group.get("improve_at_least")
    remaining = 0 if type(threshold) is int and threshold == 0 or threshold == "0" else positive_id(threshold) or None
    rows = group.get("improve_attributes")
    ids = {aid for field in rows if isinstance(field, dict) and (aid := positive_id(field.get("id")))} if isinstance(rows, list) else None
    return {"rating": value, "weight": weight, "points": round(value * weight / 100, 4) if value is not None and weight is not None else None,
            "improveAtLeast": remaining, "recommendedCount": len(ids) if ids is not None else None}


def attribute_snapshot(row: dict[str, Any]) -> dict[str, Any] | None:
    return group_snapshot(row, "other_attributes")


def apply_group_observation(latest: dict[str, Any], state: dict[str, Any], key: str) -> None:
    current = group_snapshot(latest, key)
    if current is None or current["rating"] is None:
        state.update(status="unavailable", message="Ozon 暂未返回有效的分组评分，可稍后刷新。")
        return
    before = (state.get("before") or {}).get("rating")
    state.update(after=current, readAt=datetime.now(timezone.utc).isoformat())
    if before is None:
        state.update(status="no_baseline", message="已回读 Ozon 分组评分；本次缺少优化前组分。")
    elif current["rating"] == before:
        state.update(status="unchanged", message="已回读 Ozon，该组评分当前未变。")
    else:
        state.update(status="observed", message="已回读 Ozon，该组评分已变化。")


def apply_attribute_observation(latest: dict[str, Any], state: dict[str, Any]) -> None:
    apply_group_observation(latest, state, "other_attributes")


def apply_observation(record: Any, latest: dict[str, Any], state: dict[str, Any]) -> None:
    value = score(latest)
    if value is None:
        state.update(status="unavailable", message="Ozon 暂未返回有效评分，可稍后再查。")
        return
    state.update(value=value, readAt=datetime.now(timezone.utc).isoformat())
    if record.rating_before is None:
        state.update(status="no_baseline", message="已读回 Ozon 当前分，本次没有优化前平台分，无法计算变化。")
    elif value == record.rating_before:
        state.update(status="unchanged", message="Ozon 当前分与优化前相同，尚无重算证据，可稍后再查。")
    else:
        record.rating_after = value
        state.update(status="observed", message="已读回同一 SKU 的 Ozon 当前评分。")
