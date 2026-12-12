"""Persist batch row identity, rating baseline, stage and selection snapshot."""
from alembic import op
import sqlalchemy as sa

revision = "0030_optimizer_progress"
down_revision = "0029_online_attribute_edits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("content_optimize_items", sa.Column("offer_id", sa.String(128), server_default="", nullable=False))
    op.add_column("content_optimize_items", sa.Column("rating_before", sa.Float(), nullable=True))
    op.add_column("content_optimize_items", sa.Column("stage", sa.String(24), server_default="queued", nullable=False))
    op.add_column("content_optimize_items", sa.Column("previously_optimized", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    for name in ("previously_optimized", "stage", "rating_before", "offer_id"):
        op.drop_column("content_optimize_items", name)
