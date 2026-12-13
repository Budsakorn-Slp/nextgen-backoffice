"""ตัวออกเลขเอกสาร (running number) — ไม่ซ้ำแม้มีหลายคนบันทึกพร้อมกัน

ต้องเรียกภายใน transaction ของผู้เรียก: แถวของ sequence ถูกล็อก (FOR UPDATE)
จนกว่า transaction นั้นจะ commit/rollback ถ้า rollback เลขจะไม่ถูกใช้ (ไม่มีเลขกระโดด)
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, String, UniqueConstraint, select
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timeutil import BE_OFFSET, to_local, utcnow
from app.extensions import db


class DocumentSequence(db.Model):
    __tablename__ = "document_sequences"
    __table_args__ = (UniqueConstraint("seq_key", "period"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    seq_key: Mapped[str] = mapped_column(String(50), nullable=False)
    period: Mapped[str] = mapped_column(String(10), nullable=False)
    next_value: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)


def next_value(seq_key: str, period: str = "ALL") -> int:
    # สร้างแถวถ้ายังไม่มี (กันสร้างซ้ำพร้อมกันด้วย ON DUPLICATE KEY)
    db.session.execute(
        insert(DocumentSequence)
        .values(seq_key=seq_key, period=period, next_value=1)
        .on_duplicate_key_update(next_value=DocumentSequence.next_value)
    )
    row = db.session.execute(
        select(DocumentSequence)
        .where(DocumentSequence.seq_key == seq_key, DocumentSequence.period == period)
        .with_for_update()
    ).scalar_one()
    value = row.next_value
    row.next_value = value + 1
    db.session.flush()
    return value


def be_year(now: datetime | None = None) -> int:
    local = to_local(now or utcnow())
    return local.year + BE_OFFSET


def next_customer_code(now: datetime | None = None) -> str:
    """C69-00001 — รีเซ็ตทุกปี พ.ศ."""
    year = be_year(now)
    n = next_value("customer", str(year))
    return f"C{year % 100:02d}-{n:05d}"
