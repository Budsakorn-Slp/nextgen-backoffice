"""รอบ 5 (298f9ec / fa4fb88 / f57abd7 / 43ab87a): กรณีขอบที่ยังไม่มีเทส

VPR  สิทธิ์ดูราคา — ราคาต้องไม่หลุดในหน้าเว็บ / แก้ราคาผ่านคำขอที่แต่งเองไม่ได้
PRC  ใบราคาแยกบริษัท — คัดลอกใบราคา
BLK  ปิดหลายงานพร้อมกัน — ล็อตส่งคืน / งานที่ไม่มีจริง / จำกัดจำนวน / ข้ามงานที่ปิดแล้ว
UPD  แก้ไขล่าสุด — คำสั่งที่ไม่สำเร็จไม่เปลี่ยนเวลา
LOTX ล็อตจากหัวชีต — ล็อตที่ไม่มีจริง / ข้อความอันตราย / เลือกตามบริษัท / ใบสรุปใช้บริษัทของล็อต
FILE เปิดไฟล์ Excel / CSV / PDF จากหน้านำเข้า
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.core.exceptions import NotFound, ValidationError
from app.extensions import db
from app.modules.master_data import services as ms
from app.modules.repairs import import_files, import_lots, lots, sheet_import, stock
from app.modules.repairs import services as rs
from app.modules.repairs.models import ImportBatch, Repair
from app.modules.repairs.services import ItemData
from tests.conftest import csrf_token, login, make_closer, post
from tests.test_round4 import IMEIS, _closed_status, two  # noqa: F401 — fixture

HEADER = ["ลำดับ", "รุ่น", "ความจุ", "สี", "SN", "IMEI", "อาการ", "วันที่"]


def _xlsx(*sheets) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for i, rows in enumerate(sheets):
        ws = wb.create_sheet(f"S{i}")
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _repair_with_manual_price(app, two, price="457") -> int:  # noqa: F811
    """งานของบริษัท A ที่มีรายการนอกใบราคาราคา 457 (บันทึกโดยผู้ดูแล)"""
    from app.modules.devices import services as ds
    from app.modules.devices.services import DeviceData

    with app.app_context():
        d = ds.create_device(two["a"], DeviceData(brand_id=two["brand"], model_id=two["m15"],
                                                  serial_number="MANUALSN01"), two["user"])
        rep = rs.create_repair(two["a"], d.id, rs.RepairData(
            problem_description="ตรวจเช็ค", items=[ItemData(description="ค่าบริการพิเศษ", price=price)]), two["user"])
        return rep.id


# ================================================================ VPR สิทธิ์ดูราคา
def test_vpr_01_manual_item_price_not_in_page_source(app, client, two):  # noqa: F811
    rid = _repair_with_manual_price(app, two)
    login(client, "staff1")
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "ค่าบริการพิเศษ" in detail
    assert "457" not in re.sub(r"\?v=\d+", "", detail)  # ?v= = เวลาแก้ไฟล์ static


def test_vpr_02_staff_page_has_no_company_price_anywhere(app, client, two):  # noqa: F811
    """รายการจากใบราคา (2600) ไม่อยู่ในหน้ารายละเอียด / แก้ไข / รายการ ของคนไม่มีสิทธิ์ดูราคา (รวมประวัติการแก้ไข)"""
    with app.app_context():
        rep = db.session.get(Repair, two["jobs"][0])
        rs.update_repair(rep.id, rs.RepairData(problem_description="จอแตก", items=[
            ItemData(description="เปลี่ยนหน้าจอ", fault_type_id=two["screen"], price="2600")]),
            rep.version, two["user"], True)
    login(client, "staff1")
    for url in (f"/repairs/{two['jobs'][0]}", f"/repairs/{two['jobs'][0]}/edit", "/repairs"):
        page = client.get(url).get_data(as_text=True)
        assert "2600" not in page and "2,600" not in page, url


def test_vpr_03_staff_cannot_change_manual_price_by_crafted_post(app, client, two):  # noqa: F811
    rid = _repair_with_manual_price(app, two)
    login(client, "staff1")
    with app.app_context():
        version = db.session.get(Repair, rid).version
    r = post(client, f"/repairs/{rid}/items", {"version": version, "item_desc": ["ค่าบริการพิเศษ"],
                                               "item_price": ["1"]}, token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, rid)
        assert [i.price for i in rep.items] == [Decimal("457.00")]


def test_vpr_04_staff_resave_keeps_manual_price(app, client, two):  # noqa: F811
    """คนไม่มีสิทธิ์ดูราคากดบันทึกอาการซ้ำ (ไม่แตะราคา) → ราคารายการนอกใบราคาเดิมต้องไม่หาย"""
    rid = _repair_with_manual_price(app, two)
    login(client, "staff1")
    with app.app_context():
        version = db.session.get(Repair, rid).version
    r = post(client, f"/repairs/{rid}/items", {"version": version, "item_desc": ["ค่าบริการพิเศษ"],
                                               "item_price": ["457"], "fault_ids": [str(two["screen"])]},
             token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, rid)
        prices = sorted(i.price for i in rep.items)
        assert prices == [Decimal("457.00"), Decimal("2600.00")] and rep.estimated_price == Decimal("3057.00")


# ================================================================ PRC ใบราคาแยกบริษัท
def test_prc_01_copy_from_empty_company_does_not_wipe(app, two):  # noqa: F811
    from app.modules.customers import services as cs
    from app.modules.customers.services import CustomerData

    with app.app_context():
        empty = cs.create_customer(CustomerData(full_name="Gamma Co", customer_type="CORPORATE",
                                                phone="023333333"), two["user"])
        ms.delete_prices(two["screen"], None, two["user"], empty.id)  # บริษัทใหม่ได้ราคาเริ่มต้นมาแล้ว → ลบให้ว่าง
        with pytest.raises(ValidationError):
            ms.copy_prices(empty.id, two["a"], two["user"])
        assert ms.price_map(two["m15"], two["a"])[two["screen"]] == "2600.00"


def test_prc_02_copy_replaces_target_and_keeps_source(app, two):  # noqa: F811
    with app.app_context():
        from app.modules.master_data.models import FaultType
        battery = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนแบตเตอรี่")).scalar_one()
        ms.save_prices(battery.id, {two["m15"]: "999"}, two["user"], two["b"])  # B มีราคาที่ A ไม่มี
        assert ms.copy_prices(two["a"], two["b"], two["user"]) == 1
        b = ms.price_map(two["m15"], two["b"])
        assert b == {two["screen"]: "2600.00"}  # แทนที่ทั้งใบ (ราคาแบตของ B หายตามที่ออกแบบ)
        assert ms.price_map(two["m15"], two["a"]) == {two["screen"]: "2600.00"}


def test_prc_03_individual_customer_has_no_price_list(app, client, two):  # noqa: F811
    """ลูกค้าบุคคลไม่มีใบราคา → รับงานได้ ราคาว่าง (ไม่ดึงราคาของบริษัทอื่นมาใช้)"""
    from app.modules.customers import services as cs
    from app.modules.customers.services import CustomerData

    with app.app_context():
        person = cs.create_customer(CustomerData(full_name="คุณสมชาย", customer_type="INDIVIDUAL",
                                                 phone="0812345678"), two["user"])
        pid = person.id
        assert ms.price_map(two["m15"], pid) == {}
        assert all(c.id != pid for c in ms.price_companies())
    login(client, "root")
    r = post(client, "/repairs/new", {"customer_id": pid, "brand_id": two["brand"], "model_id": two["m15"],
                                      "serial_number": "PERSONSN01", "fault_ids": [str(two["screen"])],
                                      "then": "view"}, token_page="/repairs/new")
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    with app.app_context():
        rep = db.session.get(Repair, int(r.headers["Location"].rsplit("/", 1)[1]))
        assert rep.items[0].price is None


def test_prc_04_copy_needs_price_list_edit(app, client, make_user, two):  # noqa: F811
    from tests.test_core_cases import _role
    with app.app_context():
        _role("PRICEVIEW", ("price_list", "view"))
    make_user("pricer", "PRICEVIEW")
    login(client, "pricer")
    r = post(client, "/master-data/price-list/copy", {"customer_id": two["b"], "from_customer_id": two["a"]})
    assert r.status_code in (302, 403)
    with app.app_context():
        assert ms.price_map(two["m15"], two["b"])[two["screen"]] == "3100.00"


# ================================================================ BLK ปิดหลายงาน
def test_blk_01_bulk_close_puts_jobs_in_return_lot(app, two):  # noqa: F811
    with app.app_context():
        done, problems = rs.bulk_close(two["jobs"][:2], _closed_status().id, "คืนทั้งชุด", two["user"], True)
        assert len(done) == 2 and problems == []
        stock.return_to_company(two["jobs"][:2], None, two["user"])
        for rid in two["jobs"][:2]:
            assert [t["direction"] for t in lots.trace(rid)] == [lots.IN, lots.OUT]


def test_blk_02_bulk_close_skips_missing_and_dedupes(app, two):  # noqa: F811
    with app.app_context():
        j = two["jobs"][0]
        done, problems = rs.bulk_close([j, j, 99999999], _closed_status().id, None, two["user"], True)
        assert len(done) == 1 and problems == []
        assert len([h for h in rs.status_history(j) if h.to_status_id == _closed_status().id]) == 1


def test_blk_03_bulk_close_limit(app, two):  # noqa: F811
    with app.app_context():
        with pytest.raises(ValidationError, match="ไม่เกิน"):
            rs.bulk_close(list(range(1, rs.BULK_CLOSE_MAX + 2)), _closed_status().id, None, two["user"], True)


def test_blk_04_bulk_close_inactive_status_refused(app, two):  # noqa: F811
    with app.app_context():
        st = _closed_status()
        st.is_active = False
        db.session.commit()
        with pytest.raises(ValidationError, match="ผลการปิดงาน"):
            rs.bulk_close(two["jobs"], st.id, None, two["user"], True)


def test_blk_05_all_filtered_ignores_ticked_ids_outside_filter(app, client, two):  # noqa: F811
    """ติ๊ก "ทุกงานตามตัวกรอง" → ใช้ตัวกรองเท่านั้น (repair_ids ที่แนบมาไม่ถูกปิดถ้าไม่ตรงตัวกรอง)"""
    login(client, "root")
    with app.app_context():
        closed = _closed_status().id
    r = post(client, "/repairs/bulk-close?q=Beta", {"all_filtered": "1", "status_id": closed, "closer_id": make_closer(client.application),
                                                     "repair_ids": [str(two["jobs"][0])]}, token_page="/repairs")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Repair, two["jobs"][2]).is_closed
        assert not db.session.get(Repair, two["jobs"][0]).is_closed


# ================================================================ UPD แก้ไขล่าสุด
def test_upd_01_failed_actions_do_not_touch_last_update(app, two):  # noqa: F811
    rid = two["jobs"][0]
    with app.app_context():
        before = db.session.get(Repair, rid).updated_at
        with pytest.raises(ValidationError):
            rs.add_note(rid, "   ", two["user"])
        with pytest.raises(NotFound):
            rs.delete_attachment(rid, 99999999, two["user"])
        with pytest.raises(NotFound):
            rs.add_note(99999999, "ไม่มีงานนี้", two["user"])
        db.session.expire_all()
        assert db.session.get(Repair, rid).updated_at == before


# ================================================================ LOTX ล็อตจากหัวชีต
def _batch(app, customer_id, user, lot_ref, *, created=1, title=None, source="PASTE", source_name=None, rid=None):
    with app.app_context():
        b = ImportBatch(batch_code=f"IMP{abs(hash(lot_ref)) % 10**8:08d}", source=source, source_name=source_name,
                        customer_id=customer_id, created_count=created, created_by_id=user, lot_ref=lot_ref,
                        sheet_title=title)
        db.session.add(b)
        db.session.flush()
        if rid:
            db.session.get(Repair, rid).import_batch_id = b.id
        db.session.commit()
        return b.id


def test_lotx_01_unknown_batch_id_is_ignored(client, two):  # noqa: F811
    login(client, "root")
    for url in ("/repairs?batch_id=99999999", "/repairs/summary?batch_id=99999999&status=all",
                "/repairs/export.csv?batch_id=99999999", "/repairs?batch_id=abc"):
        assert client.get(url).status_code == 200, url


def test_lotx_02_lot_name_and_title_are_escaped(app, client, two):  # noqa: F811
    bad = '<img src=x onerror="alert(1)">'
    bid = _batch(app, two["a"], two["user"], bad, title=f"หัว {bad}", rid=two["jobs"][0])
    login(client, "root")
    for url in (f"/repairs?batch_id={bid}", f"/repairs/{two['jobs'][0]}", "/repairs/intake-history",
                f"/repairs/summary?batch_id={bid}&status=all"):
        page = client.get(url).get_data(as_text=True)
        assert bad not in page, url


def test_lotx_03_lot_choices_by_company_and_only_with_jobs(app, two):  # noqa: F811
    a = _batch(app, two["a"], two["user"], "A-lot", rid=two["jobs"][0])
    b = _batch(app, two["b"], two["user"], "B-lot", rid=two["jobs"][2])
    empty = _batch(app, two["a"], two["user"], "ว่าง", created=0)
    with app.app_context():
        assert [x.id for x in import_lots.choices(customer_id=two["a"])] == [a]
        assert {x.id for x in import_lots.choices()} == {a, b}
        assert empty not in {x.id for x in import_lots.choices(selected=empty)}  # ไม่มีงานเหลือ = ไม่แสดงแม้มากับลิงก์เก่า
        assert b in {x.id for x in import_lots.choices(selected=b, customer_id=two["a"])}  # ที่เลือกอยู่และยังมีงาน = แสดง
        assert import_lots.progress(a) == (1, 0)


def test_lotx_04_summary_uses_lot_company_over_customer_param(app, client, two):  # noqa: F811
    bid = _batch(app, two["b"], two["user"], "B-lot", rid=two["jobs"][2])
    login(client, "root")
    page = client.get(f"/repairs/summary?batch_id={bid}&customer_id={two['a']}&status=all").get_data(as_text=True)
    # ใบสรุปไม่มีคอลัมน์เลขงาน → ดูจาก IMEI (งานของ B = IMEIS[2], งานของ A = IMEIS[0])
    assert "Beta Co" in page and IMEIS[2] in page and IMEIS[0] not in page


def test_lotx_05_previous_matches_same_google_sheet(app, two):  # noqa: F811
    _batch(app, two["a"], two["user"], None, source="GSHEET", source_name="SHEETID123", rid=two["jobs"][0])
    _batch(app, two["a"], two["user"], "x", source="PASTE", source_name="SHEETID123", rid=two["jobs"][1])
    with app.app_context():
        assert len(import_lots.previous("", "SHEETID123")) == 1
        assert import_lots.previous("", None) == []


def test_lotx_06_title_parsing_edge_cases(app):
    sheet = "\n".join(["บริษัท YB,,", "ล็อต 71 ส่ง 01/12/69,,", "ลำดับ,รุ่น,SN", "1,15 Plus,SNX0000001"])
    with app.app_context():
        assert import_lots.sheet_title(sheet) == "บริษัท YB / ล็อต 71 ส่ง 01/12/69"
    today = date(2026, 12, 16)
    assert import_lots.title_date("ส่ง 15/12/2569 และ 01/12/2569", today) == date(2026, 12, 15)
    assert import_lots.title_date("ส่ง 1/2/2026", today) == date(2026, 2, 1)
    assert import_lots.title_date("โทร 081/123/4567", today) is None


def test_lotx_07_blank_lot_name_falls_back_to_batch_code(app, two):  # noqa: F811
    bid = _batch(app, two["a"], two["user"], "tmp", rid=two["jobs"][0])
    with app.app_context():
        code = db.session.get(ImportBatch, bid).batch_code
        import_lots.tag(code, "", "    ")
        b = db.session.get(ImportBatch, bid)
        db.session.refresh(b)
        assert b.lot_ref is None and import_lots.label(b) == code


def test_lotx_08_explicit_date_not_overwritten_by_title(app, client, two):  # noqa: F811
    sheet = "\n".join(["ล็อต 9 26/11/69,,,", "ลำดับ,รุ่น,SN,อาการ", "1,15 Plus,SNLOTX0001,จอเสีย"])
    login(client, "root")
    page = post(client, "/repairs/import", {"customer_id": two["a"], "sheet_text": sheet, "action": "preview",
                                            "default_date": "2026-12-01"}, token_page="/repairs/import")
    html = page.get_data(as_text=True)
    assert 'value="2026-12-01"' in html and "เติมวันที่รับจากหัวชีตให้แล้ว" not in html


# ================================================================ FILE เปิดไฟล์
def test_file_01_excel_datetime_cell_is_a_valid_date(app):
    data = _xlsx([HEADER, [1, "15 Plus", "128GB", "Black", "SNFILE0001", "", "จอเสีย", datetime(2026, 11, 14, 10, 30)]])
    text = import_files.table_text("lot.xlsx", data)
    with app.app_context():
        preview = sheet_import.parse(text, None)
        assert not any(r.errors for r in preview.rows), [r.errors for r in preview.rows]


def test_file_02_first_sheet_empty_reads_next(app):
    data = _xlsx([], [HEADER, [1, "15 Plus", "128GB", "Black", "SNFILE0002", "", "จอเสีย", "14/11/2569"]])
    text = import_files.table_text("lot.xlsx", data)
    assert "SNFILE0002" in text and text.splitlines()[0].startswith("ลำดับ")


def test_file_03_huge_sheet_is_capped_and_flagged(app):
    rows = [HEADER] + [[i, "15 Plus", "128GB", "Black", f"SNBIG{i:05d}", "", "จอ", ""] for i in range(1, 2600)]
    text = import_files.table_text("big.xlsx", _xlsx(rows))
    assert len(text.splitlines()) <= import_files.MAX_ROWS + 1
    with app.app_context():
        preview = sheet_import.parse(text, None)
        assert preview.too_many  # แจ้งผู้ใช้ว่ามีแถวเกิน ไม่ตัดเงียบ ๆ


def test_file_04_wide_and_trailing_blank_cells(app):
    row = ["x"] * 50
    text = import_files.table_text("wide.xlsx", _xlsx([HEADER, row, ["", "", ""]]))
    assert len(text.splitlines()) == 2 and len(text.splitlines()[1].split("\t")) == import_files.MAX_COLS


def test_file_05_upload_route_errors_are_json(app, client, super_admin):
    login(client, "root")
    token = csrf_token(client, "/repairs/import")

    def send(name, data, with_token=True):
        form = {"import_file": (io.BytesIO(data), name)}
        if with_token:
            form["csrf_token"] = token
        return client.post("/repairs/import/file", data=form, content_type="multipart/form-data")

    r = send("form.pdf", b"%PDF-1.4 ...")
    assert r.status_code == 400 and r.get_json()["kind"] == "pdf"
    r = send("renamed.csv", b"%PDF-1.4 ...")  # เนื้อเป็น PDF แม้นามสกุลเป็น csv
    assert r.get_json()["kind"] == "pdf"
    r = send("notes.docx", b"PK\x03\x04xx")
    assert r.status_code == 400 and "รองรับไฟล์" in r.get_json()["error"]
    r = send("broken.xlsx", b"PK\x03\x04not-a-zip")
    assert r.status_code == 400 and "เปิดไฟล์ Excel ไม่ได้" in r.get_json()["error"]
    r = send("big.csv", b"a,b\n" * (import_files.MAX_BYTES // 4 + 10))
    assert r.status_code in (400, 413)
    r = send("ok.csv", "ลำดับ,SN\n1,SN1\n".encode("utf-8"), with_token=False)
    assert r.status_code == 400  # CSRF ถูกตัดที่ระดับแอป (หน้า HTML) → JS แสดง "เปิดไฟล์ไม่ได้"
    r = send("ok.csv", "รุ่น,อาการ,SN\n15 Plus,จอ,SNOK000001\n".encode("utf-8"))
    assert r.status_code == 200 and r.get_json()["text"] == "รุ่น\tอาการ\tSN\n15 Plus\tจอ\tSNOK000001"


def test_file_06_old_pdf_url_opens_combined_import_page(client, super_admin):
    login(client, "root")
    page = client.get("/repairs/import-pdf").get_data(as_text=True)
    assert 'id="sheet-file"' in page and 'id="pdf-open-form"' in page and ".pdf" in page


def test_file_07_new_messages_are_translated(app):
    from app.core.i18n import translate

    for msg in ("รองรับไฟล์ CSV, Excel (.xlsx / .xls) และ PDF เท่านั้น", "ไฟล์ไม่มีข้อมูล", "ไฟล์ตารางใหญ่เกิน 5 MB",
                "เปิดไฟล์ Excel ไม่ได้ (ไฟล์เสียหรือมีรหัสผ่าน) — ลอง Save As เป็น .xlsx หรือ CSV"):
        for lang in ("en", "zh"):
            assert translate(msg, lang) != msg, (msg, lang)


# ================================================================ STAFF ไม่เห็นราคาเลย
def test_vpr_05_staff_sees_no_price_pages(app, client, two):  # noqa: F811
    """STAFF รับงาน + ติ๊กอาการเท่านั้น: หน้าใบราคา / หน้าราคาตามรุ่น / เมนู / แท็บ ไม่มี"""
    from app.core.permissions_catalog import DEFAULT_ROLES, STAFF

    staff_perms = set(DEFAULT_ROLES[STAFF]["permissions"])
    assert not {p for p in staff_perms if p[0] in ("price_list", "quotations")} and ("repairs", "view_price") not in staff_perms
    login(client, "staff1")
    for url in (f"/master-data/price-list?customer_id={two['a']}", f"/master-data/price-list/{two['screen']}",
                f"/master-data/prices?customer_id={two['a']}"):
        assert client.get(url).status_code == 403, url
    page = client.get("/master-data").get_data(as_text=True)
    assert "/master-data/price-list" not in page and "2,600" not in page and "2600" not in page
    home = client.get("/repairs").get_data(as_text=True)
    assert "/master-data/price-list" not in home


def test_vpr_06_staff_new_manual_item_has_no_price(app, client, two):  # noqa: F811
    rid = _repair_with_manual_price(app, two)
    login(client, "staff1")
    with app.app_context():
        version = db.session.get(Repair, rid).version
    r = post(client, f"/repairs/{rid}/items", {"version": version, "item_desc": ["ค่าบริการพิเศษ", "เช็คลำโพง"],
                                               "item_price": ["9", "999"]}, token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, rid)
        assert {i.description: i.price for i in rep.items} == {"ค่าบริการพิเศษ": Decimal("457.00"), "เช็คลำโพง": None}
        assert rep.estimated_price == Decimal("457.00")


def test_vpr_07_admin_keeps_editing_manual_price(app, client, two):  # noqa: F811
    rid = _repair_with_manual_price(app, two)
    login(client, "root")
    with app.app_context():
        version = db.session.get(Repair, rid).version
    post(client, f"/repairs/{rid}/items", {"version": version, "item_desc": ["ค่าบริการพิเศษ"], "item_price": ["500"]},
         token_page=f"/repairs/{rid}")
    with app.app_context():
        assert [i.price for i in db.session.get(Repair, rid).items] == [Decimal("500.00")]
    assert "500" in client.get(f"/repairs/{rid}").get_data(as_text=True)


def test_file_08_upload_error_in_english(app, client, super_admin):
    from app.core.i18n import COOKIE

    login(client, "root")
    token = csrf_token(client, "/repairs/import")
    client.set_cookie(COOKIE, "en")
    r = client.post("/repairs/import/file", data={"csrf_token": token, "import_file": (io.BytesIO(b"x"), "x.docx")},
                    content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json()["error"].startswith("Only")  # รองรับไฟล์ … → อังกฤษ


def test_file_09_pasted_datetime_text_is_read(app):
    assert sheet_import.parse_date("14/11/2026 10:30") == date(2026, 11, 14)
    assert sheet_import.parse_date("2026-11-14 08:05:09") == date(2026, 11, 14)
    with pytest.raises(ValueError):
        sheet_import.parse_date("14/11/2026 xx")
