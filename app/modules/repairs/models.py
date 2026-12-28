from __future__ import annotations

import re

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Boolean, Date, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models.base import TimestampMixin, UtcDateTime
from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.devices.models import Device
from app.modules.master_data.models import Closer, FaultType, QcPerson, RepairShop, RepairStatus
from app.modules.users.models import User


class Repair(TimestampMixin, db.Model):
    __tablename__ = "repairs"
    __table_args__ = (
        Index("ix_repairs_status_received", "status_id", "received_at"),
        Index("ix_repairs_technician_status", "technician_id", "status_id"),
        Index("ix_repairs_shop_status", "repair_shop_id", "status_id"),
        Index("ix_repairs_closed_at", "closed_at"),
        Index("ix_repairs_active_received", "is_active", "received_at"),  # รายการงานซ่อม (ล่าสุดก่อน)
        Index("ix_repairs_active_status", "is_active", "status_id"),  # ตัวเลขบนแท็บสถานะ
        Index("ix_repairs_created_at", "created_at"),  # ประวัติการรับเครื่องรายวัน
        Index("ix_repairs_status_is_updated", "status_id", "is_updated"),  # หา log ที่พ้นกำหนดเก็บ
        Index("ix_repairs_active_returned", "is_active", "returned_at"),  # เครื่องที่ยังไม่ส่งคืนบริษัท
        Index("uq_repairs_batch_seq", "import_batch_id", "sheet_seq", unique=True),  # ล็อต + ลำดับเครื่อง
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, index=True)
    # ลูกค้า ณ วันรับเครื่อง (ย้ายเจ้าของเครื่องภายหลังไม่กระทบประวัติ)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"), nullable=False, index=True)
    device_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("devices.id"), nullable=False, index=True)
    problem_description: Mapped[str] = mapped_column(Text, nullable=False)
    accessories: Mapped[str | None] = mapped_column(String(500))
    condition_note: Mapped[str | None] = mapped_column(Text)
    battery_health: Mapped[int | None] = mapped_column(SmallInteger)  # SOH % ตอนรับเครื่อง
    due_date: Mapped[date | None] = mapped_column(Date)  # กำหนดส่งที่ตั้งเอง (ว่าง = ไม่กำหนด)
    parts_origin: Mapped[str | None] = mapped_column(String(3))  # ORI = อะไหล่แท้เดิม / NON = เคยเปลี่ยน/ไม่แท้
    conditions: Mapped[list | None] = mapped_column(JSON)  # สภาพที่ตรวจพบ (ชื่อ ณ วันรับ)
    received_by_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    repair_shop_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("repair_shops.id"))
    # ช่างที่รับงานต่อ = รายชื่อเดียวกับคนปิดงาน (แท็บคนปิดงานในข้อมูลหลัก) ไม่ใช่บัญชีเข้าระบบ
    technician_id: Mapped[int | None] = mapped_column("tech_id", BigInteger, ForeignKey("closers.id"), index=True)
    technician_user_id: Mapped[int | None] = mapped_column("technician_id", BigInteger, ForeignKey("users.id"))  # แบบเดิม (เก็บไว้ดูย้อนหลัง)
    qc_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("qc_people.id"), index=True)
    status_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repair_statuses.id"), nullable=False)
    status_changed_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    closer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("closers.id"), index=True)  # คนปิดงาน (เลือกตอนปิด)
    estimated_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    actual_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    external_ref: Mapped[str | None] = mapped_column(String(100), unique=True)  # External ID จาก Google Sheets
    # ต้นฉบับที่บริษัทแจ้งตอนส่งเครื่อง {"symptom", "note"} — บันทึกครั้งเดียวตอนรับเครื่อง แก้งานทีหลังไม่เปลี่ยน
    reported: Mapped[dict | None] = mapped_column(JSON)
    case_report: Mapped[dict | None] = mapped_column(JSON)  # รายละเอียดการซ่อมที่ร้านกรอกเอง (ดู case_report.py)
    source_doc: Mapped[dict | None] = mapped_column(JSON)  # ข้อมูลที่อ่านจากเอกสารต้นทาง (แบบฟอร์มส่งมอบ PDF)
    # นำเข้ามาในชุดไหน (รับหลายเครื่องจาก Sheet / CSV) — ว่าง = รับทีละเครื่อง
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_batches.id"), index=True)
    import_batch: Mapped[ImportBatch | None] = relationship(lazy="select")
    # ลำดับเครื่องในล็อต = คอลัมน์ "ลำดับ" ในชีต (ไม่มีคอลัมน์ = ลำดับแถว) · ล็อต + ลำดับ ไม่ซ้ำ (uq_repairs_batch_seq)
    sheet_seq: Mapped[int | None] = mapped_column(Integer)
    sheet_row: Mapped[dict | None] = mapped_column(JSON)  # แถวต้นฉบับตามที่อ่านจากชีต (ไม่แก้ภายหลัง) · {} = คีย์ทีละเครื่องแล้วย้ายเข้าล็อต
    # ---- ล็อต / ส่งต่อ / ส่งคืน / เคลม (ดู stock.py, claims.py)
    lot_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("lots.id"), index=True)  # ล็อตรับเข้าล่าสุด
    returned_at: Mapped[datetime | None] = mapped_column(UtcDateTime)  # ส่งคืนบริษัทแล้ว (ว่าง = ยังอยู่กับเรา)
    partner_name: Mapped[str | None] = mapped_column(String(100))  # ร้านที่ส่งต่ออยู่ตอนนี้
    warranty_until: Mapped[date | None] = mapped_column(Date)  # ประกันงานซ่อมถึงวันที่ (ตั้งตอนส่งคืนครั้งแรก)
    claim_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")  # > 0 = ข้อมูลเดิมล็อก
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # เวลาอัปเดตล่าสุดของงาน (ข้อมูล สถานะ ราคา หมายเหตุ รูป) — ใช้นับอายุ log 6 เดือน ดู log_retention.py
    is_updated: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow, onupdate=utcnow)
    created_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    # ลบแบบซ่อน (soft delete): is_active=false = ลบแล้ว ไม่แสดงในรายการและผลค้นหา กู้คืนไม่ได้
    # รับเครื่องเดิมใหม่ = เปิดงานใหม่ ไม่นับว่าซ้ำ · deleted_* เก็บว่าใครลบ เมื่อไร
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, index=True)
    deleted_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    deleted_ref: Mapped[str | None] = mapped_column(String(100), index=True)  # external_ref เดิมก่อนลบ

    customer: Mapped[Customer] = relationship(lazy="joined")
    device: Mapped[Device] = relationship(lazy="joined")
    status: Mapped[RepairStatus] = relationship(lazy="joined")
    repair_shop: Mapped[RepairShop | None] = relationship(lazy="joined")
    technician: Mapped[Closer | None] = relationship(foreign_keys=[technician_id], lazy="joined")
    qc: Mapped[QcPerson | None] = relationship(lazy="joined")
    closer: Mapped[Closer | None] = relationship(foreign_keys=[closer_id], lazy="select")
    received_by: Mapped[User] = relationship(foreign_keys=[received_by_id], lazy="select")
    updated_by: Mapped[User | None] = relationship(foreign_keys=[updated_by_id], lazy="select")
    deleted_by: Mapped[User | None] = relationship(foreign_keys=[deleted_by_id], lazy="select")
    items: Mapped[list[RepairItem]] = relationship(
        cascade="all, delete-orphan", order_by="RepairItem.sort_order", lazy="selectin"
    )
    lot: Mapped[Lot | None] = relationship(lazy="select")
    claims: Mapped[list[RepairClaim]] = relationship(
        foreign_keys="RepairClaim.repair_id", order_by="RepairClaim.round_no", lazy="select", viewonly=True)

    @property
    def open_claim(self) -> RepairClaim | None:
        """รอบเคลมที่กำลังทำอยู่"""
        return next((c for c in self.claims if not c.outcome), None) if self.claim_count else None

    @property
    def old_claim(self) -> dict | None:
        """นำเข้าแบบเคลมแต่ไม่มีงานเดิมในระบบ → ข้อมูลงานครั้งก่อนที่บริษัทแจ้ง {lot, date, symptom} (date เป็น date)"""
        info = (self.reported or {}).get("claim")
        if info is None:
            return None
        try:
            day = date.fromisoformat(info["date"]) if info.get("date") else None
        except ValueError:
            day = None
        return {**info, "date": day}

    @property
    def doc_date(self) -> str | None:
        """วันที่ที่อ่านได้จากเอกสาร (PDF: วันที่ส่งมอบ) หรือหัวชีตของล็อตที่นำเข้า — ตามที่เขียนในต้นฉบับ"""
        if self.source_doc:
            return (self.source_doc.get("fields") or {}).get("handover_date") or None
        return None

    @property
    def found_symptom(self) -> str:
        """อาการ "ที่พบ" (ร้านกรอกเอง) — รายการซ่อม หรืออาการที่แก้แล้ว · ยังเป็นอาการจากต้นทางเฉย ๆ = ยังไม่กรอก → ""
        (นำเข้าจากชีต: problem_description เริ่มต้นเท่ากับอาการต้นทาง จึงไม่นับว่ากรอกแล้ว)"""
        found = ", ".join(i.description for i in self.items if i.description)
        if found:
            return found
        own = (self.problem_description or "").strip()
        src = str((self.reported or {}).get("symptom") or "").strip()
        return "" if own == src else own

    @property
    def lot_tag(self) -> tuple[str, str, int | None, ImportBatch] | None:
        """ป้าย ล็อต · วันที่ · ลำดับ → (ชื่อล็อตแบบสั้น, วันที่ของล็อต, ลำดับในชีต, ล็อต) — รับทีละเครื่อง = None"""
        b = self.import_batch
        if b is None:
            return None
        name, day = b.short_name
        return name, day, self.sheet_seq, b

    @property
    def lot_text(self) -> str:
        """ล็อต · วันที่ · ลำดับ เป็นข้อความเดียว (ใบปะหน้ากล่อง / PDF / รายงาน) — รับทีละเครื่อง = """""
        t = self.lot_tag
        if not t:
            return ""
        return " · ".join(x for x in (t[0], t[1], f"ลำดับ {t[2]}" if t[2] else "") if x)

    @property
    def intake_channel(self) -> str:
        if self.source_doc:
            return "PDF"
        return "SHEET" if self.import_batch_id and not self.added_to_lot else "FORM"

    @property
    def added_to_lot(self) -> bool:
        """คีย์ทีละเครื่อง แล้วเลือก / ย้ายเข้าล็อตเอง (ไม่ได้มาจากชีต) — ดู lot_move.py"""
        return self.import_batch_id is not None and self.sheet_row == {}

    @property
    def is_closed(self) -> bool:
        return self.status.is_closed

    @property
    def is_deleted(self) -> bool:
        return self.is_active is False

    @property
    def ref_display(self) -> str | None:
        """เลขอ้างอิงภายนอก (รวมของงานที่ลบแล้ว)"""
        return self.external_ref or self.deleted_ref


class ImportBatch(db.Model):
    """ประวัติการนำเข้าหลายเครื่อง (1 ครั้งที่กดนำเข้า = 1 ชุด = 1 ล็อตของลูกค้า)"""

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    batch_code: Mapped[str | None] = mapped_column(String(30), unique=True)  # IMP691215-0001
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # PASTE / CSV / GSHEET
    source_name: Mapped[str | None] = mapped_column(String(255))  # ชื่อไฟล์ CSV หรือรหัสชีต (ไม่เก็บลิงก์เต็ม)
    sheet_title: Mapped[str | None] = mapped_column(String(255))  # บรรทัดเหนือหัวตาราง ตามที่เขียนในชีต เช่น "ส่งซ่อมYB ล็อต 70 26/11/69"
    lot_ref: Mapped[str | None] = mapped_column(String(100), index=True)  # ชื่อ/เลขล็อตของลูกค้า (ผู้นำเข้ายืนยัน/แก้ได้) ไว้สืบกลับ
    # ล็อตเดียวกันของลูกค้าที่นำเข้าหลายรอบ (เช่น ล็อต 70 มา 20 เครื่อง อีกชั่วโมงมาอีก 5) → รหัสล็อต "70" + รอบที่ 1, 2, …
    # ลำดับเครื่องยังเป็นเลขตามชีตของลูกค้าเสมอ · ป้าย = ล็อต 70 · รอบ 2 | ลำดับ 3 · ค้นหา 70-2/3
    lot_key: Mapped[str | None] = mapped_column(String(50), index=True)
    lot_round: Mapped[int | None] = mapped_column(Integer)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    qc_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("qc_people.id"))
    default_date: Mapped[date | None] = mapped_column(Date)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # แถวในข้อมูลทั้งหมด
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # ข้ามตอนตรวจ + พังตอนบันทึก
    failed_rows: Mapped[list | None] = mapped_column(JSON)  # [[บรรทัด, ข้อความ], ...]
    created_by_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)

    customer: Mapped[Customer | None] = relationship(lazy="joined")

    @property
    def short_name(self) -> tuple[str, str]:
        """ชื่อล็อตแบบสั้นสำหรับป้าย → ("ล็อต 70", "26/11/69")
        ตัดคำนำหน้าในหัวชีต เช่น "ส่งซ่อมYB ล็อต 70 26/11/69" · วันที่: จากชื่อ / หัวชีต ไม่มีก็ใช้วันที่รับของล็อต"""
        ref = (self.lot_ref or "").strip()
        text = f"{ref} {self.sheet_title or ''}"
        m = _LOT_NO.search(ref or self.sheet_title or "")  # ชื่อที่ผู้นำเข้าแก้เองมาก่อนหัวชีต
        if m:
            name = f"ล็อต {m.group(1)}"
        elif ref.isdigit():
            name = f"ล็อต {ref}"
        else:
            name = ref or self.batch_code or f"#{self.id}"
        if self.lot_round and self.lot_round > 1:
            name += f" · รอบ {self.lot_round}"
        d = _LOT_DATE.search(text)
        if d:
            day = d.group(1)
        elif self.default_date:
            day = f"{self.default_date.day:02d}/{self.default_date.month:02d}/{(self.default_date.year + 543) % 100:02d}"
        else:
            day = ""
        return name, day


_LOT_NO = re.compile(r"(?:ล็อต|lot)\s*([0-9A-Za-z][0-9A-Za-z\-]*)", re.I)
def lot_key_of(lot_ref: str | None, sheet_title: str | None) -> str | None:
    """รหัสล็อตไว้นับรอบ: "ส่งซ่อมYB ล็อต 70 26/11/69" / "70" / "Lot 70" → "70" (ตัวพิมพ์เล็ก)"""
    ref = (lot_ref or "").strip()
    m = _LOT_NO.search(ref or sheet_title or "")
    if m:
        return m.group(1).lower()[:50]
    return ref.lower()[:50] or None


_LOT_DATE = re.compile(r"(?<![0-9/])(\d{1,2}/\d{1,2}/\d{2,4})(?![0-9/])")


# เรียงตามล็อตที่นำเข้า แล้วตามลำดับแถวในชีต (เครื่องที่รับทีละเครื่องไม่มีล็อต → ตามเลขงาน)
LOT_ORDER = (Repair.import_batch_id, Repair.sheet_seq, Repair.id)


class RepairItem(db.Model):
    """อาการ/รายการซ่อม — ราคาเป็น snapshot ณ ตอนบันทึก"""

    __tablename__ = "repair_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id", ondelete="CASCADE"), nullable=False,
                                           index=True)
    fault_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("fault_types.id"))
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    fault_type: Mapped[FaultType | None] = relationship(lazy="joined")


class RepairStatusHistory(db.Model):
    """ประวัติเปลี่ยนสถานะ (append-only ที่ระดับฐานข้อมูล)"""

    __tablename__ = "repair_status_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id"), nullable=False, index=True)
    from_status_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("repair_statuses.id"))
    to_status_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repair_statuses.id"), nullable=False)
    changed_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    changed_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)
    note: Mapped[str | None] = mapped_column(String(500))

    from_status: Mapped[RepairStatus | None] = relationship(foreign_keys=[from_status_id], lazy="joined")
    to_status: Mapped[RepairStatus] = relationship(foreign_keys=[to_status_id], lazy="joined")
    changed_by: Mapped[User | None] = relationship(lazy="joined")


class RepairNote(db.Model):
    """หมายเหตุภายใน — แก้/ลบได้ (ลบแบบซ่อน) ข้อความเดิมเก็บไว้ใน audit log"""

    __tablename__ = "repair_notes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id"), nullable=False, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    updated_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    deleted_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))

    created_by: Mapped[User | None] = relationship(lazy="joined", foreign_keys=[created_by_id])


class RepairAttachment(db.Model):
    """รูปภาพ / วิดีโอประกอบงาน — เก็บเฉพาะ storage key (bucket private) ลบแบบซ่อน"""

    __tablename__ = "repair_attachments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="PHOTO", server_default="PHOTO")  # STICKER / PHOTO / REF / VIDEO / DOC
    stage: Mapped[str] = mapped_column(String(10), nullable=False, default="WORK", server_default="INTAKE")  # INTAKE / WORK / CLOSE
    claim_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("repair_claims.id"))  # รูปของรอบเคลม
    duration_ms: Mapped[int | None] = mapped_column(Integer)  # วิดีโอเท่านั้น
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    thumb_key: Mapped[str | None] = mapped_column(String(255))
    original_name: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    uploaded_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    deleted_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))

    @property
    def is_video(self) -> bool:
        return self.kind == "VIDEO"

    @property
    def is_doc(self) -> bool:
        return self.kind == "DOC"

    uploaded_by: Mapped[User | None] = relationship(foreign_keys=[uploaded_by_id], lazy="joined")


class Lot(db.Model):
    """ล็อตรับเข้า (IN) / ส่งคืน (OUT)

    นำเข้าจากไฟล์ 1 ครั้ง = 1 ล็อต · รับทีละเครื่อง / ส่งคืน: 1 บริษัท × 1 วัน × 1 ทิศทาง = 1 ล็อต
    หน้าจอแสดง no (เลขล็อตที่ไม่ซ้ำ) · lot_code ใช้หลังบ้าน ออกเมื่อตัดล็อต (พ้นวัน → ล็อกจำนวน)
    lot_code = {YYYYMMDD}-{จำนวน}-{ลำดับล็อตของวัน 3 หลัก} เช่น 20261215-37-001
    """

    __tablename__ = "lots"
    __table_args__ = (Index("uq_lots_day_seq", "lot_date", "seq", unique=True),
                      Index("ix_lots_open", "direction", "customer_id", "lot_date", "status"))

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(String(3), nullable=False)  # IN = รับเข้า / OUT = ส่งคืน
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"), nullable=False)
    lot_date: Mapped[date] = mapped_column(Date, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)  # ลำดับล็อตของวัน (ทุกบริษัท ทุกทิศทาง)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="OPEN")  # OPEN / CLOSED
    qty: Mapped[int | None] = mapped_column(Integer)
    lot_code: Mapped[str | None] = mapped_column(String(40), unique=True)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_batches.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)

    customer: Mapped[Customer] = relationship(lazy="joined")
    import_batch: Mapped[ImportBatch | None] = relationship(lazy="joined")

    @property
    def no(self) -> str:
        """เลขล็อตที่แสดง เช่น L691220-001 (วันที่ พ.ศ. + ลำดับล็อตของวัน ไม่ซ้ำกัน)"""
        return f"L{(self.lot_date.year + 543) % 100:02d}{self.lot_date:%m%d}-{self.seq:03d}"

    @property
    def name(self) -> str | None:
        """ชื่อล็อตที่บริษัทตั้งมา (เฉพาะที่นำเข้าจากไฟล์)"""
        return self.import_batch.lot_ref if self.import_batch else None


class LotItem(db.Model):
    """เคสในล็อต — case_code = {lot_code}-{ลำดับเคส} (ความยาวตามจำนวนในล็อต อย่างน้อย 2 หลัก)

    external_key = รหัสเคสภายนอก-วันที่ (เช่น SR-2026-000158-20261214) ใช้จับคู่กับข้อมูลของพาร์ทเนอร์
    """

    __tablename__ = "lot_items"
    __table_args__ = (Index("uq_lot_items_lot_repair", "lot_id", "repair_id", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    lot_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("lots.id"), nullable=False)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id"), nullable=False, index=True)
    case_no: Mapped[int | None] = mapped_column(Integer)
    case_code: Mapped[str | None] = mapped_column(String(50), unique=True)
    external_key: Mapped[str | None] = mapped_column(String(120), index=True)
    added_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    lot: Mapped[Lot] = relationship(lazy="joined")


class RepairClaim(db.Model):
    """รอบเคลมของงาน — outcome ว่าง = กำลังเคลม (ดู claims.py)"""

    __tablename__ = "repair_claims"
    __table_args__ = (UniqueConstraint("repair_id", "round_no"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id"), nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    symptom: Mapped[str] = mapped_column(String(1000), nullable=False)  # อาการที่บริษัทแจ้งรอบนี้
    items: Mapped[list | None] = mapped_column(JSON)  # อาการที่เราตรวจพบ [{"id", "name"}] ไม่มีราคา
    note: Mapped[str | None] = mapped_column(String(500))
    in_warranty: Mapped[bool] = mapped_column(Boolean, nullable=False)  # ยังอยู่ในประกันตอนรับเคลมไหม
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("import_batches.id"))
    lot_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("lots.id"))
    opened_by_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(10))  # FIXED / REJECTED / NEW_JOB
    close_note: Mapped[str | None] = mapped_column(String(500))
    closer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("closers.id"))
    closed_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    new_repair_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("repairs.id"))  # งานใหม่เมื่อนอกเงื่อนไข

    repair: Mapped[Repair] = relationship(foreign_keys=[repair_id])
    new_repair: Mapped[Repair | None] = relationship(foreign_keys=[new_repair_id])
    closer: Mapped[Closer | None] = relationship()
    opened_by: Mapped[User] = relationship(foreign_keys=[opened_by_id])
    closed_by: Mapped[User | None] = relationship(foreign_keys=[closed_by_id])


class StockMove(db.Model):
    """การเคลื่อนไหวของเครื่อง (append-only ที่ระดับฐานข้อมูล ไม่ถูกลบตามอายุ log)"""

    __tablename__ = "stock_moves"
    __table_args__ = (Index("ix_stock_moves_kind", "kind", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    repair_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("repairs.id"), nullable=False, index=True)
    lot_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("lots.id"), index=True)
    kind: Mapped[str] = mapped_column(String(15), nullable=False)  # ดู stock.KINDS
    doc_code: Mapped[str | None] = mapped_column(String(20), index=True)  # เลขใบส่งต่อ / ใบส่งคืน
    partner_name: Mapped[str | None] = mapped_column(String(100))
    note: Mapped[str | None] = mapped_column(String(500))
    actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    repair: Mapped[Repair] = relationship(lazy="joined")
    lot: Mapped[Lot | None] = relationship(lazy="select")
    actor: Mapped[User | None] = relationship(lazy="joined")


class ShareLink(db.Model):
    """ลิงก์ใบตรวจรับเครื่องที่ส่งให้บริษัทเปิดดูโดยไม่ต้องเข้าสู่ระบบ (อ่านอย่างเดียว หมดอายุ / ยกเลิกได้)"""

    __tablename__ = "share_links"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    nonce: Mapped[str] = mapped_column(String(32), nullable=False)  # ใช้คู่กับลายเซ็นใน URL
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"), nullable=False, index=True)
    repair_ids: Mapped[list] = mapped_column(JSON, nullable=False)  # เห็นเฉพาะงานเหล่านี้
    title: Mapped[str | None] = mapped_column(String(100))  # ชื่อล็อตของบริษัท
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_viewed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_by_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)

    customer: Mapped[Customer] = relationship(lazy="joined")
