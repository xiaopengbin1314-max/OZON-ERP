"""Rich-content domain service: assets, templates, AI drafting and translation.

The Ozon rich-content document is a JSON object ``{"content": [...], "version": 0.3}``.
Widgets are kept exactly as the official constructor emits them so the same payload
can be stored on a product and published without a second transformation.
"""
from __future__ import annotations

import copy
import json
import re
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core import config as core_config
from ...shared import ai_service
from ..media import images as media_images
from .models import RichContentTemplate

RICH_CONTENT_DIR = core_config.BACKEND_DIR / "utils" / "RichContent"
RICH_FILES_DIR = RICH_CONTENT_DIR / "RichContent_files"
EDITOR_HTML = core_config.BACKEND_DIR / "templates" / "rich_editor.html"
BCS_EDITOR_HTML = core_config.BACKEND_DIR / "templates" / "bcs_editor.html"

BUILTIN_TEMPLATES = {"desktop": "Desktop.json", "schema": "schema.json"}
SAFE_STATIC_FILES = {
    "main.css",
    "m=el_main_css",
    "main.js",
    "bcs_editor.css",
    "bcs_editor.js",
    "roll.png",
    "billboard.png",
    "chess.png",
    "chess-reverse.png",
    "tile-xl.png",
    "tile-l.png",
    "video.png",
    "chess-tile-secondary.png",
    "images_widget-previews_text-block2.png",
    "list.png",
    "table.png",
    "640x640.png",
}
ALLOWED_IMAGE_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp", "GIF": "gif"}
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
MAX_WIDGETS = 120
TEXT_KEYS = {"content", "text", "title"}
SUPPORTED_LANGUAGES = {"ru", "en", "de", "zh"}


class RichContentError(ValueError):
    """A user-correctable rich-content problem."""


# ---------- built-in assets ----------


def load_builtin_template(kind: str) -> dict[str, Any]:
    filename = BUILTIN_TEMPLATES.get(kind)
    if not filename:
        raise RichContentError(f"未知模板类型：{kind}")
    path = RICH_CONTENT_DIR / filename
    if not path.exists():
        raise RichContentError(f"模板文件不存在：{filename}")
    return json.loads(path.read_text(encoding="utf-8"))


def editor_html_path() -> Path:
    if not BCS_EDITOR_HTML.exists():
        raise RichContentError("富内容编辑器模板不存在")
    return BCS_EDITOR_HTML


def classic_editor_html_path() -> Path:
    if not EDITOR_HTML.exists():
        raise RichContentError("经典富内容编辑器模板不存在")
    return EDITOR_HTML


def static_asset_path(filename: str) -> Path:
    if filename not in SAFE_STATIC_FILES:
        raise RichContentError("不允许访问该静态文件")
    path = RICH_FILES_DIR / filename
    if not path.exists():
        raise RichContentError("静态文件不存在")
    return path


# ---------- document helpers ----------


def normalize_document(payload: Any) -> dict[str, Any]:
    """Validate and normalize a rich-content document."""
    if isinstance(payload, list):
        payload = {"content": payload, "version": 0.3}
    if not isinstance(payload, dict):
        raise RichContentError("富内容必须是 JSON 对象")
    content = payload.get("content")
    if not isinstance(content, list):
        raise RichContentError("富内容缺少 content 数组")
    if len(content) > MAX_WIDGETS:
        raise RichContentError(f"模块数量超过上限（{MAX_WIDGETS}）")
    cleaned: list[dict[str, Any]] = []
    for index, widget in enumerate(content):
        if not isinstance(widget, dict) or not widget.get("widgetName"):
            raise RichContentError(f"第 {index + 1} 个模块缺少 widgetName")
        cleaned.append(widget)
    version = payload.get("version", 0.3)
    try:
        version = float(version)
    except (TypeError, ValueError):
        raise RichContentError("version 必须是数字") from None
    document = {"content": cleaned, "version": version}
    if len(json.dumps(document, ensure_ascii=False).encode("utf-8")) > MAX_DOCUMENT_BYTES:
        raise RichContentError("富内容超过 4MB 上限")
    return document


def _text_block(title: str, text: str) -> dict[str, Any]:
    return {
        "widgetName": "raTextBlock",
        "title": {
            "items": [{"type": "text", "content": title}],
            "size": "size5",
            "color": "color1",
        },
        "theme": "primary",
        "padding": "type2",
        "gapSize": "m",
        "text": {
            "size": "size2",
            "align": "left",
            "color": "color1",
            "items": [{"type": "text", "content": text}],
        },
    }


def _image_block(url: str) -> dict[str, Any]:
    return {
        "img": {
            "src": url,
            "srcMobile": url,
            "alt": "",
            "position": "to_the_edge",
            "positionMobile": "to_the_edge",
        }
    }


def build_gallery_widgets(urls: Iterable[str], title: str = "") -> list[dict[str, Any]]:
    """Turn uploaded images into valid showcase widgets (2-4 / 3 / 4 / roll)."""
    clean = [url for url in urls if isinstance(url, str) and url.strip()]
    if not clean:
        raise RichContentError("没有可用图片")
    widgets: list[dict[str, Any]] = []
    index = 0
    total = len(clean)
    while index < total:
        left = total - index
        if left >= 4:
            take, kind = 4, "tileM"
        elif left == 3:
            take, kind = 3, "tileL"
        elif left == 2:
            take, kind = 2, "tileXL"
        else:
            take, kind = 1, "roll"
        chunk = clean[index : index + take]
        widgets.append(
            {
                "widgetName": "raShowcase",
                "type": kind,
                "blocks": [_image_block(url) for url in chunk],
            }
        )
        index += take
    if title and widgets:
        widgets.insert(0, _text_block(title, ""))
    return widgets


# ---------- template storage ----------


def list_templates(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(RichContentTemplate).order_by(RichContentTemplate.updated_at.desc())
    ).all()
    return [row.summary() for row in rows]


def get_template(session: Session, template_id: int) -> dict[str, Any]:
    row = session.get(RichContentTemplate, template_id)
    if row is None:
        raise RichContentError("模板不存在")
    return row.detail()


def save_template(
    session: Session,
    name: str,
    payload: Any,
    template_id: int | None = None,
) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise RichContentError("请填写模板名称")
    if len(name) > 120:
        raise RichContentError("模板名称不能超过 120 字")
    document = normalize_document(payload)

    duplicate = session.scalar(
        select(RichContentTemplate).where(RichContentTemplate.name == name)
    )
    row: RichContentTemplate | None = None
    if template_id:
        row = session.get(RichContentTemplate, template_id)
        if row is None:
            raise RichContentError("模板不存在")
        if duplicate is not None and duplicate.id != row.id:
            raise RichContentError("同名模板已存在")
    elif duplicate is not None:
        row = duplicate
    else:
        row = RichContentTemplate(name=name)

    row.name = name
    row.content = document
    row.widget_count = len(document["content"])
    session.add(row)
    session.commit()
    session.refresh(row)
    return row.detail()


def delete_template(session: Session, template_id: int) -> None:
    row = session.get(RichContentTemplate, template_id)
    if row is None:
        raise RichContentError("模板不存在")
    session.delete(row)
    session.commit()


# ---------- uploads ----------


def save_uploaded_image(data: bytes, filename: str, base_url: str) -> dict[str, Any]:
    if not data:
        raise RichContentError("上传文件为空")
    if len(data) > core_config.MAX_IMAGE_SIZE:
        limit_mb = core_config.MAX_IMAGE_SIZE // 1024 // 1024
        raise RichContentError(f"图片大小超过限制（{limit_mb}MB）")
    try:
        from PIL import Image, UnidentifiedImageError

        with Image.open(BytesIO(data)) as image:
            image.verify()
            fmt = (image.format or "").upper()
            width, height = image.size
    except UnidentifiedImageError:
        raise RichContentError("不是有效的图片文件") from None
    except Exception as exc:  # pragma: no cover - PIL backend specific
        raise RichContentError(f"图片解析失败：{exc}") from None
    ext = ALLOWED_IMAGE_FORMATS.get(fmt)
    if not ext:
        raise RichContentError("仅支持 PNG / JPG / WEBP / GIF 图片")
    url = media_images.save_image(data, ext, base_url)
    return {
        "url": url,
        "filename": url.rsplit("/", 1)[-1],
        "width": width,
        "height": height,
        "size": len(data),
        "originalName": filename or "",
    }


# ---------- AI ----------


def _strip_code_fence(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _parse_json_object(text: str) -> dict[str, Any]:
    text = _strip_code_fence(text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise RichContentError("AI 未返回 JSON 对象")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RichContentError(f"AI 返回的 JSON 无法解析：{exc}") from None
    if not isinstance(data, dict):
        raise RichContentError("AI 返回的不是 JSON 对象")
    return data


def _parse_json_array(text: str) -> list[Any]:
    text = _strip_code_fence(text)
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end <= start:
        raise RichContentError("AI 未返回 JSON 数组")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RichContentError(f"AI 返回的 JSON 无法解析：{exc}") from None
    if not isinstance(data, list):
        raise RichContentError("AI 返回的不是 JSON 数组")
    return data


def ai_generate(
    title: str,
    description: str,
    attributes: dict[str, Any] | None,
    language: str = "ru",
    image_urls: list[str] | None = None,
) -> dict[str, Any]:
    """Draft 2-5 Russian rich-text blocks for a product."""
    language = language if language in SUPPORTED_LANGUAGES else "ru"
    product_title = (title or "").strip()
    product_description = (description or "").strip()
    if not product_title and not product_description:
        raise RichContentError("请先填写商品标题或描述")
    payload = {
        "outputs": {"rich_blocks": True, "title": False, "description": False},
        "product_info": {
            "title": product_title,
            "description": product_description,
            "attributes": attributes or {},
        },
        "sources": {"product": product_description, "title": product_title},
        "known_facts": [],
        "pending_attributes": [],
    }
    raw = ai_service.generate(
        "product_optimization",
        json.dumps(payload, ensure_ascii=False),
        {
            "language": language,
            "image_urls": image_urls or [],
        },
    )
    data = _parse_json_object(raw)
    blocks = data.get("rich_blocks")
    widgets: list[dict[str, Any]] = []
    if isinstance(blocks, list):
        for block in blocks[:5]:
            if not isinstance(block, dict):
                continue
            block_title = str(block.get("title") or "").strip()
            block_text = str(block.get("text") or "").strip()
            if block_title or block_text:
                widgets.append(_text_block(block_title or product_title[:80], block_text))
    if not widgets:
        fallback = product_description or data.get("description") or ""
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", str(fallback)) if p.strip()]
        if not paragraphs:
            raise RichContentError("AI 没有生成可用内容，请补充商品描述后重试")
        widgets = [_text_block(product_title[:80] or "Описание", p) for p in paragraphs[:5]]
    return {
        "content": widgets,
        "count": len(widgets),
        "title": str(data.get("title") or "").strip(),
        "description": str(data.get("description") or "").strip(),
    }


def _collect_texts(node: Any, path: tuple[Any, ...] = ()) -> list[tuple[tuple[Any, ...], str]]:
    found: list[tuple[tuple[Any, ...], str]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            child = path + (key,)
            if isinstance(value, str):
                if key in TEXT_KEYS and value.strip() and not value.startswith(("http://", "https://", "data:")):
                    found.append((child, value))
            else:
                found.extend(_collect_texts(value, child))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_collect_texts(value, path + (index,)))
    return found


def _set_by_path(node: Any, path: tuple[Any, ...], value: Any) -> None:
    current = node
    for key in path[:-1]:
        current = current[key]
    current[path[-1]] = value


def _translate_chunk(texts: list[str], language: str) -> list[str]:
    raw = ai_service.generate(
        "translate",
        json.dumps(texts, ensure_ascii=False),
        {"language": language},
    )
    try:
        result = _parse_json_array(raw)
        if len(result) == len(texts) and all(isinstance(item, str) for item in result):
            return result
    except RichContentError:
        pass
    # Some models ignore the array instruction; fall back to one call per item.
    translated: list[str] = []
    for text in texts:
        translated.append(
            ai_service.generate("translate", text, {"language": language}).strip()
        )
    return translated


def ai_translate_document(document: Any, language: str = "ru") -> dict[str, Any]:
    language = language if language in SUPPORTED_LANGUAGES else "ru"
    normalized = normalize_document(document)
    items = _collect_texts(normalized["content"])
    if not items:
        raise RichContentError("当前富内容没有可翻译文本")
    values = [text for _, text in items]
    translated: list[str] = []
    index = 0
    while index < len(values):
        chunk: list[str] = []
        size = 0
        while index < len(values) and size < 3500 and len(chunk) < 12:
            chunk.append(values[index])
            size += len(values[index])
            index += 1
        translated.extend(_translate_chunk(chunk, language))
    if len(translated) != len(values):
        raise RichContentError("翻译结果数量与原文不一致")
    result = copy.deepcopy(normalized)
    for (path, _), text in zip(items, translated):
        _set_by_path(result["content"], path, text)
    return result
