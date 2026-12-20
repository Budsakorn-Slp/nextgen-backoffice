"""ค่าแรงช่าง: อัตราต่อช่าง × รายการซ่อม และค่าแรงของงานที่ปิดแล้ว (ล็อกตัวเลข ณ วันปิดงาน)"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models.base import TimestampMixin
from app.extensions import db
from app.modules.master_data.models import Closer, FaultType


class CloserWage(TimestampMixin, db.Model):
    """อัตราค่าแรง (บาทต่อครั้ง) ของช่างแต่ละคนสำหรับรายการซ่อมหนึ่ง — ช่าง = รายชื่อคนปิดงาน"""

    __tablename__ = "closer_wages"
    __table_args__ = (UniqueConstraint("closer_id", "fault_type_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    closer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("closers.id"), nullable=False)
    fault_type_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fault_types.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class RepairWage(TimestampMixin, db.Model):
    """ค่าแรงของงานที่ปิดแล้ว 1 แถวต่อรายการซ่อม — amount ว่าง = ยังไม่ได้ตั้งค่าแรง"""

    __tablename__ = "repair_wages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id", ondelete="CASCADE"), nullable=False,
                                           index=True)
    closer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("closers.id"), nullable=False, index=True)
    fault_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("fault_types.id"), index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    closer: Mapped[Closer] = relationship(lazy="joined")
    fault_type: Mapped[FaultType | None] = relationship(lazy="joined")
