"""ค่าแรงช่าง: อัตราต่อช่าง × รายการซ่อม (closer_wages) + ค่าแรงของงานที่ปิดแล้ว (repair_wages)

งานที่ปิดไปก่อนหน้านี้และมีคนปิดงาน: สร้างแถวค่าแรงว่าง → ตั้งอัตราครั้งแรกแล้วระบบเติมให้

Revision ID: b7e2f1a5d9c4
Revises: a6d1e9f4c8b3
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = 'b7e2f1a5d9c4'
down_revision = 'a6d1e9f4c8b3'
branch_labels = None
depends_on = None


def _times():
    return (sa.Column('created_at', mysql.DATETIME(fsp=6), nullable=False),
            sa.Column('updated_at', mysql.DATETIME(fsp=6), nullable=False))


def upgrade():
    op.create_table(
        'closer_wages',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('closer_id', sa.BigInteger(), nullable=False),
        sa.Column('fault_type_id', sa.BigInteger(), nullable=False),
        sa.Column('amount', sa.Numeric(12, 2), nullable=False),
        sa.Column('updated_by_id', sa.BigInteger(), nullable=True),
        *_times(),
        sa.ForeignKeyConstraint(['closer_id'], ['closers.id'], name=op.f('fk_closer_wages_closer_id_closers')),
        sa.ForeignKeyConstraint(['fault_type_id'], ['fault_types.id'],
                                name=op.f('fk_closer_wages_fault_type_id_fault_types')),
        sa.ForeignKeyConstraint(['updated_by_id'], ['users.id'], name=op.f('fk_closer_wages_updated_by_id_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_closer_wages')),
        sa.UniqueConstraint('closer_id', 'fault_type_id', name=op.f('uq_closer_wages_closer_id_fault_type_id')),
    )
    op.create_index(op.f('ix_closer_wages_fault_type_id'), 'closer_wages', ['fault_type_id'])
    op.create_table(
        'repair_wages',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('repair_id', sa.BigInteger(), nullable=False),
        sa.Column('closer_id', sa.BigInteger(), nullable=False),
        sa.Column('fault_type_id', sa.BigInteger(), nullable=True),
        sa.Column('description', sa.String(255), nullable=False),
        sa.Column('amount', sa.Numeric(12, 2), nullable=True),
        *_times(),
        sa.ForeignKeyConstraint(['repair_id'], ['repairs.id'], name=op.f('fk_repair_wages_repair_id_repairs'),
                                ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['closer_id'], ['closers.id'], name=op.f('fk_repair_wages_closer_id_closers')),
        sa.ForeignKeyConstraint(['fault_type_id'], ['fault_types.id'],
                                name=op.f('fk_repair_wages_fault_type_id_fault_types')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_repair_wages')),
    )
    for col in ('repair_id', 'closer_id', 'fault_type_id'):
        op.create_index(op.f(f'ix_repair_wages_{col}'), 'repair_wages', [col])
    op.execute("""
        INSERT INTO repair_wages (repair_id, closer_id, fault_type_id, description, created_at, updated_at)
        SELECT r.id, r.closer_id, i.fault_type_id, COALESCE(i.description, LEFT(r.problem_description, 255)),
               r.closed_at, r.closed_at
        FROM repairs r JOIN repair_statuses s ON s.id = r.status_id LEFT JOIN repair_items i ON i.repair_id = r.id
        WHERE r.closer_id IS NOT NULL AND r.closed_at IS NOT NULL AND s.is_closed = 1 AND s.code <> 'CLOSED_FAIL'
        ORDER BY r.id, i.sort_order, i.id""")


def downgrade():
    op.drop_table('repair_wages')
    op.drop_table('closer_wages')
