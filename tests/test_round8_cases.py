"""รอบ 8 (8a59119): เคสละเอียดของหน้านำเข้าแบบใหม่ (การ์ดไฟล์ · รายงานจุดที่ผิด · ตารางแก้ไข) และคำแปล EN / ZH
เฉพาะกรณีที่ test_import_page / test_i18n_complete / test_round6-7 ยังไม่ครอบ"""
from __future__ import annotations

import io
import re

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.core.exceptions import ServiceError, ValidationError
from app.core.i18n import translate
from app.extensions import db
from app.modules.repairs import gsheet, handover_pdf, sheet_import as si
from app.modules.repairs import services as rs
from app.modules.repairs.models import ImportBatch
from app.modules.users.models import User
from tests.conftest import csrf_token, login, post
from tests.test_pdf_import import handover_bytes
from tests.test_round4 import _closed_status, two  # noqa: F401
from tests.test_round6 import SHEET, _count, _fields, _submit, _text  # noqa: F401
from tests.test_users import _new_user_payload

THAI = re.compile("[ก-ฺเ-๛]")
HEAD = "ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\tORI/NON\tร้านซ่อม\tหมายเหตุ"
ROW = "1\t15 Plus\t128GB\tBlack\tSNR8{n:05d}\t\tจอแตก\tNON\t\t"
GS = "https://docs.google.com/spreadsheets/d/" + "a" * 30 + "/edit"


def _go(client, text, customer_id, action="preview", **extra):
    return client.post("/repairs/import", data={"csrf_token": csrf_token(client, "/repairs/import"), "sheet_text": text,
                                                "customer_id": customer_id, "action": action, **extra})


def _page(client, text, customer_id, **extra):
    r = _go(client, text, customer_id, **extra)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def _card(page):
    """การ์ดไฟล์ → (แสดงไหม, ชนิด, ชื่อ, ขนาด)"""
    m = re.search(r'id="import-file"([^>]*)>(.*?)</a>', page, re.S)
    get = lambda key: re.search(rf"data-file-{key}>(.*?)<", m.group(2), re.S).group(1).strip()  # noqa: E731
    return "hidden" not in m.group(1), get("type"), get("name"), get("size")


def _upload(client, name, data):
    return client.post("/repairs/import/file", data={"csrf_token": csrf_token(client, "/repairs/import"),
                                                     "import_file": (io.BytesIO(data), name)})


def _xlsx(rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ================================================================ UPC — การ์ดอัปโหลด / วิธีใช้งาน
def test_upc_01_empty_page(client, two):  # noqa: F811
    login(client, "root")
    page = _text(client, "/repairs/import")
    assert _card(page)[0] is False and re.search(r'id="import-file-count" hidden', page)
    assert 'class="collapse show" id="import-guide"' in page  # ยังไม่มีข้อมูล → เปิดวิธีใช้งานไว้


def test_upc_02_file_to_preview_to_import(app, client, two):  # noqa: F811
    """ไฟล์ Excel จริง → endpoint อ่านไฟล์ → ตัวอย่าง → ตรวจซ้ำ → นำเข้า: ชื่อ/ขนาดไฟล์ไม่หาย และบันทึกที่มา"""
    login(client, "root")
    raw = _xlsx([["Lot", 81, "วันที่", "07-12-69"], HEAD.split("\t"), ROW.format(n=1).split("\t")])
    r = _upload(client, "ล็อต 81.XLSX", raw)
    assert r.status_code == 200 and r.json["kind"] == "table"
    page = _page(client, r.json["text"], two["a"], source_file="ล็อต 81.XLSX", source_size="6 KB")
    assert _card(page) == (True, "XLSX", "ล็อต 81.XLSX", "6 KB")
    assert 'class="collapse " id="import-guide"' in page  # มีตัวอย่างแล้ว → พับวิธีใช้งาน
    page = _submit(client, _fields(page), "recheck", note={0: "ขอเร่ง"}).get_data(as_text=True)
    assert _card(page) == (True, "XLSX", "ล็อต 81.XLSX", "6 KB")
    before = _count(app)
    assert _submit(client, _fields(page), "import").status_code == 302 and _count(app) == before + 1
    with app.app_context():
        b = db.session.execute(select(ImportBatch).order_by(ImportBatch.id.desc())).scalars().first()
        assert (b.source, b.source_name, b.lot_ref) == ("CSV", "ล็อต 81.XLSX", "Lot 81")


@pytest.mark.parametrize("name,kind", [("a.csv", "CSV"), ("no-extension", "SHEET"), ("x.y.longext", "LONG")])
def test_upc_03_file_type_label(client, two, name, kind):  # noqa: F811
    login(client, "root")
    assert _card(_page(client, f"{HEAD}\n{ROW.format(n=2)}", two["a"], source_file=name))[:3] == (True, kind, name)


def test_upc_04_file_name_is_escaped_and_cut(client, two):  # noqa: F811
    login(client, "root")
    evil = '"><script>alert(1)</script>.csv'
    page = _page(client, f"{HEAD}\n{ROW.format(n=3)}", two["a"], source_file=evil, source_size=evil)
    assert "<script>alert(1)" not in page
    page = _page(client, f"{HEAD}\n{ROW.format(n=3)}", two["a"], source_file="ก" * 400 + ".csv")
    assert len(dict(_fields(page))["source_file"]) == 255


def test_upc_05_google_link_replaces_file(app, client, two, monkeypatch):  # noqa: F811
    """เปิดไฟล์แล้วเปลี่ยนใจไปใช้ลิงก์ → การ์ดเป็น Google Sheet และบันทึกที่มาเป็นชีต ไม่ใช่ไฟล์เดิม"""
    login(client, "root")
    page = _page(client, f"{HEAD}\n{ROW.format(n=4)}", two["a"], source_file="old.csv", source_size="9 KB")
    monkeypatch.setattr(gsheet, "fetch", lambda url: f"{HEAD}\n{ROW.format(n=5)}")
    fields = [(n, GS if n == "sheet_url" else v) for n, v in _fields(page)]
    page = _submit(client, fields, "fetch").get_data(as_text=True)
    assert _card(page) == (True, "SHEET", "Google Sheet", "") and "SNR800005" in page and "SNR800004" not in page
    assert _submit(client, _fields(page), "import").status_code == 302
    with app.app_context():
        b = db.session.execute(select(ImportBatch).order_by(ImportBatch.id.desc())).scalars().first()
        assert (b.source, b.source_name) == ("GSHEET", "a" * 30)


def test_upc_06_failed_link_on_fresh_page(client, two, monkeypatch):  # noqa: F811
    def broken(url):
        raise ServiceError(gsheet.NOT_SHARED, field="sheet_url")
    monkeypatch.setattr(gsheet, "fetch", broken)
    login(client, "root")
    r = _go(client, "", two["a"], action="fetch", sheet_url=GS)
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "ดาวน์โหลดชีตเป็น Excel" in page
    assert _card(page)[0] is False and re.search(r'is-invalid"[^>]*id="sheet_url"', page)


def test_upc_07_failed_link_does_not_claim_sheet_was_loaded(app, client, two, monkeypatch):  # noqa: F811
    """มีไฟล์อยู่แล้ว ดึงลิงก์ไม่สำเร็จ → ต้องไม่ขึ้นว่า "Google Sheet อัปโหลดแล้ว" (ข้อมูลที่ค้างเป็นของไฟล์เดิม)"""
    def broken(url):
        raise ServiceError(gsheet.NOT_SHARED, field="sheet_url")
    login(client, "root")
    page = _page(client, f"{HEAD}\n{ROW.format(n=6)}", two["a"], source_file="old.csv")
    monkeypatch.setattr(gsheet, "fetch", broken)
    r = _submit(client, [(n, GS if n == "sheet_url" else v) for n, v in _fields(page)], "fetch", note={0: "แก้ไว้"})
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "ดาวน์โหลดชีตเป็น Excel" in page
    assert _card(page)[:3] == (True, "CSV", "old.csv") and "SNR800006" in page and 'value="แก้ไว้"' in page
    assert _submit(client, _fields(page), "import").status_code == 302  # นำเข้าต่อได้ และบันทึกว่ามาจากไฟล์
    with app.app_context():
        b = db.session.execute(select(ImportBatch).order_by(ImportBatch.id.desc())).scalars().first()
        assert (b.source, b.source_name) == ("CSV", "old.csv")


def test_upc_10_second_link_fails_after_first_sheet(client, two, monkeypatch):  # noqa: F811
    """ดึงชีตแรกสำเร็จ ชีตที่สองไม่สำเร็จ → ไม่เอาข้อมูลชีตแรกมาแสดงเป็นของลิงก์ที่สอง"""
    def broken(url):
        raise ServiceError(gsheet.NOT_SHARED, field="sheet_url")
    login(client, "root")
    monkeypatch.setattr(gsheet, "fetch", lambda url: f"{HEAD}\n{ROW.format(n=20)}")
    page = _go(client, "", two["a"], action="fetch", sheet_url=GS).get_data(as_text=True)
    assert "SNR800020" in page
    monkeypatch.setattr(gsheet, "fetch", broken)
    fields = [(n, GS.replace("aaa", "bbb") if n == "sheet_url" else v) for n, v in _fields(page)]
    page = _submit(client, fields, "fetch").get_data(as_text=True)
    assert _card(page)[0] is False and "SNR800020" not in page and 'id="import-preview"' not in page


@pytest.mark.parametrize("name,data,want", [
    ("a.exe", b"MZ123", "รองรับไฟล์"), ("a.docx", b"PK\x03\x04zz", "รองรับไฟล์"), ("a.xlsx", b"not excel", "ไม่ถูกต้อง"),
    ("a.csv", b"", "กรุณาเลือกไฟล์"), ("a.csv", b"\n\n,,\n", "ไม่มีข้อมูล"), ("a.csv", b"a,b\n" * 1400000, "5 MB")])
def test_upc_08_bad_files(client, two, name, data, want):  # noqa: F811
    login(client, "root")
    r = _upload(client, name, data)
    assert r.status_code == 400 and want in r.json["error"]


def test_upc_09_permission_and_no_prices(client, two, make_user, app):  # noqa: F811
    from tests.test_core_cases import _role
    with app.app_context():
        _role("R8_VIEW", ("repairs", "view"))
    make_user("r8viewer", "R8_VIEW")
    login(client, "staff1")
    page = _page(client, f"{HEAD}\n{ROW.format(n=7)}", two["a"])
    assert "2,600" not in page and "2600" not in page  # STAFF ไม่เห็นราคา
    other = app.test_client()
    login(other, "r8viewer")
    assert other.get("/repairs/import").status_code == 403


# ================================================================ FMT — บอกจุดที่รูปแบบผิด
def test_fmt_01_line_and_column_match_the_excel_file(ctx):
    """ไฟล์ Excel ที่มีแถวว่างและคอลัมน์ว่าง → เลขบรรทัด / ตัวอักษรคอลัมน์ตรงกับที่เห็นใน Excel"""
    from app.modules.repairs import import_files
    raw = _xlsx([["ใบส่งเครื่อง"], [], [], [None, "รุ่น", "อาการ", "SN", "กล่อง", "สี"], [None, "15 Plus", "จอ", "SNX1", "มี", "ดำ"]])
    at = {(n.line, n.col): n.message for n in si.parse(import_files.table_text("a.xlsx", raw)).notices}
    assert "ไม่ใช่หัวตาราง" in at[(1, "")] and "กล่อง" in at[(4, "E")]


def test_fmt_02_column_after_z(ctx):
    head = ["รุ่น", "อาการ", "SN", *[""] * 24, "แปลก"]
    p = si.parse("\t".join(head) + "\n" + "\t".join(["15 Plus", "จอ", "SN1", *[""] * 24, "x"]))
    assert [(n.line, n.col) for n in p.format_issues if "แปลก" in n.message] == [(1, "AB")]


@pytest.mark.parametrize("wrong,right", [("อาการร", "อาการ"), ("รุ่นเครือง", "รุ่น"), ("serail", "SN"), ("ความจุุ", "ความจุ"),
                                         ("ร้านซ่อมม", "ร้านซ่อม"), ("หมายเหต", "หมายเหตุ"), ("imie", "IMEI"),
                                         ("modle", "รุ่น"), ("ควมจุ", "ความจุ"), ("colr", "สี"), ("remrk", "หมายเหตุ")])
def test_fmt_03_misspelled_header_gets_right_hint(ctx, wrong, right):
    p = si.parse(f"ลำดับ\tปัญหา\t{wrong}\tคอลัมน์อื่น\tno\n1\tก\tข\tค\t1")
    assert any(f'ถ้าหมายถึง "{right}"' in n.message for n in p.notices), [n.message for n in p.notices]


@pytest.mark.parametrize("name", ["ราคาซ่อม", "ค่าซ่อม", "วันที่คืน", "วันที่คืนเครื่อง", "วันที่ซ่อมเสร็จ", "Due date", "Update", "stage"])
def test_fmt_04_unrelated_header_gets_no_hint(ctx, name):
    """คอลัมน์คนละความหมาย ต้องไม่แนะนำให้เปลี่ยนชื่อ (ราคา ≠ ร้านซ่อม, วันที่คืน ≠ วันที่รับ)"""
    p = si.parse(f"ลำดับ\tรุ่น\tอาการ\tSN\t{name}\n1\t15 Plus\tจอ\tSN1\t500")
    assert any(f'"{name}"' in n.message for n in p.notices)
    assert not any("ถ้าหมายถึง" in n.message for n in p.notices), [n.message for n in p.notices]


def test_fmt_05_hint_not_given_when_column_already_exists(ctx):
    p = si.parse("ลำดับ\tรุ่น\tอาการ\tอาการร\tSN\n1\t15 Plus\tจอ\tx\tSN1")
    assert not any("ถ้าหมายถึง" in n.message for n in p.notices)


def test_fmt_06_duplicate_column_uses_second_only_when_first_blank(ctx):
    p = si.parse("รุ่น\tอาการ\tSN\tอาการ\n15 Plus\tจอ\tSN1\tแบต\n15 Plus\t\tSN2\tลำโพง")
    assert [r.symptom for r in p.rows] == ["จอ", "ลำโพง"]
    assert [(n.line, n.col) for n in p.format_issues if "ซ้ำกับคอลัมน์ B" in n.message] == [(1, "D")]
    p = si.parse("รุ่น\tอาการ\tSN\tอาการ\n15 Plus\tจอ\tSN1\t")  # คอลัมน์ซ้ำแต่ว่าง → ไม่รบกวน
    assert not any("ซ้ำกับคอลัมน์" in n.message for n in p.notices)


def test_fmt_07_missing_column_is_refused(client, two):  # noqa: F811
    login(client, "root")
    r = _go(client, "รุ่น\tSN\n15 Plus\tSNC1", two["a"])
    page = r.get_data(as_text=True)
    assert r.status_code == 400 and "data-open" in page and "import-preview" not in page


def test_fmt_08_good_file_has_no_format_warning(client, two):  # noqa: F811
    login(client, "root")
    page = _page(client, f"Lot\t9\tวันที่\t07-12-69\n{HEAD}\n{ROW.format(n=8)}", two["a"])
    assert "import-notices" not in page and 'class="import-row-problems' not in page and 'id="import-go"' in page


def test_fmt_09_headerless_rows_are_refused(ctx):
    with pytest.raises(si.WrongFormat):
        si.check_format(ROW.format(n=9))


def test_fmt_10_cell_text_is_escaped(client, two):  # noqa: F811
    login(client, "root")
    x = "<img src=x onerror=alert(1)>"
    page = _page(client, f"{x}\nรุ่น\tอาการ\tSN\tหมายเหตุ\n{x}\t{x}\tSNH1\t{x}", two["a"])
    assert "<img src=x" not in page and "&lt;img src=x" in page


# ================================================================ RWP — ข้อมูลรายแถวที่ผิด
def test_rwp_01_every_error_marks_its_cell(app, client, two):  # noqa: F811
    from tests.test_round4 import IMEIS
    with app.app_context():
        head = HEAD + "\tวันที่"
        cases = {"model": "1\tXX\t\t\tSA1\t\tจอ\t\t\t\t", "symptom": f"2\t15 Plus\t\t\tSA2\t\t{'ก' * 1001}\t\t\t\t",
                 "shop": "3\t15 Plus\t\t\tSA3\t\tจอ\t\tร้านผี\t\t", "date": "4\t15 Plus\t\t\tSA4\t\tจอ\t\t\t\t32/13/69",
                 "imei": "5\t15 Plus\t\t\tSA5\t3.5E+14\tจอ\t\t\t\t", "sn": "6\t15 Plus\t\t\tSA1\t\tจอ\t\t\t\t"}
        p = si.parse("\n".join([head, *cases.values()]))
        assert [r.bad for r in p.rows] == [{k} for k in cases]
        p = si.parse(f"{head}\n1\t15 Plus\t\t\t\t{IMEIS[0]}\tจอ\t\t\t\t")  # เครื่องนี้มีงานค้าง
        assert p.rows[0].bad == {"imei"} and "มีงานค้างอยู่แล้ว" in p.rows[0].errors[0]
        p = si.parse(f"{head}\n1\t15 Plus\t\t\tSA9\t\tจอ\t\t\t\t01/01/80")  # วันในอนาคต
        assert p.rows[0].bad == {"date"}


def test_rwp_02_fixing_the_cell_clears_the_mark(client, two):  # noqa: F811
    login(client, "root")
    page = _page(client, f"{HEAD}\n1\tXX\t\t\tSNF1\t\tจอ\t\t\t", two["a"])
    assert re.search(r'is-invalid"[^>]*name="cell_model"', page) and 'id="import-go"' not in page
    page = _submit(client, _fields(page), "recheck", model={0: "15 Plus"}).get_data(as_text=True)
    assert "is-invalid" not in page and 'id="import-go"' in page


def test_rwp_03_long_lists_are_shortened(client, two):  # noqa: F811
    login(client, "root")
    same = [f"{i}\t15 Plus\t\t\tSNL{i}\t\t\t\t\t" for i in range(1, 21)]
    page = _page(client, "\n".join([HEAD, *same]), two["a"])
    assert "แถว 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15…</b>" in page and "ไม่ถูกต้อง 20 แถว" in page
    each = [f"{i}\tXX{i}\t\t\tSNL{i}\t\tจอ\t\t\t" for i in range(1, 13)]
    page = _page(client, "\n".join([HEAD, *each]), two["a"])
    box = page[page.index('class="import-row-problems'):page.index('class="import-lot')]
    assert box.count("<b>แถว") == 10 and "ดูข้อความที่เหลือ" in box and page.count("ไม่พบรุ่น") == 22


def test_rwp_04_all_rows_removed(app, client, two):  # noqa: F811
    """ลบทุกแถวแล้วกดตรวจ / นำเข้า → ไม่ล่ม ไม่มีงานถูกสร้าง"""
    login(client, "root")
    page = _page(client, f"{HEAD}\n{ROW.format(n=10)}", two["a"])
    kept = [(n, v) for n, v in _fields(page) if not n.startswith("cell_")]
    before = _count(app)
    for action in ("recheck", "import"):
        r = _submit(client, kept, action)
        assert r.status_code in (200, 400) and "ไม่พบข้อมูลเครื่องในไฟล์" in r.get_data(as_text=True)
    assert _count(app) == before


def test_rwp_05_removed_bad_row_is_gone_after_import(app, client, two):  # noqa: F811
    login(client, "root")
    page = _page(client, f"{HEAD}\n1\tXX\t\t\tSND1\t\tจอ\t\t\t\n{ROW.format(n=11).replace('1', '2', 1)}", two["a"])
    seen, kept = {}, []
    for n, v in _fields(page):
        seen[n] = seen.get(n, 0) + 1
        if not n.startswith("cell_") or seen[n] == 2:
            kept.append((n, v))
    r = _submit(client, kept, "import")  # ยังไม่ได้ตรวจหลังลบ → ต้องตรวจใหม่ก่อน
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "กดนำเข้าอีกครั้ง" in page and "SND1" not in page
    before = _count(app)
    assert _submit(client, _fields(page), "import").status_code == 302 and _count(app) == before + 1


# ================================================================ DTF — วันที่รับเมื่อเปลี่ยนไฟล์
@pytest.mark.parametrize("second,want,warn", [
    (f"{HEAD}\n{ROW.format(n=12)}", "", False),                                       # ไฟล์ใหม่ไม่มีแถว Lot
    (f"Lot\t8\tวันที่\t07-12-79\n{HEAD}\n{ROW.format(n=12)}", "", True),              # วันในอนาคต
    (f"Lot\t8\n{HEAD}\n{ROW.format(n=12)}", "", False)])                              # มีแต่เลขล็อต
def test_dtf_01_second_file_never_keeps_first_files_date(client, two, second, want, warn):  # noqa: F811
    login(client, "root")
    page = _page(client, SHEET, two["a"])
    assert dict(_fields(page))["default_date"] == "2026-12-07"
    page = _submit(client, [(n, second if n == "sheet_text" else v) for n, v in _fields(page)], "preview").get_data(as_text=True)
    assert dict(_fields(page))["default_date"] == want and ("เป็นวันในอนาคต" in page) is warn


def test_dtf_02_date_survives_recheck_and_import(app, client, two):  # noqa: F811
    from app.modules.repairs.models import Repair
    login(client, "root")
    page = _page(client, f"Lot\t8\tวันที่\t07-12-69\n{HEAD}\n{ROW.format(n=13)}", two["a"])
    page = _submit(client, _fields(page), "recheck", note={0: "x"}).get_data(as_text=True)
    assert dict(_fields(page))["default_date"] == "2026-12-07"
    assert _submit(client, _fields(page), "import").status_code == 302
    with app.app_context():
        rep = db.session.execute(select(Repair).order_by(Repair.id.desc())).scalars().first()
        assert rep.received_at.date().isoformat() == "2026-12-07"


# ================================================================ PDE — ข้อความเมื่อ PDF ใช้ไม่ได้
def test_pde_01_text_pdf_without_form_fields(client, two):  # noqa: F811
    raw = handover_bytes(lines=["Invoice 2026", "Total 500"], photos=0)
    with pytest.raises(ValidationError, match="ส่งเป็น Excel หรือ CSV"):
        handover_pdf.read(raw)
    login(client, "root")
    r = client.post("/repairs/import-pdf", data={"csrf_token": csrf_token(client, "/repairs/import"), "action": "read",
                                                 "pdf": (io.BytesIO(raw), "invoice.pdf")}, follow_redirects=True)
    assert "ส่งเป็น Excel หรือ CSV" in r.get_data(as_text=True)


# ================================================================ TRX — คำแปล
# ข้อความไทยที่ตั้งใจให้เป็นไทย: ตัวอย่างข้อมูลในเทมเพลต · ชื่อ/ที่อยู่บริษัทและจำนวนเงินตัวอักษรในใบสรุป (เอกสารไทย)
DATA = re.compile("ส่งไป YB|จอเป็นเส้น|ฝาหลังมีรอย|ค้างโลโก้|วันที่|จอแตก|เน็กซ์เจน|จังหวัดนนทบุรี|บาทถ้วน")


def _other(page):
    """ข้อความไทยที่เหลือในหน้า (ตัดสคริปต์ ช่องข้อมูล และปุ่มเลือกภาษา)"""
    page = re.sub(r"<script.*?</script>|<textarea.*?</textarea>|<!--.*?-->", "", page, flags=re.S)
    return [t.strip() for t in re.findall(r">([^<]+)<", page) if THAI.search(t) and t.strip() != "ไทย" and not DATA.search(t)]


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_trx_01_import_problems_page_is_translated(client, two, lang):  # noqa: F811
    login(client, "root")
    client.get(f"/lang/{lang}")
    page = _page(client, "title 26/11/69\nnote\tmodel\tsymptom\tsn\timei\nx\tXX\tscreen\tSNT1\t354564000000000", two["a"], source_file="a.csv")
    box = page[page.index('id="import-form"'):page.index("</form>", page.index('id="import-form"'))]
    left = [t for t in _other(box) if t not in {"รุ่น", "อาการ"}]
    assert not left, left


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_trx_02_select_options_keep_value_and_error(app, client, super_admin, lang):
    """ช่องเลือกที่เขียนใหม่ใน _macros: ส่งค่าได้ คงค่าที่เลือกไว้เมื่อกรอกผิด และยังบังคับเลือก"""
    login(client, "root")
    client.get(f"/lang/{lang}")
    page = _text(client, "/users/new")
    assert re.search(r'<select id="role_id" name="role_id" class="form-select"[^>]*required', page)
    data = _new_user_payload(app, "r8user")
    r = post(client, "/users/new", {**data, "full_name": ""})
    assert r.status_code == 400 and re.search(rf'<option value="{data["role_id"]}" selected', r.get_data(as_text=True))
    assert post(client, "/users/new", data).status_code == 302
    with app.app_context():
        u = db.session.execute(select(User).where(User.username == "r8user")).scalar_one()
        assert str(u.role_id) == str(data["role_id"])
        uid = u.id
    assert re.search(rf'<option value="{data["role_id"]}" selected', _text(client, f"/users/{uid}/edit"))


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_trx_03_bulk_close_problem_is_translated(app, client, two, lang):  # noqa: F811
    with app.app_context():
        closed = _closed_status().id
        rs.delete_repair(two["jobs"][0], two["user"])
    login(client, "root")
    client.get(f"/lang/{lang}")
    r = client.post("/repairs/bulk-close", data={"csrf_token": csrf_token(client, "/repairs"), "status_id": closed,
                                                 "repair_ids": [str(two["jobs"][0])]}, follow_redirects=True)
    alerts = re.findall(r'class="alert[^>]*>(.*?)</div>', r.get_data(as_text=True), re.S)
    assert alerts and not any(THAI.search(a) for a in alerts), alerts


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_trx_04_main_pages_have_no_thai_left(client, two, lang):  # noqa: F811
    login(client, "root")
    client.get(f"/lang/{lang}")
    left = {}
    for url in ("/", "/repairs", "/repairs/new", "/repairs/import", "/repairs/import-pdf", "/repairs/intake-history",
                f"/repairs/{two['jobs'][0]}", "/repairs/summary", "/customers", "/customers/new", f"/customers/{two['a']}",
                "/users", "/users/new", "/roles", "/master-data/statuses", "/master-data/prices", "/audit"):
        r = client.get(url)
        if r.status_code == 200:
            left[url] = _other(r.get_data(as_text=True))
        else:
            left[url] = [f"HTTP {r.status_code}"]
    assert not {k: v for k, v in left.items() if v}


def test_trx_05_thai_is_unchanged(client, two):  # noqa: F811
    login(client, "root")
    assert "ประเภท" in _text(client, "/customers/new") and translate("อาการ", "th") == "อาการ"
