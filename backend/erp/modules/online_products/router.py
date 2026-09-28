"""在线商品 API。

迁移自旧 online_product_routes.py。同步/改价/库存均通过共享 ozon_client；
反向编辑（edit-data）读写走 reverse.py，提交复用 publish 模块的 payload
builder，保证与发布引擎同一套组装逻辑。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from . import reverse, service

router = APIRouter(prefix="/api/online-products", tags=["online-products"])


class SyncRequest(BaseModel):
    storeId: str | None = None
    statusFilter: str | None = None
    limit: int | None = Field(default=None, ge=1, le=10000)


class ProductUpdate(BaseModel):
    group: str | None = None
    rating: str | None = None
    status: str | None = None
    price: float | None = None
    originalPrice: float | None = None
    stock: int | None = None
    note: str | None = None
    publisher: str | None = None
    category: str | None = None


class PriceUpdate(BaseModel):
    price: float
    oldPrice: float | None = None
    originalPrice: float | None = None


class StockUpdate(BaseModel):
    stock: int


class BatchUpdate(BaseModel):
    ids: list[int]
    updates: dict[str, Any]


class BatchDelete(BaseModel):
    ids: list[int]


def _ozon_error(exc: OzonAPIError, prefix: str = "Ozon 调用失败") -> HTTPException:
    return HTTPException(status_code=exc.status_code or 502, detail=f"{prefix}: {exc.message}")


@router.get("", summary="在线商品列表")
def list_online_products(
    page: int = Query(default=1, ge=1),
    # 老前端一次拉 1000 条（online-products.js:117）；上限放宽到 5000 以兼容大店
    pageSize: int = Query(default=50, le=5000),
    status: str = "",
    group: str = "",
    rating: str = "",
    store: str = "",
    storeId: str = "",
    keyword: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    items, total = service.find_all(
        session,
        filters={"status": status, "group": group, "rating": rating, "store": store, "storeId": storeId},
        page=page,
        page_size=pageSize,
        keyword=keyword,
    )
    return {"list": items, "total": total, "page": page, "pageSize": pageSize}


@router.get("/stats", summary="在线商品状态统计")
def stats(session: Session = Depends(get_session)) -> dict[str, Any]:
    return service.get_stats(session)


@router.get("/{item_id}", summary="在线商品详情")
def get_online_product(item_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    return item


@router.post("/sync", summary="全量同步店铺商品")
def sync_online_products(body: SyncRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    client_id, api_key, store_name, store_pk = service.get_store_info(session, body.storeId)
    if not client_id:
        raise HTTPException(status_code=401, detail="未配置 Ozon API 凭证，请先在店铺管理中添加 API Key 并设为已授权")

    try:
        all_items = ozon_client.list_all_products(
            client_id=client_id, api_key=api_key, status_filter=body.statusFilter
        )
    except OzonAPIError as exc:
        raise _ozon_error(exc, "拉取商品列表失败") from exc

    if body.limit:
        all_items = all_items[: body.limit]
    total = len(all_items)

    if total == 0:
        orphan_deleted = 0
        if not body.statusFilter:
            orphan_deleted = service.cleanup_orphans(session, [], store_id=store_pk)
        return {
            "total": 0,
            "synced": 0,
            "inserted": 0,
            "updated": 0,
            "failed": 0,
            "orphanDeleted": orphan_deleted,
            "storeId": body.storeId,
            "storeName": store_name,
        }

    product_ids = [item.get("product_id") for item in all_items if item.get("product_id")]
    list_items_by_id = {str(item.get("product_id")): item for item in all_items if item.get("product_id")}
    synced = inserted = updated = failed = 0

    for start in range(0, len(product_ids), 100):
        batch = product_ids[start : start + 100]
        try:
            info_list = ozon_client.get_product_info_list(batch, client_id=client_id, api_key=api_key)
        except OzonAPIError as exc:
            print(f"[在线商品同步] 第 {start}-{start + len(batch)} 批获取详情失败: {exc.message}")
            failed += len(batch)
            continue

        rating_by_sku: dict[str, dict[str, Any]] = {}
        try:
            rating_rows = ozon_client.get_product_content_ratings(
                [info.get("sku") for info in info_list if info.get("sku")],
                client_id=client_id,
                api_key=api_key,
            )
            rating_by_sku = {str(row.get("sku", "")): row for row in rating_rows}
        except OzonAPIError as exc:
            print(f"[在线商品同步] 内容评分拉取失败（不影响商品同步）: {exc.message}")

        for ozon_info in info_list:
            try:
                ozon_info = dict(ozon_info)
                ozon_info.update(
                    {
                        k: v
                        for k, v in list_items_by_id.get(str(ozon_info.get("id")), {}).items()
                        if k not in ("product_id", "offer_id") and v not in (None, "")
                    }
                )
                score_row = rating_by_sku.get(str(ozon_info.get("sku", "")))
                if score_row:
                    ozon_info["content_rating"] = score_row.get("rating", score_row.get("score"))
                local_data = service.from_ozon_info(ozon_info, store_name=store_name, store_id=store_pk)
                existing = service.find_by_ozon_product_id(session, local_data.get("ozon_product_id", ""))
                service.upsert(session, local_data)
                if existing:
                    updated += 1
                else:
                    inserted += 1
                synced += 1
            except Exception as exc:
                print(f"[在线商品同步] upsert 失败 (product_id={ozon_info.get('id')}): {exc}")
                failed += 1

    valid_ozon_ids = [str(pid) for pid in product_ids if pid]
    orphan_deleted = 0
    if not body.statusFilter:
        try:
            orphan_deleted = service.cleanup_orphans(session, valid_ozon_ids, store_id=store_pk)
        except Exception as exc:
            print(f"[在线商品同步] 清理残留商品失败（非致命）: {exc}")

    return {
        "total": total,
        "synced": synced,
        "inserted": inserted,
        "updated": updated,
        "failed": failed,
        "orphanDeleted": orphan_deleted,
        "storeId": body.storeId,
        "storeName": store_name,
    }


@router.post("/{item_id}/sync", summary="同步单个在线商品")
def sync_single_online_product(item_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    product_id = item.get("ozonProductId") or item.get("productId")
    if not product_id:
        raise HTTPException(status_code=400, detail="该商品无 Ozon 商品 ID，无法同步")

    client_id, api_key, store_name, store_pk = service.get_store_info(session, item.get("storeId"))
    if not client_id:
        raise HTTPException(status_code=401, detail="未配置 Ozon API 凭证")

    try:
        ozon_info = ozon_client.get_product_info(product_id=product_id, client_id=client_id, api_key=api_key)
    except OzonAPIError as exc:
        raise _ozon_error(exc, "同步失败") from exc
    if not ozon_info:
        raise HTTPException(status_code=404, detail="Ozon 未返回商品信息")

    try:
        sku = ozon_info.get("sku")
        rows = ozon_client.get_product_content_ratings([sku] if sku else [], client_id=client_id, api_key=api_key)
        if rows:
            ozon_info["content_rating"] = rows[0].get("rating", rows[0].get("score"))
    except OzonAPIError as exc:
        print(f"[在线商品同步] 单品内容评分拉取失败（不影响同步）: {exc.message}")

    local_data = service.from_ozon_info(
        ozon_info, store_name=store_name or item.get("store", ""), store_id=store_pk or item.get("storeId")
    )
    # 保留本地用户编辑字段
    for key in ["publisher", "note", "group", "rating", "sourceId", "sourceLink", "sourceName", "mergeNo", "platformSku"]:
        if item.get(key):
            local_data[key] = item[key]
    return service.upsert(session, local_data)


@router.put("/{item_id}", summary="更新本地商品字段")
def update_online_product(item_id: int, body: ProductUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    updated = service.update_local(session, item_id, body.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    return updated


@router.put("/{item_id}/price", summary="更新价格并推送 Ozon")
def update_online_product_price(item_id: int, body: PriceUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    offer_id = item.get("ozonOfferId") or item.get("sku")
    if not offer_id:
        raise HTTPException(status_code=400, detail="该商品无 Ozon offer_id，无法更新价格")

    client_id, api_key, _, _ = service.get_store_info(session, item.get("storeId"))
    if not client_id:
        raise HTTPException(status_code=401, detail="未配置 Ozon API 凭证")

    old_price = body.oldPrice if body.oldPrice is not None else body.originalPrice
    price_item: dict[str, Any] = {"offer_id": str(offer_id), "price": {"price": f"{body.price:.2f}"}}
    if old_price and old_price > 0:
        price_item["price"]["old_price"] = f"{old_price:.2f}"
    try:
        ozon_client.update_prices([price_item], client_id=client_id, api_key=api_key)
    except OzonAPIError as exc:
        raise _ozon_error(exc, "推送到 Ozon 失败") from exc

    updated = service.update_local(session, item_id, {"price": body.price, "originalPrice": old_price or 0})
    return updated or {}


@router.put("/{item_id}/stock", summary="更新库存并推送 Ozon")
def update_online_product_stock(item_id: int, body: StockUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    offer_id = item.get("ozonOfferId") or item.get("sku")
    if not offer_id:
        raise HTTPException(status_code=400, detail="该商品无 Ozon offer_id，无法更新库存")

    client_id, api_key, _, _ = service.get_store_info(session, item.get("storeId"))
    if not client_id:
        raise HTTPException(status_code=401, detail="未配置 Ozon API 凭证")
    try:
        ozon_client.update_stocks(
            [{"offer_id": str(offer_id), "stock": body.stock}],
            client_id=client_id,
            api_key=api_key,
        )
    except OzonAPIError as exc:
        raise _ozon_error(exc, "推送到 Ozon 失败") from exc

    updated = service.update_local(session, item_id, {"stock": body.stock})
    return updated or {}


@router.post("/batch/update", summary="批量更新本地字段")
def batch_update(body: BatchUpdate, session: Session = Depends(get_session)) -> dict[str, int]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="ids 必须是非空数组")
    if not body.updates:
        raise HTTPException(status_code=400, detail="updates 不能为空")
    return {"affected": service.batch_update(session, body.ids, body.updates)}


@router.post("/batch/delete", summary="批量删除本地商品")
def batch_delete(body: BatchDelete, session: Session = Depends(get_session)) -> dict[str, int]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="ids 必须是非空数组")
    return {"deleted": service.batch_delete(session, body.ids)}


@router.delete("/{item_id}", summary="删除本地商品")
def delete_online_product(item_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    if not service.delete_one(session, item_id):
        raise HTTPException(status_code=404, detail="在线商品不存在")
    return {"message": "商品已删除"}


@router.post("/sync-content-scores", summary="同步内容评分")
def sync_content_scores(session: Session = Depends(get_session)) -> dict[str, int]:
    products, _ = service.find_all(session, page=1, page_size=100000)
    by_store: dict[Any, list[dict[str, Any]]] = {}
    for product in products:
        by_store.setdefault(product.get("storeId"), []).append(product)

    updated = unrated = failed = 0
    for store_id, store_products in by_store.items():
        client_id, api_key, _, _ = service.get_store_info(session, store_id)
        if not client_id:
            failed += len(store_products)
            continue
        for start in range(0, len(store_products), 100):
            batch = store_products[start : start + 100]
            try:
                info_rows = ozon_client.get_product_info_list(
                    [p.get("ozonProductId") or p.get("productId") for p in batch],
                    client_id=client_id,
                    api_key=api_key,
                )
                sku_to_product = {str(row.get("sku")): None for row in info_rows if row.get("sku")}
                ratings = ozon_client.get_product_content_ratings(list(sku_to_product), client_id=client_id, api_key=api_key)
                rating_by_sku = {str(row.get("sku")): row.get("rating") for row in ratings}
                info_by_id = {str(row.get("id")): row for row in info_rows if row.get("id")}
                for product in batch:
                    info = info_by_id.get(str(product.get("ozonProductId") or product.get("productId"))) or {}
                    score = rating_by_sku.get(str(info.get("sku")))
                    if score is None:
                        unrated += 1
                        continue
                    service.upsert(
                        session,
                        {
                            "ozon_product_id": product.get("ozonProductId") or product.get("productId"),
                            "content_score": float(score),
                            "last_synced_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        },
                    )
                    updated += 1
            except (OzonAPIError, ValueError, TypeError) as exc:
                print(f"[内容评分同步] 批次失败: {exc}")
                failed += len(batch)
    return {"total": len(products), "updated": updated, "unrated": unrated, "failed": failed}


@router.get("/{item_id}/edit-data", summary="在线商品反向编辑数据")
def get_edit_data(item_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    try:
        return reverse.load_edit_data(session, item)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except (OzonAPIError, ValueError) as exc:
        message = exc.message if isinstance(exc, OzonAPIError) else str(exc)
        status = getattr(exc, "status_code", None) or 502
        raise HTTPException(status_code=status, detail=f"Ozon 商品反向读取失败: {message}") from exc


@router.put("/{item_id}/edit-data", summary="提交在线商品反向编辑")
def save_edit_data(
    item_id: int,
    body: dict[str, Any],
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    item = service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="在线商品不存在")
    try:
        result = reverse.submit_edit_data(session, item, dict(body or {}))
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except (OzonAPIError, ValueError) as exc:
        message = exc.message if isinstance(exc, OzonAPIError) else str(exc)
        status = getattr(exc, "status_code", None) or 502
        raise HTTPException(status_code=status, detail=f"Ozon 更新失败: {message}") from exc
    return {**result, "message": "已提交 Ozon 更新"}
