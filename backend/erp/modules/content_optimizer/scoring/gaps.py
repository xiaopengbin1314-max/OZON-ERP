"""缺口推导：把“官方评分卡 + 本地商品证据”变成可执行的补分动作。

三类来源（与 08 文档 §7.4「缺失项来源」一致）：

* ``media``           —— 官方 conditions 里的图片/视频档位 + 本地图片数、是否有视频；
* ``text``            —— 描述长度档（<101 / 101–500 / ≥501）、富文本有无、简介属性 4191 是否为空；
* ``other_attributes`` —— 官方 conditions 档位 / improve_attributes 逐项核对（含字典值是否命中）。

两条硬口径（2026-12 修订）：

1. **已满足的条件不出缺口**：``fulfilled=True`` 的 condition 只作为展示项，不产生 gap；
2. **deltaPoints 按评级增量算**：``new_rating = min(100, 当前 rating + 未满足档 cost)``，
   ``delta = (new_rating - 当前 rating) × weight / 100``。多个档位按顺序累加，
   因此所有 gap 的 delta 之和 = 该模块把剩余档位全部补齐后的真实提分，不是 cost 线性相加。

没有官方 conditions 的模块（unrated / 本地估算）才退回状态公式口径。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from . import engine, spec

Gap = dict[str, Any]

_READY_STATES = frozenset({"ready", "ok", "available", "true", "yes"})
_IMAGE_TIER_RE = re.compile(r"(\d+)(?:_(\d+))?")
_TEXT_TIER_RE = re.compile(r"(\d+)")


def _capability(evidence: dict[str, Any], key: str) -> tuple[bool, str | None]:
    """本机能力探测结果 → (是否可自动执行, 阻塞原因)。未探测视为可用。"""
    caps = evidence.get("capabilities") or {}
    if key not in caps:
        return True, None
    raw = caps.get(key)
    ready = str(raw).strip().lower() in _READY_STATES if raw is not None else False
    if ready:
        return True, None
    details = evidence.get("capabilityDetails") or {}
    return False, str(details.get(key) or "本机缺少该能力（能力探测为不可用）")


def _gap(*, module: str, code: str, label: str, current: Any, target: Any,
         patch: dict[str, Any], action: dict[str, Any], attributes: Iterable[Any] | None = None,
         auto: bool = True, blocked: str | None = None,
         note: str | None = None, order: int = 0) -> Gap:
    return {
        "id": code,
        "module": module,
        "code": code,
        "label": label,
        "current": current,
        "target": target,
        "deltaPoints": 0.0,
        "attributes": [str(a) for a in (attributes or [])],
        "action": action,
        "auto": bool(auto),
        "blocked": blocked,
        "note": note,
        "statePatch": patch,
        "order": order,
    }


def _cost(condition: dict[str, Any]) -> float:
    try:
        value = float(condition.get("cost") or 0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, value)


def _rating(module: dict[str, Any]) -> float | None:
    value = module.get("rating")
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(0.0, min(100.0, float(value)))
    except (TypeError, ValueError):
        return None


def _tier_delta(rating: float, cost: float, weight: float) -> float:
    """补一个档位的评级增量（百分比）× 模块权重。"""
    after = min(100.0, rating + cost)
    return engine.round_half_up(max(0.0, after - rating) * weight / 100.0, 1)


def _image_target(key: str) -> int:
    match = _IMAGE_TIER_RE.search(str(key or ""))
    if not match:
        return spec.RECOMMENDED_IMAGES
    first = int(match.group(1))
    second = int(match.group(2)) if match.group(2) else first
    return max(first, second)


def _text_target(key: str) -> int:
    match = _TEXT_TIER_RE.search(str(key or ""))
    if not match:
        return spec.DESCRIPTION_MIN_CHARS
    chars = int(match.group(1))
    return max(spec.DESCRIPTION_MIN_CHARS, chars + 1)


def derive_gaps(card: dict[str, Any], evidence: dict[str, Any] | None = None) -> list[Gap]:
    evidence = evidence or {}
    media_evidence = evidence.get("media") or {}
    text_evidence = evidence.get("text") or {}
    attrs_evidence = evidence.get("attributes") or {}

    modules = {
        str(module.get("key")): module
        for module in (card.get("modules") or [])
        if isinstance(module, dict)
    }
    official = {
        key: module for key, module in modules.items()
        if module.get("conditions")
    }

    state = dict(card.get("state") or engine.DEFAULT_STATE)
    gaps: list[Gap] = []

    def push(gap: Gap, delta: float = 0.0) -> None:
        gap["deltaPoints"] = engine.round_half_up(delta, 1)
        gap["order"] = len(gaps) + 1
        gaps.append(gap)

    def add_formula(gap: Gap) -> None:
        """状态公式口径：用 patch 前后的公式总分差作为增量；零增益档位不构成缺口。"""
        nonlocal state
        before = engine.total_points(state)
        after_state = engine.apply_patches(state, [gap.get("statePatch") or {}])
        delta = engine.total_points(after_state) - before
        if delta <= 0:
            return
        state = after_state
        push(gap, delta)

    # ------------------------------------------------------------ media
    images = int(media_evidence.get("image_count") or 0)
    has_video = bool(media_evidence.get("has_video"))
    image_urls = [url for url in (media_evidence.get("image_urls") or []) if isinstance(url, str)]

    if "media" in official:
        module = official["media"]
        weight = float(module.get("weight") or spec.MODULE_MAX_POINTS["media"])
        rating = _rating(module)
        conditions = [c for c in (module.get("conditions") or []) if isinstance(c, dict)]
        cursor = rating if rating is not None else 0.0

        video_conditions = [c for c in conditions if "video" in str(c.get("key") or "").lower()]
        missing_video = [c for c in video_conditions if not c.get("fulfilled") and _cost(c) > 0]
        if missing_video and cursor < 100.0:
            cost = sum(_cost(c) for c in missing_video)
            delta = _tier_delta(cursor, cost, weight)
            cursor = min(100.0, cursor + cost)
            if delta > 0:
                auto, blocked = _capability(evidence, "video")
                push(_gap(
                    module="media",
                    code="media.video",
                    label="补 1 个商品视频",
                    current=0,
                    target=spec.RECOMMENDED_VIDEOS,
                    patch={"has_video": True},
                    action={
                        "type": "generate_video",
                        "label": spec.ACTION_LABELS["generate_video"],
                        "params": {"count": spec.RECOMMENDED_VIDEOS, "seconds": 8,
                                   "image": image_urls[0] if image_urls else None},
                    },
                    auto=auto,
                    blocked=blocked,
                    note="官方条件已满足时不重复提示。",
                ), delta)

        image_conditions = [
            c for c in conditions
            if "image" in str(c.get("key") or "").lower()
        ]
        missing_images = [c for c in image_conditions if not c.get("fulfilled") and _cost(c) > 0]
        if missing_images and cursor < 100.0:
            cost = sum(_cost(c) for c in missing_images)
            delta = _tier_delta(cursor, cost, weight)
            cursor = min(100.0, cursor + cost)
            if delta > 0:
                target = max(_image_target(c.get("key")) for c in missing_images)
                auto, blocked = _capability(evidence, "image_generation")
                push(_gap(
                    module="media",
                    code="media.images_min",
                    label=f"补图至 {target} 张（当前 {images} 张）",
                    current=images,
                    target=target,
                    patch={"image_count": target},
                    action={
                        "type": "generate_images",
                        "label": spec.ACTION_LABELS["generate_images"],
                        "params": {"count": max(0, target - images), "target": target,
                                   "referenceUrls": image_urls[:3]},
                    },
                    auto=auto,
                    blocked=blocked,
                    note="按官方档位补齐未满足的图片条件。",
                ), delta)

        for condition in conditions:
            key = str(condition.get("key") or "")
            if "video" in key.lower() or "image" in key.lower():
                continue
            if condition.get("fulfilled") or _cost(condition) <= 0 or cursor >= 100.0:
                continue
            cost = _cost(condition)
            delta = _tier_delta(cursor, cost, weight)
            cursor = min(100.0, cursor + cost)
            if delta <= 0:
                continue
            push(_gap(
                module="media",
                code=f"media.{key}",
                label=str(condition.get("description") or key),
                current=None,
                target=str(condition.get("description") or key),
                patch={},
                action={"type": "manual_review", "label": spec.ACTION_LABELS["manual_review"],
                        "params": {"condition": key}},
                auto=False,
                note="官方媒体条件未分类，需人工确认。",
            ), delta)
    else:
        if images < spec.RECOMMENDED_IMAGES:
            auto, blocked = _capability(evidence, "image_generation")
            shortage = spec.RECOMMENDED_IMAGES - images
            add_formula(_gap(
                module="media",
                code="media.images_min",
                label=f"补图至 {spec.RECOMMENDED_IMAGES} 张（当前 {images} 张）",
                current=images,
                target=spec.RECOMMENDED_IMAGES,
                patch={"image_count": spec.RECOMMENDED_IMAGES},
                action={
                    "type": "generate_images",
                    "label": spec.ACTION_LABELS["generate_images"],
                    "params": {"count": shortage, "target": spec.RECOMMENDED_IMAGES,
                               "referenceUrls": image_urls[:3]},
                },
                auto=auto,
                blocked=blocked,
                note="官方口径：≥8 张才拿到 27 分档；5–7 张只有 22.5。",
            ))

        if not has_video:
            auto, blocked = _capability(evidence, "video")
            add_formula(_gap(
                module="media",
                code="media.video",
                label="补 1 个商品视频",
                current=0,
                target=spec.RECOMMENDED_VIDEOS,
                patch={"has_video": True},
                action={
                    "type": "generate_video",
                    "label": spec.ACTION_LABELS["generate_video"],
                    "params": {"count": spec.RECOMMENDED_VIDEOS, "seconds": 8,
                               "image": image_urls[0] if image_urls else None},
                },
                auto=auto,
                blocked=blocked,
                note="有视频后媒体模块保底 18 分；图片齐全时直接 45 分。",
            ))

    # ------------------------------------------------------------ text
    desc_len = int(text_evidence.get("description_len") or 0)
    has_rich = bool(text_evidence.get("has_rich_content"))
    annotation_filled = bool(text_evidence.get("annotation_filled"))

    if "text" in official:
        module = official["text"]
        weight = float(module.get("weight") or spec.MODULE_MAX_POINTS["text"])
        rating = _rating(module)
        conditions = [c for c in (module.get("conditions") or []) if isinstance(c, dict)]
        cursor = rating if rating is not None else 0.0

        length_conditions = [
            c for c in conditions
            if "rich" not in str(c.get("key") or "").lower()
            and "富" not in str(c.get("description") or "")
        ]
        missing_length = [c for c in length_conditions if not c.get("fulfilled") and _cost(c) > 0]
        if missing_length and cursor < 100.0:
            cost = sum(_cost(c) for c in missing_length)
            delta = _tier_delta(cursor, cost, weight)
            cursor = min(100.0, cursor + cost)
            if delta > 0:
                target = max(_text_target(c.get("key")) for c in missing_length)
                push(_gap(
                    module="text",
                    code="text.description_min",
                    label=f"描述补到 {target} 字以上（当前 {desc_len} 字）",
                    current=desc_len,
                    target=target,
                    patch={"description_len": target},
                    action={
                        "type": "ai_write_description",
                        "label": spec.ACTION_LABELS["ai_write_description"],
                        "params": {"attributeId": spec.ANNOTATION_ATTRIBUTE_ID,
                                   "minChars": target, "targetChars": max(300, target)},
                    },
                    attributes=[spec.ANNOTATION_ATTRIBUTE_ID],
                    note="按官方长度档补齐未满足条件。",
                ), delta)

        rich_conditions = [
            c for c in conditions
            if "rich" in str(c.get("key") or "").lower()
            or "富" in str(c.get("description") or "")
        ]
        missing_rich = [c for c in rich_conditions if not c.get("fulfilled") and _cost(c) > 0]
        if missing_rich and cursor < 100.0:
            cost = sum(_cost(c) for c in missing_rich)
            delta = _tier_delta(cursor, cost, weight)
            cursor = min(100.0, cursor + cost)
            if delta > 0:
                push(_gap(
                    module="text",
                    code="text.rich_content",
                    label="补富文本描述",
                    current=0,
                    target=1,
                    patch={"has_rich_content": True},
                    action={
                        "type": "rich_text_builder",
                        "label": spec.ACTION_LABELS["rich_text_builder"],
                        "params": {"attributeId": spec.RICH_CONTENT_ATTRIBUTE_ID, "blocks": 3},
                    },
                    attributes=[spec.RICH_CONTENT_ATTRIBUTE_ID],
                    note="富文本 +12.5；描述已满 25 分时不叠加（封顶 25）。",
                ), delta)
    else:
        if desc_len < spec.DESCRIPTION_MIN_CHARS:
            add_formula(_gap(
                module="text",
                code="text.description_min",
                label=f"描述补到 {spec.DESCRIPTION_MIN_CHARS} 字以上（当前 {desc_len} 字）",
                current=desc_len,
                target=spec.DESCRIPTION_MIN_CHARS,
                patch={"description_len": spec.DESCRIPTION_MIN_CHARS},
                action={
                    "type": "ai_write_description",
                    "label": spec.ACTION_LABELS["ai_write_description"],
                    "params": {"attributeId": spec.ANNOTATION_ATTRIBUTE_ID,
                               "minChars": spec.DESCRIPTION_MIN_CHARS, "targetChars": 300},
                },
                attributes=[spec.ANNOTATION_ATTRIBUTE_ID],
                note="101–500 字且无富文本即为满档 25 分。",
            ))
        elif not annotation_filled:
            add_formula(_gap(
                module="text",
                code="text.annotation",
                label="简介属性（4191）为空",
                current=None,
                target=None,
                patch={},
                action={
                    "type": "attribute_suggest",
                    "label": spec.ACTION_LABELS["attribute_suggest"],
                    "params": {"attributeId": spec.ANNOTATION_ATTRIBUTE_ID, "name": "简介"},
                },
                attributes=[spec.ANNOTATION_ATTRIBUTE_ID],
                note="描述分已由正文/富文本获得，补 4191 不额外加分（官方口径按“或”计）。",
            ))

        if not has_rich:
            add_formula(_gap(
                module="text",
                code="text.rich_content",
                label="补富文本描述",
                current=0,
                target=1,
                patch={"has_rich_content": True},
                action={
                    "type": "rich_text_builder",
                    "label": spec.ACTION_LABELS["rich_text_builder"],
                    "params": {"attributeId": spec.RICH_CONTENT_ATTRIBUTE_ID, "blocks": 3},
                },
                attributes=[spec.RICH_CONTENT_ATTRIBUTE_ID],
                note="富文本 +12.5；描述已满 25 分时不叠加（封顶 25）。",
            ))

    # ------------------------------------------------------------ other_attributes
    if "other_attributes" in official:
        module = official["other_attributes"]
        weight = float(module.get("weight") or spec.MODULE_MAX_POINTS["other_attributes"])
        rating = _rating(module)
        conditions = [c for c in (module.get("conditions") or []) if isinstance(c, dict)]
        improve = [a for a in (module.get("improveAttributes") or []) if isinstance(a, dict)]
        cursor = rating if rating is not None else 0.0

        for condition in conditions:
            if condition.get("fulfilled") or _cost(condition) <= 0 or cursor >= 100.0:
                continue
            cost = _cost(condition)
            delta = _tier_delta(cursor, cost, weight)
            cursor = min(100.0, cursor + cost)
            if delta <= 0:
                continue
            key = str(condition.get("key") or "")
            label = str(condition.get("description") or key)
            push(_gap(
                module="other_attributes",
                code=f"other_attributes.{key}",
                label=f"补填属性档位：{label}",
                current=None,
                target=label,
                patch={},
                action={
                    "type": "attribute_suggest",
                    "label": spec.ACTION_LABELS["attribute_suggest"],
                    "params": {"attributeId": None, "tier": key,
                               "candidates": [a.get("id") for a in improve][:20]},
                },
                attributes=[a.get("id") for a in improve if a.get("id") is not None][:20],
                note="按官方属性档位补齐未满足条件。",
            ), delta)
    else:
        total = int(attrs_evidence.get("required_total") or 0)
        filled = int(attrs_evidence.get("required_filled") or 0)
        missing = list(attrs_evidence.get("missing") or [])

        if total <= 0:
            push(_gap(
                module="other_attributes",
                code="other_attributes.unknown",
                label="未拿到属性清单，无法计算占比",
                current=None,
                target=None,
                patch={},
                action={"type": "manual_review", "label": spec.ACTION_LABELS["manual_review"],
                        "params": {}},
                auto=False,
                blocked="商品属性接口未返回 attributes，属性占比无法计算。",
            ))
        else:
            planned = min(filled, total)
            for entry in missing[:40]:
                planned = min(total, planned + 1)
                attribute_id = entry.get("id")
                name = entry.get("name") or str(attribute_id)
                needs_dictionary = bool(entry.get("dictionary")) and not entry.get("dictionaryHit")
                add_formula(_gap(
                    module="other_attributes",
                    code=f"other_attributes.{attribute_id}",
                    label=f"补填属性：{name}",
                    current=entry.get("value") or None,
                    target=name,
                    patch={"attributes_filled": planned},
                    action={
                        "type": "attribute_suggest",
                        "label": spec.ACTION_LABELS["attribute_suggest"],
                        "params": {"attributeId": attribute_id, "name": name,
                                   "needsDictionary": needs_dictionary,
                                   "hasValue": bool(entry.get("hasValue"))},
                    },
                    attributes=[attribute_id] if attribute_id is not None else [],
                    auto=True,
                    note=("该属性有值但未命中官方字典，需先选定字典值。" if needs_dictionary
                          else None),
                ))
            if not missing and filled < total:
                add_formula(_gap(
                    module="other_attributes",
                    code="other_attributes.fill",
                    label=f"还有 {total - filled} 项属性未填（清单未给出具体属性）",
                    current=filled,
                    target=total,
                    patch={"attributes_filled": total},
                    action={"type": "attribute_suggest",
                            "label": spec.ACTION_LABELS["attribute_suggest"],
                            "params": {"attributeId": None}},
                    note="官方 improve_attributes 未给出具体项，按列表补填后再核对。",
                ))

    return gaps


def patch_for_codes(gaps: Iterable[Gap], codes: Iterable[str]) -> dict[str, Any]:
    """把若干缺口 code 合成一个状态补丁（供 engine.what_if 重算）。"""
    wanted = {str(code) for code in (codes or [])}
    return engine.merge_patches(
        gap.get("statePatch") or {} for gap in (gaps or []) if gap.get("code") in wanted
    )
