"""ใบสรุปรายการซ่อม (A4 แนวตั้ง แบบใบเสนอราคา) — เฉพาะงานที่ปิดแล้ว

เลือกบริษัท ช่วงวันที่ปิดงาน ผลการซ่อม ฯลฯ → รายการเครื่อง รายละเอียดการซ่อม ราคา และยอดรวม (เลือกคิด VAT ได้)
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
from app.modules.repairs.filters import RepairFilter, base_stmt, local_today
from app.modules.repairs.models import Repair

MAX_ROWS = 500
# คอลัมน์ที่เลือกแสดงได้ (ลำดับ เลขที่งาน เครื่อง และราคา แสดงเสมอ)
COLUMNS = {
    "sn": "SN / IMEI",
    "detail": "รายละเอียดการซ่อม",
    "result": "ผลการซ่อม",
    "received": "วันที่รับเครื่อง",
    "closed": "วันที่ปิดงาน",
    "owner": "ผู้รับผิดชอบ",
    "soh": "SOH / ORI-NON",
}
DEFAULT_COLUMNS = ("sn", "detail", "result", "closed")
VAT_MODES = {"none": "ไม่คิด VAT", "incl": "ราคารวม VAT แล้ว", "excl": "ราคายังไม่รวม VAT (บวกเพิ่ม)"}
CENT = Decimal("0.01")


@dataclass
class SummaryOptions:
    customer_id: int | None = None
    closed_from: date | None = None
    closed_to: date | None = None
    status_id: int | None = None  # ผลการซ่อม (สถานะปิดงาน) — ว่าง = ทุกผล
    qc_id: int | None = None
    shop_id: int | None = None
    q: str = ""
    columns: tuple[str, ...] = DEFAULT_COLUMNS
    vat: str = "none"
    doc_no: str = ""
    note: str = ""

    @classmethod
    def from_args(cls, args) -> SummaryOptions:
        f = RepairFilter.from_args(args, default_state="closed")
        today = local_today()
        start = f.closed_from or (None if f.closed_to else today.replace(day=1))
        end = f.closed_to or today
        cols = tuple(c for c in args.getlist("cols") if c in COLUMNS) if args.get("cols_set") else DEFAULT_COLUMNS
        customer_id = _int(args.get("customer_id"))
        return cls(customer_id=customer_id, closed_from=start, closed_to=end, status_id=f.status_id, qc_id=f.qc_id,
                   shop_id=f.shop_id, q=f.q, columns=cols,
                   vat=args.get("vat") if args.get("vat") in VAT_MODES else "none",
                   doc_no=(args.get("doc_no") or "").strip()[:40] or default_doc_no(today),
                   note=(args.get("note") or "").strip()[:500])

    def filter(self) -> RepairFilter:
        return RepairFilter(q=self.q, state="closed", status_id=self.status_id, qc_id=self.qc_id, shop_id=self.shop_id,
                            closed_from=self.closed_from, closed_to=self.closed_to)

    def period(self) -> str:
        if self.closed_from and self.closed_to:
            return f"{format_thai_date(self.closed_from)} – {format_thai_date(self.closed_to)}"
        return format_thai_date(self.closed_from or self.closed_to) if (self.closed_from or self.closed_to) else "ทุกช่วงเวลา"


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


def closed_statuses() -> list[RepairStatus]:
    return list(db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))
                                   .order_by(RepairStatus.sort_order, RepairStatus.id)).scalars())


def build(opts: SummaryOptions, vat_rate: Decimal) -> Summary:
    stmt = opts.filter().apply(base_stmt(), None, 0)
    if opts.customer_id:
        stmt = stmt.where(Repair.customer_id == opts.customer_id)
    stmt = stmt.order_by(Repair.closed_at.asc(), Repair.id.asc()).limit(MAX_ROWS + 1)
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


def to_csv(s: Summary) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ลำดับ", "เลขที่งาน", "บริษัท", "เครื่อง", "SN", "IMEI", "รายละเอียดการซ่อม", "ผลการซ่อม",
                "วันที่รับเครื่อง", "วันที่ปิดงาน", "ราคา (บาท)"])
    for n, row in enumerate(s.rows, 1):
        r = row.repair
        w.writerow([n, r.repair_code, r.customer.full_name, r.device.title, r.device.serial_number or "",
                    r.device.imei1 or "",
                    "; ".join(f"{d} {p:,.2f}" if p is not None else d for d, p in row.items),
                    r.status.name, format_thai_date(r.received_at), format_thai_date(r.closed_at),
                    "" if row.price is None else f"{row.price:.2f}"])
    w.writerow([])
    w.writerow(["", "", "", "", "", "", "", "", "", "รวมทั้งสิ้น", f"{s.total:.2f}"])
    return ("﻿" + buf.getvalue()).encode("utf-8")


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
