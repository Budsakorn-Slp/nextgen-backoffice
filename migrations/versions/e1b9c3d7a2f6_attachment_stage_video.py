"""ไฟล์แนบงานซ่อม: แยกช่วง (รับเครื่อง / ระหว่างงาน / ปิดงาน) และรองรับวิดีโอ

- repair_attachments.stage: INTAKE / WORK / CLOSE (ไฟล์เดิมนับเป็น INTAKE)
- repair_attachments.duration_ms: ความยาววิดีโอ (kind = VIDEO)

Revision ID: e1b9c3d7a2f6
Revises: d8a4f6b2c901
"""
from alembic import op
import sqlalchemy as sa

revision = 'e1b9c3d7a2f6'
down_revision = 'd8a4f6b2c901'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repair_attachments', schema=None) as b:
        b.add_column(sa.Column('stage', sa.String(length=10), nullable=False, server_default='INTAKE'))
        b.add_column(sa.Column('duration_ms', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('repair_attachments', schema=None) as b:
        b.drop_column('duration_ms')
        b.drop_column('stage')
