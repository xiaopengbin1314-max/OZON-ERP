"""Link publish records to internal publish tasks.

Revision ID: 0008_publish_record_task_link
Revises: 0007_publish
"""
from __future__ import annotations
import sqlalchemy as sa
from alembic import op
revision='0008_publish_record_task_link'
down_revision='0007_publish'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('publish_records', sa.Column('publish_task_id', sa.String(length=32), nullable=True))
    op.create_index('ix_publish_records_publish_task_id','publish_records',['publish_task_id'])

def downgrade():
    op.drop_index('ix_publish_records_publish_task_id',table_name='publish_records')
    op.drop_column('publish_records','publish_task_id')
