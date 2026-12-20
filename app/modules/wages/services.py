"""รายได้ช่าง = ผลรวมค่าแรงของงานที่ช่างปิด

- ตั้งค่าแรงเป็นบาท ต่อช่าง × รายการซ่อม (รายการเดียวกับใบราคา เพิ่มรายการที่ใบราคา = มีให้ตั้งที่นี่ทันที)
- ปิดงาน → ล็อกค่าแรง ณ วันปิด แก้อัตราทีหลังงานเก่าไม่เปลี่ยน ยกเว้นงานที่ยังไม่มีค่าแรง จะเติมให้
- ปิดแบบ "ซ่อมไม่สำเร็จ" และงานที่ส่งต่อให้ร้านอื่นซ่อม ไม่มีค่าแรง · งานเคลมไม่เพิ่มและไม่หักค่าแรงรอบแรก
  · เปิดงานอีกครั้ง / ลบงาน → ไม่นับ
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select, update

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import NotFound
from app.extensions import db
from app.modules.master_data.models import Closer, FaultType, ModelFaultPrice, RepairStatus
from app.modules.master_data.services import named_list, parse_price
from app.modules.repairs.models import Repair, StockMove
from app.modules.wages.models import CloserWage, RepairWage

UNPAID_STATUS = "CLOSED_FAIL"
ZERO = Decimal("0")


# ---------------------------------------------------------------- ค่าแรงของงาน
def sync(repair: Repair) -> None:
    """ให้ค่าแรงของงานตรงกับสถานะ คนปิดงาน และรายการซ่อมปัจจุบัน — เรียกภายใน transaction ของงานซ่อม

    รายการเดิมของช่างคนเดิมใช้ตัวเลขที่ล็อกไว้ รายการใหม่ใช้อัตราปัจจุบัน
    """
    db.session.flush()
    old = list(db.session.execute(select(RepairWage).where(RepairWage.repair_id == repair.id)
                                  .order_by(RepairWage.id)).scalars())
    wanted: list[tuple[int | None, str]] = []
    if repair.is_closed and repair.closer_id and repair.status.code != UNPAID_STATUS and not _by_partner(repair):
        wanted = ([(i.fault_type_id, i.description) for i in repair.items]
                  or [(None, (repair.problem_description or "-")[:255])])
    if [(repair.closer_id, *w) for w in wanted] == [(w.closer_id, w.fault_type_id, w.description) for w in old]:
        return
    locked: dict[int, list[Decimal]] = {}
    for w in old:
        if w.closer_id == repair.closer_id and w.fault_type_id and w.amount is not None:
            locked.setdefault(w.fault_type_id, []).append(w.amount)
        db.session.delete(w)
    rates = rates_of(repair.closer_id) if wanted else {}
    for fault_id, description in wanted:
        amount = locked[fault_id].pop(0) if locked.get(fault_id) else rates.get(fault_id)
        db.session.add(RepairWage(repair_id=repair.id, closer_id=repair.closer_id, fault_type_id=fault_id,
                                  description=description, amount=amount))
    db.session.flush()


def _by_partner(repair: Repair) -> bool:
    return db.session.execute(select(StockMove.id).where(StockMove.repair_id == repair.id, StockMove.kind == "TO_PARTNER")
                              .limit(1)).scalar() is not None


# ---------------------------------------------------------------- อัตราค่าแรง
def rates_of(closer_id: int) -> dict[int, Decimal]:
    return {f: a for f, a in db.session.execute(
        select(CloserWage.fault_type_id, CloserWage.amount).where(CloserWage.closer_id == closer_id))}


def rate_table() -> dict[tuple[int, int], Decimal]:
    """{(รายการซ่อม, ช่าง): บาท}"""
    return {(r.fault_type_id, r.closer_id): r.amount for r in db.session.execute(select(CloserWage)).scalars()}


def price_ranges() -> dict[int, tuple[Decimal, Decimal]]:
    """ค่าซ่อมต่ำสุด–สูงสุดของแต่ละรายการในใบราคาทุกบริษัท (แสดงเทียบตอนตั้งค่าแรง)"""
    return {f: (lo, hi) for f, lo, hi in db.session.execute(
        select(ModelFaultPrice.fault_type_id, func.min(ModelFaultPrice.price), func.max(ModelFaultPrice.price))
        .group_by(ModelFaultPrice.fault_type_id))}


def _plain(amount: Decimal | None) -> str | None:
    return None if amount is None else f"{amount:.2f}"


def save_rates(raw: dict[tuple[int, int], str], actor_id: int | None) -> int:
    """บันทึกค่าแรงหลายช่องทีเดียว {(รายการซ่อม, ช่าง): บาท} ช่องว่าง = ยังไม่ตั้ง · ผิดช่องเดียว = ไม่บันทึกเลย"""
    wanted = {k: parse_price(v) for k, v in raw.items()}
    faults = dict(db.session.execute(select(FaultType.id, FaultType.name)
                                     .where(FaultType.id.in_({f for f, _ in wanted}))).all())
    people = dict(db.session.execute(select(Closer.id, Closer.name)
                                     .where(Closer.id.in_({c for _, c in wanted}))).all())
    before, after = {}, {}
    with transaction():
        current = {(r.fault_type_id, r.closer_id): r
                   for r in db.session.execute(select(CloserWage).with_for_update()).scalars()}
        for (fault_id, closer_id), new in sorted(wanted.items(), key=lambda kv: kv[0]):
            if fault_id not in faults or closer_id not in people:
                continue
            row = current.get((fault_id, closer_id))
            old = row.amount if row else None
            if old == new:
                continue
            key = f"{people[closer_id]} · {faults[fault_id]}"
            before[key], after[key] = _plain(old), _plain(new)
            if new is None:
                db.session.delete(row)
                continue
            if row:
                row.amount, row.updated_by_id = new, actor_id
            else:
                db.session.add(CloserWage(closer_id=closer_id, fault_type_id=fault_id, amount=new,
                                          updated_by_id=actor_id))
            # งานที่ปิดไปก่อนตั้งค่าแรง → เติมให้ (งานที่มีตัวเลขแล้วไม่แตะ)
            db.session.execute(update(RepairWage).where(
                RepairWage.closer_id == closer_id, RepairWage.fault_type_id == fault_id,
                RepairWage.amount.is_(None)).values(amount=new).execution_options(synchronize_session=False))
        if after:
            audit.log(AuditAction.UPDATE, "closer_wage", None, before=before, after=after, actor_id=actor_id,
                      only_changes=False, summary=f"แก้ค่าแรงช่าง {len(after)} ช่อง")
    return len(after)


# ---------------------------------------------------------------- รายได้
@dataclass
class Work:
    """ประเภทงานหนึ่งของช่าง"""
    name: str
    count: int = 0
    amount: Decimal = ZERO
    missing: int = 0  # ครั้งที่ยังไม่มีค่าแรง


@dataclass
class Job:
    repair: Repair
    price: Decimal | None
    rows: list[RepairWage] = field(default_factory=list)

    @property
    def amount(self) -> Decimal:
        return sum((r.amount or ZERO for r in self.rows), ZERO)


@dataclass
class Person:
    closer: Closer
    jobs: dict[int, Job] = field(default_factory=dict)
    works: dict[object, Work] = field(default_factory=dict)

    @property
    def amount(self) -> Decimal:
        return sum((w.amount for w in self.works.values()), ZERO)

    @property
    def price(self) -> Decimal:
        return sum((j.price or ZERO for j in self.jobs.values()), ZERO)

    @property
    def rest(self) -> Decimal:
        return self.price - self.amount

    @property
    def missing(self) -> int:
        return sum(w.missing for w in self.works.values())


def parse_month(text: str | None, today: date) -> date:
    """'2026-12' → วันที่ 1 ของเดือน (ผิดรูปแบบ / อนาคต = เดือนนี้)"""
    this = today.replace(day=1)
    try:
        month = date.fromisoformat(f"{text}-01")
    except ValueError:
        return this
    return month if months(today)[-1] <= month <= this else this


def months(today: date, count: int = 24) -> list[date]:
    out = [today.replace(day=1)]
    while len(out) < count:
        out.append((out[-1] - timedelta(days=1)).replace(day=1))
    return out


def _closed_in(month: date) -> list:
    from app.modules.repairs.filters import utc_bounds

    end = (month + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    lo, hi = utc_bounds(month, end)
    return [Repair.is_active.is_(True), Repair.closed_at >= lo, Repair.closed_at < hi]


def income(month: date, closer_id: int | None = None) -> list[Person]:
    """รายได้ของช่างในเดือน (นับจากวันที่ปิดงาน) รายได้มากก่อน — รวมช่างที่ใช้งานอยู่แต่ยังไม่มีงาน"""
    from app.modules.repairs.export import final_price

    stmt = (select(RepairWage, Repair).join(Repair, Repair.id == RepairWage.repair_id).where(*_closed_in(month))
            .order_by(Repair.closed_at.desc(), Repair.id.desc(), RepairWage.id))
    if closer_id is None:
        people = {c.id: Person(c) for c in named_list("closer", active_only=True)}
    else:
        closer = db.session.get(Closer, closer_id)
        if closer is None:
            raise NotFound("ไม่พบช่าง")
        people = {closer.id: Person(closer)}
        stmt = stmt.where(RepairWage.closer_id == closer_id)
    for row, repair in db.session.execute(stmt).unique():
        person = people.setdefault(row.closer_id, Person(row.closer))
        job = person.jobs.setdefault(repair.id, Job(repair, final_price(repair)))
        job.rows.append(row)
        name = row.fault_type.name if row.fault_type else "ยังไม่ระบุรายการซ่อม"
        work = person.works.setdefault(row.fault_type_id, Work(name))
        work.count += 1
        work.amount += row.amount or ZERO
        work.missing += row.amount is None
    for p in people.values():
        p.works = dict(sorted(p.works.items(), key=lambda kv: (-kv[1].amount, -kv[1].count)))
    return sorted(people.values(), key=lambda p: (-p.amount, -len(p.jobs), p.closer.sort_order))


def unassigned(month: date) -> int:
    """งานที่ปิดสำเร็จในเดือนแต่ไม่ได้เลือกคนปิดงาน → ไม่มีใครได้ค่าแรง"""
    return db.session.execute(
        select(func.count(Repair.id)).join(RepairStatus, RepairStatus.id == Repair.status_id)
        .where(*_closed_in(month), Repair.closer_id.is_(None), RepairStatus.code != UNPAID_STATUS)).scalar() or 0
