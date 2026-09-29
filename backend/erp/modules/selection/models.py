from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base

JSON_TYPE = JSON().with_variant(JSONB(), "postgresql")


class SelectionAsset(Base):
    __tablename__ = "selection_assets"
    __table_args__ = (UniqueConstraint("platform", "competitor_sku", name="uq_selection_asset_sku"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    platform: Mapped[str] = mapped_column(String(16), default="ozon")
    competitor_sku: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text, default="")
    product_url: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    task_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    task_name: Mapped[str] = mapped_column(String(255), default="")
    current_price_rub: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    follow_min_price_rub: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    purchase_price_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    domestic_freight_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    suggested_price_rub: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    # 采集时刻的 CNY→RUB 汇率：市场参考价与建议价按它换算成人民币展示，
    # 原始 RUB 值仍单独保留（汇率缺失时无法换算，展示为未知）。
    cny_to_rub: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    # 核验工作台可内联修改的成本项（对应 BCS 核验页右栏）。
    label_fee_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    ad_fee_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 8), nullable=True)
    other_fee_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 8), nullable=True)
    target_profit_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 8), nullable=True)
    target_profit_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    # 核验页“成本明细/跟卖数据”展示项；各项均为人民币（采集器口径）。
    freight_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    last_mile_fee_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    commission_fee_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    ad_fee_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    other_fee_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    follow_seller_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 上架状态汇总（对应 BCS 智选列表“上架”列；当前 ERP 未回写时均为 0）。
    listing_success_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    listing_pending_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    listing_total_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    listing_fail_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    catalog_status: Mapped[str | None] = mapped_column(String(32), nullable=True, default="")
    is_favorite: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    profit_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    commission_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 8), nullable=True)
    profit_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 8), nullable=True)
    competitor_dimensions: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)
    supplier_package: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)
    selected_source_key: Mapped[str] = mapped_column(String(64), default="")
    inquiry_status: Mapped[str] = mapped_column(String(32), default="未询盘")
    reply_status: Mapped[str] = mapped_column(String(32), default="未回盘")
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class SelectionSource(Base):
    __tablename__ = "selection_sources"
    __table_args__ = (UniqueConstraint("asset_id", "source_key", name="uq_selection_source_key"),)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("selection_assets.id"), index=True)
    source_key: Mapped[str] = mapped_column(String(64))
    offer_id: Mapped[str] = mapped_column(String(128))
    spec_name: Mapped[str] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    price_cny: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    verify_status: Mapped[str] = mapped_column(String(24), default="unconfirmed")
    verification_origin: Mapped[str] = mapped_column(String(24), default="collector")
    data: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)


class SelectionObservation(Base):
    __tablename__ = "selection_observations"
    __table_args__ = (
        UniqueConstraint("connector_id", "event_id", name="uq_selection_event"),
        UniqueConstraint("connector_id", "adapter", "row_id", "revision", name="uq_selection_revision"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("selection_assets.id"), index=True)
    connector_id: Mapped[str] = mapped_column(String(36))
    event_id: Mapped[str] = mapped_column(String(36))
    adapter: Mapped[str] = mapped_column(String(64))
    row_id: Mapped[str] = mapped_column(String(128))
    task_id: Mapped[str] = mapped_column(String(128), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE)
    warnings: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    result_status: Mapped[str] = mapped_column(String(24))


class SelectionInquiryConfig(Base):
    """询盘配置（对应 BCS “询盘配置”弹窗）。"""

    __tablename__ = "selection_inquiry_config"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[int] = mapped_column(Integer, default=0)
    weekdays: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    start_time: Mapped[str] = mapped_column(String(8), default="08:00")
    end_time: Mapped[str] = mapped_column(String(8), default="17:00")
    question: Mapped[str] = mapped_column(Text, default="")
    batch_size: Mapped[int] = mapped_column(Integer, default=5)
    daily_limit: Mapped[int] = mapped_column(Integer, default=200)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SelectionSafetyConfig(Base):
    """安全度分级阈值（对应 BCS “安全度设置”）。仅存配置，不自动改动核验状态。"""

    __tablename__ = "selection_safety_config"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tiers: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SelectionConnector(Base):
    """采集器接入方（每台采集器一条：1号机/2号机…）。

    令牌只存 SHA-256 摘要；明文仅在生成时返回一次。`enabled=0` 立即拒绝该机请求。
    """

    __tablename__ = "selection_connectors"
    connector_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(String(255), default="")
    token_hash: Mapped[str] = mapped_column(String(64))
    token_cipher: Mapped[str] = mapped_column(String(512), default="", server_default="")
    enabled: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_batch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    event_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SelectionInquiryRecord(Base):
    """1688 询盘记录（对应 BCS “询盘记录”页，按货源 ID 落库，同货源只问一次）。"""

    __tablename__ = "selection_inquiry_records"
    offer_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    inquiry_status: Mapped[str] = mapped_column(String(32), default="未询盘")
    fail_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    length_mm: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    width_mm: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    height_mm: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    weight: Mapped[Decimal | None] = mapped_column(Numeric(20, 4), nullable=True)
    size_unit: Mapped[str] = mapped_column(String(8), default="mm")
    weight_unit: Mapped[str] = mapped_column(String(8), default="g")
    task_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    offer_title: Mapped[str] = mapped_column(Text, default="")
    offer_link: Mapped[str] = mapped_column(Text, default="")
    offer_image_url: Mapped[str] = mapped_column(Text, default="")
    offer_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    merchant_name: Mapped[str] = mapped_column(String(200), default="")
    member_id: Mapped[str] = mapped_column(String(64), default="")
    shop_link: Mapped[str] = mapped_column(Text, default="")
    inquiry_round: Mapped[int] = mapped_column(Integer, default=0)
    messages: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    summaries: Mapped[list[Any]] = mapped_column(JSON_TYPE, default=list)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
