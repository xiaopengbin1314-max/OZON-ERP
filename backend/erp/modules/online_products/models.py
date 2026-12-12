"""在线商品 ORM 实体（自旧 SQLite 表迁入 PG geekozon schema）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, JSON, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base

# PG 用 JSONB，其它方言（测试用 SQLite）退回通用 JSON，保证 create_all 可建表。
JSONField = JSON().with_variant(JSONB, "postgresql")


class OnlineProduct(Base):
    """从 Ozon 店铺同步的在售商品（本地镜像 + 展示字段）。"""

    __tablename__ = "online_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(String(128), default="")
    title: Mapped[str] = mapped_column(Text, default="")
    image: Mapped[str] = mapped_column(Text, default="")
    grp: Mapped[str] = mapped_column(String(64), default="未分组")
    rating: Mapped[str] = mapped_column(String(32), default="")
    content_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    content_groups: Mapped[dict | None] = mapped_column(JSONField, nullable=True)
    price_detail: Mapped[dict | None] = mapped_column(JSONField, nullable=True)
    stocks_json: Mapped[list | None] = mapped_column(JSONField, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="reviewing")
    price: Mapped[float] = mapped_column(Float, default=0)
    original_price: Mapped[float] = mapped_column(Float, default=0)
    sales: Mapped[int] = mapped_column(Integer, default=0)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    category: Mapped[str] = mapped_column(String(255), default="")
    store: Mapped[str] = mapped_column(String(120), default="")
    publisher: Mapped[str] = mapped_column(String(64), default="")
    time: Mapped[str] = mapped_column(String(32), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    source_id: Mapped[str] = mapped_column(String(64), default="")
    product_id: Mapped[str] = mapped_column(String(64), default="")
    merge_no: Mapped[str] = mapped_column(String(64), default="")
    sku_id: Mapped[str] = mapped_column(String(64), default="")
    platform_sku: Mapped[str] = mapped_column(String(128), default="")
    source_link: Mapped[str] = mapped_column(Text, default="")
    source_name: Mapped[str] = mapped_column(String(255), default="")
    ozon_product_id: Mapped[str] = mapped_column(String(64), default="")
    ozon_offer_id: Mapped[str] = mapped_column(String(128), default="")
    store_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ozon_status: Mapped[str] = mapped_column(String(32), default="")
    last_synced_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class OnlineAttributeEdit(Base):
    """Durable request and platform/readback results for a scoped attribute update."""

    __tablename__ = "online_attribute_edits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    request_hash: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24))
    message: Mapped[str] = mapped_column(Text, default="")
    items: Mapped[list] = mapped_column(JSONField)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
