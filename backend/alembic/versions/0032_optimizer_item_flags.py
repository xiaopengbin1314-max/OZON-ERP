"""Persist per-item optimize flags for multi-select batches."""
from alembic import op
import sqlalchemy as sa

revision = "0032_optimizer_item_flags"
down_revision = "0031_optimizer_batch_record"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("content_optimize_items") as table:
        table.add_column(sa.Column("flags", sa.Text(), nullable=False, server_default="{}"))


def downgrade() -> None:
    with op.batch_alter_table("content_optimize_items") as table:
        table.drop_column("flags")
