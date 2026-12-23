"""ส่งออกสรุปค่าช่าง (Excel) — 3 แผ่น: สรุปรายคน · สรุปรายบริษัท · รายละเอียดทีละงาน (มี SN / IMEI)

ไม่มีค่าซ่อม (เฉพาะค่าแรงช่าง) · หน้ารายคนส่งออกเฉพาะช่างคนนั้น
"""
from __future__ import annotations

import io
from collections import defaultdict
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.timeutil import format_thai_date, to_local
from app.modules.wages.services import ZERO, Person

_HEAD = PatternFill("solid", fgColor="FFEEF0F6")
_TOTAL = PatternFill("solid", fgColor="FFF4F5F9")
_LINE = Border(bottom=Side("thin", color="FFC9CCD9"))
_MONEY = "#,##0.00"


def _sheet(ws, title: str, period: str, headers: list[str], rows: list[list], widths: list[int],
           money_cols: tuple[int, ...] = (), totals: set[int] = frozenset()) -> None:
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([period])
    ws["A2"].font = Font(color="FF6B7085")
    ws.append([])
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=4, column=c)
        cell.font, cell.fill, cell.border = Font(bold=True), _HEAD, _LINE
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for i, values in enumerate(rows):
        ws.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in values])
        r = ws.max_row
        for cell in ws[r]:
            if cell.data_type == "f":  # ชื่อที่ขึ้นต้นด้วย = ให้เป็นข้อความ ไม่ใช่สูตร
                cell.data_type = "s"
        for c in money_cols:
            ws.cell(row=r, column=c).number_format = _MONEY
        if i in totals:
            for c in range(1, len(headers) + 1):
                ws.cell(row=r, column=c).font = Font(bold=True)
                ws.cell(row=r, column=c).fill = _TOTAL
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = "A5"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def build(people: list[Person], period_text: str) -> bytes:
    people = [p for p in people if p.jobs]
    wb = Workbook()

    # 1) สรุปรายคน
    rows, grand_jobs, grand = [], 0, ZERO
    for p in people:
        rows.append([p.closer.name, len(p.jobs), float(p.amount)])
        grand_jobs, grand = grand_jobs + len(p.jobs), grand + p.amount
    rows.append(["รวม", grand_jobs, float(grand)])
    _sheet(wb.active, "สรุปค่าช่าง รายบุคคล", period_text, ["ช่าง", "จำนวนงาน", "ค่าแรงรวม (บาท)"], rows,
           [28, 12, 18], money_cols=(3,), totals={len(rows) - 1})
    wb.active.title = "สรุปรายคน"

    # 2) สรุปรายบริษัท (บริษัท × ช่าง + รวมของบริษัท)
    by_company: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(lambda: [0, ZERO]))
    for p in people:
        for j in p.jobs.values():
            cell = by_company[j.repair.customer.full_name][p.closer.name]
            cell[0] += 1
            cell[1] += j.amount
    rows, totals = [], set()
    for company in sorted(by_company):
        n, amount = 0, ZERO
        for name, (count, money) in sorted(by_company[company].items(), key=lambda kv: -kv[1][1]):
            rows.append([company, name, count, float(money)])
            n, amount = n + count, amount + money
        totals.add(len(rows))
        rows.append([f"รวม {company}", "", n, float(amount)])
    totals.add(len(rows))
    rows.append(["รวมทุกบริษัท", "", grand_jobs, float(grand)])
    _sheet(wb.create_sheet("สรุปรายบริษัท"), "สรุปค่าช่าง แยกบริษัท", period_text,
           ["บริษัท", "ช่าง", "จำนวนงาน", "ค่าแรง (บาท)"], rows, [32, 24, 12, 16], money_cols=(4,), totals=totals)

    # 3) รายละเอียดทีละงาน
    rows = []
    for p in people:
        for j in sorted(p.jobs.values(), key=lambda j: j.repair.closed_at):
            r, d = j.repair, j.repair.device
            works = ", ".join(w.description + (f" ({w.amount:,.0f})" if w.amount is not None and len(j.rows) > 1 else "")
                              for w in j.rows)
            b = r.import_batch
            lot = " ".join(x for x in b.short_name if x) if b else ""
            rows.append([p.closer.name, r.customer.full_name, format_thai_date(to_local(r.closed_at).date()),
                         r.repair_code, lot, r.sheet_seq if b else None, d.title, d.serial_number or "", d.imei1 or "",
                         works, float(j.amount)])
    rows.append(["รวม", "", "", "", "", None, "", "", "", "", float(grand)])
    _sheet(wb.create_sheet("รายละเอียด"), "รายละเอียดค่าช่าง ทีละงาน", period_text,
           ["ช่าง", "บริษัท", "วันที่ปิดงาน", "เลขที่งาน", "ล็อต", "ลำดับ", "เครื่อง", "SN", "IMEI", "ประเภทงาน",
            "ค่าแรง (บาท)"], rows,
           [20, 28, 14, 16, 22, 8, 30, 18, 18, 36, 14], money_cols=(11,), totals={len(rows) - 1})
    for row in wb["รายละเอียด"].iter_rows(min_row=5, min_col=8, max_col=9):
        for cell in row:
            cell.number_format = "@"  # SN / IMEI เป็นข้อความ (ไม่ให้ Excel ปัดเป็นเลขยกกำลัง)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def period_text(period) -> str:
    if period.start == period.end:
        return f"วันที่ปิดงาน {format_thai_date(period.start)}"
    return f"วันที่ปิดงาน {format_thai_date(period.start)} – {format_thai_date(period.end)}"


def total(people: list[Person]) -> Decimal:
    return sum((p.amount for p in people), ZERO)
