"""ERP 商品数据 → 评分证据（纯函数，输入输出都是 dict）。

字段口径与既有服务保持一致：

* 图片：``primary_image / images / color_image / media_files / photos``（与
  ``content_optimizer.service._product_images`` 同源同序），只取 http(s) 去重；
* 视频：属性 ``21841 / 21845`` 有值，或 info 里出现视频链接字段；
* 文本：``description`` 去标签后的纯文本长度、富文本属性 ``11254``、简介属性 ``4191``；
* 属性：官方 ``other_attributes`` 分组的 ``improve_attributes`` 逐项核对商品现值，
  区分“有值”与“字典命中（dictionary_value_id > 0）”。

这里只产证据，不产分数：分数永远来自 ``normalize``（官方 groups）或 ``engine``（官方公式）。
"""
from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from html import unescape
from typing import Any

from .. import rating as rating_module
from . import spec

_IMAGE_KEYS = ("primary_image", "images", "color_image", "media_files", "photos")
_VIDEO_INFO_KEYS = ("video", "videos", "video_url", "video_urls", "video_cover")
_TAG_RE = re.compile(r"<[^>]{0,500}>")
_WS_RE = re.compile(r"\s+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _positive(value: Any) -> int:
    return rating_module.positive_id(value)


def _image_urls(info: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    candidates: list[Any] = []
    for key in _IMAGE_KEYS:
        value = info.get(key) or []
        candidates.extend(value if isinstance(value, list) else [value])
    for row in candidates:
        if isinstance(row, dict):
            value = row.get("url") or row.get("file_name") or row.get("src")
        else:
            value = row
        if isinstance(value, str) and value.startswith(("http://", "https://")) and value not in urls:
            urls.append(value)
    return urls


def _attribute_map(attrs: Any) -> dict[int, list[dict[str, Any]]]:
    """``[{id|attribute_id, values:[{value, dictionary_value_id}]}]`` → ``{id: values}``。"""
    mapping: dict[int, list[dict[str, Any]]] = {}
    for row in attrs if isinstance(attrs, list) else []:
        if not isinstance(row, dict):
            continue
        attribute_id = _positive(row.get("id") or row.get("attribute_id"))
        if not attribute_id:
            continue
        raw_values = row.get("values")
        values: list[dict[str, Any]] = []
        if isinstance(raw_values, list):
            for entry in raw_values:
                if not isinstance(entry, dict):
                    continue
                dictionary_id = _positive(entry.get("dictionary_value_id"))
                text = str(entry.get("value") or "").strip()
                if dictionary_id or text:
                    values.append({"dictionary_value_id": dictionary_id, "value": text})
        elif row.get("value") not in (None, ""):
            values.append({"dictionary_value_id": _positive(row.get("dictionary_value_id")),
                           "value": str(row.get("value")).strip()})
        if values:
            mapping.setdefault(attribute_id, []).extend(values)
    return mapping


def _plain_text(payload: Any) -> str:
    if isinstance(payload, dict):
        raw = payload.get("result") or payload.get("text") or payload.get("description") or ""
    else:
        raw = payload or ""
    if not isinstance(raw, str):
        return ""
    text = unescape(_TAG_RE.sub(" ", raw))
    return _WS_RE.sub(" ", text).strip()


def _has_value(mapping: dict[int, list[dict[str, Any]]], attribute_id: int) -> bool:
    return any(str(value.get("value") or "").strip() or value.get("dictionary_value_id")
               for value in mapping.get(attribute_id) or [])


def _dictionary_hit(mapping: dict[int, list[dict[str, Any]]], attribute_id: int) -> bool:
    return any(value.get("dictionary_value_id") for value in mapping.get(attribute_id) or [])


def _has_video(info: dict[str, Any], mapping: dict[int, list[dict[str, Any]]]) -> bool:
    for attribute_id in spec.VIDEO_ATTRIBUTE_IDS:
        if _has_value(mapping, attribute_id):
            return True
    for key in _VIDEO_INFO_KEYS:
        value = info.get(key)
        if isinstance(value, list) and any(value):
            return True
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, dict) and value:
            return True
    return False


def _capabilities() -> tuple[dict[str, Any], dict[str, str]]:
    """本机补图/补视频能力（与 router._probe_local_capabilities 同口径）。"""
    states: dict[str, Any] = {}
    details: dict[str, str] = {}
    try:
        from ....capabilities.image_generation.port import image_generation_port
        health = image_generation_port.probe()
        states["image_generation"], details["image_generation"] = health.state, health.detail or ""
    except Exception as exc:  # pragma: no cover - 依赖缺失路径
        states["image_generation"], details["image_generation"] = "unavailable", f"{type(exc).__name__}: {exc}"
    ffmpeg = shutil.which("ffmpeg")
    states["video"] = "ready" if ffmpeg else "unavailable"
    details["video"] = ffmpeg or "未找到 ffmpeg 可执行文件。"
    return states, details


def build_snapshot(item: dict[str, Any], product_data: dict[str, Any] | None = None,
                   attr_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """组装评分证据快照；缺数据就标缺，不做任何补零式猜测。"""
    item = item or {}
    product_data = product_data or {}
    info = product_data.get("info") if isinstance(product_data.get("info"), dict) else {}
    attrs = product_data.get("attrs")
    if not isinstance(attrs, list):
        attrs = info.get("attributes")
    mapping = _attribute_map(attrs)

    urls = _image_urls(info)
    if not urls and isinstance(item.get("image"), str) and item["image"].startswith(("http://", "https://")):
        urls = [item["image"]]

    description_text = _plain_text(product_data.get("description") or info.get("description"))
    annotation_filled = (_has_value(mapping, spec.ANNOTATION_ATTRIBUTE_ID)
                         if spec.ANNOTATION_ATTRIBUTE_ID in mapping else bool(description_text))
    has_rich = (_has_value(mapping, spec.RICH_CONTENT_ATTRIBUTE_ID)
                or bool(info.get("rich_content") or info.get("rich-content")))

    group = rating_module.get_group(attr_payload or {}, "other_attributes") or {}
    percentile = rating_module._percent(group.get("rating"))
    improve_rows = [row for row in (group.get("improve_attributes") or []) if isinstance(row, dict)]
    improve_total = len(improve_rows)

    missing: list[dict[str, Any]] = []
    for row in improve_rows:
        attribute_id = _positive(row.get("id") or row.get("attribute_id"))
        if not attribute_id:
            continue
        has_value = _has_value(mapping, attribute_id)
        if has_value and (percentile is None or percentile < 100):
            # 有值也仍然出现在 improve 列表里：多半是字典值未命中，交给缺口标注。
            missing.append({"id": attribute_id, "name": str(row.get("name") or attribute_id),
                            "hasValue": True, "dictionary": True,
                            "dictionaryHit": _dictionary_hit(mapping, attribute_id),
                            "value": (mapping.get(attribute_id) or [{}])[0].get("value")})
            continue
        if not has_value:
            missing.append({"id": attribute_id, "name": str(row.get("name") or attribute_id),
                            "hasValue": False, "dictionary": False, "dictionaryHit": False,
                            "value": None})

    if percentile is None:
        attributes = {
            "required_total": 0,
            "required_filled": 0,
            "ratio_source": "unknown",
            "missing": missing,
            "improve_total": improve_total,
        }
    else:
        filled = max(0, min(100, int(round(percentile))))
        attributes = {
            "required_total": 100,
            "required_filled": filled,
            "ratio_source": "official-percent",
            "missing": missing,
            "improve_total": improve_total,
            "percentile": round(float(percentile), 2),
        }

    capabilities, capability_details = _capabilities()
    listed_sku = str(item.get("ozonProductId") or item.get("productId") or "").strip()
    sku = rating_module.primary_sku(info, listed_sku) or _positive(listed_sku)

    return {
        "sku": sku,
        "itemId": item.get("id"),
        "offerId": item.get("ozonOfferId") or item.get("offerId") or "",
        "title": item.get("title") or info.get("name") or "",
        "image": urls[0] if urls else (item.get("image") or ""),
        "fetchedAt": _now(),
        "official": attr_payload or {},
        "media": {"image_count": len(urls), "image_urls": urls,
                  "has_video": _has_video(info, mapping)},
        "text": {"description_len": len(description_text),
                 "has_rich_content": has_rich,
                 "annotation_filled": annotation_filled,
                 "description_present": bool(description_text)},
        "attributes": attributes,
        "capabilities": capabilities,
        "capabilityDetails": capability_details,
    }
