"""已上架商品的托管图片清理（安全版）。

只有**商品已上架成功**（Ozon 已抓走图片副本）时，才删除我们托管的图片，
避免在途商品图片 404 导致上架失败。用于控制图床占用（如免费额度 1000 张）。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..catalog.models import Product
from . import images as images_service

# 视为"Ozon 已抓走副本、可安全删图"的状态
PUBLISHED_STATUSES = {"published", "published_with_errors"}


def _collect_urls(product: Product) -> list[str]:
    urls: list[str] = []
    for url in product.images or []:
        if isinstance(url, str):
            urls.append(url)
    for url in product.detail_images or []:
        if isinstance(url, str):
            urls.append(url)
    for sku in product.skus or []:
        if not isinstance(sku, dict):
            continue
        if isinstance(sku.get("image"), str):
            urls.append(sku["image"])
        for url in sku.get("images") or []:
            if isinstance(url, str):
                urls.append(url)
    return urls


def cleanup_status(session: Session) -> dict[str, Any]:
    """统计可清理（已上架）与不可清理（在途/未上架）的托管图片数。"""
    rows = session.scalars(select(Product)).all()
    deletable = 0
    protected = 0
    for product in rows:
        hosted = [u for u in _collect_urls(product) if images_service.is_hosted_image(u)]
        if not hosted:
            continue
        if product.status == "published" or (product.publish_status or "") in PUBLISHED_STATUSES:
            deletable += len(hosted)
        else:
            protected += len(hosted)
    return {"deletable": deletable, "protected": protected}


def cleanup_published_images(session: Session, *, dry_run: bool = False) -> dict[str, Any]:
    """删除**已上架成功**商品的托管图片。

    dry_run=True 只统计不删。返回 {deleted, protected, skipped, freedFiles}。
    """
    rows = session.scalars(select(Product)).all()
    deleted = protected = 0
    for product in rows:
        hosted = [u for u in _collect_urls(product) if images_service.is_hosted_image(u)]
        if not hosted:
            continue
        published = product.status == "published" or (product.publish_status or "") in PUBLISHED_STATUSES
        if not published:
            protected += len(hosted)
            continue
        if dry_run:
            deleted += len(hosted)
            continue
        for url in hosted:
            if images_service.delete_hosted_image(url):
                deleted += 1
    return {"deleted": deleted, "protected": protected, "dryRun": dry_run}
