from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models.base import TimestampMixin
from app.extensions import db


class Brand(TimestampMixin, db.Model):
    __tablename__ = "brands"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class DeviceModel(TimestampMixin, db.Model):
    __tablename__ = "device_models"
    __table_args__ = (UniqueConstraint("brand_id", "name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    brand_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("brands.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    brand: Mapped[Brand] = relationship(lazy="joined")


class RepairShop(TimestampMixin, db.Model):
    """ร้าน/ศูนย์ที่รับซ่อม (เช่น YB)"""

    __tablename__ = "repair_shops"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class FaultType(TimestampMixin, db.Model):
    """ประเภทอาการเสีย / รายการซ่อม"""

    __tablename__ = "fault_types"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)  # รหัสอ้างอิง เช่น R001
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ConditionCheck(TimestampMixin, db.Model):
    """อาการ / สภาพเครื่องที่ติ๊กตอนรับ เช่น จอแตก, ติด iCloud

    ผูกกับรายการซ่อมในใบราคา (fault_type) ได้ 1 รายการ → ติ๊กแล้วได้ราคาตามรุ่นอัตโนมัติ
    ไม่ผูก = อาการที่ไม่มีราคา (เช่น ติด iCloud)
    """

    __tablename__ = "condition_checks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    fault_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("fault_types.id", ondelete="SET NULL"))

    fault_type: Mapped["FaultType | None"] = relationship(lazy="joined")


class ModelFaultPrice(TimestampMixin, db.Model):
    """ราคาซ่อมของบริษัท × รุ่น × อาการ (แต่ละบริษัทมีใบราคาของตัวเอง — งานซ่อมเก็บ snapshot แยก)"""

    __tablename__ = "model_fault_prices"
    __table_args__ = (UniqueConstraint("customer_id", "model_id", "fault_type_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"), nullable=False)
    model_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("device_models.id"), nullable=False, index=True)
    fault_type_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fault_types.id"), nullable=False, index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class RepairStatus(TimestampMixin, db.Model):
    """สถานะงานซ่อม — เปิด/ปิดใช้งานได้ ยกเว้นสถานะเริ่มต้น (รหัสของสถานะระบบถูกอ้างในโค้ด ห้ามเปลี่ยน)"""

    __tablename__ = "repair_statuses"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    color: Mapped[str] = mapped_column(String(20), nullable=False, default="secondary")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_initial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)



class QcPerson(TimestampMixin, db.Model):
    """รายชื่อคนรับงาน / QC (ไม่ต้องมีบัญชีเข้าระบบ) เลือกตอนรับเครื่อง"""

    __tablename__ = "qc_people"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Closer(TimestampMixin, db.Model):
    """รายชื่อคนปิดงาน (ไม่ต้องมีบัญชีเข้าระบบ) เลือกตอนปิดงานซ่อม"""

    __tablename__ = "closers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
