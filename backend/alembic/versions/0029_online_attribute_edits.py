"""Persist scoped online attribute edits and readback results."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029_online_attribute_edits"
down_revision = "0028_content_optimizer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "online_attribute_edits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("task_id", sa.String(32), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("items", sa.JSON().with_variant(JSONB, "postgresql"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_online_attribute_edits_created_at", "online_attribute_edits", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_online_attribute_edits_created_at", table_name="online_attribute_edits")
    op.drop_table("online_attribute_edits")
