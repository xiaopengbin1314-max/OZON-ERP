"""评分内核：官方公式、边际收益（what_if）、动作排序（plan）与复测（recheck）。

设计要点
--------
* 所有分值都由 ``spec`` 的官方档位表推导，纯函数、无 I/O、无随机、不调 LLM；
* ``what_if`` 用**官方公式对补齐后的状态重算总分**，不做线性估算——
  三个模块都是阶梯函数，线性估算会把“4 张图→8 张图”算成 4 倍单张收益；
* ``derive_gaps`` 按固定顺序（媒体→文本→属性）逐项累加，每个缺口的
  ``deltaPoints`` 是“把它加入序列前缀后的真实增量”，所以各缺口之和恒等于
  全量补齐后的总分增量，阶梯重叠不会重复计数。
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable

from . import normalize, spec

STATE_KEYS = (
    "image_count",
    "has_video",
    "description_len",
    "has_rich_content",
    "attributes_filled",
    "attributes_total",
)

DEFAULT_STATE: dict[str, Any] = {
    "image_count": 0,
    "has_video": False,
    "description_len": 0,
    "has_rich_content": False,
    "attributes_filled": 0,
    "attributes_total": 0,
}

_BOOL_KEYS = frozenset({"has_video", "has_rich_content"})


def round_half_up(value: float, digits: int = 1) -> float:
    """按文档 ``Math.round(x*10)/10`` 的口径取整（Python 的 round 是银行家舍入，不能用）。"""
    step = Decimal(1).scaleb(-digits)
    return float(Decimal(str(float(value))).quantize(step, rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- 官方公式

def media_points(image_count: Any, has_video: Any) -> float:
    """dG(imageCount, hasVideo)：满分 45。"""
    try:
        count = max(0, int(image_count or 0))
    except (TypeError, ValueError):
        count = 0
    video = bool(has_video)
    if count >= 8:
        base = 45.0 if video else 27.0
    elif count >= 5:
        base = 22.5
    elif count >= 3:
        base = 13.5
    elif count >= 1:
        base = 4.5
    else:
        base = 0.0
    # 文档保底：Math.max(n, hasVideo ? 18 : 0)
    return max(base, spec.VIDEO_FLOOR_POINTS if video else 0.0)


def text_points(description_len: Any, has_rich_content: Any) -> float:
    """fG(descLen, hasRichText)：满分 25，两项叠加后封顶 25。"""
    try:
        length = max(0, int(description_len or 0))
    except (TypeError, ValueError):
        length = 0
    if spec.DESCRIPTION_MIN_CHARS <= length <= 500:
        base = 25.0
    elif length >= spec.DESCRIPTION_LONG_CHARS:
        base = 12.5
    else:
        base = 0.0
    bonus = spec.RICH_TEXT_BONUS if bool(has_rich_content) else 0.0
    return min(spec.TEXT_MAX_POINTS, base + bonus)


def attribute_points(filled: Any, total: Any) -> float:
    """mG(filled, total)：满分 30；严格 >70%、≥50%、严格 >15%。"""
    try:
        denom = int(total or 0)
    except (TypeError, ValueError):
        denom = 0
    if denom <= 0:
        return 0.0
    try:
        num = min(max(0, int(filled or 0)), denom)
    except (TypeError, ValueError):
        num = 0
    ratio = num / denom
    if ratio > spec.ATTRIBUTE_TOP_RATIO:
        return 30.0
    if ratio >= spec.ATTRIBUTE_MID_RATIO:
        return 15.0
    if ratio > spec.ATTRIBUTE_LOW_RATIO:
        return 7.5
    return 0.0


def total_points(state: dict[str, Any] | None) -> float:
    """三模块求和，按官方口径保留 1 位小数。"""
    data = dict(DEFAULT_STATE)
    if isinstance(state, dict):
        data.update({key: state[key] for key in STATE_KEYS if key in state})
    value = (
        media_points(data["image_count"], data["has_video"])
        + text_points(data["description_len"], data["has_rich_content"])
        + attribute_points(data["attributes_filled"], data["attributes_total"])
    )
    return round_half_up(value, 1)


formula_total = total_points  # 语义别名：官方公式总分


# ---------------------------------------------------------------- 状态补丁

def state_from_snapshot(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """快照 → 公式状态；缺字段回落到 0/False，绝不猜。"""
    state = dict(DEFAULT_STATE)
    if not isinstance(snapshot, dict):
        return state
    raw = snapshot.get("state")
    if isinstance(raw, dict):
        for key in STATE_KEYS:
            if key in raw and raw[key] is not None:
                state[key] = raw[key]
        return state
    media = snapshot.get("media") or {}
    text = snapshot.get("text") or {}
    attrs = snapshot.get("attributes") or {}
    state.update(
        image_count=media.get("image_count") or 0,
        has_video=bool(media.get("has_video")),
        description_len=text.get("description_len") or 0,
        has_rich_content=bool(text.get("has_rich_content")),
        attributes_filled=attrs.get("required_filled") or 0,
        attributes_total=attrs.get("required_total") or 0,
    )
    return state


def _apply_patch(state: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """把补丁合并进状态；数值取大（补齐是单调的），布尔取或。"""
    merged = dict(state)
    for key, value in (patch or {}).items():
        if key not in STATE_KEYS:
            continue
        if key in _BOOL_KEYS:
            merged[key] = bool(merged.get(key)) or bool(value)
        else:
            try:
                merged[key] = max(int(merged.get(key) or 0), int(value))
            except (TypeError, ValueError):
                continue
    return merged


def apply_patches(state: dict[str, Any], patches: Iterable[dict[str, Any]]) -> dict[str, Any]:
    merged = dict(state)
    for patch in patches:
        merged = _apply_patch(merged, patch)
    return merged


def merge_patches(patches: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """多个补丁合并为一（数值取大、布尔取或），用于 what_if / plan 的联合重算。"""
    merged: dict[str, Any] = {}
    for patch in patches:
        merged = _apply_patch(merged, patch)
    return merged


# ---------------------------------------------------------------- 评分

def score(snapshot: dict[str, Any]) -> dict[str, Any]:
    """快照 → 评分卡（含缺口与潜力分）。纯函数。"""
    from . import gaps as gaps_module  # 延迟导入：gaps 依赖本模块的公式

    official = snapshot.get("official") or {}
    card = normalize.to_score_card(
        official.get("groups"),
        snapshot.get("sku"),
        official.get("rating"),
        official.get("syncedAt") or snapshot.get("syncedAt") or "",
    )
    state = state_from_snapshot(snapshot)
    card["state"] = state
    card["formulaTotal"] = total_points(state)
    card["gaps"] = gaps_module.derive_gaps(card, snapshot)
    card["potentialGain"] = round_half_up(
        sum(float(gap.get("deltaPoints") or 0.0) for gap in card["gaps"]), 1
    )
    best = sorted(
        card["gaps"],
        key=lambda gap: (-float(gap.get("deltaPoints") or 0.0), gap.get("order", 0)),
    )
    card["nextBestAction"] = best[0]["code"] if best else None
    if not card["ready"] and snapshot.get("officialError"):
        card["reason"] = f"{card.get('reason') or ''}（评级接口报错：{snapshot['officialError']}）".strip()
    return card


def _plan_basis(card: dict[str, Any]) -> tuple[float | None, bool, dict[str, Any]]:
    """决定「补缺口后总分」从哪个基线推演。

    官方卡（``source="official"``）上如果公式 state 与官方总分对不上（缺字段、
    或只有评级没有本地快照），就退回官方总分做基线；否则用公式 state，
    由 ``what_if`` 处理阶梯重叠。
    """
    state = dict(card.get("state") or {})
    formula = total_points(state) if state else None
    total = card.get("total")
    if card.get("source") == "official" and total is not None:
        try:
            official = float(total)
        except (TypeError, ValueError):
            official = None
        if official is not None and (formula is None or abs(formula - official) > 0.5):
            return official, False, state
        if official is not None:
            return formula, True, state
    return formula, bool(state), state


def what_if(card: dict[str, Any], fixed_codes: Iterable[str]) -> float:
    """把 ``fixed_codes`` 对应缺口全部补齐后，用官方公式重算总分。

    卡片上没有可用的 ``state``、或公式基线与官方总分对不上时，按「当前总分 +
    这些缺口的 deltaPoints 之和」给结果，绝不静默按空 state 算出一个 0 分。
    """
    from . import gaps as gaps_module

    wanted = {str(code) for code in fixed_codes}
    base, use_formula, state = _plan_basis(card)
    if use_formula:
        patch = gaps_module.patch_for_codes(card.get("gaps") or [], wanted)
        return total_points(_apply_patch(state, patch))

    gain = sum(
        float(gap.get("deltaPoints") or 0.0)
        for gap in (card.get("gaps") or [])
        if str(gap.get("code")) in wanted
    )
    return round_half_up(float(base or 0.0) + gain, 1)


# ---------------------------------------------------------------- 行动排序

def plan(gaps: list[dict[str, Any]], card: dict[str, Any] | None = None,
         codes: list[str] | None = None) -> dict[str, Any]:
    """按 deltaPoints 降序排动作；expectedGain 用公式重算（避免阶梯重复计数）。"""
    wanted = {str(code) for code in codes} if codes is not None else None
    selected = [
        gap for gap in (gaps or [])
        if wanted is None or str(gap.get("code")) in wanted
    ]
    indexed = list(enumerate(selected))
    ordered = [gap for _, gap in sorted(
        indexed, key=lambda pair: (-float(pair[1].get("deltaPoints") or 0.0), pair[0])
    )]
    for position, gap in enumerate(ordered, start=1):
        gap = dict(gap)
        gap["order"] = position
        ordered[position - 1] = gap

    by_module: dict[str, dict[str, Any]] = {}
    for key in spec.MODULE_ORDER:
        rows = [gap for gap in ordered if gap.get("module") == key]
        by_module[key] = {
            "key": key,
            "name": spec.module_name(key),
            "actions": len(rows),
            "gain": round_half_up(sum(float(row.get("deltaPoints") or 0.0) for row in rows), 1),
        }

    base_total, use_formula, state = _plan_basis(card) if card is not None else (None, False, {})
    if card is not None and use_formula:
        expected_gain = round_half_up(
            what_if(card, [gap["code"] for gap in ordered]) - float(base_total or 0.0),
            1,
        )
        expected_total = total_points(apply_patches(
            state,
            [gap.get("statePatch") or {} for gap in ordered],
        ))
    else:
        expected_gain = round_half_up(
            sum(float(gap.get("deltaPoints") or 0.0) for gap in ordered), 1
        )
        if card is None:
            expected_total = None
        else:
            # 官方卡没有可对齐的公式 state：以官方总分为基线，只加缺口增量。
            expected_total = (
                round_half_up(float(base_total or 0.0) + expected_gain, 1)
                if base_total is not None else None
            )

    return {
        "actions": ordered,
        "expectedGain": expected_gain,
        "expectedTotal": expected_total,
        "byModule": by_module,
    }


# ---------------------------------------------------------------- 复测

def recheck(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[str, Any]:
    """优化前后评分对比：总分差 + 分模块差。"""
    before = before or {}
    after = after or {}
    before_total = before.get("total")
    after_total = after.get("total")
    delta: float | None = None
    if isinstance(before_total, (int, float)) and isinstance(after_total, (int, float)):
        delta = round_half_up(float(after_total) - float(before_total), 1)

    before_modules = {row.get("key"): row for row in before.get("modules") or []}
    after_modules = {row.get("key"): row for row in after.get("modules") or []}
    by_module: dict[str, dict[str, Any]] = {}
    for key in spec.MODULE_ORDER:
        old = before_modules.get(key) or {}
        new = after_modules.get(key) or {}
        old_points = old.get("points")
        new_points = new.get("points")
        step = None
        if isinstance(old_points, (int, float)) and isinstance(new_points, (int, float)):
            step = round_half_up(float(new_points) - float(old_points), 1)
        by_module[key] = {
            "key": key,
            "name": spec.module_name(key),
            "before": old_points,
            "after": new_points,
            "delta": step,
        }

    result: dict[str, Any] = {
        "before": before_total,
        "after": after_total,
        "delta": delta,
        "byModule": by_module,
        "source": {"before": before.get("source"), "after": after.get("source")},
    }
    if delta is None:
        result["reason"] = "优化前没有可用的官方评分（unrated），无法计算差值。"
    return result
