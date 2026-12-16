"""ชื่อล็อตของลูกค้าในชุดนำเข้า (import_batches.sheet_title, lot_ref) — สืบกลับ / กรองรายการ / ใบสรุป

Revision ID: a7e3c9d1f5b2
Revises: d5b8e1a3c7f9
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7e3c9d1f5b2'
down_revision = 'd5b8e1a3c7f9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('import_batches', schema=None) as b:
        b.add_column(sa.Column('sheet_title', sa.String(length=255), nullable=True))
        b.add_column(sa.Column('lot_ref', sa.String(length=100), nullable=True))
        b.create_index('ix_import_batches_lot_ref', ['lot_ref'], unique=False)


def downgrade():
    with op.batch_alter_table('import_batches', schema=None) as b:
        b.drop_index('ix_import_batches_lot_ref')
        b.drop_column('lot_ref')
        b.drop_column('sheet_title')
