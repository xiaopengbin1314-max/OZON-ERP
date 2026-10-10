"""Create ozon_seller_shops table for Ozon seller CK keepalive and shop pool.

Revision ID: 0024_ozon_seller_shops
Revises: 0023_selection_catalog_status
Create Date: 2026-10-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024_ozon_seller_shops"
down_revision = "0023_selection_catalog_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ozon_seller_shops",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("shop_name", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=32), nullable=False, unique=True),
        sa.Column("api_key", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("warehouse_id", sa.String(length=64), nullable=True),
        sa.Column("cookie_header", sa.Text(), nullable=True),
        sa.Column("storage_state_json", sa.Text(), nullable=True),
        sa.Column("profile_dir", sa.String(length=255), nullable=False),
        sa.Column("proxy_url", sa.String(length=128), nullable=True),
        sa.Column("ck_status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("consecutive_fails", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_keepalive_at", sa.DateTime(), nullable=True),
        sa.Column("next_renew_at", sa.DateTime(), nullable=True),
        sa.Column("last_error_msg", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_renew", "ozon_seller_shops", ["ck_status", "next_renew_at"])


def downgrade() -> None:
    op.drop_index("idx_renew", table_name="ozon_seller_shops")
    op.drop_table("ozon_seller_shops")
