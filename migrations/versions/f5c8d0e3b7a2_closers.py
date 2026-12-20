"""คนปิดงาน: รายชื่อ (closers) + เก็บชื่อที่เลือกตอนปิดงานใน repairs.closer_id

Revision ID: f5c8d0e3b7a2
Revises: e4b7c9d2a6f1
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'f5c8d0e3b7a2'
down_revision = 'e4b7c9d2a6f1'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'closers',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.Column('updated_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_closers')),
        sa.UniqueConstraint('name', name=op.f('uq_closers_name')),
    )
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('closer_id', sa.BigInteger(), nullable=True))
        b.create_index(b.f('ix_repairs_closer_id'), ['closer_id'])
        b.create_foreign_key(b.f('fk_repairs_closer_id_closers'), 'closers', ['closer_id'], ['id'])


def downgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_constraint(b.f('fk_repairs_closer_id_closers'), type_='foreignkey')
        b.drop_index(b.f('ix_repairs_closer_id'))
        b.drop_column('closer_id')
    op.drop_table('closers')
