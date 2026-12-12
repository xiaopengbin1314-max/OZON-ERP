"""Persist content optimization records and batch progress.

Revision ID: 0028_content_optimizer
Revises: 0027_online_price_detail
"""
from alembic import op
import sqlalchemy as sa

revision = "0028_content_optimizer"
down_revision = "0027_online_price_detail"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_optimize_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("store_id", sa.Integer(), nullable=True),
        sa.Column("sku", sa.String(128), nullable=False, server_default=""),
        sa.Column("offer_id", sa.String(128), nullable=False, server_default=""),
        sa.Column("ozon_product_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("flags", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("report_before", sa.Text(), nullable=False, server_default=""),
        sa.Column("report_after", sa.Text(), nullable=False, server_default=""),
        sa.Column("rating_before", sa.Float(), nullable=True),
        sa.Column("rating_after", sa.Float(), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("result_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("session_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("points_cost", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_content_optimize_records_sku", "content_optimize_records", ["sku"])
    op.create_index("ix_content_optimize_records_store_sku", "content_optimize_records", ["store_id", "sku"])
    op.create_table(
        "content_optimize_groups",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("running", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("partial", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancelled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pending_submission", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("flags", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "content_optimize_items",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.String(32), sa.ForeignKey("content_optimize_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(128), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("image", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("warning", sa.Text(), nullable=False, server_default=""),
        sa.Column("task_id", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index("ix_content_optimize_items_group_id", "content_optimize_items", ["group_id"])
    op.create_index("ix_content_optimize_items_product_id", "content_optimize_items", ["product_id"])


def downgrade() -> None:
    op.drop_index("ix_content_optimize_items_product_id", table_name="content_optimize_items")
    op.drop_index("ix_content_optimize_items_group_id", table_name="content_optimize_items")
    op.drop_table("content_optimize_items")
    op.drop_table("content_optimize_groups")
    op.drop_index("ix_content_optimize_records_store_sku", table_name="content_optimize_records")
    op.drop_index("ix_content_optimize_records_sku", table_name="content_optimize_records")
    op.drop_table("content_optimize_records")
