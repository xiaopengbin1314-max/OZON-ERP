"""catalog 模块表：products、product_favorites、selection_rules

Revision ID: 0006_catalog
Revises: 0005_online_products
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_catalog"
down_revision = "0005_online_products"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON()
    op.create_table(
        "products",
        sa.Column("id", sa.String(length=24), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False, server_default=""), sa.Column("platform", sa.String(length=32), nullable=False, server_default="ozon"), sa.Column("status", sa.String(length=16), nullable=False, server_default="unpublished"), sa.Column("price", sa.Float(), nullable=False, server_default="0"), sa.Column("old_price", sa.Float(), nullable=True), sa.Column("price_range", sa.String(length=64), nullable=False, server_default=""), sa.Column("currency", sa.String(length=8), nullable=False, server_default=""), sa.Column("currency_code", sa.String(length=8), nullable=False, server_default=""), sa.Column("original_url", sa.Text(), nullable=False, server_default=""), sa.Column("sku", sa.String(length=128), nullable=False, server_default=""), sa.Column("product_id", sa.String(length=64), nullable=False, server_default=""), sa.Column("description", sa.Text(), nullable=False, server_default=""), sa.Column("category", sa.Text(), nullable=False, server_default=""), sa.Column("category_id", sa.String(length=64), nullable=False, server_default=""), sa.Column("brand", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("publish_status", sa.String(length=32), nullable=True), sa.Column("publish_task_id", sa.String(length=64), nullable=True), sa.Column("ozon_product_id", sa.String(length=64), nullable=True), sa.Column("ai_description", sa.Text(), nullable=True),
        sa.Column("source_id", sa.String(length=64), nullable=False, server_default=""), sa.Column("source_name", sa.String(length=120), nullable=False, server_default=""), sa.Column("source_link", sa.Text(), nullable=False, server_default=""), sa.Column("source_price", sa.Float(), nullable=True), sa.Column("seller", json_type, nullable=True),
        sa.Column("description_category_id", sa.Integer(), nullable=True), sa.Column("type_id", sa.Integer(), nullable=True), sa.Column("category_match", json_type, nullable=True),
        sa.Column("grp", sa.String(length=64), nullable=False, server_default="未分组"), sa.Column("store", sa.String(length=120), nullable=False, server_default=""), sa.Column("store_id", sa.Integer(), nullable=True), sa.Column("assignee", sa.String(length=64), nullable=False, server_default=""), sa.Column("note", sa.Text(), nullable=False, server_default=""), sa.Column("claimed_at", sa.String(length=32), nullable=True),
        sa.Column("weight", sa.String(length=32), nullable=False, server_default=""), sa.Column("weight_value", sa.Float(), nullable=True), sa.Column("weight_unit", sa.String(length=8), nullable=False, server_default="g"), sa.Column("length", sa.Float(), nullable=True), sa.Column("width", sa.Float(), nullable=True), sa.Column("height", sa.Float(), nullable=True), sa.Column("dimensions", json_type, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("vat_rate", sa.String(length=16), nullable=False, server_default=""), sa.Column("merge_code", sa.String(length=64), nullable=False, server_default=""), sa.Column("offer_id", sa.String(length=128), nullable=False, server_default=""), sa.Column("package_mode", sa.String(length=16), nullable=True), sa.Column("points_for_reviews", sa.String(length=16), nullable=True),
        sa.Column("content_type", sa.String(length=32), nullable=False, server_default=""), sa.Column("rich_content", sa.Text(), nullable=False, server_default=""), sa.Column("content_evidence", json_type, nullable=True), sa.Column("scanner_version", sa.String(length=32), nullable=False, server_default=""), sa.Column("variant_detail_coverage", json_type, nullable=True), sa.Column("cover_video_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("images", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("detail_images", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("videos", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("video_list", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("sku_list", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("variants", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("skus", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("attributes", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("sku_attrs", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("source_links", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("barcodes", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("extra", json_type, nullable=False, server_default=sa.text("'{}'")), sa.Column("cleaned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_products_status", "products", ["status"]); op.create_index("ix_products_group", "products", ["grp"]); op.create_index("ix_products_original_url", "products", ["original_url"]); op.create_index("ix_products_sku", "products", ["sku"])
    op.create_table("product_favorites", sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True), sa.Column("sku", sa.String(length=128), nullable=False, unique=True), sa.Column("title", sa.Text(), nullable=False, server_default=""), sa.Column("cover_image", sa.Text(), nullable=False, server_default=""), sa.Column("price_info", json_type, nullable=False, server_default=sa.text("'{}'")), sa.Column("rule_ids", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("auto_favorite", sa.Integer(), nullable=False, server_default="0"), sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()))
    op.create_table("selection_rules", sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True), sa.Column("name", sa.String(length=64), nullable=False, unique=True), sa.Column("label", sa.String(length=120), nullable=False, server_default=""), sa.Column("priority", sa.Integer(), nullable=False, server_default="0"), sa.Column("card_color", sa.String(length=16), nullable=False, server_default=""), sa.Column("is_auto_favorite", sa.Integer(), nullable=False, server_default="0"), sa.Column("is_open", sa.Integer(), nullable=False, server_default="0"), sa.Column("conditions", json_type, nullable=False, server_default=sa.text("'[]'")), sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()))


def downgrade() -> None:
    op.drop_table("selection_rules"); op.drop_table("product_favorites")
    op.drop_index("ix_products_sku", table_name="products"); op.drop_index("ix_products_original_url", table_name="products"); op.drop_index("ix_products_group", table_name="products"); op.drop_index("ix_products_status", table_name="products"); op.drop_table("products")
