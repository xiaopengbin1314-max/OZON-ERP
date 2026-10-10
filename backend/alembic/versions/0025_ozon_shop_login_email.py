"""Add login_email to ozon_seller_shops for Ozon email/code login.

Revision ID: 0025_ozon_shop_login_email
Revises: 0024_ozon_seller_shops
Create Date: 2026-10-09
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0025_ozon_shop_login_email"
down_revision = "0024_ozon_seller_shops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ozon_seller_shops",
        sa.Column("login_email", sa.String(length=160), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ozon_seller_shops", "login_email")
