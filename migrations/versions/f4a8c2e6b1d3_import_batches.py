"""ชุดการนำเข้าหลายเครื่อง (import_batches) + repairs.import_batch_id

Revision ID: f4a8c2e6b1d3
Revises: e1b9c3d7a2f6
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'f4a8c2e6b1d3'
down_revision = 'e1b9c3d7a2f6'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'import_batches',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('batch_code', sa.String(length=30), nullable=True),
        sa.Column('source', sa.String(length=10), nullable=False),
        sa.Column('source_name', sa.String(length=255), nullable=True),
        sa.Column('customer_id', sa.BigInteger(), nullable=True),
        sa.Column('qc_id', sa.BigInteger(), nullable=True),
        sa.Column('default_date', sa.Date(), nullable=True),
        sa.Column('total_rows', sa.Integer(), nullable=False),
        sa.Column('created_count', sa.Integer(), nullable=False),
        sa.Column('failed_count', sa.Integer(), nullable=False),
        sa.Column('failed_rows', sa.JSON(), nullable=True),
        sa.Column('created_by_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.Column('finished_at', mysql.DATETIME(fsp=6), nullable=True),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], name='fk_import_batches_created_by_id_users'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name='fk_import_batches_customer_id_customers'),
        sa.ForeignKeyConstraint(['qc_id'], ['qc_people.id'], name='fk_import_batches_qc_id_qc_people'),
        sa.PrimaryKeyConstraint('id', name='pk_import_batches'),
        sa.UniqueConstraint('batch_code', name='uq_import_batches_batch_code'),
    )
    with op.batch_alter_table('repairs', schema=None) as b:
        b.add_column(sa.Column('import_batch_id', sa.BigInteger(), nullable=True))
        b.create_index('ix_repairs_import_batch_id', ['import_batch_id'], unique=False)
        b.create_foreign_key('fk_repairs_import_batch_id_import_batches', 'import_batches', ['import_batch_id'], ['id'])


def downgrade():
    with op.batch_alter_table('repairs', schema=None) as b:
        b.drop_constraint('fk_repairs_import_batch_id_import_batches', type_='foreignkey')
        b.drop_index('ix_repairs_import_batch_id')
        b.drop_column('import_batch_id')
    op.drop_table('import_batches')
