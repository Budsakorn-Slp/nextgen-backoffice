"""ไฟล์ที่เปิดในหน้านำเข้า → ชนิดของไฟล์ + ข้อความตาราง (คั่นด้วย Tab) สำหรับ sheet_import.parse

- CSV / TSV / TXT  → ตารางหลายเครื่อง
- Excel .xlsx / .xls → ตารางหลายเครื่อง (อ่านชีตแรกที่มีข้อมูล ค่าเป็นข้อความตามที่เห็นในชีต)
- PDF              → แบบฟอร์มส่งมอบอุปกรณ์ (1 เครื่อง) — ส่งต่อให้ pdf_import
ข้อมูลในไฟล์ไม่ถูกเขียนลง log
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, time

from app.core.exceptions import ValidationError

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000
MAX_COLS = 40
TABLE_EXT = {".csv", ".tsv", ".txt", ".xlsx", ".xls"}
ACCEPT = ".csv,.tsv,.txt,.xlsx,.xls,.pdf"


def kind(filename: str | None, head: bytes = b"") -> str:
    """'pdf' | 'table' (ดูจากเนื้อไฟล์ก่อน แล้วค่อยดูนามสกุล)"""
    name = (filename or "").lower()
    if head.startswith(b"%PDF") or name.endswith(".pdf"):
        return "pdf"
    ext = name[name.rfind("."):] if "." in name else ""
    if ext in TABLE_EXT:
        return "table"
    raise ValidationError("รองรับไฟล์ CSV, Excel (.xlsx / .xls) และ PDF เท่านั้น", field="import_file")


def _cell(value) -> str:
    """ค่าในเซลล์ → ข้อความ (เลขยาวอย่าง IMEI ต้องไม่กลายเป็น 3.5E+14 / วันที่เป็น วว/ดด/ปปปป)"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y") if value.time() == time(0) else value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return " ".join(str(value).replace("\t", " ").split())


def _tsv(rows) -> str:
    out = []
    for row in rows:
        cells = [_cell(v) for v in list(row)[:MAX_COLS]]
        while cells and not cells[-1]:
            cells.pop()
        out.append("\t".join(cells))
        if len(out) > MAX_ROWS:
            break
    while out and not out[-1]:
        out.pop()
    if not out:
        raise ValidationError("ไฟล์ไม่มีข้อมูล", field="import_file")
    return "\n".join(out)


def _xlsx(data: bytes) -> str:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # ไฟล์เสีย / ไม่ใช่ xlsx / มีรหัสผ่าน
        raise ValidationError("เปิดไฟล์ Excel ไม่ได้ (ไฟล์เสียหรือมีรหัสผ่าน) — ลอง Save As เป็น .xlsx หรือ CSV",
                              field="import_file") from e
    try:
        for ws in wb.worksheets:
            rows = [r for r in ws.iter_rows(values_only=True, max_row=MAX_ROWS + 50)]
            if any(any(v not in (None, "") for v in r) for r in rows):
                return _tsv(rows)
    finally:
        wb.close()
    raise ValidationError("ไฟล์ไม่มีข้อมูล", field="import_file")


def _xls(data: bytes) -> str:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception as e:
        raise ValidationError("เปิดไฟล์ Excel (.xls) ไม่ได้ — ลอง Save As เป็น .xlsx หรือ CSV", field="import_file") from e
    for sh in book.sheets():
        if not sh.nrows:
            continue
        rows = []
        for r in range(min(sh.nrows, MAX_ROWS + 50)):
            row = []
            for c in range(min(sh.ncols, MAX_COLS)):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                else:
                    row.append(cell.value)
            rows.append(row)
        return _tsv(rows)
    raise ValidationError("ไฟล์ไม่มีข้อมูล", field="import_file")


def _text_file(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp874"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValidationError("อ่านไฟล์ไม่ได้ — บันทึกไฟล์เป็น CSV UTF-8 แล้วลองใหม่", field="import_file")
    sample = text[:4096]
    delim = "\t" if sample.count("\t") >= sample.count(",") else ","
    return _tsv(csv.reader(io.StringIO(text), delimiter=delim))


def table_text(filename: str | None, data: bytes) -> str:
    """ไฟล์ตาราง → ข้อความคั่นด้วย Tab (แถวละบรรทัด)"""
    if not data:
        raise ValidationError("กรุณาเลือกไฟล์", field="import_file")
    if len(data) > MAX_BYTES:
        raise ValidationError("ไฟล์ตารางใหญ่เกิน 5 MB", field="import_file")
    if data[:4] == b"PK\x03\x04":
        return _xlsx(data)
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _xls(data)
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xls")):
        raise ValidationError("ไฟล์ Excel ไม่ถูกต้อง — ลอง Save As เป็น .xlsx หรือ CSV", field="import_file")
    return _text_file(data)
