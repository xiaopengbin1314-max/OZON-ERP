"""Selection inquiry records table (1688 inquiry per offer)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016_selection_inquiry_records"
down_revision = "0015_selection_header_config"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("selection_inquiry_records",
        sa.Column("offer_id", sa.String(128), primary_key=True),
        sa.Column("inquiry_status", sa.String(32), nullable=False, server_default="未询盘"),
        sa.Column("fail_reason", sa.Text()),
        sa.Column("length_mm", sa.Numeric(20, 4)), sa.Column("width_mm", sa.Numeric(20, 4)),
        sa.Column("height_mm", sa.Numeric(20, 4)), sa.Column("weight", sa.Numeric(20, 4)),
        sa.Column("size_unit", sa.String(8), nullable=False, server_default="mm"),
        sa.Column("weight_unit", sa.String(8), nullable=False, server_default="g"),
        sa.Column("task_id", sa.String(128)),
        sa.Column("offer_title", sa.Text(), nullable=False, server_default=""),
        sa.Column("offer_link", sa.Text(), nullable=False, server_default=""),
        sa.Column("offer_image_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("offer_price", sa.Numeric(20, 6)),
        sa.Column("merchant_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("member_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("shop_link", sa.Text(), nullable=False, server_default=""),
        sa.Column("inquiry_round", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("messages", JSONB(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("summaries", JSONB(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("raw", JSONB(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_selection_inquiry_status", "selection_inquiry_records", ["inquiry_status"])


def downgrade():
    op.drop_table("selection_inquiry_records")
