"""อายุ log ของงานซ่อม — เก็บย้อนหลัง 6 เดือนหลังซ่อมสำเร็จ (ช่วงรับประกันหลังการซ่อม) แล้วลบถาวร

- นับจาก repairs.is_updated (อัปเดตล่าสุดของงาน) เฉพาะงานที่สถานะ "ซ่อมสำเร็จ" (CLOSED_PASS)
  มีการแก้ไข / เพิ่มหมายเหตุ / รูปหลังปิดงาน (เช่น ส่งเคลม) → นับใหม่
- งานที่ยังไม่ปิด หรือซ่อมไม่สำเร็จ → ไม่ลบ
- ลบ: ประวัติสถานะ + ประวัติการเปลี่ยนแปลงของงานนั้น · ไม่ลบ: ตัวงาน ราคา หมายเหตุ รูป ล็อต
- trigger ในฐานข้อมูลตรวจเงื่อนไขเดียวกันซ้ำ: ลบ log อื่น หรือลบก่อนครบ 6 เดือนไม่ได้แม้สั่ง SQL ตรง
- ทำงานเองวันละครั้ง (คำขอแรกของวัน รวม health check) หรือ `flask logs purge`
"""
from __future__ import annotations

import calendar
import logging
from datetime import date, datetime

from flask import Flask, request
from sqlalchemy import and_, delete, exists, func, or_, select, text

from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.timeutil import to_local, utcnow
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.master_data.models import RepairStatus
from app.modules.repairs.models import Repair, RepairStatusHistory

KEEP_MONTHS = 6  # เปลี่ยนค่านี้ต้องแก้ trigger ใน migration ด้วย
SUCCESS = "CLOSED_PASS"
BATCH = 200  # งานต่อรอบ — ไม่ให้คำขอที่บังเอิญเป็นตัวรันรอนาน

log = logging.getLogger(__name__)


def expires_at(repair: Repair) -> datetime | None:
    """log ของงานนี้เก็บถึงเมื่อไร (None = ยังไม่เริ่มนับ: ไม่ใช่งานที่ซ่อมสำเร็จ)"""
    if repair.status.code != SUCCESS:
        return None
    d = repair.is_updated
    year, month = divmod(d.year * 12 + d.month - 1 + KEEP_MONTHS, 12)
    return d.replace(year=year, month=month + 1, day=min(d.day, calendar.monthrange(year, month + 1)[1]))


def _due_stmt():
    has_log = or_(
        exists().where(RepairStatusHistory.repair_id == Repair.id),
        exists().where(AuditLog.entity_type.in_(("repair", "repair_attachment")),
                       # CONCAT(เลข) แทน CAST: ใช้ collation ของคอลัมน์ ไม่ชนเมื่อฐานข้อมูลไม่ใช่ collation ตั้งต้นของการเชื่อมต่อ
                       # (เช่น MariaDB ของ Render ฟรีที่ตั้ง utf8mb4_unicode_ci) และยังใช้ index ของ entity_id ได้
                       AuditLog.entity_id == func.concat(Repair.id)))
    return (select(Repair.id, Repair.repair_code).join(RepairStatus, RepairStatus.id == Repair.status_id)
            .where(RepairStatus.code == SUCCESS,
                   Repair.is_updated < func.date_sub(func.utc_timestamp(text("6")), text(f"INTERVAL {KEEP_MONTHS} MONTH")),
                   has_log)
            .order_by(Repair.id))


def due_count() -> int:
    return db.session.execute(select(func.count()).select_from(_due_stmt().order_by(None).subquery())).scalar() or 0


def purge(limit: int = BATCH) -> tuple[int, int]:
    """ลบ log ของงานที่พ้นกำหนด → (จำนวนงาน, จำนวน log ที่ลบ) — บันทึกไว้ 1 รายการว่าลบของงานไหนบ้าง"""
    with transaction():
        rows = db.session.execute(_due_stmt().limit(limit).with_for_update(of=Repair, skip_locked=True)).all()
        if not rows:
            return 0, 0
        ids = [r.id for r in rows]
        keys = [str(i) for i in ids]
        n = db.session.execute(delete(RepairStatusHistory).where(RepairStatusHistory.repair_id.in_(ids))
                               .execution_options(synchronize_session=False)).rowcount
        # ลบรูป: log เก่าเก็บ entity_id เป็นเลขรูป เลขงานอยู่ใน before_data
        attachment_of = func.coalesce(func.json_unquote(func.json_extract(AuditLog.before_data, "$.repair_id")),
                                      AuditLog.entity_id)
        n += db.session.execute(delete(AuditLog).where(or_(
            and_(AuditLog.entity_type == "repair", AuditLog.entity_id.in_(keys)),
            and_(AuditLog.entity_type == "repair_attachment", attachment_of.in_(keys)),
        )).execution_options(synchronize_session=False)).rowcount
        # ระบบเป็นคนลบ ไม่ใช่ผู้ใช้ที่บังเอิญเปิดหน้าแรกของวัน → ไม่ผ่าน audit.log()
        db.session.add(AuditLog(
            action=AuditAction.DELETE, entity_type="repair_log", after_data={"repairs": [r.repair_code for r in rows]},
            summary=f"ลบ log อัตโนมัติ {len(rows)} งาน ({n} รายการ) ที่พ้น {KEEP_MONTHS} เดือนหลังซ่อมสำเร็จ"))
    return len(rows), n


def init_log_retention(app: Flask) -> None:
    """ลบ log ที่พ้นกำหนดวันละครั้งต่อ worker (งานค้างเกิน BATCH → คำขอถัดไปทำต่อ)"""
    if not app.config.get("LOG_PURGE_AUTO", True):
        return
    state: dict[str, date | None] = {"done": None}

    @app.before_request
    def _purge_daily():
        today = to_local(utcnow()).date()
        if state["done"] == today or request.endpoint == "static":
            return
        state["done"] = today
        try:
            jobs, _ = purge()
            if jobs == BATCH:
                state["done"] = None
        except Exception:  # ลบ log ไม่สำเร็จต้องไม่ทำให้หน้าเว็บใช้ไม่ได้
            db.session.rollback()
            log.exception("ลบ log ที่พ้นกำหนดไม่สำเร็จ")
