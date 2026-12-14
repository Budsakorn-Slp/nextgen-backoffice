"""บทบาท STAFF (คนรับงาน/QC) เพิ่ม/แก้ข้อมูลหลักได้ (ข้อมูลรุ่นเครื่อง ราคาตามรุ่น ร้าน สถานะ ฯลฯ)

ทุกการแก้ไขบันทึกใน audit log และหน้าข้อมูลหลักแสดงว่าใครแก้ล่าสุด

Revision ID: d8a4f6b2c901
Revises: c5f2d8e1a3b7
"""
from alembic import op
import sqlalchemy as sa

revision = 'd8a4f6b2c901'
down_revision = 'c5f2d8e1a3b7'
branch_labels = None
depends_on = None

ACTIONS = ("create", "edit")


def _ids(conn):
    role_id = conn.execute(sa.text("SELECT id FROM roles WHERE code = 'STAFF'")).scalar()
    perms = conn.execute(sa.text(
        "SELECT id FROM permissions WHERE module = 'master_data' AND action IN :a").bindparams(
        sa.bindparam("a", expanding=True)), {"a": list(ACTIONS)}).scalars().all()
    return role_id, perms


def upgrade():
    conn = op.get_bind()
    role_id, perms = _ids(conn)
    if not role_id:
        return
    for perm_id in perms:
        has = conn.execute(sa.text("SELECT COUNT(*) FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                           {"r": role_id, "p": perm_id}).scalar()
        if not has:
            conn.execute(sa.text("INSERT INTO role_permissions (role_id, permission_id, granted_at) "
                                 "VALUES (:r, :p, UTC_TIMESTAMP(6))"), {"r": role_id, "p": perm_id})


def downgrade():
    conn = op.get_bind()
    role_id, perms = _ids(conn)
    for perm_id in perms if role_id else []:
        conn.execute(sa.text("DELETE FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                     {"r": role_id, "p": perm_id})
