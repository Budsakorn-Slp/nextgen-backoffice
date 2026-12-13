"""phase4: index repairs.closed_at (สรุปงานปิดตามช่วงเวลา)

Revision ID: c3d1e7a90b42
Revises: 197d48eaf589
Create Date: 2026-12-13
"""
from alembic import op

revision = "c3d1e7a90b42"
down_revision = "197d48eaf589"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_repairs_closed_at", "repairs", ["closed_at"], unique=False)


def downgrade():
    op.drop_index("ix_repairs_closed_at", table_name="repairs")
