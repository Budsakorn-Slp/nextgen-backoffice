"""รายได้ช่าง = ผลรวมค่าแรงของงานที่ช่างปิด

- ตั้งค่าแรงเป็นบาท ต่อช่าง × รายการซ่อม (รายการเดียวกับใบราคา เพิ่มรายการที่ใบราคา = มีให้ตั้งที่นี่ทันที)
- ปิดงาน → ล็อกค่าแรง ณ วันปิด แก้อัตราทีหลังงานเก่าไม่เปลี่ยน ยกเว้นงานที่ยังไม่มีค่าแรง (เติมให้)
  และงานที่ปิดในเดือนนี้ ถ้าติ๊ก "ปรับงานที่ปิดแล้วในเดือนนี้ด้วย" ตอนบันทึก (apply_to_month)
- ปิดแบบ "ซ่อมไม่สำเร็จ" และงานที่ส่งต่อให้ร้านอื่นซ่อม ไม่มีค่าแรง · งานเคลมไม่เพิ่มและไม่หักค่าแรงรอบแรก
  · เปิดงานอีกครั้ง / ลบงาน → ไม่นับ
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import selectinload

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


def apply_to_month(today: date, actor_id: int | None) -> int:
    """ปรับค่าแรงของงานที่ปิดในเดือนนี้ให้ตรงกับอัตราปัจจุบัน → จำนวนงานที่เปลี่ยน (เดือนก่อน ๆ คงยอดเดิม)"""
    rates, jobs, before, after = rate_table(), set(), {}, {}
    with transaction():
        rows = db.session.execute(select(RepairWage, Repair.repair_code).join(Repair, Repair.id == RepairWage.repair_id)
                                  .where(*_closed_in(today.replace(day=1)), RepairWage.fault_type_id.is_not(None))
                                  .with_for_update(of=RepairWage)).all()
        for wage, code in rows:
            new = rates.get((wage.fault_type_id, wage.closer_id))
            if new is None or new == wage.amount:
                continue
            key = f"{code} · {wage.description}"
            before[key], after[key] = _plain(wage.amount), _plain(new)
            wage.amount = new
            jobs.add(wage.repair_id)
        if jobs:
            audit.log(AuditAction.UPDATE, "repair_wage", None, before=before, after=after, actor_id=actor_id,
                      only_changes=False, summary=f"ปรับค่าแรงงานที่ปิดในเดือนนี้ {len(jobs)} งาน")
    return len(jobs)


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


def month_end(month: date) -> date:
    return (month + timedelta(days=32)).replace(day=1) - timedelta(days=1)


DAY, MONTH, RANGE = "day", "month", "range"
MAX_DAYS = 366  # เลือกวันเองได้ไม่เกิน 1 ปี


@dataclass
class Period:
    """ช่วงวันที่ปิดงานที่ใช้คิดรายได้: รายวัน / รายเดือน / เลือกวันเอง"""
    kind: str
    start: date
    end: date

    @property
    def args(self) -> dict[str, str]:
        """query string ของช่วงนี้ (ใช้ต่อท้ายลิงก์ไปหน้าช่างแต่ละคน)"""
        if self.kind == DAY:
            return {"period": DAY, "day": self.start.isoformat()}
        if self.kind == RANGE:
            return {"period": RANGE, "date_from": self.start.isoformat(), "date_to": self.end.isoformat()}
        return {"month": self.start.strftime("%Y-%m")}

    def shift(self, step: int, today: date) -> dict[str, str] | None:
        """ลิงก์ วัน/เดือน ก่อนหน้า (-1) หรือถัดไป (+1) — ไม่ไปอนาคต และไม่เกินรายการเดือนที่เลือกได้"""
        if self.kind == DAY:
            day = self.start + timedelta(days=step)
            return None if day > today or day < months(today)[-1] else Period(DAY, day, day).args
        if self.kind == MONTH:
            month = (self.start - timedelta(days=1)).replace(day=1) if step < 0 else month_end(self.start) + timedelta(days=1)
            return None if month > today or month < months(today)[-1] else Period(MONTH, month, month_end(month)).args
        return None


def _day(text: str | None) -> date | None:
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def parse_period(args, today: date) -> Period:
    """อ่านช่วงจาก query string — ค่าผิดรูปแบบ / อนาคต ถอยกลับเป็นค่าที่ใช้ได้ (ไม่ขึ้นเออเร่อ)

    period=day&day=2026-12-21 · month=2026-12 (ค่าเริ่มต้น) · period=range&date_from=…&date_to=…
    """
    kind = args.get("period")
    oldest = months(today)[-1]
    if kind == DAY:
        day = _day(args.get("day"))
        day = day if day and oldest <= day <= today else today
        return Period(DAY, day, day)
    if kind == RANGE:
        lo, hi = _day(args.get("date_from")), _day(args.get("date_to"))
        hi = min(hi or today, today)
        lo = lo or hi.replace(day=1)
        if lo > hi:
            lo, hi = hi, lo
        lo = max(lo, oldest, hi - timedelta(days=MAX_DAYS - 1))
        return Period(RANGE, lo, hi)
    month = parse_month(args.get("month"), today)
    return Period(MONTH, month, month_end(month))


def _closed_in(start: date, end: date | None = None) -> list:
    from app.modules.repairs.filters import utc_bounds

    lo, hi = utc_bounds(start, end or month_end(start))
    return [Repair.is_active.is_(True), Repair.closed_at >= lo, Repair.closed_at < hi]


def income(start: date, closer_id: int | None = None, end: date | None = None) -> list[Person]:
    """รายได้ของช่างที่ปิดงานในช่วง start–end (ไม่ใส่ end = ทั้งเดือนของ start) รายได้มากก่อน
    — รวมช่างที่ใช้งานอยู่แต่ยังไม่มีงาน"""
    from app.modules.repairs.export import final_price

    stmt = (select(RepairWage, Repair).join(Repair, Repair.id == RepairWage.repair_id).where(*_closed_in(start, end))
            .order_by(Repair.closed_at.desc(), Repair.id.desc(), RepairWage.id)
            .options(selectinload(Repair.import_batch)))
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


def unassigned(start: date, end: date | None = None) -> int:
    """งานที่ปิดสำเร็จในช่วงแต่ไม่ได้เลือกคนปิดงาน → ไม่มีใครได้ค่าแรง"""
    return db.session.execute(
        select(func.count(Repair.id)).join(RepairStatus, RepairStatus.id == Repair.status_id)
        .where(*_closed_in(start, end), Repair.closer_id.is_(None), RepairStatus.code != UNPAID_STATUS)).scalar() or 0
