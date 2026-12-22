"""ข้อมูลรายงานการซ่อมรายเครื่อง (case_report) · ประกันงานหน้าจอแยกจากงานซ่อมอื่น (screen_warranty_days)

Revision ID: e3b5d7f9a1c4
Revises: d1a7c3e8b5f2
"""
import sqlalchemy as sa
from alembic import op

revision = 'e3b5d7f9a1c4'
down_revision = 'd1a7c3e8b5f2'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('repairs', sa.Column('case_report', sa.JSON(), nullable=True))
    # ว่าง = ใช้จำนวนวันเดียวกับงานซ่อมอื่น (warranty_days)
    op.add_column('customers', sa.Column('screen_warranty_days', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('customers', 'screen_warranty_days')
    op.drop_column('repairs', 'case_report')
