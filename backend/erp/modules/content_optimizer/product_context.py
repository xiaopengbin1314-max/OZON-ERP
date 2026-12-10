"""Bounded product-context request and structured output for the optimizer."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from . import attributes


def _rich_text(rows: list[dict[str, Any]]) -> list[str]:
    """Bounded existing rich copy for context only; never a verified measurement."""
    result = []
    for row in rows:
        if not isinstance(row, dict) or attributes.positive_id(row.get("id")) != 11254:
            continue
        for value in (row.get("values") or [])[:1]:
            raw = value.get("value") if isinstance(value, dict) else None
            if not isinstance(raw, str) or len(raw) > 100_000:
                continue
            try:
                decoded = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            stack, visited = [decoded], 0
            while stack and visited < 600 and len(result) < 20:
                entry = stack.pop()
                visited += 1
                if isinstance(entry, dict):
                    stack.extend(reversed([v for v in entry.values() if isinstance(v, (list, dict))][:35]))
                    for key in ("content", "title", "text"):
                        v = entry.get(key)
                        if isinstance(v, str) and v.strip() and not re.search(r"[<>]|https?://", v, re.I):
                            result.append(v[:500])
                elif isinstance(entry, list):
                    stack.extend(reversed(entry[:40]))
    return list(dict.fromkeys(result))[:20]


_DIMENSION_NAME = re.compile(r"вес|длин|ширин|высот|диаметр|объ[её]м|габарит|размер", re.I)
_PACKAGING_NAME = re.compile(r"упаковк|пакет|короб", re.I)


def _dimensions(data: dict[str, Any]) -> list[dict[str, Any]]:
    """后台已录入的尺寸/重量：直接喂给模型，别让它靠图片比例去猜。"""
    rows = data.get("attrs") or []
    found: list[dict[str, Any]] = []
    for row in rows[:200]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")[:120]
        if not name or not _DIMENSION_NAME.search(name):
            continue
        aid = attributes.positive_id(row.get("id") or row.get("attribute_id"))
        raw = [v.get("value") for v in (row.get("values") or []) if isinstance(v, dict)]
        values = [str(v)[:60] for v in (raw or [row.get("value")]) if attributes.valid_fact(v)]
        if not values:
            continue
        found.append({
            "id": aid, "name": name, "values": values[:2],
            "packaging": bool(_PACKAGING_NAME.search(name)),
        })
    for line in attributes._recorded_dimension_lines(data):
        label, _, value = line.partition(":")
        found.append({"id": 0, "name": label.strip(), "values": [value.strip()], "packaging": False})
    return found[:16]


def request(data: dict[str, Any], source: dict[str, Any], rating: dict[str, Any],
            flags: dict[str, bool], outputs: dict[str, Any], images: list[str]) -> dict[str, Any]:
    snapshot = data["attr_info"]
    _, offer, category, type_id = attributes.identity(snapshot)
    facts = []
    for row in data["attrs"][:200]:
        if not isinstance(row, dict):
            continue
        aid = attributes.positive_id(row.get("id") or row.get("attribute_id"))
        if not aid or aid in {4191, 4195, 11254, 21841, 21845, 9048}:
            continue
        vals = [v.get("value") for v in (row.get("values") or []) if isinstance(v, dict)]
        values = [v[:160] for v in (vals or [row.get("value")]) if attributes.valid_fact(v)]
        if values:
            facts.append({"id": aid, "name": str(row.get("name") or "")[:120], "values": values[:4]})
    groups = rating.get("groups")
    gaps = []
    for group in groups[:8] if isinstance(groups, list) else []:
        if not isinstance(group, dict):
            continue
        raw = group.get("improve_attributes")
        gaps.append({"key": str(group.get("key") or "")[:60], "rating": group.get("rating"),
                     "improve_at_least": group.get("improve_at_least"), "improve_attributes": [
                         {"id": attributes.positive_id(r.get("id")), "name": str(r.get("name") or "")[:120]}
                         for r in (raw[:40] if isinstance(raw, list) else []) if isinstance(r, dict)]})
    return {"product_info": {"offer_id": offer, "category_id": category, "type_id": type_id,
                             "image_count": len(images), "sku": str(rating.get("sku") or ""),
                             "dimensions": _dimensions(data)},
            "sources": {key: text[:8000] for key, text in attributes.source_texts(data, source).items()},
            "known_facts": facts[:120],
            "reference_only": {"existing_rich_text": _rich_text(data["attrs"])}, "rating_groups": gaps, "optimize_flags": flags,
            "outputs": outputs, "pending_attributes": []}


def parse(raw: str) -> dict[str, Any]:
    if not isinstance(raw, str) or len(raw) > 24000:
        raise ValueError("AI 商品优化回复过长或格式有误")
    text = raw.strip()
    if text.startswith("```") and text.endswith("```") and "\n" in text:
        text = text.split("\n", 1)[1][:-3].strip()
    try:
        result = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError("AI 商品优化未返回有效 JSON") from exc
    if not isinstance(result, dict):
        raise ValueError("AI 商品优化未返回 JSON 对象")
    return result


def copy_text(value: Any, *, minimum: int, maximum: int, single_line: bool = False) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= maximum or re.search(r"[<>\x00]|https?://", value, re.I):
        return None
    text = " ".join(value.split()) if single_line else value.strip()
    if not re.search(r"[А-Яа-яЁё]", text) or len(re.sub(r"\s+", "", text)) < minimum:
        return None
    return text


def configured(value: dict[str, Any] | None) -> bool:
    return bool(value and value.get("enabled") and value.get("has_key") and value.get("model"))


def vision_images(images: list[str]) -> list[str]:
    result = []
    for url in images:
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
            if (parts.scheme == "https" and parts.port in (None, 443) and not parts.username and not parts.password
                    and not parts.query and not parts.fragment and len(url) <= 1000
                    and host.endswith((".ozone.ru", ".ozon.ru", ".ozonusercontent.com", ".ozonstatic.cn"))
                    and re.search(r"\.(?:jpe?g|png|webp)$", parts.path, re.I)):
                result.append(url)
        except ValueError:
            continue
        if len(result) == 4:
            break
    return result


def rich_blocks(value: Any) -> list[dict[str, str]]:
    blocks = []
    for row in value[:5] if isinstance(value, list) else []:
        if not isinstance(row, dict):
            continue
        title = copy_text(row.get("title"), minimum=1, maximum=120, single_line=True)
        text = copy_text(row.get("text"), minimum=12, maximum=2000)
        if title and text:
            blocks.append({"title": title, "text": text})
    return blocks if len(blocks) >= 2 else []
