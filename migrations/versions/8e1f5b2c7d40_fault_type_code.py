"""fault_types.code: รหัสอ้างอิงรายการซ่อมในใบราคา (R001, R002, …)

Revision ID: 8e1f5b2c7d40
Revises: 7d2e4c1a9f30
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = '8e1f5b2c7d40'
down_revision = '7d2e4c1a9f30'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('fault_types') as batch_op:
        batch_op.add_column(sa.Column('code', sa.String(length=20), nullable=True))

    # ออกรหัสให้รายการเดิมตามลำดับในใบราคา
    conn = op.get_bind()
    ids = conn.execute(sa.text("SELECT id FROM fault_types ORDER BY sort_order, id")).scalars().all()
    for i, fault_id in enumerate(ids, start=1):
        conn.execute(sa.text("UPDATE fault_types SET code = :c WHERE id = :i"), {"c": f"R{i:03d}", "i": fault_id})

    with op.batch_alter_table('fault_types') as batch_op:
        batch_op.alter_column('code', existing_type=sa.String(length=20), nullable=False)
        batch_op.create_unique_constraint(batch_op.f('uq_fault_types_code'), ['code'])


def downgrade():
    with op.batch_alter_table('fault_types') as batch_op:
        batch_op.drop_constraint(batch_op.f('uq_fault_types_code'), type_='unique')
        batch_op.drop_column('code')
