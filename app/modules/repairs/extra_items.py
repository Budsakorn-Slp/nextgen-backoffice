"""รายการเพิ่มเติม (นอกใบราคา) ที่พิมพ์เองในงาน: ทุกงานมีอะไรบ้าง กี่ครั้ง รวมเท่าไร และอยู่เครื่องไหน

รายการเพิ่มเติม = RepairItem ที่ไม่ได้ผูกกับอาการในใบราคา (fault_type_id ว่าง)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import Select, func, select

from app.extensions import db
from app.modules.repairs.filters import RepairFilter, base_stmt
from app.modules.repairs.models import Repair, RepairItem

SUGGEST = 50
# เทียบตัวอักษรตรงตัว: collation ปกติของฐานข้อมูลมองข้ามวรรณยุกต์ ("ปู" = "ปู่")
_EXACT = RepairItem.description.collate("utf8mb4_bin")


def key(name: str | None) -> str:
    """ชื่อที่ถือว่าเป็นรายการเดียวกัน: ไม่สนช่องว่างเกินและตัวพิมพ์เล็ก/ใหญ่"""
    return " ".join((name or "").split()).casefold()


@dataclass
class Group:
    name: str  # แบบที่พิมพ์บ่อยที่สุด
    times: int = 0
    unpriced: int = 0  # ยังไม่ใส่ราคา
    total: Decimal = Decimal("0")
    names: list[str] = field(default_factory=list)  # ทุกแบบที่พิมพ์


def _items(stmt: Select) -> Select:
    return stmt.join(RepairItem, RepairItem.repair_id == Repair.id).where(RepairItem.fault_type_id.is_(None))


def _filtered(f: RepairFilter) -> Select:
    return _items(f.apply(base_stmt(), None, 0))


def groups(f: RepairFilter) -> list[Group]:
    """รวมตามชื่อรายการ — ใช้บ่อยสุดอยู่บน"""
    n = func.count(RepairItem.id)
    rows = db.session.execute(
        _filtered(f).with_only_columns(_EXACT, n, func.count(RepairItem.price), func.sum(RepairItem.price))
        .order_by(None).group_by(_EXACT).order_by(n.desc(), _EXACT)).all()
    out: dict[str, Group] = {}
    for name, times, priced, total in rows:
        g = out.setdefault(key(name), Group(" ".join(name.split())))
        g.times += times
        g.unpriced += times - priced
        g.total += total or 0
        g.names.append(name)
    return sorted(out.values(), key=lambda g: (-g.times, -g.total, g.name))


def job_count(f: RepairFilter) -> int:
    """จำนวนงานที่มีรายการเพิ่มเติม (งานหนึ่งมีหลายรายการ นับครั้งเดียว)"""
    return db.session.execute(_filtered(f).with_only_columns(func.count(Repair.id.distinct())).order_by(None)).scalar() or 0


def lines_stmt(f: RepairFilter, names: list[str]) -> Select:
    """ทีละรายการของชื่อที่เลือก (รับเครื่องล่าสุดก่อน)"""
    ids = _filtered(f).with_only_columns(RepairItem.id).where(_EXACT.in_(names)).order_by(None)
    return (select(RepairItem).join(Repair, Repair.id == RepairItem.repair_id).where(RepairItem.id.in_(ids))
            .order_by(Repair.received_at.desc(), Repair.id.desc(), RepairItem.sort_order))


def jobs_of(items: list[RepairItem]) -> dict[int, Repair]:
    ids = {i.repair_id for i in items}
    return {r.id: r for r in db.session.execute(select(Repair).where(Repair.id.in_(ids))).unique().scalars()} if ids else {}


def suggestions(limit: int = SUGGEST) -> list[str]:
    """ชื่อที่เคยพิมพ์ (ใช้บ่อยก่อน) — ให้เลือกตอนพิมพ์ ชื่อจะได้ตรงกันทุกครั้ง"""
    n = func.count(RepairItem.id)
    rows = db.session.execute(
        _items(select(_EXACT).select_from(Repair)).where(Repair.is_active.is_(True))
        .group_by(_EXACT).order_by(n.desc(), _EXACT).limit(limit * 2)).scalars()
    seen: dict[str, str] = {}
    for name in rows:
        seen.setdefault(key(name), " ".join(name.split()))
    return list(seen.values())[:limit]
