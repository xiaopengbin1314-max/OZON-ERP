"""Selection connector: add reversible token column for re-display.

NOTE: alembic_version_geekozon.version_num is varchar(32); keep revision ids short.
"""
from alembic import op
import sqlalchemy as sa

revision = "0019_conn_token_cipher"
down_revision = "0018_selection_connectors"
branch_labels = None
depends_on = None

SCHEMA = "geekozon"


def upgrade():
    op.add_column("selection_connectors",
                  sa.Column("token_cipher", sa.String(512), nullable=False, server_default=""),
                  schema=SCHEMA)


def downgrade():
    op.drop_column("selection_connectors", "token_cipher", schema=SCHEMA)
