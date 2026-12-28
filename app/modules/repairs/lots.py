"""ล็อตรับเข้า / ส่งคืน — สืบย้อนเอกสารกับพาร์ทเนอร์ (ยอดของล็อตและหน้าจออยู่ใน stock.py)

- รับเครื่องทีละเครื่อง / PDF → เข้าล็อต IN ของบริษัทนั้น ณ วันที่บันทึก · นำเข้าจากไฟล์ → ล็อต IN ของไฟล์นั้นเอง
- กดส่งคืนบริษัท → เข้าล็อต OUT ของบริษัทนั้น ณ วันที่ส่ง · ยกเลิกการส่งคืนก่อนตัดล็อต → ถอนออก
- ตัดล็อต (cut off) อัตโนมัติเมื่อพ้นวัน (เรียกตอนมีงานเข้าล็อต / ค้นหา / `flask lots close`)
  → จำนวนจริงถูกล็อก, ได้ lot_code = YYYYMMDD-จำนวน-ลำดับ(3 หลัก), case_code = lot_code-ลำดับเคส
  และ external_key = เลขเคสภายนอก (external_ref เช่น Service Number)-YYYYMMDD
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import delete, func, select

from app.core.timeutil import to_local, utcnow
from app.extensions import db
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Lot, LotItem, Repair

IN, OUT = "IN", "OUT"


def lot_code(day: date, qty: int, seq: int) -> str:
    return f"{day:%Y%m%d}-{qty}-{seq:03d}"


def case_code(code: str, qty: int, case_no: int) -> str:
    width = max(2, len(str(qty)))
    return f"{code}-{case_no:0{width}d}"


def _open_lot(direction: str, customer_id: int, day: date, batch_id: int | None = None) -> Lot:
    lot = db.session.execute(
        select(Lot).where(Lot.direction == direction, Lot.customer_id == customer_id, Lot.lot_date == day,
                          Lot.status == "OPEN",
                          Lot.import_batch_id == batch_id if batch_id else Lot.import_batch_id.is_(None))
        .with_for_update(of=Lot)).scalar()
    if lot is None:
        seq = (db.session.execute(select(func.max(Lot.seq)).where(Lot.lot_date == day)).scalar() or 0) + 1
        lot = Lot(direction=direction, customer_id=customer_id, lot_date=day, seq=seq, status="OPEN",
                  import_batch_id=batch_id)
        db.session.add(lot)
        db.session.flush()
    return lot


def add(repair: Repair, direction: str, batch_id: int | None = None) -> None:
    """ใส่งานเข้าล็อตที่เปิดอยู่ของวันนี้ (เรียกภายใน transaction ของการรับเครื่อง / ส่งคืน) · batch_id = ล็อตของไฟล์นำเข้า"""
    close_due()
    lot = _open_lot(direction, repair.customer_id, local_today(), batch_id)
    if direction == IN:
        repair.lot_id = lot.id
    exists = db.session.execute(select(LotItem.id).where(LotItem.lot_id == lot.id,
                                                         LotItem.repair_id == repair.id)).scalar()
    if not exists:
        db.session.add(LotItem(lot_id=lot.id, repair_id=repair.id))
        db.session.flush()


def move_in(repair: Repair, batch_id: int | None) -> None:
    """ย้ายงานไปล็อตรับเข้าของไฟล์นำเข้า (None = กลับไปล็อตของวันที่รับทีละเครื่อง) — ล็อตที่ตัดแล้วต่อเลขเคสท้ายล็อต"""
    close_due()
    stmt = select(Lot).where(Lot.direction == IN, Lot.customer_id == repair.customer_id).order_by(Lot.id.desc()).limit(1)
    stmt = stmt.where(Lot.import_batch_id == batch_id) if batch_id else stmt.where(
        Lot.import_batch_id.is_(None), Lot.lot_date == to_local(repair.created_at).date())
    lot = db.session.execute(stmt).scalar() or _open_lot(IN, repair.customer_id, local_today(), batch_id)
    if lot.id == repair.lot_id:
        return
    items = {i.lot_id: i for i in db.session.execute(select(LotItem).where(
        LotItem.repair_id == repair.id, LotItem.lot_id.in_([lot.id, repair.lot_id or 0]))).scalars()}
    item = items.get(lot.id)
    if item is None:
        item = items.get(repair.lot_id) or LotItem(repair_id=repair.id)
        last = db.session.execute(select(func.max(LotItem.case_no)).where(LotItem.lot_id == lot.id)).scalar() or 0
        item.lot_id, item.case_no, item.case_code, item.external_key = lot.id, None, None, None
        if lot.lot_code:
            item.case_no = last + 1
            item.case_code = case_code(lot.lot_code, lot.qty or 0, last + 1)
            if repair.external_ref:
                item.external_key = f"{repair.external_ref}-{lot.lot_date:%Y%m%d}"[:120]
        db.session.add(item)
    repair.lot_id = lot.id
    db.session.flush()


def withdraw(repair: Repair, direction: str) -> None:
    """ถอนงานออกจากล็อตที่ยังไม่ตัด (เช่น เปิดงานที่ปิดแล้วอีกครั้งในวันเดียวกัน)

    ตัดล็อตที่พ้นวันก่อน — ล็อตของเมื่อวานเป็นประวัติแล้ว ห้ามถอน
    """
    close_due()
    open_ids = select(Lot.id).where(Lot.direction == direction, Lot.status == "OPEN")
    db.session.execute(delete(LotItem).where(LotItem.repair_id == repair.id, LotItem.lot_id.in_(open_ids)))


def close(lot: Lot) -> None:
    items = list(db.session.execute(
        select(LotItem).where(LotItem.lot_id == lot.id).order_by(LotItem.added_at, LotItem.id)).scalars())
    now = utcnow()
    lot.status, lot.closed_at, lot.qty = "CLOSED", now, len(items)
    if not items:
        return  # ล็อตว่าง (ถอนออกหมด) — ไม่ออกรหัส
    lot.lot_code = lot_code(lot.lot_date, len(items), lot.seq)
    refs = dict(db.session.execute(select(Repair.id, Repair.external_ref)
                                   .where(Repair.id.in_([i.repair_id for i in items]))).all())
    for n, item in enumerate(items, start=1):
        item.case_no = n
        item.case_code = case_code(lot.lot_code, len(items), n)
        if refs.get(item.repair_id):
            item.external_key = f"{refs[item.repair_id]}-{lot.lot_date:%Y%m%d}"[:120]


def close_due(include_today: bool = False) -> int:
    """ตัดล็อตที่พ้นวันแล้ว (หรือรวมวันนี้) → จำนวนล็อตที่ตัด"""
    today = local_today()
    cond = Lot.lot_date <= today if include_today else Lot.lot_date < today
    lots = list(db.session.execute(select(Lot).where(Lot.status == "OPEN", cond)
                                   .order_by(Lot.lot_date, Lot.seq).with_for_update(of=Lot)).scalars())
    for lot in lots:
        close(lot)
    if lots:
        db.session.flush()
    return len(lots)


def repair_ids_for(code: str) -> select:
    """รหัสล็อต / รหัสเคส / external_key → งานที่เกี่ยวข้อง (ใช้ในช่องค้นหา)"""
    code = (code or "").strip()
    by_lot = select(LotItem.repair_id).join(Lot, Lot.id == LotItem.lot_id).where(Lot.lot_code == code)
    by_case = select(LotItem.repair_id).where((LotItem.case_code == code) | (LotItem.external_key == code))
    return by_lot.union(by_case)


def trace(repair_id: int) -> list[dict]:
    """ประวัติล็อตของงาน (สำหรับผู้ดูแล / CLI)"""
    rows = db.session.execute(select(LotItem, Lot).join(Lot, Lot.id == LotItem.lot_id)
                              .where(LotItem.repair_id == repair_id).order_by(LotItem.added_at)).all()
    return [{"direction": lot.direction, "lot_date": lot.lot_date.isoformat(), "status": lot.status,
             "lot_code": lot.lot_code, "case_code": item.case_code, "external_key": item.external_key}
            for item, lot in rows]
