"""店铺管理 API（自旧 store_routes.py 平移，路径保持 /api/stores、/api/shops/lists）。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import service

router = APIRouter(tags=["stores"])


def _get_session_store(session: Session, store_pk: int):
    store = service.find_by_id(session, store_pk)
    if not store:
        raise HTTPException(status_code=404, detail="店铺不存在")
    return store


class StoreCreate(BaseModel):
    storeId: str
    alias: str
    currency: str = "RUB"
    group: str = "默认"
    notifyOn: bool = True
    authType: str = "api"
    clientId: str = ""
    apiKey: str = ""
    authStatus: str = "pending"
    accountId: int | None = None


class StoreUpdate(BaseModel):
    alias: str | None = None
    currency: str | None = None
    group: str | None = None
    notifyOn: bool | None = None
    authType: str | None = None
    clientId: str | None = None
    apiKey: str | None = None
    authStatus: str | None = None
    authTime: str | None = None
    todayLimit: int | None = None


class BatchGroup(BaseModel):
    ids: list[int]
    group: str


class BatchCurrency(BaseModel):
    ids: list[int]
    currency: str


class BatchDelete(BaseModel):
    ids: list[int]


class SetCookies(BaseModel):
    platform: str = "ozon"
    cookies: str
    source: str = ""


@router.get("/api/stores", summary="店铺列表")
def list_stores(
    authStatus: str = "",
    group: str = "",
    keyword: str = "",
    notify: str = "",
    accountId: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stores = service.find_all(
        session,
        account_id=int(accountId) if accountId else None,
        auth_status=authStatus or None,
        store_group=group or None,
        keyword=keyword or None,
    )
    if notify == "on":
        stores = [s for s in stores if s.notify_on == 1]
    elif notify == "off":
        stores = [s for s in stores if s.notify_on == 0]

    return {"list": [service.store_dict(s) for s in stores], "total": len(stores)}


@router.post("/api/stores", summary="添加店铺")
def create_store(body: StoreCreate, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        store = service.create_store(
            session,
            store_id=body.storeId,
            alias=body.alias,
            currency=body.currency,
            store_group=body.group,
            notify_on=body.notifyOn,
            auth_type=body.authType,
            client_id=body.clientId,
            api_key=body.apiKey,
            auth_status=body.authStatus,
            account_id=body.accountId,
        )
    except service.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return service.store_dict(store)


@router.put("/api/stores/batch/group", summary="批量设置分组")
def batch_group(body: BatchGroup, session: Session = Depends(get_session)) -> dict[str, str]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="请选择店铺")
    if not body.group:
        raise HTTPException(status_code=400, detail="请指定分组")
    service.batch_update_group(session, body.ids, body.group)
    return {"message": f"已将 {len(body.ids)} 个店铺移至「{body.group}」"}


@router.put("/api/stores/batch/currency", summary="批量设置币种")
def batch_currency(body: BatchCurrency, session: Session = Depends(get_session)) -> dict[str, str]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="请选择店铺")
    if not body.currency:
        raise HTTPException(status_code=400, detail="请指定币种")
    service.batch_update_currency(session, body.ids, body.currency)
    return {"message": f"已将 {len(body.ids)} 个店铺币种设置为「{body.currency}」"}


@router.post("/api/stores/batch/delete", summary="批量删除店铺")
def batch_delete(body: BatchDelete, session: Session = Depends(get_session)) -> dict[str, str]:
    if not body.ids:
        raise HTTPException(status_code=400, detail="请选择店铺")
    service.batch_delete(session, body.ids)
    return {"message": f"已删除 {len(body.ids)} 个店铺"}


@router.get("/api/stores/groups", summary="分组列表")
def groups(session: Session = Depends(get_session)) -> list[str]:
    return service.get_groups(session)


# 注意：/api/stores/groups 必须注册在 /{store_pk} 之前，FastAPI 按定义顺序匹配


@router.get("/api/shops/lists", summary="店铺精简列表（扩展程序兼容）")
def shops_lists(
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=10, le=100),
    keyword: str = "",
    group: str = "",
    authStatus: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    stores = service.find_all(
        session, store_group=group or None, auth_status=authStatus or None, keyword=keyword or None
    )
    total = len(stores)
    start = (page - 1) * pageSize
    items = [
        {
            "id": s.id,
            "storeId": s.store_id,
            "alias": s.alias,
            "currency": s.currency,
            "storeGroup": s.store_group,
            "authStatus": s.auth_status,
            "todayLimit": s.today_limit,
        }
        for s in stores[start : start + pageSize]
    ]
    return {"list": items, "total": total, "page": page, "pageSize": pageSize}


@router.post("/api/stores/set_cookies", summary="Cookie 绑定（扩展回连）")
def set_cookies(body: SetCookies, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        data = service.set_seller_cookies(session, body.cookies)
    except service.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data["message"] = f"Cookie 绑定成功（店铺ID: {data['storeId'][:4]}****）"
    return data


@router.get("/api/stores/{store_pk}", summary="店铺详情")
def get_store(store_pk: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    return service.store_dict(_get_session_store(session, store_pk))


@router.put("/api/stores/{store_pk}", summary="更新店铺")
def update_store(store_pk: int, body: StoreUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_session_store(session, store_pk)
    updates = body.model_dump(exclude_none=True)
    try:
        store = service.update_store(session, store_pk, updates)
    except service.StoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return service.store_dict(store)


@router.delete("/api/stores/{store_pk}", summary="删除店铺")
def delete_store(store_pk: int, session: Session = Depends(get_session)) -> dict[str, str]:
    _get_session_store(session, store_pk)
    service.delete_store(session, store_pk)
    return {"message": "删除成功"}


@router.post("/api/stores/{store_pk}/refresh-auth", summary="刷新授权")
def refresh_auth(store_pk: int, session: Session = Depends(get_session)) -> dict[str, str]:
    _get_session_store(session, store_pk)
    service.refresh_auth(session, store_pk)
    return {"message": "授权更新成功"}


@router.post("/api/stores/{store_pk}/metrics", summary="刷新店铺指标（密钥过期/上品额度/仓库数/余额）")
def refresh_metrics(store_pk: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.fetch_store_metrics(session, store_pk)
    except service.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/stores/import", summary="批量导入店铺（CSV/XLSX：店铺名称/Client ID/API Key/货币类型）")
async def import_stores(file: UploadFile = File(...), session: Session = Depends(get_session)) -> dict[str, Any]:
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件过大（上限 5 MiB）")
    try:
        rows = _parse_store_rows(file.filename or "", raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not rows:
        raise HTTPException(status_code=400, detail="未解析到任何店铺行")
    if len(rows) > 500:
        raise HTTPException(status_code=400, detail="单次最多 500 家店铺")
    return service.import_stores(session, rows)


def _parse_store_rows(filename: str, raw: bytes) -> list[dict[str, Any]]:
    """解析导入文件：xlsx 用 openpyxl，其余按 CSV/文本（UTF-8 或 GBK）。"""
    name = filename.lower()
    records: list[list[str]] = []
    if name.endswith(".xlsx"):
        try:
            import io
            from openpyxl import load_workbook
        except ImportError:
            raise ValueError("服务器缺少 openpyxl，无法解析 xlsx，请改用 CSV") from None
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        sheet = book.active
        for row in sheet.iter_rows(values_only=True):
            records.append(["" if cell is None else str(cell).strip() for cell in row])
    else:
        text = None
        for encoding in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("文件编码无法识别，请用 UTF-8 或 GBK")
        import csv
        import io
        records = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text))]

    rows: list[dict[str, Any]] = []
    for record in records:
        if not record or not any(record):
            continue
        first = record[0].strip()
        # 跳过表头行
        if first in {"店铺名称", "店铺名", "name", "shop", "店铺"}:
            continue
        rows.append({
            "name": first,
            "clientId": record[1].strip() if len(record) > 1 else "",
            "apiKey": record[2].strip() if len(record) > 2 else "",
            "currency": record[3].strip() if len(record) > 3 else "",
        })
    return rows
