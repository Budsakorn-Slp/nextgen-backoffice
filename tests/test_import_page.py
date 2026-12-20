"""หน้านำเข้า: วิธีใช้งาน · ไม่มีช่องวางข้อมูล · บอกจุดที่ format ผิด · แก้/ลบก่อนนำเข้า"""
from __future__ import annotations

import io
import re

import pytest

from app.core.exceptions import ValidationError
from app.core.i18n import translate
from app.modules.repairs import sheet_import as si
from tests.conftest import csrf_token, login
from tests.test_round4 import two  # noqa: F401
from tests.test_round6 import SHEET, _count, _fields, _submit, _text, preview  # noqa: F401

HEAD = "ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\tORI/NON\tร้านซ่อม\tหมายเหตุ"


def _preview(client, text, customer_id, **extra):
    r = client.post("/repairs/import", data={"csrf_token": csrf_token(client, "/repairs/import"), "sheet_text": text,
                                             "customer_id": customer_id, "action": "preview", **extra})
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_page_has_guide_and_no_paste_box(client, super_admin):
    login(client, "root")
    page = _text(client, "/repairs/import")
    assert "import-guide-toggle" in page and "bi-lightbulb-fill" in page and 'id="import-guide"' in page
    assert re.search(r'<textarea id="sheet_text"[^>]*\bhidden\b', page)  # เก็บข้อมูลไว้ตรวจซ้ำเท่านั้น ไม่แสดง
    assert "หรือวางข้อมูลเอง" not in page and "ใส่ตัวอย่าง" not in page
    assert 'id="sheet-file"' in page and 'name="sheet_url"' in page and "import-preview" not in page


def test_format_errors_say_where_and_how(ctx):
    text = "ใบส่งของ\n\nลำดับ\tรุ่น\tรุ่น\tอาการร\tSN\tบริษัท\tราคา\n1\t15 Plus\t16 Plus\tจอแตก\tSNF0001\tA\t500"
    p = si.parse(text)
    at = {(n.line, n.col): n.message for n in p.format_issues if n.col}
    assert "ซ้ำกับคอลัมน์ B" in at[(3, "C")]           # บรรทัดจริงในไฟล์ (นับบรรทัดว่างด้วย)
    assert 'ถ้าหมายถึง "อาการ"' in at[(3, "D")]        # สะกดผิด → บอกชื่อที่ถูก
    assert "ไม่ได้ใช้" in at[(3, "F")] and at[(3, "G")].endswith("ไม่ได้นำเข้า")
    assert any(n.line == 1 and "ไม่ใช่หัวตาราง" in n.message for n in p.notices)
    missing = next(n for n in p.notices if n.level == "danger")
    assert 'ไม่มีคอลัมน์ "อาการ"' in missing.message and missing.line == 3
    assert p.format_problem


def test_wrong_file_is_called_out(ctx):
    p = si.parse("ชื่อ\tเบอร์โทร\nสมชาย\t0811111111\nสมหญิง\t0822222222")
    assert p.notices[0].level == "danger" and "ไม่ใช่ตารางตามเทมเพลต" in p.notices[0].message and not p.ready
    assert [si._col_letter(i) for i in (0, 25, 26, 27)] == ["A", "Z", "AA", "AB"]


def test_row_errors_are_grouped_and_cells_marked(client, two):  # noqa: F811
    login(client, "root")
    rows = [f"{i}\t15 Plus\t\t\tSNG{i:05d}\t\t" for i in (1, 2)] + ["3\tXX99\t\t\tSNG00003\tABC\tจอ"]
    page = _preview(client, "\n".join([HEAD, *rows]), two["a"])
    assert re.search(r"แถว 1, 2</b> — ไม่ได้ระบุอาการ", page) and re.search(r"แถว 3</b> — IMEI ต้องเป็นตัวเลข", page)
    assert len(re.findall(r'is-invalid"[^>]*name="cell_symptom"', page)) == 2
    assert re.search(r'is-invalid"[^>]*name="cell_imei"', page) and "data-show-bad" in page
    assert "รูปแบบชีตไม่ตรงกับเทมเพลต" not in page  # format ถูก มีแค่ข้อมูลบางแถวที่ผิด


def test_header_only_file(client, two):  # noqa: F811
    login(client, "root")
    page = _preview(client, HEAD, two["a"])
    assert "ไม่พบข้อมูลเครื่องในไฟล์" in page and 'class="collapse show" id="import-guide"' in page


def test_source_name_shown_and_rows_can_be_deleted(app, client, two):  # noqa: F811
    login(client, "root")
    page = _preview(client, SHEET, two["a"], source_file="ล็อต 7.xlsx", source_size="2.4 MB")
    assert "data-file-name>ล็อต 7.xlsx<" in page and "data-file-size>2.4 MB<" in page and "data-file-type>XLSX<" in page
    assert 'class="collapse " id="import-guide"' in page  # มีตัวอย่างแล้ว → พับวิธีใช้งานให้
    # ลบแถวที่ 2 และ 3 ออก (เบราว์เซอร์ไม่ส่งช่องของแถวนั้น) → ตรวจใหม่ → นำเข้าเฉพาะแถวที่เหลือ
    seen, kept = {}, []
    for name, value in _fields(page):
        seen[name] = seen.get(name, 0) + 1
        if not name.startswith("cell_") or seen[name] == 1:
            kept.append((name, value))
    page = _submit(client, kept, "recheck").get_data(as_text=True)
    assert page.count('name="cell_model"') == 1 and "SNEDIT0002" not in page
    before = _count(app)
    assert _submit(client, _fields(page), "import").status_code == 302 and _count(app) == before + 1


def test_new_file_replaces_auto_filled_date(client, two, preview):  # noqa: F811
    """วันที่รับที่ระบบเติมจากไฟล์แรก ต้องไม่ค้างไปใช้กับไฟล์ที่สอง"""
    date_of = lambda html: re.search(r'name="default_date" value="([^"]*)"', html).group(1)  # noqa: E731
    assert date_of(preview) == "2026-12-07"
    fields = [(n, SHEET.replace("\t7\t", "\t8\t").replace("07-12-69", "01-12-69") if n == "sheet_text" else v)
              for n, v in _fields(preview)]
    assert date_of(_submit(client, fields, "preview").get_data(as_text=True)) == "2026-12-01"
    # ผู้ใช้เลือกวันที่เอง → ไม่ทับ
    fields = [(n, "2026-12-03" if n == "default_date" else v) for n, v in fields]
    assert date_of(_submit(client, fields, "preview").get_data(as_text=True)) == "2026-12-03"


def test_pdf_that_is_not_a_handover_form():
    from pypdf import PdfWriter

    from app.modules.repairs import handover_pdf
    w = PdfWriter()
    w.add_blank_page(200, 200)
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(ValidationError, match="ภาพสแกน"):
        handover_pdf.read(buf.getvalue())


def test_new_messages_are_translated(ctx):
    msgs = [n.message for t in ("ลำดับ\tรุ่น\tรุ่น\tอาการร\n1\t15 Plus\tx\tจอ", "ชื่อ\tเบอร์\nก\t08") for n in si.parse(t).notices]
    for m in msgs:
        for lang in ("en", "zh"):
            assert not re.search("ไม่|ระบบ|ให้", translate(m, lang)), m


GOOD = f"{HEAD}\n1\t15 Plus\t\t\tSNOK001\t\tจอ\t\t\t"
WRONG = {
    "คนละไฟล์": "Task Name\tDuration\tStart Date\tStatus\tRemark\nTest\t0:10\t1\tDone\tx",
    "ไม่มีหัวตาราง": "1\t15 Plus\t\t\tSNBAD01\t\tจอ\t\t\t",
    "ขาดคอลัมน์อาการ": "รุ่น\tSN\n15 Plus\tSNBAD02",
    "คอลัมน์เกิน": f"{HEAD}\tราคา\n1\t15 Plus\t\t\tSNBAD03\t\tจอ\t\t\t\t500",
    "หัวตารางสะกดผิด": "รุ่น\tอาการ\tความจุุ\n15 Plus\tจอ\t128GB",
    "คอลัมน์ไม่มีหัว": f"{HEAD}\n1\t15 Plus\t\t\tSNBAD04\t\tจอ\t\t\t\tLOUIN",
}


@pytest.mark.parametrize("text", WRONG.values(), ids=[str(i) for i in range(len(WRONG))])
def test_wrong_format_only_opens_modal(app, client, two, text, monkeypatch):  # noqa: F811
    """ไฟล์ไม่ตรงเทมเพลต → modal ให้ดาวน์โหลดเทมเพลตอย่างเดียว ทุกทางเข้า ไม่มีตัวอย่าง ไม่มีรายการ error ไม่บันทึก"""
    login(client, "root")
    token, before = csrf_token(client, "/repairs/import"), _count(app)
    r = client.post("/repairs/import/file", data={"csrf_token": token, "import_file": (io.BytesIO(text.encode()), "a.tsv")})
    assert r.status_code == 400 and r.json["kind"] == "format" and "text" not in r.json
    monkeypatch.setattr("app.modules.repairs.routes.gsheet.fetch", lambda url: text)
    for action in ("preview", "recheck", "import", "fetch"):
        r = client.post("/repairs/import", data={"csrf_token": token, "sheet_text": text, "customer_id": two["a"],
                                                 "action": action, "sheet_url": "https://docs.google.com/x"})
        page = r.get_data(as_text=True)
        assert r.status_code == 400 and re.search(r'id="format-modal"[^>]*data-open', page), action
        for gone in ("import-preview", "alert-danger", "import-row-problems", "SNBAD"):
            assert gone not in page, (action, gone)
    assert _count(app) == before


def test_wrong_link_keeps_open_file(client, two, monkeypatch):  # noqa: F811
    login(client, "root")
    monkeypatch.setattr("app.modules.repairs.routes.gsheet.fetch", lambda url: WRONG["คนละไฟล์"])
    fields = _fields(_preview(client, GOOD, two["a"], source_file="ok.csv"))
    page = _submit(client, fields, "fetch").get_data(as_text=True)
    assert "data-open" in page and "SNOK001" in page and "data-file-name>ok.csv<" in page


def test_template_file_is_accepted(client, two):  # noqa: F811
    login(client, "root")
    page = _text(client, "/repairs/import")
    assert 'id="format-modal"' in page and "data-open" not in page
    for text in (si.template_csv().decode("utf-8"), f"ส่งซ่อมYB ล็อต 70 26/11/69\n{GOOD}"):  # ชื่อล็อตเหนือหัวตารางได้
        assert "import-preview" in _preview(client, text, two["a"])
