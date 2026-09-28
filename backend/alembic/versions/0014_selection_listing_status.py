"""Add listing-status and favorite fields to selection assets (BCS list parity)."""
from alembic import op
import sqlalchemy as sa

revision = "0014_selection_listing_status"
down_revision = "0013_selection_verify_detail"
branch_labels = None
depends_on = None

COLUMNS = (
    ("listing_success_count", sa.Integer(), "0"),
    ("listing_pending_count", sa.Integer(), "0"),
    ("listing_total_count", sa.Integer(), "0"),
    ("is_favorite", sa.Integer(), "0"),
)


def upgrade():
    for name, kind, default in COLUMNS:
        op.add_column("selection_assets", sa.Column(name, kind, nullable=False, server_default=default))
    op.add_column("selection_assets", sa.Column("listing_fail_reason", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("selection_assets", "listing_fail_reason")
    for name, _, _ in reversed(COLUMNS):
        op.drop_column("selection_assets", name)
