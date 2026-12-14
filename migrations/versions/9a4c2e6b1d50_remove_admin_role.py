"""remove default ADMIN role (เหลือ SUPER_ADMIN + STAFF)

ลบเฉพาะเมื่อไม่มีผู้ใช้ในบทบาทนี้ — ถ้ายังมีผู้ใช้ จะเปลี่ยนเป็นบทบาทธรรมดา (ไม่ใช่บทบาทระบบ) ให้แก้/ลบเองได้

Revision ID: 9a4c2e6b1d50
Revises: 8e1f5b2c7d40
"""
from alembic import op
import sqlalchemy as sa

revision = '9a4c2e6b1d50'
down_revision = '8e1f5b2c7d40'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    role_id = conn.execute(sa.text("SELECT id FROM roles WHERE code = 'ADMIN'")).scalar()
    if role_id is None:
        return
    users = conn.execute(sa.text("SELECT COUNT(*) FROM users WHERE role_id = :r"), {"r": role_id}).scalar()
    if users:
        conn.execute(sa.text("UPDATE roles SET is_system = 0 WHERE id = :r"), {"r": role_id})
    else:
        conn.execute(sa.text("DELETE FROM role_permissions WHERE role_id = :r"), {"r": role_id})
        conn.execute(sa.text("DELETE FROM roles WHERE id = :r"), {"r": role_id})


def downgrade():
    pass  # บทบาทที่ลบไปแล้ว สร้างใหม่ได้จากหน้า กำหนดสิทธิ์
