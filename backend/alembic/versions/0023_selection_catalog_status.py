"""Add catalog_status to selection_assets and backfill existing catalog items."""
from alembic import op
import sqlalchemy as sa

revision = "0023_selection_catalog_status"
down_revision = "0022_product_templates"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "selection_assets",
        sa.Column("catalog_status", sa.String(32), nullable=True, server_default="")
    )
    # Backfill: mark assets whose SKU already exists in products as 'ozon'
    op.execute("""
        UPDATE selection_assets
        SET catalog_status = 'ozon'
        WHERE competitor_sku IN (
            SELECT sku FROM products WHERE sku IS NOT NULL AND sku != ''
        )
    """)


def downgrade():
    op.drop_column("selection_assets", "catalog_status")
