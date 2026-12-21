"""แท็บ "เพิ่มด้วย PDF": อ่านแบบฟอร์มส่งมอบอุปกรณ์ → ตรวจทาน → บันทึก + ผูกไฟล์ PDF กับงาน

ไฟล์ทดสอบสร้างขึ้นเองด้วย fpdf2 (ข้อมูลสมมติ ไม่ใช้เอกสารลูกค้าจริง)
"""
import io
import re

import pytest
from fpdf import FPDF
from PIL import Image
from sqlalchemy import select

from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.master_data import services as ms
from app.modules.master_data.models import DeviceModel, FaultType
from app.modules.repairs import handover_pdf
from app.modules.repairs.export import FONT_DIR
from app.modules.repairs.models import Repair, RepairAttachment
from tests.conftest import login

LINES = [
    "Device Handover Form – Repair / Replacement",
    "1. ข้อมูลการส่งมอบ (Handover Information)",
    "วันที่ส่งมอบ (Handover Date)  12/12/2026",
    "ชื่อบริษัท Partner (Partner Company)  PhoneNow",
    "ผู้ส่งมอบ (Delivered By)  InCover",
    "ผู้รับมอบ (Received By) YB Repair Center",
    "2. ข้อมูลลูกค้าและข้อมูลอ้างอิงสัญญา (Customer & Contract Information)",
    "Service Request No. C2A-0000-T000001",
    "Claim No. -",
    "ชื่อลูกค้า (Customer Name) ทดสอบ ระบบ",
    "เบอร์โทรศัพท์ (Contact Number) =+66800000000",
    "เลขที่สัญญาบริการ (Service Number) SR-TEST-000001",
    "3. รายละเอียดอุปกรณ์ (Device Information)",
    "ยี่ห้อ (Brand) iPhone",
    "รุ่น (Model) iPhone 15 PlUS",
    "สี (Color) Pink",
    "ความจุ 128 GB",
    "Serial Number FPQQ796T1G",
    "IMEI / IMEI 2 352748300326061",
    "ประเภทเครื่อง มือ 2 Refurbish",
    "อาการเสีย / รายละเอียดปัญหา (Issue Description) จอแตก",
    "ทัชไม่ได้บางจุด",
    "4. รายละเอียดการดำเนินการ (Service Request Details)",
]


def _jpeg() -> bytes:
    buf = io.BytesIO()
    img = Image.effect_noise((120, 160), 80).convert("RGB")
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def handover_bytes(lines=LINES, photos: int = 2) -> bytes:
    pdf = FPDF()
    pdf.add_font("Sarabun", "", str(FONT_DIR / "Sarabun-Regular.ttf"))
    pdf.set_font("Sarabun", size=11)
    pdf.add_page()
    for line in lines:
        pdf.cell(0, 7, line, new_x="LMARGIN", new_y="NEXT")
    for i in range(photos):
        pdf.image(io.BytesIO(_jpeg()), x=20 + i * 45, y=230, w=40)
    return bytes(pdf.output())


@pytest.fixture
def world(app, super_admin):
    with app.app_context():
        incover = cs.create_customer(CustomerData(full_name="Incover", customer_type="CORPORATE",
                                                  phone="022222222"), super_admin)
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        screen = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนหน้าจอ")).scalar_one()
        ms.save_prices(screen.id, {m15.id: "2600"}, super_admin, incover.id)
        return {"incover": incover.id, "m15": m15.id, "screen": screen.id}


def _csrf(page: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def _read(client, raw: bytes, name="handover.pdf"):
    token = _csrf(client.get("/repairs/import-pdf").get_data(as_text=True))
    return client.post("/repairs/import-pdf", data={"csrf_token": token, "action": "read",
                                                    "pdf": (io.BytesIO(raw), name)},
                       content_type="multipart/form-data")


def test_parse_text_joins_thai_marks_and_continuation():
    text = "\n".join(["รายละเอียดการด ำเนินการ", *LINES[2:]]).replace("จอแตก", "จอช ้ำ")
    f = handover_pdf.parse_text(text)
    assert f["issue"] == "จอช้ำ ทัชไม่ได้บางจุด"  # ต่อสระ + บรรทัดถัดไป
    assert f["contact_number"] == "+66800000000" and "claim_no" not in f  # "-" = ว่าง
    assert f["serial"] == "FPQQ796T1G" and f["service_number"] == "SR-TEST-000001"


def test_read_pdf_and_reject_other_files():
    doc = handover_pdf.read(handover_bytes())
    assert doc.get("model") == "iPhone 15 PlUS" and doc.imeis == ["352748300326061"]
    assert len(doc.photos) == 2 and all(p[1][:2] == b"\xff\xd8" for p in doc.photos)
    with pytest.raises(Exception, match="ไม่ใช่ PDF"):
        handover_pdf.read(b"hello")
    with pytest.raises(Exception, match="ไม่พบข้อมูลเครื่อง"):
        handover_pdf.read(handover_bytes(["สวัสดี"], photos=0))


def test_upload_review_save_and_compare(app, client, world):
    login(client, "root")
    page = client.get("/repairs/import-pdf").get_data(as_text=True)
    assert "แบบฟอร์มส่งมอบอุปกรณ์" in page and 'name="pdf"' in page and 'form="pdf-open-form"' in page

    r = _read(client, handover_bytes())
    page = r.get_data(as_text=True)
    assert r.status_code == 200, page[:500]
    assert "SR-TEST-000001" in page and 'name="doc_token"' in page and "pdf-frame" in page
    assert f'<option value="{world["incover"]}" selected' in page  # ผู้ส่งมอบ InCover → เลือกบริษัทให้
    assert f'name="fault_ids" value="{world["screen"]}"' in page  # ติ๊กอาการ + ราคาตามรุ่นได้
    assert 'value="FPQQ796T1G"' in page and 'value="352748300326061"' in page
    assert 'style="' not in page and "<script>" not in page

    token = re.search(r'name="doc_token" value="([^"]+)"', page).group(1)
    assert client.get(f"/repairs/import-pdf/file?t={token}").mimetype == "application/pdf"
    assert client.get(f"/repairs/import-pdf/photo/0?t={token}").mimetype == "image/jpeg"
    assert client.get("/repairs/import-pdf/file?t=bad").status_code == 404

    form = {"csrf_token": _csrf(page), "doc_token": token, "doc_photos": "1", "customer_id": world["incover"],
            "model_id": world["m15"], "capacity": "128GB", "color": "Pink", "serial_number": "FPQQ796T1G",
            "imei1": "352748300326061", "fault_ids": [str(world["screen"])], "then": "view",
            "received_at": re.search(r'name="received_at" value="([^"]+)"', page).group(1),
            "condition_note": "เขียนหมายเหตุเพิ่ม"}
    r = client.post("/repairs/import-pdf", data=form, content_type="multipart/form-data")
    assert r.status_code == 302, r.get_data(as_text=True)[:800]
    with app.app_context():
        rep = db.session.execute(select(Repair)).unique().scalar_one()
        assert rep.external_ref == "SR-TEST-000001" and rep.estimated_price == 2600
        assert rep.source_doc["fields"]["customer_name"] == "ทดสอบ ระบบ"
        assert rep.received_at.strftime("%Y-%m-%d") == "2026-12-12"
        kinds = sorted(a.kind for a in db.session.execute(select(RepairAttachment)).scalars())
        assert kinds == ["DOC", "PHOTO", "PHOTO"]
        rid = rep.id
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "ข้อมูลที่อ่านได้จากเอกสาร" in detail and "SR-TEST-000001" in detail and "ไม่ตรง" not in detail
    # ไฟล์ PDF ที่นำเข้าอยู่กรอบต้นฉบับด้านบน กดเปิดดูได้ ไม่ปนกับรูปงาน
    assert "src-file" in detail and "เปิดดู PDF" in detail and "thumb-doc" not in detail
    src, own = detail.index("src-block"), detail.index("ข้อมูลของร้าน")
    assert src < detail.index("src-file") < own < detail.index('id="work-media"')

    # ค้นหาด้วยเลขเอกสาร / อัปโหลดเอกสารเดิมซ้ำไม่ได้
    assert "SR-TEST-000001" in client.get("/repairs?q=SR-TEST-000001&state=all").get_data(as_text=True)
    r = _read(client, handover_bytes())
    assert r.status_code == 400 and "รับเข้าระบบแล้ว" in r.get_data(as_text=True)


def test_compare_flags_mismatch(app, client, world):
    login(client, "root")
    page = _read(client, handover_bytes()).get_data(as_text=True)
    token = re.search(r'name="doc_token" value="([^"]+)"', page).group(1)
    form = {"csrf_token": _csrf(page), "doc_token": token, "customer_id": world["incover"],
            "model_id": world["m15"], "serial_number": "OTHERSERIAL1", "imei1": "352748300326061", "then": "view",
            "problem_description": "จอแตก ทัชไม่ได้บางจุด"}
    r = client.post("/repairs/import-pdf", data=form, content_type="multipart/form-data")
    assert r.status_code == 302, (r.status_code, re.findall(r'alert-(?:danger|warning)[\s\S]{0,400}', r.get_data(as_text=True)))
    detail = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "ไม่ตรง" in detail  # SN ในงานไม่ตรงกับเอกสาร
    with app.app_context():
        assert [a.kind for a in db.session.execute(select(RepairAttachment)).scalars()] == ["DOC"]  # ไม่ติ๊กรูป


def test_expired_or_forged_token(client, world):
    login(client, "root")
    token = _csrf(client.get("/repairs/import-pdf").get_data(as_text=True))
    r = client.post("/repairs/import-pdf", data={"csrf_token": token, "doc_token": "forged", "customer_id": "1"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/repairs/import-pdf")
