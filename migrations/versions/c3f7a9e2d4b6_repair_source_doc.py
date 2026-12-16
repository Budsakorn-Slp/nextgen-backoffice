"""ข้อมูลจากเอกสารต้นทาง (แบบฟอร์มส่งมอบ PDF) ต่องาน — repairs.source_doc

Revision ID: c3f7a9e2d4b6
Revises: a6d2f8c4e1b7
"""
from alembic import op
import sqlalchemy as sa

revision = 'c3f7a9e2d4b6'
down_revision = 'a6d2f8c4e1b7'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('source_doc', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_column('source_doc')
