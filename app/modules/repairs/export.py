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

from app.core.timeutil import format_thai_date, format_thai_datetime, to_local, utcnow
from app.modules.repairs.models import Repair

MAX_EXPORT_ROWS = 5000
FONT_DIR = Path(__file__).resolve().parents[2] / "resources" / "fonts"

CSV_COLUMNS = [
    ("เลขที่งาน", lambda r: r.repair_code),
    ("วันที่รับ", lambda r: format_thai_datetime(r.received_at)),
    ("บริษัท", lambda r: r.customer.full_name),
    ("รุ่น", lambda r: r.device.model_name),
    ("ความจุ", lambda r: r.device.capacity or ""),
    ("สี", lambda r: r.device.color or ""),
    ("Model Number", lambda r: r.device.model_number or ""),
    ("SN", lambda r: r.device.serial_number or ""),
    ("IMEI", lambda r: r.device.imei1 or ""),
    ("SOH (%)", lambda r: "" if r.battery_health is None else r.battery_health),
    ("อาการที่ตรวจพบ", lambda r: ", ".join(r.conditions or [])),
    ("รายการซ่อม", lambda r: ", ".join(i.description for i in r.items)),
    ("ราคารายการรวม", lambda r: _num(items_total(r))),
    ("ราคาประเมิน", lambda r: _num(r.estimated_price)),
    ("ราคาซ่อมจริง", lambda r: _num(r.actual_price)),
    ("สถานะ", lambda r: r.status.name),
    ("QC", lambda r: r.qc.name if r.qc else ""),
    ("ร้านซ่อม", lambda r: r.repair_shop.name if r.repair_shop else ""),
    ("วันที่ปิดงาน", lambda r: format_thai_datetime(r.closed_at) if r.closed_at else ""),
    ("อาการที่บริษัทแจ้ง", lambda r: r.problem_description or ""),
    ("หมายเหตุ", lambda r: r.condition_note or ""),
]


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


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def to_csv(repairs: list[Repair]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([name for name, _ in CSV_COLUMNS])
    for r in repairs:
        w.writerow([_safe(fn(r)) for _, fn in CSV_COLUMNS])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM → Excel อ่านภาษาไทยถูก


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


def list_pdf(repairs: list[Repair], subtitle: str) -> bytes:
    pdf = _Pdf("รายงานงานซ่อม", orientation="L")
    pdf.add_page()
    pdf.heading("รายงานงานซ่อม", subtitle)
    pdf.set_font("Sarabun", size=9)
    cols = ("เลขที่งาน", "วันที่รับ", "บริษัท", "เครื่อง", "SN / IMEI", "อาการที่พบ / รายการซ่อม", "QC", "สถานะ",
            "ปิดงาน", "ราคา (บาท)")
    total = Decimal("0")
    with pdf.table(col_widths=(20, 19, 28, 32, 32, 60, 18, 26, 19, 19), headings_style=HEAD, line_height=5,
                   text_align=("LEFT",) * 9 + ("RIGHT",), padding=1.2) as table:
        table.row(cols)
        for r in repairs:
            price = final_price(r)
            total += price or 0
            detail = ", ".join(i.description for i in r.items) or (r.problem_description or "")
            if r.conditions:
                detail = "พบ: " + ", ".join(r.conditions) + ("\n" + detail if detail else "")
            table.row((r.repair_code, format_thai_date(r.received_at), r.customer.full_name, r.device.title,
                       r.device.serial_number or r.device.imei1 or "-", detail, r.qc.name if r.qc else "-",
                       r.status.name, format_thai_date(r.closed_at) if r.closed_at else "-", _money(price)))
    pdf.ln(3)
    pdf.set_font("Sarabun", "B", 11)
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
        ("รุ่น", d.title),
        ("Model Number", d.model_number),
        ("SN", d.serial_number),
        ("IMEI", d.imei1),
        ("Barcode", d.tag_code),
        ("SOH", f"{r.battery_health}%" if r.battery_health is not None else None),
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
