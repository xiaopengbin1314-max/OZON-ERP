"""Rich-content API: editor shell, built-in assets, templates, AI and uploads."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import service

router = APIRouter(prefix="/api/rich_content", tags=["rich-content"])


def _handle_error(exc: service.RichContentError) -> None:
    raise HTTPException(status_code=400, detail=str(exc))


def _request_base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


class TemplateBody(BaseModel):
    id: int | None = None
    name: str = Field(default="", max_length=120)
    content: dict[str, Any] | list[Any]


class GenerateBody(BaseModel):
    title: str = ""
    description: str = ""
    attributes: dict[str, Any] | None = None
    language: str = "ru"
    imageUrls: list[str] = Field(default_factory=list)


class TranslateBody(BaseModel):
    content: dict[str, Any] | list[Any]
    language: str = "ru"


class LayoutBody(BaseModel):
    images: list[str] = Field(default_factory=list)
    title: str = ""


@router.get("/health", summary="富内容能力自检")
def health() -> dict[str, object]:
    return {
        "ok": True,
        "editor": service.BCS_EDITOR_HTML.exists(),
        "classicEditor": service.EDITOR_HTML.exists(),
        "templates": sorted(service.BUILTIN_TEMPLATES),
        "staticFiles": len(service.SAFE_STATIC_FILES),
    }


@router.get("/editor", summary="富内容可视化编辑器")
def editor() -> FileResponse:
    try:
        path = service.editor_html_path()
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    return FileResponse(
        path,
        media_type="text/html; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/editor/classic", summary="经典富内容编辑器")
def classic_editor() -> FileResponse:
    try:
        path = service.classic_editor_html_path()
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    return FileResponse(
        path,
        media_type="text/html; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.get("/template/{kind}", summary="内置富内容模板")
def builtin_template(kind: str) -> dict[str, object]:
    try:
        return {"code": 200, "msg": "ok", "data": service.load_builtin_template(kind)}
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc


@router.get("/static/{filename}", summary="编辑器静态资源")
def static_asset(filename: str) -> FileResponse:
    try:
        path = service.static_asset_path(filename)
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    return FileResponse(path)


@router.get("/templates", summary="模板列表")
def list_templates(session: Session = Depends(get_session)) -> dict[str, object]:
    return {"list": service.list_templates(session)}


@router.get("/templates/{template_id}", summary="模板详情")
def get_template(
    template_id: int, session: Session = Depends(get_session)
) -> dict[str, object]:
    try:
        return {"template": service.get_template(session, template_id)}
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc


@router.post("/templates", summary="保存或更新模板")
def save_template(
    body: TemplateBody, session: Session = Depends(get_session)
) -> dict[str, object]:
    try:
        return {
            "template": service.save_template(
                session, body.name, body.content, template_id=body.id
            )
        }
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc


@router.delete("/templates/{template_id}", summary="删除模板")
def delete_template(
    template_id: int, session: Session = Depends(get_session)
) -> dict[str, object]:
    try:
        service.delete_template(session, template_id)
        return {"ok": True}
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc


@router.post("/upload", summary="上传富内容图片")
def upload_images(
    request: Request,
    files: list[UploadFile] = File(...),
) -> dict[str, object]:
    base_url = _request_base_url(request)
    uploaded: list[dict[str, Any]] = []
    try:
        for item in files[:12]:
            data = item.file.read()
            uploaded.append(
                service.save_uploaded_image(data, item.filename or "", base_url)
            )
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    return {"list": uploaded, "urls": [item["url"] for item in uploaded]}


@router.post("/layout", summary="一键多图排版")
def layout_images(body: LayoutBody) -> dict[str, object]:
    try:
        widgets = service.build_gallery_widgets(body.images, title=body.title)
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    return {"content": widgets, "count": len(widgets)}


@router.post("/ai/generate", summary="AI 生成富内容")
def ai_generate(body: GenerateBody) -> dict[str, object]:
    try:
        return service.ai_generate(
            body.title,
            body.description,
            body.attributes,
            language=body.language,
            image_urls=body.imageUrls,
        )
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ai/translate", summary="翻译整份富内容")
def ai_translate(body: TranslateBody) -> dict[str, object]:
    try:
        return {"content": service.ai_translate_document(body.content, body.language)}
    except service.RichContentError as exc:
        _handle_error(exc)
        raise AssertionError("unreachable") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
