"""รอบคอมมิต 3c9c4e1 + 22c64c7: รับเครื่องด้วย PDF (แบบฟอร์มส่งมอบ) และล็อตรับเข้า / ส่งคืน

เสริมจาก tests/test_pdf_import.py และ tests/test_lots.py — เน้นกรณีขอบ ข้อผิดพลาด สิทธิ์ และการทำงานต่อกันทั้งระบบ
ไฟล์ PDF ทดสอบสร้างเองด้วย fpdf2 (ข้อมูลสมมติ)
"""
import io
import re
from datetime import date, timedelta

import pytest
from fpdf import FPDF
from PIL import Image
from sqlalchemy import select, update

from app.core.db import transaction
from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.master_data.models import Brand, RepairStatus
from app.modules.rbac.models import Permission, Role, RolePermission
from app.modules.repairs import handover_pdf, lots, pdf_import, stock
from app.modules.repairs.export import FONT_DIR
from app.modules.repairs.models import Lot, LotItem, Repair, RepairAttachment
from app.services.storage import get_storage
from tests.conftest import login, make_closer
from tests.test_pdf_import import LINES, _csrf, _jpeg, _read, handover_bytes, world  # noqa: F401

DAY1, DAY2 = date(2026, 12, 15), date(2026, 12, 16)


def lines_with(**changes) -> list[str]:
    """แก้บรรทัดของแบบฟอร์มตัวอย่าง: หัวข้อ (ข้อความต้นบรรทัด) → บรรทัดใหม่ / None = ลบบรรทัด"""
    out = []
    for line in LINES:
        for head, new in changes.items():
            if line.startswith(head.replace("_", " ")):
                line = new
                break
        if line is not None:
            out.append(line)
    return out


def pdf_with_images(images: list[bytes]) -> bytes:
    pdf = FPDF()
    pdf.add_font("Sarabun", "", str(FONT_DIR / "Sarabun-Regular.ttf"))
    pdf.set_font("Sarabun", size=11)
    pdf.add_page()
    for line in LINES:
        pdf.cell(0, 7, line, new_x="LMARGIN", new_y="NEXT")
    for i, data in enumerate(images):
        pdf.image(io.BytesIO(data), x=10 + (i % 6) * 32, y=200 + (i // 6) * 32, w=30)
    return bytes(pdf.output())


def _token(page: str) -> str:
    return re.search(r'name="doc_token" value="([^"]+)"', page).group(1)


def _save(client, page: str, world, **extra):  # noqa: F811
    form = {"csrf_token": _csrf(page), "doc_token": _token(page), "customer_id": world["incover"],
            "model_id": world["m15"], "serial_number": "FPQQ796T1G", "imei1": "352748300326061",
            "problem_description": "จอแตก", "then": "view"} | extra
    return client.post("/repairs/import-pdf", data=form, content_type="multipart/form-data")


def _company(page: str) -> str | None:
    """บริษัทที่ถูกเลือกในช่อง "บริษัทที่ส่งซ่อม" ของฟอร์ม"""
    box = re.search(r'<select[^>]*name="customer_id"[\s\S]*?</select>', page).group(0)
    m = re.search(r'<option value="(\d+)" selected', box)
    return m.group(1) if m else None


def _viewer_role(app) -> None:
    """บทบาทที่ดูงานได้อย่างเดียว (ไม่มีสิทธิ์รับเครื่อง)"""
    with app.app_context():
        perm = db.session.execute(select(Permission).where(Permission.module == "repairs",
                                                           Permission.action == "view")).scalar_one()
        role = Role(code="VIEWER", name="ดูอย่างเดียว", description="ทดสอบ", is_system=False, is_active=True)
        role.role_permissions = [RolePermission(permission_id=perm.id)]
        db.session.add(role)
        db.session.commit()
        db.session.remove()


# ═════════════════════════════════════════════ PDF — อ่านเอกสาร
def test_pdf_01_handover_date_buddhist_year_and_bad_dates():
    assert handover_pdf.parse_day("12/12/2569") == date(2026, 12, 12)  # พ.ศ. → ค.ศ.
    assert handover_pdf.parse_day("1/2/2026") == date(2026, 2, 1)
    assert handover_pdf.parse_day("31/02/2026") is None  # วันที่ไม่มีจริง
    assert handover_pdf.parse_day("2026-12-12") is None and handover_pdf.parse_day("") is None


def test_pdf_02_broken_big_and_locked_files_refused(monkeypatch):
    with pytest.raises(Exception, match="อ่านไฟล์ PDF ไม่ได้"):
        handover_pdf.read(b"%PDF-1.4\nnot really a pdf")
    with pytest.raises(Exception, match="ไม่ใช่ PDF"):
        handover_pdf.read(b"")
    monkeypatch.setattr(handover_pdf, "MAX_BYTES", 1000)
    with pytest.raises(Exception, match="ใหญ่เกิน"):
        handover_pdf.read(b"%PDF" + b"0" * 2000)
    monkeypatch.undo()

    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(handover_bytes(photos=0))).pages:
        writer.add_page(page)
    writer.encrypt(user_password="secret", owner_password="owner")
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(Exception, match="รหัสผ่าน"):
        handover_pdf.read(buf.getvalue())


def test_pdf_03_photos_only_real_jpegs_no_duplicates_max_12():
    big = _jpeg()
    png = io.BytesIO()
    Image.effect_noise((120, 160), 80).convert("RGB").save(png, "PNG")  # โลโก้หัวกระดาษเป็น PNG → ไม่เอา
    tiny = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(tiny, "JPEG")  # รูปเล็กเกิน (< 2 KB) → ไม่เอา
    doc = handover_pdf.read(pdf_with_images([big, big, png.getvalue(), tiny.getvalue()]))
    assert len(doc.photos) == 1 and doc.photos[0][0] == "handover-1.jpg"

    doc = handover_pdf.read(pdf_with_images([_jpeg() for _ in range(14)]))
    assert len(doc.photos) == handover_pdf.MAX_PHOTOS == 12


def test_pdf_04_two_imeis_and_values_with_spaces():
    f = handover_pdf.parse_text("\n".join(lines_with(
        IMEI="IMEI / IMEI 2 352748300326061 / 352748300326079",
        Serial="Serial Number fpqq 796t1g")))
    doc = handover_pdf.Handover(f)
    assert doc.imeis == ["352748300326061", "352748300326079"]
    assert f["serial"] == "FPQQ796T1G"  # ตัดช่องว่าง + ตัวใหญ่


# ═════════════════════════════════════════════ PDF — หน้าเว็บ
def test_pdf_10_upload_errors_shown_on_page(client, world):  # noqa: F811
    login(client, "root")
    token = _csrf(client.get("/repairs/import-pdf").get_data(as_text=True))
    r = client.post("/repairs/import-pdf", data={"csrf_token": token, "action": "read"},
                    content_type="multipart/form-data")
    assert r.status_code == 400 and "กรุณาเลือกไฟล์ PDF" in r.get_data(as_text=True)
    r = _read(client, b"GIF89a fake", name="photo.pdf")
    assert r.status_code == 400 and "ไม่ใช่ PDF" in r.get_data(as_text=True)
    r = _read(client, handover_bytes(["สวัสดี"], photos=0))
    assert r.status_code == 400 and "ไม่พบข้อมูลเครื่อง" in r.get_data(as_text=True)
    r = client.post("/repairs/import-pdf", data={"action": "read", "pdf": (io.BytesIO(handover_bytes()), "a.pdf")},
                    content_type="multipart/form-data")  # ไม่มี CSRF
    assert r.status_code == 400
    with client.application.app_context():
        assert db.session.execute(select(Repair)).first() is None


def test_pdf_11_needs_create_permission(app, client, world, make_user):  # noqa: F811
    _viewer_role(app)
    make_user("viewer", "VIEWER")
    login(client, "root")
    token = _token(_read(client, handover_bytes()).get_data(as_text=True))
    viewer = app.test_client()
    login(viewer, "viewer")
    assert viewer.get("/repairs/import-pdf").status_code == 403
    assert viewer.get(f"/repairs/import-pdf/file?t={token}").status_code == 403
    assert viewer.get(f"/repairs/import-pdf/photo/0?t={token}").status_code == 403
    anon = app.test_client()
    assert anon.get("/repairs/import-pdf").status_code in (302, 401)  # ยังไม่ login
    assert anon.get(f"/repairs/import-pdf/file?t={token}").status_code in (302, 401)


def test_pdf_12_company_picked_from_partner_or_chosen_by_user(app, client, world, super_admin):  # noqa: F811
    with app.app_context():
        phone_now = cs.create_customer(CustomerData(full_name="Phone Now", customer_type="CORPORATE",
                                                    phone="023333333"), super_admin).id
    login(client, "root")
    # ผู้ส่งมอบไม่รู้จัก → ใช้บริษัท Partner (ไม่สนช่องว่าง / ตัวพิมพ์)
    page = _read(client, handover_bytes(lines_with(ผู้ส่งมอบ="ผู้ส่งมอบ (Delivered By)  Somebody"))).get_data(as_text=True)
    assert _company(page) == str(phone_now)
    # ผู้ใช้เลือกบริษัทไว้ก่อนอัปโหลด → ใช้ตามที่เลือก
    token = _csrf(client.get(f"/repairs/import-pdf?customer_id={phone_now}").get_data(as_text=True))
    page = client.post("/repairs/import-pdf", data={"csrf_token": token, "action": "read", "customer_id": phone_now,
                                                    "pdf": (io.BytesIO(handover_bytes()), "h.pdf")},
                       content_type="multipart/form-data").get_data(as_text=True)
    assert _company(page) == str(phone_now)


def test_pdf_13_unknown_model_kept_as_text(app, client, world):  # noqa: F811
    with app.app_context():
        db.session.add(Brand(name="Samsung", sort_order=9))
        db.session.commit()
        brand = db.session.execute(select(Brand).where(Brand.name == "Samsung")).scalar_one().id
    login(client, "root")
    raw = handover_bytes(lines_with(รุ่น="รุ่น (Model) Galaxy Z Fold 9", ยี่ห้อ="ยี่ห้อ (Brand) Samsung"))
    page = _read(client, raw).get_data(as_text=True)
    assert 'value="Galaxy Z Fold 9"' in page  # ไม่มีในข้อมูลหลัก → กรอกเป็นข้อความให้
    r = _save(client, page, world, model_id="", model_text="Galaxy Z Fold 9", brand_id=brand)
    assert r.status_code == 302, re.findall(r"alert-danger[\s\S]{0,300}", r.get_data(as_text=True))
    with app.app_context():
        rep = db.session.execute(select(Repair)).unique().scalar_one()
        assert rep.device.model_name == "Galaxy Z Fold 9" and rep.external_ref == "SR-TEST-000001"


def test_pdf_14_handover_today_keeps_now_as_received_time(client, world, monkeypatch):  # noqa: F811
    today = pdf_import.local_today()
    login(client, "root")
    page = _read(client, handover_bytes(lines_with(
        วันที่ส่งมอบ=f"วันที่ส่งมอบ (Handover Date)  {today:%d/%m/%Y}"))).get_data(as_text=True)
    assert "วันที่รับ = วันที่ส่งมอบในเอกสาร" not in page
    future = today + timedelta(days=3)
    page = _read(client, handover_bytes(lines_with(
        วันที่ส่งมอบ=f"วันที่ส่งมอบ (Handover Date)  {future:%d/%m/%Y}"))).get_data(as_text=True)
    assert "วันที่รับ = วันที่ส่งมอบในเอกสาร" not in page  # วันในอนาคต → ไม่ใช้


def test_pdf_15_form_error_keeps_document_and_photos(app, client, world):  # noqa: F811
    login(client, "root")
    page = _read(client, handover_bytes()).get_data(as_text=True)
    r = _save(client, page, world, customer_id="")
    html = r.get_data(as_text=True)
    assert r.status_code == 400 and "กรุณาเลือกบริษัท" in html
    assert _token(html) == _token(page) and "pdf-frame" in html and 'name="doc_photos"' in html
    r = _save(client, html, world, doc_photos="1")
    assert r.status_code == 302
    with app.app_context():
        kinds = sorted(a.kind for a in db.session.execute(select(RepairAttachment)).scalars())
        assert kinds == ["DOC", "PHOTO", "PHOTO"]


def test_pdf_16_same_document_open_in_two_tabs_saved_once(app, client, world):  # noqa: F811
    login(client, "root")
    tab1 = _read(client, handover_bytes()).get_data(as_text=True)
    tab2 = _read(client, handover_bytes()).get_data(as_text=True)  # ยังไม่บันทึก → อ่านได้ทั้งสองแท็บ
    assert _save(client, tab1, world).status_code == 302
    r = _save(client, tab2, world, serial_number="OTHERSN0001", imei1="")
    assert r.status_code == 400 and "รับเข้าระบบแล้ว" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(Repair)).unique().scalars().all().__len__() == 1
        assert [a.kind for a in db.session.execute(select(RepairAttachment)).scalars()] == ["DOC"]


def test_pdf_17_tokens_wrong_key_missing_file_expired(app, client, world, monkeypatch):  # noqa: F811
    login(client, "root")
    page = _read(client, handover_bytes()).get_data(as_text=True)
    with app.test_request_context():
        evil = pdf_import._signer().dumps({"k": "logos/secret.png", "n": "x.pdf"})  # ลงลายเซ็นถูกแต่ไม่ใช่ไฟล์เอกสาร
        gone = pdf_import._signer().dumps({"k": "repair-docs/2026/12/none.pdf", "n": "x.pdf"})
    for bad in (evil, gone):
        assert client.get(f"/repairs/import-pdf/file?t={bad}").status_code == 404
        r = _save(client, page, world, doc_token=bad)
        assert r.status_code == 302 and r.headers["Location"].endswith("/repairs/import-pdf")
    assert client.get(f"/repairs/import-pdf/photo/9?t={_token(page)}").status_code == 404
    monkeypatch.setattr(pdf_import, "TOKEN_MAX_AGE", -1)  # เกิน 24 ชม.
    r = _save(client, page, world)
    assert r.status_code == 302 and r.headers["Location"].endswith("/repairs/import-pdf")
    with app.app_context():
        assert db.session.execute(select(Repair)).first() is None


def test_pdf_18_open_job_warning_then_confirm(app, client, world):  # noqa: F811
    login(client, "root")
    assert _save(client, _read(client, handover_bytes()).get_data(as_text=True), world).status_code == 302
    other = handover_bytes(lines_with(เลขที่สัญญาบริการ="เลขที่สัญญาบริการ (Service Number) SR-TEST-000002"))
    page = _read(client, other).get_data(as_text=True)
    r = _save(client, page, world)  # เครื่องเดิมยังมีงานค้าง → ต้องยืนยัน
    html = r.get_data(as_text=True)
    assert r.status_code == 409 and "ยังไม่ปิด" in html and _token(html) == _token(page)
    ack = re.findall(r'name="ack"[^>]*value="([^"]+)"', html)
    r = _save(client, html, world, ack=ack)
    assert r.status_code == 302
    with app.app_context():
        refs = sorted(x.external_ref for x in db.session.execute(select(Repair)).unique().scalars())
        assert refs == ["SR-TEST-000001", "SR-TEST-000002"]


def test_pdf_19_saved_document_opens_and_does_not_count_for_closing(app, client, world):  # noqa: F811
    login(client, "root")
    r = _save(client, _read(client, handover_bytes()).get_data(as_text=True), world, then="next")
    assert r.status_code == 302 and "/repairs/import-pdf?customer_id=" in r.headers["Location"]  # รับเครื่องถัดไป
    with app.app_context():
        rep = db.session.execute(select(Repair)).unique().scalar_one()
        att = db.session.execute(select(RepairAttachment)).scalar_one()
        rid, aid, version = rep.id, att.id, rep.version
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))).scalars().first().id
        assert att.storage_key.startswith("repair-docs/") and "SR-TEST" not in att.storage_key  # key ไม่มีข้อมูลลูกค้า
    r = client.get(f"/repairs/{rid}/attachments/{aid}")
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert f"/attachments/{aid}\"" in detail and "src-file" in detail and f"/attachments/{aid}?thumb=1" not in detail  # ลิงก์เปิด PDF ในกรอบต้นฉบับ ไม่แสดงเป็นรูป
    # ปิดงานโดยไม่แนบรูป/วิดีโอ → ปิดได้ (ไม่บังคับ) และ PDF ไม่ถูกนับเป็นไฟล์ปิดงาน
    from app.modules.repairs import services as rs
    client.post(f"/repairs/{rid}/status", data={"csrf_token": _csrf(detail), "status_id": closed, "closer_id": make_closer(client.application),
                                                 "version": version}, content_type="multipart/form-data")
    with app.app_context():
        assert db.session.get(Repair, rid).closed_at is not None
        assert rs.media_count(rid, "CLOSE") == 0


def test_pdf_20_compare_capacity_colour_imei(app, client, world):  # noqa: F811
    login(client, "root")
    page = _read(client, handover_bytes()).get_data(as_text=True)
    r = _save(client, page, world, capacity="128GB", color="pink", imei1="350000000000014")
    assert r.status_code == 302
    detail = client.get(r.headers["Location"]).get_data(as_text=True)
    rows = re.findall(r"<tr><th scope=\"row\">([^<]+)</th><td>[^<]*</td><td>[^<]*</td>\s*<td>(.*?)</td></tr>",
                      detail, re.S)
    status = {label: ("ไม่ตรง" in cell) for label, cell in rows}
    assert status == {"รุ่น": False, "ความจุ": False, "สี": False, "Serial Number": False, "IMEI": True}


def test_pdf_21_document_text_is_escaped(app, client, world):  # noqa: F811
    login(client, "root")
    raw = handover_bytes(lines_with(ชื่อลูกค้า="ชื่อลูกค้า (Customer Name) <img src=x onerror=alert(1)>"))
    page = _read(client, raw).get_data(as_text=True)
    assert "<img src=x" not in page and "&lt;img src=x" in page
    r = _save(client, page, world)
    detail = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "<img src=x" not in detail and "&lt;img src=x" in detail


def test_pdf_22_preview_file_headers(client, world):  # noqa: F811
    login(client, "root")
    token = _token(_read(client, handover_bytes()).get_data(as_text=True))
    r = client.get(f"/repairs/import-pdf/file?t={token}")
    assert "no-store" in r.headers["Cache-Control"] and r.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"]


# ═════════════════════════════════════════════ LOT — ล็อตรับเข้า / ส่งคืน
@pytest.fixture
def day(monkeypatch):
    state = {"today": DAY1}
    monkeypatch.setattr(lots, "local_today", lambda: state["today"])
    return state


def _lot_items(repair_id: int) -> list[tuple[str, str | None]]:
    db.session.expire_all()
    rows = db.session.execute(select(LotItem, Lot).join(Lot, Lot.id == LotItem.lot_id)
                              .where(LotItem.repair_id == repair_id).order_by(LotItem.id)).all()
    return [(lot.direction, item.case_code) for item, lot in rows]


def test_lot_01_pdf_intake_joins_in_lot_with_service_number(app, client, world, day):  # noqa: F811
    login(client, "root")
    r = _save(client, _read(client, handover_bytes()).get_data(as_text=True), world)
    assert r.status_code == 302
    with app.app_context():
        rid = db.session.execute(select(Repair.id)).scalar_one()
        assert _lot_items(rid) == [("IN", None)]
        day["today"] = DAY2
        with transaction():
            lots.close_due()
        item = db.session.execute(select(LotItem)).scalar_one()
        assert item.case_code == "20261215-1-001-01" and item.external_key == "SR-TEST-000001-20261215"


def test_lot_02_sheet_import_rows_join_one_lot(app, client, world, day):  # noqa: F811
    from app.modules.repairs import sheet_import

    with app.app_context():
        text = "\n".join(["รุ่น\tSN\tอาการ", "iPhone 15 Plus\tSNSHEET0001\tจอแตก",
                          "iPhone 15 Plus\tSNSHEET0002\tแบตเสื่อม"])
        out = sheet_import.run(text, world["incover"], None, DAY1, 1)
        assert len(out.created) == 2, (out.created, out.failed)
        assert db.session.execute(select(Lot)).scalars().all().__len__() == 1
        assert db.session.execute(select(LotItem)).scalars().all().__len__() == 2


def test_lot_03_seq_shared_by_companies_and_directions(app, world, day, super_admin):  # noqa: F811
    from tests.test_lots import _receive

    with app.app_context():
        w = {"a": world["incover"], "b": cs.create_customer(CustomerData(full_name="LOUIN", customer_type="CORPORATE",
                                                                         phone="024444444"), super_admin).id,
             "brand": db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one().id,
             "model": world["m15"], "user": super_admin}
        a1, b1 = _receive(w, "a", 1), _receive(w, "b", 1)
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))).scalars().first()
        from app.modules.repairs import services as rs
        rs.change_status(a1.id, closed.id, None, a1.version, super_admin, True)
        stock.return_to_company([a1.id], None, super_admin)
        day["today"] = DAY2
        with transaction():
            assert lots.close_due() == 3
        codes = sorted(x.lot_code for x in db.session.execute(select(Lot)).scalars())
        assert codes == ["20261215-1-001", "20261215-1-002", "20261215-1-003"]  # IN a, IN b, OUT a
        assert _lot_items(a1.id) == [("IN", "20261215-1-001-01"), ("OUT", "20261215-1-003-01")]
        assert _lot_items(b1.id) == [("IN", "20261215-1-002-01")]


def test_lot_04_undo_return_after_cut_off_keeps_history(app, world, day, super_admin):  # noqa: F811
    from app.modules.repairs import services as rs
    from tests.test_lots import _receive

    with app.app_context():
        w = {"a": world["incover"], "brand": db.session.execute(select(Brand).where(Brand.name == "Apple"))
             .scalar_one().id, "model": world["m15"], "user": super_admin}
        r = _receive(w, "a", 1)
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))).scalars().first()
        initial = db.session.execute(select(RepairStatus).where(RepairStatus.is_initial.is_(True))).scalar_one()
        r = rs.change_status(r.id, closed.id, None, r.version, super_admin, True)
        stock.return_to_company([r.id], None, super_admin)
        day["today"] = DAY2
        r = stock.undo_return(r.id, super_admin, True)  # ตัดล็อตแล้ว → ไม่ถอน
        assert _lot_items(r.id) == [("IN", "20261215-1-001-01"), ("OUT", "20261215-1-002-01")]
        r = rs.change_status(r.id, initial.id, "ลูกค้าส่งกลับมา", r.version, super_admin, True)
        rs.change_status(r.id, closed.id, None, r.version, super_admin, True)
        stock.return_to_company([r.id], None, super_admin)
        assert _lot_items(r.id)[-1] == ("OUT", None)  # ส่งคืนอีกรอบ → ล็อต OUT วันใหม่


def test_lot_05_all_withdrawn_lot_gets_no_code(app, world, day, super_admin):  # noqa: F811
    from app.modules.repairs import services as rs
    from tests.test_lots import _receive

    with app.app_context():
        w = {"a": world["incover"], "brand": db.session.execute(select(Brand).where(Brand.name == "Apple"))
             .scalar_one().id, "model": world["m15"], "user": super_admin}
        r = _receive(w, "a", 1)
        closed = db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))).scalars().first()
        initial = db.session.execute(select(RepairStatus).where(RepairStatus.is_initial.is_(True))).scalar_one()
        r = rs.change_status(r.id, closed.id, None, r.version, super_admin, True)
        stock.return_to_company([r.id], None, super_admin)
        r = stock.undo_return(r.id, super_admin, True)
        rs.change_status(r.id, initial.id, "เปิดใหม่", r.version, super_admin, True)
        day["today"] = DAY2
        with transaction():
            assert lots.close_due() == 2
        out = db.session.execute(select(Lot).where(Lot.direction == "OUT")).scalar_one()
        assert (out.status, out.qty, out.lot_code) == ("CLOSED", 0, None)


def test_lot_06_record_date_not_received_date(app, client, world, day):  # noqa: F811
    """เอกสารส่งมอบเมื่อวาน (วันที่รับย้อนหลัง) แต่บันทึกวันนี้ → อยู่ล็อตของวันที่บันทึก"""
    login(client, "root")
    r = _save(client, _read(client, handover_bytes()).get_data(as_text=True), world,
              received_at="2026-12-10T09:00")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.execute(select(Lot)).scalar_one().lot_date == DAY1


def test_lot_07_search_cuts_off_and_ignores_other_dashes(app, client, world, day):  # noqa: F811
    login(client, "root")
    r = _save(client, _read(client, handover_bytes()).get_data(as_text=True), world)
    with app.app_context():
        code = db.session.execute(select(Repair.repair_code)).scalar_one()
    day["today"] = DAY2  # ไม่มีงานเข้าใหม่ → ล็อตเมื่อวานยังไม่ถูกตัด จนกว่าจะค้นด้วยรหัสล็อต
    assert code in client.get("/repairs?state=all&q=20261215-1-001-01").get_data(as_text=True)
    assert code in client.get("/repairs?state=all&q=SR-TEST-000001").get_data(as_text=True)
    for q in ("abc-def", "R6912-", "--", "20261215-1-001-01' OR '1'='1"):
        assert client.get(f"/repairs?state=all&q={q}").status_code == 200, q
    assert code not in client.get("/repairs?state=all&q=20261215-1-001-01' OR '1'='1").get_data(as_text=True)


def test_lot_08_cli_trace_by_job_or_ref_and_close_only_past(app, client, world, day):  # noqa: F811
    login(client, "root")
    _save(client, _read(client, handover_bytes()).get_data(as_text=True), world)
    with app.app_context():
        code = db.session.execute(select(Repair.repair_code)).scalar_one()
    runner = app.test_cli_runner()
    assert "ตัดล็อต 0 ล็อต" in runner.invoke(args=["lots", "close"]).output  # วันนี้ยังไม่ตัด
    out = runner.invoke(args=["lots", "trace", code.lower()]).output
    assert code in out and "OPEN" in out and "lot=-" in out
    assert code in runner.invoke(args=["lots", "trace", "SR-TEST-000001"]).output
    assert "ไม่พบ" in runner.invoke(args=["lots", "trace", "NOPE-1"]).output


def test_lot_09_codes_never_shown_on_pages(app, client, world, day):  # noqa: F811
    login(client, "root")
    r = _save(client, _read(client, handover_bytes()).get_data(as_text=True), world)
    rid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[-1])
    day["today"] = DAY2
    with app.app_context(), transaction():
        lots.close_due()
    pages = [f"/repairs/{rid}", "/repairs?state=all", f"/repairs/{rid}/export.pdf", "/repairs/export.csv?state=all"]
    for url in pages:
        body = client.get(url).get_data()
        assert b"20261215-1-001" not in body, url


def test_lot_10_data_restore_still_refuses_machine_with_jobs(app, client, world, tmp_path):  # noqa: F811
    """ตารางล็อตไม่อยู่ในไฟล์ย้ายข้อมูลตั้งต้น — ไฟล์ export ใช้ restore ได้ และไม่พกล็อตไปด้วย"""
    login(client, "root")
    _save(client, _read(client, handover_bytes()).get_data(as_text=True), world)
    path = tmp_path / "seed.json.gz"
    out = app.test_cli_runner().invoke(args=["data", "export", str(path)])
    assert out.exit_code == 0, out.output
    import gzip
    import json
    data = json.loads(gzip.open(path, "rt", encoding="utf-8").read())
    assert "lots" not in data["tables"] and "lot_items" not in data["tables"]
    out = app.test_cli_runner().invoke(args=["data", "restore", str(path), "--yes"])
    assert out.exit_code != 0 and "มีข้อมูลแล้ว" in out.output


def test_pdf_23_same_document_saved_at_the_same_moment(app, client, world, monkeypatch):  # noqa: F811
    """จำลองสองคนกดบันทึกเอกสารเดียวกันพร้อมกัน (ทั้งคู่ผ่านการตรวจเลขซ้ำก่อนอีกฝั่งบันทึก)"""
    login(client, "root")
    tab1 = _read(client, handover_bytes()).get_data(as_text=True)
    tab2 = _read(client, handover_bytes()).get_data(as_text=True)
    assert _save(client, tab1, world).status_code == 302
    monkeypatch.setattr(pdf_import, "ensure_new", lambda ref: None)
    r = _save(client, tab2, world, serial_number="OTHERSN0001", imei1="")
    with app.app_context():
        n = len(db.session.execute(select(Repair)).unique().scalars().all())
    assert r.status_code != 500 and n == 1
