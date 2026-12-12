"""Associate each new attribute batch row with its exact history attempt."""
from alembic import op
import sqlalchemy as sa

revision = "0031_optimizer_batch_record"
down_revision = "0030_optimizer_progress"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("content_optimize_items") as table:
        table.add_column(sa.Column("record_id", sa.Integer(), nullable=True))
        table.create_foreign_key("fk_content_optimize_items_record_id", "content_optimize_records",
                                 ["record_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("content_optimize_items") as table:
        table.drop_constraint("fk_content_optimize_items_record_id", type_="foreignkey")
        table.drop_column("record_id")
