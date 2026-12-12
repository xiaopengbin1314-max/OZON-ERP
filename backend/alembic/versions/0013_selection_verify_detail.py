"""Add verification cost-detail and follow-seller fields to selection assets."""
from alembic import op
import sqlalchemy as sa

revision = "0013_selection_verify_detail"
down_revision = "0012_selection_verify_fields"
branch_labels = None
depends_on = None

COLUMNS = (
    ("freight_cny", sa.Numeric(20, 6)),
    ("last_mile_fee_cny", sa.Numeric(20, 6)),
    ("commission_fee_cny", sa.Numeric(20, 6)),
    ("ad_fee_cny", sa.Numeric(20, 6)),
    ("other_fee_cny", sa.Numeric(20, 6)),
    ("follow_seller_count", sa.Integer()),
)


def upgrade():
    for name, kind in COLUMNS:
        op.add_column("selection_assets", sa.Column(name, kind, nullable=True))


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column("selection_assets", name)
