"""publish_tasks.warehouse_id must be BigInteger (Ozon warehouse ids exceed int32)."""
from alembic import op
import sqlalchemy as sa

revision = "0021_publish_wh_bigint"
down_revision = "0020_publish_stock"
branch_labels = None
depends_on = None

SCHEMA = "geekozon"


def upgrade():
    op.alter_column("publish_tasks", "warehouse_id",
                    existing_type=sa.Integer(), type_=sa.BigInteger(), existing_nullable=True, schema=SCHEMA)


def downgrade():
    op.alter_column("publish_tasks", "warehouse_id",
                    existing_type=sa.BigInteger(), type_=sa.Integer(), existing_nullable=True, schema=SCHEMA)
