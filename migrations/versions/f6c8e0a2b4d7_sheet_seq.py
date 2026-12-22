"""ลำดับเครื่องในล็อต (ตามคอลัมน์ "ลำดับ" ในชีต) + สำเนาแถวต้นฉบับ — ล็อต + ลำดับ ห้ามซ้ำ

งานที่นำเข้าไปแล้ว: เติมลำดับตามลำดับที่บันทึก (id) ในแต่ละล็อต ซึ่งเรียงตามแถวในชีต

Revision ID: f6c8e0a2b4d7
Revises: e3b5d7f9a1c4
"""
import sqlalchemy as sa
from alembic import op

revision = 'f6c8e0a2b4d7'
down_revision = 'e3b5d7f9a1c4'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('repairs', sa.Column('sheet_seq', sa.Integer(), nullable=True))
    op.add_column('repairs', sa.Column('sheet_row', sa.JSON(), nullable=True))
    op.execute('UPDATE repairs r JOIN (SELECT id, ROW_NUMBER() OVER (PARTITION BY import_batch_id ORDER BY id) AS n '
               'FROM repairs WHERE import_batch_id IS NOT NULL) x ON x.id = r.id SET r.sheet_seq = x.n')
    op.create_index('uq_repairs_batch_seq', 'repairs', ['import_batch_id', 'sheet_seq'], unique=True)


def downgrade():
    op.drop_index('uq_repairs_batch_seq', table_name='repairs')
    op.drop_column('repairs', 'sheet_row')
    op.drop_column('repairs', 'sheet_seq')
