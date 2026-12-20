"""ช่างที่รับงานต่อ = รายชื่อคนปิดงาน (closers) แทนบัญชีเข้าระบบ

คอลัมน์เดิม technician_id (users) เก็บไว้ · งานเดิมที่ชื่อบัญชีตรงกับชื่อช่าง → เติมให้

Revision ID: d1a7c3e8b5f2
Revises: c9d4e2f7a1b6
"""
import sqlalchemy as sa
from alembic import op

revision = 'd1a7c3e8b5f2'
down_revision = 'c9d4e2f7a1b6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('repairs', sa.Column('tech_id', sa.BigInteger(), nullable=True))
    op.create_index(op.f('ix_repairs_tech_id'), 'repairs', ['tech_id'])
    op.create_foreign_key(op.f('fk_repairs_tech_id_closers'), 'repairs', 'closers', ['tech_id'], ['id'])
    op.execute('UPDATE repairs r JOIN users u ON u.id = r.technician_id JOIN closers c ON c.name = u.full_name '
               'SET r.tech_id = c.id')
    # งานที่ปิดแล้วโดยไม่ได้ระบุช่าง → คนปิดงานคือช่างของงานนั้น
    op.execute('UPDATE repairs SET tech_id = closer_id WHERE tech_id IS NULL AND closer_id IS NOT NULL')


def downgrade():
    op.drop_constraint(op.f('fk_repairs_tech_id_closers'), 'repairs', type_='foreignkey')
    op.drop_index(op.f('ix_repairs_tech_id'), table_name='repairs')
    op.drop_column('repairs', 'tech_id')
