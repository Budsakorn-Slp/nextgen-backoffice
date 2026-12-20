"""งานซ่อม: is_updated (เวลาอัปเดตล่าสุด) + ยอมให้ลบ log ที่พ้น 6 เดือนหลังซ่อมสำเร็จ

- repairs.is_updated: ตั้งต้นจาก updated_at เดิม
- trigger ห้ามลบของ audit_logs / repair_status_history: ยกเว้นเฉพาะ log ของงานที่สถานะ CLOSED_PASS
  และ is_updated เกิน 6 เดือน (ห้ามแก้ไข log ยังเหมือนเดิมทุกกรณี · login_logs ไม่เปลี่ยน)

Revision ID: e4b7c9d2a6f1
Revises: d3f6a8b1c5e2
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'e4b7c9d2a6f1'
down_revision = 'd3f6a8b1c5e2'
branch_labels = None
depends_on = None

# เลขงานของ log แต่ละตาราง (log ลบรูปแบบเก่าเก็บ entity_id เป็นเลขรูป เลขงานอยู่ใน before_data)
REPAIR_OF = {
    "repair_status_history": "OLD.repair_id",
    "audit_logs": ("CASE OLD.entity_type WHEN 'repair' THEN CAST(OLD.entity_id AS UNSIGNED) "
                   "WHEN 'repair_attachment' THEN CAST(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(OLD.before_data, '$.repair_id')), "
                   "OLD.entity_id) AS UNSIGNED) ELSE NULL END"),
}


def upgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('is_updated', mysql.DATETIME(fsp=6), nullable=True))
    op.execute("UPDATE repairs SET is_updated = updated_at")
    with op.batch_alter_table('repairs', schema=None) as b:
        b.alter_column('is_updated', existing_type=mysql.DATETIME(fsp=6), nullable=False)
        b.create_index('ix_repairs_status_is_updated', ['status_id', 'is_updated'])
    for table, repair_id in REPAIR_OF.items():
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_no_delete")
        op.execute(
            f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} FOR EACH ROW "
            "BEGIN IF NOT EXISTS (SELECT 1 FROM repairs r JOIN repair_statuses s ON s.id = r.status_id "
            f"WHERE r.id = {repair_id} AND s.code = 'CLOSED_PASS' "
            "AND r.is_updated < UTC_TIMESTAMP(6) - INTERVAL 6 MONTH) "
            f"THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '{table} is append-only'; END IF; END")


def downgrade():
    for table in REPAIR_OF:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_no_delete")
        op.execute(f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} "
                   f"FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '{table} is append-only'")
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_index('ix_repairs_status_is_updated')
        b.drop_column('is_updated')
