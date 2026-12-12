"""订单模块 ORM 实体（Ozon 卖家 FBS 订单本地镜像）。

设计要点：
  * 一条 Ozon 订单（posting）对应一行，按 (store_id, posting_number) 唯一；
  * 商品明细、金额、买家信息等以 JSON 存原始结构，另抽出常用字段做列，
    便于列表筛选与统计；
  * 金额/币种、状态同时保留 Ozon 原始值与展示标签。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base


class OzonOrder(Base):
    """Ozon 卖家订单（FBS posting）本地镜像。"""

    __tablename__ = "ozon_orders"
    __table_args__ = (
        UniqueConstraint("store_id", "posting_number", name="uq_order_store_posting"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    store_name: Mapped[str] = mapped_column(String(120), default="")
    client_id: Mapped[str] = mapped_column(String(64), default="")

    posting_number: Mapped[str] = mapped_column(String(64), index=True)
    order_id: Mapped[str] = mapped_column(String(64), default="")
    order_number: Mapped[str] = mapped_column(String(64), default="")

    # 订单状态（Ozon 原始值）与中文标签
    status: Mapped[str] = mapped_column(String(32), default="", index=True)
    status_label: Mapped[str] = mapped_column(String(32), default="")
    substatus: Mapped[str] = mapped_column(String(64), default="")

    # 商品信息（数量、名称摘要；完整明细在 items_json）
    products_count: Mapped[int] = mapped_column(Integer, default=0)
    items_summary: Mapped[str] = mapped_column(Text, default="")
    items_json: Mapped[list] = mapped_column(JSON, default=list)

    # 金额/费用
    total_price: Mapped[float] = mapped_column(Float, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="RUB")

    # 买家/物流
    customer_name: Mapped[str] = mapped_column(String(160), default="")
    tracking_number: Mapped[str] = mapped_column(String(64), default="")
    delivery_method: Mapped[str] = mapped_column(String(160), default="")
    is_express: Mapped[int] = mapped_column(Integer, default=0)

    # 时间（Ozon 侧）
    created_at_ozon: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    in_process_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    shipment_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivering_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    raw_json: Mapped[dict] = mapped_column(JSON, default=dict)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
