"""Export งานซ่อม: CSV (เปิดด้วย Excel ได้) และ PDF (รายการตามตัวกรอง / ใบสรุปงานรายเครื่อง)

PDF ใช้ fpdf2 + HarfBuzz (text shaping) กับฟอนต์ Sarabun เพื่อให้สระ/วรรณยุกต์ภาษาไทยวางถูกตำแหน่ง
"""
from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

from app.core import xlsx
from app.core.timeutil import format_thai_date, format_thai_datetime, to_local, utcnow
from app.modules.repairs.models import Repair

MAX_EXPORT_ROWS = 5000
FONT_DIR = Path(__file__).resolve().parents[2] / "resources" / "fonts"

def _owner(r: Repair) -> str:
    return r.qc.name if r.qc else (r.technician.name if r.technician else "")


def _detail(r: Repair) -> str:
    found = ", ".join(r.conditions or [])
    items = ", ".join(i.description for i in r.items) or (r.problem_description or "")
    return "\n".join(x for x in (f"พบ: {found}" if found else "", items) if x)


def _due(r: Repair, _stale_days: int) -> str:
    return format_thai_date(r.due_date) if r.due_date and not r.closed_at else ""


# template เดียวของรายการงานซ่อม — CSV / Google Sheet / PDF ใช้คอลัมน์ชุดเดียวกัน
# (หัวคอลัมน์, ค่า(r, stale_days), ความกว้างใน PDF A4 แนวนอน (มม.), ชิดขวาไหม)
LIST_COLUMNS = [
    ("เลขที่งาน", lambda r, d: r.repair_code, 19, False),
    ("วันที่รับ", lambda r, d: format_thai_date(r.received_at), 16, False),
    ("บริษัท", lambda r, d: r.customer.full_name, 27, False),
    ("ผู้รับผิดชอบ", lambda r, d: _owner(r), 20, False),
    ("รุ่น / สี", lambda r, d: " · ".join(x for x in (r.device.model_name, r.device.capacity, r.device.color) if x), 30, False),
    ("SN / IMEI", lambda r, d: " / ".join(x for x in (r.device.serial_number, r.device.imei1) if x), 26, False),
    ("ORI/NON", lambda r, d: r.parts_origin or "", 12, False),
    ("SOH (%)", lambda r, d: "" if r.battery_health is None else str(r.battery_health), 11, True),
    ("อาการที่ตรวจพบ / รายการซ่อม", lambda r, d: _detail(r), 50, False),
    ("สถานะ", lambda r, d: r.status.name, 20, False),
    ("กำหนดส่ง", _due, 16, False),
    ("วันที่ปิดงาน", lambda r, d: format_thai_date(r.closed_at) if r.closed_at else "", 16, False),
    ("ราคา (บาท)", lambda r, d: _num(final_price(r)), 14, True),
]
ID_COLUMN = [c[0] for c in LIST_COLUMNS].index("SN / IMEI")
LIST_PAGE_WIDTH = 277  # A4 แนวนอน 297 มม. − ขอบซ้ายขวา 10 มม.
assert sum(c[2] for c in LIST_COLUMNS) == LIST_PAGE_WIDTH


def list_rows(repairs: list[Repair], stale_days: int) -> list[list[str]]:
    return [[fn(r, stale_days) for _, fn, _, _ in LIST_COLUMNS] for r in repairs]


def items_total(r: Repair) -> Decimal | None:
    prices = [i.price for i in r.items if i.price is not None]
    return sum(prices, Decimal("0")) if prices else None


def final_price(r: Repair) -> Decimal | None:
    """ราคาที่ใช้สรุป: ราคาจริง > ราคาประเมิน > ผลรวมรายการ"""
    for v in (r.actual_price, r.estimated_price, items_total(r)):
        if v is not None:
            return v
    return None


def _num(v) -> str:
    return "" if v is None else f"{v:.2f}"


def _money(v) -> str:
    return "-" if v is None else f"{v:,.2f}"


def _safe(value) -> str:
    """กัน CSV/Formula injection: ค่าที่ขึ้นต้นด้วย = + - @ จะถูกมองเป็นสูตรใน Excel"""
    text = "" if value is None else str(value)
    if text and text[0] in "=+-@\t\r" and not _is_number(text):
        return "'" + text
    return text


def excel_id(value) -> str:
    """SN / IMEI ใน CSV ที่เปิดด้วย Excel: เลขล้วน (หรือแบบ 12E45) ใส่ Tab นำ → Excel เก็บเป็นข้อความ ไม่ขึ้น 3.56E+14
    (Tab มองไม่เห็น และตอนนำเข้ากลับระบบตัดออกให้)"""
    text = _safe(value)
    return "\t" + text if text and _is_number(text) else text


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def to_csv(repairs: list[Repair], stale_days: int, bom: bool = True) -> bytes:
    """CSV ตาม LIST_COLUMNS — bom=True ให้ Excel อ่านภาษาไทยถูก (Google Sheet ใช้ได้ทั้งสองแบบ)"""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([c[0] for c in LIST_COLUMNS])
    for row in list_rows(repairs, stale_days):
        w.writerow([excel_id(v) if bom and i == ID_COLUMN else _safe(v) for i, v in enumerate(row)])
    return (("﻿" if bom else "") + buf.getvalue()).encode("utf-8")


def to_xlsx(repairs: list[Repair], stale_days: int) -> bytes:
    """Excel ตาม LIST_COLUMNS — SN / IMEI เป็นข้อความ ราคา / SOH เป็นตัวเลข"""
    rows = [[c[0] for c in LIST_COLUMNS], *list_rows(repairs, stale_days)]
    formats = {"SOH (%)": "0", "ราคา (บาท)": "#,##0.00"}
    return xlsx.table(rows, [round(c[2] * 0.8) + 4 for c in LIST_COLUMNS], "งานซ่อม",
                      numbers={i: formats[c[0]] for i, c in enumerate(LIST_COLUMNS, start=1) if c[0] in formats})


# ---------------------------------------------------------------- PDF
class _Pdf(FPDF):
    def __init__(self, title: str, orientation: str = "P"):
        super().__init__(orientation=orientation, unit="mm", format="A4")
        self.doc_title = title
        self.add_font("Sarabun", "", str(FONT_DIR / "Sarabun-Regular.ttf"))
        self.add_font("Sarabun", "B", str(FONT_DIR / "Sarabun-Bold.ttf"))
        self.set_text_shaping(True)
        self.set_auto_page_break(True, margin=15)
        self.set_margins(12, 12, 12)
        self.set_title(title)
        self.set_creator("NextGen Backoffice")
        self.printed_at = format_thai_datetime(utcnow())

    def footer(self):
        self.set_y(-11)
        self.set_font("Sarabun", size=8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 5, f"{self.doc_title} · พิมพ์เมื่อ {self.printed_at}", align="L")
        self.set_x(self.l_margin)
        self.cell(0, 5, f"หน้า {self.page_no()}/{{nb}}", align="R")
        self.set_text_color(0, 0, 0)

    def heading(self, text: str, sub: str | None = None):
        self.set_font("Sarabun", "B", 16)
        self.cell(0, 9, text, new_x="LMARGIN", new_y="NEXT")
        if sub:
            self.set_font("Sarabun", size=10)
            self.set_text_color(90, 90, 90)
            self.multi_cell(0, 5.5, sub, new_x="LMARGIN", new_y="NEXT")
            self.set_text_color(0, 0, 0)
        self.ln(2)


HEAD = FontFace(emphasis="BOLD", fill_color=(232, 236, 248))


def list_pdf(repairs: list[Repair], subtitle: str, stale_days: int) -> bytes:
    """A4 แนวนอน คอลัมน์เดียวกับ CSV — หัวตารางซ้ำทุกหน้า"""
    pdf = _Pdf("รายงานงานซ่อม", orientation="L")
    pdf.set_margins(10, 10, 10)
    pdf.add_page()
    pdf.heading("รายงานงานซ่อม", subtitle)
    pdf.set_font("Sarabun", size=8)
    total = Decimal("0")
    with pdf.table(width=LIST_PAGE_WIDTH, col_widths=tuple(c[2] for c in LIST_COLUMNS), headings_style=HEAD,
                   line_height=4.4, text_align=tuple("RIGHT" if c[3] else "LEFT" for c in LIST_COLUMNS),
                   padding=1) as table:
        table.row([c[0] for c in LIST_COLUMNS])
        for r, row in zip(repairs, list_rows(repairs, stale_days)):
            total += final_price(r) or 0
            table.row([v or "-" for v in row])
    pdf.ln(3)
    pdf.set_font("Sarabun", "B", 10)
    pdf.cell(0, 7, f"รวม {len(repairs):,} งาน · ยอดรวม {_money(total)} บาท", align="R")
    return bytes(pdf.output())


def job_pdf(r: Repair) -> bytes:
    pdf = _Pdf(f"ใบสรุปงานซ่อม {r.repair_code}")
    pdf.add_page()
    pdf.heading(f"ใบสรุปงานซ่อม {r.repair_code}", f"สถานะ: {r.status.name}")

    def pairs(rows):
        with pdf.table(col_widths=(35, 151), first_row_as_headings=False, line_height=6, padding=1.5,
                       borders_layout="HORIZONTAL_LINES") as t:
            for k, v in rows:
                row = t.row()
                row.cell(k, style=FontFace(emphasis="BOLD"))
                row.cell(str(v) if v not in (None, "") else "-")
        pdf.ln(3)

    pdf.set_font("Sarabun", size=10)
    d = r.device
    pairs([
        ("บริษัท", r.customer.full_name),
        ("QC", r.qc.name if r.qc else None),
        ("วันที่รับเครื่อง", format_thai_datetime(r.received_at)),
        ("วันที่ปิดงาน", format_thai_datetime(r.closed_at) if r.closed_at else None),
        ("คนปิดงาน", r.closer.name if r.closer else None),
        ("รุ่น", d.title),
        ("Model Number", d.model_number),
        ("SN", d.serial_number),
        ("IMEI", d.imei1),
        ("Barcode", d.tag_code),
        ("SOH", f"{r.battery_health}%" if r.battery_health is not None else None),
        ("ORI/NON", r.parts_origin),
        ("อาการที่ตรวจพบ", ", ".join(r.conditions or [])),
        ("อาการที่บริษัทแจ้ง", r.problem_description),
        ("หมายเหตุ", r.condition_note),
    ])

    pdf.set_font("Sarabun", "B", 12)
    pdf.cell(0, 8, "รายการซ่อมและราคา", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Sarabun", size=10)
    with pdf.table(col_widths=(12, 134, 40), headings_style=HEAD, line_height=6, padding=1.5,
                   text_align=("CENTER", "LEFT", "RIGHT")) as t:
        t.row(("#", "รายการ", "ราคา (บาท)"))
        for n, it in enumerate(r.items, 1):
            t.row((str(n), it.description, _money(it.price)))
        if not r.items:
            t.row(("", "ไม่มีรายการ", ""))
    pdf.ln(2)
    summary = [("รวมตามรายการ", items_total(r)), ("ราคาประเมิน", r.estimated_price), ("ราคาซ่อมจริง", r.actual_price)]
    pdf.set_font("Sarabun", size=10)
    for label, v in summary:
        pdf.cell(146, 6, label, align="R")
        pdf.cell(40, 6, _money(v), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Sarabun", "B", 12)
    pdf.cell(146, 8, "ยอดสุทธิ", align="R")
    pdf.cell(40, 8, _money(final_price(r)) + " บาท", align="R", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def filename(prefix: str, ext: str) -> str:
    return f"{prefix}-{to_local(utcnow()).strftime('%Y%m%d-%H%M')}.{ext}"
