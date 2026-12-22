from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models.base import TimestampMixin
from app.extensions import db


class Customer(TimestampMixin, db.Model):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    customer_type: Mapped[str] = mapped_column(String(20), nullable=False, default="INDIVIDUAL")
    full_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(30))  # บริษัทไม่บังคับ
    phone_normalized: Mapped[str | None] = mapped_column(String(20), index=True)
    alt_phone: Mapped[str | None] = mapped_column(String(30))
    alt_phone_normalized: Mapped[str | None] = mapped_column(String(20), index=True)
    email: Mapped[str | None] = mapped_column(String(255))
    line_id: Mapped[str | None] = mapped_column(String(100))
    tax_id: Mapped[str | None] = mapped_column(String(13), index=True)
    branch_code: Mapped[str | None] = mapped_column(String(5))
    address: Mapped[str | None] = mapped_column(String(500))
    subdistrict: Mapped[str | None] = mapped_column(String(100))
    district: Mapped[str | None] = mapped_column(String(100))
    province: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(Text)
    return_full_lot: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")  # ต้องส่งคืนครบล็อต
    warranty_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90, server_default="90")  # ประกันงานซ่อมนับจากวันส่งคืน
    screen_warranty_days: Mapped[int | None] = mapped_column(Integer)  # ประกันงานหน้าจอ (ว่าง = เท่างานซ่อมอื่น)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))

    @property
    def is_corporate(self) -> bool:
        return self.customer_type == "CORPORATE"
