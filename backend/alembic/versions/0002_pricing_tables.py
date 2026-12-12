"""pricing 模块首批表：pricing_config、category_commissions、shipping_templates、pricing_history

并播种 pricing_config 单行默认配置（id=1）。

Revision ID: 0002_pricing_tables
Revises: 0001_media_tables
Create Date: 2026-09-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_pricing_tables"
down_revision = "0001_media_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pricing_config",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("exchange_rate_cny_to_rub", sa.Float(), nullable=False, server_default="12.5"),
        sa.Column("profit_margin", sa.Float(), nullable=False, server_default="1.3"),
        sa.Column("old_price_ratio", sa.Float(), nullable=False, server_default="1.2"),
        sa.Column("commission_rate_1", sa.Float(), nullable=False, server_default="0.15"),
        sa.Column("commission_rate_2", sa.Float(), nullable=False, server_default="0.12"),
        sa.Column("commission_rate_3", sa.Float(), nullable=False, server_default="0.1"),
        sa.Column("commission_threshold_1", sa.Float(), nullable=False, server_default="1500"),
        sa.Column("commission_threshold_2", sa.Float(), nullable=False, server_default="5000"),
        sa.Column("shipping_rate_per_kg", sa.Float(), nullable=False, server_default="80"),
        sa.Column("shipping_first_weight_kg", sa.Float(), nullable=False, server_default="0"),
        sa.Column("shipping_first_weight_fee", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fbs_shipping_rate_per_kg", sa.Float(), nullable=False, server_default="60"),
        sa.Column("realfbs_shipping_rate_per_kg", sa.Float(), nullable=False, server_default="50"),
        sa.Column("volumetric_divisor", sa.Float(), nullable=False, server_default="5000"),
        sa.Column("vat_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("individual_tax_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("return_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("loss_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("packaging_fee", sa.Float(), nullable=False, server_default="0"),
        sa.Column("other_cost", sa.Float(), nullable=False, server_default="0"),
        sa.Column("default_currency", sa.String(length=8), nullable=False, server_default="CNY"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.execute(
        "INSERT INTO pricing_config (id) VALUES (1)"
    )

    op.create_table(
        "category_commissions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("description_category_id", sa.Integer(), nullable=False),
        sa.Column("type_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sale_commission_rate", sa.Float(), nullable=False, server_default="0.15"),
        sa.Column("logistics_commission_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("acquisition_commission_rate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fbo_handling_fee", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fbs_handling_fee", sa.Float(), nullable=False, server_default="0"),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="manual"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("description_category_id", "type_id", name="uq_category_commissions_cat_type"),
    )

    op.create_table(
        "shipping_templates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=120), nullable=False, unique=True),
        sa.Column("logistics_mode", sa.String(length=16), nullable=False, server_default="fbo"),
        sa.Column("weight_kg_from", sa.Float(), nullable=False, server_default="0"),
        sa.Column("weight_kg_to", sa.Float(), nullable=False, server_default="999"),
        sa.Column("fee", sa.Float(), nullable=False, server_default="0"),
        sa.Column("fee_per_kg_over", sa.Float(), nullable=False, server_default="0"),
        sa.Column("is_default", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "pricing_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("product_id", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="manual"),
        sa.Column("cost_cny", sa.Float(), nullable=False, server_default="0"),
        sa.Column("weight_g", sa.Float(), nullable=False, server_default="0"),
        sa.Column("length_mm", sa.Float(), nullable=False, server_default="0"),
        sa.Column("width_mm", sa.Float(), nullable=False, server_default="0"),
        sa.Column("height_mm", sa.Float(), nullable=False, server_default="0"),
        sa.Column("description_category_id", sa.Integer(), nullable=True),
        sa.Column("type_id", sa.Integer(), nullable=True),
        sa.Column("logistics_mode", sa.String(length=16), nullable=False, server_default="fbo"),
        sa.Column("target_margin", sa.Float(), nullable=True),
        sa.Column("suggested_price", sa.Float(), nullable=True),
        sa.Column("old_price", sa.Float(), nullable=True),
        sa.Column("profit", sa.Float(), nullable=True),
        sa.Column("profit_rate", sa.Float(), nullable=True),
        sa.Column("cost_breakdown", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_pricing_history_created_at", "pricing_history", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_pricing_history_created_at", table_name="pricing_history")
    op.drop_table("pricing_history")
    op.drop_table("shipping_templates")
    op.drop_table("category_commissions")
    op.drop_table("pricing_config")
