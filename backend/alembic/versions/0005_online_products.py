"""online_products 模块表

Revision ID: 0005_online_products
Revises: 0004_store_tables
Create Date: 2026-09-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_online_products"
down_revision = "0004_store_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "online_products",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("sku", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("image", sa.Text(), nullable=False, server_default=""),
        sa.Column("grp", sa.String(length=64), nullable=False, server_default="未分组"),
        sa.Column("rating", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("content_score", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="reviewing"),
        sa.Column("price", sa.Float(), nullable=False, server_default="0"),
        sa.Column("original_price", sa.Float(), nullable=False, server_default="0"),
        sa.Column("sales", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("category", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("store", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("publisher", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("time", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("product_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("merge_no", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("sku_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("platform_sku", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("source_link", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("ozon_product_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("ozon_offer_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("store_id", sa.Integer(), nullable=True),
        sa.Column("ozon_status", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("last_synced_at", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_online_products_ozon_product_id", "online_products", ["ozon_product_id"])
    op.create_index("ix_online_products_store_id", "online_products", ["store_id"])
    op.create_index("ix_online_products_status", "online_products", ["status"])


def downgrade() -> None:
    op.drop_index("ix_online_products_status", table_name="online_products")
    op.drop_index("ix_online_products_store_id", table_name="online_products")
    op.drop_index("ix_online_products_ozon_product_id", table_name="online_products")
    op.drop_table("online_products")
