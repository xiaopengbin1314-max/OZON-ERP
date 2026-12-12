"""Notice and Ozon SKU cache tables.

Revision ID: 0009_system_data
Revises: 0008_publish_record_task_link
"""
from __future__ import annotations
import sqlalchemy as sa
from alembic import op
revision='0009_system_data'
down_revision='0008_publish_record_task_link'
branch_labels=None
depends_on=None

def upgrade():
    j=sa.JSON()
    op.create_table('notices',sa.Column('id',sa.String(32),primary_key=True),sa.Column('title',sa.String(255),nullable=False,server_default=''),sa.Column('content',sa.Text(),nullable=False,server_default=''),sa.Column('level',sa.String(16),nullable=False,server_default='info'),sa.Column('published_at',sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column('created_at',sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column('updated_at',sa.DateTime(),nullable=False,server_default=sa.func.now()))
    op.create_table('ozon_sku_data',sa.Column('sku',sa.String(128),primary_key=True),sa.Column('title',sa.String(255),nullable=False,server_default=''),sa.Column('data',j,nullable=False,server_default=sa.text("'{}'")),sa.Column('source',sa.String(64),nullable=False,server_default='seller_bridge'),sa.Column('created_at',sa.DateTime(),nullable=False,server_default=sa.func.now()),sa.Column('updated_at',sa.DateTime(),nullable=False,server_default=sa.func.now()))

def downgrade():
    op.drop_table('ozon_sku_data');op.drop_table('notices')
