"""Ozon 类目域 ORM 实体（自旧 SQLite 表迁入 PG geekozon schema）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base


class OzonCategory(Base):
    """Ozon 完整类目树（L1/L2/L3）。L3 叶子节点只存 type_id。"""

    __tablename__ = "ozon_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    description_category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    type_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    level: Mapped[int] = mapped_column(Integer)
    category_name: Mapped[str] = mapped_column(Text, default="")
    category_name_zh: Mapped[str] = mapped_column(Text, default="")
    category_name_ru: Mapped[str] = mapped_column(Text, default="")
    disabled: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CategoryMapping(Base):
    """动态类目映射缓存（替代旧 JSON 文件）。"""

    __tablename__ = "category_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cache_key: Mapped[str] = mapped_column(String(16), unique=True)
    source_category: Mapped[str] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(Text, default="")
    description_category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    type_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[str] = mapped_column(String(16), default="medium")
    matched: Mapped[int] = mapped_column(Integer, default=0)
    manual: Mapped[int] = mapped_column(Integer, default=0)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CategorySyncLog(Base):
    __tablename__ = "ozon_category_sync_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_type: Mapped[str] = mapped_column(String(32), default="category_tree")
    status: Mapped[str] = mapped_column(String(16), default="running")
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CategoryAttribute(Base):
    """类目属性（每个 L2 类目 + L3 类型的特征）。"""

    __tablename__ = "ozon_category_attributes"
    __table_args__ = (
        UniqueConstraint("description_category_id", "type_id", "attribute_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    description_category_id: Mapped[int] = mapped_column(Integer)
    type_id: Mapped[int] = mapped_column(Integer)
    attribute_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, default="")
    name_zh: Mapped[str] = mapped_column(Text, default="")
    name_ru: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    attr_type: Mapped[str] = mapped_column(String(32), default="String")
    is_required: Mapped[int] = mapped_column(Integer, default=0)
    is_collection: Mapped[int] = mapped_column(Integer, default=0)
    is_aspect: Mapped[int] = mapped_column(Integer, default=0)
    group_name: Mapped[str] = mapped_column(Text, default="")
    group_id: Mapped[int] = mapped_column(Integer, default=0)
    dictionary_id: Mapped[int] = mapped_column(Integer, default=0)
    max_value_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AttributeDictionaryValue(Base):
    """属性字典值。同一 dictionary_id 会被多个类目共享，
    因此查询/写入都必须带 description_category_id + type_id 区分上下文。"""

    __tablename__ = "ozon_attribute_dictionary_values"
    __table_args__ = (
        UniqueConstraint("dictionary_id", "description_category_id", "type_id", "value_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dictionary_id: Mapped[int] = mapped_column(Integer)
    attribute_id: Mapped[int] = mapped_column(Integer)
    description_category_id: Mapped[int] = mapped_column(Integer, default=0)
    type_id: Mapped[int] = mapped_column(Integer, default=0)
    value_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    value: Mapped[str] = mapped_column(Text, default="")
    value_zh: Mapped[str] = mapped_column(Text, default="")
    value_ru: Mapped[str] = mapped_column(Text, default="")
    info: Mapped[str] = mapped_column(Text, default="")
    picture_url: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AttrSyncProgress(Base):
    """属性同步进度（单行表）。"""

    __tablename__ = "ozon_attr_sync_progress"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    total_type_ids: Mapped[int] = mapped_column(Integer, default=0)
    synced_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    current_type_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="idle")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
