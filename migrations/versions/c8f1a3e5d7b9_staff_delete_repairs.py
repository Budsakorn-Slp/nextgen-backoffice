"""บทบาท STAFF (คนรับงาน/QC) ลบงานซ่อมได้ (ลบแบบซ่อน — ข้อมูลยังเก็บไว้ ค้นหาเจอ)

Revision ID: c8f1a3e5d7b9
Revises: b6e2d9f4c8a1
"""
from alembic import op
import sqlalchemy as sa

revision = 'c8f1a3e5d7b9'
down_revision = 'b6e2d9f4c8a1'
branch_labels = None
depends_on = None


def _ids(conn):
    role_id = conn.execute(sa.text("SELECT id FROM roles WHERE code = 'STAFF'")).scalar()
    perm_id = conn.execute(sa.text("SELECT id FROM permissions WHERE module = 'repairs' AND action = 'delete'")).scalar()
    return role_id, perm_id


def upgrade():
    conn = op.get_bind()
    role_id, perm_id = _ids(conn)
    if not role_id or not perm_id:
        return  # ฐานข้อมูลใหม่: สร้างบทบาทจาก DEFAULT_ROLES (มีสิทธิ์นี้แล้ว)
    has = conn.execute(sa.text("SELECT COUNT(*) FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                       {"r": role_id, "p": perm_id}).scalar()
    if not has:
        conn.execute(sa.text("INSERT INTO role_permissions (role_id, permission_id, granted_at) "
                             "VALUES (:r, :p, UTC_TIMESTAMP(6))"), {"r": role_id, "p": perm_id})


def downgrade():
    conn = op.get_bind()
    role_id, perm_id = _ids(conn)
    if role_id and perm_id:
        conn.execute(sa.text("DELETE FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                     {"r": role_id, "p": perm_id})
