"""บริษัทผู้ออกเอกสาร (issuer_companies) — หัวบิล / ใบสรุป หลายบริษัท + โลโก้ใน storage

Revision ID: a6d2f8c4e1b7
Revises: f4a8c2e6b1d3
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'a6d2f8c4e1b7'
down_revision = 'f4a8c2e6b1d3'
branch_labels = None
depends_on = None

DEFAULT = {
    "name": "บริษัท เน็กซ์เจน เอ็กซ์เพิร์ต จำกัด",
    "address": "25/3 หมู่ 4 ตำบลบางแม่นาง อำเภอบางใหญ่ จังหวัดนนทบุรี 11140",
    "phone": "082-2189806",
}


def upgrade():
    table = op.create_table(
        'issuer_companies',
        sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('address', sa.String(length=500), nullable=True),
        sa.Column('phone', sa.String(length=50), nullable=True),
        sa.Column('tax_id', sa.String(length=13), nullable=True),
        sa.Column('logo_key', sa.String(length=255), nullable=True),
        sa.Column('is_default', sa.Boolean(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('created_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.Column('updated_at', mysql.DATETIME(fsp=6), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_issuer_companies'),
        sa.UniqueConstraint('name', name='uq_issuer_companies_name'),
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    op.bulk_insert(table, [dict(DEFAULT, tax_id=None, logo_key=None, is_default=True, is_active=True,
                                sort_order=0, created_at=now, updated_at=now)])


def downgrade():
    op.drop_table('issuer_companies')
