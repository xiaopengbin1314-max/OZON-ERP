"""Product templates table (reusable publish/asset configuration)."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_product_templates"
down_revision = "0021_publish_wh_bigint"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("product_templates",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False, unique=True),
        sa.Column("enabled", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("publish_method", sa.String(24), nullable=False, server_default="api"),
        sa.Column("listing_mode", sa.String(32), nullable=False, server_default="match_existing"),
        sa.Column("default_stock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ai_title_enabled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("title_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("ai_image_enabled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("image_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("image_input_source", sa.String(24), nullable=False, server_default="current"),
        sa.Column("watermark_enabled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("watermark_template_id", sa.String(32), nullable=True),
        sa.Column("settings", JSONB(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))


def downgrade():
    op.drop_table("product_templates")
