"""เคลม: เครื่องที่ซ่อมสำเร็จแล้วกลับมาในระยะประกัน — ใช้เลขงานเดิม ข้อมูลเดิมล็อก (แก้ไม่ได้) แล้วต่อท้ายด้วยรอบเคลม

- 1 งานเคลมได้หลายรอบ แต่ละรอบมีอาการ / รูป / หมายเหตุ / ผล ของตัวเอง และไม่มีค่าใช้จ่าย
- closed_at และคนปิดงานของงานเดิมไม่เปลี่ยน → ใบสรุปค่าซ่อมและค่าแรงช่างของรอบแรกไม่ถูกนับซ้ำ
- นอกเงื่อนไข: ปิดเคส หรือเปิดเป็นงานซ่อมใหม่ (เลขงานใหม่ คิดราคาตามใบราคา)
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import atomic, transaction
from app.core.exceptions import NotFound, ValidationError
from app.core.timeutil import to_local, utcnow
from app.extensions import db
from app.modules.master_data.models import FaultType
from app.modules.repairs import lots, stock
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Lot, LotItem, Repair, RepairClaim

FIXED, REJECTED, NEW_JOB = "FIXED", "REJECTED", "NEW_JOB"
OUTCOMES = {FIXED: "เคลมสำเร็จ ไม่มีค่าใช้จ่าย", REJECTED: "นอกเงื่อนไข ปิดเคส", NEW_JOB: "นอกเงื่อนไข เปิดงานซ่อมใหม่"}


def for_repair(repair_id: int) -> list[RepairClaim]:
    return list(db.session.execute(select(RepairClaim).where(RepairClaim.repair_id == repair_id)
                                   .order_by(RepairClaim.round_no)).unique().scalars())


def source_of(repair_id: int) -> RepairClaim | None:
    """งานนี้เปิดมาจากเคลมนอกเงื่อนไขของงานไหน"""
    return db.session.execute(select(RepairClaim).where(RepairClaim.new_repair_id == repair_id)).unique().scalar()


def warranty_end(repair: Repair) -> date:
    """ประกันถึงวันไหน — ยังไม่ได้กดส่งคืน นับจากวันปิดงานไปก่อน"""
    return repair.warranty_until or stock.warranty_end(repair.customer, to_local(repair.closed_at).date(), repair)


def warranty_info(repair: Repair) -> dict | None:
    """ประกันของงานที่ปิดแล้ว → {start, end, days, screen} (เริ่มวันส่งคืน ถ้ายังไม่ส่งคืน = วันปิดงาน)"""
    if not repair.closed_at:
        return None
    end = warranty_end(repair)
    start = to_local(repair.returned_at if repair.warranty_until and repair.returned_at else repair.closed_at).date()
    return {"start": start, "end": end, "days": (end - start).days, "screen": stock.is_screen_job(repair)}


def _last_job(device_id: int, customer_id: int) -> Repair | None:
    last = db.session.execute(select(Repair).where(Repair.device_id == device_id, Repair.is_active.is_(True))
                              .order_by(Repair.id.desc()).limit(1)).unique().scalar()
    return last if last is not None and last.customer_id == customer_id else None


def covered(device_id: int, customer_id: int) -> Repair | None:
    """งานล่าสุดของเครื่องนี้ ถ้าซ่อมสำเร็จและยังอยู่ในประกัน (บริษัทเดียวกัน)"""
    last = _last_job(device_id, customer_id)
    ok = last and last.status.code == stock.PASS and last.closed_at and local_today() <= warranty_end(last)
    return last if ok else None


def claimable(device_id: int, customer_id: int) -> Repair | None:
    """งานล่าสุดของเครื่องนี้ที่ซ่อมสำเร็จแล้ว (บริษัทเดียวกัน) ไม่ดูวันประกัน — ใช้ตอนบริษัทส่งไฟล์เคลมมาเอง"""
    last = _last_job(device_id, customer_id)
    return last if last and last.status.code == stock.PASS and last.closed_at else None


def not_returned(device_id: int, customer_id: int) -> Repair | None:
    """งานล่าสุดปิดแล้วแต่เครื่องยังไม่ได้ส่งคืน → บริษัทส่งเข้ามาอีกไม่ได้ (น่าจะนำเข้าไฟล์เดิมซ้ำ)"""
    last = _last_job(device_id, customer_id)
    return last if last and last.is_closed and not last.returned_at else None


def open_claim(repair_id: int, symptom: str | None, actor_id: int, note: str | None = None,
               batch_id: int | None = None) -> RepairClaim:
    """รับเครื่องกลับเข้าเคลม (เลขงานเดิม)"""
    symptom = (symptom or "").strip()
    if not symptom:
        raise ValidationError("กรุณาใส่อาการที่แจ้งเคลม", field="symptom")
    if len(symptom) > 1000:
        raise ValidationError("อาการยาวเกิน 1,000 ตัวอักษร", field="symptom")
    with transaction():
        repair = stock._lock([repair_id])[0]
        if repair.open_claim:
            raise ValidationError("งานนี้มีเคลมที่ยังไม่ปิดอยู่แล้ว")
        if repair.status.code != stock.PASS:
            raise ValidationError("เปิดเคลมได้เฉพาะงานที่ซ่อมสำเร็จและปิดงานแล้ว")
        repair.warranty_until = warranty_end(repair)
        repair.claim_count += 1
        came_back = repair.returned_at is not None  # ยังไม่ส่งคืน = เครื่องยังอยู่ที่ร้าน ไม่ใช่รับเข้ามาใหม่
        repair.returned_at = None
        claim = RepairClaim(repair_id=repair.id, round_no=repair.claim_count, symptom=symptom,
                            in_warranty=local_today() <= repair.warranty_until,
                            note=stock._note(note), import_batch_id=batch_id, opened_by_id=actor_id)
        db.session.add(claim)
        if came_back:  # ส่งคืนไปแล้วกลับมา = ล็อตรับเข้าใหม่ · ยังไม่ส่งคืน = อยู่ล็อตเดิม (ล็อตเดิมไม่ขึ้นว่าส่งคืนแล้ว)
            lots.add(repair, lots.IN, batch_id)
        stock.set_status(repair, stock.special_status(stock.CLAIM), f"เคลมรอบ {claim.round_no}: {symptom}", actor_id)
        db.session.flush()
        claim.lot_id = repair.lot_id
        stock.log_move(repair, "CLAIM_IN", actor_id, symptom)
    db.session.expire(repair, ["claims"])
    return claim


def _editable(repair_id: int, claim_id: int) -> tuple[Repair, RepairClaim]:
    repair = stock._lock([repair_id])[0]
    claim = db.session.get(RepairClaim, claim_id, populate_existing=True)
    if claim is None or claim.repair_id != repair_id:
        raise NotFound("ไม่พบเคลม")
    if claim.outcome:
        raise ValidationError("เคลมรอบนี้ปิดแล้ว แก้ไขไม่ได้")
    return repair, claim


def save_claim(repair_id: int, claim_id: int, fault_ids: list[int], note: str | None, actor_id: int) -> RepairClaim:
    """อาการที่ตรวจพบ + หมายเหตุของรอบเคลม (ไม่มีราคา)"""
    note = stock._note(note)
    names = {f.id: f.name for f in db.session.execute(select(FaultType).where(FaultType.id.in_(fault_ids or [0]))).scalars()}
    items = [{"id": i, "name": names[i]} for i in dict.fromkeys(fault_ids) if i in names]
    with transaction():
        repair, claim = _editable(repair_id, claim_id)
        before = {"claim_items": [i["name"] for i in claim.items or []], "claim_note": claim.note}
        after = {"claim_items": [i["name"] for i in items], "claim_note": note}
        if before != after:
            claim.items, claim.note = items or None, note
            repair.version += 1
            repair.updated_by_id = actor_id
            audit.log(AuditAction.UPDATE, "repair", repair.id, before=before, after=after, actor_id=actor_id,
                      summary=f"บันทึกอาการเคลมรอบ {claim.round_no} {repair.repair_code}")
    return claim


def close_claim(repair_id: int, claim_id: int, outcome: str, note: str | None, closer_id: int | None,
                actor_id: int) -> RepairClaim:
    """ปิดรอบเคลม — outcome = NEW_JOB จะสร้างงานซ่อมใหม่ให้เครื่องเดียวกัน (claim.new_repair)"""
    from app.modules.repairs import services

    if outcome not in OUTCOMES:
        raise ValidationError("กรุณาเลือกผลการเคลม", field="outcome")
    note = stock._note(note)
    with atomic():
        repair, claim = _editable(repair_id, claim_id)
        if repair.status.code == stock.PARTNER:
            raise ValidationError("เครื่องยังอยู่ที่ร้านส่งต่อ กดรับคืนจากร้านก่อนปิดเคลม")
        closer = services._closer(closer_id)
        claim.outcome, claim.close_note, claim.closed_at, claim.closed_by_id = outcome, note, utcnow(), actor_id
        claim.closer_id = closer.id if closer else None
        text = f"เคลมรอบ {claim.round_no}: {OUTCOMES[outcome]}"
        stock.set_status(repair, stock.special_status(stock.PASS), text, actor_id)
        audit.log(AuditAction.UPDATE, "repair", repair.id, actor_id=actor_id, only_changes=False, before={},
                  after={"note": note, "closer": closer.name if closer else None},
                  summary=f"ปิดเคลมรอบ {claim.round_no} {repair.repair_code}")
        db.session.flush()
        if outcome == NEW_JOB:
            claim.new_repair_id = _new_job(repair, claim, actor_id)
        db.session.flush()
    db.session.expire(repair, ["claims"])
    db.session.expire(claim)
    return claim


def _new_job(repair: Repair, claim: RepairClaim, actor_id: int) -> int:
    from app.modules.repairs import intake, services

    items = intake.build_items(repair.device.model_id, [i["id"] for i in claim.items or []], repair.customer_id)
    prices = [float(i.price) for i in items if i.price]
    data = services.RepairData(problem_description=claim.symptom, items=items, qc_id=repair.qc_id,
                               repair_shop_id=repair.repair_shop_id, parts_origin=repair.parts_origin,
                               estimated_price=f"{sum(prices):.2f}" if prices else None)
    if data.repair_shop_id and not repair.repair_shop.is_active:
        data.repair_shop_id = None
    # เครื่องเดิมอยู่ในมือแล้ว: งานใหม่ใช้ที่ของเดิมในล็อต (จำนวนเครื่องในล็อตไม่เพิ่ม)
    item = db.session.execute(select(LotItem).where(LotItem.lot_id == claim.lot_id,
                                                    LotItem.repair_id == repair.id)).scalar_one_or_none()
    new = services.create_repair(repair.customer_id, repair.device_id, data, actor_id, {f"warranty:{repair.id}"},
                                 lot_item=item)
    older = db.session.execute(
        select(LotItem.lot_id).join(Lot, Lot.id == LotItem.lot_id).where(LotItem.repair_id == repair.id,
                                                                        Lot.direction == lots.IN)
        .order_by(LotItem.id.desc()).limit(1)).scalar()
    stock.log_move(repair, "NEW_JOB", actor_id, new.repair_code, lot_id=claim.lot_id)
    repair.lot_id, repair.returned_at = older, utcnow()
    return new.id
