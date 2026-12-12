"""商品模板 API。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...core.database import get_session
from . import service

router = APIRouter(prefix="/api/templates", tags=["templates"])


class TemplateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    note: str = Field(default="", max_length=2000)
    publishMethod: str = "api"
    listingMode: str = "match_existing"
    defaultStock: int = Field(default=0, ge=0)
    aiTitleEnabled: bool = False
    titlePrompt: str = Field(default="", max_length=4000)
    aiImageEnabled: bool = False
    imagePrompt: str = Field(default="", max_length=4000)
    imageInputSource: str = "current"
    watermarkEnabled: bool = False
    watermarkTemplateId: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class TemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    note: str | None = Field(default=None, max_length=2000)
    publishMethod: str | None = None
    listingMode: str | None = None
    defaultStock: int | None = Field(default=None, ge=0)
    aiTitleEnabled: bool | None = None
    titlePrompt: str | None = Field(default=None, max_length=4000)
    aiImageEnabled: bool | None = None
    imagePrompt: str | None = Field(default=None, max_length=4000)
    imageInputSource: str | None = None
    watermarkEnabled: bool | None = None
    watermarkTemplateId: str | None = None
    settings: dict[str, Any] | None = None


_CAMEL_TO_SNAKE = {
    "publishMethod": "publish_method", "listingMode": "listing_mode", "defaultStock": "default_stock",
    "aiTitleEnabled": "ai_title_enabled", "titlePrompt": "title_prompt", "aiImageEnabled": "ai_image_enabled",
    "imagePrompt": "image_prompt", "imageInputSource": "image_input_source",
    "watermarkEnabled": "watermark_enabled", "watermarkTemplateId": "watermark_template_id",
}


def _to_snake(payload: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in payload.items():
        if key == "enabled" or key == "settings" or key == "name" or key == "note":
            out[key] = (1 if value else 0) if key == "enabled" else value
        elif key in _CAMEL_TO_SNAKE:
            snake = _CAMEL_TO_SNAKE[key]
            out[snake] = (1 if value else 0) if isinstance(value, bool) and snake.endswith("enabled") else value
        else:
            out[key] = value
    return out


@router.get("", summary="模板列表")
def list_templates(session: Session = Depends(get_session)) -> dict[str, Any]:
    return {"list": service.list_templates(session)}


@router.post("", summary="新建模板")
def create_template(body: TemplateBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.create_template(session, _to_snake(body.model_dump()))
    except service.TemplateError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/{template_id}", summary="模板详情")
def get_template(template_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    result = service.get_template(session, template_id)
    if result is None:
        raise HTTPException(404, "模板不存在")
    return result


@router.put("/{template_id}", summary="更新模板")
def update_template(template_id: str, body: TemplateUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        return service.update_template(session, template_id, _to_snake(body.model_dump(exclude_none=True)))
    except service.TemplateError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/{template_id}", summary="删除模板")
def delete_template(template_id: str, session: Session = Depends(get_session)) -> dict[str, str]:
    if not service.delete_template(session, template_id):
        raise HTTPException(404, "模板不存在")
    return {"message": "删除成功"}
