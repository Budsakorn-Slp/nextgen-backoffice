"""ใบสรุปรายการซ่อม (A4 แนวตั้ง แบบใบเสนอราคา)

ค่าเริ่มต้น = งานที่ปิดแล้ว (สรุปค่าซ่อม) · เลือกสถานะอื่นได้ เช่น "รับเครื่องแล้ว" ไว้สรุปตอนรับเครื่อง
เลือกบริษัท ช่วงวันที่ (ปิดงาน / รับเครื่อง) สถานะ ฯลฯ → รายการเครื่อง รายละเอียดการซ่อม ราคา และยอดรวม (เลือกคิด VAT ได้)
พิมพ์ / บันทึกเป็น PDF จากเบราว์เซอร์ (หน้าตัวอย่างคือหน้าที่พิมพ์ออกมาจริง) หรือดาวน์โหลด CSV ชุดเดียวกัน
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from app.core.timeutil import format_thai_date
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import export
from app.modules.repairs.filters import RepairFilter, _date, base_stmt, local_today
from app.modules.repairs.models import Repair

MAX_ROWS = 500
# คอลัมน์ที่เลือกแสดงได้ (ลำดับ เลขที่งาน เครื่อง และราคา แสดงเสมอ)
COLUMNS = {
    "sn": "SN / IMEI",
    "detail": "รายละเอียดการซ่อม",
    "result": "สถานะ / ผลการซ่อม",
    "received": "วันที่รับเครื่อง",
    "closed": "วันที่ปิดงาน",
    "owner": "ผู้รับผิดชอบ",
    "soh": "SOH / ORI-NON",
}
DEFAULT_COLUMNS = ("sn", "detail", "result", "closed")
SCOPE_CLOSED, SCOPE_ALL = "", "all"  # ค่า status ในฟอร์ม: "" = งานที่ปิดแล้วทั้งหมด, "all" = ทุกสถานะ, ตัวเลข = สถานะนั้น
DATE_BASES = {"closed": "วันที่ปิดงาน", "received": "วันที่รับเครื่อง"}
VAT_MODES = {"none": "ไม่คิด VAT", "incl": "ราคารวม VAT แล้ว", "excl": "ราคายังไม่รวม VAT (บวกเพิ่ม)"}
CENT = Decimal("0.01")


@dataclass
class SummaryOptions:
    customer_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    date_by: str = "closed"  # closed = ช่วงวันที่ปิดงาน, received = ช่วงวันที่รับเครื่อง
    scope: str = SCOPE_CLOSED
    status_id: int | None = None  # สถานะเจาะจง (scope เป็นตัวเลข)
    qc_id: int | None = None
    shop_id: int | None = None
    q: str = ""
    columns: tuple[str, ...] = DEFAULT_COLUMNS
    vat: str = "none"
    doc_no: str = ""
    note: str = ""

    @classmethod
    def from_args(cls, args, statuses: dict[int, RepairStatus] | None = None) -> SummaryOptions:
        statuses = statuses or {}
        today = local_today()
        raw = (args.get("status") or "").strip()
        status_id = _int(raw) if _int(raw) in statuses else None
        scope = str(status_id) if status_id else (SCOPE_ALL if raw == SCOPE_ALL else SCOPE_CLOSED)
        closed_scope = scope == SCOPE_CLOSED or bool(status_id and statuses[status_id].is_closed)
        date_by = args.get("date_by") if args.get("date_by") in DATE_BASES else ("closed" if closed_scope else "received")
        if date_by == "closed" and scope != SCOPE_ALL and not closed_scope:
            date_by = "received"  # สถานะที่ยังไม่ปิดงาน ไม่มีวันที่ปิดงาน
        start, end = _date(args.get("date_from")), _date(args.get("date_to"))
        if start and end and start > end:
            start, end = end, start
        if not start and not end and not args.get("cols_set"):
            start = today.replace(day=1)  # เปิดหน้าครั้งแรก: ต้นเดือนถึงวันนี้
        end = end or (today if start else None)
        cols = tuple(c for c in args.getlist("cols") if c in COLUMNS) if args.get("cols_set") else DEFAULT_COLUMNS
        return cls(customer_id=_int(args.get("customer_id")), date_from=start, date_to=end, date_by=date_by,
                   scope=scope, status_id=status_id, qc_id=_int(args.get("qc_id")), shop_id=_int(args.get("shop_id")),
                   q=(args.get("q") or "").strip()[:100], columns=cols,
                   vat=args.get("vat") if args.get("vat") in VAT_MODES else "none",
                   doc_no=(args.get("doc_no") or "").strip()[:40] or default_doc_no(today),
                   note=(args.get("note") or "").strip()[:500])

    @property
    def closed_only(self) -> bool:
        return self.scope == SCOPE_CLOSED

    def filter(self) -> RepairFilter:
        if self.date_by == "closed":
            dates = {"closed_from": self.date_from, "closed_to": self.date_to}
        else:
            dates = {"date_from": self.date_from, "date_to": self.date_to}
        return RepairFilter(q=self.q, state="closed" if self.closed_only else "all", status_id=self.status_id,
                            qc_id=self.qc_id, shop_id=self.shop_id, **dates)

    def period(self) -> str:
        if self.date_from and self.date_to:
            return f"{format_thai_date(self.date_from)} – {format_thai_date(self.date_to)}"
        return format_thai_date(self.date_from or self.date_to) if (self.date_from or self.date_to) else "ทุกช่วงเวลา"


@dataclass
class SummaryRow:
    repair: Repair
    items: list[tuple[str, Decimal | None]]
    price: Decimal | None


@dataclass
class Summary:
    options: SummaryOptions
    customer: Customer | None
    rows: list[SummaryRow] = field(default_factory=list)
    truncated: bool = False
    subtotal: Decimal = Decimal("0")
    before_vat: Decimal = Decimal("0")
    vat_amount: Decimal = Decimal("0")
    total: Decimal = Decimal("0")
    vat_rate: Decimal = Decimal("7")
    unpriced: int = 0


def _int(value) -> int | None:
    try:
        n = int(value)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def default_doc_no(today: date) -> str:
    return f"RS{(today.year + 543) % 100:02d}{today.month:02d}{today.day:02d}"


def statuses() -> dict[int, RepairStatus]:
    rows = db.session.execute(select(RepairStatus).where(RepairStatus.is_active.is_(True))
                              .order_by(RepairStatus.sort_order, RepairStatus.id)).scalars()
    return {s.id: s for s in rows}


def build(opts: SummaryOptions, vat_rate: Decimal) -> Summary:
    stmt = opts.filter().apply(base_stmt(), None, 0)
    if opts.customer_id:
        stmt = stmt.where(Repair.customer_id == opts.customer_id)
    when = Repair.closed_at if opts.date_by == "closed" else Repair.received_at
    stmt = stmt.order_by(when.asc(), Repair.id.asc()).limit(MAX_ROWS + 1)
    repairs = list(db.session.execute(stmt).unique().scalars())
    s = Summary(options=opts, customer=db.session.get(Customer, opts.customer_id) if opts.customer_id else None,
                truncated=len(repairs) > MAX_ROWS, vat_rate=vat_rate)
    for r in repairs[:MAX_ROWS]:
        items = [(i.description, i.price) for i in r.items]
        if not items and r.problem_description:
            items = [(r.problem_description, None)]
        price = export.final_price(r)
        s.rows.append(SummaryRow(repair=r, items=items, price=price))
        if price is None:
            s.unpriced += 1
        else:
            s.subtotal += price
    rate = vat_rate / Decimal(100)
    if opts.vat == "incl":
        s.total = s.subtotal
        s.before_vat = (s.subtotal / (1 + rate)).quantize(CENT, ROUND_HALF_UP)
        s.vat_amount = s.total - s.before_vat
    elif opts.vat == "excl":
        s.before_vat = s.subtotal
        s.vat_amount = (s.subtotal * rate).quantize(CENT, ROUND_HALF_UP)
        s.total = s.before_vat + s.vat_amount
    else:
        s.before_vat = s.total = s.subtotal
    return s


def to_csv(s: Summary, bom: bool = True) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ลำดับ", "เลขที่งาน", "บริษัท", "เครื่อง", "SN", "IMEI", "รายละเอียดการซ่อม", "สถานะ",
                "วันที่รับเครื่อง", "วันที่ปิดงาน", "ราคา (บาท)"])
    for n, row in enumerate(s.rows, 1):
        r = row.repair
        w.writerow([export._safe(v) for v in [n, r.repair_code, r.customer.full_name, r.device.title, r.device.serial_number or "",
                    r.device.imei1 or "",
                    "; ".join(f"{d} {p:,.2f}" if p is not None else d for d, p in row.items),
                    r.status.name, format_thai_date(r.received_at), format_thai_date(r.closed_at),
                    "" if row.price is None else f"{row.price:.2f}"]])
    w.writerow([])
    w.writerow(["", "", "", "", "", "", "", "", "", "รวมทั้งสิ้น", f"{s.total:.2f}"])
    return (("\ufeff" if bom else "") + buf.getvalue()).encode("utf-8")


# ---------------------------------------------------------------- จำนวนเงินเป็นตัวอักษร
_DIGITS = ["", "หนึ่ง", "สอง", "สาม", "สี่", "ห้า", "หก", "เจ็ด", "แปด", "เก้า"]
_PLACES = ["", "สิบ", "ร้อย", "พัน", "หมื่น", "แสน"]


def _read_int(n: int) -> str:
    if n == 0:
        return ""
    if n >= 1_000_000:
        return _read_int(n // 1_000_000) + "ล้าน" + _read_int(n % 1_000_000)
    out, s = "", str(n)
    for i, ch in enumerate(s):
        d, place = int(ch), len(s) - i - 1
        if d == 0:
            continue
        if place == 1 and d == 1:
            out += "สิบ"
        elif place == 1 and d == 2:
            out += "ยี่สิบ"
        elif place == 0 and d == 1 and len(s) > 1:
            out += "เอ็ด"
        else:
            out += _DIGITS[d] + _PLACES[place]
    return out


def baht_text(amount: Decimal) -> str:
    """1250.50 → หนึ่งพันสองร้อยห้าสิบบาทห้าสิบสตางค์"""
    amount = Decimal(amount).quantize(CENT, ROUND_HALF_UP)
    if amount < 0:
        return "ลบ" + baht_text(-amount)
    baht, satang = int(amount), int((amount - int(amount)) * 100)
    if baht == 0 and satang == 0:
        return "ศูนย์บาทถ้วน"
    text = (_read_int(baht) + "บาท") if baht else ""
    return text + (_read_int(satang) + "สตางค์" if satang else "ถ้วน")
