from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models.base import TimestampMixin
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.master_data.models import Brand, DeviceModel


class Device(TimestampMixin, db.Model):
    """อุปกรณ์ของลูกค้า — IMEI ไม่ใช่ primary key และไม่บังคับไม่ซ้ำ"""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"), nullable=False, index=True)
    brand_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("brands.id"), nullable=False, index=True)
    model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("device_models.id"), index=True)
    model_text: Mapped[str | None] = mapped_column(String(100))
    capacity: Mapped[str | None] = mapped_column(String(20))
    model_number: Mapped[str | None] = mapped_column(String(30))  # เช่น MTP03TH/A
    color: Mapped[str | None] = mapped_column(String(50))
    imei1: Mapped[str | None] = mapped_column(String(20))
    imei2: Mapped[str | None] = mapped_column(String(20))
    serial_number: Mapped[str | None] = mapped_column(String(50))
    tag_code: Mapped[str | None] = mapped_column(String(50))  # เลขบนสติกเกอร์ / โน้ตสำหรับสแกน
    note: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))

    customer: Mapped[Customer] = relationship(lazy="joined")
    brand: Mapped[Brand] = relationship(lazy="joined")
    model: Mapped[DeviceModel | None] = relationship(lazy="joined")
    identifiers: Mapped[list[DeviceIdentifier]] = relationship(cascade="all, delete-orphan", lazy="select")

    @property
    def model_name(self) -> str:
        return self.model.name if self.model else (self.model_text or "-")

    @property
    def title(self) -> str:
        return " ".join(p for p in (self.model_name, self.capacity, self.color) if p)


class DeviceIdentifier(db.Model):
    """ดัชนีค้นหา IMEI / Serial / เลขสติกเกอร์ (ค่าที่ normalize แล้ว)"""

    __tablename__ = "device_identifiers"
    __table_args__ = (UniqueConstraint("device_id", "id_type", "value_normalized"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False)
    id_type: Mapped[str] = mapped_column(String(10), nullable=False)  # IMEI / SERIAL / TAG
    value_normalized: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
