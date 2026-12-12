from __future__ import annotations
from datetime import datetime
from typing import Any
from sqlalchemy import DateTime, Float, Integer, String, Text, func
from sqlalchemy import BigInteger
from sqlalchemy.orm import Mapped, mapped_column
from ...core.database import Base
from sqlalchemy import JSON

class PublishTask(Base):
    __tablename__ = 'publish_tasks'
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(32))
    platform: Mapped[str] = mapped_column(String(32), default='ozon')
    store_id: Mapped[int|None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default='pending')
    publish_mode: Mapped[str] = mapped_column(String(16), default='split')
    price_offset: Mapped[float] = mapped_column(Float, default=0)
    warehouse_id: Mapped[int|None] = mapped_column(BigInteger, nullable=True)
    stock: Mapped[int|None] = mapped_column(Integer, nullable=True)
    stock_status: Mapped[str] = mapped_column(String(24), default='')
    ozon_task_id: Mapped[str|None] = mapped_column(String(64), nullable=True)
    ozon_product_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    progress: Mapped[dict[str,Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str|None] = mapped_column(Text, nullable=True)
    errors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

class PublishRecord(Base):
    __tablename__ = 'publish_records'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str|None] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(Text, default='')
    price: Mapped[float] = mapped_column(Float, default=0)
    images: Mapped[list[Any]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default='pending')
    platform: Mapped[str] = mapped_column(String(32), default='ozon')
    store_id: Mapped[int|None] = mapped_column(Integer, nullable=True)
    store_name: Mapped[str] = mapped_column(String(120), default='')
    source_url: Mapped[str] = mapped_column(Text, default='')
    source_name: Mapped[str] = mapped_column(String(120), default='')
    source_id: Mapped[str] = mapped_column(String(64), default='')
    publisher: Mapped[str] = mapped_column(String(64), default='')
    ozon_product_id: Mapped[str|None] = mapped_column(String(64), nullable=True)
    # 内部发布任务 ID 与 Ozon 远端 task ID 分开保存，刷新/重试不会混淆。
    publish_task_id: Mapped[str|None] = mapped_column(String(32), nullable=True)
    ozon_task_id: Mapped[str|None] = mapped_column(String(64), nullable=True)
    error: Mapped[str|None] = mapped_column(Text, nullable=True)
    errors: Mapped[list[Any]] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
