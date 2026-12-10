"""Content optimization APIs: preflight, single product, durable batch and history."""
from __future__ import annotations

import shutil
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from ...shared.ozon_client import OzonAPIError
from ..online_products import attribute_edits, service as op_service
from . import attribute_review, autofill, batch, media_plan, service

router = APIRouter(tags=["content-optimizer"])


class CheckBody(BaseModel):
    previewAttributes: bool = False
    ids: list[int] = Field(default_factory=list)
    skus: list[str] = Field(default_factory=list)


class OptimizeBody(BaseModel):
    id: int
    flags: dict[str, Any] = Field(default_factory=dict)


class BatchBody(BaseModel):
    ids: list[int] = Field(default_factory=list)
    skus: list[str] = Field(default_factory=list)
    flags: dict[str, Any] = Field(default_factory=dict)


def _probe_local_capabilities() -> tuple[dict[str, Any], dict[str, str]]:
    """探测本地图片/视频能力，让就绪状态反映真实依赖，而不是硬编码值。"""
    states: dict[str, Any] = {}
    details: dict[str, str] = {}
    try:
        from ...capabilities.image_generation.port import image_generation_port
        health = image_generation_port.probe()
        states["image_generation"], details["image_generation"] = health.state, health.detail or ""
    except Exception as exc:  # pragma: no cover - 依赖缺失路径
        states["image_generation"], details["image_generation"] = "unavailable", f"{type(exc).__name__}: {exc}"
    try:
        from ...capabilities.image_process.port import image_process_port
        health = image_process_port.probe()
        states["image_processing"], details["image_processing"] = health.state, health.detail or ""
    except Exception as exc:  # pragma: no cover - 依赖缺失路径
        states["image_processing"], details["image_processing"] = "unavailable", f"{type(exc).__name__}: {exc}"
    ffmpeg = shutil.which("ffmpeg")
    states["video"] = "ready" if ffmpeg else "unavailable"
    details["video"] = ffmpeg or "未找到 ffmpeg 可执行文件。"
    return states, details


def _resolve_items(session: Session, ids: list[int], skus: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if ids:
        for item_id in dict.fromkeys(ids):
            item = op_service.find_by_id(session, item_id)
            if item:
                items.append(item)
    if skus:
        products, _ = op_service.find_all(session, page=1, page_size=100000)
        wanted = {str(s) for s in skus}
        items.extend(p for p in products if str(p.get("sku") or "") in wanted)
    unique: dict[int, dict[str, Any]] = {}
    for item in items:
        unique[int(item["id"])] = item
    return list(unique.values())


def _readiness_checks(session: Session, items: list[dict[str, Any]], flags: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    normalized = service.normalize_flags(flags)
    selected = any(normalized[key] for key in service.VALID_FLAGS if key != "skipOptimized")
    checks.append({"key": "selection", "label": "优化内容已选择", "ok": selected,
                   "required": True, "message": "至少勾选一个优化项目。" if not selected else "已选择优化项目。"})
    tables_ok = batch.has_database_tables(session)
    checks.append({"key": "optimizer_tables", "label": "优化记录数据库表", "ok": tables_ok,
                   "required": True, "message": "表已就绪。" if tables_ok else "优化记录或进度表结构未就绪；请先运行 GeekOzon Alembic 迁移。"})
    ids = [int(item.get("id") or 0) for item in items]
    checks.append({"key": "products", "label": "所选在线商品", "ok": bool(items), "required": True,
                   "message": f"已解析 {len(items)} 个商品。" if items else "未找到有效在线商品。"})
    needs_ozon = bool(items and selected)
    stores_ok = True
    store_messages: list[str] = []
    if needs_ozon:
        for item in items:
            try:
                client_id, api_key, _, _ = op_service.get_store_info(session, item.get("storeId"))
                if not client_id or not api_key:
                    stores_ok = False
                    store_messages.append(f"{item.get('sku') or item.get('id')}: 店铺未配置 Ozon Client ID/API Key")
            except Exception as exc:
                stores_ok = False
                store_messages.append(f"{item.get('sku') or item.get('id')}: {type(exc).__name__}")
    checks.append({"key": "ozon_store", "label": "Ozon 店铺凭证", "ok": stores_ok,
                   "required": needs_ozon, "message": "; ".join(store_messages) if store_messages else "所选商品对应店铺已配置 Ozon API 凭证。"})
    purpose_summary: dict[str, Any] = {}
    try:
        from ...shared.ai_config import get_purposes_summary
        purpose_summary = get_purposes_summary()
    except Exception as exc:
        purpose_summary = {}
        checks.append({"key": "ai_config", "label": "AI 用途配置", "ok": False, "required": False,
                       "message": f"读取模型用途配置失败：{type(exc).__name__}"})
    needs_text = any(normalized[k] for k in ("optimizeTitle", "optimizeDescription", "optimizeRichContent"))
    text_cfg = purpose_summary.get("text") or {}
    text_ok = bool(text_cfg.get("enabled") and text_cfg.get("has_key") and text_cfg.get("model"))
    checks.append({"key": "text_model", "label": "文案生成模型", "ok": text_ok,
                   "required": needs_text and not normalized["optimizeAttributes"] and not any(normalized[k] for k in ("optimizeImages", "completeImageSet", "generateVideo")), "message": f"{text_cfg.get('resolved_provider') or '未配置'} / {text_cfg.get('model') or '未配置'}" if text_ok else "未配置可用的文本模型或 API Key。"})
    vision_cfg = purpose_summary.get("vision") or {}
    vision_ok = bool(vision_cfg.get("enabled") and vision_cfg.get("has_key") and vision_cfg.get("model"))
    checks.append({"key": "vision_model", "label": "商品读图（可选）", "ok": vision_ok, "required": False,
                   "message": "已指定读图模型，有可用 Ozon 原图时一并分析。" if vision_ok else "未指定读图模型，使用商品文本和属性资料；无需生图模型。"})
    local_states, local_details = _probe_local_capabilities()
    capabilities: dict[str, Any] = {"text": text_cfg, "vision": vision_cfg, **local_states}
    basic = bool(normalized["optimizeAttributes"] or (needs_text and text_ok))
    retouch = normalized["optimizeImages"]
    ai_set = normalized["completeImageSet"]
    video = normalized["generateVideo"]
    if retouch or ai_set or video:
        from ..media import images as images_service
        hosting_ok = images_service.has_public_hosting()
        capabilities["media_hosting"] = "ready" if hosting_ok else "unconfigured"
        checks.append({"key": "media_hosting", "label": "Ozon 可访问的素材直链", "ok": hosting_ok,
                       "required": not basic,
                       "message": "已配置公网素材托管；以实际回读为准。" if hosting_ok else
                       "缺少素材托管：请配置七牛云或公开可访问的 IMAGE_BASE_URL。补图和视频将不可用。"})
        proc_ok = local_states["image_processing"] == "ready"
        image_ok = local_states["image_generation"] == "ready"
        video_ok = local_states["video"] == "ready"
        template_ok = True
        if retouch:
            try:
                _, template = media_plan.template_options(session, normalized.get("retouchTemplateId", 0))
            except ValueError as exc:
                template, template_ok = str(exc), False
            checks.append({"key": "retouch_template", "label": "补图模板（4–7 张）", "ok": template_ok,
                           "required": True, "message": template})
        executable = hosting_ok and ((proc_ok and (retouch or (ai_set and image_ok))) or (video and video_ok))
        if retouch or ai_set:
            checks.append({"key": "image_processing", "label": "本地图片处理", "ok": proc_ok,
                           "required": not basic and not (video and video_ok),
                           "message": local_details["image_processing"] or "本地图片处理。"})
        if ai_set:
            checks.append({"key": "image_generation", "label": "少图套图：生图模型", "ok": image_ok,
                           "required": not basic and not (retouch and proc_ok) and not (video and video_ok),
                           "message": "已配置生图用途；使用同款原图调用图片编辑接口，未发起付费探测。" if image_ok
                           else "未配置生图用途，仅影响 1–3 张套图。"})
        if video:
            checks.append({"key": "ffmpeg", "label": "幻灯片视频依赖", "ok": video_ok,
                           "required": not basic and not (proc_ok and (retouch or (ai_set and image_ok))),
                           "message": local_details["video"]})
        if not basic and not executable and all(check["ok"] for check in checks if check["required"]):
            checks.append({"key": "executable_mode", "label": "所选项目至少一项可运行", "ok": False,
                           "required": True, "message": "所选项目的依赖未就绪。"})
    ready = all(check["ok"] for check in checks if check["required"])
    return checks, {"ready": ready, "checks": checks, "capabilities": capabilities, "resolvedIds": ids}


@router.get("/api/content-optimizer/readiness", summary="内容优化依赖就绪情况")
def readiness(session: Session = Depends(get_session)) -> dict[str, Any]:
    checks, result = _readiness_checks(session, [], {})
    # Standalone readiness reports infrastructure/configuration but does not require a product selection.
    result["ready"] = all(check["ok"] for check in checks if check["required"] and check["key"] != "selection" and check["key"] != "products")
    result["checks"] = [check for check in checks if check["key"] not in ("selection", "products", "ozon_store")]
    return result


@router.post("/api/content-optimizer/preflight", summary="启动前检查（不消耗 AI）")
def preflight(body: BatchBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body.ids and not body.skus:
        checks, result = _readiness_checks(session, [], body.flags)
        return result
    items = _resolve_items(session, body.ids, body.skus)
    checks, result = _readiness_checks(session, items, body.flags)
    requested = len(set(body.ids)) + len(set(body.skus))
    if requested and len(items) < requested:
        result["checks"].append({"key": "all_products_found", "label": "商品选择有效", "ok": False,
                                 "required": True, "message": "部分所选商品已不存在，请刷新列表后重试。"})
        result["ready"] = False
    return result


@router.post("/api/content-optimizer/check", summary="评分体检（零 AI 成本）")
def check(body: CheckBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body.ids and not body.skus:
        raise HTTPException(400, "ids 或 skus 至少传一个")
    items = _resolve_items(session, body.ids, body.skus)
    if not items:
        raise HTTPException(404, "未找到指定商品")
    if body.previewAttributes and len(items) > 5:
        raise HTTPException(400, "一次最多预览 5 件商品的属性补全。")
    return {"items": service.check_batch(session, items, preview_attributes=body.previewAttributes)}


@router.post("/api/content-optimizer/optimize-one", summary="单商品优化（体检→AI→回写）")
def optimize_one(body: OptimizeBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = op_service.find_by_id(session, body.id)
    if not item:
        raise HTTPException(404, "在线商品不存在")
    result = service.optimize_one(session, item, body.flags)
    session.commit()
    return result


@router.post("/api/content-optimizer/batch", summary="批量优化（持久化后台编排）")
def start_batch(body: BatchBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body.ids and not body.skus:
        raise HTTPException(400, "ids 或 skus 至少传一个")
    items = _resolve_items(session, body.ids, body.skus)
    if not items:
        raise HTTPException(404, "未找到指定商品")
    checks, result = _readiness_checks(session, items, body.flags)
    if not result["ready"]:
        raise HTTPException(409, detail={"message": "优化前置条件未就绪", "checks": checks})
    from sqlalchemy.orm import sessionmaker as _sessionmaker
    factory = _sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    return batch.start_batch(factory, items, body.flags)


class AiImageSetBody(BaseModel):
    """编辑器「AI 一键生成套图」：单商品 id，或后端内部复用的 ids/skus。"""

    id: int | None = None
    ids: list[int] = Field(default_factory=list)
    skus: list[str] = Field(default_factory=list)
    templateId: int = 0


def _default_watermark_template_id(session: Session) -> int:
    from ..media.models import WatermarkTemplate

    row = (
        session.query(WatermarkTemplate)
        .order_by(WatermarkTemplate.is_default.desc(), WatermarkTemplate.id.asc())
        .first()
    )
    return int(row.id) if row else 0


@router.post("/api/content-optimizer/ai-image-set", summary="AI 一键生成套图（单商品/批量）")
def ai_image_set(body: AiImageSetBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    ids = list(body.ids)
    if body.id is not None:
        ids.append(body.id)
    if not ids and not body.skus:
        raise HTTPException(400, "id、ids 或 skus 至少传一个")
    items = _resolve_items(session, ids, body.skus)
    if not items:
        raise HTTPException(404, "未找到指定商品")
    template_id = body.templateId or _default_watermark_template_id(session)
    flags: dict[str, Any] = {"optimizeImages": True, "completeImageSet": True}
    if template_id:
        flags["retouchTemplateId"] = template_id
    checks, result = _readiness_checks(session, items, flags)
    if not result["ready"]:
        raise HTTPException(409, detail={"message": "套图生成前置条件未就绪", "checks": checks})
    from sqlalchemy.orm import sessionmaker as _sessionmaker
    factory = _sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    started = batch.start_batch(factory, items, flags)
    started["templateId"] = template_id
    return started


@router.get("/api/content-optimizer/batch/progress/{group_id}", summary="批量进度")
def batch_progress(group_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    state = batch.progress(group_id, session)
    if not state:
        raise HTTPException(404, "任务组不存在")
    return state


@router.post("/api/content-optimizer/batch/cancel/{group_id}", summary="取消批量任务")
def batch_cancel(group_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not batch.cancel(group_id, session):
        raise HTTPException(404, "任务组不存在或已结束")
    return {"message": "已请求取消（当前商品完成后停止）"}


@router.get("/api/content-optimizer/history", summary="优化历史")
def history(skus: str = "", limit: int = 200, session: Session = Depends(get_session)) -> dict[str, Any]:
    sku_list = [s.strip() for s in skus.split(",") if s.strip()] if skus else None
    return {"items": service.list_history(session, sku_list, limit)}


@router.post("/api/content-optimizer/history/{record_id}/refresh", summary="查询 Ozon 任务与内容评级（不重提商品）")
def refresh_history(record_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        row = service.refresh_history_record(session, record_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OzonAPIError as exc:
        raise HTTPException(502, "Ozon 查询暂未成功，请稍后刷新。") from exc
    if row is None:
        raise HTTPException(404, "优化记录不存在")
    return row


@router.get("/api/content-optimizer/history/{record_id}/attribute-review/{field_id}", summary="核对待补属性与当前线上值")
def preview_attribute_review(record_id: int, field_id: int, response: Response,
                             session: Session = Depends(get_session)) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return attribute_review.preview(session, record_id, field_id)
    except attribute_edits.AttributeEditError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except OzonAPIError as exc:
        raise HTTPException(502, "读取 Ozon 线上属性失败，请稍后重试。") from exc


@router.post("/api/content-optimizer/history/{record_id}/attribute-review/{field_id}", summary="人工确认补填一项缺失属性")
def confirm_attribute_review(record_id: int, field_id: int, body: attribute_review.Confirmation,
                             session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return attribute_review.confirm(session, record_id, field_id, body)
    except attribute_edits.AttributeEditError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except OzonAPIError as exc:
        raise HTTPException(502, "Ozon 暂未返回所需属性数据，请重新读取。") from exc


class MaterialAttribute(BaseModel):
    name: str
    values: list[str] = Field(default_factory=list)


class MaterialsBody(BaseModel):
    """卖家资料包：文案与「属性名: 值」事实，全部可选。"""
    title: str = ""
    description: str = ""
    notes: str = ""
    attributes: list[MaterialAttribute] = Field(default_factory=list)


class AutofillBody(BaseModel):
    id: int
    materials: MaterialsBody
    dryRun: bool = False


class AutofillBatchItem(BaseModel):
    id: int
    materials: MaterialsBody
    dryRun: bool = False


class AutofillBatchBody(BaseModel):
    items: list[AutofillBatchItem] = Field(default_factory=list)


def _material_dict(body: MaterialsBody) -> dict[str, Any]:
    return {
        "title": body.title,
        "description": body.description,
        "notes": body.notes,
        "attributes": [{"name": row.name, "values": row.values} for row in body.attributes],
    }


def _find_item(session: Session, item_id: int) -> dict[str, Any]:
    item = op_service.find_by_id(session, item_id)
    if not item:
        raise HTTPException(404, "在线商品不存在")
    return item


@router.post("/api/content-optimizer/autofill/preview", summary="资料包预演：哪些属性会被自动填写")
def autofill_preview(body: AutofillBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = _find_item(session, body.id)
    try:
        return autofill.preview(session, item, _material_dict(body.materials))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OzonAPIError as exc:
        raise HTTPException(502, "读取 Ozon 商品或类目失败，请稍后重试。") from exc


@router.post("/api/content-optimizer/autofill/apply", summary="按资料包自动填写并提交属性")
def autofill_apply(body: AutofillBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    item = _find_item(session, body.id)
    try:
        return autofill.apply_one(session, item, _material_dict(body.materials), dry_run=body.dryRun)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OzonAPIError as exc:
        raise HTTPException(502, "Ozon 写入未确认，请到优化历史刷新回读。") from exc


@router.post("/api/content-optimizer/autofill/batch",
             summary=f"批量自动填写（单次最多 {autofill.MAX_BATCH} 个商品）")
def autofill_batch(body: AutofillBatchBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    if not body.items:
        raise HTTPException(400, "至少传一个商品。")
    if len(body.items) > autofill.MAX_BATCH:
        raise HTTPException(400, f"一次最多 {autofill.MAX_BATCH} 个商品，请分批提交。")
    entries = [{"item": _find_item(session, row.id), "materials": _material_dict(row.materials),
                "dryRun": row.dryRun} for row in body.items]
    return {"items": autofill.apply_many(session, entries)}


# ---------------------------------------------------------------- 评分内核（scoring）
from .scoring.router import router as scoring_router  # noqa: E402

router.include_router(scoring_router)
