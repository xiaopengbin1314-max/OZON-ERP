"""商品池 ORM 实体（自旧 JSON 文件 + SQLite 表迁入 PG geekozon schema）。

Product 采用"核心字段独立列 + 结构化数据 JSON 列"的设计：
查询字段（标题/状态/分组/来源/类目 ID 等）单独建列，图片、SKU、属性等
结构化数据用 JSON 列，另设 extra 列承接旧数据中的未知字段，保证迁移不丢数据。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base

# 兼容 SQLite/PG 测试：JSONB 仅 PG 可用，统一用 sa.JSON（两者均可）
from sqlalchemy import JSON  # noqa: E402

JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    # 基础信息
    title: Mapped[str] = mapped_column(Text, default="")
    platform: Mapped[str] = mapped_column(String(32), default="ozon")
    status: Mapped[str] = mapped_column(String(16), default="unpublished")  # unpublished/scheduled/published
    price: Mapped[float] = mapped_column(Float, default=0)
    old_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_range: Mapped[str] = mapped_column(String(64), default="")
    currency: Mapped[str] = mapped_column(String(8), default="")
    currency_code: Mapped[str] = mapped_column(String(8), default="")
    original_url: Mapped[str] = mapped_column(Text, default="")
    sku: Mapped[str] = mapped_column(String(128), default="")  # 主 SKU（去重回查用）
    product_id: Mapped[str] = mapped_column(String(64), default="")  # 来源平台商品 ID
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(Text, default="")
    category_id: Mapped[str] = mapped_column(String(64), default="")
    brand: Mapped[str] = mapped_column(String(120), default="")
    # 发布状态
    publish_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    publish_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ozon_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ai_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 来源
    source_id: Mapped[str] = mapped_column(String(64), default="")
    source_name: Mapped[str] = mapped_column(String(120), default="")
    source_link: Mapped[str] = mapped_column(Text, default="")
    source_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    seller: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    # 类目
    description_category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    type_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    category_match: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    # 采集箱管理
    grp: Mapped[str] = mapped_column(String(64), default="未分组")  # group
    store: Mapped[str] = mapped_column(String(120), default="")
    store_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assignee: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    claimed_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 重量尺寸
    weight: Mapped[str] = mapped_column(String(32), default="")
    weight_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight_unit: Mapped[str] = mapped_column(String(8), default="g")
    length: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[float | None] = mapped_column(Float, nullable=True)
    height: Mapped[float | None] = mapped_column(Float, nullable=True)
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)
    # 发布相关
    vat_rate: Mapped[str] = mapped_column(String(16), default="")
    merge_code: Mapped[str] = mapped_column(String(64), default="")
    offer_id: Mapped[str] = mapped_column(String(128), default="")
    package_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    points_for_reviews: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 富内容
    content_type: Mapped[str] = mapped_column(String(32), default="")
    rich_content: Mapped[str] = mapped_column(Text, default="")
    content_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    scanner_version: Mapped[str] = mapped_column(String(32), default="")
    variant_detail_coverage: Mapped[Any] = mapped_column(JSON_TYPE, nullable=True)
    cover_video_url: Mapped[str] = mapped_column(Text, default="")
    # 结构化 JSON 字段
    images: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    detail_images: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    videos: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    video_list: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    sku_list: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    variants: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    skus: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    attributes: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    sku_attrs: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    source_links: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    barcodes: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    # 未知旧字段收容（rows/parentCategoryId/collectedAt 等历史字段不丢）
    extra: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)
    # 清洗标记（旧 _cleaned）
    cleaned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class ProductFavorite(Base):
    __tablename__ = "product_favorites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(String(128), unique=True)
    title: Mapped[str] = mapped_column(Text, default="")
    cover_image: Mapped[str] = mapped_column(Text, default="")
    price_info: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)
    rule_ids: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    auto_favorite: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class SelectionRule(Base):
    __tablename__ = "selection_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    priority: Mapped[int] = mapped_column(Integer, default=0)
    card_color: Mapped[str] = mapped_column(String(16), default="")
    is_auto_favorite: Mapped[int] = mapped_column(Integer, default=0)
    is_open: Mapped[int] = mapped_column(Integer, default=0)
    conditions: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
