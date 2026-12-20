"""ใบตรวจรับเครื่อง: ต้นฉบับที่บริษัทแจ้ง (repairs.reported) + ลิงก์ส่งให้บริษัทดู (share_links)

งานเดิมใช้อาการที่อยู่ในระบบตอนนี้เป็นต้นฉบับ · หมายเหตุจากชีต = หมายเหตุแรกที่บันทึกพร้อมการนำเข้า

Revision ID: a6d1e9f4c8b3
Revises: f5c8d0e3b7a2
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = 'a6d1e9f4c8b3'
down_revision = 'f5c8d0e3b7a2'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('repairs', sa.Column('reported', sa.JSON(), nullable=True))
    # ไม่แตะ updated_at / is_updated (อายุ log นับจาก is_updated)
    op.execute("""
        UPDATE repairs r SET reported = JSON_OBJECT('symptom', r.problem_description, 'note',
            (SELECT n.body FROM repair_notes n WHERE r.import_batch_id IS NOT NULL AND n.repair_id = r.id
             AND n.created_at < r.created_at + INTERVAL 5 SECOND ORDER BY n.id LIMIT 1))""")
    op.create_table(
        'share_links',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('nonce', sa.String(32), nullable=False),
        sa.Column('customer_id', sa.BigInteger(), nullable=False),
        sa.Column('repair_ids', sa.JSON(), nullable=False),
        sa.Column('title', sa.String(100), nullable=True),
        sa.Column('expires_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.Column('revoked_at', mysql.DATETIME(fsp=6), nullable=True),
        sa.Column('view_count', sa.Integer(), nullable=False),
        sa.Column('last_viewed_at', mysql.DATETIME(fsp=6), nullable=True),
        sa.Column('created_by_id', sa.BigInteger(), nullable=False),
        sa.Column('created_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_share_links_customer_id_customers')),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], name=op.f('fk_share_links_created_by_id_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_share_links')),
    )
    op.create_index(op.f('ix_share_links_customer_id'), 'share_links', ['customer_id'])


def downgrade():
    op.drop_table('share_links')
    op.drop_column('repairs', 'reported')
