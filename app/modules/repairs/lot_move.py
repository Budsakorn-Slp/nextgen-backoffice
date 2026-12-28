"""เครื่องที่คีย์ทีละเครื่อง (ฟอร์ม / PDF) → เลือก ย้าย หรือเอาออกจากล็อตที่นำเข้า

ที่มา: ชีตมา 100 เครื่อง แต่คีย์ทีละเครื่องไปก่อนแล้ว 17 เครื่อง → นำเข้าได้ 83 (17 แถวติดว่าเครื่องมีงานค้างอยู่)
ย้าย 17 งานนั้นเข้าล็อตได้เลย ไม่ต้องลบแล้วคีย์ใหม่ อาการ / รูป / สถานะของงานคงเดิม

- ลำดับในล็อต: ใช้ลำดับของแถวในชีตที่ติดซ้ำ (failed_rows มีเลขงานอยู่) ไม่พบ = ต่อท้ายล็อต
- เครื่องที่มาจากชีตเองย้ายไม่ได้ (อ้างอิงแถวในชีตของลูกค้า) · sheet_row = {} คือเครื่องที่ย้ายเข้ามาเอง
- ล็อตในเมนูสต็อก (Lot) ย้ายตามไปด้วย ยอดของทั้งสองล็อตจึงตรงกับเครื่องจริง
"""
from __future__ import annotations

import re

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import ServiceError, ValidationError
from app.extensions import db
from app.modules.repairs import import_lots, lots, services, stock
from app.modules.repairs.models import ImportBatch, Repair

NO_LOT = "0"  # ตัวเลือก "ไม่อยู่ในล็อต"
SEQ_MAX = 9999
_CODE = re.compile(r"R\d{4}-\d+")


def blocked(repair: Repair) -> str | None:
    """เหตุผลที่ย้ายล็อตไม่ได้ (None = ย้ายได้ — งานที่ปิดแล้วก็ย้ายได้ เพราะไม่ได้แก้ข้อมูลการซ่อม)"""
    if repair.is_deleted:
        return "งานถูกลบแล้ว"
    if repair.claim_count:
        return "งานนี้เปิดเคลมแล้ว ย้ายล็อตไม่ได้"
    if repair.import_batch_id and not repair.added_to_lot:
        return "มาจากชีตของล็อตเดิม ย้ายไม่ได้"
    return None


def check(batch_id: int | None, customer_id: int | None) -> ImportBatch:
    """ล็อตปลายทาง: ต้องยังมีงานอยู่ และเป็นของบริษัทเดียวกัน"""
    batch = import_lots.get(batch_id)
    if batch is None or not import_lots.progress(batch.id)[0]:
        raise ValidationError("ไม่พบล็อตที่เลือก", field="join_batch")
    if batch.customer_id and batch.customer_id != customer_id:
        raise ValidationError("ล็อตที่เลือกเป็นของบริษัทอื่น", field="join_batch")
    return batch


def _failed_lines(batch: ImportBatch) -> dict[str, int]:
    """เลขงานที่ทำให้แถวในชีตติดซ้ำ → ลำดับของแถวนั้น"""
    return {code: int(line) for line, msg in batch.failed_rows or [] for code in _CODE.findall(msg)}


def _seq(batch: ImportBatch, repair: Repair, wanted: int | None) -> int:
    def holder(n: int) -> Repair | None:
        return db.session.execute(select(Repair).where(
            Repair.import_batch_id == batch.id, Repair.sheet_seq == n, Repair.id != repair.id)).unique().scalar()

    line = wanted or _failed_lines(batch).get(repair.repair_code)
    if line:
        other = holder(line)
        if other is not None and other.is_deleted:  # งานที่ลบแล้วไม่ต้องกันลำดับไว้ (แถวต้นฉบับยังอยู่ใน sheet_row)
            db.session.execute(update(Repair).where(Repair.id == other.id).values(sheet_seq=None))
            other = None
        if other is None:
            return line
        if wanted:
            raise ValidationError(f"ลำดับ {wanted} ในล็อตนี้เป็นของงาน {other.repair_code} แล้ว", field="seq")
    if repair.import_batch_id == batch.id and repair.sheet_seq:
        return repair.sheet_seq
    # ต่อท้าย: ไม่ทับลำดับของแถวที่นำเข้าไม่ผ่าน (เผื่อเครื่องนั้นย้ายเข้ามาทีหลัง)
    last = db.session.execute(select(func.max(Repair.sheet_seq)).where(Repair.import_batch_id == batch.id)).scalar() or 0
    return max([last, *(int(ln) for ln, _ in batch.failed_rows or [])]) + 1


def move(repair_id: int, batch_id: int | None, actor_id: int, seq: int | None = None) -> Repair:
    """ย้ายงานเข้าล็อต (batch_id = None → เอาออกจากล็อต) · seq = ลำดับในชีตที่ผู้ใช้ระบุเอง"""
    if seq is not None and not 1 <= seq <= SEQ_MAX:
        raise ValidationError(f"ลำดับในล็อตต้องเป็นเลข 1 – {SEQ_MAX}", field="seq")
    try:
        with transaction():
            if batch_id:  # ย้ายพร้อมกันหลายคน → ทีละคน ลำดับไม่ชนกัน
                db.session.execute(select(ImportBatch.id).where(ImportBatch.id == batch_id).with_for_update())
            repair = services._locked(repair_id, None)
            why = blocked(repair)
            if why:
                raise ValidationError(why)
            batch = check(batch_id, repair.customer_id) if batch_id else None
            before = {"import_batch_id": repair.import_batch_id, "sheet_seq": repair.sheet_seq}
            old = repair.lot_text or "ไม่อยู่ในล็อต"
            after = {"import_batch_id": batch.id if batch else None, "sheet_seq": _seq(batch, repair, seq) if batch else None}
            if before == after:
                return repair
            repair.import_batch, repair.sheet_seq = batch, after["sheet_seq"]
            repair.sheet_row = {} if batch else None
            repair.updated_by_id = actor_id
            db.session.flush()
            text = f"{old} → {repair.lot_text or 'ไม่อยู่ในล็อต'}"
            if before["import_batch_id"] != after["import_batch_id"]:
                lots.move_in(repair, after["import_batch_id"])
                stock.log_move(repair, "LOT", actor_id, text)
            audit.log(AuditAction.UPDATE, "repair", repair.id, before=before, after=after, actor_id=actor_id,
                      summary=f"ย้ายล็อต {repair.repair_code}: {text}")
    except IntegrityError as e:
        raise ValidationError("มีคนย้ายเครื่องเข้าล็อตนี้พร้อมกัน กรุณาลองใหม่") from e
    return repair


def bulk_move(repair_ids: list[int], target: str | None, actor_id: int) -> tuple[list[str], list[str]]:
    """ย้ายหลายงานเข้าล็อตเดียว → (เลขงานที่ย้ายแล้ว, ข้อความงานที่ย้ายไม่ได้)"""
    batch_id = None if target == NO_LOT else int(target) if (target or "").isdecimal() else 0
    if batch_id == 0:
        raise ValidationError("กรุณาเลือกล็อต", field="join_batch")
    ready, problems = services._bulk_split(repair_ids, blocked)
    done = []
    for rid, code in [(r.id, r.repair_code) for r in ready]:
        try:
            done.append(move(rid, batch_id, actor_id).repair_code)
        except ServiceError as e:
            problems.append(f"{code}: {e.message}")
    return done, problems


def waiting(batch: ImportBatch | None) -> list[Repair]:
    """งานที่คีย์ไว้ก่อนแล้วและอยู่ในชีตของล็อตนี้ (แถวที่นำเข้าติดซ้ำ) แต่ยังไม่ได้ย้ายเข้าล็อต"""
    codes = _failed_lines(batch) if batch else {}
    if not codes:
        return []
    rows = db.session.execute(select(Repair).where(
        Repair.repair_code.in_(codes), Repair.is_active.is_(True), Repair.customer_id == batch.customer_id,
        Repair.import_batch_id.is_(None))).unique().scalars()
    return sorted((r for r in rows if not blocked(r)), key=lambda r: codes[r.repair_code])
