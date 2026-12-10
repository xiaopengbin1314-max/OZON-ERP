"""Add rich-content template storage."""
from alembic import op
import sqlalchemy as sa

revision = "0033_rich_content_templates"
down_revision = "0032_optimizer_item_flags"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rich_content_templates",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("widget_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("name", name="uq_rich_content_templates_name"),
    )
    op.create_index(
        "ix_rich_content_templates_updated_at",
        "rich_content_templates",
        ["updated_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_rich_content_templates_updated_at",
        table_name="rich_content_templates",
    )
    op.drop_table("rich_content_templates")
