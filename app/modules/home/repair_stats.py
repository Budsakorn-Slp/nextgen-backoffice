"""สถิติงานซ่อมสำหรับ Dashboard — aggregate ใน SQL ทั้งหมด

ตัวเลข 2 แบบ
- ณ ปัจจุบัน (ไม่ขึ้นกับช่วงวันที่): งานเปิด แยกสถานะ, งานค้างนาน, รับวันนี้
- ในช่วงที่เลือก: รับเข้า, ปิดงาน, กราฟตามเวลา, ตารางตามผู้ดูแล
ทุก query ใช้ขอบเขต (ร้าน / ผู้ดูแล / งานของฉัน) ชุดเดียวกัน
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import and_, case, func, or_, select

from app.extensions import db
from app.modules.master_data.models import RepairStatus
from app.modules.repairs.filters import MAX_RANGE_DAYS, local_today, stale_cutoff, utc_bounds
from app.modules.repairs.models import Repair
from app.modules.users.models import User

THAI_OFFSET = "+07:00"
DAILY_MAX_DAYS = 62
PRESETS = {"7": "7 วัน", "30": "30 วัน", "90": "90 วัน", "month": "เดือนนี้"}


@dataclass
class Scope:
    shop_id: int | None = None
    technician_id: int | None = None
    mine_user_id: int | None = None

    def conditions(self) -> list:
        conds = []
        if self.shop_id:
            conds.append(Repair.repair_shop_id == self.shop_id)
        if self.technician_id:
            conds.append(Repair.technician_id == self.technician_id)
        if self.mine_user_id:
            conds.append(or_(Repair.technician_id == self.mine_user_id, Repair.received_by_id == self.mine_user_id))
        return conds


@dataclass
class Period:
    start: date
    end: date
    key: str = "30"

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def monthly(self) -> bool:
        return self.days > DAILY_MAX_DAYS

    @classmethod
    def from_args(cls, key: str | None, date_from: date | None, date_to: date | None) -> Period:
        today = local_today()
        if date_from or date_to:
            end = min(date_to or today, today)
            start = date_from or end - timedelta(days=29)
            if start > end:
                start, end = end, start
            start = max(start, end - timedelta(days=MAX_RANGE_DAYS - 1))
            return cls(start, end, "custom")
        if key == "month":
            return cls(today.replace(day=1), today, "month")
        days = {"7": 7, "30": 30, "90": 90}.get(key or "", 30)
        return cls(today - timedelta(days=days - 1), today, str(days))


@dataclass
class Stats:
    total: int = 0
    open_total: int = 0
    received_today: int = 0
    stale: int = 0
    by_code: dict[str, int] = field(default_factory=dict)      # งานเปิดแยกตาม code สถานะ
    open_by_status: list[tuple[RepairStatus, int]] = field(default_factory=list)
    received_period: int = 0
    closed_period: int = 0
    closed_period_by_status: list[tuple[RepairStatus, int]] = field(default_factory=list)
    series: dict = field(default_factory=dict)
    by_technician: list[dict] = field(default_factory=list)


def _local(col):
    return func.convert_tz(col, "+00:00", THAI_OFFSET)


def _buckets(period: Period) -> list[date]:
    if period.monthly:
        out, d = [], period.start.replace(day=1)
        while d <= period.end:
            out.append(d)
            d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        return out
    return [period.start + timedelta(days=i) for i in range(period.days)]


def _bucket_expr(col, monthly: bool):
    return func.date_format(_local(col), "%Y-%m-01" if monthly else "%Y-%m-%d")


def _count_by_bucket(col, period: Period, conds: list) -> dict[date, int]:
    lo, hi = utc_bounds(period.start, period.end)
    bucket = _bucket_expr(col, period.monthly)
    rows = db.session.execute(
        select(bucket, func.count(Repair.id)).select_from(Repair)
        .where(col >= lo, col < hi, *conds).group_by(bucket)
    ).all()
    return {date.fromisoformat(str(k)): int(n) for k, n in rows}


def compute(scope: Scope, period: Period, stale_days: int) -> Stats:
    conds = scope.conditions()
    st = Stats()
    statuses = {s.id: s for s in db.session.execute(select(RepairStatus)).scalars()}

    # ---- ณ ปัจจุบัน: นับตามสถานะ (ครั้งเดียว) + งานค้าง + รับวันนี้
    cutoff = stale_cutoff(stale_days)
    t_lo, t_hi = utc_bounds(local_today(), local_today())
    rows = db.session.execute(
        select(Repair.status_id, func.count(Repair.id),
               func.sum(case((Repair.received_at < cutoff, 1), else_=0)),
               func.sum(case((and_(Repair.received_at >= t_lo, Repair.received_at < t_hi), 1), else_=0)))
        .where(*conds).group_by(Repair.status_id)
    ).all()
    for status_id, n, stale_n, today_n in rows:
        s = statuses[status_id]
        st.total += n
        st.received_today += int(today_n or 0)
        if not s.is_closed:
            st.open_total += n
            st.stale += int(stale_n or 0)
            st.by_code[s.code] = n
            st.open_by_status.append((s, n))
    st.open_by_status.sort(key=lambda x: (x[0].sort_order, x[0].id))

    # ---- ในช่วงที่เลือก
    lo, hi = utc_bounds(period.start, period.end)
    st.received_period = db.session.execute(
        select(func.count(Repair.id)).where(Repair.received_at >= lo, Repair.received_at < hi, *conds)
    ).scalar_one()
    closed_rows = db.session.execute(
        select(Repair.status_id, func.count(Repair.id))
        .join(RepairStatus, RepairStatus.id == Repair.status_id)
        .where(RepairStatus.is_closed.is_(True), Repair.closed_at >= lo, Repair.closed_at < hi, *conds)
        .group_by(Repair.status_id)
    ).all()
    st.closed_period_by_status = sorted(((statuses[s], int(n)) for s, n in closed_rows),
                                        key=lambda x: (x[0].sort_order, x[0].id))
    st.closed_period = sum(n for _, n in st.closed_period_by_status)

    buckets = _buckets(period)
    received = _count_by_bucket(Repair.received_at, period, conds)
    closed = _count_by_bucket(Repair.closed_at, period,
                              conds + [Repair.status_id.in_([s.id for s in statuses.values() if s.is_closed])])
    st.series = {
        "monthly": period.monthly,
        "buckets": buckets,
        "received": [received.get(b, 0) for b in buckets],
        "closed": [closed.get(b, 0) for b in buckets],
    }

    # ---- ตามผู้ดูแลงาน
    closed_ids = [s.id for s in statuses.values() if s.is_closed] or [0]
    is_open = Repair.status_id.notin_(closed_ids)
    tech_rows = db.session.execute(
        select(Repair.technician_id,
               func.sum(case((is_open, 1), else_=0)),
               func.sum(case((and_(is_open, Repair.received_at < cutoff), 1), else_=0)),
               func.sum(case((and_(Repair.received_at >= lo, Repair.received_at < hi), 1), else_=0)),
               func.sum(case((and_(Repair.status_id.in_(closed_ids), Repair.closed_at >= lo,
                                   Repair.closed_at < hi), 1), else_=0)))
        .where(*conds).group_by(Repair.technician_id)
    ).all()
    users = {u.id: u for u in db.session.execute(
        select(User).where(User.id.in_([r[0] for r in tech_rows if r[0]]))).scalars()}
    for tech_id, open_n, stale_n, recv_n, closed_n in tech_rows:
        row = {"id": tech_id, "name": users[tech_id].full_name if tech_id in users else "ยังไม่ระบุผู้ดูแล",
               "open": int(open_n or 0), "stale": int(stale_n or 0), "received": int(recv_n or 0),
               "closed": int(closed_n or 0)}
        if any(row[k] for k in ("open", "stale", "received", "closed")):
            st.by_technician.append(row)
    st.by_technician.sort(key=lambda r: (r["id"] is None, -r["open"], r["name"]))
    return st
