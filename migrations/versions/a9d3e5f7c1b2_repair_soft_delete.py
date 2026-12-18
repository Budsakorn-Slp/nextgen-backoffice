"""งานซ่อม: ลบแบบซ่อน (ไม่ลบข้อมูลจริง)

- repairs.deleted_at / deleted_by_id: เวลา / ผู้ที่กดลบ — งานที่ลบไม่แสดงในรายการ แต่ค้นหาเจอ และกู้คืนไม่ได้
- repairs.deleted_ref: เลขอ้างอิงภายนอกเดิม (external_ref ถูกล้าง เพื่อรับเอกสารเดิมเข้าใหม่เป็นงานใหม่ได้)

Revision ID: a9d3e5f7c1b2
Revises: f2c8d4a6b9e1
"""
from alembic import op
import sqlalchemy as sa

revision = 'a9d3e5f7c1b2'
down_revision = 'f2c8d4a6b9e1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))
        b.add_column(sa.Column('deleted_by_id', sa.BigInteger(), nullable=True))
        b.add_column(sa.Column('deleted_ref', sa.String(length=100), nullable=True))
        b.create_index('ix_repairs_deleted_at', ['deleted_at'])
        b.create_index('ix_repairs_deleted_ref', ['deleted_ref'])
        b.create_foreign_key('fk_repairs_deleted_by_id_users', 'users', ['deleted_by_id'], ['id'])


def downgrade():
    # งานที่ถูกลบไปแล้วยังคงอยู่ในตาราง (ถ้าย้อนกลับจะกลับมาแสดง) — คืนเลขอ้างอิงเดิมถ้ายังไม่ซ้ำ
    op.execute("UPDATE repairs r SET r.external_ref = r.deleted_ref WHERE r.deleted_ref IS NOT NULL "
               "AND r.external_ref IS NULL AND NOT EXISTS (SELECT 1 FROM (SELECT external_ref FROM repairs) x "
               "WHERE x.external_ref = r.deleted_ref)")
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_constraint('fk_repairs_deleted_by_id_users', type_='foreignkey')
        b.drop_index('ix_repairs_deleted_ref')
        b.drop_index('ix_repairs_deleted_at')
        b.drop_column('deleted_ref')
        b.drop_column('deleted_by_id')
        b.drop_column('deleted_at')
