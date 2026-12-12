"""Add verification-workbench editable cost fields to selection assets."""
from alembic import op
import sqlalchemy as sa

revision = "0012_selection_verify_fields"
down_revision = "0011_selection_cny_rate"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("selection_assets", sa.Column("label_fee_cny", sa.Numeric(20, 6), nullable=True))
    op.add_column("selection_assets", sa.Column("ad_fee_rate", sa.Numeric(12, 8), nullable=True))
    op.add_column("selection_assets", sa.Column("other_fee_rate", sa.Numeric(12, 8), nullable=True))
    op.add_column("selection_assets", sa.Column("target_profit_rate", sa.Numeric(12, 8), nullable=True))
    op.add_column("selection_assets", sa.Column("target_profit_cny", sa.Numeric(20, 6), nullable=True))


def downgrade():
    for column in ("target_profit_cny", "target_profit_rate", "other_fee_rate",
                   "ad_fee_rate", "label_fee_cny"):
        op.drop_column("selection_assets", column)
