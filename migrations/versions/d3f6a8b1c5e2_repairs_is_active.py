"""งานซ่อม: is_active (soft delete) + index สำหรับรายการที่แบ่งหน้า

- repairs.is_active: false = ลบแล้ว (ซ่อน) — งานที่เคยลบไว้ (deleted_at มีค่า) ตั้งเป็น false ให้
- index: (is_active, received_at) รายการงานซ่อม · (is_active, status_id) แท็บสถานะ · created_at ประวัติการรับเครื่อง

Revision ID: d3f6a8b1c5e2
Revises: c8f1a3e5d7b9
"""
from alembic import op
import sqlalchemy as sa

revision = 'd3f6a8b1c5e2'
down_revision = 'c8f1a3e5d7b9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('is_active', sa.Boolean(), server_default='1', nullable=False))
    # updated_at = updated_at: ไม่ให้วันที่ "แก้ไขล่าสุด" ของงานเปลี่ยน
    op.execute("UPDATE repairs SET is_active = 0, updated_at = updated_at WHERE deleted_at IS NOT NULL")
    with op.batch_alter_table('repairs', schema=None) as b:
        b.create_index('ix_repairs_active_received', ['is_active', 'received_at'])
        b.create_index('ix_repairs_active_status', ['is_active', 'status_id'])
        b.create_index('ix_repairs_created_at', ['created_at'])


def downgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_index('ix_repairs_created_at')
        b.drop_index('ix_repairs_active_status')
        b.drop_index('ix_repairs_active_received')
        b.drop_column('is_active')
