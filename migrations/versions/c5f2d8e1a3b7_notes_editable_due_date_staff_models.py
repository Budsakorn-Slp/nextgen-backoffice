"""หมายเหตุภายในแก้/ลบได้ (บันทึกประวัติใน audit), กำหนดส่งต่องาน, ให้ STAFF ดูข้อมูลรุ่นเครื่อง

- repair_notes: เลิก append-only — เพิ่ม updated_*/deleted_* (ลบแบบซ่อน ข้อความเดิมเก็บใน audit log)
- repairs.due_date: กำหนดส่งที่ตั้งเอง (ว่าง = วันรับ + repair.stale_days)
- บทบาท STAFF (คนรับงาน/QC) ได้สิทธิ์ master_data:view เพื่อเปิดเมนูข้อมูลรุ่นเครื่อง

Revision ID: c5f2d8e1a3b7
Revises: b7e3a1c9d2f4
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'c5f2d8e1a3b7'
down_revision = 'b7e3a1c9d2f4'
branch_labels = None
depends_on = None


def upgrade():
    for event in ("update", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_repair_notes_no_{event}")
    with op.batch_alter_table('repair_notes', schema=None) as b:
        b.add_column(sa.Column('updated_at', mysql.DATETIME(fsp=6), nullable=True))
        b.add_column(sa.Column('updated_by_id', sa.BigInteger(), nullable=True))
        b.add_column(sa.Column('deleted_at', mysql.DATETIME(fsp=6), nullable=True))
        b.add_column(sa.Column('deleted_by_id', sa.BigInteger(), nullable=True))
        b.create_foreign_key(b.f('fk_repair_notes_updated_by_id_users'), 'users', ['updated_by_id'], ['id'])
        b.create_foreign_key(b.f('fk_repair_notes_deleted_by_id_users'), 'users', ['deleted_by_id'], ['id'])
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('due_date', sa.Date(), nullable=True))

    conn = op.get_bind()
    role_id = conn.execute(sa.text("SELECT id FROM roles WHERE code = 'STAFF'")).scalar()
    perm_id = conn.execute(sa.text(
        "SELECT id FROM permissions WHERE module = 'master_data' AND action = 'view'")).scalar()
    if role_id and perm_id:
        has = conn.execute(sa.text("SELECT COUNT(*) FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                           {"r": role_id, "p": perm_id}).scalar()
        if not has:
            conn.execute(sa.text("INSERT INTO role_permissions (role_id, permission_id, granted_at) VALUES (:r, :p, UTC_TIMESTAMP(6))"),
                         {"r": role_id, "p": perm_id})


def downgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_column('due_date')
    with op.batch_alter_table('repair_notes', schema=None) as b:
        b.drop_constraint(b.f('fk_repair_notes_deleted_by_id_users'), type_='foreignkey')
        b.drop_constraint(b.f('fk_repair_notes_updated_by_id_users'), type_='foreignkey')
        b.drop_column('deleted_by_id')
        b.drop_column('deleted_at')
        b.drop_column('updated_by_id')
        b.drop_column('updated_at')
    for event in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER trg_repair_notes_no_{event.lower()} BEFORE {event} ON repair_notes "
            f"FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'repair_notes is append-only'"
        )
