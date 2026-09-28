"""商品模板业务逻辑。"""
from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import ProductTemplate

LISTING_MODES = {"match_existing", "copy_as_new", "create_new"}
IMAGE_SOURCES = {"current", "competitor", "supplier"}
PUBLISH_METHODS = {"api"}
EDITABLE = (
    "name", "enabled", "note", "publish_method", "listing_mode", "default_stock",
    "ai_title_enabled", "title_prompt", "ai_image_enabled", "image_prompt",
    "image_input_source", "watermark_enabled", "watermark_template_id", "settings",
)


class TemplateError(ValueError):
    pass


def template_dict(row: ProductTemplate) -> dict[str, Any]:
    return {
        "id": row.id, "name": row.name, "enabled": bool(row.enabled), "note": row.note,
        "publishMethod": row.publish_method, "listingMode": row.listing_mode,
        "defaultStock": int(row.default_stock or 0),
        "aiTitleEnabled": bool(row.ai_title_enabled), "titlePrompt": row.title_prompt,
        "aiImageEnabled": bool(row.ai_image_enabled), "imagePrompt": row.image_prompt,
        "imageInputSource": row.image_input_source,
        "watermarkEnabled": bool(row.watermark_enabled), "watermarkTemplateId": row.watermark_template_id,
        "settings": row.settings or {}, "version": int(row.version or 1),
        "createdAt": row.created_at.isoformat(sep=" ", timespec="seconds") if row.created_at else None,
        "updatedAt": row.updated_at.isoformat(sep=" ", timespec="seconds") if row.updated_at else None,
    }


def list_templates(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ProductTemplate).order_by(ProductTemplate.enabled.desc(), ProductTemplate.name)
    ).all()
    return [template_dict(row) for row in rows]


def get_template(session: Session, template_id: str) -> dict[str, Any] | None:
    row = session.get(ProductTemplate, template_id)
    return template_dict(row) if row else None


def _validate(payload: dict[str, Any]) -> None:
    if payload.get("publish_method") not in PUBLISH_METHODS:
        raise TemplateError("发布方式仅支持 api")
    if payload.get("listing_mode") not in LISTING_MODES:
        raise TemplateError("上架模式非法")
    if payload.get("image_input_source") not in IMAGE_SOURCES:
        raise TemplateError("图片来源非法")
    try:
        if int(payload.get("default_stock") or 0) < 0:
            raise TemplateError("默认库存不能为负")
    except (TypeError, ValueError):
        raise TemplateError("默认库存必须是非负整数") from None


def create_template(session: Session, payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise TemplateError("模板名称不能为空")
    if session.scalar(select(func.count()).select_from(ProductTemplate).where(ProductTemplate.name == name)):
        raise TemplateError(f"模板名称「{name}」已存在")
    _validate(payload)
    row = ProductTemplate(id=uuid4().hex, name=name)
    for field in EDITABLE:
        if field in payload and field != "name":
            setattr(row, field, payload[field])
    session.add(row)
    session.flush()
    return template_dict(row)


def update_template(session: Session, template_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    row = session.get(ProductTemplate, template_id)
    if row is None:
        raise TemplateError("模板不存在")
    if "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise TemplateError("模板名称不能为空")
        conflict = session.scalar(select(func.count()).select_from(ProductTemplate)
                                  .where(ProductTemplate.name == name, ProductTemplate.id != template_id))
        if conflict:
            raise TemplateError(f"模板名称「{name}」已存在")
        row.name = name
    merged = {**template_dict(row), **payload}
    merged.setdefault("publish_method", row.publish_method)
    merged.setdefault("listing_mode", row.listing_mode)
    merged.setdefault("image_input_source", row.image_input_source)
    merged.setdefault("default_stock", row.default_stock)
    _validate(merged)
    for field in EDITABLE:
        if field in payload and field != "name":
            setattr(row, field, payload[field])
    row.version = int(row.version or 1) + 1
    session.flush()
    return template_dict(row)


def delete_template(session: Session, template_id: str) -> bool:
    row = session.get(ProductTemplate, template_id)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True
