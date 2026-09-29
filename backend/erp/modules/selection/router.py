from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ...core.database import get_session
from . import service
from .schemas import (ConnectorCreate, ConnectorUpdate, IdsRequest, InquiryConfigBody, InquiryDimensionsBody,
                      InquiryRecordsDelete, IntakeBatch, PublishAssetsRequest, SafetyConfigBody, SourceSwitch,
                      ToCatalogRequest, VerificationBatch, VerificationUpdate, WorkbenchFields)

router = APIRouter(prefix="/api/selection", tags=["selection"])
MAX_BODY = 5 * 1024 * 1024


def authenticate(session, connector_id, authorization):
    """校验采集器令牌：优先查注册表（ERP 内生成管理），兼容旧的 .env 配置。"""
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "缺少接入凭证")
    actual = hashlib.sha256(authorization[7:].encode()).hexdigest()
    connector = service.get_connector(session, str(connector_id))
    if connector is not None:
        if not connector.enabled:
            raise HTTPException(403, "该采集器已被停用")
        if not hmac.compare_digest(actual, str(connector.token_hash or "")):
            raise HTTPException(403, "接入凭证与采集器不匹配")
        return connector
    # 兼容期：注册表未登记时，回退旧的环境变量配置。
    try:
        configured = json.loads(os.getenv("GEEKOZON_SELECTION_CONNECTORS", "{}"))
    except (ValueError, AttributeError):
        raise HTTPException(503, "智选接入凭证配置格式错误") from None
    expected = configured.get(str(connector_id), "") if isinstance(configured, dict) else ""
    if not configured:
        raise HTTPException(503, "尚未登记智选采集器，请在 ERP 智选资产库中新增采集器")
    if not isinstance(expected, str) or not expected or not hmac.compare_digest(actual, expected):
        raise HTTPException(403, "接入凭证与采集器不匹配")
    return None


@router.post("/intake/v1/batches")
async def intake(request: Request, session: Session = Depends(get_session)):
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise HTTPException(415, "请发送未压缩 JSON")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY:
            raise HTTPException(413, "每批请求上限为 5 MiB")
    try:
        batch = IntakeBatch.model_validate_json(bytes(body))
    except ValidationError:
        # Do not echo untrusted input or credentials in error responses.
        raise HTTPException(422, "请求封套格式错误，请检查 UUID、时区、版本及事件数量") from None
    authenticate(session, batch.connector_id, request.headers.get("authorization", ""))
    return await run_in_threadpool(service.ingest_batch, session, batch)


# ---------------- 采集器注册表（令牌在 ERP 内生成与管理） ----------------

@router.get("/connectors", summary="采集器列表")
def list_connectors(session: Session = Depends(get_session)):
    return {"list": service.list_connectors(session)}


@router.post("/connectors", summary="新增采集器并生成令牌（明文仅返回一次）")
def create_connector(body: ConnectorCreate, session: Session = Depends(get_session)):
    return service.create_connector(session, name=body.name, note=body.note)


@router.put("/connectors/{connector_id}", summary="更新采集器名称/备注/启停")
def update_connector(connector_id: str, body: ConnectorUpdate, session: Session = Depends(get_session)):
    result = service.update_connector(session, connector_id, name=body.name, note=body.note, enabled=body.enabled)
    if result is None:
        raise HTTPException(404, "采集器不存在")
    return result


@router.post("/connectors/{connector_id}/rotate", summary="重置令牌（旧令牌立即失效，明文仅返回一次）")
def rotate_connector(connector_id: str, session: Session = Depends(get_session)):
    result = service.rotate_connector_token(session, connector_id)
    if result is None:
        raise HTTPException(404, "采集器不存在")
    return result


@router.delete("/connectors/{connector_id}", summary="删除采集器")
def delete_connector(connector_id: str, session: Session = Depends(get_session)):
    if not service.delete_connector(session, connector_id):
        raise HTTPException(404, "采集器不存在")
    return {"deleted": True}


@router.get("/assets")
def assets(page: int = Query(1, ge=1), pageSize: int = Query(30, ge=1, le=5000),
           keyword: str = Query("", max_length=200), category: str = Query("", max_length=200),
           task_id: str = Query("", max_length=128), verify_status: str = "", inquiry_status: str = "",
           reply_status: str = "", listing_status: str = "", offer_id: str = Query("", max_length=128),
           connector_id: str = Query("", max_length=36),
           has_source: bool | None = None, favorite: bool | None = None, sort: str = Query("", max_length=24),
           safety_level: str = Query("", max_length=16),
           price_min: Decimal | None = Query(None, ge=0), price_max: Decimal | None = Query(None, ge=0),
           profit_min: Decimal | None = Query(None), profit_max: Decimal | None = Query(None),
           session: Session = Depends(get_session)):
    if price_min is not None and price_max is not None and price_min > price_max:
        raise HTTPException(422, "最低采购价应小于或等于最高采购价")
    if profit_min is not None and profit_max is not None and profit_min > profit_max:
        raise HTTPException(422, "最低利润应小于或等于最高利润")
    return service.list_assets(session, page=page, page_size=pageSize, keyword=keyword, category=category,
        task_id=task_id, verify_status=verify_status, inquiry_status=inquiry_status, reply_status=reply_status,
        listing_status=listing_status, offer_id=offer_id, has_source=has_source, favorite=favorite, sort=sort,
        safety_level=safety_level, connector_id=connector_id,
        price_min=price_min, price_max=price_max, profit_min=profit_min, profit_max=profit_max)


@router.get("/filter-options", summary="筛选栏选项（任务/类目/状态）")
def filter_options(session: Session = Depends(get_session)):
    return service.filter_options(session)


@router.get("/offers", summary="货源货号提示")
def offer_options(keyword: str = Query("", max_length=128), session: Session = Depends(get_session)):
    return {"offers": service.offer_options(session, keyword=keyword)}


@router.get("/export", summary="按当前筛选导出 CSV")
def export_assets(keyword: str = Query("", max_length=200), category: str = Query("", max_length=200),
                  task_id: str = Query("", max_length=128), verify_status: str = "", inquiry_status: str = "",
                  reply_status: str = "", listing_status: str = "", offer_id: str = Query("", max_length=128),
                  sort: str = Query("", max_length=24), price_min: Decimal | None = Query(None, ge=0),
                  price_max: Decimal | None = Query(None, ge=0), profit_min: Decimal | None = Query(None),
                  profit_max: Decimal | None = Query(None), ids: str = Query("", max_length=20000),
                  session: Session = Depends(get_session)):
    selected_ids = [item for item in ids.split(",") if item][:5000] or None
    rows = service.export_rows(session, ids=selected_ids, keyword=keyword, category=category, task_id=task_id,
        verify_status=verify_status, inquiry_status=inquiry_status, reply_status=reply_status,
        listing_status=listing_status, offer_id=offer_id, sort=sort, price_min=price_min, price_max=price_max,
        profit_min=profit_min, profit_max=profit_max)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([header for _, header in service.EXPORT_COLUMNS])
    for row in rows:
        writer.writerow([row[header] for _, header in service.EXPORT_COLUMNS])
    # BOM 保证 Excel 正确识别 UTF-8
    data = "\ufeff" + buffer.getvalue()
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="selection-assets.csv"'})


@router.post("/assets/delete", summary="批量删除资产")
def delete_assets(body: IdsRequest, session: Session = Depends(get_session)):
    return service.delete_assets(session, body.ids)


@router.post("/assets/to-catalog", summary="把资产转入采集箱（生成商品草稿，返回商品ID）")
def assets_to_catalog(body: ToCatalogRequest, session: Session = Depends(get_session)):
    """资产库 → 采集箱：把选中资产转成商品草稿，自动调用买家前台补全引擎拉取大图池、描述和标签。"""
    return service.assets_to_catalog(session, body.ids, enrich=body.enrich)


@router.post("/assets/publish", summary="从资产库直接批量上架（自动转采集箱并发布，支持多店铺分配）")
def assets_publish(body: PublishAssetsRequest, session: Session = Depends(get_session)):
    """资产库 → 直接上架：支持单店与智能多店铺分配（配额上满/平均分配/全量铺货/手动微调）。"""
    return service.assets_publish(
        session,
        body.ids,
        store_id=body.storeId,
        warehouse_id=body.warehouseId,
        stock=body.stock,
        publisher=body.publisher or "",
        mode=body.mode,
        targets=body.targets,
    )


@router.get("/inquiry-config", summary="读取询盘配置")
def get_inquiry_config(session: Session = Depends(get_session)):
    return service.get_inquiry_config(session)


@router.put("/inquiry-config", summary="保存询盘配置")
def save_inquiry_config(body: InquiryConfigBody, session: Session = Depends(get_session)):
    return service.save_inquiry_config(session, body.model_dump())


@router.get("/safety-config", summary="读取安全度设置")
def get_safety_config(session: Session = Depends(get_session)):
    return service.get_safety_config(session)


@router.put("/safety-config", summary="保存安全度设置")
def save_safety_config(body: SafetyConfigBody, session: Session = Depends(get_session)):
    return service.save_safety_config(session, [tier.model_dump(mode="json") for tier in body.tiers])


@router.get("/inquiry-records", summary="询盘记录列表")
def inquiry_records(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=200),
                    inquiry_status: str = "", offer_id: str = Query("", max_length=128),
                    keyword: str = Query("", max_length=200), session: Session = Depends(get_session)):
    return service.list_inquiry_records(session, page=page, page_size=pageSize,
                                        inquiry_status=inquiry_status, offer_id=offer_id, keyword=keyword)


@router.get("/inquiry-records/{offer_id}", summary="询盘记录详情")
def inquiry_record(offer_id: str, session: Session = Depends(get_session)):
    result = service.inquiry_record_detail(session, offer_id)
    if result is None:
        raise HTTPException(404, "询盘记录不存在")
    return result


@router.post("/inquiry-records/{offer_id}/dimensions", summary="手改询盘尺寸重量")
def save_inquiry_dimensions(offer_id: str, body: InquiryDimensionsBody, session: Session = Depends(get_session)):
    try:
        return service.save_inquiry_dimensions(session, offer_id, length_mm=body.length_mm,
                                               width_mm=body.width_mm, height_mm=body.height_mm, weight=body.weight)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/inquiry-records/delete", summary="删除询盘记录")
def delete_inquiry_records(body: InquiryRecordsDelete, session: Session = Depends(get_session)):
    return service.delete_inquiry_records(session, body.offer_ids)


@router.get("/assets/{asset_id}")
def asset_detail(asset_id: str, session: Session = Depends(get_session)):
    result = service.detail(session, asset_id)
    if result is None:
        raise HTTPException(404, "资产不存在")
    return result


@router.put("/assets/{asset_id}/sources/{source_id}/verification")
def verification(asset_id: str, source_id: str, body: VerificationUpdate, session: Session = Depends(get_session)):
    try:
        return service.verify_source(session, asset_id, source_id, body.status, body.version)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/verify/batch", summary="批量核验（逐条，不整批回滚）")
def verify_batch(body: VerificationBatch, session: Session = Depends(get_session)):
    return service.verify_batch(session, body.items)


@router.get("/verify/workbench", summary="核验工作台数据页")
def workbench(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100),
              task_id: str = Query("", max_length=128), verify_status: str = "",
              keyword: str = Query("", max_length=200), hide_no_source: bool = False,
              session: Session = Depends(get_session)):
    return service.workbench_page(session, page=page, page_size=pageSize, task_id=task_id,
                                  verify_status=verify_status, keyword=keyword,
                                  hide_no_source=hide_no_source)


@router.post("/assets/{asset_id}/fields", summary="核验工作台内联编辑并重算")
def update_fields(asset_id: str, body: WorkbenchFields, session: Session = Depends(get_session)):
    payload = body.model_dump(exclude_none=True)
    try:
        return service.update_fields(session, asset_id, payload)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/assets/{asset_id}/source", summary="切换当前选定货源")
def switch_source(asset_id: str, body: SourceSwitch, session: Session = Depends(get_session)):
    try:
        return service.switch_source(session, asset_id, body.source_key)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/assets/by-ids", summary="按 ID 批量取核验条目")
def by_ids(body: IdsRequest, session: Session = Depends(get_session)):
    return service.workbench_page(session, ids=body.ids, page=1, page_size=len(body.ids))
