"""ล็อตรับเข้า / ส่งคืน (lots, lot_items) — รหัสล็อต / รหัสเคสไว้สืบย้อนหลังบ้าน

Revision ID: d5b8e1a3c7f9
Revises: c3f7a9e2d4b6
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'd5b8e1a3c7f9'
down_revision = 'c3f7a9e2d4b6'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'lots',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('direction', sa.String(length=3), nullable=False),
        sa.Column('customer_id', sa.BigInteger(), nullable=False),
        sa.Column('lot_date', sa.Date(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('qty', sa.Integer(), nullable=True),
        sa.Column('lot_code', sa.String(length=40), nullable=True),
        sa.Column('created_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.Column('closed_at', mysql.DATETIME(fsp=6), nullable=True),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name='fk_lots_customer_id_customers'),
        sa.PrimaryKeyConstraint('id', name='pk_lots'),
        sa.UniqueConstraint('lot_code', name='uq_lots_lot_code'),
    )
    op.create_index('uq_lots_day_seq', 'lots', ['lot_date', 'seq'], unique=True)
    op.create_index('ix_lots_open', 'lots', ['direction', 'customer_id', 'lot_date', 'status'])
    op.create_table(
        'lot_items',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('lot_id', sa.BigInteger(), nullable=False),
        sa.Column('repair_id', sa.BigInteger(), nullable=False),
        sa.Column('case_no', sa.Integer(), nullable=True),
        sa.Column('case_code', sa.String(length=50), nullable=True),
        sa.Column('external_key', sa.String(length=120), nullable=True),
        sa.Column('added_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(['lot_id'], ['lots.id'], name='fk_lot_items_lot_id_lots'),
        sa.ForeignKeyConstraint(['repair_id'], ['repairs.id'], name='fk_lot_items_repair_id_repairs'),
        sa.PrimaryKeyConstraint('id', name='pk_lot_items'),
        sa.UniqueConstraint('case_code', name='uq_lot_items_case_code'),
    )
    op.create_index('uq_lot_items_lot_repair', 'lot_items', ['lot_id', 'repair_id'], unique=True)
    op.create_index('ix_lot_items_repair_id', 'lot_items', ['repair_id'])
    op.create_index('ix_lot_items_external_key', 'lot_items', ['external_key'])


def downgrade():
    op.drop_table('lot_items')
    op.drop_table('lots')
