"""store 模块表：stores、accounts

Revision ID: 0004_store_tables
Revises: 0003_category_tables
Create Date: 2026-09-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_store_tables"
down_revision = "0003_category_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(length=64), nullable=False, unique=True),
        sa.Column("nickname", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="operator"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "stores",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("store_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("alias", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="RUB"),
        sa.Column("store_group", sa.String(length=64), nullable=False, server_default="默认"),
        sa.Column("notify_on", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("auth_type", sa.String(length=16), nullable=False, server_default="api"),
        sa.Column("client_id", sa.String(length=64), nullable=True),
        sa.Column("api_key", sa.Text(), nullable=True),
        sa.Column("auth_status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("auth_time", sa.String(length=32), nullable=True),
        sa.Column("today_limit", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("seller_cookies", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("stores")
    op.drop_table("accounts")
