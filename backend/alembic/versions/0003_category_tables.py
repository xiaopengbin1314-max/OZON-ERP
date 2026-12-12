"""category 模块 Phase A 表：类目树/映射/同步日志/属性/字典值/属性进度

Revision ID: 0003_category_tables
Revises: 0002_pricing_tables
Create Date: 2026-09-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_category_tables"
down_revision = "0002_pricing_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ozon_categories",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("description_category_id", sa.Integer(), nullable=True),
        sa.Column("type_id", sa.Integer(), nullable=True),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("category_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("category_name_zh", sa.Text(), nullable=False, server_default=""),
        sa.Column("category_name_ru", sa.Text(), nullable=False, server_default=""),
        sa.Column("disabled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ozon_categories_type_id", "ozon_categories", ["type_id"])
    op.create_index("ix_ozon_categories_level", "ozon_categories", ["level"])

    op.create_table(
        "category_mappings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cache_key", sa.String(length=16), nullable=False, unique=True),
        sa.Column("source_category", sa.Text(), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("description_category_id", sa.Integer(), nullable=True),
        sa.Column("type_id", sa.Integer(), nullable=True),
        sa.Column("label", sa.Text(), nullable=False, server_default=""),
        sa.Column("confidence", sa.String(length=16), nullable=False, server_default="medium"),
        sa.Column("matched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("manual", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "ozon_category_sync_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("sync_type", sa.String(length=32), nullable=False, server_default="category_tree"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="running"),
        sa.Column("total_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "ozon_category_attributes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("description_category_id", sa.Integer(), nullable=False),
        sa.Column("type_id", sa.Integer(), nullable=False),
        sa.Column("attribute_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False, server_default=""),
        sa.Column("name_zh", sa.Text(), nullable=False, server_default=""),
        sa.Column("name_ru", sa.Text(), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("attr_type", sa.String(length=32), nullable=False, server_default="String"),
        sa.Column("is_required", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_collection", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_aspect", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("group_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("group_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dictionary_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_value_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "description_category_id", "type_id", "attribute_id", name="uq_category_attributes"
        ),
    )

    op.create_table(
        "ozon_attribute_dictionary_values",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("dictionary_id", sa.Integer(), nullable=False),
        sa.Column("attribute_id", sa.Integer(), nullable=False),
        sa.Column("description_category_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("type_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("value_id", sa.Integer(), nullable=True),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("value_zh", sa.Text(), nullable=False, server_default=""),
        sa.Column("value_ru", sa.Text(), nullable=False, server_default=""),
        sa.Column("info", sa.Text(), nullable=False, server_default=""),
        sa.Column("picture_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "dictionary_id",
            "description_category_id",
            "type_id",
            "value_id",
            name="uq_attr_dict_values",
        ),
    )

    op.create_table(
        "ozon_attr_sync_progress",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("total_type_ids", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("synced_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_type_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="idle"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("ozon_attr_sync_progress")
    op.drop_table("ozon_attribute_dictionary_values")
    op.drop_table("ozon_category_attributes")
    op.drop_table("ozon_category_sync_log")
    op.drop_table("category_mappings")
    op.drop_index("ix_ozon_categories_level", table_name="ozon_categories")
    op.drop_index("ix_ozon_categories_type_id", table_name="ozon_categories")
    op.drop_table("ozon_categories")
