"""商品池 API：采集箱、收藏、选品规则。

新接口使用 /api/products、/api/selection/*，保持旧前端字段名；
发布专用动作待 publish 模块迁入后接通，避免重复实现发布逻辑。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import service

router = APIRouter(tags=["catalog"])


class CollectRequest(BaseModel):
    data: dict[str, Any]


class ProductUpdate(BaseModel):
    data: dict[str, Any]


class ProductBatchUpdate(BaseModel):
    ids: list[str]
    updates: dict[str, Any]


class ProductBatchDelete(BaseModel):
    ids: list[str]


class FavoriteToggle(BaseModel):
    sku: str
    productInfo: dict[str, Any] = Field(default_factory=dict)
    status: bool | None = None


class RuleCreate(BaseModel):
    name: str
    label: str = ""
    priority: int = 0
    cardColor: str = ""
    isAutoFavorite: bool = False
    isOpen: bool = False
    conditions: list[Any] | dict[str, Any] = Field(default_factory=list)


@router.get("/api/products", summary="商品池列表")
def list_products(
    page: int = Query(default=1, ge=1),
    # 采集页一次拉 200 条（collect.js:245），放宽上限避免大商品池被 422 截断
    pageSize: int = Query(default=50, le=5000),
    status: str = "",
    group: str = "",
    keyword: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    items, total = service.list_products(session, status=status, group=group, keyword=keyword, page=page, page_size=pageSize)
    return {"list": items, "total": total, "page": page, "pageSize": pageSize}


@router.get("/api/products/stats", summary="商品发布状态统计")
def product_stats(session: Session = Depends(get_session)) -> dict[str, Any]:
    stats = service.product_stats(session)
    return {"stats": stats, "total": sum(stats.values())}


@router.post("/api/products/collect", summary="接收采集商品并去重入库")
def collect_product(body: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        product, existed = service.collect_product(session, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    product["_isExisting"] = existed
    product["_wasPublished"] = bool(product.get("ozonProductId") or product.get("status") == "published")
    return product


# 静态收藏路径必须定义在 /api/products/{product_id} 之前，否则 FastAPI 会把
# "favorites" 当作 product_id 匹配，导致收藏列表永远到不了自己的处理器。
@router.post("/api/products/favorite/toggle", summary="收藏或取消收藏")
def toggle_favorite_early(body: FavoriteToggle, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.toggle_favorite(session, body.sku, body.productInfo, body.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/products/favorite/skus", summary="收藏 SKU 列表")
def favorite_skus_early(session: Session = Depends(get_session)) -> dict[str, Any]:
    skus = service.favorite_skus(session)
    return {"skus": skus, "total": len(skus)}


@router.get("/api/products/favorites", summary="收藏列表")
def favorites_early(
    page: int = Query(default=1, ge=1), pageSize: int = Query(default=10, le=100),
    keyword: str = "", autoFavorite: str = "", session: Session = Depends(get_session)
) -> dict[str, Any]:
    items, total = service.list_favorites(session, keyword=keyword, auto_favorite=autoFavorite, page=page, page_size=pageSize)
    return {"list": items, "total": total, "page": page, "pageSize": pageSize}


@router.delete("/api/products/favorites/{sku}", summary="取消收藏")
def delete_favorite_early(sku: str, session: Session = Depends(get_session)) -> dict[str, str]:
    if not service.delete_favorite(session, sku.strip()):
        raise HTTPException(status_code=404, detail="商品未收藏")
    return {"message": f"已取消收藏 SKU {sku}"}


@router.get("/api/products/{product_id}", summary="商品详情")
def get_product(product_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    product = service.find_by_id(session, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    return product


@router.put("/api/products/{product_id}", summary="更新商品")
def update_product(product_id: str, body: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    product = service.update_product(session, product_id, body)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    return product


@router.delete("/api/products/{product_id}", summary="删除商品")
def delete_product(product_id: str, session: Session = Depends(get_session)) -> dict[str, str]:
    if not service.delete_product(session, product_id):
        raise HTTPException(status_code=404, detail="商品不存在")
    return {"message": "删除成功"}


@router.post("/api/products/batch/delete", summary="批量删除商品")
def batch_delete_products(body: ProductBatchDelete, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="请选择要删除的商品")
    deleted = service.batch_delete_products(session, body.ids)
    return {"deleted": deleted, "message": f"已删除 {deleted} 个商品"}


@router.post("/api/products/batch/update", summary="批量更新商品采集箱字段")
def batch_update_products(body: ProductBatchUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="请选择要更新的商品")
    if not body.updates:
        raise HTTPException(status_code=400, detail="无更新内容")
    updated = service.batch_update_products(session, body.ids, body.updates)
    return {"updated": updated, "message": f"已更新 {updated} 个商品"}


@router.get("/api/products/{product_id}/publish-status", summary="商品发布状态")
def publish_status(product_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    product = service.find_by_id(session, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    return {
        "productId": product["id"], "status": product.get("status", "unpublished"),
        "publishStatus": product.get("publishStatus"), "publishTaskId": product.get("publishTaskId"),
        "ozonProductId": product.get("ozonProductId"), "storeId": product.get("storeId"),
        "title": product.get("title", ""), "price": product.get("price", 0),
        "oldPrice": product.get("oldPrice"), "skuList": product.get("skuList") or [], "skus": product.get("skus") or [],
    }


@router.post("/api/products/{product_id}/prefill-attributes", summary="预填类目属性")
def prefill_attributes(product_id: str):
    raise HTTPException(status_code=501, detail="预填属性依赖 publish 属性引擎，publish 模块迁入后启用")


@router.put("/api/products/{product_id}/update-published", summary="更新已发布商品")
def update_published(product_id: str):
    raise HTTPException(status_code=501, detail="已发布商品的价格库存更新依赖 publish 模块，迁入后启用")


# ===== 收藏 =====


@router.post("/api/products/favorite/toggle", summary="收藏或取消收藏")
def toggle_favorite(body: FavoriteToggle, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.toggle_favorite(session, body.sku, body.productInfo, body.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/products/favorite/skus", summary="收藏 SKU 列表")
def favorite_skus(session: Session = Depends(get_session)) -> dict[str, Any]:
    skus = service.favorite_skus(session)
    return {"skus": skus, "total": len(skus)}


@router.get("/api/products/favorites", summary="收藏列表")
def favorites(
    page: int = Query(default=1, ge=1), pageSize: int = Query(default=10, le=100),
    keyword: str = "", autoFavorite: str = "", session: Session = Depends(get_session)
) -> dict[str, Any]:
    items, total = service.list_favorites(session, keyword=keyword, auto_favorite=autoFavorite, page=page, page_size=pageSize)
    return {"list": items, "total": total, "page": page, "pageSize": pageSize}


@router.delete("/api/products/favorites/{sku}", summary="取消收藏")
def delete_favorite(sku: str, session: Session = Depends(get_session)) -> dict[str, str]:
    if not service.delete_favorite(session, sku.strip()):
        raise HTTPException(status_code=404, detail="商品未收藏")
    return {"message": f"已取消收藏 SKU {sku}"}


# ===== 选品规则 =====


@router.get("/api/selection/rules", summary="选品规则列表")
def list_rules(
    keyword: str = "", isOpen: str = "", autoFavorite: str = "", session: Session = Depends(get_session)
) -> dict[str, Any]:
    items = service.list_rules(session, keyword=keyword, is_open=isOpen, auto_favorite=autoFavorite)
    return {"list": items, "total": len(items)}


@router.post("/api/selection/rules", summary="创建选品规则")
def create_rule(body: RuleCreate, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.create_rule(session, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/api/selection/rules/{rule_id}", summary="更新选品规则")
def update_rule(rule_id: int, body: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body:
        raise HTTPException(status_code=400, detail="请求体不能为空")
    try:
        rule = service.update_rule(session, rule_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not rule:
        raise HTTPException(status_code=404, detail="选品规则不存在")
    return rule


@router.delete("/api/selection/rules/{rule_id}", summary="删除选品规则")
def delete_rule(rule_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    if not service.delete_rule(session, rule_id):
        raise HTTPException(status_code=404, detail="选品规则不存在")
    return {"message": "删除成功"}


@router.post("/api/selection/rules/{rule_id}/toggle", summary="启用或禁用选品规则")
def toggle_rule(rule_id: int, body: dict[str, Any] | None = None, session: Session = Depends(get_session)) -> dict[str, Any]:
    is_open = (body or {}).get("isOpen") if body else None
    rule = service.toggle_rule(session, rule_id, is_open)
    if not rule:
        raise HTTPException(status_code=404, detail="选品规则不存在")
    return rule
