"""在线商品服务。

自旧 models/online_product.py 平移：Ozon 详情 → 本地字段转换（from_ozon_info，
兼容 v2/v3 响应）、字段名映射（grp/original_price ↔ group/originalPrice）、
分页筛选、upsert 去重、孤儿清理，全部语义保留。

跨模块依赖说明：店铺名/凭据来自 store 模块（读依赖，已文档化）；
Ozon HTTP 调用走 erp.shared.ozon_client。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ...shared.ozon_client import map_ozon_status_to_frontend
from ..store import service as store_service
from .models import OnlineProduct

# DB 列名 → 前端字段名（仅列名不同的字段）
_DB_TO_FRONTEND = {
    "grp": "group",
    "original_price": "originalPrice",
    "source_id": "sourceId",
    "product_id": "productId",
    "merge_no": "mergeNo",
    "sku_id": "skuId",
    "platform_sku": "platformSku",
    "source_link": "sourceLink",
    "source_name": "sourceName",
    "store_id": "storeId",
    "ozon_product_id": "ozonProductId",
    "ozon_offer_id": "ozonOfferId",
    "ozon_status": "ozonStatus",
    "last_synced_at": "lastSyncedAt",
    "content_score": "contentScore",
    "created_at": "createdAt",
    "updated_at": "updatedAt",
}
_FRONTEND_TO_DB = {v: k for k, v in _DB_TO_FRONTEND.items()}

EDITABLE_FIELDS = {
    "group", "rating", "status", "price", "originalPrice", "stock",
    "note", "publisher", "category",
}
BATCH_EDITABLE_FIELDS = {"group", "rating", "status", "note", "publisher"}

STATUS_ORDER = ["onsale", "ready", "reviewing", "rejected", "offline", "archived"]


class OnlineProductError(ValueError):
    """业务错误，router 层转为 HTTP 4xx。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def row_dict(row: OnlineProduct) -> dict[str, Any]:
    data = {c.name: getattr(row, c.name) for c in row.__table__.columns}
    return {_DB_TO_FRONTEND.get(key, key): value for key, value in data.items()}


def _parse_price(value: Any) -> float:
    if value is None or value == "":
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _extract_content_score(data: dict[str, Any]) -> float | None:
    for key in ("content_score", "content_rating_score", "content_rating"):
        value = data.get(key)
        if isinstance(value, dict):
            value = value.get("value") or value.get("score") or value.get("rating")
        try:
            return float(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            continue
    return None


def from_ozon_info(
    ozon_info: dict[str, Any], store_name: str = "", store_id: int | None = None, publisher: str = ""
) -> dict[str, Any]:
    """Ozon /v3/product/info 详情 → 本地字段结构（兼容 v2/v3 两种响应格式）。"""
    raw_price = ozon_info.get("price")
    if isinstance(raw_price, dict):
        price = _parse_price(raw_price.get("price"))
        old_price = _parse_price(raw_price.get("old_price"))
        marketing_price = _parse_price(raw_price.get("marketing_price"))
    else:
        price = _parse_price(raw_price)
        old_price = _parse_price(ozon_info.get("old_price"))
        marketing_price = _parse_price(ozon_info.get("min_price"))

    raw_stocks = ozon_info.get("stocks", []) or []
    if isinstance(raw_stocks, dict):
        stock_list = raw_stocks.get("stocks", []) or []
        total_present = sum(int(s.get("present", 0) or 0) for s in stock_list if isinstance(s, dict))
    elif isinstance(raw_stocks, list):
        total_present = sum(int(s.get("present", 0) or 0) for s in raw_stocks if isinstance(s, dict))
    else:
        total_present = 0

    sources = ozon_info.get("sources", []) or []
    sales = sum(int(s.get("count", 0) or 0) for s in sources if isinstance(s, dict))

    if ozon_info.get("is_archived") or ozon_info.get("archived"):
        raw_status = "archived"
    elif ozon_info.get("errors"):
        raw_status = "failed"
    elif ozon_info.get("is_fbo_visible") or ozon_info.get("is_fbs_visible"):
        raw_status = "visible"
    else:
        raw_status = ozon_info.get("status", "") or ozon_info.get("visibility", "") or ""
    if isinstance(raw_status, dict):
        raw_status = raw_status.get("state") or raw_status.get("status") or raw_status.get("name") or ""
    ozon_status = raw_status
    if not ozon_status:
        if ozon_info.get("is_archived"):
            ozon_status = "archived"
        elif ozon_info.get("errors"):
            ozon_status = "failed"
        else:
            ozon_status = "active"
    frontend_status = map_ozon_status_to_frontend(ozon_status)

    ozon_product_id = str(ozon_info.get("id", "") or "")
    offer_id = str(ozon_info.get("offer_id", "") or "")

    primary_image = ozon_info.get("primary_image", "") or ""
    if isinstance(primary_image, list):
        primary_image = primary_image[0] if primary_image else ""
    if not primary_image:
        images = ozon_info.get("images", []) or []
        if images:
            primary_image = images[0] if isinstance(images[0], str) else (images[0].get("file_name") or "")

    category_id = ozon_info.get("description_category_id") or ozon_info.get("category_id", "")

    return {
        "sku": offer_id,
        "title": ozon_info.get("name", "") or "",
        "image": primary_image,
        "status": frontend_status,
        "price": price,
        "original_price": old_price or marketing_price,
        "sales": sales,
        "stock": total_present,
        "category": f"Ozon类目#{category_id}" if category_id else "",
        "store": store_name,
        "publisher": publisher,
        "time": _now(),
        "product_id": ozon_product_id,
        "ozon_product_id": ozon_product_id,
        "ozon_offer_id": offer_id,
        "store_id": store_id,
        "ozon_status": ozon_status,
        "content_score": _extract_content_score(ozon_info),
        "last_synced_at": _now(),
    }


# ===== 查询 =====


def find_all(
    session: Session,
    filters: dict[str, Any] | None = None,
    page: int = 1,
    page_size: int = 50,
    keyword: str = "",
) -> tuple[list[dict[str, Any]], int]:
    filters = filters or {}
    stmt = select(OnlineProduct)
    if filters.get("status"):
        stmt = stmt.where(OnlineProduct.status == filters["status"])
    if filters.get("group"):
        stmt = stmt.where(OnlineProduct.grp == filters["group"])
    if filters.get("rating"):
        stmt = stmt.where(OnlineProduct.rating == filters["rating"])
    if filters.get("store"):
        stmt = stmt.where(OnlineProduct.store == filters["store"])
    if filters.get("storeId"):
        stmt = stmt.where(OnlineProduct.store_id == int(filters["storeId"]))
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            (OnlineProduct.title.ilike(like))
            | (OnlineProduct.sku.ilike(like))
            | (OnlineProduct.note.ilike(like))
            | (OnlineProduct.product_id.ilike(like))
            | (OnlineProduct.ozon_offer_id.ilike(like))
        )

    total = int(session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = session.scalars(
        stmt.order_by(OnlineProduct.updated_at.desc()).limit(page_size).offset((page - 1) * page_size)
    ).all()
    return [row_dict(row) for row in rows], total


def find_by_id(session: Session, item_id: int) -> dict[str, Any] | None:
    try:
        pk = int(item_id)
    except (TypeError, ValueError):
        return None
    row = session.get(OnlineProduct, pk)
    return row_dict(row) if row else None


def _find_row(session: Session, item_id: int) -> OnlineProduct | None:
    try:
        pk = int(item_id)
    except (TypeError, ValueError):
        return None
    return session.get(OnlineProduct, pk)


def find_by_ozon_product_id(session: Session, ozon_product_id: str) -> OnlineProduct | None:
    if not ozon_product_id:
        return None
    return session.scalar(
        select(OnlineProduct).where(OnlineProduct.ozon_product_id == str(ozon_product_id))
    )


def get_stats(session: Session) -> dict[str, Any]:
    rows = session.execute(
        select(OnlineProduct.status, func.count()).group_by(OnlineProduct.status)
    ).all()
    stats = {key: 0 for key in STATUS_ORDER}
    for status, cnt in rows:
        stats[status] = cnt
    return {"stats": stats, "total": sum(stats.values())}


def count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(OnlineProduct)) or 0)


# ===== 写入 =====


def upsert(session: Session, data: dict[str, Any]) -> dict[str, Any]:
    """按 ozon_product_id 去重插入/更新；已存在时仅合并提供的非 None 字段。"""
    ozon_pid = str(data.get("ozon_product_id") or "").strip()
    if not ozon_pid:
        ozon_pid = str(data.get("ozon_offer_id") or "").strip()

    row = find_by_ozon_product_id(session, ozon_pid) if ozon_pid else None
    if row:
        obj = row
        for key, value in data.items():
            if value is None:
                continue
            setattr(obj, _FRONTEND_TO_DB.get(key, key), value)
        obj.updated_at = datetime.now()
        session.flush()
        return row_dict(obj)

    obj = OnlineProduct()
    for key, value in data.items():
        if value is None:
            continue
        setattr(obj, _FRONTEND_TO_DB.get(key, key), value)
    session.add(obj)
    session.flush()
    return row_dict(obj)


def update_local(session: Session, item_id: int, update_data: dict[str, Any]) -> dict[str, Any] | None:
    """更新本地字段（仅 EDITABLE_FIELDS 白名单），不推 Ozon。"""
    row = _find_row(session, item_id)
    if not row:
        return None
    for key, value in update_data.items():
        if key not in EDITABLE_FIELDS:
            continue
        setattr(row, _FRONTEND_TO_DB.get(key, key), value)
    row.updated_at = datetime.now()
    session.flush()
    return row_dict(row)


def batch_update(session: Session, ids: list[int], updates: dict[str, Any]) -> int:
    filtered = {k: v for k, v in updates.items() if k in BATCH_EDITABLE_FIELDS}
    if not ids or not filtered:
        return 0
    affected = 0
    for row in session.scalars(
        select(OnlineProduct).where(OnlineProduct.id.in_([int(i) for i in ids]))
    ):
        for key, value in filtered.items():
            setattr(row, _FRONTEND_TO_DB.get(key, key), value)
        row.updated_at = datetime.now()
        affected += 1
    session.flush()
    return affected


def delete_one(session: Session, item_id: int) -> bool:
    row = _find_row(session, item_id)
    if not row:
        return False
    session.delete(row)
    session.flush()
    return True


def batch_delete(session: Session, ids: list[int]) -> int:
    if not ids:
        return 0
    result = session.execute(
        delete(OnlineProduct).where(OnlineProduct.id.in_([int(i) for i in ids]))
    )
    return result.rowcount or 0


def cleanup_orphans(
    session: Session, valid_ozon_ids: list[str], store_id: int | None = None
) -> int:
    """删除已不在 Ozon 店铺中的本地残留（仅限同一店铺范围）。"""
    if not valid_ozon_ids:
        if store_id:
            result = session.execute(
                delete(OnlineProduct).where(OnlineProduct.store_id == store_id)
            )
            return result.rowcount or 0
        return 0

    stmt = delete(OnlineProduct).where(
        OnlineProduct.ozon_product_id != "",
        ~OnlineProduct.ozon_product_id.in_([str(x) for x in valid_ozon_ids]),
    )
    if store_id:
        stmt = stmt.where(OnlineProduct.store_id == store_id)
    result = session.execute(stmt)
    return result.rowcount or 0


# ===== 店铺信息（store 模块读依赖） =====


def get_store_info(session: Session, store_id: Any = None) -> tuple[str | None, str | None, str, int | None]:
    """返回 (client_id, api_key, store_name, store_pk)。"""
    store = None
    if store_id:
        try:
            store = store_service.find_by_id(session, int(store_id))
        except (TypeError, ValueError):
            store = None
        if not store:
            store = store_service.find_by_store_id(session, str(store_id))
    else:
        stores = store_service.find_all(session, auth_status="active")
        store = stores[0] if stores else None
    if not store:
        return None, None, "", None
    client_id = store.client_id or store.store_id
    api_key = _decrypt(store.api_key)
    if not client_id or not api_key:
        return None, None, "", store.id
    return str(client_id), api_key, store.alias or store.store_id or "", store.id


def _decrypt(value: str | None) -> str | None:
    from ...shared.security import decrypt_secret

    return decrypt_secret(value)
