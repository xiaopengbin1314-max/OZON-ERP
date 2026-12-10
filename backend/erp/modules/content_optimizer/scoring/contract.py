"""评分内核 → 前端契约的纯映射层。

前端契约以 ``frontend-vue/src/modules/online-products/types.ts`` 为准：
字段名一律 camelCase，``ScoreItem`` / ``ScorePlanItem`` / ``RecheckItem`` 三种形状。
本模块只做形状转换（内部 snake/code 风格 → 前端命名、动作类型重命名），
不计算分数、不访问数据库，业务逻辑仍在 ``engine`` / ``gaps`` / ``service``。
"""
from __future__ import annotations

from typing import Any, Iterable

from . import spec

# 内部动作类型（spec.ACTION_TYPES）→ 前端 GapActionType
ACTION_TYPE_MAP: dict[str, str] = {
    "generate_images": "add_images",
    "generate_video": "add_video",
    "ai_write_description": "extend_description",
    "rich_text_builder": "add_rich_content",
    "attribute_suggest": "fill_attributes",
    "translate_attributes": "fill_attributes",
    "variant_fill": "rewrite_title",
    "manual_review": "sync_rating",
}
FRONTEND_ACTION_TYPES: frozenset[str] = frozenset(ACTION_TYPE_MAP.values())


def action_type(raw: Any) -> str:
    value = str(raw or "")
    return ACTION_TYPE_MAP.get(value, value or "sync_rating")


def scalar(value: Any) -> Any:
    """把 current/target 收敛成字符串或数字（契约禁止 dict/list）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _action(action: Any) -> dict[str, Any]:
    payload = action if isinstance(action, dict) else {}
    return {
        "type": action_type(payload.get("type")),
        "label": str(payload.get("label") or spec.ACTION_LABELS.get(
            str(payload.get("type") or ""), "优化内容")),
        "params": dict(payload.get("params") or {}),
    }


def _attributes(rows: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        attribute_id = row.get("id")
        if attribute_id is None:
            continue
        result.append({
            "id": int(attribute_id),
            "name": str(row.get("name") or attribute_id),
            "filled": bool(row.get("filled", row.get("hasValue", False))),
        })
    return result


def _condition(row: Any) -> dict[str, Any]:
    payload = row if isinstance(row, dict) else {}
    key = str(payload.get("key") or "")
    return {
        "key": key,
        "label": str(payload.get("label") or payload.get("description") or key),
        "fulfilled": bool(payload.get("fulfilled")),
        "deltaPoints": round(float(payload.get("deltaPoints") or payload.get("cost") or 0.0), 1),
    }


def module(raw: Any) -> dict[str, Any]:
    payload = raw if isinstance(raw, dict) else {}
    key = str(payload.get("key") or "")
    return {
        "key": key,
        "name": str(payload.get("name") or spec.module_name(key)),
        "weight": round(float(payload.get("weight") or 0.0), 1),
        "rating": round(float(payload.get("rating") or 0.0), 1),
        "maxPoints": round(float(payload.get("maxPoints") or spec.module_max_points(key)), 1),
        "points": round(float(payload.get("points") or 0.0), 1),
        "missingCount": int(payload.get("missingCount") or 0),
        "conditions": [_condition(row) for row in payload.get("conditions") or []],
        "improveAttributes": _attributes(payload.get("improveAttributes")),
    }


def gap(raw: Any) -> dict[str, Any]:
    payload = raw if isinstance(raw, dict) else {}
    result = {
        "id": str(payload.get("id") or payload.get("code") or ""),
        "module": str(payload.get("module") or ""),
        "code": str(payload.get("code") or ""),
        "label": str(payload.get("label") or ""),
        "current": scalar(payload.get("current")),
        "target": scalar(payload.get("target")),
        "deltaPoints": round(float(payload.get("deltaPoints") or 0.0), 1),
        "attributes": _attributes(payload.get("attributes")),
        "action": _action(payload.get("action")),
        "auto": bool(payload.get("auto", True)),
    }
    if payload.get("blocked"):
        result["blocked"] = str(payload["blocked"])
    return result


def effective_total(card: dict[str, Any] | None) -> float:
    """卡片总分：官方 total 优先，未评级回落到公式分。"""
    payload = card if isinstance(card, dict) else {}
    total = payload.get("total")
    if total is None:
        total = payload.get("formulaTotal")
    try:
        return round(float(total or 0.0), 1)
    except (TypeError, ValueError):
        return 0.0


def score_item(card: dict[str, Any]) -> dict[str, Any]:
    """内部卡片 → 前端 ``ScoreItem``。"""
    total = effective_total(card)
    grade = card.get("grade") or spec.grade_for(total) or {
        "level": "low", "label": "低", "color": "#f56c6c",
    }
    sku = card.get("sku")
    return {
        "id": int(card.get("itemId") or card.get("id") or 0),
        "sku": "" if sku in (None, "") else str(sku),
        "offerId": str(card.get("offerId") or ""),
        "title": str(card.get("title") or ""),
        "image": str(card.get("image") or ""),
        "score": {
            "total": total,
            "grade": grade,
            "ready": bool(card.get("ready")),
            "source": "official" if card.get("source") == "official" else "unrated",
            "syncedAt": str(card.get("syncedAt") or card.get("checkedAt") or ""),
        },
        "modules": [module(row) for row in card.get("modules") or []],
        "gaps": [gap(row) for row in card.get("gaps") or []],
        "potentialGain": round(float(card.get("potentialGain") or 0.0), 1),
    }


def summary(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """批量汇总：平均分只统计已评级商品。"""
    rows = list(items)
    ready = [row for row in rows if row["score"]["ready"]]
    average = round(sum(row["score"]["total"] for row in ready) / len(ready), 1) if ready else 0.0
    grade_dist = {"low": 0, "basic": 0, "high": 0}
    for row in ready:
        level = row["score"]["grade"].get("level")
        if level in grade_dist:
            grade_dist[level] += 1
    return {
        "count": len(rows),
        "avgScore": average,
        "gradeDist": grade_dist,
        "totalGain": round(sum(row["potentialGain"] for row in rows), 1),
    }


def plan_item(raw: dict[str, Any]) -> dict[str, Any]:
    """内部计划（含 gap 行）→ 前端 ``ScorePlanItem``。"""
    plan = raw.get("plan") if isinstance(raw.get("plan"), dict) else {}
    actions = [gap(row) for row in plan.get("actions") or []]
    return {
        "id": int(raw.get("itemId") or raw.get("id") or 0),
        "actions": [
            dict(row["action"], deltaPoints=row["deltaPoints"]) for row in actions
        ],
        "expectedGain": round(float(plan.get("expectedGain") or 0.0), 1),
    }


def plan_response(plans: Iterable[dict[str, Any]]) -> dict[str, Any]:
    raw_list = list(plans)
    rows = [plan_item(raw) for raw in raw_list]
    by_module: dict[str, float] = {key: 0.0 for key in spec.MODULE_KEYS}
    for raw in raw_list:
        gains = (raw.get("plan") or {}).get("byModule") or {}
        for key, value in gains.items():
            if key not in by_module:
                continue
            if isinstance(value, dict):
                value = value.get("gain", 0.0)
            by_module[key] = round(by_module[key] + float(value or 0.0), 1)
    return {
        "items": rows,
        "expectedGainTotal": round(sum(row["expectedGain"] for row in rows), 1),
        "byModule": by_module,
    }
