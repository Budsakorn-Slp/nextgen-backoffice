"""ตัวกรองงานซ่อมกลาง — ใช้ทั้งหน้ารายการและ Dashboard (ตัวเลขจึงตรงกันเสมอ)

ทุกค่าที่รับจาก query string ถูก parse เป็นชนิดที่ถูกต้อง ค่าผิดถูกตัดทิ้งเงียบ ๆ
(ไม่ error) และส่งเข้า SQL ผ่าน parameter binding เท่านั้น
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import selectinload

from app.core.normalize import normalize_phone, normalize_serial
from app.core.security import to_id
from app.core.timeutil import parse_thai_date, to_local, utcnow
from app.modules.customers.models import Customer
from app.modules.devices.models import Device, DeviceIdentifier
from app.modules.master_data.models import DeviceModel, QcPerson, RepairStatus
from app.modules.repairs.models import ImportBatch, Repair

STATES = ("open", "closed", "all")
SORTS = {
    "received_desc": (Repair.received_at.desc(), Repair.id.desc()),
    "received_asc": (Repair.received_at.asc(), Repair.id.asc()),
    "code_desc": (Repair.repair_code.desc(),),
    "status_changed": (Repair.status_changed_at.asc(), Repair.id.asc()),
    "price_desc": (func.coalesce(Repair.actual_price, Repair.estimated_price).desc(), Repair.id.desc()),
}
# แท็บหน้าภาพรวม: ทั้งหมด / กำลังซ่อม / รอดำเนินการ (งานเปิดที่ยังไม่เริ่มซ่อม ไม่รวมที่ส่งต่อ) / เกินกำหนด / เสร็จแล้ว / ส่งต่อร้านอื่น
TABS = ("all", "repairing", "waiting", "overdue", "done", "partner")
TAB_LABELS = {"all": "ทั้งหมด", "repairing": "กำลังซ่อม", "waiting": "รอดำเนินการ", "overdue": "เกินกำหนด",
              "done": "เสร็จแล้ว", "partner": "ส่งต่อร้านอื่น"}
REPAIRING, PARTNER = "REPAIRING", "PARTNER"


def apply_tab(stmt: Select, tab: str) -> Select:
    """เงื่อนไขของแท็บภาพรวม (statement ต้อง join RepairStatus แล้ว)"""
    if tab == "repairing":
        return stmt.where(RepairStatus.code == REPAIRING)
    if tab == "waiting":
        return stmt.where(RepairStatus.is_closed.is_(False), RepairStatus.code.not_in((REPAIRING, PARTNER)))
    if tab == "overdue":
        return stmt.where(RepairStatus.is_closed.is_(False), overdue_clause())
    if tab == "done":
        return stmt.where(RepairStatus.is_closed.is_(True))
    if tab == "partner":
        return stmt.where(RepairStatus.code == PARTNER)
    return stmt


MAX_RANGE_DAYS = 366


def _int(value) -> int | None:
    try:
        n = int(value)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _date(value) -> date | None:
    try:
        return parse_thai_date(value) if value else None
    except (ValueError, TypeError):
        return None


PICKS_MAX = 300  # เลือกรายเครื่องเองในเมนู Export ได้ครั้งละไม่เกิน


def parse_picks(raw, limit: int = PICKS_MAX) -> tuple[int, ...]:
    """เครื่องที่เลือกเอง ?picks=12.15.80 → (12, 15, 80) ไม่ซ้ำ · คั่นด้วยจุด (ไม่ถูกแปลงเป็น %2C ลิงก์จึงไม่ยาว)"""
    ids = (to_id(v) for v in re.split(r"[.,\s]+", str(raw or "")[:8000]))
    return tuple(dict.fromkeys(i for i in ids if i))[:limit]


def tz() -> ZoneInfo:
    return ZoneInfo(current_app.config["APP_TIMEZONE"])


def local_today() -> date:
    return to_local(utcnow()).date()


def utc_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """ช่วงวันตามเวลาไทย [start 00:00, end+1 00:00) → UTC naive"""
    z = tz()
    lo = datetime.combine(start, time.min, tzinfo=z).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    hi = datetime.combine(end + timedelta(days=1), time.min, tzinfo=z).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return lo, hi


def overdue_clause():
    """เลยกำหนดส่งแล้ว — เฉพาะงานที่ตั้งกำหนดส่งไว้ (ไม่มีค่าเริ่มต้น)"""
    return Repair.due_date < local_today()


def stale_cutoff(days: int) -> datetime:
    """รับเครื่องก่อนเวลานี้ = ค้างนาน (นับจากวันรับเครื่อง)"""
    return utcnow() - timedelta(days=days)


@dataclass
class RepairFilter:
    q: str = ""
    customer_id: int | None = None
    state: str = "open"
    status_id: int | None = None
    shop_id: int | None = None
    technician_id: int | None = None
    qc_id: int | None = None
    brand_id: int | None = None
    model_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    closed_from: date | None = None
    closed_to: date | None = None
    batch_id: int | None = None  # ล็อตของลูกค้า (ชุดนำเข้า)
    partner: str = ""  # เครื่องที่ส่งต่อไปอยู่กับช่าง / บริษัทนี้
    stale: bool = False
    mine: bool = False
    sort: str = "received_desc"

    @classmethod
    def from_args(cls, args, default_state: str = "open") -> RepairFilter:
        f = cls(
            q=(args.get("q") or "").strip()[:100],
            state=args.get("state") if args.get("state") in STATES else default_state,
            customer_id=_int(args.get("customer_id")),
            status_id=_int(args.get("status_id")),
            shop_id=_int(args.get("shop_id")),
            technician_id=_int(args.get("technician_id")),
            qc_id=_int(args.get("qc_id")),
            brand_id=_int(args.get("brand_id")),
            model_id=_int(args.get("model_id")),
            date_from=_date(args.get("date_from")),
            date_to=_date(args.get("date_to")),
            closed_from=_date(args.get("closed_from")),
            closed_to=_date(args.get("closed_to")),
            batch_id=_int(args.get("batch_id")),
            partner=" ".join((args.get("partner") or "").split())[:100],
            stale=args.get("stale") == "1",
            mine=args.get("mine") == "1",
            sort=args.get("sort") if args.get("sort") in SORTS else "received_desc",
        )
        if f.date_from and f.date_to and f.date_from > f.date_to:
            f.date_from, f.date_to = f.date_to, f.date_from
        if f.closed_from or f.closed_to:
            f.state = "closed"
        explicit_state = args.get("state") in STATES
        if f.status_id and not explicit_state:
            f.state = "all"  # แท็บสถานะ (ไม่ได้ระบุงานเปิด/ปิด) → ดูตามสถานะนั้นอย่างเดียว
        if f.batch_id and not explicit_state and not f.status_id:
            f.state = "all"  # ดูทั้งล็อต (ทั้งงานที่ยังเปิดและปิดแล้ว)
        if f.partner and not explicit_state:
            f.state = "all"
        if f.stale:
            f.state = "open"  # งานค้างเป็นงานเปิดเสมอ
        return f

    @property
    def advanced_count(self) -> int:
        """จำนวนตัวกรองขั้นสูงที่ใช้อยู่ (แสดงบนปุ่ม)"""
        return sum(bool(v) for v in (self.shop_id, self.technician_id, self.qc_id, self.brand_id, self.model_id, self.date_from, self.date_to,
                                     self.closed_from, self.closed_to, self.batch_id, self.stale, self.mine))

    def to_args(self, **override) -> dict:
        """dict สำหรับ url_for (ตัดค่าว่างออก)"""
        out = {}
        for fld in fields(self):
            v = override.get(fld.name, getattr(self, fld.name))
            if isinstance(v, bool):
                v = "1" if v else None
            elif isinstance(v, date):
                v = v.isoformat()
            if v not in (None, "") and not (fld.name == "sort" and v == "received_desc"):
                out[fld.name] = v
        return out

    def apply(self, stmt: Select, user_id: int | None, stale_days: int) -> Select:
        """เพิ่มเงื่อนไขให้ statement ที่ select จาก Repair แล้ว join RepairStatus และ Customer ไว้"""
        if self.q:
            q = self.q
            conds = [Repair.repair_code.startswith(q.upper(), autoescape=True), Repair.external_ref == q,
                     Customer.full_name.contains(q, autoescape=True),
                     Customer.customer_code.startswith(q, autoescape=True)]
            if all(ch.isdigit() or ch in " +-()" for ch in q):
                phone = normalize_phone(q)
                if phone and len(phone) >= 3:
                    conds += [Customer.phone_normalized.contains(phone),
                              Customer.alt_phone_normalized.contains(phone)]
            # รุ่น / สี / ความจุ / Model Number ของเครื่อง และชื่อผู้รับผิดชอบ (QC)
            text_cols = (DeviceModel.name, Device.model_text, Device.color, Device.capacity, Device.model_number)
            conds.append(Repair.device_id.in_(
                select(Device.id).outerjoin(DeviceModel, DeviceModel.id == Device.model_id)
                .where(or_(*(c.contains(q, autoescape=True) for c in text_cols)))))
            conds.append(Repair.qc_id.in_(select(QcPerson.id).where(QcPerson.name.contains(q, autoescape=True))))
            from app.modules.repairs import import_lots

            conds.append(Repair.import_batch_id.in_(import_lots.search_ids(q)))  # ชื่อล็อตของลูกค้า / หัวชีต / รหัส IMP
            m = re.fullmatch(r"\s*(?:ล็อต|lot)?\s*(.+?)\s*[/#]\s*(\d{1,5})\s*", q, re.I)
            if m:  # ล็อต / ลำดับ เช่น 70/3 · ล็อต 70 #3 · IMP691215-0001/3
                name = m.group(1)
                names = {name, f"ล็อต {name}", f"ล็อต{name}", f"Lot {name}", f"lot {name}", f"LOT {name}"}
                lot_match = [ImportBatch.lot_ref.in_(names), ImportBatch.batch_code == name, ImportBatch.lot_key == name.lower()]
                rnd = re.fullmatch(r"(.+?)\s*-\s*(\d{1,3})", name)
                if rnd:  # 70-2/3 = ล็อต 70 รอบ 2 ลำดับ 3 (รอบ 1 = นำเข้าครั้งแรก)
                    first = int(rnd.group(2)) == 1
                    lot_match.append(and_(ImportBatch.lot_key == rnd.group(1).lower(),
                                          or_(ImportBatch.lot_round == int(rnd.group(2)),
                                              ImportBatch.lot_round.is_(None)) if first
                                          else ImportBatch.lot_round == int(rnd.group(2))))
                if name.isdigit():  # เลขล็อตอยู่ในชื่อยาว เช่น "ส่งซ่อมYB ล็อต 70 26/11/69"
                    lot_match.append(ImportBatch.lot_ref.regexp_match(f"(^|[^0-9/]){name}([^0-9/]|$)"))
                conds.append(Repair.id.in_(
                    select(Repair.id).join(ImportBatch, ImportBatch.id == Repair.import_batch_id)
                    .where(Repair.sheet_seq == int(m.group(2)), or_(*lot_match))))
            if "-" in q:  # รหัสล็อต / รหัสเคส / เลขเคสภายนอก-วันที่ (เก็บหลังบ้าน ค้นหาได้แต่ไม่แสดง)
                from app.modules.repairs import lots

                conds.append(Repair.id.in_(lots.repair_ids_for(q)))
            ident = normalize_serial(q)
            if ident and len(ident) >= 4:
                conds.append(Repair.device_id.in_(
                    select(DeviceIdentifier.device_id).where(DeviceIdentifier.value_normalized.contains(ident))))
            stmt = stmt.where(or_(*conds))
        stmt = stmt.where(Repair.is_active.is_(True))  # งานที่ลบแล้วไม่ใช้งาน — ไม่ขึ้นทั้งในรายการและผลค้นหา (ดูย้อนหลังได้ในประวัติการใช้งาน)
        if self.state == "open":
            stmt = stmt.where(RepairStatus.is_closed.is_(False))
            # เครื่องที่ส่งต่อไม่อยู่ในมือเรา → ไม่นับรวม (ดูที่แท็บส่งต่อร้านอื่น) · ค้นหา / ดูงานค้างนาน ยังต้องเจอ
            if not (self.q or self.status_id or self.partner or self.stale):
                stmt = stmt.where(RepairStatus.code != PARTNER)
        elif self.state == "closed" and not (self.closed_from or self.closed_to):  # มีช่วงวันที่ปิด → ดูวันที่ปิดด้านล่าง
            stmt = stmt.where(RepairStatus.is_closed.is_(True))
        if self.status_id:
            stmt = stmt.where(Repair.status_id == self.status_id)
        if self.partner:
            stmt = stmt.where(RepairStatus.code == PARTNER, Repair.partner_name == self.partner)
        if self.customer_id:
            stmt = stmt.where(Repair.customer_id == self.customer_id)
        if self.shop_id:
            stmt = stmt.where(Repair.repair_shop_id == self.shop_id)
        if self.batch_id:
            stmt = stmt.where(Repair.import_batch_id == self.batch_id)
        if self.technician_id:
            stmt = stmt.where(Repair.technician_id == self.technician_id)
        if self.qc_id:
            stmt = stmt.where(Repair.qc_id == self.qc_id)
        if self.brand_id or self.model_id:
            dev = select(Device.id)
            if self.brand_id:
                dev = dev.where(Device.brand_id == self.brand_id)
            if self.model_id:
                dev = dev.where(Device.model_id == self.model_id)
            stmt = stmt.where(Repair.device_id.in_(dev))
        if self.date_from or self.date_to:
            start = self.date_from or (self.date_to - timedelta(days=MAX_RANGE_DAYS))
            end = self.date_to or local_today()
            lo, hi = utc_bounds(start, end)
            stmt = stmt.where(Repair.received_at >= lo, Repair.received_at < hi)
        if self.closed_from or self.closed_to:
            start = self.closed_from or (self.closed_to - timedelta(days=MAX_RANGE_DAYS))
            lo, hi = utc_bounds(start, self.closed_to or local_today())
            stmt = stmt.where(Repair.closed_at >= lo, Repair.closed_at < hi)
        if self.stale:
            stmt = stmt.where(RepairStatus.is_closed.is_(False), Repair.received_at < stale_cutoff(stale_days))
        if self.mine and user_id:
            stmt = stmt.where(or_(Repair.technician_user_id == user_id, Repair.received_by_id == user_id))
        return stmt

    def order(self, stmt: Select) -> Select:
        if self.batch_id and self.sort == "received_desc":  # ดูทีละล็อต: เรียงตามลำดับในชีต (1, 2, 3 …)
            return stmt.order_by(Repair.sheet_seq.asc(), Repair.id.asc())
        return stmt.order_by(*SORTS[self.sort])


def list_options() -> tuple:
    """หน้ารายการแสดงอาการที่ YB ตรวจ (ชื่อรายการซ่อม) → โหลดรายการของทั้งหน้าใน query เดียว"""
    return (selectinload(Repair.items), selectinload(Repair.import_batch))


def base_stmt() -> Select:
    return select(Repair).join(Repair.status).join(Customer, Customer.id == Repair.customer_id)
