"""Selection assets, supplier candidates and immutable intake observations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010_selection_assets"
down_revision = "0009_system_data"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("selection_assets",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("competitor_sku", sa.String(128), nullable=False),
        *[sa.Column(name, sa.Text(), nullable=False) for name in ("title", "category", "product_url", "image_url")],
        sa.Column("task_id", sa.String(128), nullable=False),
        *[sa.Column(name, sa.Numeric(20, 6)) for name in ("current_price_rub", "follow_min_price_rub",
            "purchase_price_cny", "domestic_freight_cny", "suggested_price_rub", "profit_cny")],
        sa.Column("commission_rate", sa.Numeric(12, 8)), sa.Column("profit_rate", sa.Numeric(12, 8)),
        sa.Column("competitor_dimensions", JSONB(), nullable=False),
        sa.Column("supplier_package", JSONB(), nullable=False),
        sa.Column("selected_source_key", sa.String(64), nullable=False),
        sa.Column("inquiry_status", sa.String(32), nullable=False),
        sa.Column("reply_status", sa.String(32), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("platform", "competitor_sku", name="uq_selection_asset_sku"))
    op.create_index("ix_selection_assets_task_id", "selection_assets", ["task_id"])
    op.create_index("ix_selection_assets_observed_at", "selection_assets", ["observed_at"])
    op.create_table("selection_sources",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("asset_id", sa.String(32), sa.ForeignKey("selection_assets.id"), nullable=False),
        sa.Column("source_key", sa.String(64), nullable=False),
        sa.Column("offer_id", sa.String(128), nullable=False),
        *[sa.Column(name, sa.Text(), nullable=False) for name in ("spec_name", "title", "image_url")],
        sa.Column("price_cny", sa.Numeric(20, 6)),
        sa.Column("verify_status", sa.String(24), nullable=False),
        sa.Column("verification_origin", sa.String(24), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
        sa.UniqueConstraint("asset_id", "source_key", name="uq_selection_source_key"))
    op.create_index("ix_selection_sources_asset_id", "selection_sources", ["asset_id"])
    op.create_table("selection_observations",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("asset_id", sa.String(32), sa.ForeignKey("selection_assets.id"), nullable=False),
        sa.Column("connector_id", sa.String(36), nullable=False),
        sa.Column("event_id", sa.String(36), nullable=False),
        sa.Column("adapter", sa.String(64), nullable=False),
        sa.Column("row_id", sa.String(128), nullable=False),
        sa.Column("task_id", sa.String(128), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", JSONB(), nullable=False), sa.Column("warnings", JSONB(), nullable=False),
        sa.Column("result_status", sa.String(24), nullable=False),
        sa.UniqueConstraint("connector_id", "event_id", name="uq_selection_event"),
        sa.UniqueConstraint("connector_id", "adapter", "row_id", "revision", name="uq_selection_revision"))
    op.create_index("ix_selection_observations_asset_id", "selection_observations", ["asset_id"])
    op.create_index("ix_selection_observations_task_id", "selection_observations", ["task_id"])


def downgrade():
    op.drop_table("selection_observations")
    op.drop_table("selection_sources")
    op.drop_table("selection_assets")
