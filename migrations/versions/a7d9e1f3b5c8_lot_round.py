"""ล็อตเดิมนำเข้าหลายรอบ: รหัสล็อต (lot_key) + รอบที่ (lot_round) — เติมย้อนหลังตามลำดับการนำเข้า

Revision ID: a7d9e1f3b5c8
Revises: f6c8e0a2b4d7
"""
import re

import sqlalchemy as sa
from alembic import op

revision = 'a7d9e1f3b5c8'
down_revision = 'f6c8e0a2b4d7'
branch_labels = None
depends_on = None

_LOT_NO = re.compile(r"(?:ล็อต|lot)\s*([0-9A-Za-z][0-9A-Za-z\-]*)", re.I)


def _key(ref, title):
    ref = (ref or "").strip()
    m = _LOT_NO.search(ref or title or "")
    return m.group(1).lower()[:50] if m else (ref.lower()[:50] or None)


def upgrade():
    op.add_column('import_batches', sa.Column('lot_key', sa.String(50), nullable=True))
    op.add_column('import_batches', sa.Column('lot_round', sa.Integer(), nullable=True))
    op.create_index('ix_import_batches_lot_key', 'import_batches', ['lot_key'])
    conn = op.get_bind()
    batches = sa.table('import_batches', sa.column('id', sa.BigInteger), sa.column('customer_id', sa.BigInteger),
                       sa.column('lot_ref', sa.String), sa.column('sheet_title', sa.String),
                       sa.column('created_count', sa.Integer), sa.column('lot_key', sa.String),
                       sa.column('lot_round', sa.Integer))
    rounds = {}
    for b in conn.execute(sa.select(batches).order_by(batches.c.id)).fetchall():
        key = _key(b.lot_ref, b.sheet_title)
        if not key:
            continue
        n = rounds.get((b.customer_id, key), 0) + 1
        if b.created_count:
            rounds[(b.customer_id, key)] = n
        conn.execute(batches.update().where(batches.c.id == b.id).values(lot_key=key, lot_round=n))


def downgrade():
    op.drop_index('ix_import_batches_lot_key', table_name='import_batches')
    op.drop_column('import_batches', 'lot_round')
    op.drop_column('import_batches', 'lot_key')
