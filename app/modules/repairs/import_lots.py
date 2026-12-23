"""ล็อตของลูกค้าจากการนำเข้าหลายเครื่อง — 1 ครั้งที่นำเข้า = 1 ล็อต

- อ่านบรรทัดเหนือหัวตาราง (เช่น "ส่งซ่อมYB ล็อต 70 26/11/69") เก็บไว้ตามจริง และเติมเป็นชื่อล็อตให้ผู้นำเข้ายืนยัน/แก้
  (ไม่ตีความเอง: "ล็อต 70" อาจเป็นล็อตที่ 70 หรือ 70 เครื่องก็ได้)
- วันที่ในหัวชีตเติมเป็น "วันที่รับ" ให้ แก้ได้
- นำเข้าซ้ำได้ (ส่งกลับมาซ่อมรอบใหม่) แต่เตือนก่อนถ้าล็อต/ชีตเดียวกันเคยนำเข้าแล้ว
- ใช้กรองรายการงานซ่อม และเลือกทั้งล็อตในใบสรุป A4
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import and_, case, func, or_, select, update

from app.extensions import db
from app.modules.repairs import sheet_import
from app.modules.master_data.models import RepairStatus
from app.modules.repairs.models import ImportBatch, Repair, lot_key_of

MAX_REF = 100
CHOICES = 200  # ล็อตล่าสุดที่แสดงในตัวเลือก


def clean_ref(text: str | None) -> str:
    return " ".join((text or "").split())[:MAX_REF]


def sheet_title(text: str) -> str:
    """ข้อความบรรทัดเหนือหัวตาราง ("" ถ้าหัวตารางอยู่บรรทัดแรกหรือไม่มีหัวตาราง)"""
    table = sheet_import._cells(text)
    start = sheet_import._find_header(table)
    if not start:
        return ""
    lines = [" ".join(c for c in row if c) for row in table[:start]]
    return " / ".join(ln for ln in lines if ln)[:255]



def _number(text: str) -> str:
    """6.00 → 6 (Excel แปลงเลขล็อตเป็นทศนิยม)"""
    return text[: text.index(".")] if re.fullmatch(r"\d+\.0+", text) else text


def lot_fields(text: str) -> tuple[str, str]:
    """แถวเหนือหัวตารางแบบ "ชื่อ | ค่า" เช่น Lot | 6.00 | วันที่ | 07-12-69 → ("Lot 6", "07-12-69")"""
    table = sheet_import._cells(text)
    start = sheet_import._find_header(table)
    ref, day = "", ""
    for row in table[: start or 0]:
        cells = [c for c in row if c]
        for key, value in zip(cells, cells[1:]):
            if sheet_import.lot_key(value) in sheet_import.LOT_KEYS | sheet_import.LOT_DATE_KEYS:
                continue  # ช่องค่าเว้นว่าง (Lot | | วันที่ | 07-12-69) → คำถัดไปเป็นชื่อช่อง ไม่ใช่ค่า
            k = sheet_import.lot_key(key)
            if k in sheet_import.LOT_KEYS and not ref:
                ref = f"{key.strip().rstrip(':')} {_number(value)}"
            elif k in sheet_import.LOT_DATE_KEYS and not day:
                day = value
    return clean_ref(ref), day


def has_title(text: str) -> bool:
    """บรรทัดเหนือหัวตารางเป็นชื่อเอกสารจริง (ไม่ใช่แค่แถว Lot / วันที่ ของเทมเพลต) → ใช้เป็นชื่อล็อตได้"""
    table = sheet_import._cells(text)
    return any(any(row) and not sheet_import._is_lot_row(row) for row in table[: sheet_import._find_header(table) or 0])


def unused_date_notice(text: str, today: date) -> sheet_import.Notice | None:
    """วันที่ในแถว Lot ใช้ไม่ได้ (วันในอนาคต / อ่านไม่ออก) → คำเตือน ไม่ให้งานทั้งล็อตกลายเป็นรับวันนี้เงียบ ๆ"""
    day = lot_fields(text)[1]
    if not day or title_date(day, today):
        return None
    try:
        future = (sheet_import.parse_date(day) or today) > today
    except ValueError:
        future = False
    why = "เป็นวันในอนาคต" if future else "อ่านไม่ได้"
    return sheet_import.Notice("warning", f"วันที่ในแถวบนสุด \"{day}\" {why} — ยังไม่ได้ใช้ ให้เลือกในช่อง "
                                          "\"วันที่รับ (ถ้าในชีตว่าง)\" ด้านบน ถ้าเว้นว่างจะบันทึกเป็นเวลาที่นำเข้า")


def title_date(title: str, today: date) -> date | None:
    """วันที่แรกในหัวชีต (14/11/69, 07-12-69, 14/11/2569 ...) — ข้ามถ้าอ่านไม่ได้หรือเป็นวันในอนาคต"""
    for m in re.finditer(r"(?<!\d)\d{1,2}[/.\-]\d{1,2}[/.\-](?:\d{4}|\d{2})(?!\d)", title or ""):
        try:
            day = sheet_import.parse_date(m.group(0))
        except ValueError:
            continue
        if day and day <= today:
            return day
    return None


def _with_live(stmt) -> list[ImportBatch]:
    """ล็อตที่ยังมีงานใช้งานอยู่ + จำนวนเครื่องตอนนี้ (b.live) — ลบงานหมดทั้งล็อต = ล็อตไม่แสดงที่ไหนอีก"""
    live = (select(Repair.import_batch_id.label("batch_id"), func.count(Repair.id).label("n"))
            .where(Repair.is_active.is_(True), Repair.import_batch_id.is_not(None)).group_by(Repair.import_batch_id).subquery())
    rows = []
    for batch, n in db.session.execute(stmt.add_columns(live.c.n).join(live, live.c.batch_id == ImportBatch.id)).unique():
        batch.live = n
        rows.append(batch)
    return rows


def previous(lot_ref: str, sheet_id: str | None, limit: int = 5) -> list[ImportBatch]:
    """ชุดนำเข้าก่อนหน้าที่ชื่อล็อตเดียวกัน หรือมาจากชีตเดียวกัน (ไว้เตือนก่อนนำเข้าซ้ำ)"""
    conds = []
    if lot_ref:
        conds.append(ImportBatch.lot_ref == lot_ref)
    if sheet_id:
        conds.append(and_(ImportBatch.source == "GSHEET", ImportBatch.source_name == sheet_id))
    if not conds:
        return []
    return _with_live(select(ImportBatch).where(or_(*conds)).order_by(ImportBatch.created_at.desc()).limit(limit))


def tag(batch_code: str, title: str, lot_ref: str) -> None:
    """บันทึกชื่อล็อตให้ชุดที่เพิ่งนำเข้า"""
    if not batch_code:
        return
    batch = db.session.execute(select(ImportBatch).where(ImportBatch.batch_code == batch_code)).scalar_one_or_none()
    if batch is None:
        return
    batch.sheet_title, batch.lot_ref = (title or None) and title[:255], clean_ref(lot_ref) or None
    batch.lot_key = lot_key_of(batch.lot_ref, batch.sheet_title)
    batch.lot_round = None
    if batch.lot_key:  # รอบล่าสุดของล็อตนี้ (บริษัทเดียวกัน ที่ยังมีงานอยู่) + 1 — รอบที่ลบงานหมดแล้วไม่นับ
        last = db.session.execute(select(func.max(func.coalesce(ImportBatch.lot_round, 1))).where(
            ImportBatch.customer_id == batch.customer_id, ImportBatch.lot_key == batch.lot_key, ImportBatch.id < batch.id,
            select(Repair.id).where(Repair.import_batch_id == ImportBatch.id, Repair.is_active.is_(True)).exists())).scalar()
        batch.lot_round = (last or 0) + 1
    db.session.commit()


def get(batch_id: int | None) -> ImportBatch | None:
    return db.session.get(ImportBatch, batch_id) if batch_id else None


def label(batch: ImportBatch) -> str:
    """ชื่อที่แสดง: ชื่อล็อต (ถ้ามี) · รหัสนำเข้า"""
    return f"{batch.lot_ref} · {batch.batch_code}" if batch.lot_ref else (batch.batch_code or f"#{batch.id}")


def choices(selected: int | None = None, customer_id: int | None = None) -> list[ImportBatch]:
    """ล็อตล่าสุดที่ยังมีงาน (ใหม่ → เก่า) สำหรับช่องเลือกล็อต — ล็อตที่เลือกอยู่แสดงแม้เก่ากว่า (ถ้างานยังไม่ถูกลบหมด)"""
    stmt = select(ImportBatch)
    if customer_id:
        stmt = stmt.where(ImportBatch.customer_id == customer_id)
    rows = _with_live(stmt.order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc()).limit(CHOICES))
    if selected and all(b.id != selected for b in rows):
        rows += _with_live(select(ImportBatch).where(ImportBatch.id == selected))
    return rows


def search_ids(q: str):
    """subquery: ชุดนำเข้าที่ชื่อล็อต / หัวชีต / รหัสนำเข้า ตรงกับคำค้น"""
    return select(ImportBatch.id).where(or_(ImportBatch.lot_ref.contains(q, autoescape=True),
                                            ImportBatch.sheet_title.contains(q, autoescape=True),
                                            ImportBatch.batch_code == q.upper()))


def progress(batch_id: int) -> tuple[int, int]:
    """(งานทั้งหมดในล็อต, ปิดงานแล้ว)"""
    total, closed = db.session.execute(
        select(func.count(Repair.id), func.coalesce(func.sum(case((RepairStatus.is_closed.is_(True), 1), else_=0)), 0))
        .join(Repair.status).where(Repair.import_batch_id == batch_id, Repair.is_active.is_(True))).one()
    return int(total), int(closed)
