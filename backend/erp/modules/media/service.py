"""图库与水印模板业务逻辑。

自旧 gallery_routes.py / watermark_routes.py 平移，数据访问由原生 SQL 改为 ORM。
业务错误统一抛 MediaError，由 router 层转为 HTTP 400。
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import GALLERY_DIR
from .models import GalleryAsset, WatermarkTemplate

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
MAX_IMAGE_SIZE = 10 * 1024 * 1024


class MediaError(ValueError):
    """业务错误（参数非法、资源不存在等）。"""


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]+", "_", str(name or ""), flags=re.UNICODE).strip(" ._")
    return cleaned[:120] or "image"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(sep=" ", timespec="seconds") if value else None


def asset_dict(asset: GalleryAsset) -> dict[str, Any]:
    return {
        "id": asset.id,
        "filename": asset.filename,
        "original_name": asset.original_name,
        "title": asset.title,
        "mime_type": asset.mime_type,
        "file_size": asset.file_size,
        "source": asset.source,
        "prompt": asset.prompt,
        "tags": list(asset.tags or []),
        "favorite": bool(asset.favorite),
        "url": f"/api/media/files/{asset.filename}",
        "created_at": _iso(asset.created_at),
        "updated_at": _iso(asset.updated_at),
    }


def template_dict(template: WatermarkTemplate) -> dict[str, Any]:
    return {
        "id": template.id,
        "name": template.name,
        "config": dict(template.config or {}),
        "isDefault": bool(template.is_default),
        "createdAt": _iso(template.created_at),
        "updatedAt": _iso(template.updated_at),
    }


# ---------- 图库 ----------


def file_path(filename: str):
    """素材在磁盘上的落盘路径（统一走 service，便于测试替换目录）。"""
    return GALLERY_DIR / Path(filename).name


def list_assets(
    session: Session, keyword: str = "", source: str = "", favorite: bool = False
) -> list[GalleryAsset]:
    query = select(GalleryAsset)
    if keyword:
        like = f"%{keyword}%"
        query = query.where(
            GalleryAsset.title.ilike(like)
            | GalleryAsset.original_name.ilike(like)
            | GalleryAsset.prompt.ilike(like)
        )
    if source:
        query = query.where(GalleryAsset.source == source)
    if favorite:
        query = query.where(GalleryAsset.favorite.is_(True))
    return list(
        session.scalars(query.order_by(GalleryAsset.created_at.desc(), GalleryAsset.id.desc()))
    )


def save_upload(
    session: Session,
    data: bytes,
    original_name: str,
    source: str = "upload",
    prompt: str = "",
    tags: list[str] | None = None,
) -> GalleryAsset:
    if len(data) > MAX_IMAGE_SIZE:
        raise MediaError("图片超过 10MB 限制")
    ext = os.path.splitext(original_name or "")[1].lower().lstrip(".")
    if ext not in ALLOWED_EXTENSIONS:
        raise MediaError(f"不支持的图片格式: {original_name}")
    filename = f"{uuid.uuid4().hex}.{ext}"
    (GALLERY_DIR / filename).write_bytes(data)
    asset = GalleryAsset(
        filename=filename,
        original_name=_safe_name(original_name),
        title=os.path.splitext(_safe_name(original_name))[0],
        mime_type=f"image/{'jpeg' if ext == 'jpg' else ext}",
        file_size=len(data),
        source=source,
        prompt=prompt,
        tags=tags or [],
    )
    session.add(asset)
    session.flush()
    return asset


def update_asset(
    session: Session,
    asset_id: int,
    *,
    title: str | None = None,
    favorite: bool | None = None,
    tags: list[str] | None = None,
) -> GalleryAsset:
    asset = session.get(GalleryAsset, asset_id)
    if not asset:
        raise MediaError("素材不存在")
    if title is not None:
        asset.title = _safe_name(title)
    if favorite is not None:
        asset.favorite = favorite
    if tags is not None:
        asset.tags = [str(tag).strip() for tag in tags if str(tag).strip()]
    session.flush()
    return asset


def delete_asset(session: Session, asset_id: int) -> None:
    asset = session.get(GalleryAsset, asset_id)
    if not asset:
        raise MediaError("素材不存在")
    path = GALLERY_DIR / asset.filename
    if path.is_file():
        try:
            path.unlink()
        except OSError as exc:
            # Windows 下刚预览过的文件可能短暂被锁，元数据删除不受影响，孤儿文件可后续清理
            print(f"[图库] 文件暂时无法删除 {path}: {exc}")
    session.delete(asset)
    session.flush()


# ---------- 水印模板 ----------


TEMPLATE_KINDS = ("watermark", "retouch")

# 改图模板（retouch）独有的配置键；历史数据没有 kind 标记，只能靠这些键反推归属
_RETOUCH_ONLY_KEYS = (
    "enableZoom",
    "zoomScale",
    "enableBorder",
    "borderColor",
    "enablePixelPerturbation",
    "enableAspectRatio",
    "aspectRatioWidth",
    "aspectRatioHeight",
    "outputFormat",
)


def template_kind(config: dict[str, Any] | None) -> str:
    """判定模板归属：优先读 config.kind，历史数据按改图专有键反推。"""
    data = config or {}
    kind = str(data.get("kind") or "").strip().lower()
    if kind in TEMPLATE_KINDS:
        return kind
    if any(key in data for key in _RETOUCH_ONLY_KEYS):
        return "retouch"
    return "watermark"


def list_templates(
    session: Session, keyword: str = "", kind: str | None = None
) -> list[WatermarkTemplate]:
    query = select(WatermarkTemplate)
    if keyword:
        query = query.where(WatermarkTemplate.name.ilike(f"%{keyword}%"))
    rows = list(
        session.scalars(
            query.order_by(WatermarkTemplate.is_default.desc(), WatermarkTemplate.id.asc())
        )
    )
    if kind in TEMPLATE_KINDS:
        rows = [row for row in rows if template_kind(row.config) == kind]
    return rows


def _clear_default(session: Session) -> None:
    for other in session.scalars(
        select(WatermarkTemplate).where(WatermarkTemplate.is_default.is_(True))
    ):
        other.is_default = False


def create_template(
    session: Session, name: str, config: dict[str, Any], is_default: bool = False
) -> WatermarkTemplate:
    name = str(name or "").strip()
    if not name:
        raise MediaError("模板名称不能为空")
    if config is None:
        raise MediaError("config 不能为空")
    config = dict(config)
    config.setdefault("kind", template_kind(config))
    if session.scalars(
        select(WatermarkTemplate).where(WatermarkTemplate.name == name)
    ).first():
        raise MediaError("模板名称已存在")
    if is_default:
        _clear_default(session)
    template = WatermarkTemplate(name=name, config=config, is_default=is_default)
    session.add(template)
    session.flush()
    return template


def update_template(
    session: Session,
    template_id: int,
    *,
    name: str | None = None,
    config: dict[str, Any] | None = None,
    is_default: bool | None = None,
) -> WatermarkTemplate:
    template = session.get(WatermarkTemplate, template_id)
    if not template:
        raise MediaError("水印模板不存在")
    if name is not None:
        cleaned = str(name).strip()
        if not cleaned:
            raise MediaError("模板名称不能为空")
        if cleaned != template.name and session.scalars(
            select(WatermarkTemplate).where(WatermarkTemplate.name == cleaned)
        ).first():
            raise MediaError("模板名称已存在")
        template.name = cleaned
    if config is not None:
        merged = dict(config)
        merged.setdefault("kind", template_kind(template.config))
        template.config = merged
    if is_default:
        _clear_default(session)
        template.is_default = True
    elif is_default is False:
        template.is_default = False
    session.flush()
    return template


def delete_template(session: Session, template_id: int) -> None:
    template = session.get(WatermarkTemplate, template_id)
    if not template:
        raise MediaError("水印模板不存在")
    session.delete(template)
    session.flush()
