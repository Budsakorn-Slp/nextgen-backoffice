"""ล็อตที่แสดงบนหน้าจอ, ส่งต่อร้านอื่น, ส่งคืนบริษัท, เคลม, log การเคลื่อนไหวของเครื่อง

ข้อมูลเดิม: งานที่ปิดแล้วและอยู่ในล็อต OUT (ระบบเดิมนับว่าส่งคืนตอนปิดงาน) → ถือว่าส่งคืนแล้ว ณ วันปิดงาน

Revision ID: c9d4e2f7a1b6
Revises: b7e2f1a5d9c4
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = 'c9d4e2f7a1b6'
down_revision = 'b7e2f1a5d9c4'
branch_labels = None
depends_on = None

DT = mysql.DATETIME(fsp=6)


def _fk(table, col, target, ondelete=None):
    return sa.ForeignKeyConstraint([col], [f'{target}.id'], name=op.f(f'fk_{table}_{col}_{target}'), ondelete=ondelete)


def upgrade():
    op.add_column('customers', sa.Column('return_full_lot', sa.Boolean(), nullable=False, server_default='0'))
    op.add_column('customers', sa.Column('warranty_days', sa.Integer(), nullable=False, server_default='90'))

    op.add_column('lots', sa.Column('import_batch_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f('fk_lots_import_batch_id_import_batches'), 'lots', 'import_batches', ['import_batch_id'], ['id'])

    op.add_column('repairs', sa.Column('lot_id', sa.BigInteger(), nullable=True))
    op.add_column('repairs', sa.Column('returned_at', DT, nullable=True))
    op.add_column('repairs', sa.Column('partner_name', sa.String(100), nullable=True))
    op.add_column('repairs', sa.Column('warranty_until', sa.Date(), nullable=True))
    op.add_column('repairs', sa.Column('claim_count', sa.Integer(), nullable=False, server_default='0'))
    op.create_index(op.f('ix_repairs_lot_id'), 'repairs', ['lot_id'])
    op.create_index('ix_repairs_active_returned', 'repairs', ['is_active', 'returned_at'])
    op.create_foreign_key(op.f('fk_repairs_lot_id_lots'), 'repairs', 'lots', ['lot_id'], ['id'])

    op.create_table(
        'repair_claims',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('repair_id', sa.BigInteger(), nullable=False),
        sa.Column('round_no', sa.Integer(), nullable=False),
        sa.Column('symptom', sa.String(1000), nullable=False),
        sa.Column('items', sa.JSON(), nullable=True),
        sa.Column('note', sa.String(500), nullable=True),
        sa.Column('in_warranty', sa.Boolean(), nullable=False),
        sa.Column('import_batch_id', sa.BigInteger(), nullable=True),
        sa.Column('lot_id', sa.BigInteger(), nullable=True),
        sa.Column('opened_by_id', sa.BigInteger(), nullable=False),
        sa.Column('opened_at', DT, nullable=False),
        sa.Column('outcome', sa.String(10), nullable=True),
        sa.Column('close_note', sa.String(500), nullable=True),
        sa.Column('closer_id', sa.BigInteger(), nullable=True),
        sa.Column('closed_by_id', sa.BigInteger(), nullable=True),
        sa.Column('closed_at', DT, nullable=True),
        sa.Column('new_repair_id', sa.BigInteger(), nullable=True),
        _fk('repair_claims', 'repair_id', 'repairs'), _fk('repair_claims', 'import_batch_id', 'import_batches'),
        _fk('repair_claims', 'lot_id', 'lots'), _fk('repair_claims', 'opened_by_id', 'users'),
        _fk('repair_claims', 'closer_id', 'closers'), _fk('repair_claims', 'closed_by_id', 'users'),
        _fk('repair_claims', 'new_repair_id', 'repairs'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_repair_claims')),
        sa.UniqueConstraint('repair_id', 'round_no', name=op.f('uq_repair_claims_repair_id_round_no')),
    )
    op.add_column('repair_attachments', sa.Column('claim_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f('fk_repair_attachments_claim_id_repair_claims'), 'repair_attachments', 'repair_claims',
                          ['claim_id'], ['id'])

    op.create_table(
        'stock_moves',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('repair_id', sa.BigInteger(), nullable=False),
        sa.Column('lot_id', sa.BigInteger(), nullable=True),
        sa.Column('kind', sa.String(15), nullable=False),
        sa.Column('doc_code', sa.String(20), nullable=True),
        sa.Column('partner_name', sa.String(100), nullable=True),
        sa.Column('note', sa.String(500), nullable=True),
        sa.Column('actor_id', sa.BigInteger(), nullable=True),
        sa.Column('created_at', DT, nullable=False),
        _fk('stock_moves', 'repair_id', 'repairs'), _fk('stock_moves', 'lot_id', 'lots'),
        _fk('stock_moves', 'actor_id', 'users'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_stock_moves')),
    )
    for col in ('repair_id', 'lot_id', 'doc_code'):
        op.create_index(op.f(f'ix_stock_moves_{col}'), 'stock_moves', [col])
    op.create_index('ix_stock_moves_kind', 'stock_moves', ['kind', 'id'])

    # สถานะที่ระบบใช้เอง (ฐานข้อมูลใหม่ที่ยังว่าง: flask rbac sync เป็นคนใส่)
    op.execute("""
        INSERT INTO repair_statuses (code, name, color, sort_order, is_initial, is_closed, is_system, is_active,
                                     created_at, updated_at)
        SELECT x.code, x.name, x.color, x.sort_order, 0, 0, 1, 1, UTC_TIMESTAMP(6), UTC_TIMESTAMP(6)
        FROM (SELECT 'PARTNER' code, 'ส่งต่อร้านอื่น' name, 'dark' color, 45 sort_order
              UNION ALL SELECT 'CLAIM', 'เคลม', 'warning', 46) x
        WHERE EXISTS (SELECT 1 FROM repair_statuses WHERE code = 'RECEIVED')
          AND NOT EXISTS (SELECT 1 FROM repair_statuses s WHERE s.code = x.code OR s.name = x.name)""")

    # ล็อตที่มาจากไฟล์นำเข้าชุดเดียว → ใช้ชื่อล็อตของชุดนั้น
    op.execute("""
        UPDATE lots l JOIN (
            SELECT i.lot_id, MIN(r.import_batch_id) batch FROM lot_items i JOIN repairs r ON r.id = i.repair_id
            GROUP BY i.lot_id HAVING COUNT(DISTINCT r.import_batch_id) = 1 AND COUNT(*) = COUNT(r.import_batch_id)) x
        ON x.lot_id = l.id SET l.import_batch_id = x.batch WHERE l.direction = 'IN'""")
    # is_updated มีค่าอัตโนมัติเฉพาะฝั่งแอป → UPDATE ตรงนี้ไม่ทำให้ "แก้ไขล่าสุด" ของงานเปลี่ยน
    op.execute("""
        UPDATE repairs r JOIN (SELECT i.repair_id, MAX(i.lot_id) lot_id FROM lot_items i
                               JOIN lots l ON l.id = i.lot_id AND l.direction = 'IN' GROUP BY i.repair_id) x
        ON x.repair_id = r.id SET r.lot_id = x.lot_id""")
    op.execute("""
        UPDATE repairs r JOIN repair_statuses s ON s.id = r.status_id
        SET r.returned_at = r.closed_at WHERE s.is_closed = 1 AND r.closed_at IS NOT NULL""")
    op.execute("""
        UPDATE repairs r JOIN repair_statuses s ON s.id = r.status_id
        SET r.warranty_until = DATE_ADD(DATE(DATE_ADD(r.closed_at, INTERVAL 7 HOUR)), INTERVAL 90 DAY)
        WHERE s.code = 'CLOSED_PASS' AND r.closed_at IS NOT NULL""")
    op.execute("""
        INSERT INTO stock_moves (repair_id, lot_id, kind, actor_id, created_at)
        SELECT r.id, r.lot_id, 'IN', r.received_by_id, r.created_at FROM repairs r ORDER BY r.id""")
    op.execute("""
        INSERT INTO stock_moves (repair_id, lot_id, kind, actor_id, created_at)
        SELECT r.id, r.lot_id, 'RETURN', r.updated_by_id, r.returned_at FROM repairs r
        WHERE r.returned_at IS NOT NULL ORDER BY r.id""")
    for event in ('UPDATE', 'DELETE'):
        op.execute(f"CREATE TRIGGER trg_stock_moves_no_{event.lower()} BEFORE {event} ON stock_moves "
                   "FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'stock_moves is append-only'")


def downgrade():
    """ใช้ได้เมื่อยังไม่มีงานที่อยู่ในสถานะส่งต่อ / เคลม (สถานะถูกปิดใช้งาน ไม่ลบ เพราะประวัติอาจอ้างถึง)"""
    for event in ('update', 'delete'):
        op.execute(f"DROP TRIGGER IF EXISTS trg_stock_moves_no_{event}")
    op.drop_table('stock_moves')
    op.drop_constraint(op.f('fk_repair_attachments_claim_id_repair_claims'), 'repair_attachments', type_='foreignkey')
    op.drop_column('repair_attachments', 'claim_id')
    op.drop_table('repair_claims')
    op.drop_constraint(op.f('fk_repairs_lot_id_lots'), 'repairs', type_='foreignkey')
    op.drop_index('ix_repairs_active_returned', 'repairs')
    op.drop_index(op.f('ix_repairs_lot_id'), 'repairs')
    for col in ('claim_count', 'warranty_until', 'partner_name', 'returned_at', 'lot_id'):
        op.drop_column('repairs', col)
    op.drop_constraint(op.f('fk_lots_import_batch_id_import_batches'), 'lots', type_='foreignkey')
    op.drop_column('lots', 'import_batch_id')
    op.drop_column('customers', 'warranty_days')
    op.drop_column('customers', 'return_full_lot')
    op.execute("UPDATE repair_statuses SET is_active = 0 WHERE code IN ('PARTNER', 'CLAIM')")
