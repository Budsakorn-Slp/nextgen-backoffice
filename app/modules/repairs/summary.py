"""ใบสรุปรายการซ่อม (A4 แนวตั้ง แบบใบเสนอราคา)

ค่าเริ่มต้น = งานที่ปิดแล้ว (สรุปค่าซ่อม) · เลือกสถานะอื่นได้ เช่น "รับเครื่องแล้ว" ไว้สรุปตอนรับเครื่อง
เลือกบริษัท ช่วงวันที่ (ปิดงาน / รับเครื่อง) สถานะ ฯลฯ → รายการเครื่อง รายละเอียดการซ่อม ราคา และยอดรวม (เลือกคิด VAT ได้)
PDF = หน้าแผ่น A4 template เดียวกับตัวอย่าง (บันทึกเป็น PDF จากเบราว์เซอร์) · CSV / Google Sheet ใช้คอลัมน์และยอดรวมชุดเดียวกัน
"""
from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from app.core.timeutil import format_thai_date, to_local
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import case_report, export, import_lots
from app.modules.repairs.filters import RepairFilter, _date, base_stmt, local_today, parse_picks
from app.modules.repairs.models import LOT_ORDER, Repair, RepairAttachment

MAX_ROWS = 500
# คอลัมน์ที่เลือกแสดงได้ (ลำดับ เครื่อง และราคา แสดงเสมอ)
# เลขที่งานไม่แสดงในใบสรุป (ผู้ใช้ไม่ได้ใช้) — ระบบยังเก็บไว้อ้างอิงทุกงาน และบันทึกในประวัติการ export
COLUMNS = {
    "sn": "SN / IMEI",
    "detail": "รายละเอียดการซ่อม",
    "result": "สถานะ / ผลการซ่อม",
    "received": "วันที่รับเครื่อง",
    "closed": "วันที่ปิดงาน",
    "owner": "ผู้รับผิดชอบ",
    "soh": "SOH / ORI-NON",
    "price": "ราคา / ยอดรวม",  # ปิด = ไม่มีราคาทั้งในตาราง รายละเอียด และยอดรวม (ใช้เป็นเอกสารรับ / ส่งเครื่อง)
}
DEFAULT_COLUMNS = ("sn", "detail", "result", "closed", "price")
SCOPE_CLOSED, SCOPE_ALL = "", "all"  # ค่า status ในฟอร์ม: "" = งานที่ปิดแล้วทั้งหมด, "all" = ทุกสถานะ, ตัวเลข = สถานะนั้น
DATE_BASES = {"closed": "วันที่ปิดงาน", "received": "วันที่รับเครื่อง"}
VAT_MODES = {"none": "ไม่คิด VAT", "incl": "ราคารวม VAT แล้ว", "excl": "ราคายังไม่รวม VAT (บวกเพิ่ม)"}
CENT = Decimal("0.01")
# หัวเอกสาร: ใบเดียวกันใช้เป็นเอกสารรับเครื่อง / ส่งเครื่องได้ (custom = พิมพ์ชื่อเอง) → (ชื่อไทย, ชื่ออังกฤษ, ช่องลงชื่อ)
DOC_TYPES = {
    "summary": ("ใบสรุปรายการซ่อม", "Repair Summary", ("ผู้จัดทำ", "ผู้ตรวจสอบ", "ผู้รับรอง (ลูกค้า)")),
    "receive": ("เอกสารรับเครื่อง", "Device Receiving Note", ("ผู้ส่งเครื่อง (ลูกค้า)", "ผู้รับเครื่อง", "ผู้ตรวจสอบ")),
    "deliver": ("เอกสารส่งเครื่อง", "Device Delivery Note", ("ผู้ส่งเครื่อง", "ผู้รับเครื่อง (ลูกค้า)", "ผู้ตรวจสอบ")),
    "custom": ("", "", ("ผู้จัดทำ", "ผู้ตรวจสอบ", "ผู้รับรอง (ลูกค้า)")),
}
# แนบรูปเครื่องท้ายเอกสาร (เฉพาะ PDF / ตัวอย่าง) → ช่วงที่ถ่าย · ใบสรุป: อยู่ในรายละเอียดของแต่ละเครื่อง (ค่าเริ่มต้นทุกรูป)
# เอกสารรับ / ส่งเครื่อง: ต่อท้ายตาราง (ค่าเริ่มต้นไม่แนบ)
PHOTO_MODES = {"none": "ไม่แนบรูป", "intake": "รูปตอนรับเครื่อง", "close": "รูปตอนปิดงาน", "all": "ทุกรูป"}
PHOTO_STAGES = {"intake": ("INTAKE",), "close": ("CLOSE",), "all": ("INTAKE", "WORK", "CLOSE")}
PHOTOS_PER_DEVICE = 6
# เอกสารรับ / ส่งเครื่อง ใช้แผ่นแยก (_handover_sheet.html): ผู้ส่ง ผู้รับ การขนส่ง ทะเบียนรถ รูปถ่ายตอนรับ-ส่ง ไม่มีราคา
HANDOVER_TYPES = ("receive", "deliver")
HANDOVER_FIELDS = {"sender": 100, "receiver": 100, "courier": 60, "plate": 30, "driver": 100, "place": 100}
# คอลัมน์ของเอกสารรับ / ส่งเครื่อง (เปิด-ปิดได้ · ลำดับและเครื่องแสดงเสมอ) — ใบสรุปรายการซ่อมใช้ COLUMNS ด้านบน
HANDOVER_COLUMNS = {"sn": "SN / IMEI", "symptom": "อาการ / รายละเอียด", "accessories": "อุปกรณ์ที่มาด้วย", "check": "ช่องตรวจ (ติ๊ก)"}
EXTRA_MAX, EXTRA_LEN = 3, 30  # หัวข้อที่ผู้ใช้เพิ่มเอง (เอกสารรับ-ส่งเครื่อง = คอลัมน์ว่าง ไว้เขียนมือ)
# รายละเอียดการซ่อมรายเครื่อง ต่อท้ายใบสรุป (ข้อมูลจาก case_report.py) → แสดงเครื่องไหนบ้าง
DETAIL_MODES = {"filled": "เฉพาะเครื่องที่กรอกแล้ว / มีรูป", "all": "ทุกเครื่อง", "none": "ไม่แสดง"}
DETAIL_ROWS = [("customer_name", "Customer Name"), ("device", "รายละเอียดมือถือ (ยี่ห้อ / รุ่น / IMEI)")] + [
    (k, f[0]) for k, f in case_report.FIELDS.items() if k != "customer_name"]
COURIERS = ("Grab", "Lalamove", "LINE MAN", "Kerry / Flash", "ลูกค้ามารับเอง", "YB ไปส่งเอง")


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
    batch_id: int | None = None  # ทั้งล็อตของลูกค้า (ไม่จำกัดช่วงวันที่)
    lot_label: str = ""
    columns: tuple[str, ...] = DEFAULT_COLUMNS
    vat: str = "none"
    doc_no: str = ""
    note: str = ""
    doc_type: str = "summary"
    custom_title: str = ""
    photos: str = "none"
    handover: dict = field(default_factory=dict)  # ผู้ส่ง ผู้รับ การขนส่ง ทะเบียนรถ คนขับ สถานที่ (ดู HANDOVER_FIELDS)
    handover_cols: tuple[str, ...] = tuple(HANDOVER_COLUMNS)
    details: str = "filled"  # รายละเอียดรายเครื่องท้ายใบสรุป (ดู DETAIL_MODES)
    detail_rows: tuple[str, ...] | None = None  # หัวข้อที่แสดง (None = ทุกหัวข้อ)
    extras: tuple[str, ...] = ()
    picks: tuple[int, ...] = ()  # เลือกรายเครื่องเอง (ข้ามล็อต / บริษัท / สถานะได้) — ไม่ใช้เงื่อนไขอื่นในข้อ 2
    base: SummaryOptions | None = None  # เงื่อนไขเดิมในฟอร์ม ตอนเลือกเครื่องเอง (เลิกเลือกแล้วกลับไปใช้ต่อ)

    @classmethod
    def from_args(cls, args, statuses: dict[int, RepairStatus] | None = None) -> SummaryOptions:
        statuses = statuses or {}
        today = local_today()
        raw = (args.get("status") or "").strip()
        if not raw and args.get("doc_type") == "receive":
            raw = SCOPE_ALL  # เอกสารรับเครื่อง: เครื่องเพิ่งรับเข้ามา ยังไม่ปิดงาน → ค่าเริ่มต้นทุกสถานะ (ไม่งั้นได้ 0 เครื่อง)
        status_id = _int(raw) if _int(raw) in statuses else None
        scope = str(status_id) if status_id else (SCOPE_ALL if raw == SCOPE_ALL else SCOPE_CLOSED)
        closed_scope = scope == SCOPE_CLOSED or bool(status_id and statuses[status_id].is_closed)
        date_by = args.get("date_by") if args.get("date_by") in DATE_BASES else ("closed" if closed_scope else "received")
        if date_by == "closed" and scope != SCOPE_ALL and not closed_scope:
            date_by = "received"  # สถานะที่ยังไม่ปิดงาน ไม่มีวันที่ปิดงาน
        start, end = _date(args.get("date_from")), _date(args.get("date_to"))
        if start and end and start > end:
            start, end = end, start
        batch = import_lots.get(_int(args.get("batch_id")))
        job = (args.get("job") or "").strip()[:20]  # พิมพ์จากหน้างาน: งานเดียว ไม่สนช่วงวันที่
        if batch or job:
            start = end = None  # เลือกล็อต = ทั้งล็อต ไม่สนช่วงวันที่
        elif not start and not end and not args.get("cols_set"):
            start = today.replace(day=1)  # เปิดหน้าครั้งแรก: ต้นเดือนถึงวันนี้
        end = end or (today if start else None)
        customer_id = _int(args.get("customer_id"))
        if batch and batch.customer_id:
            customer_id = batch.customer_id
        cols = tuple(c for c in args.getlist("cols") if c in COLUMNS) if args.get("cols_set") else DEFAULT_COLUMNS
        opts = cls(customer_id=customer_id, date_from=start, date_to=end, date_by=date_by,
                   scope=scope, status_id=status_id, qc_id=_int(args.get("qc_id")), shop_id=_int(args.get("shop_id")),
                   q=job or (args.get("q") or "").strip()[:100], columns=cols,
                   batch_id=batch.id if batch else None, lot_label=import_lots.label(batch) if batch else "",
                   vat=args.get("vat") if args.get("vat") in VAT_MODES else "none",
                   doc_no=(args.get("doc_no") or "").strip()[:40] or default_doc_no(today),
                   note=(args.get("note") or "").strip()[:500],
                   doc_type=args.get("doc_type") if args.get("doc_type") in DOC_TYPES else "summary",
                   custom_title=" ".join((args.get("custom_title") or "").split())[:60],
                   photos=_photo_mode(args),
                   handover={k: " ".join((args.get(k) or "").split())[:n] for k, n in HANDOVER_FIELDS.items()},
                   handover_cols=tuple(c for c in HANDOVER_COLUMNS if c in args.getlist("hcols"))
                   if args.get("hcols_set") else tuple(HANDOVER_COLUMNS),
                   details=args.get("details") if args.get("details") in DETAIL_MODES else "filled",
                   detail_rows=tuple(k for k, _ in DETAIL_ROWS if k in args.getlist("crows")) if args.get("crows_set") else None,
                   extras=tuple(x for x in (" ".join(v.split())[:EXTRA_LEN] for v in args.getlist("extra")) if x)[:EXTRA_MAX])
        picks = parse_picks(args.get("picks"))
        if picks:
            return replace(opts, picks=picks, base=opts, customer_id=None, date_from=None, date_to=None, date_by="received",
                           scope=SCOPE_ALL, status_id=None, qc_id=None, shop_id=None, q="", batch_id=None, lot_label="")
        return opts

    def shows(self, key: str) -> bool:
        """เอกสารรับ-ส่งเครื่อง: แสดงคอลัมน์นี้ไหม"""
        return key in self.handover_cols

    def shows_detail(self, key: str) -> bool:
        """รายละเอียดรายเครื่องท้ายใบสรุป: แสดงหัวข้อนี้ไหม"""
        if key == "photos":
            return self.photos != "none"
        return self.detail_rows is None or key in self.detail_rows

    @property
    def is_handover(self) -> bool:
        return self.doc_type in HANDOVER_TYPES

    @property
    def title(self) -> str:
        """ชื่อเอกสาร (ไทย) — พิมพ์เองแต่เว้นว่าง = ใบสรุปรายการซ่อม"""
        if self.doc_type == "custom":
            return self.custom_title or DOC_TYPES["summary"][0]
        return DOC_TYPES[self.doc_type][0]

    @property
    def subtitle(self) -> str:
        return DOC_TYPES[self.doc_type][1] if self.doc_type != "custom" else ""

    @property
    def signers(self) -> tuple[str, ...]:
        roles = DOC_TYPES[self.doc_type][2]
        if self.is_handover and self.handover.get("courier"):
            return roles[:2] + ("ผู้ขนส่ง / คนขับ",)  # มีคนมารับ-ส่ง (เช่น Grab) → ให้คนขับลงชื่อแทนผู้ตรวจสอบ
        return roles

    @property
    def show_price(self) -> bool:
        return "price" in self.columns

    @property
    def closed_only(self) -> bool:
        return self.scope == SCOPE_CLOSED

    def filter(self) -> RepairFilter:
        if self.date_by == "closed":
            dates = {"closed_from": self.date_from, "closed_to": self.date_to}
        else:
            dates = {"date_from": self.date_from, "date_to": self.date_to}
        return RepairFilter(q=self.q, state="all", status_id=self.status_id,
                            qc_id=self.qc_id, shop_id=self.shop_id, batch_id=self.batch_id, **dates)

    def period(self) -> str:
        if self.batch_id:
            return self.lot_label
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
    lot_total: int = 0  # เลือกล็อต: งานทั้งหมดในล็อต / ปิดแล้ว
    lot_closed: int = 0


def _photo_mode(args) -> str:
    """ใบสรุปกับเอกสารรับ-ส่งใช้คนละช่อง (shots / photos) เพราะค่าเริ่มต้นต่างกัน"""
    old = args.get("photos") if args.get("photos") in PHOTO_MODES else "none"
    if args.get("doc_type") in HANDOVER_TYPES:
        return old
    if args.get("shots") in PHOTO_MODES:
        return args.get("shots")
    return old if old != "none" else "all"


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
    stmt = opts.filter().apply(base_stmt(), None, 0).where(Repair.is_active.is_(True))
    if opts.closed_only:  # รวมงานที่กลับมาเคลมอยู่: รอบแรกปิดและคิดเงินแล้ว
        stmt = stmt.where(Repair.closed_at.is_not(None))
    if opts.customer_id:
        stmt = stmt.where(Repair.customer_id == opts.customer_id)
    when = Repair.closed_at if opts.date_by == "closed" else Repair.received_at
    if opts.picks:
        stmt = stmt.where(Repair.id.in_(opts.picks))
    order = LOT_ORDER if opts.batch_id or opts.picks else (when.asc(), Repair.id.asc())  # ทั้งล็อต: เรียงตามลำดับในชีต
    stmt = stmt.order_by(*order).limit(MAX_ROWS + 1)
    repairs = list(db.session.execute(stmt).unique().scalars())
    s = Summary(options=opts, customer=db.session.get(Customer, opts.customer_id) if opts.customer_id else None,
                truncated=len(repairs) > MAX_ROWS, vat_rate=vat_rate)
    if opts.picks and repairs:  # หัวเอกสาร: บริษัท (ถ้าเป็นบริษัทเดียวกันหมด) และช่วงวันที่รับของเครื่องที่เลือกจริง
        days = [to_local(r.received_at).date() for r in repairs]
        opts.date_from, opts.date_to = min(days), max(days)
        if len({r.customer_id for r in repairs}) == 1:
            opts.customer_id, s.customer = repairs[0].customer_id, repairs[0].customer
    if opts.batch_id:
        s.lot_total, s.lot_closed = import_lots.progress(opts.batch_id)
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


# ---------------------------------------------------------------- คอลัมน์ชุดเดียว: หน้าตัวอย่าง / PDF / CSV / Google Sheet
@dataclass(frozen=True)
class Col:
    key: str
    header: str
    width: float  # สัดส่วนความกว้างใน PDF (ปรับให้เต็มหน้ากระดาษ)
    align: str  # left / center / right
    value: Callable[[int, SummaryRow], str]
    mono: bool = False


def _money(v: Decimal | None) -> str:
    return "-" if v is None else f"{v:,.2f}"


def _detail(row: SummaryRow, prices: bool = True) -> str:
    if not row.items:
        return "-"
    many = prices and len(row.items) > 1
    return "\n".join(f"{d} · {_money(p)}" if many and p is not None else d for d, p in row.items)


def _owner(r: Repair) -> str:
    return r.qc.name if r.qc else (r.technician.name if r.technician else "-")


def row_no(o: SummaryOptions, r: Repair, n: int) -> int:
    """เลือกทั้งล็อต → ลำดับตามชีตที่นำเข้า (ตรงกับเอกสารลูกค้า) · อื่น ๆ → ลำดับในเอกสารนี้"""
    return r.sheet_seq if o.batch_id and r.sheet_seq else n


def details(s: Summary) -> list[tuple[int, Repair, dict]]:
    """รายละเอียดรายเครื่องที่ต้องแสดงท้ายใบสรุป: (ลำดับ, งาน, ค่าแต่ละหัวข้อ)

    "เฉพาะเครื่องที่กรอกแล้ว" = พิมพ์รายละเอียดไว้ หรือมีรูป (ที่ไม่ได้ติ๊กไม่แนบ)
    """
    o = s.options
    if o.is_handover or o.details == "none" or (o.detail_rows == () and o.photos == "none"):
        return []
    shots = case_report.photos([row.repair for row in s.rows], PHOTO_STAGES[o.photos]) if o.shows_detail("photos") else {}

    def filled(r: Repair) -> bool:
        return bool(case_report.edited(r) or (shots.get(r.id) and "photos" not in case_report.hidden(r)))

    return [(row_no(o, row.repair, n), row.repair, {**case_report.values(row.repair), "device": case_report.device_line(row.repair),
                                                    "photos": shots.get(row.repair.id, []), "hide": case_report.hidden(row.repair)})
            for n, row in enumerate(s.rows, start=1) if (o.details == "all" or filled(row.repair))
            and case_report.HIDE_ALL not in case_report.hidden(row.repair)]


def columns(s: Summary) -> list[Col]:
    o = s.options
    cols = [Col("no", "ลำดับ", 9, "center", lambda n, row: str(row_no(o, row.repair, n)))]
    if not s.customer:
        cols.append(Col("company", "บริษัท", 24, "left", lambda n, row: row.repair.customer.full_name))
    cols.append(Col("device", "เครื่อง", 30, "left", lambda n, row: row.repair.device.title))
    optional = {
        "sn": Col("sn", "SN / IMEI", 28, "left", lambda n, row: "\n".join(
            x for x in (row.repair.device.serial_number, row.repair.device.imei1) if x) or "-", mono=True),
        "detail": Col("detail", "รายละเอียดการซ่อม", 44, "left", lambda n, row: _detail(row, o.show_price)),
        "result": Col("result", "ผลการซ่อม" if o.closed_only else "สถานะ", 22, "left",
                      lambda n, row: row.repair.status.name),
        "received": Col("received", "วันที่รับ", 16, "left", lambda n, row: format_thai_date(row.repair.received_at)),
        "closed": Col("closed", "วันที่ปิด", 16, "left", lambda n, row: format_thai_date(row.repair.closed_at)),
        "owner": Col("owner", "ผู้รับผิดชอบ", 20, "left", lambda n, row: _owner(row.repair)),
        "soh": Col("soh", "SOH / ORI", 15, "left", lambda n, row: " · ".join((
            f"{row.repair.battery_health}%" if row.repair.battery_health is not None else "-",
            row.repair.parts_origin or "-"))),
    }
    cols += [optional[k] for k in COLUMNS if k in o.columns and k in optional]
    if o.show_price:
        cols.append(Col("price", "ราคา (บาท)", 19, "right", lambda n, row: _money(row.price)))
    return cols


def table(s: Summary) -> tuple[list[Col], list[list[str]]]:
    cols = columns(s)
    return cols, [[c.value(n, row) for c in cols] for n, row in enumerate(s.rows, 1)]


def totals(s: Summary) -> list[tuple[str, Decimal, bool]]:
    """(ป้าย, จำนวนเงิน, เป็นบรรทัดยอดสุทธิไหม) — ใช้ทั้งหน้าตัวอย่าง PDF และ CSV · ปิดราคา = ไม่มียอดรวม"""
    if not s.options.show_price:
        return []
    out = [("รวมเป็นเงิน", s.subtotal, False)]
    if s.options.vat != "none":
        out += [("ราคาก่อนภาษี", s.before_vat, False), (f"ภาษีมูลค่าเพิ่ม {s.vat_rate:g}%", s.vat_amount, False)]
    return out + [("จำนวนเงินรวมทั้งสิ้น", s.total, True)]


def photos(s: Summary) -> dict[int, list[RepairAttachment]]:
    """รูปเครื่องที่แนบท้ายเอกสาร (รูปเท่านั้น ไม่รวมวิดีโอ / PDF) เครื่องละไม่เกิน PHOTOS_PER_DEVICE รูป"""
    stages = PHOTO_STAGES.get(s.options.photos)
    if not s.options.is_handover:
        return {}  # ใบสรุป: รูปอยู่ในรายละเอียดของแต่ละเครื่อง (details)
    if not stages or not s.rows:
        return {}
    ids = [row.repair.id for row in s.rows]
    out: dict[int, list[RepairAttachment]] = {}
    for a in db.session.execute(
            select(RepairAttachment).where(RepairAttachment.repair_id.in_(ids), RepairAttachment.deleted_at.is_(None),
                                           RepairAttachment.kind.in_(("PHOTO", "STICKER", "REF")),
                                           RepairAttachment.stage.in_(stages))
            .order_by(RepairAttachment.id)).scalars():
        shots = out.setdefault(a.repair_id, [])
        if len(shots) < PHOTOS_PER_DEVICE:
            shots.append(a)
    return out


def status_label(s: Summary, statuses: dict[int, RepairStatus]) -> str:
    o = s.options
    if o.status_id and o.status_id in statuses:
        return statuses[o.status_id].name
    if o.picks and len({row.repair.status_id for row in s.rows}) == 1:
        return s.rows[0].repair.status.name
    return "ทุกสถานะ" if o.scope == SCOPE_ALL else "งานที่ปิดแล้วทั้งหมด"


def period_label(s: Summary) -> str:
    if s.options.batch_id:
        return "ล็อต"
    return "ช่วงวันที่ปิดงาน" if s.options.date_by == "closed" else "ช่วงวันที่รับเครื่อง"


def customer_lines(c: Customer | None) -> list[str]:
    if c is None:
        return []
    addr = " ".join(x for x in (c.address, c.subdistrict, c.district, c.province, c.postal_code) if x)
    lines = [addr] if addr else []
    if c.tax_id:
        lines.append(f"เลขประจำตัวผู้เสียภาษี {c.tax_id}" + (f" · สาขา {c.branch_code}" if c.branch_code else ""))
    if c.phone:
        lines.append(f"โทร {c.phone}")
    return lines


def to_csv(s: Summary, company: dict, status_text: str, today: date, bom: bool = True) -> bytes:
    """ข้อมูลชุดเดียวกับหน้าตัวอย่าง: หัวเอกสาร → ตาราง (คอลัมน์ที่เลือก) → ยอดรวม"""
    o = s.options
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    safe = lambda row: [export._safe(v) for v in row]  # noqa: E731
    w.writerow(safe([o.title, company.get("name") or "NG"]))
    w.writerow(safe(["เลขที่", o.doc_no]))
    w.writerow(safe(["วันที่ออก", format_thai_date(today)]))
    w.writerow(safe([period_label(s), o.period()]))
    w.writerow(safe(["ลูกค้า", s.customer.full_name if s.customer else "ทุกบริษัท"]))
    w.writerow(safe(["สถานะงาน", status_text]))
    w.writerow(safe(["จำนวนเครื่อง", len(s.rows)]))
    w.writerow([])
    cols, rows = table(s)
    w.writerow([c.header for c in cols])
    for row in rows:
        cells = [v.replace("\n", " / ") for v in row]
        w.writerow([export.excel_id(v) if bom and c.mono else export._safe(v) for c, v in zip(cols, cells)])
    w.writerow([])
    pad = [""] * (len(cols) - 2)
    for label, amount, _grand in totals(s):
        w.writerow(pad + [label, f"{amount:.2f}"])
    if o.show_price:
        w.writerow(pad + ["จำนวนเงิน (ตัวอักษร)", baht_text(s.total)])
    if o.note:
        w.writerow(safe(["หมายเหตุ", o.note]))
    return (("\ufeff" if bom else "") + buf.getvalue()).encode("utf-8")


# ---------------------------------------------------------------- จำนวนเงินเป็นตัวอักษร
_DIGITS = ["", "หนึ่ง", "สอง", "สาม", "สี่", "ห้า", "หก", "เจ็ด", "แปด", "เก้า"]
_PLACES = ["", "สิบ", "ร้อย", "พัน", "หมื่น", "แสน"]


def _read_int(n: int, after_million: bool = False) -> str:
    if n == 0:
        return ""
    if n >= 1_000_000:  # 1,000,001 = หนึ่งล้านเอ็ด (ไม่ใช่ หนึ่งล้านหนึ่ง)
        return _read_int(n // 1_000_000) + "ล้าน" + _read_int(n % 1_000_000, True)
    out, s = "", str(n)
    for i, ch in enumerate(s):
        d, place = int(ch), len(s) - i - 1
        if d == 0:
            continue
        if place == 1 and d == 1:
            out += "สิบ"
        elif place == 1 and d == 2:
            out += "ยี่สิบ"
        elif place == 0 and d == 1 and (len(s) > 1 or after_million):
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
