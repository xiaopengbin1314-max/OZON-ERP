"""PublishTask/PublishRecord tables.

Revision ID: 0007_publish
Revises: 0006_catalog
"""
from __future__ import annotations
import sqlalchemy as sa
from alembic import op
revision='0007_publish'
down_revision='0006_catalog'
branch_labels=None
depends_on=None

def upgrade():
    j=sa.JSON()
    op.create_table('publish_tasks',
        sa.Column('id',sa.String(32),primary_key=True), sa.Column('product_id',sa.String(32),nullable=False),
        sa.Column('platform',sa.String(32),nullable=False,server_default='ozon'), sa.Column('store_id',sa.Integer(),nullable=True),
        sa.Column('status',sa.String(24),nullable=False,server_default='pending'), sa.Column('publish_mode',sa.String(16),nullable=False,server_default='split'),
        sa.Column('price_offset',sa.Float(),nullable=False,server_default='0'), sa.Column('ozon_task_id',sa.String(64),nullable=True),
        sa.Column('ozon_product_ids',j,nullable=False,server_default=sa.text("'[]'")), sa.Column('progress',j,nullable=False,server_default=sa.text("'{}'")),
        sa.Column('error',sa.Text(),nullable=True), sa.Column('errors',j,nullable=False,server_default=sa.text("'[]'")),
        sa.Column('created_at',sa.DateTime(),nullable=False,server_default=sa.func.now()), sa.Column('updated_at',sa.DateTime(),nullable=False,server_default=sa.func.now()))
    op.create_index('ix_publish_tasks_product_id','publish_tasks',['product_id'])
    op.create_index('ix_publish_tasks_status','publish_tasks',['status'])
    op.create_table('publish_records',
        sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True), sa.Column('product_id',sa.String(32),nullable=True),
        sa.Column('title',sa.Text(),nullable=False,server_default=''), sa.Column('price',sa.Float(),nullable=False,server_default='0'),
        sa.Column('images',j,nullable=False,server_default=sa.text("'[]'")), sa.Column('status',sa.String(32),nullable=False,server_default='pending'),
        sa.Column('platform',sa.String(32),nullable=False,server_default='ozon'), sa.Column('store_id',sa.Integer(),nullable=True),
        sa.Column('store_name',sa.String(120),nullable=False,server_default=''), sa.Column('source_url',sa.Text(),nullable=False,server_default=''),
        sa.Column('source_name',sa.String(120),nullable=False,server_default=''), sa.Column('source_id',sa.String(64),nullable=False,server_default=''),
        sa.Column('publisher',sa.String(64),nullable=False,server_default=''), sa.Column('ozon_product_id',sa.String(64),nullable=True),
        sa.Column('ozon_task_id',sa.String(64),nullable=True), sa.Column('error',sa.Text(),nullable=True),
        sa.Column('errors',j,nullable=False,server_default=sa.text("'[]'")), sa.Column('note',sa.Text(),nullable=False,server_default=''),
        sa.Column('created_at',sa.DateTime(),nullable=False,server_default=sa.func.now()), sa.Column('updated_at',sa.DateTime(),nullable=False,server_default=sa.func.now()))
    op.create_index('ix_publish_records_product_id','publish_records',['product_id'])
    op.create_index('ix_publish_records_status','publish_records',['status'])

def downgrade():
    op.drop_index('ix_publish_records_status',table_name='publish_records');op.drop_index('ix_publish_records_product_id',table_name='publish_records');op.drop_table('publish_records')
    op.drop_index('ix_publish_tasks_status',table_name='publish_tasks');op.drop_index('ix_publish_tasks_product_id',table_name='publish_tasks');op.drop_table('publish_tasks')
