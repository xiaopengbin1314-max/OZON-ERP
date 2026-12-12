"""采集商品归一化、富内容与非破坏式合并工具。

从旧 product_routes.py 的辅助函数提取。新 catalog service 和未来 publish
模块共用这里的规范化结果，避免采集、编辑、发布三套 SKU/视频/富内容真相。
"""
from __future__ import annotations

import html
import json
import re
from typing import Any

from ...shared.platform_sku import ensure_platform_sku_codes


def is_empty_value(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def strip_description_heading(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value)).replace("\r\n", "\n").replace("\r", "\n").strip()
    return re.sub(r"^Описание(?:\s*[:：\-–—]\s*|\s+)(?=\S)", "", text, count=1, flags=re.IGNORECASE).strip()


def normalize_source_category(product_data: dict[str, Any]) -> str:
    platform = str(product_data.get("platform") or "").strip().lower()
    if platform in {"alibaba", "alibaba1688", "1688.com"}:
        platform = "1688"
        product_data["platform"] = platform

    raw_path = (
        product_data.get("categoryPath")
        or product_data.get("category_path")
        or product_data.get("categoryName")
        or product_data.get("category")
        or ""
    )
    if isinstance(raw_path, (list, tuple)):
        segments = [str(value).strip() for value in raw_path if str(value).strip()]
    else:
        segments = [part.strip() for part in re.split(r"[>/、|]+", str(raw_path)) if part.strip()]

    if segments:
        product_data["categoryPath"] = " / ".join(segments)
        product_data["category"] = segments[-1]
    if platform == "1688":
        source_id = product_data.get("sourceCategoryId") or product_data.get("categoryId")
        if source_id not in (None, ""):
            product_data["sourceCategoryId"] = str(source_id).strip()

    return product_data.get("categoryPath") or product_data.get("category") or ""


def clean_marketplace_product(product_data: dict[str, Any]) -> dict[str, Any]:
    """清洗 1688/淘宝/拼多多等扩展采集 payload（旧 _clean_marketplace_product）。"""
    platform = str(product_data.get("platform") or "").strip().lower()
    if platform not in {"1688", "alibaba", "alibaba1688", "taobao", "tmall", "pdd", "jd", "aliexpress", "amazon", "wb"}:
        return product_data

    def clean_text(value: Any) -> str:
        if value is None:
            return ""
        return re.sub(r"\s+", " ", html.unescape(str(value))).strip()

    def number(value: Any, integer: bool = False):
        match = re.search(r"-?\d+(?:[.,]\d+)?", str(value or "").replace(" ", ""))
        if not match:
            return 0
        parsed = float(match.group(0).replace(",", "."))
        return int(parsed) if integer else parsed

    product_data["title"] = clean_text(product_data.get("title") or product_data.get("name"))
    product_data["description"] = clean_text(re.sub(r"<[^>]+>", " ", str(product_data.get("description") or "")))
    product_data["currency"] = clean_text(product_data.get("currency") or "CNY").upper()
    product_data["currencyCode"] = product_data["currency"]

    images = product_data.get("images") or []
    if isinstance(images, str):
        images = [part.strip() for part in re.split(r"[\r\n,]+", images) if part.strip()]
    product_data["images"] = list(dict.fromkeys(str(url).strip() for url in images if str(url).strip().startswith(("http://", "https://"))))
    if not product_data["images"] and product_data.get("mainImage"):
        main_image = str(product_data["mainImage"]).strip()
        if main_image.startswith(("http://", "https://")):
            product_data["images"] = [main_image]

    attributes = product_data.get("attributes") or []
    if isinstance(attributes, dict):
        attributes = [{"name": key, "value": value} for key, value in attributes.items()]
    clean_attrs = []
    for attr in attributes if isinstance(attributes, list) else []:
        if not isinstance(attr, dict):
            continue
        value = attr.get("value")
        if value is None or clean_text(value) == "":
            continue
        item = dict(attr)
        if item.get("name") is not None:
            item["name"] = clean_text(item["name"])
        item["value"] = clean_text(value)
        clean_attrs.append(item)
    product_data["attributes"] = clean_attrs

    raw_skus = product_data.get("skus") or product_data.get("skuList") or product_data.get("variants") or []
    clean_skus = []
    for raw in raw_skus if isinstance(raw_skus, list) else []:
        if not isinstance(raw, dict):
            raw = {"title": clean_text(raw)}
        sku = dict(raw)
        source_price = number(sku.get("sourcePrice") or sku.get("price"))
        sku_code = clean_text(sku.get("skuCode") or sku.get("offerId") or sku.get("offer_id") or sku.get("sku"))
        sku["skuCode"] = sku_code
        sku["offerId"] = clean_text(sku.get("offerId") or sku.get("offer_id") or sku_code)
        sku["sourcePrice"] = source_price
        sku["price"] = number(sku.get("price"))
        sku["stock"] = max(0, number(sku.get("stock"), integer=True))
        sku["title"] = clean_text(sku.get("title") or sku.get("name"))
        sku["combo"] = sku.get("combo") if isinstance(sku.get("combo"), dict) else {}
        sku_images = sku.get("images") or []
        if isinstance(sku_images, str):
            sku_images = [sku_images]
        sku["images"] = list(dict.fromkeys(str(url).strip() for url in sku_images if str(url).strip().startswith(("http://", "https://"))))
        clean_skus.append(sku)
    product_data["skus"] = clean_skus
    ensure_platform_sku_codes(product_data)
    clean_skus = product_data["skus"]
    product_data["skuList"] = json.loads(json.dumps(clean_skus, ensure_ascii=False))
    product_data["variants"] = json.loads(json.dumps(clean_skus, ensure_ascii=False))

    prices = [sku["sourcePrice"] for sku in clean_skus if sku.get("sourcePrice", 0) > 0]
    product_data["sourcePrice"] = min(prices) if prices else number(product_data.get("sourcePrice") or product_data.get("price"))
    product_data["price"] = number(product_data.get("price"))
    product_data["sourceId"] = clean_text(product_data.get("sourceId") or product_data.get("productId") or product_data.get("sku"))
    product_data["sourceName"] = clean_text(product_data.get("sourceName") or ("1688分销" if platform in {"1688", "alibaba", "alibaba1688"} else platform))
    product_data["_cleaned"] = False
    return product_data


def positive_number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def normalize_collected_images(product_data: dict[str, Any]) -> dict[str, Any]:
    """保留完整图片集，避免视频封面混入主图。"""
    def normalize_urls(values: Any) -> list[str]:
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            return []
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in values:
            if isinstance(raw, dict):
                raw = raw.get("url") or raw.get("src") or raw.get("image") or ""
            url = str(raw or "").strip()
            if not url or not url.startswith(("http://", "https://")):
                continue
            if re.search(r"/s3/video-|/video/", url, flags=re.IGNORECASE):
                continue
            if url not in seen:
                seen.add(url)
                normalized.append(url)
        return normalized

    product_images = normalize_urls(product_data.get("images"))
    product_data["images"] = product_images
    skus = product_data.get("skus")
    if isinstance(skus, list) and len(skus) == 1 and isinstance(skus[0], dict):
        sku = skus[0]
        sku_images = normalize_urls(sku.get("images"))
        sku["images"] = sku_images + [url for url in product_images if url not in sku_images]
        if sku["images"]:
            sku["coverImage"] = sku.get("coverImage") or sku.get("cover_image") or sku["images"][0]
    return product_data


def normalize_collected_dimensions(product_data: dict[str, Any]) -> dict[str, Any]:
    """持久化包裹尺寸统一为 mm，并修复历史重复换算。"""
    dimensions = product_data.get("dimensions") if isinstance(product_data.get("dimensions"), dict) else {}
    skus = product_data.get("skus") if isinstance(product_data.get("skus"), list) else product_data.get("skuList")
    first_sku = next((row for row in (skus or []) if isinstance(row, dict)), {})
    aliases = {"length": ("length", "depth"), "width": ("width",), "height": ("height",)}
    name_tokens = {
        "length": ("长度", "长", "длина", "length"),
        "width": ("宽度", "宽", "ширина", "width"),
        "height": ("高度", "高", "высота", "height"),
    }

    def attribute_mm(field: str) -> float:
        for attr in product_data.get("attributes") or []:
            if not isinstance(attr, dict):
                continue
            name = str(attr.get("name") or "").lower()
            if not any(token in name for token in name_tokens[field]):
                continue
            raw_value = attr.get("value")
            if is_empty_value(raw_value):
                raw_value = attr.get("sourceValue") or attr.get("source_value")
            number_match = re.search(r"\d+(?:[.,]\d+)?", str(raw_value or ""))
            if not number_match:
                continue
            number = float(number_match.group(0).replace(",", "."))
            unit_text = f"{name} {str(raw_value).lower()}"
            if any(unit in unit_text for unit in ("毫米", "mm", "мм")):
                return number
            if any(unit in unit_text for unit in ("厘米", "公分", "cm", "см")):
                return number * 10
            if "米" in unit_text or re.search(r"(^|\W)м($|\W)", unit_text):
                return number * 1000
        return 0

    for field, field_aliases in aliases.items():
        value = positive_number(product_data.get(field))
        if not value:
            value = next((positive_number(dimensions.get(alias)) for alias in field_aliases if positive_number(dimensions.get(alias))), 0)
        sku_value = next((positive_number(first_sku.get(alias)) for alias in field_aliases if positive_number(first_sku.get(alias))), 0)
        attr_value = attribute_mm(field)
        if value > 3000 and 0 < sku_value <= 3000:
            value = sku_value
        elif value > 3000 and 0 < attr_value <= 3000:
            value = attr_value
        if value:
            normalized = int(value) if value.is_integer() else value
            product_data[field] = normalized
            if dimensions:
                dimension_key = "depth" if field == "length" and "depth" in dimensions else field
                dimensions[dimension_key] = normalized
    if dimensions:
        product_data["dimensions"] = dimensions
    return product_data


OZON_VIDEO_ATTRIBUTE_IDS = {"21845": "cover", "21841": "description"}
OZON_UNUSED_VIDEO_ATTRIBUTE_IDS = {"21837", "22273"}


def normalize_product_video_fields(product_data: dict[str, Any]) -> dict[str, Any]:
    attrs = product_data.get("attributes") if isinstance(product_data.get("attributes"), list) else []
    values_by_kind: dict[str, list[str]] = {}

    def text_values(attr: dict[str, Any]) -> list[str]:
        values: list[str] = []
        nested = attr.get("values") if isinstance(attr.get("values"), list) else []
        for item in nested:
            value = item.get("value") or item.get("url") or item.get("src") if isinstance(item, dict) else item
            if value is not None and str(value).strip():
                values.append(str(value).strip())
        scalar = attr.get("sourceValue") or attr.get("value")
        if scalar is not None and str(scalar).strip():
            values.extend(part.strip() for part in re.split(r"[\r\n;；]+", str(scalar)) if part.strip())
        return list(dict.fromkeys(values))

    for attr in attrs:
        if not isinstance(attr, dict):
            continue
        attr_id = str(attr.get("id") or attr.get("attrId") or attr.get("attribute_id") or "")
        kind = OZON_VIDEO_ATTRIBUTE_IDS.get(attr_id)
        if kind:
            values_by_kind[kind] = text_values(attr)

    product_data["attributes"] = [
        attr for attr in attrs
        if str(attr.get("id") or attr.get("attrId") or attr.get("attribute_id") or "") not in OZON_UNUSED_VIDEO_ATTRIBUTE_IDS
    ]

    def video_url(value: Any) -> str:
        if isinstance(value, dict):
            value = value.get("url") or value.get("src") or value.get("video_url") or value.get("videoUrl")
        text = str(value or "").strip()
        return text if text.startswith(("http://", "https://", "/api/")) else ""

    has_dedicated_fields = "coverVideoUrl" in product_data or "videoList" in product_data
    existing_videos = list(dict.fromkeys(value for value in (video_url(v) for v in (product_data.get("videos") or [])) if value))
    explicit_cover = next(iter(values_by_kind.get("cover") or []), "")
    cover = str(product_data.get("coverVideoUrl") or explicit_cover or "").strip()
    explicit_description = [value for value in (video_url(v) for v in (values_by_kind.get("description") or [])) if value]
    if has_dedicated_fields:
        description_videos = [video_url(value) for value in (product_data.get("videoList") or [])]
    elif values_by_kind.get("cover") is not None or values_by_kind.get("description") is not None:
        description_videos = explicit_description + [value for value in existing_videos if value != cover]
    else:
        cover = cover or (existing_videos[0] if existing_videos else "")
        description_videos = [video_url(value) for value in (product_data.get("videoList") or existing_videos[1:])]
    description_videos = list(dict.fromkeys(value for value in description_videos if value and value != cover))[:5]
    product_data["coverVideoUrl"] = cover
    product_data["videoList"] = description_videos
    product_data["videos"] = list(dict.fromkeys(([cover] if cover else []) + description_videos))
    product_data["attributes"] = [
        attr for attr in product_data["attributes"]
        if str(attr.get("id") or attr.get("attrId") or attr.get("attribute_id") or "")
        not in set(OZON_VIDEO_ATTRIBUTE_IDS) | OZON_UNUSED_VIDEO_ATTRIBUTE_IDS
    ]
    if cover:
        product_data["attributes"].append({"id": 21845, "name": "视频封面", "values": [{"value": cover}]})
    if description_videos:
        product_data["attributes"].append({"id": 21841, "name": "产品描述视频", "values": [{"value": value} for value in description_videos]})
    return product_data


def item_key(item: Any, fields: list[str]) -> str:
    if isinstance(item, dict):
        for field in fields:
            value = item.get(field)
            if value is not None and str(value).strip() != "":
                return f"{field}:{str(value).strip().lower()}"
        return ""
    if item is not None and str(item).strip() != "":
        return f"value:{str(item).strip().lower()}"
    return ""


def merge_dict_keep_existing(existing: Any, incoming: Any, replace: bool = False):
    if not isinstance(existing, dict): return incoming
    if not isinstance(incoming, dict): return existing
    merged = dict(existing)
    for key, value in incoming.items():
        if replace:
            if not is_empty_value(value): merged[key] = value
        elif is_empty_value(merged.get(key)) and not is_empty_value(value):
            merged[key] = value
    return merged


def merge_unique_list(existing: Any, incoming: Any, key_fields: list[str] | None = None, replace: bool = False):
    if not isinstance(existing, list): existing = [] if is_empty_value(existing) else [existing]
    if not isinstance(incoming, list): incoming = [] if is_empty_value(incoming) else [incoming]
    if replace and incoming: return incoming
    merged = list(existing); key_fields = key_fields or []; index = {}
    for idx, item in enumerate(merged):
        key = item_key(item, key_fields)
        if key: index[key] = idx
    for item in incoming:
        if is_empty_value(item): continue
        key = item_key(item, key_fields)
        if key and key in index:
            idx = index[key]
            if isinstance(merged[idx], dict) and isinstance(item, dict): merged[idx] = merge_dict_keep_existing(merged[idx], item)
            continue
        if item not in merged:
            if key: index[key] = len(merged)
            merged.append(item)
    return merged


def merge_sku_attrs(existing: Any, incoming: Any, replace: bool = False):
    merged = merge_unique_list(existing, incoming, ["attrId", "id", "name"], replace=replace)
    for attr in merged:
        if not isinstance(attr, dict): continue
        if isinstance(attr.get("values"), list): attr["values"] = merge_unique_list([], attr["values"])
        value_ids = attr.get("valueIds") or attr.get("value_ids")
        if isinstance(value_ids, list): attr["valueIds"] = merge_unique_list([], value_ids)
    return merged


def merge_product_field(key: str, existing_value: Any, incoming_value: Any, force_replace: bool = False):
    if is_empty_value(incoming_value): return existing_value
    if force_replace or is_empty_value(existing_value): return incoming_value
    if key in {"images", "detailImages", "videos", "videoList"}: return merge_unique_list(existing_value, incoming_value)
    if key == "sourceLinks": return merge_unique_list(existing_value, incoming_value, ["url", "remark"])
    if key == "attributes": return merge_unique_list(existing_value, incoming_value, ["id", "attrId", "attribute_id", "name"])
    if key == "skuAttrs": return merge_sku_attrs(existing_value, incoming_value)
    if key in {"skus", "variants", "skuList", "rows"}: return merge_unique_list(existing_value, incoming_value, ["offerId", "offer_id", "skuCode", "sku", "id", "title"])
    if isinstance(existing_value, dict) and isinstance(incoming_value, dict): return merge_dict_keep_existing(existing_value, incoming_value)
    if isinstance(existing_value, list) or isinstance(incoming_value, list): return merge_unique_list(existing_value, incoming_value)
    return existing_value


def merge_scanner_skus(existing_value: Any, incoming_value: Any):
    existing = existing_value if isinstance(existing_value, list) else []
    incoming = incoming_value if isinstance(incoming_value, list) else []
    def source_identity(item):
        if not isinstance(item, dict): return ""
        return str(item.get("sourceSku") or item.get("source_sku") or item.get("sourceId") or item.get("sku") or item.get("id") or "").strip()
    by_source = {source_identity(item): item for item in existing if source_identity(item)}
    managed = {"skuCode", "offerId", "offer_id", "price", "oldPrice", "stock", "weight", "length", "width", "height", "barcode", "custom_barcode"}
    refreshed = []
    for raw in incoming:
        if not isinstance(raw, dict): continue
        item = dict(raw); source_sku = source_identity(item)
        if source_sku: item["sourceSku"] = source_sku
        saved = by_source.get(source_sku)
        if saved:
            for field in managed:
                if not is_empty_value(saved.get(field)): item[field] = saved[field]
        refreshed.append(item)
    return refreshed


def is_rich_content_attr(attr: Any) -> bool:
    if not isinstance(attr, dict): return False
    attr_id = attr.get("id") or attr.get("attrId") or attr.get("attribute_id")
    if str(attr_id or "") == "11254": return True
    name = str(attr.get("name") or "").lower(); compact = name.replace(" ", "").replace("-", "").replace("_", "")
    if "richcontent" in compact or ("json" in name and "rich" in name) or ("json" in name and "富内容" in name) or ("json" in name and "контент" in name): return True
    return any(token in name for token in ("json富内容", "rich-контент", "rich content", "rich-content"))


def sanitize_rich_content(value: Any):
    if not isinstance(value, dict) or not isinstance(value.get("content"), list): return value
    try: cleaned = json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError): return value
    def clean_format(fmt):
        if not isinstance(fmt, dict): return None
        if isinstance(fmt.get("items"), list): fmt["items"] = [item for item in fmt["items"] if not (isinstance(item, dict) and str(item.get("content") or "").strip().lower() == "описание")]
        if isinstance(fmt.get("content"), list): fmt["content"] = [item for item in fmt["content"] if str(item or "").strip().lower() != "описание"]
        has_items = isinstance(fmt.get("items"), list) and any(isinstance(item, dict) and (item.get("type") == "br" or str(item.get("content") or "").strip()) for item in fmt["items"])
        has_content = isinstance(fmt.get("content"), list) and any(str(item or "").strip() for item in fmt["content"])
        return fmt if has_items or has_content else None
    widgets = []
    for widget in cleaned["content"]:
        if not isinstance(widget, dict): continue
        for key in ("title", "text"):
            formatted = clean_format(widget.get(key))
            if formatted: widget[key] = formatted
            else: widget.pop(key, None)
        if isinstance(widget.get("blocks"), list):
            for block in widget["blocks"]:
                if not isinstance(block, dict): continue
                for key in ("title", "text"):
                    formatted = clean_format(block.get(key))
                    if formatted: block[key] = formatted
                    else: block.pop(key, None)
        if widget.get("widgetName") != "raTextBlock" or widget.get("title") or widget.get("text"): widgets.append(widget)
    cleaned["content"] = widgets
    return cleaned


def rich_content_to_json(value: Any) -> str:
    if is_empty_value(value): return ""
    if isinstance(value, str):
        raw = value.strip()
        if not raw or raw == "[object Object]": return ""
        try: parsed = json.loads(raw)
        except (TypeError, ValueError): return ""
        return rich_content_to_json(parsed)
    if isinstance(value, dict):
        if not isinstance(value.get("content"), list):
            for key in ("richContent", "rich_content", "rich-content", "value", "json"):
                if key in value:
                    normalized = rich_content_to_json(value.get(key))
                    if normalized: return normalized
            return ""
        if not value.get("content"): return ""
        value = sanitize_rich_content(value)
        if not value.get("content"): return ""
        value.setdefault("version", 0.3)
    try: return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError): return ""


def sync_rich_content_attribute(product_data: dict[str, Any]) -> None:
    if "rich_content" in product_data and "richContent" not in product_data: product_data["richContent"] = product_data.pop("rich_content")
    attrs = product_data.get("attributes"); rich_attr = ""
    if isinstance(attrs, list):
        for attr in attrs:
            if is_rich_content_attr(attr):
                rich_attr = rich_content_to_json(attr.get("value"))
                if not rich_attr and isinstance(attr.get("values"), list):
                    for item in attr["values"]:
                        if isinstance(item, dict):
                            rich_attr = rich_content_to_json(item.get("value"))
                            if rich_attr: break
                if rich_attr: break
    rich_json = rich_content_to_json(product_data.get("richContent")) or rich_attr
    if not rich_json:
        if "richContent" in product_data or rich_attr: product_data["richContent"] = ""
        return
    product_data["richContent"] = rich_json
    attrs = attrs if isinstance(attrs, list) else []
    attrs = [attr for attr in attrs if not is_rich_content_attr(attr)]
    attrs.append({"id": 11254, "name": "JSON富内容（Rich-контент JSON）", "value": rich_json})
    product_data["attributes"] = attrs


def classify_ozon_content(product_data: dict[str, Any]) -> str:
    if str(product_data.get("platform") or "").lower() != "ozon": return ""
    product_data["description"] = strip_description_heading(product_data.get("description"))
    evidence = product_data.get("contentEvidence") if isinstance(product_data.get("contentEvidence"), dict) else {}
    evidence_mode = str(evidence.get("mode") or "").strip().lower()
    if evidence_mode == "plain_description":
        product_data["richContent"] = ""; product_data["attributes"] = [a for a in (product_data.get("attributes") or []) if not is_rich_content_attr(a)]
        mode = "plain_description" if str(product_data.get("description") or "").strip() else "none"; product_data["contentType"] = mode; return mode
    rich_json = rich_content_to_json(product_data.get("richContent"))
    if rich_json and evidence_mode != "none":
        product_data["richContent"] = rich_json
        product_data["contentType"] = "rich_content"
        # 保留纯文本描述，不强制置空，确保编辑页与上架属性4191完整有效
        return "rich_content"
    product_data["richContent"] = ""; product_data["attributes"] = [a for a in (product_data.get("attributes") or []) if not is_rich_content_attr(a)]
    mode = "plain_description" if str(product_data.get("description") or "").strip() else "none"; product_data["contentType"] = mode; return mode


def normalize_publish_fields(product_data: dict[str, Any]) -> dict[str, Any]:
    attrs = product_data.get("attributes")
    if isinstance(attrs, list):
        normalized = []
        for raw in attrs:
            if not isinstance(raw, dict): continue
            attr = dict(raw)
            if is_empty_value(attr.get("value")):
                source_value = attr.get("sourceValue") or attr.get("source_value")
                if not is_empty_value(source_value): attr["value"] = source_value
            if attr.get("dictionary_value_id") is None:
                dictionary_value_id = attr.get("dictionaryValueId") or attr.get("value_id")
                if dictionary_value_id is not None: attr["dictionary_value_id"] = dictionary_value_id
            if not isinstance(attr.get("dictionary_value_ids"), list):
                value_ids = attr.get("dictionaryValueIds") or attr.get("value_ids")
                if isinstance(value_ids, list): attr["dictionary_value_ids"] = value_ids
            normalized.append(attr)
        product_data["attributes"] = normalized
    normalize_collected_images(product_data); normalize_collected_dimensions(product_data); normalize_product_video_fields(product_data); ensure_platform_sku_codes(product_data)
    skus = product_data.get("skus")
    if isinstance(skus, list) and skus:
        product_data["skuList"] = json.loads(json.dumps(skus, ensure_ascii=False)); product_data["variants"] = json.loads(json.dumps(skus, ensure_ascii=False))
    return product_data


def merge_attributes_with_rich_content(existing_attrs: Any, incoming_attrs: Any, force_replace: bool = False):
    if force_replace: return incoming_attrs
    merged = merge_unique_list(existing_attrs, incoming_attrs, ["id", "attrId", "attribute_id", "name"])
    incoming_rich = next((attr for attr in (incoming_attrs or []) if isinstance(attr, dict) and is_rich_content_attr(attr) and not is_empty_value(attr.get("value"))), None)
    if not incoming_rich: return merged
    replaced = False; next_attrs = []
    for attr in merged if isinstance(merged, list) else []:
        if is_rich_content_attr(attr):
            if not replaced: next_attrs.append(incoming_rich); replaced = True
            continue
        next_attrs.append(attr)
    if not replaced: next_attrs.append(incoming_rich)
    return next_attrs
