"""Create ozon_orders table for Ozon FBS order mirror.

Revision ID: 0026_ozon_orders
Revises: 0025_ozon_shop_login_email
Create Date: 2026-10-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0026_ozon_orders"
down_revision = "0025_ozon_shop_login_email"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ozon_orders",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("store_id", sa.Integer(), nullable=True),
        sa.Column("store_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("client_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("posting_number", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("order_number", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("status_label", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("substatus", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("products_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("items_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("items_json", sa.JSON(), nullable=False),
        sa.Column("total_price", sa.Float(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="RUB"),
        sa.Column("customer_name", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("tracking_number", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_method", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("is_express", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at_ozon", sa.DateTime(), nullable=True),
        sa.Column("in_process_at", sa.DateTime(), nullable=True),
        sa.Column("shipment_date", sa.DateTime(), nullable=True),
        sa.Column("delivering_date", sa.DateTime(), nullable=True),
        sa.Column("raw_json", sa.JSON(), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("store_id", "posting_number", name="uq_order_store_posting"),
    )
    op.create_index("ix_ozon_orders_store_id", "ozon_orders", ["store_id"])
    op.create_index("ix_ozon_orders_posting_number", "ozon_orders", ["posting_number"])
    op.create_index("ix_ozon_orders_status", "ozon_orders", ["status"])


def downgrade() -> None:
    op.drop_index("ix_ozon_orders_status", table_name="ozon_orders")
    op.drop_index("ix_ozon_orders_posting_number", table_name="ozon_orders")
    op.drop_index("ix_ozon_orders_store_id", table_name="ozon_orders")
    op.drop_table("ozon_orders")
