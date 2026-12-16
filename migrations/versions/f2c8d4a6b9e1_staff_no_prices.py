"""บทบาท STAFF (คนรับงาน/QC) ไม่เห็นราคาเลย — ถอนสิทธิ์ใบราคา (price_list) ใบเสนอราคา (quotations) และดูราคา

STAFF มีหน้าที่รับงานและติ๊กอาการเท่านั้น ราคาเห็นได้เฉพาะผู้ดูแลระบบสูงสุด / บทบาทที่ผู้ดูแลให้สิทธิ์เพิ่มเอง

Revision ID: f2c8d4a6b9e1
Revises: e7c4a2f9b1d3
"""
from alembic import op
import sqlalchemy as sa

revision = 'f2c8d4a6b9e1'
down_revision = 'e7c4a2f9b1d3'
branch_labels = None
depends_on = None

REMOVED = [("price_list", "view"), ("price_list", "create"), ("price_list", "edit"),
           ("quotations", "view"), ("quotations", "create"), ("repairs", "view_price")]
RESTORE = REMOVED[:5]  # ก่อนหน้านี้ STAFF มีชุดนี้ (ไม่เคยมี view_price)


def _perm_ids(conn, pairs):
    ids = []
    for module, action in pairs:
        pid = conn.execute(sa.text("SELECT id FROM permissions WHERE module = :m AND action = :a"),
                           {"m": module, "a": action}).scalar()
        if pid:
            ids.append(pid)
    return ids


def upgrade():
    conn = op.get_bind()
    role_id = conn.execute(sa.text("SELECT id FROM roles WHERE code = 'STAFF'")).scalar()
    if not role_id:
        return
    for pid in _perm_ids(conn, REMOVED):
        conn.execute(sa.text("DELETE FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                     {"r": role_id, "p": pid})


def downgrade():
    conn = op.get_bind()
    role_id = conn.execute(sa.text("SELECT id FROM roles WHERE code = 'STAFF'")).scalar()
    if not role_id:
        return
    for pid in _perm_ids(conn, RESTORE):
        has = conn.execute(sa.text("SELECT COUNT(*) FROM role_permissions WHERE role_id = :r AND permission_id = :p"),
                           {"r": role_id, "p": pid}).scalar()
        if not has:
            conn.execute(sa.text("INSERT INTO role_permissions (role_id, permission_id, granted_at) "
                                 "VALUES (:r, :p, UTC_TIMESTAMP(6))"), {"r": role_id, "p": pid})
