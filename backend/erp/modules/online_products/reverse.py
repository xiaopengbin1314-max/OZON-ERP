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
from concurrent.futures import ThreadPoolExecutor, wait
from copy import deepcopy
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


def _local_edit_draft(session, item: dict[str, Any], reason: str) -> dict[str, Any]:
    """Ozon 不可达时用本地镜像字段构造可打开的只读草稿。

    在线编辑器的完整属性/描述仍以 Ozon 为准；这里只保证入口可用，并在对象上
    标记 ``_offlineDraft``，前端据此禁止“更新到 Ozon”，避免用残缺数据覆盖线上。
    """
    image = str(item.get("image") or "")
    info = {
        "id": item.get("ozonProductId") or item.get("productId") or "",
        "name": item.get("title") or "",
        "primary_image": image,
        "images": [image] if image else [],
        "price": item.get("price") or 0,
        "old_price": item.get("originalPrice") or 0,
        "stocks": [{"present": int(item.get("stock") or 0)}],
        "sku": item.get("sku") or "",
        "offer_id": item.get("ozonOfferId") or item.get("sku") or "",
    }
    # 注意：这里不能调用 reverse_ozon_product。它会走类目树/双语属性加载，
    # 本地类目缺失时会回退 Ozon，等于把外部网络的超时重新带回编辑入口。
    offer_id = str(item.get("ozonOfferId") or item.get("sku") or "")
    sku_value = str(item.get("sku") or offer_id)
    price = float(item.get("price") or 0)
    old_price = float(item.get("originalPrice") or 0)
    stock = int(item.get("stock") or 0)
    draft = {
        "id": str(item.get("id") or ""),
        "_editorMode": "online",
        "onlineProductId": str(item.get("id") or ""),
        "ozonProductId": str(item.get("ozonProductId") or item.get("productId") or ""),
        "offerId": offer_id,
        "productId": str(item.get("productId") or ""),
        "title": str(item.get("title") or ""),
        "description": "",
        "richContent": "",
        "contentType": "description",
        "images": [image] if image else [],
        "detailImages": [],
        "attributes": [],
        "descriptionCategoryId": None,
        "typeId": None,
        "typeName": str(item.get("category") or ""),
        "typeNameZh": "",
        "typeNameRu": "",
        "category": str(item.get("category") or ""),
        "categoryMatch": {
            # 本地镜像只有类目名称，没有 Ozon 的 description_category_id /
            # type_id；这里必须标记为未匹配，否则前端会拿 undefined 去请求
            # /api/categories/attributes 并得到 400。
            "matched": False,
            "confidence": "none",
            "label": str(item.get("category") or ""),
            "source": "local_fallback",
        },
        "price": price,
        "oldPrice": old_price,
        "stock": stock,
        "weight": 0,
        "weightValue": 0,
        "weightUnit": "g",
        "dimensions": {"length": 0, "width": 0, "height": 0, "unit": "mm"},
        "length": 0,
        "width": 0,
        "height": 0,
        "skuList": [{"sku": sku_value, "offerId": offer_id}] if sku_value else [],
        "skuAttrs": [],
        "skus": [{
            "sku": sku_value,
            "offerId": offer_id,
            "price": price,
            "oldPrice": old_price,
            "stock": stock,
            "image": image,
            "images": [image] if image else [],
        }] if sku_value else [],
        "store": str(item.get("store") or ""),
        "storeId": item.get("storeId"),
        "group": str(item.get("group") or "未分组"),
        "note": str(item.get("note") or ""),
        "platform": "ozon",
        "status": "published",
    }

    draft["_editorMode"] = "online"
    draft["_offlineDraft"] = True
    draft["_offlineReason"] = reason
    if item.get("category"):
        draft["category"] = item["category"]
    # reverse_ozon_product 的 sku 字段来自 Ozon info；本地兜底时用镜像字段补齐。
    for sku in draft.get("skus") or []:
        if isinstance(sku, dict):
            sku.setdefault("sku", str(item.get("sku") or ""))
            sku["sku"] = sku.get("sku") or str(item.get("sku") or "")
            sku["image"] = sku.get("image") or image
            sku["images"] = sku.get("images") or ([image] if image else [])
    return draft


def _read_ozon_edit_payload(client_id, api_key, product_id):
    """并发读取详情/属性/描述，单个接口 12 秒、不重试，总等待 13 秒。

    Ozon 的 description 接口实测约 6.7 秒，原来的 6 秒会把正常响应误判为超时，
    导致编辑器降级成只读草稿。这里给到 12 秒，仍远小于前端 25 秒轮询上限。

    返回 (info, attr_info, description, errors)。任何一项失败都不再串行等待，
    由调用方决定用本地草稿打开。
    """
    calls = {
        "info": lambda: ozon_client.get_product_info(
            product_id=product_id, client_id=client_id, api_key=api_key, timeout=12, max_attempts=1
        ),
        "attributes": lambda: ozon_client.get_product_attributes(
            product_id, client_id=client_id, api_key=api_key, timeout=12, max_attempts=1
        ),
        "description": lambda: ozon_client.get_product_description(
            product_id, client_id=client_id, api_key=api_key, timeout=12, max_attempts=1
        ),
    }
    results: dict[str, Any] = {}
    errors: list[str] = []
    pool = ThreadPoolExecutor(max_workers=3)
    try:
        futures = {name: pool.submit(fn) for name, fn in calls.items()}
        done, pending = wait(futures.values(), timeout=13)
        for name, future in futures.items():
            if future in done:
                try:
                    results[name] = future.result()
                except Exception as exc:  # noqa: BLE001 - 记录后统一降级
                    errors.append(f"{name}: {exc}")
            else:
                future.cancel()
                errors.append(f"{name}: 读取超时")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    rows = results.get("attributes") or []
    attr_info = rows[0] if isinstance(rows, list) and rows else {}
    description = results.get("description") or {}
    return results.get("info") or {}, attr_info, description, errors


def load_edit_data(session, item: dict[str, Any]) -> dict[str, Any]:
    """读取 Ozon 商品并反转；Ozon 慢/不可达时快速降级为本地只读草稿。

    这样“在线商品 → 编辑”不会因为一个外部接口把请求挂到浏览器超时；返回对象的
    ``_offlineDraft`` 为真时前端只允许查看，禁止提交回 Ozon。
    """
    client_id, api_key, _, _ = service.get_store_info(session, item.get("storeId"))
    if not client_id:
        raise PermissionError("未配置 Ozon API 凭证")

    product_id = item.get("ozonProductId") or item.get("productId")
    if not product_id:
        raise ValueError("该商品无 Ozon 商品 ID，无法反向读取")

    try:
        info, attr_info, description, errors = _read_ozon_edit_payload(client_id, api_key, product_id)
        if not info:
            detail = "；".join(errors) if errors else "Ozon 未返回商品详情"
            return _local_edit_draft(session, item, f"Ozon 读取失败（{detail}），已用本地镜像打开只读草稿")
        draft = reverse_ozon_product(session, info, attr_info, description, item)
        if errors:
            draft["_offlineDraft"] = True
            draft["_offlineReason"] = f"部分 Ozon 数据读取失败（{'；'.join(errors)}），禁止提交"
        return draft
    except OzonAPIError as exc:
        return _local_edit_draft(session, item, f"Ozon 接口异常（{exc}），已用本地镜像打开只读草稿")
    except Exception as exc:  # noqa: BLE001 - 编辑入口不能因外部数据异常完全不可用
        print(f"[在线商品反向读取] 反转换失败，降级本地草稿: {exc}")
        return _local_edit_draft(session, item, f"Ozon 数据转换失败（{exc}），已用本地镜像打开只读草稿")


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


def _optimizer_import_field(row: dict[str, Any]) -> dict[str, Any]:
    """Convert Ozon readback to the writable attribute shape without flattening any group."""
    values = [{key: value[key] for key in ("value", "dictionary_value_id") if key in value}
              for value in row.get("values") or [] if isinstance(value, dict)]
    return {"id": int(row.get("id") or row.get("attribute_id") or 0),
            "complex_id": int(row.get("complex_id") or 0), "values": values}



def _optimizer_complex_groups(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The v4 read exposes flat fields, while v3 import accepts compound rows."""
    groups: list[dict[str, Any]] = []
    flat: dict[int, list[dict[str, Any]]] = {}
    for raw in snapshot.get("complex_attributes") or []:
        if not isinstance(raw, dict):
            raise ValueError("Ozon 复合属性格式异常，保留线上商品原值。")
        if isinstance(raw.get("attributes"), list):
            fields = [_optimizer_import_field(row) for row in raw["attributes"] if isinstance(row, dict)]
            if fields:
                groups.append({"attributes": fields})
            continue
        field = _optimizer_import_field(raw)
        group_id = field["complex_id"]
        if not field["id"] or not group_id:
            raise ValueError("Ozon 复合属性缺少组标识，保留线上商品原值。")
        if group_id not in flat:
            flat[group_id] = []
            groups.append({"attributes": flat[group_id]})
        elif any(row["id"] == field["id"] for row in flat[group_id]):
            raise ValueError("Ozon 复合属性的多行分组无法准确还原，保留线上商品原值。")
        flat[group_id].append(field)
    return groups

def submit_optimizer_update(
    session, item: dict[str, Any], info: dict[str, Any], snapshot: dict[str, Any], description: dict[str, Any],
    *, client_id: str, api_key: str, title: str | None, annotation: str | None,
    rich_fields: list[dict[str, Any]], gallery: list[str], added_images: list[str], video: str | None,
) -> dict[str, Any]:
    """Reuse the import scaffold, while round-tripping the listing fields it would normalize."""
    expected_offer = item["ozonOfferId"]
    product = reverse_ozon_product(session, info, snapshot, description, item)
    product["offerId"] = expected_offer
    items = payload_assembly.build_ozon_product_items(product, store_id=item["storeId"], publish_mode="merge",
                                                      schema=payload_assembly.CategorySchema(session))
    if len(items) != 1 or items[0].get("offer_id") != expected_offer:
        raise ValueError("批量优化仅可更新当前 Ozon 货号。")
    body = items[0]
    body["name"] = title or info.get("name") or snapshot.get("name") or body["name"]
    for key in ("description_category_id", "type_id", "width", "height", "depth", "weight",
                "dimension_unit", "weight_unit", "currency_code", "price", "old_price", "vat"):
        value = next((row[key] for row in (snapshot, info) if key in row and row[key] is not None), None)
        if isinstance(value, dict):
            value = value.get(key)
        if value is not None and value != "":
            body[key] = str(value) if key in {"price", "old_price", "vat"} else value
    for key in ("images360", "pdf_list", "videos"):
        body.pop(key, None)
        value = snapshot.get(key) or info.get(key)
        if value:
            body[key] = deepcopy(value)
    body.pop("sources", None)  # Product imports do not rebind sales channels.

    primary = _image_urls(snapshot.get("primary_image")) or _image_urls(info.get("primary_image"))
    color = _image_urls(snapshot.get("color_image")) or _image_urls(info.get("color_image"))
    body["primary_image"] = primary[0] if primary else (gallery[0] if gallery else "")
    body["images"] = [url for url in gallery if url != body["primary_image"]] + added_images
    if color:
        body["color_image"] = color[0]

    fields = [_optimizer_import_field(row) for row in snapshot["attributes"] if isinstance(row, dict)]
    update: dict[int, list[dict[str, Any]]] = {}
    if title and any(row["id"] == 4180 and not row["complex_id"] for row in fields):
        update[4180] = [{"value": title}]
    if annotation:
        update[4191] = [{"value": annotation}]
        body["description"] = annotation
    for rich in rich_fields:
        update[11254] = _optimizer_import_field(rich)["values"]
    if 11254 not in update and not any(row["id"] == 11254 and row["values"] for row in fields):
        existing_rich = description.get("rich_content_json") or description.get("rich_content") or info.get("rich_content")
        if isinstance(existing_rich, (str, dict)) and existing_rich:
            update[11254] = [{"value": json.dumps(existing_rich, ensure_ascii=False)
                              if isinstance(existing_rich, dict) else existing_rich}]
    for row in fields:
        if not row["complex_id"] and row["id"] in update:
            row["values"] = update.pop(row["id"])
    fields.extend({"id": field_id, "complex_id": 0, "values": values} for field_id, values in update.items())
    body["attributes"] = [row for row in fields if row["id"] and row["values"]]
    groups = _optimizer_complex_groups(snapshot)
    if video:
        # Observed on two BCS-optimized cards: title and MP4 share group 100001.
        # A cover is separate and optional; never report it from video presence alone.
        video_title = " ".join(body["name"].split())[:100] or "Видео товара"
        groups.append({"attributes": [
            {"id": 21837, "complex_id": 100001, "values": [{"value": video_title}]},
            {"id": 21841, "complex_id": 100001, "values": [{"value": video}]},
        ]})
    if "complex_attributes" in snapshot or groups:
        body["complex_attributes"] = groups
    result = ozon_client.import_products([body], client_id=client_id, api_key=api_key)
    return {"taskId": (result.get("result") or {}).get("task_id"), "ozon": result}
