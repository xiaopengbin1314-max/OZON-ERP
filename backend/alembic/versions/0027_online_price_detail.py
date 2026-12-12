"""Add content_groups / price_detail JSONB to online_products.

Revision ID: 0027_online_price_detail
Revises: 0026_ozon_orders
Create Date: 2026-11-26
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0027_online_price_detail"
down_revision = "0026_ozon_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "online_products",
        sa.Column("content_groups", JSONB(), nullable=True),
    )
    op.add_column(
        "online_products",
        sa.Column("price_detail", JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("online_products", "price_detail")
    op.drop_column("online_products", "content_groups")
