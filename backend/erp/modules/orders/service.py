"""订单模块服务：Ozon FBS 订单拉取、落库、查询与统计。

口径：
  * 订单 = Ozon posting；按 (store_id, posting_number) 幂等 upsert；
  * 拉取按店铺逐个进行（各店独立 api_key）；
  * 金额取 posting 的 products 汇总价；币种取该店 currency。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from ..store.models import Store
from .models import OzonOrder


class OrderError(ValueError):
    """订单业务错误，router 转 4xx。"""


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    # Ozon 返回 ISO8601（带 Z / 时区）
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _money(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _extract_items(posting: dict[str, Any]) -> tuple[list[dict[str, Any]], int, str, float]:
    """从 posting 抽出商品明细、数量、名称摘要、金额汇总。"""
    products = posting.get("products") or []
    items: list[dict[str, Any]] = []
    count = 0
    names: list[str] = []
    total = 0.0
    for p in products:
        if not isinstance(p, dict):
            continue
        qty = int(p.get("quantity") or 0)
        price = _money(p.get("price"))
        count += qty
        name = str(p.get("name") or "")
        if name:
            names.append(f"{name}×{qty}" if qty else name)
        total += price * qty
        items.append({
            "name": name,
            "offerId": p.get("offer_id") or "",
            "sku": p.get("sku") or "",
            "quantity": qty,
            "price": price,
            "currency": p.get("currency_code") or "",
        })
    summary = "；".join(names[:3])
    if len(names) > 3:
        summary += f" 等{len(names)}种"
    return items, count, summary, round(total, 2)


def _extract_customer(posting: dict[str, Any]) -> str:
    # 不同版本字段位置不一，尽量兼容
    for key in ("customer", "addressee", "recipient"):
        obj = posting.get(key)
        if isinstance(obj, dict):
            name = obj.get("name") or " ".join(
                x for x in (obj.get("first_name"), obj.get("last_name")) if x
            )
            if name:
                return str(name)
    return ""


def _extract_tracking(posting: dict[str, Any]) -> tuple[str, str, bool]:
    tracking = posting.get("tracking_number") or ""
    method = ""
    express = False
    delivery = posting.get("delivery_method")
    if isinstance(delivery, dict):
        method = str(delivery.get("name") or "")
        express = bool(delivery.get("tpl_provider_id") or delivery.get("is_express"))
    if not method:
        method = str(posting.get("delivery_method_name") or "")
    return str(tracking), method, express


def upsert_posting(session: Session, store: Store, posting: dict[str, Any]) -> OzonOrder:
    """把一条 posting 幂等写入本地订单表。"""
    posting_number = str(posting.get("posting_number") or "").strip()
    if not posting_number:
        raise OrderError("posting 缺少 posting_number")

    items, count, summary, total = _extract_items(posting)
    tracking, method, express = _extract_tracking(posting)
    status = str(posting.get("status") or "")

    row = session.scalar(
        select(OzonOrder).where(
            OzonOrder.store_id == store.id,
            OzonOrder.posting_number == posting_number,
        )
    )
    if row is None:
        row = OzonOrder(store_id=store.id, posting_number=posting_number)
        session.add(row)

    row.store_name = store.alias or ""
    row.client_id = store.client_id or store.store_id
    row.order_id = str(posting.get("order_id") or "")
    row.order_number = str(posting.get("order_number") or "")
    row.status = status
    row.status_label = ozon_client.map_order_status_label(status)
    row.substatus = str(posting.get("substatus") or "")
    row.products_count = count
    row.items_summary = summary
    row.items_json = items
    row.total_price = total
    row.currency = str(posting.get("currency_code") or store.currency or "RUB")
    row.customer_name = _extract_customer(posting)
    row.tracking_number = tracking
    row.delivery_method = method
    row.is_express = 1 if express else 0
    row.created_at_ozon = _parse_dt(posting.get("created_at") or posting.get("in_process_at"))
    row.in_process_at = _parse_dt(posting.get("in_process_at"))
    row.shipment_date = _parse_dt(posting.get("shipment_date"))
    row.delivering_date = _parse_dt(posting.get("delivering_date"))
    row.raw_json = posting
    row.last_synced_at = datetime.now()
    session.flush()
    return row


def _target_stores(session: Session, store_id: Any = None) -> list[Store]:
    if store_id not in (None, ""):
        store = session.scalar(select(Store).where(Store.store_id == str(store_id).strip()))
        if not store and str(store_id).isdigit():
            store = session.get(Store, int(store_id))
        if not store:
            raise OrderError(f"店铺不存在: {store_id}")
        return [store]
    return list(session.scalars(
        select(Store).where(Store.client_id.is_not(None), Store.api_key.is_not(None)).order_by(Store.id.asc())
    ))


def sync_orders(
    session: Session,
    *,
    store_id: Any = None,
    days: int = 14,
    statuses: list[str] | None = None,
    max_items: int = 1000,
) -> dict[str, Any]:
    """按店铺拉取 Ozon 订单并落库。逐店容错，单店失败不影响其余。"""
    stores = _target_stores(session, store_id)
    now = datetime.utcnow()
    since = (now - timedelta(days=max(1, int(days)))).strftime("%Y-%m-%dT%H:%M:%SZ")
    to = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    results: list[dict[str, Any]] = []
    total_rows = 0
    for store in stores:
        client_id = store.client_id or store.store_id
        api_key = store.api_key  # 解密在 ozon_client 侧 provider，这里用密文时无法直接调用
        # 通过 store service 解出明文凭据
        from ..store import service as store_service

        cred_cid, cred_key = store_service.get_store_credentials(session, store.id)
        if not cred_cid or not cred_key:
            results.append({"storeId": store.store_id, "alias": store.alias, "ok": False, "error": "缺少 API 凭据"})
            continue
        try:
            postings = ozon_client.list_all_postings(
                since=since, to=to, statuses=statuses, max_items=max_items,
                client_id=cred_cid, api_key=cred_key,
            )
            for posting in postings:
                upsert_posting(session, store, posting)
            total_rows += len(postings)
            results.append({
                "storeId": store.store_id, "alias": store.alias, "ok": True, "count": len(postings),
            })
        except OzonAPIError as exc:
            results.append({"storeId": store.store_id, "alias": store.alias, "ok": False, "error": str(exc)})
    session.flush()
    return {"total": total_rows, "stores": results, "since": since}


def list_orders(
    session: Session,
    *,
    store_id: Any = None,
    status: str = "",
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    stmt = select(OzonOrder)
    if store_id not in (None, ""):
        stmt = stmt.where(OzonOrder.store_id == int(store_id))
    if status:
        stmt = stmt.where(OzonOrder.status == status)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            (OzonOrder.posting_number.ilike(like))
            | (OzonOrder.order_number.ilike(like))
            | (OzonOrder.items_summary.ilike(like))
            | (OzonOrder.customer_name.ilike(like))
            | (OzonOrder.tracking_number.ilike(like))
        )
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = max(1, int(page))
    page_size = min(max(int(page_size), 1), 200)
    rows = session.scalars(
        stmt.order_by(OzonOrder.created_at_ozon.desc().nullslast(), OzonOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "list": [order_dict(r) for r in rows],
        "total": total,
        "page": page,
        "pageSize": page_size,
    }


def order_stats(session: Session) -> dict[str, Any]:
    rows = session.execute(
        select(OzonOrder.status, func.count()).group_by(OzonOrder.status)
    ).all()
    by_status = {str(s or ""): int(c) for s, c in rows}
    total = sum(by_status.values())
    # 中文标签聚合，便于前端标签页
    labeled: dict[str, int] = {}
    for status, count in by_status.items():
        labeled[ozon_client.map_order_status_label(status)] = labeled.get(
            ozon_client.map_order_status_label(status), 0
        ) + count
    return {"total": total, "byStatus": by_status, "byLabel": labeled}


def order_dict(row: OzonOrder) -> dict[str, Any]:
    return {
        "id": row.id,
        "storeId": row.store_id,
        "storeName": row.store_name,
        "clientId": row.client_id,
        "postingNumber": row.posting_number,
        "orderNumber": row.order_number,
        "status": row.status,
        "statusLabel": row.status_label,
        "substatus": row.substatus,
        "productsCount": row.products_count,
        "itemsSummary": row.items_summary,
        "items": row.items_json or [],
        "totalPrice": row.total_price,
        "currency": row.currency,
        "customerName": row.customer_name,
        "trackingNumber": row.tracking_number,
        "deliveryMethod": row.delivery_method,
        "isExpress": bool(row.is_express),
        "createdAtOzon": row.created_at_ozon.isoformat(sep=" ", timespec="seconds") if row.created_at_ozon else None,
        "deliveringDate": row.delivering_date.isoformat(sep=" ", timespec="seconds") if row.delivering_date else None,
        "lastSyncedAt": row.last_synced_at.isoformat(sep=" ", timespec="seconds") if row.last_synced_at else None,
    }
