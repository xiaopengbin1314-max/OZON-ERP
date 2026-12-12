"""素材库 API：图库（上传/管理/文件访问）+ 水印模板。"""
from __future__ import annotations

import base64
import binascii
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import ai_image
from . import images as images_service
from . import service

router = APIRouter(prefix="/api/media", tags=["media"])
# 老前端把图片统一包成 /api/image_proxy?url=...（见 frontend/js/pages/collect.js:90），
# 保留顶层同路径，避免老代码改动。
legacy_router = APIRouter(tags=["media-legacy"])


def _handle_media_error(exc: service.MediaError) -> None:
    raise HTTPException(status_code=400, detail=str(exc))


# ---------- 图库 ----------


@router.get("/gallery", summary="素材列表")
def list_gallery(
    keyword: str = "",
    source: str = "",
    favorite: bool = False,
    session: Session = Depends(get_session),
) -> dict[str, object]:
    items = service.list_assets(session, keyword=keyword, source=source, favorite=favorite)
    return {"list": [service.asset_dict(item) for item in items], "total": len(items)}


@router.post("/gallery/upload", summary="上传素材")
def upload_gallery(
    files: list[UploadFile] = File(...),
    tags: str = Form(""),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    tag_list = [tag.strip() for tag in tags.split(",") if tag.strip()]
    assets: list[dict[str, Any]] = []
    try:
        for uploaded in files[:30]:
            data = uploaded.file.read()
            assets.append(
                service.asset_dict(
                    service.save_upload(
                        session, data, uploaded.filename or "", tags=tag_list
                    )
                )
            )
    except service.MediaError as exc:
        _handle_media_error(exc)
    return {"list": assets, "total": len(assets), "message": f"已上传 {len(assets)} 张图片"}


class AssetUpdate(BaseModel):
    title: str | None = None
    favorite: bool | None = None
    tags: list[str] | None = None


@router.put("/gallery/{asset_id}", summary="更新素材")
def update_gallery(
    asset_id: int, body: AssetUpdate, session: Session = Depends(get_session)
) -> dict[str, object]:
    try:
        asset = service.update_asset(
            session, asset_id, title=body.title, favorite=body.favorite, tags=body.tags
        )
    except service.MediaError as exc:
        _handle_media_error(exc)
    return service.asset_dict(asset)


@router.delete("/gallery/{asset_id}", summary="删除素材")
def delete_gallery(asset_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    try:
        service.delete_asset(session, asset_id)
    except service.MediaError as exc:
        _handle_media_error(exc)
    return {"message": "素材已删除"}


@router.get("/files/{filename}", summary="素材文件访问")
def gallery_file(filename: str) -> FileResponse:
    path = service.file_path(filename)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path)


# ---------- AI 图片生成（旧 /api/ai/images/generate） ----------


class AIImageRequest(BaseModel):
    prompt: str
    size: str = "1024x1024"
    count: int = 1
    model: str = ""


@router.post("/ai/images/generate", summary="AI 生成图片")
def generate_ai_images(
    body: AIImageRequest, session: Session = Depends(get_session)
) -> dict[str, Any]:
    try:
        assets, model = ai_image.generate_images(
            session, body.prompt, size=body.size, count=body.count, model=body.model
        )
    except ai_image.AIImageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "assets": assets,
        "model": model,
        "message": f"已生成并保存 {len(assets)} 张图片",
    }


@legacy_router.post("/api/ai/images/generate", summary="AI 生成图片（旧路径）")
def legacy_generate_ai_images(
    body: AIImageRequest, session: Session = Depends(get_session)
) -> dict[str, Any]:
    return generate_ai_images(body, session)


# ---------- 商品图片托管（旧 /api/images/* 语义） ----------


def _request_base_url(request: Request) -> str:
    return f"{request.url.scheme}://{request.headers.get('host') or request.url.netloc}"


@router.post("/images/upload", summary="上传商品图片")
async def upload_product_image(
    request: Request,
    file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    """multipart(file) 或 JSON base64({image: "data:..."}) 两种方式上传。"""
    try:
        if file is not None and file.filename:
            payload = await file.read()
            return images_service.upload_image(
                payload, file.filename, _request_base_url(request)
            )

        body = await request.json()
        data_url = str((body or {}).get("image") or "")
        if not data_url:
            raise HTTPException(status_code=400, detail="未选择文件")
        header, _, encoded = data_url.partition(",")
        ext = "jpg"
        for marker, mapped in (
            ("image/png", "png"),
            ("image/webp", "webp"),
            ("image/gif", "gif"),
        ):
            if marker in header:
                ext = mapped
                break
        try:
            payload = base64.b64decode(encoded)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"base64 解码失败: {exc}") from exc
        return images_service.upload_image(payload, f"image.{ext}", _request_base_url(request))
    except images_service.ImageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ImageTransferRequest(BaseModel):
    images: list[str] = Field(default_factory=list)


@router.post("/images/transfer", summary="批量转存外部图片")
def transfer_product_images(
    body: ImageTransferRequest, request: Request
) -> dict[str, Any]:
    if not body.images:
        raise HTTPException(status_code=400, detail="images 必须是非空数组")
    results = images_service.transfer_images(body.images, _request_base_url(request))
    return {"results": results, "total": len(results)}


@router.get("/image_proxy", summary="图片代理（绕过防盗链）")
def image_proxy(url: str = "") -> Response:
    """转发外部图片请求。

    1688/淘宝图有 Referer 防盗链，浏览器直连会被拒；老版前端统一把图片包成
    `/api/image_proxy?url=...`，此处保持同一路径与语义。
    """
    return _proxy_image(url)


@legacy_router.get("/api/image_proxy", summary="图片代理（旧路径）")
def legacy_image_proxy(url: str = "") -> Response:
    return _proxy_image(url)


def _proxy_image(url: str) -> Response:
    if not url:
        raise HTTPException(status_code=400, detail="缺少 url 参数")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="仅支持 http/https URL")

    request = urllib.request.Request(url)
    for key, value in images_service._DOWNLOAD_HEADERS.items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            content_type = resp.headers.get("Content-Type") or "image/jpeg"
            data = resp.read()
    except urllib.error.HTTPError as exc:
        raise HTTPException(status_code=exc.code, detail=f"图片请求失败: HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001 - 网络异常统一转 502
        raise HTTPException(status_code=502, detail=f"图片代理失败: {exc}") from exc

    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=86400", "Access-Control-Allow-Origin": "*"},
    )


# ---------- 水印模板 ----------

@router.get("/watermark/templates", summary="水印/改图模板列表")
def list_watermark_templates(
    keyword: str = "",
    kind: str = "",
    session: Session = Depends(get_session),
) -> dict[str, object]:
    items = service.list_templates(session, keyword=keyword, kind=kind or None)
    return {"list": [service.template_dict(item) for item in items], "total": len(items)}


class WatermarkTemplateCreate(BaseModel):
    name: str
    config: dict[str, Any] = Field(default_factory=dict)
    isDefault: bool = False


@router.post("/watermark/templates", summary="新增水印模板")
def create_watermark_template(
    body: WatermarkTemplateCreate, session: Session = Depends(get_session)
) -> dict[str, object]:
    try:
        template = service.create_template(
            session, body.name, body.config, is_default=body.isDefault
        )
    except service.MediaError as exc:
        _handle_media_error(exc)
    return service.template_dict(template)


class WatermarkTemplateUpdate(BaseModel):
    name: str | None = None
    config: dict[str, Any] | None = None
    isDefault: bool | None = None


@router.put("/watermark/templates/{template_id}", summary="更新水印模板")
def update_watermark_template(
    template_id: int, body: WatermarkTemplateUpdate, session: Session = Depends(get_session)
) -> dict[str, object]:
    try:
        template = service.update_template(
            session, template_id, name=body.name, config=body.config, is_default=body.isDefault
        )
    except service.MediaError as exc:
        _handle_media_error(exc)
    return service.template_dict(template)


@router.delete("/watermark/templates/{template_id}", summary="删除水印模板")
def delete_watermark_template(
    template_id: int, session: Session = Depends(get_session)
) -> dict[str, str]:
    try:
        service.delete_template(session, template_id)
    except service.MediaError as exc:
        _handle_media_error(exc)
    return {"message": "水印模板已删除"}


# ---------- 改图引擎：预览 ----------

@router.post("/image-engine/preview", summary="按模板配置预览改图效果（返回 webp 图片）")
async def image_engine_preview(
    file: UploadFile = File(...),
    config_json: str = Form("{}"),
    logo_file: UploadFile | None = File(None),
):
    """上传一张图 + 模板配置 JSON，返回处理后图片。用于模板编辑页实时预览。

    图片水印需要真实底图字节，配置里的 ``imageWatermarkUrl`` 是浏览器侧
    （可能是 blob:/data:/本地路径）地址，后端不能直接下载，故单独用
    ``logo_file`` 上传。未传且配置里给了可下载 URL 时，后端尝试自行拉取。
    """
    from . import image_engine

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="图片为空")
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="图片超过 10MB")
    try:
        import json as _json
        config = _json.loads(config_json) if config_json else {}
    except ValueError:
        raise HTTPException(status_code=422, detail="config_json 不是合法 JSON") from None

    logo_asset: bytes | None = None
    if logo_file is not None:
        logo_asset = await logo_file.read()
        if logo_asset and len(logo_asset) > 10 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="水印底图超过 10MB")
    if not logo_asset:
        logo_asset = _load_logo_from_config(config)

    try:
        out = image_engine.process_image_bytes(raw, config, logo_asset=logo_asset)
    except image_engine.ImageEngineError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(content=out, media_type="image/webp")


def _load_logo_from_config(config: dict[str, Any]) -> bytes | None:
    """按配置里的 imageWatermarkUrl 取水印底图字节；取不到返回 None。

    只接受后端可访问的来源：data: base64、/api/media/files/xxx 本地文件、
    以及公网 http(s)。浏览器侧 blob: 地址一律取不到，交给前端改传 logo_file。
    """
    if not isinstance(config, dict):
        return None
    url = str(config.get("imageWatermarkUrl") or "").strip()
    if not url:
        options = config.get("watermarkOptions")
        if isinstance(options, dict):
            url = str(options.get("imageWatermarkUrl") or "").strip()
    if not url:
        return None
    if url.startswith("blob:"):
        return None
    try:
        return images_service.fetch_image_bytes(url)
    except Exception:  # noqa: BLE001 - 底图取不到就不画图片水印
        return None


@router.get("/image-engine/options", summary="改图引擎支持的选项（前端渲染表单用）")
def image_engine_options() -> dict[str, Any]:
    from . import image_engine

    return {
        "positions": list(image_engine._POSITION_ANCHORS),
        "borderColors": list(image_engine._BORDER_COLORS),
        "maxLongSide": image_engine.MAX_LONG_SIDE,
        "outputFormats": ["webp", "jpeg", "png"],
    }


@router.get("/image-engine/status", summary="改图可用性：公网图片托管是否已配置")
def image_engine_status() -> dict[str, Any]:
    """改图会把图片转存到自有存储，Ozon 必须能公网拉取。

    未配置 IMAGE_BASE_URL 或对象存储时，改图后的图片是 127.0.0.1 地址，
    Ozon 拉不到 → 上架失败。前端据此提示用户。
    """
    from ...core import config as core_config

    public = images_service.has_public_hosting()
    return {
        "publicHosting": public,
        "imageBaseUrl": core_config.IMAGE_BASE_URL or "",
        "objectStorage": core_config.OBJECT_STORAGE_TYPE,
        "hint": "" if public else (
            "尚未配置公网图片托管：开启「改图」后图片会转存到本机（127.0.0.1），"
            "Ozon 无法访问会导致上架失败。请在 backend/.env 配置 IMAGE_BASE_URL"
            "（公网地址）或七牛云对象存储。"
        ),
    }


@router.get("/image-cleanup/status", summary="已上架商品的可清理图片统计")
def image_cleanup_status(session: Session = Depends(get_session)) -> dict[str, Any]:
    from . import cleanup

    return cleanup.cleanup_status(session)


@router.post("/image-cleanup/run", summary="清理已上架商品的托管图片（安全：仅删已上架）")
def image_cleanup_run(dryRun: bool = False, session: Session = Depends(get_session)) -> dict[str, Any]:
    from . import cleanup

    return cleanup.cleanup_published_images(session, dry_run=dryRun)
