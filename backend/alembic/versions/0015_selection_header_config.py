"""Add task_name plus inquiry/safety config tables for the BCS-style header."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015_selection_header_config"
down_revision = "0014_selection_listing_status"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("selection_assets", sa.Column("task_name", sa.String(255), nullable=False, server_default=""))
    op.create_table(
        "selection_inquiry_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("weekdays", JSONB(), nullable=False, server_default=sa.text("'[1,2,3,4,5]'::jsonb")),
        sa.Column("start_time", sa.String(8), nullable=False, server_default="08:00"),
        sa.Column("end_time", sa.String(8), nullable=False, server_default="17:00"),
        sa.Column("question", sa.Text(), nullable=False, server_default=""),
        sa.Column("batch_size", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("daily_limit", sa.Integer(), nullable=False, server_default="200"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "selection_safety_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tiers", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("selection_safety_config")
    op.drop_table("selection_inquiry_config")
    op.drop_column("selection_assets", "task_name")
