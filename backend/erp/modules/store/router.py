"""店铺管理 API（自旧 store_routes.py 平移，路径保持 /api/stores、/api/shops/lists）。"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import service
from .keeper import get_shared_profile_dir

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
    cookieHeader: str = ""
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
    cookieHeader: str | None = None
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
    ckStatus: str = "",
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

    ck_statuses = service.ck_status_by_client_ids(session, [s.client_id for s in stores if s.client_id])
    if ckStatus:
        stores = [s for s in stores if ck_statuses.get(s.client_id or "", "已失效") == ckStatus]
    return {
        "list": [service.store_dict(s, ck_status=ck_statuses.get(s.client_id or "", "已失效")) for s in stores],
        "total": len(stores),
    }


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
            cookie_header=body.cookieHeader,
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


@router.post("/api/stores/{store_pk}/refresh-auth", summary="刷新店铺授权时间（兼容旧客户端）")
def refresh_auth(store_pk: int, session: Session = Depends(get_session)) -> dict[str, str]:
    _get_session_store(session, store_pk)
    service.refresh_auth(session, store_pk)
    return {"message": "授权时间已更新"}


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
    store = _get_session_store(session, store_pk)
    return service.store_dict(store, ck_status=service.ck_status_for_store(session, store))


@router.put("/api/stores/{store_pk}", summary="更新店铺")
def update_store(store_pk: int, body: StoreUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    _get_session_store(session, store_pk)
    updates = body.model_dump(exclude_none=True)
    # 前端 camelCase → snake_case（UPDATE_FIELDS 用 snake_case）
    if "cookieHeader" in updates:
        updates["cookie_header"] = updates.pop("cookieHeader")
    if "authStatus" in updates:
        updates["auth_status"] = updates.pop("authStatus")
    if "apiKey" in updates:
        updates["api_key"] = updates.pop("apiKey")
    if "authTime" in updates:
        updates["auth_time"] = updates.pop("authTime")
    if "todayLimit" in updates:
        updates["today_limit"] = updates.pop("todayLimit")
    if "accountId" in updates:
        updates["account_id"] = updates.pop("accountId")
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


@router.post("/api/stores/{store_pk}/metrics", summary="刷新店铺指标（密钥过期/上品额度/仓库数/余额）")
def refresh_metrics(store_pk: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.fetch_store_metrics(session, store_pk)
    except service.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/stores/refresh-all-metrics", summary="批量刷新店铺 API 指标")
def refresh_all_metrics(session: Session = Depends(get_session)) -> dict[str, Any]:
    stores = service.find_all(session)
    results: list[dict[str, Any]] = []
    for store in stores:
        if not (store.client_id or store.store_id) or not store.api_key:
            results.append({"storeId": store.store_id, "alias": store.alias, "ok": False, "error": "缺少 API 凭证"})
            continue
        try:
            data = service.fetch_store_metrics(session, store.id)
            results.append({"storeId": store.store_id, "alias": store.alias, "ok": not bool(data.get("metricsError")),
                            "error": data.get("metricsError") or ""})
        except service.StoreError as exc:
            results.append({"storeId": store.store_id, "alias": store.alias, "ok": False, "error": str(exc)})
    return {"total": len(results), "succeeded": sum(1 for item in results if item["ok"]), "results": results}


@router.post("/api/stores/import", summary="批量导入店铺（CSV/XLSX：店铺名称/Client ID/API Key/货币类型/Cookie）")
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
            "cookieHeader": record[4].strip() if len(record) > 4 else "",
        })
    return rows


# ============================================================================
# Ozon 卖家 CK 自动保活与多店池管理 API
# ============================================================================


class SellerShopCreate(BaseModel):
    shopName: str
    clientId: str
    apiKey: str = ""
    warehouseId: str | None = None
    proxyUrl: str | None = None
    profileDir: str | None = None
    cookieHeader: str | None = None
    loginEmail: str | None = None


class SellerShopUpdate(BaseModel):
    shopName: str | None = None
    apiKey: str | None = None
    warehouseId: str | None = None
    proxyUrl: str | None = None
    profileDir: str | None = None
    ckStatus: str | None = None
    cookieHeader: str | None = None
    loginEmail: str | None = None


class CkReportFail(BaseModel):
    clientId: str
    reason: str = ""


class CkManual(BaseModel):
    cookieHeader: str


@router.get("/api/v1/ozon/ck/lease", summary="租借健康店铺 Token（供选品阶段二/爬虫秒级调用）")
@router.get("/api/ozon/ck/lease", summary="租借健康店铺 Token（兼容别名路径）")
def lease_ck_token(
    mode: Literal["rotate", "random", "first"] = "rotate",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        data = service.keeper.lease_token(session, mode=mode)
        return {"code": 200, "data": data}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/v1/ozon/ck/report_fail", summary="上报店铺取数 401 故障（触发熔断与自动流转）")
@router.post("/api/ozon/ck/report_fail", summary="上报店铺取数 401 故障（兼容别名路径）")
def report_ck_fail(
    body: CkReportFail,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        res = service.keeper.report_fail(session, body.clientId, body.reason)
        return {
            "code": 200,
            "message": f"已接收失败上报，店铺 {body.clientId} 状态已更新为 {res['ckStatus']}",
            "data": res,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/ozon/ck/shops", summary="保活池店铺列表与运行监控")
def list_ck_shops(
    status: str = "",
    keyword: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    shops = service.list_seller_shops(session, ck_status=status or None, keyword=keyword or None)
    stats = service.get_seller_shop_stats(session)
    return {
        "list": [service.seller_shop_dict(s) for s in shops],
        "total": len(shops),
        "stats": stats,
    }


@router.post("/api/v1/ozon/ck/shops", summary="添加店铺至保活池")
def add_ck_shop(
    body: SellerShopCreate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        shop = service.create_seller_shop(
            session,
            shop_name=body.shopName,
            client_id=body.clientId,
            api_key=body.apiKey,
            warehouse_id=body.warehouseId,
            proxy_url=body.proxyUrl,
            profile_dir=body.profileDir,
            cookie_header=body.cookieHeader,
            login_email=body.loginEmail,
        )
    except service.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return service.seller_shop_dict(shop)


@router.get("/api/v1/ozon/ck/shops/{shop_id}", summary="获取保活池单店详情")
def get_ck_shop(shop_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    shop = session.get(service.OzonSellerShop, shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    return service.seller_shop_dict(shop)


@router.put("/api/v1/ozon/ck/shops/{shop_id}", summary="更新保活池店铺配置")
def update_ck_shop(
    shop_id: int,
    body: SellerShopUpdate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        shop = service.update_seller_shop(session, shop_id, body.model_dump(exclude_none=True))
    except service.StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return service.seller_shop_dict(shop)


@router.delete("/api/v1/ozon/ck/shops/{shop_id}", summary="从保活池移除店铺")
def delete_ck_shop(shop_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    ok = service.delete_seller_shop(session, shop_id)
    if not ok:
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    return {"message": "已从保活池中移除该店铺"}


@router.post("/api/v1/ozon/ck/shops/{shop_id}/keepalive", summary="手动触发单店静默保活")
async def trigger_shop_keepalive(
    shop_id: int,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    shop = session.get(service.OzonSellerShop, shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    res = await service.keeper.keepalive_shop_async(shop, session=session, headless=True)
    return res


@router.post("/api/v1/ozon/ck/shops/{shop_id}/identity-browser", summary="打开店铺固定身份浏览器并验证卖家数据接口")
def open_ck_identity_browser(shop_id: int) -> dict[str, Any]:
    try:
        return service.keeper.open_identity_browser(shop_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/v1/ozon/ck/shops/{shop_id}/shared-identity-browser", summary="打开共享账号身份浏览器")
def open_shared_ck_identity_browser(
    shop_id: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    """Open one browser for the Ozon login account behind the anchor shop."""
    try:
        return service.keeper.open_shared_identity_browser(shop_id, session=session)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class SharedIdentitySwitchRequest(BaseModel):
    targetShopId: int


@router.post("/api/v1/ozon/ck/shops/{shop_id}/shared-identity-switch", summary="在共享浏览器中切换店铺")
def switch_shared_ck_identity_browser(
    shop_id: int,
    body: SharedIdentitySwitchRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return service.keeper.switch_shared_identity_shop(
            shop_id, body.targetShopId, session=session
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/ozon/ck/shops/{shop_id}/identity-browser", summary="读取固定身份浏览器与卖家接口验证状态")
def get_ck_identity_browser_status(shop_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not session.get(service.OzonSellerShop, shop_id):
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    return service.keeper.identity_browser_status(shop_id)


class IdentityLoginRequest(BaseModel):
    email: str = ""


class IdentityCodeRequest(BaseModel):
    code: str = ""


class MailConfigRequest(BaseModel):
    enabled: bool | None = None
    mode: str | None = None
    pickup_url: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    username: str | None = None
    password: str | None = None
    folder: str | None = None
    sender_contains: str | None = None
    code_regex: str | None = None
    poll_seconds: int | None = None
    poll_interval: int | None = None


@router.post("/api/v1/ozon/ck/shops/{shop_id}/identity-login", summary="点击登录并自动填入邮箱（触发验证码）")
def request_identity_login(
    shop_id: int,
    body: IdentityLoginRequest | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    shop = session.get(service.OzonSellerShop, shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    # 允许本次调用顺带写入/更新登录邮箱；为空时用库里已存邮箱
    email = (body.email if body else "") or ""
    if email.strip():
        shop.login_email = email.strip()
        session.flush()
    else:
        email = shop.login_email or ""
    try:
        return service.keeper.request_identity_login(shop_id, email=email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/ozon/ck/shops/{shop_id}/identity-code", summary="把验证码填入身份浏览器登录页")
def submit_identity_code(
    shop_id: int,
    body: IdentityCodeRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if not session.get(service.OzonSellerShop, shop_id):
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    code = (body.code or "").strip()
    # 未显式传码时，自动从统一接码邮箱取最新验证码
    if not code:
        from . import mail_code

        try:
            result = mail_code.wait_for_code(timeout_seconds=90)
        except mail_code.MailCodeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not result.get("found"):
            raise HTTPException(status_code=404, detail=result.get("message") or "未取到验证码")
        code = result["code"]
    try:
        outcome = service.keeper.submit_identity_code(shop_id, code)
        return {**outcome, "code": code}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/ozon/ck/shops/{shop_id}/identity-screenshot", summary="给身份浏览器截图（排查登录步骤）")
def snapshot_identity_browser(shop_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not session.get(service.OzonSellerShop, shop_id):
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    try:
        return service.keeper.screenshot_identity_browser(shop_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/ozon/ck/shops/{shop_id}/identity-goto-products", summary="身份浏览器重新导航到商品页验证会话")
def goto_products_identity_browser(shop_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    shop = session.get(service.OzonSellerShop, shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    try:
        return service.keeper.reopen_products_page(shop_id, str(shop.client_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ============================================================================
# 统一接码邮箱（全局一个；各店登录邮箱转发汇聚到这里）
# ============================================================================


@router.get("/api/v1/ozon/mail-code/config", summary="读取统一接码邮箱配置")
def get_mail_code_config() -> dict[str, Any]:
    from . import mail_code

    return mail_code.mail_config_dict(mask=True)


@router.put("/api/v1/ozon/mail-code/config", summary="保存统一接码邮箱配置（授权码加密存储）")
def put_mail_code_config(body: MailConfigRequest) -> dict[str, Any]:
    from . import mail_code

    try:
        return mail_code.save_mail_config(body.model_dump(exclude_none=True))
    except mail_code.MailCodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/ozon/mail-code/test", summary="测试接码邮箱 IMAP 连接")
def test_mail_code() -> dict[str, Any]:
    from . import mail_code

    try:
        return mail_code.test_mail_connection()
    except mail_code.MailCodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/ozon/mail-code/latest", summary="从接码邮箱取最新 Ozon 验证码")
def get_latest_mail_code(since: int = 600) -> dict[str, Any]:
    from . import mail_code

    try:
        return mail_code.fetch_latest_code(since_seconds=since)
    except mail_code.MailCodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/v1/ozon/ck/shops/import-from-stores", summary="一键从已有 Stores 表同步店铺到保活池")
def import_stores_to_ck_pool(session: Session = Depends(get_session)) -> dict[str, Any]:
    res = service.keeper.sync_from_stores(session)
    return {
        "message": f"同步完成：现有池内共 {res['totalInPool']} 家店铺，新增 {res['added']} 家，更新 {res['updated']} 家",
        "data": res,
    }


@router.post("/api/v1/ozon/ck/keepalive-due", summary="批量检查并执行到达续约期的店铺")
def run_due_keepalives() -> dict[str, Any]:
    res = service.keeper.check_due_shops_sync(limit=10)
    return {"totalProcessed": len(res), "results": res}


# ============================================================================
# 共享账号浏览器：多店批量切店队列
# ============================================================================


class SharedSwitchBatchRequest(BaseModel):
    shopIds: list[int]
    anchorShopId: int
    syncCookies: bool = True
    closeWhenDone: bool = False


@router.post(
    "/api/v1/ozon/ck/shared-identity-batch",
    summary="批量切换共享账号浏览器到多家店铺（后台队列）",
)
def start_shared_identity_batch(body: SharedSwitchBatchRequest) -> dict[str, Any]:
    from . import switch_queue

    try:
        return switch_queue.switch_queue.start(
            body.shopIds,
            body.anchorShopId,
            sync_cookies=body.syncCookies,
            close_when_done=body.closeWhenDone,
        )
    except switch_queue.SwitchQueueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/api/v1/ozon/ck/shared-identity-batch",
    summary="查询批量切店队列的进度与逐店结果",
)
def get_shared_identity_batch() -> dict[str, Any]:
    from . import switch_queue

    return switch_queue.switch_queue.status()


@router.post(
    "/api/v1/ozon/ck/shared-identity-batch/stop",
    summary="请求停止正在运行的批量切店队列",
)
def stop_shared_identity_batch() -> dict[str, Any]:
    from . import switch_queue

    try:
        return switch_queue.switch_queue.request_stop()
    except switch_queue.SwitchQueueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/api/v1/ozon/ck/shared-identity-batch/reset",
    summary="清空已结束的批量切店队列状态",
)
def reset_shared_identity_batch() -> dict[str, Any]:
    from . import switch_queue

    try:
        return switch_queue.switch_queue.reset()
    except switch_queue.SwitchQueueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/api/v1/ozon/ck/shops/{shop_id}/shared-identity-dump-switch",
    summary="采样真实 Ozon 店铺切换机制（公司列表接口 / 切换器 DOM / Cookie 标识）",
)
def dump_shared_switch_mechanism(
    shop_id: int, session: Session = Depends(get_session)
) -> dict[str, Any]:
    """Collect live evidence about Ozon's company switcher.

    The switch adapter is currently verified by comparing the ``company_id`` the
    seller API echoes back, which is trustworthy but does not tell us *how* the
    UI switches.  This endpoint samples the running page so a live run produces
    real evidence instead of guesswork.
    """
    if not session.get(service.OzonSellerShop, shop_id):
        raise HTTPException(status_code=404, detail="保活店铺不存在")
    result = service.keeper.dump_shared_switch_mechanism(shop_id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason") or "采样失败")
    return result


class SharedIdentityEmailRequest(BaseModel):
    loginEmail: str
    shopIds: list[int] | None = None


@router.post(
    "/api/v1/ozon/ck/shared-identity-set-email",
    summary="为一批店铺批量设置登录邮箱（共享账号分组的前提）",
)
def set_shared_identity_email(
    body: SharedIdentityEmailRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Write the Ozon login email onto selected shops.

    The shared profile is derived from ``login_email``, so shops belonging to one
    Ozon login must carry the same address.  They were all empty in this
    deployment, which silently collapsed every shop into one "default" profile.
    This endpoint makes the repair explicit instead of requiring per-row edits.
    """
    email = (body.loginEmail or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="登录邮箱不能为空")
    if "@" not in email:
        raise HTTPException(status_code=400, detail="登录邮箱格式不正确")

    stmt = select(service.OzonSellerShop)
    if body.shopIds:
        stmt = stmt.where(service.OzonSellerShop.id.in_(body.shopIds))
    rows = session.scalars(stmt).all()
    if body.shopIds and len(rows) != len(set(body.shopIds)):
        found = {row.id for row in rows}
        missing = sorted(set(body.shopIds) - found)
        # 先校验再写入：避免半数店铺已改、半数报错
        raise HTTPException(status_code=400, detail=f"以下店铺不存在：{missing}")

    for row in rows:
        row.login_email = email
    session.flush()
    return {
        "ok": True,
        "updated": len(rows),
        "loginEmail": email,
        "sharedProfileDir": get_shared_profile_dir(email),
        "message": f"已为 {len(rows)} 家店铺设置登录邮箱；同账号店铺将共用一个浏览器 profile。",
    }


@router.get(
    "/api/v1/ozon/ck/shared-identity-accounts",
    summary="按登录邮箱列出共享同一账号的店铺分组（批量切店的候选集）",
)
def list_shared_identity_accounts(session: Session = Depends(get_session)) -> dict[str, Any]:
    rows = session.scalars(
        select(service.OzonSellerShop).order_by(service.OzonSellerShop.id.asc())
    ).all()
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        email = (row.login_email or "").strip().lower()
        key = email or "__no_email__"
        group = groups.setdefault(
            key,
            {
                "loginEmail": row.login_email or "",
                "hasEmail": bool(email),
                # 没有邮箱时**也要**给出真实的共享目录：get_shared_profile_dir("")
                # 会回落到 "default"，这些店铺本来就共用一个浏览器。此前这里返回
                # 空串，看起来像「共享分组不成立」，导致（人和文档）误判为阻断项。
                "sharedProfileDir": get_shared_profile_dir(email),
                "shops": [],
            },
        )
        group["shops"].append(
            {
                "shopId": row.id,
                "shopName": row.shop_name,
                "clientId": str(row.client_id or ""),
                "ckStatus": row.ck_status,
                "hasCookie": bool(row.cookie_header),
            }
        )
    ordered = sorted(groups.values(), key=lambda g: (not g["hasEmail"], -len(g["shops"])))
    return {
        "total": len(rows),
        "groups": ordered,
        "groupsWithEmail": sum(1 for g in ordered if g["hasEmail"]),
        "shopsWithoutEmail": sum(
            len(g["shops"]) for g in ordered if not g["hasEmail"]
        ),
    }

