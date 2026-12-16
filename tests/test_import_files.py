"""หน้านำเข้ารวม: ปุ่มเปิดไฟล์เดียว รับ CSV / Excel (.xlsx / .xls) / PDF — ตารางเข้าช่องข้อมูล, PDF ไปหน้าตรวจทาน"""
from __future__ import annotations

import io
from datetime import datetime

import pytest
from openpyxl import Workbook

from app.core.exceptions import ValidationError
from app.modules.repairs import import_files
from tests.conftest import csrf_token, login

HEADER = ["ลำดับ", "รุ่น", "ความจุ", "สี", "SN", "IMEI", "อาการ"]


def _xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _xls_bytes() -> bytes:
    """ไฟล์ .xls (BIFF8) ขนาดเล็กที่สร้างด้วย xlwt ไม่ได้ (ไม่มีในระบบ) → ใช้ไฟล์ OLE ปลอมทดสอบเส้นทางผิดพลาด"""
    return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600


# ---------------------------------------------------------------- อ่านไฟล์
def test_kind_by_content_and_extension():
    assert import_files.kind("a.pdf") == "pdf"
    assert import_files.kind("scan.bin", b"%PDF-1.7") == "pdf"
    for name in ("a.csv", "a.TSV", "a.txt", "a.xlsx", "a.xls"):
        assert import_files.kind(name) == "table"
    with pytest.raises(ValidationError, match="รองรับไฟล์"):
        import_files.kind("photo.jpg")


def test_xlsx_keeps_long_numbers_and_dates():
    data = _xlsx([["ส่งซ่อมYB ล็อต 70"], HEADER + ["วันที่"],
                  [1, "15 Plus", "128GB", "Pink", "SNX00001", 354564123456789, "จอเสีย", datetime(2026, 11, 26)],
                  [2, "15 Pro", None, None, None, "353918050000007", "แบต"]])
    text = import_files.table_text("lot.xlsx", data)
    lines = text.split("\n")
    assert lines[0] == "ส่งซ่อมYB ล็อต 70"
    assert lines[2].split("\t") == ["1", "15 Plus", "128GB", "Pink", "SNX00001", "354564123456789", "จอเสีย", "26/11/2026"]
    assert lines[3].split("\t")[5] == "353918050000007" and "E+" not in text


def test_csv_utf8_and_thai_windows_encoding():
    assert import_files.table_text("a.csv", "รุ่น,SN\n15 Plus,SN1\n".encode("utf-8-sig")) == "รุ่น\tSN\n15 Plus\tSN1"
    assert import_files.table_text("a.csv", "รุ่น,SN\n15,SN1\n".encode("cp874")).startswith("รุ่น\tSN")
    assert import_files.table_text("a.tsv", "รุ่น\tSN\n15\tSN1".encode()) == "รุ่น\tSN\n15\tSN1"


def test_bad_or_empty_files():
    with pytest.raises(ValidationError, match="เลือกไฟล์"):
        import_files.table_text("a.csv", b"")
    with pytest.raises(ValidationError, match="ไม่มีข้อมูล"):
        import_files.table_text("a.xlsx", _xlsx([]))
    with pytest.raises(ValidationError, match="Excel"):
        import_files.table_text("a.xlsx", b"PK\x03\x04 broken zip")
    with pytest.raises(ValidationError, match=r"\.xls"):
        import_files.table_text("a.xls", _xls_bytes())
    with pytest.raises(ValidationError, match="Excel"):
        import_files.table_text("a.xlsx", b"just text")
    with pytest.raises(ValidationError, match="5 MB"):
        import_files.table_text("a.csv", b"x" * (import_files.MAX_BYTES + 1))


# ---------------------------------------------------------------- หน้าเว็บ
def test_import_page_has_one_file_button_for_all_types(client, super_admin):
    login(client, "root")
    page = client.get("/repairs/import").get_data(as_text=True)
    assert 'accept=".csv,.tsv,.txt,.xlsx,.xls,.pdf"' in page
    assert "เปิดไฟล์ CSV" not in page and 'name="pdf"' in page
    assert "/repairs/import-pdf" in page  # PDF ส่งไปหน้าตรวจทาน
    tabs = page[page.index("intake-tabs"):page.index("</nav>", page.index("intake-tabs"))]
    assert "เพิ่มด้วย PDF" not in tabs and "เพิ่มหลายเครื่อง" in tabs  # ยุบแท็บ PDF เข้าหน้านำเข้า


def test_upload_excel_returns_table_text(client, super_admin):
    login(client, "root")
    token = csrf_token(client, "/repairs/import")
    data = _xlsx([HEADER, [1, "15 Plus", "128GB", "Pink", "SNX00001", 354564123456789, "จอเสีย"]])
    r = client.post("/repairs/import/file", data={"csrf_token": token, "import_file": (io.BytesIO(data), "a.xlsx")},
                    content_type="multipart/form-data")
    assert r.status_code == 200 and r.is_json
    assert r.json["text"].split("\n")[1].split("\t")[5] == "354564123456789"
    bad = client.post("/repairs/import/file", data={"csrf_token": token, "import_file": (io.BytesIO(b"x"), "a.jpg")},
                      content_type="multipart/form-data")
    assert bad.status_code == 400 and "รองรับไฟล์" in bad.json["error"]
    pdf = client.post("/repairs/import/file", data={"csrf_token": token,
                                                    "import_file": (io.BytesIO(b"%PDF-1.4"), "a.pdf")},
                      content_type="multipart/form-data")
    assert pdf.status_code == 400 and pdf.json["kind"] == "pdf"
    assert client.post("/repairs/import/file", data={"import_file": (io.BytesIO(data), "a.xlsx")},
                       content_type="multipart/form-data").status_code == 400  # ไม่มี CSRF


def test_upload_needs_import_permission(app, client, make_user):
    from tests.test_core_cases import _role
    with app.app_context():
        _role("LOOKER2", ("repairs", "view"))
    make_user("looker2", "LOOKER2")
    login(client, "looker2")
    assert client.post("/repairs/import/file").status_code in (400, 403)
    assert client.get("/repairs/import").status_code == 403
