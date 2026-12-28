"""เครื่องอยู่ที่ไหน: ยอดของแต่ละล็อต · ส่งต่อร้านอื่น / รับคืน · ส่งคืนบริษัท — ทุกการเคลื่อนไหวเก็บใน stock_moves (ลบ/แก้ไม่ได้)

ตำแหน่งของเครื่องคำนวณจากสถานะงาน + returned_at (ไม่มียอดที่เก็บแยก จึงไม่มีทางไม่ตรงกับงานจริง)
ล็อต = Lot ทิศทาง IN: 1 ครั้งที่นำเข้าไฟล์ = 1 ล็อต, รับทีละเครื่อง = 1 บริษัทต่อวัน · repairs.lot_id = ล็อตล่าสุดของเครื่อง
บริษัทที่ตั้ง "ต้องครบล็อต" (return_full_lot) ส่งคืนได้เมื่อทุกเครื่องในล็อตปิดงานแล้ว และต้องส่งพร้อมกันทั้งล็อต
"""
from __future__ import annotations

import io
import re
from datetime import date, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import NotFound, PermissionDenied, ValidationError
from app.core.sequences import be_year, next_value
from app.core.timeutil import format_thai_date, to_local, utcnow
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import lots
from app.modules.repairs.models import Lot, LotItem, Repair, RepairStatusHistory, StockMove

PARTNER, CLAIM, PASS = "PARTNER", "CLAIM", "CLOSED_PASS"
MAX_UNITS = 500

# ตำแหน่ง / ขั้นตอนของเครื่อง (ลำดับที่แสดง)
WAIT, WORKING, CLAIMING, AWAY, FIXED, RETURNED = "wait", "working", "claim", "partner", "fixed", "returned"
STATES = {WAIT: "รอซ่อม", WORKING: "กำลังซ่อม", CLAIMING: "เคลม", AWAY: "ส่งต่อร้านอื่น",
          FIXED: "เสร็จแล้ว รอส่งคืน", RETURNED: "ส่งคืนแล้ว"}
KINDS = {"IN": "รับเข้า", "TO_PARTNER": "ส่งต่อร้านอื่น", "FROM_PARTNER": "รับคืนจากร้าน", "RETURN": "ส่งคืนบริษัท",
         "UNDO_RETURN": "ยกเลิกการส่งคืน", "CLAIM_IN": "รับเข้าเคลม", "NEW_JOB": "เปลี่ยนเป็นงานซ่อมใหม่",
         "LOT": "ย้ายล็อต", "DELETE": "ลบงาน"}


# ---------------------------------------------------------------- ยอด
def state_expr():
    """ขั้นตอนของเครื่อง (statement ต้อง join RepairStatus แล้ว)"""
    return case((Repair.returned_at.is_not(None), RETURNED), (RepairStatus.code == PARTNER, AWAY),
                (RepairStatus.is_closed.is_(True), FIXED), (RepairStatus.code == "REPAIRING", WORKING),
                (RepairStatus.code == CLAIM, CLAIMING), else_=WAIT)


def _lot_state():
    # เครื่องที่กลับมาเคลมในล็อตใหม่ = ล็อตเดิมส่งคืนไปแล้ว
    return case((Repair.lot_id != LotItem.lot_id, RETURNED), else_=state_expr())


def summary(counts: dict[str, int]) -> dict[str, int]:
    """เติมยอดรวม: total = รับมา, todo = ต้องซ่อมเอง, here = อยู่ที่เรา"""
    c = {k: int(counts.get(k, 0)) for k in STATES}
    c["total"] = sum(c.values())
    c["todo"] = c[WAIT] + c[WORKING] + c[CLAIMING]
    c["here"] = c["todo"] + c[FIXED]
    return c


def totals(customer_id: int | None = None) -> dict[str, int]:
    """ยอดเครื่องทั้งหมดที่ยังไม่ส่งคืน"""
    state = state_expr()
    stmt = (select(state, func.count(Repair.id)).join(RepairStatus, RepairStatus.id == Repair.status_id)
            .where(Repair.is_active.is_(True), Repair.returned_at.is_(None)).group_by(state))
    if customer_id:
        stmt = stmt.where(Repair.customer_id == customer_id)
    return summary({s: n for s, n in db.session.execute(stmt)})


# การ์ดบนหน้าสต็อก → ขั้นตอนที่รวมอยู่ (ชุดเดียวกับที่ summary() ใช้รวมยอด)
GROUPS = {"here": (WAIT, WORKING, CLAIMING, FIXED), "todo": (WAIT, WORKING, CLAIMING), "partner": (AWAY,), "fixed": (FIXED,)}


def units_stmt(group: str, customer_id: int | None = None):
    """เครื่องทุกเครื่องในกลุ่มของการ์ด (เงื่อนไขเดียวกับ totals จำนวนจึงตรงกัน) — รับล่าสุดก่อน"""
    stmt = (select(Repair).join(RepairStatus, RepairStatus.id == Repair.status_id)
            .where(Repair.is_active.is_(True), Repair.returned_at.is_(None), state_expr().in_(GROUPS[group]))
            .options(selectinload(Repair.items), selectinload(Repair.lot))
            .order_by(Repair.received_at.desc(), Repair.id.desc()))
    return stmt.where(Repair.customer_id == customer_id) if customer_id else stmt


def lots_stmt(customer_id: int | None = None, everything: bool = False):
    """ล็อตรับเข้า ใหม่ก่อน — ปกติแสดงเฉพาะล็อตที่ยังมีเครื่องไม่ได้ส่งคืน"""
    has = select(LotItem.id).join(Repair, Repair.id == LotItem.repair_id).where(
        LotItem.lot_id == Lot.id, Repair.is_active.is_(True))
    if not everything:
        has = has.where(Repair.lot_id == Lot.id, Repair.returned_at.is_(None))
    stmt = select(Lot).where(Lot.direction == lots.IN, has.exists())
    if customer_id:
        stmt = stmt.where(Lot.customer_id == customer_id)
    return stmt.order_by(Lot.lot_date.desc(), Lot.id.desc())


def lot_counts(lot_ids: list[int]) -> dict[int, dict[str, int]]:
    state, out = _lot_state(), {i: {} for i in lot_ids}
    for lot_id, s, n in db.session.execute(
            select(LotItem.lot_id, state, func.count(LotItem.id)).join(Repair, Repair.id == LotItem.repair_id)
            .join(RepairStatus, RepairStatus.id == Repair.status_id)
            .where(LotItem.lot_id.in_(lot_ids or [0]), Repair.is_active.is_(True)).group_by(LotItem.lot_id, state)):
        out[lot_id][s] = n
    return {i: summary(c) for i, c in out.items()}


def get_lot(lot_id: int) -> Lot:
    lot = db.session.get(Lot, lot_id)
    if lot is None or lot.direction != lots.IN:
        raise NotFound("ไม่พบล็อต")
    return lot


def lot_units(lot_id: int, lock: bool = False) -> list[tuple[Repair, str]]:
    """เครื่องทุกเครื่องในล็อต + อยู่ขั้นตอนไหน (lock = อ่านค่าล่าสุดและกันคนอื่นแก้ระหว่างส่งคืน)"""
    stmt = (select(Repair, _lot_state()).join(LotItem, LotItem.repair_id == Repair.id)
            .join(RepairStatus, RepairStatus.id == Repair.status_id)
            .where(LotItem.lot_id == lot_id, Repair.is_active.is_(True)).order_by(LotItem.id))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return [(r, s) for r, s in db.session.execute(stmt).unique()]


def state_of(repair: Repair) -> str:
    if repair.returned_at:
        return RETURNED
    if repair.status.code == PARTNER:
        return AWAY
    if repair.is_closed:
        return FIXED
    return {"REPAIRING": WORKING, CLAIM: CLAIMING}.get(repair.status.code, WAIT)


def partner_names() -> list[str]:
    """ช่าง / บริษัทที่ส่งต่อได้: ที่เคยส่ง (ล่าสุดก่อน) + ข้อมูลหลัก "ร้านซ่อม" (ไม่รวมร้านของเราเอง)

    ปิดใช้งานชื่อนั้นในข้อมูลหลัก = ไม่ขึ้นให้เลือกอีก แม้เคยส่ง
    """
    from app.modules.master_data.services import DEFAULT_SHOPS, named_list

    used = db.session.execute(select(StockMove.partner_name).where(StockMove.kind == "TO_PARTNER")
                              .group_by(StockMove.partner_name).order_by(func.max(StockMove.id).desc()).limit(50)).scalars()
    shops = named_list("shop")
    skip = {s.name.casefold() for s in shops if not s.is_active} | {n.casefold() for n in DEFAULT_SHOPS}
    out: dict[str, str] = {}
    for name in [*used, *(s.name for s in shops)]:
        if name and name.casefold() not in skip:
            out.setdefault(name.casefold(), name)
    return list(out.values())


def partner_totals(customer_id: int | None = None) -> list[dict]:
    """เครื่องที่ส่งต่ออยู่ตอนนี้ แยกตามปลายทาง: [{name, n, since, companies: [(บริษัท, จำนวน)]}] มากก่อน"""
    stmt = (select(Repair.partner_name, Customer.full_name, func.count(Repair.id), func.min(Repair.status_changed_at))
            .join(RepairStatus, RepairStatus.id == Repair.status_id).join(Customer, Customer.id == Repair.customer_id)
            .where(Repair.is_active.is_(True), RepairStatus.code == PARTNER)
            .group_by(Repair.partner_name, Customer.id, Customer.full_name))
    if customer_id:
        stmt = stmt.where(Repair.customer_id == customer_id)
    out: dict[str, dict] = {}
    for name, company, n, since in db.session.execute(stmt):
        row = out.setdefault((name or "").casefold(), {"name": name or "", "n": 0, "since": since, "companies": []})
        row["n"] += n
        row["since"] = min(row["since"], since)
        row["companies"].append((company, n))
    for row in out.values():
        row["companies"].sort(key=lambda c: (-c[1], c[0]))
    return sorted(out.values(), key=lambda r: (-r["n"], r["name"]))


# ---------------------------------------------------------------- log
def log_move(repair: Repair, kind: str, actor_id: int | None, note: str | None = None, doc_code: str | None = None,
             partner: str | None = None, lot_id: int | None = None) -> None:
    db.session.add(StockMove(repair_id=repair.id, lot_id=lot_id or repair.lot_id, kind=kind, doc_code=doc_code,
                             partner_name=partner, note=(note or None) and note[:500], actor_id=actor_id))


def moves_stmt(kind: str | None = None, customer_id: int | None = None, lot_id: int | None = None,
               repair_id: int | None = None, doc_code: str | None = None):
    stmt = select(StockMove).join(Repair, Repair.id == StockMove.repair_id)
    if kind in KINDS:
        stmt = stmt.where(StockMove.kind == kind)
    if customer_id:
        stmt = stmt.where(Repair.customer_id == customer_id)
    if lot_id:
        stmt = stmt.where(StockMove.lot_id == lot_id)
    if repair_id:
        stmt = stmt.where(StockMove.repair_id == repair_id)
    if doc_code:
        stmt = stmt.where(StockMove.doc_code == doc_code)
    if not repair_id and not doc_code:  # รายการเคลื่อนไหวไม่แสดงงานที่ลบแล้ว · ใบส่งของที่ออกไปแล้วยังพิมพ์ซ้ำได้ครบ
        stmt = stmt.where(Repair.is_active.is_(True))
    return stmt.order_by(StockMove.id.desc())


def moves(**where) -> list[StockMove]:
    return list(db.session.execute(moves_stmt(**where)).unique().scalars())


def _doc_code(prefix: str) -> str:
    """เลขใบส่งของ: PT = ส่งต่อร้าน, RT = ส่งคืนบริษัท เช่น PT6912-0001"""
    local = to_local(utcnow())
    period = f"{be_year() % 100:02d}{local.month:02d}"
    return f"{prefix}{period}-{next_value('stock_' + prefix.lower(), period):04d}"


# ---------------------------------------------------------------- เปลี่ยนสถานะภายใน
def special_status(code: str) -> RepairStatus:
    """สถานะที่ระบบใช้เอง (ส่งต่อ / เคลม) — ใช้ได้แม้ถูกปิดจากตัวเลือก"""
    status = db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one_or_none()
    if status is None:
        raise ValidationError("ยังไม่ได้ตั้งค่าสถานะของระบบ (รัน flask rbac sync)")
    return status


def set_status(repair: Repair, target: RepairStatus, note: str | None, actor_id: int) -> None:
    """เปลี่ยนสถานะ + ประวัติ + audit (ผู้เรียกล็อกแถวและตรวจเงื่อนไขแล้ว)"""
    current, now = repair.status, utcnow()
    repair.status_id, repair.status, repair.status_changed_at = target.id, target, now
    repair.version += 1
    repair.updated_by_id = actor_id
    db.session.add(RepairStatusHistory(repair_id=repair.id, from_status_id=current.id, to_status_id=target.id,
                                       changed_by_id=actor_id, changed_at=now, note=(note or None) and note[:500]))
    audit.log(AuditAction.STATUS_CHANGE, "repair", repair.id, before={"status": current.code},
              after={"status": target.code, "note": note}, actor_id=actor_id, only_changes=False,
              summary=f"{repair.repair_code}: {current.name} → {target.name}")


def _note(text: str | None) -> str | None:
    text = (text or "").strip()
    if len(text) > 500:
        raise ValidationError("หมายเหตุยาวเกิน 500 ตัวอักษร", field="note")
    return text or None


def _lock(ids: list[int]) -> list[Repair]:
    ids = sorted(set(ids))
    if not ids:
        raise ValidationError("ยังไม่ได้เลือกเครื่อง")
    if len(ids) > MAX_UNITS:
        raise ValidationError(f"เลือกได้ครั้งละไม่เกิน {MAX_UNITS} เครื่อง")
    rows = list(db.session.execute(select(Repair).where(Repair.id.in_(ids)).order_by(Repair.id).with_for_update()
                                   .execution_options(populate_existing=True)).unique().scalars())
    if len(rows) != len(ids) or any(r.is_deleted for r in rows):
        raise ValidationError("มีงานที่ถูกลบหรือไม่พบในรายการที่เลือก กรุณาเลือกใหม่")
    return rows


def _codes(rows: list[Repair]) -> str:
    more = f" +{len(rows) - 5}" if len(rows) > 5 else ""
    return ", ".join(r.repair_code for r in rows[:5]) + more


# ---------------------------------------------------------------- ส่งต่อ / รับคืน
def send_to_partner(ids: list[int], partner: str | None, note: str | None, actor_id: int) -> tuple[str, int]:
    """ส่งเครื่องให้ร้านอื่นซ่อม → (เลขใบส่ง, จำนวน) · ผิดเครื่องเดียว = ไม่ส่งทั้งชุด"""
    partner = " ".join((partner or "").split())
    if not partner:
        raise ValidationError("กรุณาใส่ชื่อร้านที่ส่งต่อ", field="partner_name")
    if len(partner) > 100:
        raise ValidationError("ชื่อร้านยาวเกิน 100 ตัวอักษร", field="partner_name")
    note = _note(note)
    with transaction():
        rows = _lock(ids)
        away = [r for r in rows if r.status.code == PARTNER]
        if away:
            raise ValidationError(f"ส่งต่อไปแล้ว: {_codes(away)}")
        closed = [r for r in rows if r.is_closed]
        if closed:
            raise ValidationError(f"ปิดงานแล้ว ส่งต่อไม่ได้: {_codes(closed)}")
        status, doc = special_status(PARTNER), _doc_code("PT")
        for r in rows:
            set_status(r, status, f"{partner}: {note}" if note else partner, actor_id)
            r.partner_name = partner
            log_move(r, "TO_PARTNER", actor_id, note, doc, partner)
    return doc, len(rows)


def receive_from_partner(ids: list[int], note: str | None, actor_id: int) -> int:
    """รับเครื่องคืนจากร้าน → กลับไปสถานะก่อนส่งต่อ"""
    note = _note(note)
    with transaction():
        rows = _lock(ids)
        wrong = [r for r in rows if r.status.code != PARTNER]
        if wrong:
            raise ValidationError(f"ไม่ได้อยู่ที่ร้านส่งต่อ: {_codes(wrong)}")
        for r in rows:
            before = db.session.execute(
                select(RepairStatus).join(RepairStatusHistory, RepairStatusHistory.from_status_id == RepairStatus.id)
                .where(RepairStatusHistory.repair_id == r.id, RepairStatusHistory.to_status_id == r.status_id)
                .order_by(RepairStatusHistory.id.desc()).limit(1)).scalar()
            partner, r.partner_name = r.partner_name, None
            set_status(r, before or _initial(), note, actor_id)
            log_move(r, "FROM_PARTNER", actor_id, note, partner=partner)
    return len(rows)


def _initial() -> RepairStatus:
    from app.modules.master_data.services import initial_status

    return initial_status()


# ---------------------------------------------------------------- ส่งคืนบริษัท
# งานหน้าจอ: บริษัทตั้งประกันแยกได้ (เช่น หน้าจอ 90 วัน งานอื่น 30 วัน) — ดูจากชื่ออาการ / ประเภทอาการ
SCREEN_WORDS = ("จอ", "screen", "lcd", "oled", "display", "touch", "ทัช")
NOT_SCREEN = re.compile(r"touch\s*(?:id|ic)\b", re.I)  # Touch ID = ปุ่มสแกนนิ้ว · Touch IC = งานบอร์ด


def is_screen_job(repair) -> bool:
    if repair is None:
        return False
    names = [i.description or "" for i in repair.items] + [i.fault_type.name for i in repair.items if i.fault_type]
    if not names:  # ยังไม่ได้ติ๊กรายการซ่อม → ดูจากอาการที่บันทึก
        names = [repair.problem_description or ""]
    return any(w in NOT_SCREEN.sub("", n).lower() for n in names for w in SCREEN_WORDS)


def warranty_days(customer: Customer, repair=None) -> int:
    if customer.screen_warranty_days is not None and is_screen_job(repair):
        return customer.screen_warranty_days
    return customer.warranty_days


def warranty_end(customer: Customer, day: date, repair=None) -> date:
    return day + timedelta(days=warranty_days(customer, repair))


def returnable_ids(lot_id: int) -> list[int]:
    return [r.id for r, s in lot_units(lot_id) if s == FIXED]


def return_to_company(ids: list[int], note: str | None, actor_id: int) -> tuple[str, int]:
    """ส่งเครื่องที่ปิดงานแล้วคืนบริษัท → (เลขใบส่งคืน, จำนวน) และเริ่มนับประกัน"""
    note = _note(note)
    with transaction():
        rows = _lock(ids)
        if len({r.customer_id for r in rows}) > 1:
            raise ValidationError("ส่งคืนได้ครั้งละบริษัทเดียว")
        back = [r for r in rows if r.returned_at]
        if back:
            raise ValidationError(f"ส่งคืนไปแล้ว: {_codes(back)}")
        not_done = [r for r in rows if not r.is_closed]
        if not_done:
            raise ValidationError(f"ยังไม่ปิดงาน ส่งคืนไม่ได้: {_codes(not_done)}")
        customer = rows[0].customer
        if customer.return_full_lot:
            chosen = {r.id for r in rows}
            for lot_id in {r.lot_id for r in rows if r.lot_id}:
                lot = db.session.execute(select(Lot).where(Lot.id == lot_id).with_for_update()).scalar_one()
                units = lot_units(lot_id, lock=True)
                missing = [r for r, s in units if s not in (FIXED, RETURNED)]
                if missing:
                    raise ValidationError(f"บริษัทนี้ต้องส่งคืนครบล็อต — {lot.no} ยังขาด {len(missing)} เครื่อง: "
                                          f"{_codes(missing)}")
                left = {r.id for r, s in units if s == FIXED} - chosen
                if left:
                    raise ValidationError(f"บริษัทนี้ต้องส่งคืนครบล็อต — {lot.no} ยังไม่ได้เลือกอีก {len(left)} เครื่อง")
        now, doc = utcnow(), _doc_code("RT")
        for r in rows:
            r.returned_at = now
            if not r.claim_count and r.status.code == PASS:  # ประกันนับจากวันส่งคืนครั้งแรก เคลมแล้วไม่ต่ออายุ
                r.warranty_until = warranty_end(customer, to_local(now).date(), r)
            r.version += 1
            r.updated_by_id = actor_id
            lots.add(r, lots.OUT)
            log_move(r, "RETURN", actor_id, note, doc)
            audit.log(AuditAction.UPDATE, "repair", r.id, after={"returned": doc, "note": note}, actor_id=actor_id,
                      only_changes=False, summary=f"ส่งคืนบริษัท {r.repair_code} ({doc})")
    return doc, len(rows)


def undo_return(repair_id: int, actor_id: int, can_approve: bool) -> Repair:
    """กดส่งคืนผิด → เครื่องกลับมาเป็นรอส่งคืน"""
    if not can_approve:
        raise PermissionDenied("ยกเลิกการส่งคืนได้เฉพาะผู้มีสิทธิ์อนุมัติ")
    with transaction():
        r = _lock([repair_id])[0]
        if not r.returned_at:
            raise ValidationError("งานนี้ยังไม่ได้ส่งคืน")
        last = db.session.execute(select(StockMove.kind).where(StockMove.repair_id == r.id)
                                  .order_by(StockMove.id.desc()).limit(1)).scalar()
        if last == "NEW_JOB":
            raise ValidationError("เครื่องนี้เปิดเป็นงานซ่อมใหม่แล้ว ยกเลิกการส่งคืนไม่ได้")
        r.returned_at = None
        r.version += 1
        r.updated_by_id = actor_id
        lots.withdraw(r, lots.OUT)
        log_move(r, "UNDO_RETURN", actor_id)
        audit.log(AuditAction.UPDATE, "repair", r.id, after={"returned": None}, actor_id=actor_id,
                  only_changes=False, summary=f"ยกเลิกการส่งคืน {r.repair_code}")
    return r


# ---------------------------------------------------------------- ใบส่งของ (Excel)
def document(doc_code: str) -> list[StockMove]:
    rows = list(reversed(moves(doc_code=doc_code)))
    if not rows:
        raise NotFound("ไม่พบใบส่งของ")
    return rows


def document_xlsx(rows: list[StockMove]) -> bytes:
    """รายการเครื่องให้ร้าน / บริษัทเซ็นรับ — ไม่มีราคา"""
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font

    first, wb = rows[0], Workbook()
    ws = wb.active
    ws.title = first.doc_code
    to = first.partner_name or first.repair.customer.full_name
    table = [[KINDS[first.kind], first.doc_code], ["ส่งให้", to],
             ["วันที่", format_thai_date(first.created_at)], ["จำนวน", f"{len(rows)} เครื่อง"],
             ["หมายเหตุ", first.note or "-"], [],
             ["ลำดับ", "เลขที่งาน", "รุ่น", "ความจุ", "สี", "SN", "IMEI", "อาการ"]]
    for n, m in enumerate(rows, start=1):
        r, d = m.repair, m.repair.device
        table.append([str(n), r.repair_code, d.model_name, d.capacity, d.color, d.serial_number,
                      " / ".join(x for x in (d.imei1, d.imei2) if x), symptoms(r)])
    for y, line in enumerate(table, start=1):
        for x, value in enumerate(line, start=1):
            cell = ws.cell(row=y, column=x, value=ILLEGAL_CHARACTERS_RE.sub(" ", value or ""))
            cell.data_type = "s"  # ข้อความเสมอ: IMEI ไม่ถูกปัดเลข และข้อความที่ขึ้นต้นด้วย = ไม่กลายเป็นสูตร
            cell.font = Font(bold=y in (1, 7))
    for col, width in zip("ABCDEFGH", (14, 16, 20, 10, 18, 18, 34, 50)):
        ws.column_dimensions[col].width = width
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def symptoms(repair: Repair) -> str:
    """อาการล่าสุด: ที่ติ๊กไว้ ไม่มีก็ใช้ที่บริษัทแจ้ง (เคสเคลม = อาการของรอบเคลม)"""
    claim = repair.open_claim
    if claim:
        return ", ".join(i["name"] for i in claim.items or []) or claim.symptom
    return ", ".join(i.description for i in repair.items) or repair.problem_description


