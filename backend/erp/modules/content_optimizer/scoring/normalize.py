"""Ozon 官方 rating-by-sku 分组 → 三模块评分卡。

这里**不重算**官方分：有 groups 就照抄 Ozon 的 weight/rating，
分组归一化直接复用 ``online_products.service.normalize_content_groups``（单一口径）。
没有 groups 时给 ``source="unrated"`` 并说明原因，绝不用本地公式伪造一个“官方分”。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ...online_products import service as op_service
from . import spec


def _percent(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw in (None, "", "null"):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if 0.0 <= value <= 100.0 else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _effective_missing(rating: float | None,
                       conditions: list[dict[str, Any]],
                       improve: list[dict[str, Any]]) -> int:
    """只数“真能提分”的未满足条件。

    评级已经 100 的模块必须为 0；评级 90、缺档 cost 全被 100 封顶时也只算真正
    能把 rating 推上去的那几条，避免界面出现“满分项还缺 N 项”。
    """
    if not conditions:
        return len(improve)
    if rating is None:
        return len([row for row in conditions if not row.get("fulfilled")])
    cursor = max(0.0, min(100.0, float(rating)))
    missing = 0
    for row in conditions:
        if cursor >= 100.0:
            break
        if row.get("fulfilled"):
            continue
        try:
            cost = float(row.get("cost") or 0.0)
        except (TypeError, ValueError):
            cost = 0.0
        if cost <= 0:
            continue
        after = min(100.0, cursor + cost)
        if after > cursor:
            missing += 1
            cursor = after
    return missing


def _module(key: str, *, weight: float, rating: float | None, points: float | None,
            conditions: list[dict[str, Any]], improve: list[dict[str, Any]],
            improve_at_least: Any = None, absent: bool = False) -> dict[str, Any]:
    missing = _effective_missing(rating, conditions, improve)
    return {
        "key": key,
        "name": spec.module_name(key),
        "weight": round(weight, 2),
        "maxPoints": round(weight, 2),
        "rating": round(rating, 2) if rating is not None else None,
        "points": round(points, 2) if points is not None else None,
        "conditions": conditions,
        "improveAttributes": improve,
        "improveAtLeast": improve_at_least,
        "missingCount": missing,
        "absent": absent,
    }


def _unrated_module(key: str) -> dict[str, Any]:
    weight = spec.module_max_points(key)
    return _module(key, weight=weight, rating=None, points=None,
                   conditions=[], improve=[], absent=True)


def to_score_card(raw_groups: Any, sku: Any = None, total: Any = None,
                  synced_at: str = "") -> dict[str, Any]:
    """官方分组 → 评分卡。

    ``raw_groups`` 为 Ozon ``rating-by-sku`` 的 ``groups`` 原样数据；
    ``total`` 为该 SKU 的官方总分（缺失时按各组得分求和，与后端弹窗口径一致）。
    """
    groups = op_service.normalize_content_groups(raw_groups)
    by_key = {row["key"]: row for row in groups}
    value = _percent(total)

    if not groups:
        return {
            "sku": sku,
            "source": "unrated",
            "ready": False,
            "total": None,
            "grade": None,
            "maxTotal": spec.TOTAL_MAX_POINTS,
            "reason": "Ozon 未返回该 SKU 的内容评级分组（rating-by-sku 无 groups），按官方口径不出分。",
            "syncedAt": synced_at or _now(),
            "ruleVersion": spec.RULE_VERSION,
            "modules": [_unrated_module(key) for key in spec.MODULE_ORDER],
            "unknownKeys": [],
        }

    if value is None:
        value = round(sum(float(row.get("score") or 0.0) for row in groups), 2)
    value = round(value, 1)

    modules: list[dict[str, Any]] = []
    for key in spec.MODULE_ORDER:
        row = by_key.pop(key, None)
        weight = float(row["weight"]) if row and row.get("weight") else spec.module_max_points(key)
        if row is None:
            modules.append(_module(key, weight=weight, rating=None, points=None,
                                   conditions=[], improve=[], absent=True))
            continue
        modules.append(_module(
            key,
            weight=weight,
            rating=row.get("rating"),
            points=row.get("score"),
            conditions=list(row.get("conditions") or []),
            improve=list(row.get("improveAttributes") or []),
            improve_at_least=row.get("improveAtLeast"),
        ))

    return {
        "sku": sku,
        "source": "official",
        "ready": True,
        "total": value,
        "grade": spec.grade_for(value),
        "maxTotal": spec.TOTAL_MAX_POINTS,
        "syncedAt": synced_at or _now(),
        "ruleVersion": spec.RULE_VERSION,
        "modules": modules,
        "unknownKeys": sorted(by_key),
    }
