"""定价模块 ORM 实体（自旧 SQLite 表迁入 PG geekozon schema）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base


class PricingConfig(Base):
    """单行配置表（id 固定为 1）。"""

    __tablename__ = "pricing_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    exchange_rate_cny_to_rub: Mapped[float] = mapped_column(Float, default=12.5)
    profit_margin: Mapped[float] = mapped_column(Float, default=1.3)
    old_price_ratio: Mapped[float] = mapped_column(Float, default=1.2)
    commission_rate_1: Mapped[float] = mapped_column(Float, default=0.15)
    commission_rate_2: Mapped[float] = mapped_column(Float, default=0.12)
    commission_rate_3: Mapped[float] = mapped_column(Float, default=0.10)
    commission_threshold_1: Mapped[float] = mapped_column(Float, default=1500)
    commission_threshold_2: Mapped[float] = mapped_column(Float, default=5000)
    shipping_rate_per_kg: Mapped[float] = mapped_column(Float, default=80)
    shipping_first_weight_kg: Mapped[float] = mapped_column(Float, default=0)
    shipping_first_weight_fee: Mapped[float] = mapped_column(Float, default=0)
    fbs_shipping_rate_per_kg: Mapped[float] = mapped_column(Float, default=60)
    realfbs_shipping_rate_per_kg: Mapped[float] = mapped_column(Float, default=50)
    volumetric_divisor: Mapped[float] = mapped_column(Float, default=5000)
    vat_rate: Mapped[float] = mapped_column(Float, default=0)
    individual_tax_rate: Mapped[float] = mapped_column(Float, default=0)
    return_rate: Mapped[float] = mapped_column(Float, default=0)
    loss_rate: Mapped[float] = mapped_column(Float, default=0)
    packaging_fee: Mapped[float] = mapped_column(Float, default=0)
    other_cost: Mapped[float] = mapped_column(Float, default=0)
    default_currency: Mapped[str] = mapped_column(String(8), default="CNY")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CategoryCommission(Base):
    __tablename__ = "category_commissions"
    __table_args__ = (UniqueConstraint("description_category_id", "type_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    description_category_id: Mapped[int] = mapped_column(Integer)
    type_id: Mapped[int] = mapped_column(Integer, default=0)
    sale_commission_rate: Mapped[float] = mapped_column(Float, default=0.15)
    logistics_commission_rate: Mapped[float] = mapped_column(Float, default=0)
    acquisition_commission_rate: Mapped[float] = mapped_column(Float, default=0)
    fbo_handling_fee: Mapped[float] = mapped_column(Float, default=0)
    fbs_handling_fee: Mapped[float] = mapped_column(Float, default=0)
    source: Mapped[str] = mapped_column(String(16), default="manual")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ShippingTemplate(Base):
    __tablename__ = "shipping_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    logistics_mode: Mapped[str] = mapped_column(String(16), default="fbo")
    weight_kg_from: Mapped[float] = mapped_column(Float, default=0)
    weight_kg_to: Mapped[float] = mapped_column(Float, default=999)
    fee: Mapped[float] = mapped_column(Float, default=0)
    fee_per_kg_over: Mapped[float] = mapped_column(Float, default=0)
    is_default: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class PricingHistory(Base):
    __tablename__ = "pricing_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="manual")
    cost_cny: Mapped[float] = mapped_column(Float, default=0)
    weight_g: Mapped[float] = mapped_column(Float, default=0)
    length_mm: Mapped[float] = mapped_column(Float, default=0)
    width_mm: Mapped[float] = mapped_column(Float, default=0)
    height_mm: Mapped[float] = mapped_column(Float, default=0)
    description_category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    type_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    logistics_mode: Mapped[str] = mapped_column(String(16), default="fbo")
    target_margin: Mapped[float | None] = mapped_column(Float, nullable=True)
    suggested_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    old_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    profit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_breakdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
