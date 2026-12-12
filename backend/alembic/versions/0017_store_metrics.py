"""Store runtime metrics columns (key expiry, listing quota, warehouse count, balance)."""
from alembic import op
import sqlalchemy as sa

revision = "0017_store_metrics"
down_revision = "0016_selection_inquiry_records"
branch_labels = None
depends_on = None

COLUMNS = (
    ("key_expires_at", sa.String(16)),
    ("daily_listing_remain", sa.Integer()),
    ("total_listing_remain", sa.Integer()),
    ("warehouse_count", sa.Integer()),
    ("balance_amount", sa.Float()),
    ("balance_period", sa.String(64)),
    ("metrics_fetched_at", sa.String(32)),
    ("metrics_error", sa.Text()),
)


def upgrade():
    for name, kind in COLUMNS:
        op.add_column("stores", sa.Column(name, kind, nullable=True))


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column("stores", name)
