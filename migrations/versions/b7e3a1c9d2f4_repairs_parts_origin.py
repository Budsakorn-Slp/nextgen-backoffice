"""repairs.parts_origin: ORI/NON เป็นช่องของตัวเอง (เดิมนำเข้าไปปนในหมายเหตุสภาพเครื่อง)

ย้ายข้อความ "ORI/NON: X" ที่งานนำเข้าเคยเขียนไว้ใน condition_note มาไว้ในช่องใหม่ แล้วลบออกจากหมายเหตุ

Revision ID: b7e3a1c9d2f4
Revises: 9a4c2e6b1d50
"""
import re

from alembic import op
import sqlalchemy as sa

revision = 'b7e3a1c9d2f4'
down_revision = '9a4c2e6b1d50'
branch_labels = None
depends_on = None

_TAG = re.compile(r"^ORI/NON:\s*(ORI|NON)\s*(?:·\s*)?", re.I)


def upgrade():
    op.add_column('repairs', sa.Column('parts_origin', sa.String(length=3), nullable=True))
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, condition_note FROM repairs WHERE condition_note LIKE 'ORI/NON:%'")).all()
    for rid, note in rows:
        m = _TAG.match(note or "")
        if not m:
            continue
        rest = note[m.end():].strip() or None
        conn.execute(sa.text("UPDATE repairs SET parts_origin = :p, condition_note = :n WHERE id = :id"),
                     {"p": m.group(1).upper(), "n": rest, "id": rid})


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "UPDATE repairs SET condition_note = CASE WHEN condition_note IS NULL OR condition_note = '' "
        "THEN CONCAT('ORI/NON: ', parts_origin) ELSE CONCAT('ORI/NON: ', parts_origin, ' · ', condition_note) END "
        "WHERE parts_origin IS NOT NULL"))
    op.drop_column('repairs', 'parts_origin')
