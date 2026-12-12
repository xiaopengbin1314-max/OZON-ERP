"""Publish task: add warehouse_id/stock/stock_status for auto stock setting.

Revision id kept <= 32 chars (alembic_version_geekozon.version_num is varchar(32)).
"""
from alembic import op
import sqlalchemy as sa

revision = "0020_publish_stock"
down_revision = "0019_conn_token_cipher"
branch_labels = None
depends_on = None

SCHEMA = "geekozon"


def upgrade():
    op.add_column("publish_tasks", sa.Column("warehouse_id", sa.Integer(), nullable=True), schema=SCHEMA)
    op.add_column("publish_tasks", sa.Column("stock", sa.Integer(), nullable=True), schema=SCHEMA)
    op.add_column("publish_tasks", sa.Column("stock_status", sa.String(24), nullable=False, server_default=""),
                  schema=SCHEMA)


def downgrade():
    op.drop_column("publish_tasks", "stock_status", schema=SCHEMA)
    op.drop_column("publish_tasks", "stock", schema=SCHEMA)
    op.drop_column("publish_tasks", "warehouse_id", schema=SCHEMA)
