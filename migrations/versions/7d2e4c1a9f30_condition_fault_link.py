"""condition_checks.fault_type_id: ผูกอาการที่ติ๊กกับรายการซ่อมในใบราคา

Revision ID: 7d2e4c1a9f30
Revises: 55896f66c7c7
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = '7d2e4c1a9f30'
down_revision = '55896f66c7c7'
branch_labels = None
depends_on = None

# อาการเริ่มต้น → รายการในใบราคา YB (แก้ได้ที่ ข้อมูลหลัก → สภาพเครื่อง)
DEFAULT_LINKS = {
    "หน้าจอเบิร์น": "เปลี่ยนหน้าจอ",
    "จอแตก": "เปลี่ยนหน้าจอ",
    "จอ/ฝาหลังแตก": "เปลี่ยนกระจกหลัง",
    "Face ID / Touch ID ใช้ไม่ได้": "เปลี่ยนสแกนใบหน้า",
    "พอร์ตชาร์จมีปัญหา": "เปลี่ยนพอร์ตชาร์จ",
    "กล้องไม่โฟกัส": "เปลี่ยนกล้องหลัง",
    "ลำโพง/ไมโครโฟนมีปัญหา": "ลำโพง / ไมค์",
    "ปุ่มกดใช้งานไม่ได้": "ปุ่มกด",
}


def upgrade():
    with op.batch_alter_table('condition_checks') as batch_op:
        batch_op.add_column(sa.Column('fault_type_id', sa.BigInteger(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_condition_checks_fault_type_id_fault_types'), 'fault_types',
                                    ['fault_type_id'], ['id'], ondelete='SET NULL')
    conn = op.get_bind()
    for cond, fault in DEFAULT_LINKS.items():
        conn.execute(sa.text(
            "UPDATE condition_checks c JOIN fault_types f ON f.name = :fault "
            "SET c.fault_type_id = f.id WHERE c.name = :cond AND c.fault_type_id IS NULL"),
            {"cond": cond, "fault": fault})


def downgrade():
    with op.batch_alter_table('condition_checks') as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_condition_checks_fault_type_id_fault_types'), type_='foreignkey')
        batch_op.drop_column('fault_type_id')
