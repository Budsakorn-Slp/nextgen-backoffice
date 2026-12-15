"""ใบสรุปรายการซ่อม (A4 แนวตั้ง แบบใบเสนอราคา)

ค่าเริ่มต้น = งานที่ปิดแล้ว (สรุปค่าซ่อม) · เลือกสถานะอื่นได้ เช่น "รับเครื่องแล้ว" ไว้สรุปตอนรับเครื่อง
เลือกบริษัท ช่วงวันที่ (ปิดงาน / รับเครื่อง) สถานะ ฯลฯ → รายการเครื่อง รายละเอียดการซ่อม ราคา และยอดรวม (เลือกคิด VAT ได้)
พิมพ์ / บันทึกเป็น PDF จากเบราว์เซอร์ (หน้าตัวอย่างคือหน้าที่พิมพ์ออกมาจริง) หรือดาวน์โหลด CSV ชุดเดียวกัน
"""
from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fpdf.fonts import FontFace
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


def _detail(row: SummaryRow) -> str:
    if not row.items:
        return "-"
    many = len(row.items) > 1
    return "\n".join(f"{d} · {_money(p)}" if many and p is not None else d for d, p in row.items)


def _owner(r: Repair) -> str:
    return r.qc.name if r.qc else (r.technician.full_name if r.technician else "-")


def columns(s: Summary) -> list[Col]:
    o = s.options
    cols = [Col("no", "ลำดับ", 9, "center", lambda n, row: str(n)),
            Col("code", "เลขที่งาน", 21, "left", lambda n, row: row.repair.repair_code)]
    if not s.customer:
        cols.append(Col("company", "บริษัท", 24, "left", lambda n, row: row.repair.customer.full_name))
    cols.append(Col("device", "เครื่อง", 30, "left", lambda n, row: row.repair.device.title))
    optional = {
        "sn": Col("sn", "SN / IMEI", 28, "left", lambda n, row: "\n".join(
            x for x in (row.repair.device.serial_number, row.repair.device.imei1) if x) or "-", mono=True),
        "detail": Col("detail", "รายละเอียดการซ่อม", 44, "left", lambda n, row: _detail(row)),
        "result": Col("result", "ผลการซ่อม" if o.closed_only else "สถานะ", 22, "left",
                      lambda n, row: row.repair.status.name),
        "received": Col("received", "วันที่รับ", 16, "left", lambda n, row: format_thai_date(row.repair.received_at)),
        "closed": Col("closed", "วันที่ปิด", 16, "left", lambda n, row: format_thai_date(row.repair.closed_at)),
        "owner": Col("owner", "ผู้รับผิดชอบ", 20, "left", lambda n, row: _owner(row.repair)),
        "soh": Col("soh", "SOH / ORI", 15, "left", lambda n, row: " · ".join((
            f"{row.repair.battery_health}%" if row.repair.battery_health is not None else "-",
            row.repair.parts_origin or "-"))),
    }
    cols += [optional[k] for k in COLUMNS if k in o.columns]
    cols.append(Col("price", "ราคา (บาท)", 19, "right", lambda n, row: _money(row.price)))
    return cols


def table(s: Summary) -> tuple[list[Col], list[list[str]]]:
    cols = columns(s)
    return cols, [[c.value(n, row) for c in cols] for n, row in enumerate(s.rows, 1)]


def totals(s: Summary) -> list[tuple[str, Decimal, bool]]:
    """(ป้าย, จำนวนเงิน, เป็นบรรทัดยอดสุทธิไหม) — ใช้ทั้งหน้าตัวอย่าง PDF และ CSV"""
    out = [("รวมเป็นเงิน", s.subtotal, False)]
    if s.options.vat != "none":
        out += [("ราคาก่อนภาษี", s.before_vat, False), (f"ภาษีมูลค่าเพิ่ม {s.vat_rate:g}%", s.vat_amount, False)]
    return out + [("จำนวนเงินรวมทั้งสิ้น", s.total, True)]


def status_label(s: Summary, statuses: dict[int, RepairStatus]) -> str:
    o = s.options
    if o.status_id and o.status_id in statuses:
        return statuses[o.status_id].name
    return "ทุกสถานะ" if o.scope == SCOPE_ALL else "งานที่ปิดแล้วทั้งหมด"


def period_label(s: Summary) -> str:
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
    w.writerow(safe(["ใบสรุปรายการซ่อม", company.get("name") or "NextGen Backoffice"]))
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
        w.writerow(safe([v.replace("\n", " / ") for v in row]))
    w.writerow([])
    pad = [""] * (len(cols) - 2)
    for label, amount, _grand in totals(s):
        w.writerow(pad + [label, f"{amount:.2f}"])
    w.writerow(pad + ["จำนวนเงิน (ตัวอักษร)", baht_text(s.total)])
    if o.note:
        w.writerow(safe(["หมายเหตุ", o.note]))
    return (("\ufeff" if bom else "") + buf.getvalue()).encode("utf-8")


# ---------------------------------------------------------------- PDF (หน้าตาเดียวกับหน้าตัวอย่าง A4)
INK, MUTED, LINE, HEAD_FILL, BOX_FILL = (31, 35, 51), (107, 112, 133), (217, 219, 229), (238, 240, 246), (244, 245, 249)
PAGE_W, MARGIN = 210, 13


class _SheetPdf(export._Pdf):
    def footer(self):
        if self.pages_count > 1 or self.page_no() > 1:
            self.set_y(-10)
            self.set_font("Sarabun", size=8)
            self.set_text_color(*MUTED)
            self.cell(0, 5, f"{self.doc_title} · หน้า {self.page_no()}/{{nb}}", align="R")


def to_pdf(s: Summary, company: dict, status_text: str, today: date) -> bytes:
    o = s.options
    pdf = _SheetPdf(f"ใบสรุปรายการซ่อม {o.doc_no}")
    pdf.set_margins(MARGIN, 14, MARGIN)
    pdf.set_auto_page_break(True, margin=14)
    pdf.add_page()
    width = PAGE_W - 2 * MARGIN
    top = pdf.get_y()

    # หัวกระดาษ: โลโก้ + ข้อมูลกิจการ (ซ้าย) · ชื่อเอกสาร + เลขที่ (ขวา)
    pdf.set_fill_color(*INK)
    pdf.rect(MARGIN, top, 15, 15, style="F", round_corners=True, corner_radius=3)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Sarabun", "B", 12)
    pdf.set_xy(MARGIN, top + 4.5)
    pdf.cell(15, 6, "NG", align="C")
    left_x, left_w = MARGIN + 19, 82
    pdf.set_xy(left_x, top)
    pdf.set_text_color(*INK)
    pdf.set_font("Sarabun", "B", 12)
    pdf.multi_cell(left_w, 6, company.get("name") or "NextGen Backoffice", new_x="LEFT", new_y="NEXT")
    pdf.set_font("Sarabun", size=9)
    pdf.set_text_color(*MUTED)
    for line in [company.get("address"), company.get("phone") and f"โทร {company['phone']}",
                 company.get("tax_id") and f"เลขประจำตัวผู้เสียภาษี {company['tax_id']}"]:
        if line:
            pdf.multi_cell(left_w, 4.6, line, new_x="LEFT", new_y="NEXT")
    left_bottom = max(pdf.get_y(), top + 15)

    right_w = 72
    right_x = PAGE_W - MARGIN - right_w
    pdf.set_xy(right_x, top - 1)
    pdf.set_text_color(*INK)
    pdf.set_font("Sarabun", "B", 18)
    pdf.cell(right_w, 9, "ใบสรุปรายการซ่อม", align="R", new_x="LEFT", new_y="NEXT")
    pdf.set_font("Sarabun", size=8)
    pdf.set_text_color(*MUTED)
    pdf.set_char_spacing(1)
    pdf.cell(right_w, 4.5, "REPAIR SUMMARY", align="R", new_x="LEFT", new_y="NEXT")
    pdf.set_char_spacing(0)
    pdf.ln(1.5)
    for label, value in [("เลขที่", o.doc_no), ("วันที่ออก", format_thai_date(today)),
                         (period_label(s), o.period()), ("จำนวนเครื่อง", f"{len(s.rows)} เครื่อง")]:
        pdf.set_x(right_x)
        pdf.set_font("Sarabun", size=9)
        pdf.set_text_color(*MUTED)
        pdf.cell(right_w - 40, 5, label, align="R")
        pdf.set_font("Sarabun", "B", 9)
        pdf.set_text_color(*INK)
        pdf.cell(40, 5, value, align="R", new_x="LMARGIN", new_y="NEXT")
    y = max(left_bottom, pdf.get_y()) + 4
    pdf.set_draw_color(*INK)
    pdf.set_line_width(0.6)
    pdf.line(MARGIN, y, PAGE_W - MARGIN, y)

    # ลูกค้า / สถานะงาน
    y += 4
    party_w = width * 0.6
    def label(x, yy, text):
        pdf.set_xy(x, yy)
        pdf.set_font("Sarabun", "B", 8)
        pdf.set_text_color(*MUTED)
        pdf.cell(0, 4.5, text, new_x="LEFT", new_y="NEXT")
    label(MARGIN, y, "ลูกค้า")
    pdf.set_font("Sarabun", "B", 9.5)
    pdf.set_text_color(*INK)
    pdf.multi_cell(party_w - 6, 5, s.customer.full_name if s.customer else "ทุกบริษัท", new_x="LEFT", new_y="NEXT")
    pdf.set_font("Sarabun", size=9)
    for line in customer_lines(s.customer):
        pdf.multi_cell(party_w - 6, 4.8, line, new_x="LEFT", new_y="NEXT")
    party_bottom = pdf.get_y()
    label(MARGIN + party_w, y, "สถานะงาน")
    pdf.set_font("Sarabun", size=9.5)
    pdf.set_text_color(*INK)
    pdf.multi_cell(width - party_w, 5, status_text, new_x="LEFT", new_y="NEXT")
    y = max(party_bottom, pdf.get_y()) + 3
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.2)
    pdf.line(MARGIN, y, PAGE_W - MARGIN, y)
    pdf.set_y(y + 4)

    # ตาราง (หัวตารางซ้ำทุกหน้า)
    cols, rows = table(s)
    scale = width / sum(c.width for c in cols)
    pdf.set_font("Sarabun", size=8.5)
    pdf.set_text_color(*INK)
    pdf.set_draw_color(*LINE)
    pdf.set_fill_color(255, 255, 255)  # ตารางใช้สีพื้นปัจจุบันกับแถวข้อมูล — ต้องเป็นสีขาว ไม่ใช่สีโลโก้
    head = FontFace(emphasis="BOLD", fill_color=HEAD_FILL, color=INK)
    with pdf.table(width=width, col_widths=tuple(c.width * scale for c in cols), headings_style=head,
                   line_height=4.4, padding=(1.6, 1.4), borders_layout="HORIZONTAL_LINES",
                   text_align=tuple(c.align.upper() for c in cols)) as tbl:
        tbl.row([c.header for c in cols])
        for values in rows:
            tbl.row(values)
        if not rows:
            r = tbl.row()
            r.cell("ไม่มีงานที่ปิดแล้วตามเงื่อนไขนี้" if o.closed_only else "ไม่มีงานตามเงื่อนไขนี้",
                   colspan=len(cols), align="CENTER", style=FontFace(color=MUTED))

    # จำนวนเงินตัวอักษร (ซ้าย) · ยอดรวม (ขวา)
    if pdf.get_y() > 297 - 14 - 60:
        pdf.add_page()
    y = pdf.get_y() + 5
    tot_w = 74
    words_w = width - tot_w - 8
    label(MARGIN, y, "จำนวนเงิน (ตัวอักษร)")
    pdf.set_fill_color(*BOX_FILL)
    pdf.set_font("Sarabun", "B", 9.5)
    pdf.set_text_color(*INK)
    pdf.multi_cell(words_w, 8, f"({baht_text(s.total)})", fill=True, padding=(0, 3), new_x="LEFT", new_y="NEXT")
    if o.note:
        pdf.ln(1.5)
        label(MARGIN, pdf.get_y(), "หมายเหตุ")
        pdf.set_font("Sarabun", size=9)
        pdf.set_text_color(*INK)
        pdf.multi_cell(words_w, 4.8, o.note, new_x="LEFT", new_y="NEXT")
    words_bottom = pdf.get_y()
    tx = PAGE_W - MARGIN - tot_w
    pdf.set_xy(tx, y)
    for text, amount, grand in totals(s):
        if grand:
            yy = pdf.get_y() + 0.8
            pdf.set_draw_color(*INK)
            pdf.set_line_width(0.4)
            pdf.line(tx, yy, tx + tot_w, yy)
            pdf.set_y(yy + 0.8)
            pdf.set_x(tx)
            pdf.set_font("Sarabun", "B", 11)
            pdf.set_text_color(*INK)
            pdf.cell(tot_w - 30, 7, text)
            pdf.cell(30, 7, _money(amount), align="R", new_x="LMARGIN", new_y="NEXT")
            yy = pdf.get_y() + 0.5
            pdf.set_line_width(0.3)
            pdf.line(tx, yy, tx + tot_w, yy)
            pdf.line(tx, yy + 0.8, tx + tot_w, yy + 0.8)
            pdf.set_y(yy + 1)
        else:
            pdf.set_x(tx)
            pdf.set_font("Sarabun", size=9.5)
            pdf.set_text_color(68, 74, 94)
            pdf.cell(tot_w - 30, 6, text)
            pdf.set_text_color(*INK)
            pdf.cell(30, 6, _money(amount), align="R", new_x="LMARGIN", new_y="NEXT")
    y = max(words_bottom, pdf.get_y()) + 18

    # ช่องลงชื่อ 3 ช่อง
    if y > 297 - 14 - 22:
        pdf.add_page()
        y = pdf.get_y() + 12
    gap = 10
    sign_w = (width - 2 * gap) / 3
    pdf.set_draw_color(*MUTED)
    pdf.set_line_width(0.2)
    pdf.set_dash_pattern(dash=0.6, gap=0.8)
    for i, role in enumerate(["ผู้จัดทำ", "ผู้ตรวจสอบ", "ผู้รับรอง (ลูกค้า)"]):
        x = MARGIN + i * (sign_w + gap)
        pdf.line(x, y, x + sign_w, y)
        pdf.set_xy(x, y + 1.5)
        pdf.set_font("Sarabun", size=9)
        pdf.set_text_color(*INK)
        pdf.cell(sign_w, 5, role, align="C", new_x="LEFT", new_y="NEXT")
        pdf.set_text_color(*MUTED)
        pdf.cell(sign_w, 5, "วันที่ ......../......../........", align="C")
    pdf.set_dash_pattern()
    return bytes(pdf.output())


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
