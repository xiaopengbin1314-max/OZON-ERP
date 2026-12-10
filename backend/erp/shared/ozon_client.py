"""Ozon Seller API 共享客户端。

自旧 services/ozon_api.py 平移，作为全系统唯一的 Ozon HTTP 封装：
类目/属性/字典值（category 模块）、商品发布与在线商品（publish/online_products
模块）共用。与旧版的差异：
- 移除未使用的 Flask 依赖；
- 凭据不直接读店铺模型：通过 register_credentials_provider 注册（store 模块
  迁入时注册 DB 版），未注册时回退环境变量 OZON_CLIENT_ID / OZON_API_KEY；
- 文件缓存目录为 backend/data/cache（沿用旧 TTL 策略）。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Callable

import requests

from ..core.config import BACKEND_DIR

OZON_API_BASE = "https://api-seller.ozon.ru"

CACHE_DIR = BACKEND_DIR / "data" / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

_memory_cache: dict[str, dict[str, Any]] = {}

CACHE_TTL = {
    "category_tree": 3600 * 24,
    "attributes": 3600 * 6,
    "attribute_values": 3600 * 24,
}

# 凭据提供函数：fn(store_id) -> (client_id, api_key)
_credentials_provider: Callable[[str | None], tuple[str | None, str | None]] | None = None


def register_credentials_provider(provider: Callable[[str | None], tuple[str | None, str | None]]) -> None:
    global _credentials_provider
    _credentials_provider = provider


class OzonAPIError(Exception):
    """Ozon API 调用异常"""

    def __init__(self, message: str, status_code: int | None = None):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)


def _get_store_credentials(store_id: str | None = None) -> tuple[str | None, str | None]:
    if _credentials_provider is not None:
        client_id, api_key = _credentials_provider(store_id)
        if client_id and api_key:
            return str(client_id), api_key

    # 环境变量兜底（store 模块迁入前的过渡方式）
    env_client = os.getenv("OZON_CLIENT_ID", "").strip()
    env_key = os.getenv("OZON_API_KEY", "").strip()
    if env_client and env_key:
        return env_client, env_key
    return None, None


def _call_ozon_api(
    endpoint: str,
    body: dict[str, Any],
    client_id=None,
    api_key=None,
    *,
    timeout: float = 45,
    max_attempts: int = 3,
) -> dict[str, Any]:
    if not client_id or not api_key:
        client_id, api_key = _get_store_credentials()

    if not client_id or not api_key:
        raise OzonAPIError("未配置 Ozon API 凭证（店铺管理或 OZON_CLIENT_ID/OZON_API_KEY）", 401)

    headers = {
        "Client-Id": str(client_id),
        "Api-Key": str(api_key),
        "Content-Type": "application/json",
    }

    url = f"{OZON_API_BASE}{endpoint}"
    last_error: str | None = None
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            # 显式禁用环境代理（HTTP_PROXY/HTTPS_PROXY）。本机 Clash 的 7897
            # 端口能连 Google，但对 api-seller.ozon.ru 会在 TLS 握手阶段被断开；
            # 直连 Ozon 反而正常。Ozon OpenAPI 必须走直连，不能继承系统代理。
            resp = requests.post(
                url,
                json=body,
                headers=headers,
                timeout=timeout,
                proxies={"http": None, "https": None},
            )
            try:
                data = resp.json()
            except ValueError:
                # 响应不是 JSON（网关错误页/空响应/被中间层改写）：保留原始文本便于定位，
                # 并给出可读错误，避免笼统的“请求异常: Extra data ...”。
                snippet = (resp.text or "")[:300]
                raise OzonAPIError(
                    f"Ozon 返回非 JSON 响应（HTTP {resp.status_code}）：{snippet}", resp.status_code or 502
                ) from None
            if resp.status_code != 200:
                raise OzonAPIError(f"Ozon API 错误: {data.get('message', resp.text)}", resp.status_code)
            return data
        except requests.exceptions.Timeout:
            last_error = "Ozon API 请求超时"
        except requests.exceptions.ConnectionError:
            last_error = "无法连接 Ozon API 服务器"
        except OzonAPIError:
            raise
        except requests.exceptions.RequestException as exc:
            raise OzonAPIError(f"请求异常: {exc}") from None
        if attempt < attempts - 1:
            time.sleep(1.5 if attempt == 0 else 4.0)
    raise OzonAPIError(f"{last_error}（已重试 {attempts} 次）") from None


# ========== 内存 + 文件双级缓存 ==========


def _cache_get(key: str, ttl: int | None = None) -> Any | None:
    entry = _memory_cache.get(key)
    if entry:
        if entry["expire_at"] > time.time():
            return entry["data"]
        del _memory_cache[key]

    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and "expire_at" in loaded:
                if loaded["expire_at"] > time.time():
                    _memory_cache[key] = loaded
                    return loaded["data"]
                path.unlink(missing_ok=True)
                return None
            _memory_cache[key] = {"data": loaded, "expire_at": time.time() + (ttl or 3600)}
            return loaded
        except (json.JSONDecodeError, KeyError):
            return None
    return None


def _cache_set(key: str, data: Any, ttl: int | None = None) -> None:
    entry = {"data": data, "expire_at": time.time() + (ttl or 3600)}
    _memory_cache[key] = entry
    path = CACHE_DIR / f"{key}.json"
    try:
        path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass  # 文件写入失败不影响功能


def _cache_get_with_language_alias(cache_key: str, language: str, ttl: int | None = None) -> Any | None:
    cached = _cache_get(cache_key, ttl=ttl)
    if cached is not None:
        return cached
    aliases = {"RU": "DEFAULT", "DEFAULT": "RU"}
    alias = aliases.get(str(language or "").upper())
    if not alias:
        return None
    token = f"_{language}"
    if cache_key.endswith(token):
        alias_key = cache_key[: -len(token)] + f"_{alias}"
    else:
        alias_key = cache_key.replace(f"_{language}_", f"_{alias}_", 1)
    cached = _cache_get(alias_key, ttl=ttl)
    if cached is not None:
        _cache_set(cache_key, cached, ttl=ttl)
    return cached


def clear_memory_cache() -> None:
    _memory_cache.clear()


# ========== 类目 / 属性 / 字典值 ==========


def get_category_tree(language: str = "ZH_HANS", client_id=None, api_key=None, use_cache: bool = True):
    cache_key = f"category_tree_{language}"
    ttl = CACHE_TTL["category_tree"]
    if use_cache:
        cached = _cache_get(cache_key, ttl=ttl)
        if cached:
            return cached

    result = _call_ozon_api("/v1/description-category/tree", {"language": language}, client_id, api_key)
    if result:
        _cache_set(cache_key, result, ttl=ttl)
    return result


def get_category_attributes(
    description_category_id, type_id, language: str = "ZH_HANS",
    client_id=None, api_key=None, refresh: bool = False,
):
    cache_key = f"attrs_{description_category_id}_{type_id}_{language}"
    ttl = CACHE_TTL["attributes"]
    if not refresh:
        cached = _cache_get_with_language_alias(cache_key, language, ttl=ttl)
        if cached:
            return cached

    result = _call_ozon_api(
        "/v1/description-category/attribute",
        {
            "description_category_id": description_category_id,
            "type_id": type_id,
            "language": language,
        },
        client_id,
        api_key,
    )
    if result:
        _cache_set(cache_key, result, ttl=ttl)
    return result


def get_attribute_values(
    description_category_id, type_id, attribute_id,
    language: str = "ZH_HANS", last_value_id: int = 0, limit: int = 100,
    client_id=None, api_key=None,
):
    cache_key = f"attr_vals_{description_category_id}_{type_id}_{attribute_id}_{language}"
    ttl = CACHE_TTL["attribute_values"]
    if last_value_id == 0:
        cached = _cache_get_with_language_alias(cache_key, language, ttl=ttl)
        if cached:
            return cached

    result = _call_ozon_api(
        "/v1/description-category/attribute/values",
        {
            "description_category_id": description_category_id,
            "type_id": type_id,
            "attribute_id": attribute_id,
            "language": language,
            "last_value_id": last_value_id,
            "limit": limit,
        },
        client_id,
        api_key,
    )
    if result and last_value_id == 0:
        _cache_set(cache_key, result, ttl=ttl)
    return result


def search_attribute_values(
    description_category_id, type_id, attribute_id, query: str,
    language: str = "ZH_HANS", limit: int = 50, client_id=None, api_key=None,
):
    cache_key = f"attr_vals_search_{description_category_id}_{type_id}_{attribute_id}_{language}_{query}"
    cached = _cache_get_with_language_alias(cache_key, language, ttl=3600)
    if cached:
        return cached

    result = _call_ozon_api(
        "/v1/description-category/attribute/values/search",
        {
            "description_category_id": description_category_id,
            "type_id": type_id,
            "attribute_id": attribute_id,
            "language": language,
            "value": query,
            "limit": limit,
        },
        client_id,
        api_key,
    )
    _cache_set(cache_key, result, ttl=3600)
    return result


def get_attribute_values_full(
    description_category_id, type_id, attribute_id,
    language: str = "ZH_HANS", client_id=None, api_key=None,
):
    """全量字典值（自动翻页，带缓存）。"""
    cache_key = f"attr_vals_full_{description_category_id}_{type_id}_{attribute_id}_{language}"
    ttl = CACHE_TTL["attribute_values"]
    cached = _cache_get_with_language_alias(cache_key, language, ttl=ttl)
    if cached:
        return cached

    all_values: list[dict[str, Any]] = []
    last_value_id = 0
    limit = 2000
    while True:
        result = _call_ozon_api(
            "/v1/description-category/attribute/values",
            {
                "description_category_id": description_category_id,
                "type_id": type_id,
                "attribute_id": attribute_id,
                "language": language,
                "last_value_id": last_value_id,
                "limit": limit,
            },
            client_id,
            api_key,
        )
        values = result.get("result", [])
        all_values.extend(values)
        if not values or not result.get("has_next"):
            break
        last_value_id = values[-1]["id"]

    full_result = {"result": all_values, "has_next": False, "total": len(all_values)}
    _cache_set(cache_key, full_result, ttl=ttl)
    return full_result


# ========== 商品发布 / 在线商品（publish、online_products 模块将使用） ==========


def import_products(items, client_id=None, api_key=None):
    return _call_ozon_api("/v3/product/import", {"items": items}, client_id, api_key)


def update_product_attributes(items, client_id=None, api_key=None):
    """Set existing/new attribute values only. Ozon does not support deletion here."""
    return _call_ozon_api("/v1/product/attributes/update", {"items": items}, client_id, api_key)


def get_import_info(task_id, client_id=None, api_key=None):
    return _call_ozon_api("/v1/product/import/info", {"task_id": task_id}, client_id, api_key)


def archive_products(product_ids, client_id=None, api_key=None):
    """归档商品：`/v1/product/archive`（body `{"product_id": [int, ...]}`）。

    Ozon 归档后商品在卖家后台进入「归档」分区，可随时取消归档恢复。
    """
    ids = []
    for raw in product_ids or []:
        try:
            ids.append(int(str(raw).strip()))
        except (TypeError, ValueError):
            continue
    if not ids:
        raise OzonAPIError("归档失败：商品 ID 必须为 Ozon 数字 product_id", 400)
    return _call_ozon_api("/v1/product/archive", {"product_id": ids}, client_id, api_key)


def unarchive_products(product_ids, client_id=None, api_key=None):
    """取消归档：`/v1/product/unarchive`（body 与归档一致）。"""
    ids = []
    for raw in product_ids or []:
        try:
            ids.append(int(str(raw).strip()))
        except (TypeError, ValueError):
            continue
    if not ids:
        raise OzonAPIError("取消归档失败：商品 ID 必须为 Ozon 数字 product_id", 400)
    return _call_ozon_api("/v1/product/unarchive", {"product_id": ids}, client_id, api_key)


def get_key_expiry(client_id=None, api_key=None):
    """/v1/roles 的 expires_at（只到天）。对应 BCS 店铺管理的“密钥过期时间”。"""
    return _call_ozon_api("/v1/roles", {}, client_id, api_key)


def get_product_limit(client_id=None, api_key=None):
    """/v4/product/info/limit 商品创建额度（每日/总 limit 与 usage）。"""
    return _call_ozon_api("/v4/product/info/limit", {}, client_id, api_key)


def list_warehouses(client_id=None, api_key=None, limit: int = 100, cursor: str = ""):
    """/v2/warehouse/list 仓库列表（游标翻页）。"""
    body: dict[str, Any] = {"limit": min(max(int(limit), 1), 100)}
    if cursor:
        body["cursor"] = cursor
    return _call_ozon_api("/v2/warehouse/list", body, client_id, api_key)


def list_cash_flow(date_from: str, date_to: str, client_id=None, api_key=None):
    """/v1/finance/cash-flow-statement/list 现金流（取期初/期末余额）。"""
    body = {"date": {"from": date_from, "to": date_to}, "with_details": True, "page": 1, "page_size": 1}
    return _call_ozon_api("/v1/finance/cash-flow-statement/list", body, client_id, api_key)


def update_prices(prices_items, client_id=None, api_key=None):
    """通过官方端点更新价格。若 /v1/product/import/prices 可用则优先使用，回退兼容。"""
    normalized_prices = []
    for it in prices_items or []:
        if not isinstance(it, dict):
            continue
        # 支持 {'offer_id': ..., 'price': '10.00', 'old_price': '15.00', 'currency_code': 'CNY'}
        offer = str(it.get('offer_id') or '')
        p = it.get('price')
        if isinstance(p, dict):
            p_val = str(p.get('price') or '')
            op_val = str(p.get('old_price') or '')
            curr = str(p.get('currency_code') or it.get('currency_code') or 'CNY')
        else:
            p_val = str(it.get('price') or '')
            op_val = str(it.get('old_price') or '')
            curr = str(it.get('currency_code') or 'CNY')
        item_entry = {'offer_id': offer, 'price': p_val, 'currency_code': curr}
        if op_val:
            item_entry['old_price'] = op_val
        normalized_prices.append(item_entry)
    return _call_ozon_api("/v1/product/import/prices", {"prices": normalized_prices}, client_id, api_key)


def update_stocks(stocks_items, client_id=None, api_key=None):
    """更新库存：`/v2/products/stocks`（实测确认；`/v3/products/update-stocks` 已 404）。

    请求体：`{"stocks": [{"offer_id": ..., "stock": 100, "warehouse_id": ...}]}`
    —— `stock` 是整数，必须带 `warehouse_id`。兼容旧式 `{present, reserved}` 对象。
    """
    normalized = []
    need_wh = any(not _stock_item_warehouse(it) for it in stocks_items or [])
    default_wh = ""
    if need_wh:
        default_wh = _first_warehouse_id(client_id, api_key)
    for it in stocks_items or []:
        if not isinstance(it, dict):
            continue
        stock_val = it.get("stock")
        if isinstance(stock_val, dict):
            stock_val = stock_val.get("present", 0)
        try:
            stock_int = int(stock_val or 0)
        except (TypeError, ValueError):
            stock_int = 0
        item = {"offer_id": str(it.get("offer_id") or ""), "stock": stock_int}
        if it.get("product_id"):
            item["product_id"] = it["product_id"]
        wh = _stock_item_warehouse(it) or default_wh
        if wh:
            item["warehouse_id"] = wh
        normalized.append(item)
    return _call_ozon_api("/v2/products/stocks", {"stocks": normalized}, client_id, api_key)


def _stock_item_warehouse(item):
    if not isinstance(item, dict):
        return ""
    for key in ("warehouse_id", "warehouseId"):
        value = item.get(key)
        if value not in (None, "", 0, "0"):
            return value
    stock = item.get("stock")
    if isinstance(stock, dict):
        return stock.get("warehouse_id") or stock.get("warehouseId") or ""
    return ""


def _first_warehouse_id(client_id=None, api_key=None):
    try:
        data = _call_ozon_api("/v2/warehouse/list", {"limit": 100}, client_id, api_key)
    except Exception:
        return ""
    warehouses = data.get("warehouses") if isinstance(data, dict) else None
    if isinstance(warehouses, list):
        for wh in warehouses:
            if isinstance(wh, dict) and wh.get("warehouse_id"):
                return wh["warehouse_id"]
    return ""


def list_products(status_filter=None, last_id: str = "", limit: int = 100, client_id=None, api_key=None):
    body: dict[str, Any] = {
        "limit": min(max(int(limit), 1), 1000),
        "last_id": last_id or "",
    }
    if status_filter:
        body["filter"] = {"status": status_filter}
    else:
        body["filter"] = {"visibility": "ALL"}
    return _call_ozon_api("/v3/product/list", body, client_id, api_key)


def list_all_products(client_id=None, api_key=None, status_filter=None, page_size: int = 500):
    all_items: list[dict[str, Any]] = []
    last_id = ""
    while True:
        result = list_products(
            status_filter=status_filter, last_id=last_id, limit=page_size,
            client_id=client_id, api_key=api_key,
        )
        payload = result.get("result", {}) or {}
        items = payload.get("items", []) or []
        all_items.extend(items)
        last_id = payload.get("last_id", "") or ""
        if not last_id or not items:
            break
    return all_items


def get_product_info_list(product_ids, client_id=None, api_key=None, *, timeout: float = 45, max_attempts: int = 3):
    ids: list[int] = []
    seen: set[int] = set()
    for pid in product_ids:
        try:
            pid_int = int(pid)
        except (TypeError, ValueError):
            continue
        if pid_int not in seen:
            seen.add(pid_int)
            ids.append(pid_int)
        if len(ids) >= 100:
            break

    if not ids:
        return []

    result = _call_ozon_api(
        "/v3/product/info/list",
        {"product_id": ids},
        client_id,
        api_key,
        timeout=timeout,
        max_attempts=max_attempts,
    )
    return result.get("items") or result.get("result") or []


def get_product_info(
    product_id=None,
    offer_id=None,
    client_id=None,
    api_key=None,
    *,
    timeout: float = 45,
    max_attempts: int = 3,
):
    body: dict[str, Any] = {}
    if product_id:
        try:
            body["product_id"] = int(product_id)
        except (TypeError, ValueError):
            pass
    if offer_id:
        body["offer_id"] = str(offer_id)
    if not body:
        raise OzonAPIError("必须提供 product_id 或 offer_id 之一")

    if body.get("product_id"):
        rows = get_product_info_list(
            [body["product_id"]], client_id, api_key, timeout=timeout, max_attempts=max_attempts
        )
        return rows[0] if rows else {}
    result = _call_ozon_api(
        "/v3/product/info/list",
        {"offer_id": [body["offer_id"]]},
        client_id,
        api_key,
        timeout=timeout,
        max_attempts=max_attempts,
    )
    rows = result.get("items") or []
    return rows[0] if rows else {}


def get_product_attributes(
    product_id,
    client_id=None,
    api_key=None,
    *,
    timeout: float = 45,
    max_attempts: int = 3,
):
    return get_products_attributes(
        [product_id],
        client_id=client_id,
        api_key=api_key,
        timeout=timeout,
        max_attempts=max_attempts,
    )


def get_products_attributes(
    product_ids,
    client_id=None,
    api_key=None,
    *,
    timeout: float = 45,
    max_attempts: int = 3,
):
    result = _call_ozon_api(
        "/v4/product/info/attributes",
        {"filter": {"product_id": [str(product_id) for product_id in product_ids]}, "limit": 100, "last_id": ""},
        client_id,
        api_key,
        timeout=timeout,
        max_attempts=max_attempts,
    )
    rows = result.get("result") or result.get("items") or []
    if isinstance(rows, dict):
        return rows.get("items", []) or []
    return rows if isinstance(rows, list) else []


def get_product_description(
    product_id,
    client_id=None,
    api_key=None,
    *,
    timeout: float = 45,
    max_attempts: int = 3,
):
    result = _call_ozon_api(
        "/v1/product/info/description",
        {"product_id": int(product_id)},
        client_id,
        api_key,
        timeout=timeout,
        max_attempts=max_attempts,
    )
    return result.get("result", {}) or {}


def get_product_content_ratings(skus, client_id=None, api_key=None):
    normalized = []
    for sku in skus or []:
        try:
            normalized.append(int(sku))
        except (TypeError, ValueError):
            continue
    if not normalized:
        return []
    data = _call_ozon_api("/v1/product/rating-by-sku", {"skus": normalized[:100]}, client_id, api_key)
    result = data.get("result", data)
    if isinstance(result, dict):
        return result.get("products") or result.get("items") or result.get("ratings") or []
    return result if isinstance(result, list) else []


def get_product_prices(offer_ids=None, product_ids=None, client_id=None, api_key=None, limit: int = 1000):
    """读取商品价格明细（v5；v4/v1 同路径已 404）。

    返回 items[]，每项含 price{price,old_price,marketing_seller_price,min_price,...}
    与 commissions{...}、price_indexes{...}、marketing_actions{...}。
    """
    filter_body: dict[str, Any] = {"visibility": "ALL"}
    if offer_ids:
        offers = [str(x) for x in offer_ids if x][:1000]
        if offers:
            filter_body["offer_id"] = offers
    if product_ids:
        pids: list[int] = []
        for pid in product_ids:
            try:
                pids.append(int(pid))
            except (TypeError, ValueError):
                continue
        if pids:
            filter_body["product_id"] = pids[:1000]
    if "offer_id" not in filter_body and "product_id" not in filter_body:
        return []

    result = _call_ozon_api(
        "/v5/product/info/prices",
        {"filter": filter_body, "limit": min(max(int(limit), 1), 1000), "cursor": ""},
        client_id,
        api_key,
    )
    if not isinstance(result, dict):
        return []
    return result.get("items") or (result.get("result") or {}).get("items") or []


def get_product_stocks(product_ids=None, offer_ids=None, client_id=None, api_key=None, limit: int = 1000):
    """/v4/product/info/stocks 按商品分仓/类型库存。

    返回 items[]，每项 stocks[]={type,present,reserved,sku,shipment_type,warehouse_ids}。
    warehouse_ids 常为空，需按 type 与仓库列表 warehouse_type 对应映射。
    """
    filter_body: dict[str, Any] = {}
    if product_ids:
        pids: list[int] = []
        for pid in product_ids:
            try:
                pids.append(int(pid))
            except (TypeError, ValueError):
                continue
        if pids:
            filter_body["product_id"] = pids[:1000]
    if offer_ids:
        offers = [str(x) for x in offer_ids if x not in (None, "")][:1000]
        if offers:
            filter_body["offer_id"] = offers
    if not filter_body:
        return []
    result = _call_ozon_api(
        "/v4/product/info/stocks",
        {"filter": filter_body, "limit": min(max(int(limit), 1), 1000)},
        client_id,
        api_key,
    )
    if not isinstance(result, dict):
        return []
    items = result.get("items") or (result.get("result") or {}).get("items") or []
    return items if isinstance(items, list) else []


def list_all_prices(client_id=None, api_key=None, page_size: int = 1000):
    """游标分页拉全店价格明细。"""
    all_items: list[dict[str, Any]] = []
    cursor = ""
    while True:
        result = _call_ozon_api(
            "/v5/product/info/prices",
            {
                "filter": {"visibility": "ALL"},
                "limit": min(max(int(page_size), 1), 1000),
                "cursor": cursor,
            },
            client_id,
            api_key,
        )
        payload = result.get("result", {}) or {}
        items = result.get("items") or payload.get("items") or []
        all_items.extend(items)
        cursor = result.get("cursor") or payload.get("cursor") or ""
        if not cursor or not items:
            break
    return all_items


def resolve_primary_sku(product_id=None, offer_id=None, client_id=None, api_key=None) -> int | None:
    """把 product_id / offer_id 解析成 Ozon 数字主 SKU（rating-by-sku 只认数字 SKU）。"""
    info: dict[str, Any] = {}
    if product_id:
        rows = get_product_info_list([product_id], client_id, api_key)
        info = rows[0] if rows else {}
    elif offer_id:
        result = _call_ozon_api("/v3/product/info/list", {"offer_id": [str(offer_id)]}, client_id, api_key)
        rows = result.get("items") or result.get("result") or []
        info = rows[0] if rows else {}
    if not info:
        return None
    for candidate in (info.get("sku"), info.get("fbo_sku"), info.get("fbs_sku")):
        try:
            if candidate:
                return int(candidate)
        except (TypeError, ValueError):
            continue
    for source in info.get("sources") or []:
        try:
            sku = int(source.get("sku"))
        except (TypeError, ValueError):
            continue
        if sku:
            return sku
    return None


OZON_STATUS_TO_FRONTEND = {
    "pending": "reviewing",
    "validation": "reviewing",
    "imported": "ready",
    "processing": "reviewing",
    "active": "onsale",
    "not_processed": "ready",
    "failed": "rejected",
    "rejected": "rejected",
    "visible": "onsale",
    "in_sale": "onsale",
    "ready_to_supply": "ready",
    "to_supply": "ready",
    "moderated": "ready",
    "not_moderated": "reviewing",
    "validation_state_pending": "reviewing",
    "validation_state_fail": "rejected",
    "state_failed": "rejected",
    "moderation_block": "rejected",
    "disabled": "offline",
    "invisible": "offline",
    "empty_stock": "offline",
    "removed_from_sale": "offline",
    "banned": "offline",
    "quarantine": "offline",
    "archived": "archived",
}


def map_ozon_status_to_frontend(ozon_status) -> str:
    if not ozon_status:
        return "reviewing"
    return OZON_STATUS_TO_FRONTEND.get(str(ozon_status).strip().lower(), "reviewing")


# ========== FBS 订单（posting）==========

# Ozon v3 posting 状态 -> 中文标签（列表筛选口径）
OZON_ORDER_STATUS_LABELS: dict[str, str] = {
    "awaiting_packaging": "等待备货",
    "awaiting_deliver": "等待发货",
    "delivering": "运输中",
    "delivered": "已签收",
    "cancelled": "已取消",
    "not_accepted": "未受理",
    "arbitration": "仲裁中",
    "client_arbitration": "买家仲裁",
    "sent_by_seller": "已发运",
    "awaiting_registration": "等待登记",
    "acceptance_in_progress": "验收中",
}


def map_order_status_label(status) -> str:
    return OZON_ORDER_STATUS_LABELS.get(str(status or "").strip().lower(), str(status or ""))


def list_postings(
    *,
    status: str | None = None,
    since: str | None = None,
    to: str | None = None,
    limit: int = 100,
    offset: int = 0,
    client_id=None,
    api_key=None,
) -> list[dict[str, Any]]:
    """拉取一批 FBS 订单（posting）。返回 Ozon 原始 result 列表。"""
    flt: dict[str, Any] = {}
    if status:
        flt["status"] = status
    if since:
        flt["since"] = since
    if to:
        flt["to"] = to
    body = {"dir": "DESC", "filter": flt, "limit": min(max(int(limit or 100), 1), 1000), "offset": max(int(offset or 0), 0)}
    data = _call_ozon_api("/v3/posting/fbs/list", body, client_id, api_key)
    result = data.get("result")
    if isinstance(result, dict):
        return result.get("postings") or []
    return result if isinstance(result, list) else []


def list_all_postings(
    *,
    since: str | None = None,
    to: str | None = None,
    statuses: list[str] | None = None,
    max_items: int = 1000,
    client_id=None,
    api_key=None,
) -> list[dict[str, Any]]:
    """按状态分页拉取全部订单（上限 max_items，防止失控）。"""
    collected: list[dict[str, Any]] = []
    wanted = statuses or [None]
    for status in wanted:
        offset = 0
        while len(collected) < max_items:
            batch = list_postings(
                status=status, since=since, to=to, limit=200, offset=offset,
                client_id=client_id, api_key=api_key,
            )
            if not batch:
                break
            collected.extend(batch)
            if len(batch) < 200:
                break
            offset += 200
        if len(collected) >= max_items:
            break
    return collected[:max_items]


def get_posting(posting_number: str, client_id=None, api_key=None) -> dict[str, Any]:
    data = _call_ozon_api(
        "/v3/posting/fbs/get",
        {"posting_number": str(posting_number), "with": {"analytics_data": True, "financial_data": True}},
        client_id,
        api_key,
    )
    return data.get("result") or {}


def ship_posting(posting_number: str, packages: list[dict[str, Any]] | None = None,
                 client_id=None, api_key=None) -> dict[str, Any]:
    """标记订单发货（打包并交付）。"""
    body = {
        "posting_number": str(posting_number),
        "packages": packages or [],
    }
    data = _call_ozon_api("/v4/posting/fbs/ship", body, client_id, api_key)
    return data.get("result") or data


def cancel_posting(posting_number: str, cancel_reason_id: int = 352,
                   client_id=None, api_key=None) -> dict[str, Any]:
    body = {"posting_number": str(posting_number), "cancel_reason_id": int(cancel_reason_id)}
    data = _call_ozon_api("/v2/posting/fbs/cancel", body, client_id, api_key)
    return data.get("result") or data
