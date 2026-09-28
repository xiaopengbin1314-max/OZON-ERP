"""在线商品反向编辑：把 Ozon 已发布数据还原成共享商品编辑器的结构。

自旧 online_product_routes.py 的 ``_reverse_ozon_product``（169-401）平移，业务
逻辑保持一致；数据来源改为共享 ozon_client 与 publish 模块的 payload builder，
避免在在线商品模块里再长出一套发布逻辑。

GET  edit-data：读 Ozon → 反转为编辑器商品对象（editorMode='online'）
PUT  edit-data：编辑器商品对象 → build_ozon_product_items(publish_mode='merge')
                 → import_products，且只允许更新原 offer_id。
"""
from __future__ import annotations

import json
from typing import Any

from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from ..category import sync as category_sync
from ..publish import payload as payload_assembly
from . import service


def _image_urls(value: Any) -> list[str]:
    """旧版 image_urls：字符串或 {file_name} 列表统一成 URL 列表。"""
    if not value:
        return []
    values = value if isinstance(value, list) else [value]
    urls: list[str] = []
    for item in values:
        if isinstance(item, str):
            urls.append(item)
        elif isinstance(item, dict):
            urls.append(item.get("file_name", "") or "")
    return urls


def _category_label(session, description_category_id, type_id) -> dict[str, str]:
    """在双语类目树里定位 L1/L2/L3 名称，返回 category/typeName* 。"""
    result = {"category": "", "typeName": "", "typeNameZh": "", "typeNameRu": ""}
    try:
        tree = category_sync.get_category_tree_bilingual(session, use_cache=True) or []
    except Exception as exc:  # noqa: BLE001 - 类目名只是展示信息，失败不阻断
        print(f"[在线商品反向读取] 类目名称加载失败: {exc}")
        return result

    for level1 in tree:
        for level2 in level1.get("children") or []:
            if int(level2.get("description_category_id") or 0) != int(description_category_id or 0):
                continue
            for level3 in level2.get("children") or []:
                if int(level3.get("type_id") or 0) != int(type_id or 0):
                    continue
                result["typeName"] = str(level3.get("type_name") or "")
                result["typeNameZh"] = str(level3.get("type_name_zh") or "")
                result["typeNameRu"] = str(level3.get("type_name_ru") or "")
                parts = [
                    level1.get("category_name"),
                    level2.get("category_name"),
                    level3.get("type_name"),
                ]
                result["category"] = " / ".join(str(part) for part in parts if part)
                return result
    return result


def reverse_ozon_product(session, info: dict[str, Any], attr_info: dict[str, Any],
                         description: dict[str, Any], online_item: dict[str, Any]) -> dict[str, Any]:
    """把 Ozon 已发布数据转换为共享编辑器使用的商品结构（旧 169-401）。"""
    attrs = attr_info.get("attributes") or info.get("attributes") or []
    description_category_id = attr_info.get("description_category_id") or info.get("description_category_id")
    type_id = attr_info.get("type_id") or info.get("type_id")

    try:
        category_defs = payload_assembly._get_bilingual_category_attributes(
            payload_assembly.CategorySchema(session), description_category_id, type_id
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[在线商品反向读取] 双语属性名称加载失败: {exc}")
        category_defs = []
    defs_by_id = {str(row.get("id")): row for row in category_defs if isinstance(row, dict)}

    label = _category_label(session, description_category_id, type_id)
    category_label = label["category"]
    type_name = label["typeName"]
    type_name_zh = label["typeNameZh"]
    type_name_ru = label["typeNameRu"]

    def bilingual_attr(attr_id, fallback_ru=""):
        definition = defs_by_id.get(str(attr_id), {})
        ru_name = str(definition.get("name") or fallback_ru or "").strip()
        zh_name = str(definition.get("name_zh") or "").strip()
        if zh_name and ru_name and zh_name != ru_name:
            return f"{zh_name}（{ru_name}）", zh_name, ru_name, definition
        return zh_name or ru_name, zh_name, ru_name, definition

    normalized_attrs = []
    rich_content = ""
    sku_value_map: dict[str, list] = {}
    for attr in attrs:
        if not isinstance(attr, dict):
            continue
        values = attr.get("values") or []
        attr_id = attr.get("id") or attr.get("attribute_id")
        display_name, zh_name, ru_name, definition = bilingual_attr(attr_id)
        if str(attr_id) == "11254" and values:
            rich_content = str(values[0].get("value") or "")
        if str(attr_id) in ("10096", "10097") and values:
            sku_value_map[str(attr_id)] = values
        normalized_attrs.append({
            "id": attr_id,
            "name": display_name,
            "nameZh": zh_name,
            "nameRu": ru_name,
            "dictionaryId": definition.get("dictionary_id") or 0,
            "dictionary_value_id": (
                values[0].get("dictionary_value_id")
                if len(values) == 1 and isinstance(values[0], dict) else None
            ),
            "dictionary_value_ids": [
                value.get("dictionary_value_id") for value in values
                if isinstance(value, dict) and value.get("dictionary_value_id")
            ],
            "complexId": attr.get("complex_id", 0),
            "value": ", ".join(str(v.get("value", "")) for v in values if isinstance(v, dict)),
            "values": values,
        })

    images: list[str] = []
    for source in (
        attr_info.get("primary_image"), info.get("primary_image"),
        attr_info.get("images"), info.get("images"),
        attr_info.get("color_image"), info.get("color_image"),
    ):
        for url in _image_urls(source):
            if url and url not in images:
                images.append(url)

    offer_id = info.get("offer_id") or online_item.get("ozonOfferId") or online_item.get("sku")
    price = info.get("price")
    if isinstance(price, dict):
        price = price.get("price")
    raw_stocks = info.get("stocks") or []
    if isinstance(raw_stocks, dict):
        raw_stocks = raw_stocks.get("stocks") or []
    stock = sum(int(row.get("present", 0) or 0) for row in raw_stocks if isinstance(row, dict))
    if not raw_stocks:
        stock = int(online_item.get("stock") or 0)

    color_values = sku_value_map.get("10096") or []
    color_name_values = sku_value_map.get("10097") or []
    color = color_values[0].get("value", "") if color_values else ""
    color_name = color_name_values[0].get("value", "") if color_name_values else color
    color_label, color_zh, color_ru, color_def = bilingual_attr(10096, "Цвет товара")
    color_name_label, color_name_zh, color_name_ru, color_name_def = bilingual_attr(10097, "Название цвета")

    combo: dict[str, str] = {}
    if color:
        combo[color_label] = color
    if color_name:
        combo[color_name_label] = color_name

    sku_attrs = []
    if color_values:
        sku_attrs.append({
            "name": color_label, "nameZh": color_zh, "nameRu": color_ru,
            "attrId": 10096, "dictionaryId": color_def.get("dictionary_id") or 1494,
            "skuType": "color", "attrCategory": "sales",
            "values": [v.get("value", "") for v in color_values],
            "valueIds": [v.get("dictionary_value_id") for v in color_values],
        })
    if color_name_values:
        sku_attrs.append({
            "name": color_name_label, "nameZh": color_name_zh, "nameRu": color_name_ru,
            "attrId": 10097, "dictionaryId": color_name_def.get("dictionary_id") or 0,
            "skuType": "text", "attrCategory": "info",
            "values": [v.get("value", "") for v in color_name_values],
        })

    detail_images: list[str] = []
    if rich_content:
        try:
            rich_data = json.loads(rich_content)

            def walk_rich(node):
                if isinstance(node, dict):
                    for key, value in node.items():
                        if key.lower() in ("src", "url", "image", "imageurl", "image_url"):
                            for url in _image_urls(value):
                                if url.startswith(("http://", "https://")) and url not in detail_images:
                                    detail_images.append(url)
                        walk_rich(value)
                elif isinstance(node, list):
                    for child in node:
                        walk_rich(child)

            walk_rich(rich_data)
        except (TypeError, ValueError):
            pass

    sku_entry = {
        "offerId": str(offer_id or ""),
        "offer_id": str(offer_id or ""),
        "skuCode": str(offer_id or ""),
        "sku": str(attr_info.get("sku") or info.get("sku") or ""),
        "skuId": str(attr_info.get("sku") or info.get("sku") or ""),
        "title": info.get("name") or "",
        "price": float(price or 0),
        "oldPrice": float(info.get("old_price") or 0),
        "old_price": float(info.get("old_price") or 0),
        "stock": stock,
        "weight": attr_info.get("weight") or info.get("weight") or 0,
        "length": attr_info.get("depth") or info.get("depth") or 0,
        "depth": attr_info.get("depth") or info.get("depth") or 0,
        "width": attr_info.get("width") or info.get("width") or 0,
        "height": attr_info.get("height") or info.get("height") or 0,
        "dimensionUnit": attr_info.get("dimension_unit") or info.get("dimension_unit") or "mm",
        "image": images[0] if images else "",
        "images": [x for x in images if x],
        "color": color,
        "colorName": color_name,
        "combo": combo,
    }
    ozon_product_id = str(info.get("id") or online_item.get("ozonProductId") or "")
    return {
        "id": str(online_item["id"]),
        "_editorMode": "online",
        "onlineProductId": str(online_item["id"]),
        "ozonProductId": ozon_product_id,
        "offerId": str(offer_id or ""),
        "productId": str(info.get("id") or ""),
        "title": info.get("name") or online_item.get("title") or "",
        "description": description.get("description") or info.get("description") or "",
        "richContent": rich_content or description.get("rich_content_json") or description.get("rich_content") or "",
        "contentType": "rich" if rich_content or description.get("rich_content_json") or description.get("rich_content") else "description",
        "images": [x for x in images if x],
        "detailImages": detail_images,
        "attributes": normalized_attrs,
        "descriptionCategoryId": description_category_id,
        "typeId": type_id,
        "typeName": type_name,
        "typeNameZh": type_name_zh,
        "typeNameRu": type_name_ru,
        "category": category_label,
        "categoryMatch": {
            "matched": bool(category_label),
            "confidence": "exact",
            "label": category_label,
            "description_category_id": description_category_id,
            "type_id": type_id,
            "source": "ozon_reverse",
        },
        "price": float(price or online_item.get("price") or 0),
        "oldPrice": float(info.get("old_price") or online_item.get("originalPrice") or 0),
        "stock": stock,
        "weight": attr_info.get("weight") or info.get("weight") or 0,
        "weightValue": attr_info.get("weight") or info.get("weight") or 0,
        "weightUnit": attr_info.get("weight_unit") or info.get("weight_unit") or "g",
        "dimensions": {
            "length": attr_info.get("depth") or info.get("depth") or 0,
            "width": attr_info.get("width") or info.get("width") or 0,
            "height": attr_info.get("height") or info.get("height") or 0,
            "unit": attr_info.get("dimension_unit") or info.get("dimension_unit") or "mm",
        },
        "length": attr_info.get("depth") or info.get("depth") or 0,
        "width": attr_info.get("width") or info.get("width") or 0,
        "height": attr_info.get("height") or info.get("height") or 0,
        "skuList": [dict(sku_entry)],
        "skuAttrs": sku_attrs,
        "skus": [sku_entry],
        "store": online_item.get("store") or "",
        "storeId": online_item.get("storeId"),
        "group": online_item.get("group") or "未分组",
        "note": online_item.get("note") or "",
        "platform": "ozon",
        "status": "published",
    }


def load_edit_data(session, item: dict[str, Any]) -> dict[str, Any]:
    """读取 Ozon 商品并反转；凭证缺失/接口异常抛出 OzonAPIError 由 router 转 HTTP。"""
    client_id, api_key, _, _ = service.get_store_info(session, item.get("storeId"))
    if not client_id:
        raise PermissionError("未配置 Ozon API 凭证")

    product_id = item.get("ozonProductId") or item.get("productId")
    if not product_id:
        raise ValueError("该商品无 Ozon 商品 ID，无法反向读取")

    info = ozon_client.get_product_info(product_id=product_id, client_id=client_id, api_key=api_key)
    rows = ozon_client.get_product_attributes(product_id, client_id=client_id, api_key=api_key)
    attr_info = rows[0] if rows else {}
    try:
        description = ozon_client.get_product_description(product_id, client_id=client_id, api_key=api_key)
    except OzonAPIError:
        description = {}
    return reverse_ozon_product(session, info or {}, attr_info or {}, description or {}, item)


def submit_edit_data(session, item: dict[str, Any], product: dict[str, Any]) -> dict[str, Any]:
    """把编辑器商品对象提交回 Ozon（只允许更新原 offer_id）。"""
    expected_offer = str(item.get("ozonOfferId") or item.get("sku") or "")
    submitted = product.get("skus") or []
    offers = {
        str(sku.get("offerId") or sku.get("skuCode") or "")
        for sku in submitted if isinstance(sku, dict)
    }
    offers.discard("")
    if offers and offers != {expected_offer}:
        raise ValueError("在线编辑只能更新原 offer_id，不能新增或替换 SKU")

    product["offerId"] = expected_offer
    product["storeId"] = item.get("storeId")
    product["ozonProductId"] = item.get("ozonProductId")

    client_id, api_key, _, _ = service.get_store_info(session, item.get("storeId"))
    if not client_id:
        raise PermissionError("未配置 Ozon API 凭证")

    items = payload_assembly.build_ozon_product_items(
        product,
        store_id=item.get("storeId"),
        publish_mode="merge",
        schema=payload_assembly.CategorySchema(session),
    )
    if len(items) != 1:
        raise ValueError("在线商品编辑当前仅允许更新当前 SKU")
    result = ozon_client.import_products(items, client_id=client_id, api_key=api_key)
    return {
        "taskId": (result.get("result") or {}).get("task_id"),
        "ozon": result,
    }
