"""Add cny_to_rub rate to selection assets for CNY display conversion."""
from alembic import op
import sqlalchemy as sa

revision = "0011_selection_cny_rate"
down_revision = "0010_selection_assets"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("selection_assets", sa.Column("cny_to_rub", sa.Numeric(20, 6), nullable=True))


def downgrade():
    op.drop_column("selection_assets", "cny_to_rub")
