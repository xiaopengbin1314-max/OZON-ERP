from __future__ import annotations
from datetime import datetime
from typing import Any
from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON
from ...core.database import Base

class Notice(Base):
    __tablename__='notices'
    id: Mapped[str]=mapped_column(String(32),primary_key=True)
    title: Mapped[str]=mapped_column(String(255),default='')
    content: Mapped[str]=mapped_column(Text,default='')
    level: Mapped[str]=mapped_column(String(16),default='info')
    published_at: Mapped[datetime]=mapped_column(DateTime,server_default=func.now())
    created_at: Mapped[datetime]=mapped_column(DateTime,server_default=func.now())
    updated_at: Mapped[datetime]=mapped_column(DateTime,server_default=func.now(),onupdate=func.now())

class OzonSkuData(Base):
    __tablename__='ozon_sku_data'
    sku: Mapped[str]=mapped_column(String(128),primary_key=True)
    title: Mapped[str]=mapped_column(String(255),default='')
    data: Mapped[dict[str,Any]]=mapped_column(JSON,default=dict)
    source: Mapped[str]=mapped_column(String(64),default='seller_bridge')
    created_at: Mapped[datetime]=mapped_column(DateTime,server_default=func.now())
    updated_at: Mapped[datetime]=mapped_column(DateTime,server_default=func.now(),onupdate=func.now())
