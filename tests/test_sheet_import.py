"""เพิ่มหลายเครื่อง: วางข้อมูลจาก Google Sheet → ตัวอย่าง → นำเข้า"""
import re
from datetime import date

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices.models import Device
from app.modules.repairs import sheet_import as si
from app.modules.repairs.models import Repair
from tests.conftest import login

HEADER = "ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\tORI/NON\tร้านซ่อม\tวันที่"
SHEET = "\n".join([
    HEADER,
    "1\t16 Pro Max\t256GB\tBlack Titanium\tSNIMPORT01\t356789012345672\tจอชุดตรงสว่างหน้า\tNON\tส่งไป YB\t14/11/69",
    "2\t15Pro Max\t128 GB\tBlueTitanium\t\t\tเปิดไม่ติด\tORI\tส่งไป YB\t14/11/69",
    "3\tiPhone 16 PLUS\t128GB\tspace black\tSNIMPORT03\t355241305862136\tค้างโลโก้\tNON\t\t",
    "4\tGalaxy S99\t128GB\tBlack\tSNIMPORT04\t\tจอแตก\tNON\tส่งไป YB\t14/11/69",
    "5\t16 Pro Max\t256GB\tBlack\tSNIMPORT01\t\tซ้ำ\tNON\tส่งไป YB\t14/11/69",
    "6\t15\t128GB\tBlack\tSNIMPORT06\t\t\tNON\tร้านอื่น\t31/02/69",
])


@pytest.fixture
def company(app, super_admin):
    with app.app_context():
        return cs.create_customer(CustomerData(full_name="LOUIN", customer_type="CORPORATE", phone="021111111"),
                                  super_admin).id


def _post(client, data):
    page = client.get("/repairs/import").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    return client.post("/repairs/import", data={"csrf_token": token, **data})


def test_parse_matches_models_shops_dates(ctx):
    p = si.parse(SHEET)
    assert p.header and [r.line for r in p.rows] == [1, 2, 3, 4, 5, 6]
    r1, r2, r3, r4, r5, r6 = p.rows
    assert (r1.model_name, r1.capacity, r1.color, r1.shop_name, r1.received) == \
        ("iPhone 16 Pro Max", "256GB", "Black Titanium", "YB", date(2026, 11, 14))
    assert r1.ok and not r1.warnings
    assert (r2.model_name, r2.capacity, r2.color, r2.grade) == ("iPhone 15 Pro Max", "128GB", "Blue Titanium", "ORI")
    assert r2.ok and "ไม่มี SN" in r2.warnings[0]
    assert r3.model_name == "iPhone 16 Plus" and r3.color == "Space Black" and r3.shop_name == "YB"  # ร้านเดียว
    assert r3.received is None and "checksum" in r3.warnings[0]
    assert "ไม่พบรุ่น" in r4.errors[0]
    assert "ซ้ำกับแถว 1" in r5.errors[0]
    assert {"ไม่ได้ระบุอาการ", 'ไม่พบร้านซ่อม "ร้านอื่น"'} <= set(r6.errors) and "อ่านวันที่" in r6.errors[-1]
    assert len(p.ready) == 3 and p.failed == 3
    # ไม่มีหัวตาราง → ใช้ลำดับคอลัมน์ของเทมเพลต; ว่าง → ไม่มีแถว
    assert si.parse(SHEET.split("\n", 1)[1]).header is False
    assert si.parse("  \n").rows == []
    assert si.parse_date("14/11/2569") == si.parse_date("2026-11-14") == date(2026, 11, 14)


def test_preview_then_import(app, client, company, staff):
    login(client, "staff1")
    page = client.get("/repairs/import").get_data(as_text=True)
    assert "ดาวน์โหลดเทมเพลต" in page and 'style="' not in page and "<script>" not in page
    tpl = client.get("/repairs/import/template.csv")
    assert tpl.status_code == 200 and "รุ่น" in tpl.data.decode("utf-8-sig").splitlines()[1]

    r = _post(client, {"sheet_text": SHEET, "customer_id": company, "action": "preview"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "ตัวอย่างก่อนนำเข้า" in html and "นำเข้า 3 เครื่อง" in html
    with app.app_context():
        assert db.session.execute(select(func.count(Repair.id))).scalar_one() == 0  # ดูตัวอย่างยังไม่บันทึก

    r = _post(client, {"sheet_text": SHEET, "action": "import"})  # ไม่เลือกบริษัท
    assert r.status_code == 400 and "กรุณาเลือกบริษัท" in r.get_data(as_text=True)

    r = _post(client, {"sheet_text": SHEET, "customer_id": company, "action": "import", "source_file": "yb-ชุด1.csv"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/repairs/import?done=1")
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "นำเข้าแล้ว 3 เครื่อง" in html
    assert html.count("#symptoms") == 3 and html.count("ยังไม่แนบ") == 3  # ติ๊กอาการ / แนบรูปต่อได้ทันที
    assert "นำเข้าแล้ว 3 เครื่อง" in client.get(r.headers["Location"]).get_data(as_text=True)  # กลับมาดูซ้ำได้
    with app.app_context():
        reps = list(db.session.execute(select(Repair).order_by(Repair.id)).unique().scalars())
        assert len(reps) == 3 and all(x.customer_id == company for x in reps)
        assert reps[0].problem_description == "จอชุดตรงสว่างหน้า" and reps[0].repair_shop.name == "YB"
        assert reps[0].parts_origin == "NON" and reps[0].condition_note is None  # ORI/NON มีช่องของตัวเอง
        assert reps[1].parts_origin == "ORI"
        assert reps[0].received_at.date() == date(2026, 11, 14)
        assert reps[1].device.serial_number is None and reps[1].device.capacity == "128GB"
        assert db.session.execute(select(func.count(Device.id))).scalar_one() == 3
        # บันทึกว่าเข้ามาชุดไหน (เก็บ log ไว้ ยังไม่มีหน้าแสดง)
        from app.modules.repairs.models import ImportBatch
        batch = db.session.execute(select(ImportBatch)).scalar_one()
        assert batch.batch_code.startswith("IMP") and batch.source == "CSV" and batch.source_name == "yb-ชุด1.csv"
        assert batch.customer_id == company and batch.total_rows == 6 and batch.created_count == 3
        assert batch.failed_count == 3 and [x[0] for x in batch.failed_rows] == [4, 5, 6]  # แถวที่ข้าม + เหตุผล
        assert batch.finished_at is not None
        assert {x.import_batch_id for x in reps} == {batch.id}

    # วางชุดเดิมซ้ำ → เครื่องที่มีงานค้างถูกข้าม (กันนำเข้าซ้ำ)
    html = _post(client, {"sheet_text": SHEET, "customer_id": company, "action": "preview"}).get_data(as_text=True)
    assert "มีงานค้างอยู่แล้ว" in html and "นำเข้า 1 เครื่อง" in html  # เหลือแถว 2 (ไม่มี SN/IMEI)


def test_import_needs_login(client):
    assert client.get("/repairs/import").status_code == 302
    assert client.get("/repairs/import/template.csv").status_code == 302


def test_google_sheet_link(app, client, company, staff, monkeypatch):
    from app.core.exceptions import ServiceError
    from app.modules.repairs import gsheet

    sid = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    assert gsheet.export_url(f"https://docs.google.com/spreadsheets/d/{sid}/edit?gid=42#gid=42") == \
        f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv&gid=42"
    assert gsheet.export_url(f"https://docs.google.com/spreadsheets/d/{sid}/edit?usp=sharing") == \
        f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv"
    assert gsheet.export_url(f"https://docs.google.com/spreadsheets/d/e/2PACX-{sid}/pubhtml") == \
        f"https://docs.google.com/spreadsheets/d/e/2PACX-{sid}/pub?output=csv"
    for bad in ("http://docs.google.com/spreadsheets/d/x", "https://evil.example/spreadsheets/d/" + sid,
                "https://docs.google.com.evil.example/spreadsheets/d/" + sid, "file:///etc/passwd", ""):
        with pytest.raises(ServiceError):
            gsheet.export_url(bad)

    csv_text = SHEET.replace("\t", ",")
    calls = []

    def fake_download(url):
        calls.append(url)
        return "text/csv; charset=utf-8", ("\ufeff" + csv_text).encode("utf-8")

    monkeypatch.setattr(gsheet, "_download", fake_download)
    login(client, "staff1")
    link = f"https://docs.google.com/spreadsheets/d/{sid}/edit#gid=7"
    html = _post(client, {"sheet_url": link, "customer_id": company, "action": "fetch"}).get_data(as_text=True)
    assert calls == [f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv&gid=7"]
    assert "ตัวอย่างก่อนนำเข้า" in html and "นำเข้า 3 เครื่อง" in html and "SNIMPORT01" in html

    # ชีตที่ไม่ได้แชร์ → Google ส่งหน้า HTML (ล็อกอิน) กลับมา
    monkeypatch.setattr(gsheet, "_download", lambda url: ("text/html", b"<html>login</html>"))
    r = _post(client, {"sheet_url": link, "customer_id": company, "action": "fetch"})
    assert r.status_code == 400 and "ทุกคนที่มีลิงก์" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(func.count(Repair.id))).scalar_one() == 0


def test_sheet_id_keeps_only_the_id():
    from app.modules.repairs.sheet_import import sheet_id
    assert sheet_id("https://docs.google.com/spreadsheets/d/1AbCdEfGhIjK_lm-n/edit#gid=0") == "1AbCdEfGhIjK_lm-n"
    assert sheet_id("https://example.com/x") is None


def test_note_column_is_last_and_saved_as_job_note(app, client, company, super_admin):
    """คอลัมน์สุดท้าย "หมายเหตุ" (ไม่บังคับ) → แสดงในตัวอย่าง และบันทึกเป็นหมายเหตุของงาน"""
    from app.modules.repairs.models import RepairNote

    assert si.COLUMNS[-1][:2] == ("note", "หมายเหตุ")
    assert si.template_csv().decode("utf-8-sig").splitlines()[1].endswith(",หมายเหตุ")
    with app.app_context():
        no_header = si.parse("1\t16 Pro Max\t256GB\tBlack\tSNNOTE0001\t\tจอแตก\tNON\tส่งไป YB\tฝาหลังมีรอย")
        assert no_header.rows[0].note == "ฝาหลังมีรอย"  # ไม่มีหัวตาราง → ใช้ลำดับเทมเพลต (หมายเหตุอยู่ท้าย)
        remark = si.parse("รุ่น\tอาการ\tRemarks\n16 Pro Max\tจอแตก\t  ลูกค้า  ขอเร่ง ")
        assert remark.rows[0].note == "ลูกค้า ขอเร่ง"
    login(client, "root")
    sheet = "\n".join([HEADER + "\tหมายเหตุ",
                       "1\t16 Pro Max\t256GB\tBlack\tSNNOTE0002\t\tจอแตก\tNON\tส่งไป YB\t14/11/69\tเครื่องมีเคสติดมา",
                       "2\t16 Pro Max\t256GB\tBlack\tSNNOTE0003\t\tค้างโลโก้\tNON\tส่งไป YB\t14/11/69\t"])
    html = _post(client, {"sheet_text": sheet, "customer_id": company, "action": "preview"}).get_data(as_text=True)
    assert "เครื่องมีเคสติดมา" in html
    r = _post(client, {"sheet_text": sheet, "customer_id": company, "action": "import"})
    assert r.status_code == 302
    with app.app_context():
        reps = list(db.session.execute(select(Repair).order_by(Repair.id)).unique().scalars())
        notes = {n.repair_id: n.body for n in db.session.execute(select(RepairNote)).scalars()}
        assert notes == {reps[0].id: "เครื่องมีเคสติดมา"}  # แถวที่ไม่มีหมายเหตุไม่สร้างหมายเหตุว่าง
        rid = reps[0].id
    assert "เครื่องมีเคสติดมา" in client.get(f"/repairs/{rid}").get_data(as_text=True)


# รูปแบบที่ลูกค้าส่งมา (ปรับจากเทมเพลต): แถวบนสุด Lot / วันที่ · ไม่มีคอลัมน์วันที่ · หมายเหตุท้ายสุด
CLAIM_CSV = "\n".join([
    "Lot,6.00,วันที่,07-12-69,,,,,,",
    "ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON,ร้านซ่อม,หมายเหตุ",
    '1,16 Pro Max,256GB,Black Titanium,ABCD1234EFGH,="356789012345672",จอเป็นเส้น,NON,ส่งไป YB,มีเคสติดมา',
    "2,15 Pro Max,512GB,Natural Titanium,,,ค้างโลโก้,ORI,ส่งไป YB,",
])


def test_claim_layout_with_lot_row_on_top(app, client, company, super_admin):
    from app.modules.repairs import import_lots
    from app.modules.repairs.models import ImportBatch

    with app.app_context():
        p = si.parse(CLAIM_CSV)
        assert p.header and [r.line for r in p.rows] == [1, 2] and len(p.ready) == 2
        r1 = p.rows[0]
        assert (r1.model_name, r1.imei1, r1.note, r1.received) == ("iPhone 16 Pro Max", "356789012345672", "มีเคสติดมา", None)
        assert import_lots.lot_fields(CLAIM_CSV) == ("Lot 6", "07-12-69")
        assert import_lots.title_date("07-12-69", date(2026, 12, 18)) == date(2026, 12, 7)
        assert import_lots.lot_fields("รุ่น,อาการ\n16 Pro Max,จอแตก") == ("", "")
    # เทมเพลตที่ดาวน์โหลด = รูปแบบเดียวกัน (อ่านกลับได้)
    tpl = si.template_csv().decode("utf-8-sig")
    assert tpl.splitlines()[0].startswith("Lot,1,วันที่,") and "วันที่" not in tpl.splitlines()[1]
    with app.app_context():
        assert len(si.parse(tpl).ready) == 2

    login(client, "root")
    html = _post(client, {"sheet_text": CLAIM_CSV, "customer_id": company, "action": "preview"}).get_data(as_text=True)
    assert 'value="Lot 6"' in html and 'value="2026-12-07"' in html  # เติมชื่อล็อต + วันที่รับจากแถวบนสุด
    r = _post(client, {"sheet_text": CLAIM_CSV, "customer_id": company, "action": "import", "lot_ref": "Lot 6",
                       "lot_title_seen": "Lot 6.00 วันที่ 07-12-69", "default_date": "2026-12-07"})
    assert r.status_code == 302
    with app.app_context():
        reps = list(db.session.execute(select(Repair).order_by(Repair.id)).unique().scalars())
        assert len(reps) == 2 and all(x.received_at.date() == date(2026, 12, 7) for x in reps)
        assert db.session.execute(select(ImportBatch.lot_ref)).scalar_one() == "Lot 6"
