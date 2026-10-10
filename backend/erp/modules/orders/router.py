"""订单模块 API：订单列表、统计、拉取同步、发货/取消。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from ..store import service as store_service
from ..store.models import Store
from ...shared import ozon_client
from ...shared.ozon_client import OzonAPIError
from . import service

router = APIRouter(prefix="/api/orders", tags=["orders"])


class SyncRequest(BaseModel):
    storeId: str | None = None
    days: int = Field(default=14, ge=1, le=90)
    statuses: list[str] | None = None
    maxItems: int = Field(default=1000, ge=1, le=5000)


class ShipRequest(BaseModel):
    storeId: str | None = None


class CancelRequest(BaseModel):
    storeId: str | None = None
    cancelReasonId: int = 352


@router.get("", summary="订单列表")
def list_orders(
    storeId: str = "",
    status: str = "",
    keyword: str = "",
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=200),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return service.list_orders(
        session, store_id=storeId or None, status=status, keyword=keyword,
        page=page, page_size=pageSize,
    )


@router.get("/stats", summary="订单状态统计")
def order_stats(session: Session = Depends(get_session)) -> dict[str, Any]:
    return service.order_stats(session)


@router.get("/stores", summary="用于订单页的店铺下拉")
def order_stores(session: Session = Depends(get_session)) -> dict[str, Any]:
    rows = session.query(Store).order_by(Store.id.asc()).all()
    return {
        "list": [
            {"id": s.id, "storeId": s.store_id, "alias": s.alias, "currency": s.currency}
            for s in rows
        ]
    }


@router.post("/sync", summary="拉取并同步店铺订单")
def sync_orders(body: SyncRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.sync_orders(
            session, store_id=body.storeId, days=body.days,
            statuses=body.statuses, max_items=body.maxItems,
        )
    except service.OrderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _cred(session: Session, store_id: Any) -> tuple[str, str]:
    cid, key = store_service.get_store_credentials(session, store_id)
    if not cid or not key:
        raise HTTPException(status_code=400, detail="店铺缺少有效的 API 凭据")
    return cid, key


@router.post("/{posting_number}/ship", summary="标记订单发货")
def ship_order(
    posting_number: str,
    body: ShipRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    cid, key = _cred(session, body.storeId)
    try:
        result = ozon_client.ship_posting(posting_number, client_id=cid, api_key=key)
    except OzonAPIError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "已提交发货", "result": result}


@router.post("/{posting_number}/cancel", summary="取消订单")
def cancel_order(
    posting_number: str,
    body: CancelRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    cid, key = _cred(session, body.storeId)
    try:
        result = ozon_client.cancel_posting(
            posting_number, cancel_reason_id=body.cancelReasonId, client_id=cid, api_key=key
        )
    except OzonAPIError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "已提交取消", "result": result}
