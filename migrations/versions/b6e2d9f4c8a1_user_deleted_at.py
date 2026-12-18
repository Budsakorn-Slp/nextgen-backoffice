"""ผู้ใช้: ลบบัญชี (เฉพาะ SUPER_ADMIN)

- users.deleted_at: เวลาที่ถูกลบ — ใช้กับบัญชีที่ยังมีประวัติอ้างอิง (ลบแถวจริงไม่ได้)
  บัญชีนั้นถูกปิดใช้งาน ปลดชื่อผู้ใช้/อีเมลให้สร้างใหม่ได้ และไม่แสดงในรายการผู้ใช้ปกติ
  (เพิ่มคอลัมน์ว่างอย่างเดียว ข้อมูลเดิมไม่เปลี่ยน)

Revision ID: b6e2d9f4c8a1
Revises: a9d3e5f7c1b2
"""
from alembic import op
import sqlalchemy as sa

revision = 'b6e2d9f4c8a1'
down_revision = 'a9d3e5f7c1b2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users', schema=None) as b:
        b.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))
        b.create_index('ix_users_deleted_at', ['deleted_at'])


def downgrade():
    with op.batch_alter_table('users', schema=None) as b:
        b.drop_index('ix_users_deleted_at')
        b.drop_column('deleted_at')
