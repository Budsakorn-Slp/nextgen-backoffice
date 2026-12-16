"""ใบราคาแยกตามบริษัท: model_fault_prices.customer_id

ราคาเดิม (ใบราคาเดียว) ถูกคัดลอกให้ทุกบริษัท (ลูกค้านิติบุคคล) เป็นจุดเริ่มต้น แล้วแก้ราคาของแต่ละบริษัทแยกกันได้

Revision ID: e7c4a2f9b1d3
Revises: a7e3c9d1f5b2
"""
from alembic import op
import sqlalchemy as sa

revision = 'e7c4a2f9b1d3'
down_revision = 'a7e3c9d1f5b2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('model_fault_prices') as b:
        b.add_column(sa.Column('customer_id', sa.BigInteger(), nullable=True))
        # FK ของ model_id เคยใช้ unique (model_id, fault_type_id) เป็น index → สร้าง index ของมันเองก่อนลบ unique เดิม
        b.create_index('ix_model_fault_prices_model_id', ['model_id'], unique=False)
        b.drop_constraint('uq_model_fault_prices_model_id_fault_type_id', type_='unique')

    # ราคาเดิม → ทุกบริษัท
    op.execute("""
        INSERT INTO model_fault_prices (customer_id, model_id, fault_type_id, price, updated_by_id, created_at, updated_at)
        SELECT c.id, p.model_id, p.fault_type_id, p.price, p.updated_by_id, p.created_at, p.updated_at
        FROM model_fault_prices p CROSS JOIN customers c
        WHERE p.customer_id IS NULL AND c.customer_type = 'CORPORATE'
    """)
    op.execute("DELETE FROM model_fault_prices WHERE customer_id IS NULL")

    with op.batch_alter_table('model_fault_prices') as b:
        b.alter_column('customer_id', existing_type=sa.BigInteger(), nullable=False)
        b.create_foreign_key('fk_model_fault_prices_customer_id_customers', 'customers', ['customer_id'], ['id'])
        b.create_unique_constraint('uq_model_fault_prices_customer_id_model_id_fault_type_id',
                                   ['customer_id', 'model_id', 'fault_type_id'])


def downgrade():
    # เก็บราคาของบริษัทแรก (id น้อยสุด) ไว้เป็นใบราคาเดียว
    op.execute("""
        DELETE p FROM model_fault_prices p
        JOIN (SELECT model_id, fault_type_id, MIN(customer_id) AS keep FROM model_fault_prices
              GROUP BY model_id, fault_type_id) k
          ON k.model_id = p.model_id AND k.fault_type_id = p.fault_type_id
        WHERE p.customer_id <> k.keep
    """)
    with op.batch_alter_table('model_fault_prices') as b:
        b.drop_constraint('fk_model_fault_prices_customer_id_customers', type_='foreignkey')
        b.drop_constraint('uq_model_fault_prices_customer_id_model_id_fault_type_id', type_='unique')
        b.create_unique_constraint('uq_model_fault_prices_model_id_fault_type_id', ['model_id', 'fault_type_id'])
        b.drop_index('ix_model_fault_prices_model_id')
        b.drop_column('customer_id')
