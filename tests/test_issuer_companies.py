"""บริษัทผู้ออกเอกสาร: ค่าเริ่มต้น, เพิ่ม/แก้/ตั้งค่าเริ่มต้น, โลโก้ใน storage, ใช้บนหัวใบสรุป (หน้าตัวอย่าง / PDF / Excel / CSV)"""
from __future__ import annotations

import io
import zipfile

from PIL import Image
from sqlalchemy import select

from app.extensions import db
from app.modules.settings.models import IssuerCompany
from app.services.storage import get_storage
from tests.conftest import csrf_token, login, post

NEXTGEN = "บริษัท เน็กซ์เจน เอ็กซ์เพิร์ต จำกัด"


def _png(size=(300, 120), color=(20, 120, 230, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, "PNG")
    return buf.getvalue()


def _company(app, name: str) -> IssuerCompany:
    with app.app_context():
        c = db.session.execute(select(IssuerCompany).where(IssuerCompany.name == name)).scalar_one()
        db.session.expunge(c)
        return c


def _upload(client, company_id: int, data: bytes, name="logo.png"):
    token = csrf_token(client, "/settings/companies")
    return client.post(f"/settings/companies/{company_id}/logo", content_type="multipart/form-data",
                       data={"csrf_token": token, "logo": (io.BytesIO(data), name)})


def test_default_company_on_summary_header(app, client, super_admin):
    login(client, "root")
    c = _company(app, NEXTGEN)
    assert c.is_default and c.is_active and c.phone == "082-2189806" and "นนทบุรี 11140" in c.address
    html = client.get("/repairs/summary").get_data(as_text=True)
    sheet = html[html.index('<article class="doc-sheet"'):html.index("</article>")]
    assert NEXTGEN in sheet and "082-2189806" in sheet and "NextGen Backoffice" not in sheet
    assert ">NG<" in sheet  # ยังไม่มีโลโก้ = ตัวอักษร NG
    assert 'name="issuer"' in html and "จัดการบริษัท / โลโก้" in html


def test_add_company_choose_and_set_default(app, client, super_admin):
    login(client, "root")
    r = post(client, "/settings/companies", {"name": "บริษัท ทดสอบสอง จำกัด", "address": "กรุงเทพฯ",
                                             "phone": "02-000-0000", "tax_id": "0105-56700-0001", "is_active": "1"})
    assert r.status_code == 302
    two = _company(app, "บริษัท ทดสอบสอง จำกัด")
    assert two.tax_id == "0105567000001" and not two.is_default
    # เลือกบริษัทตอนออกเอกสาร
    sheet = client.get(f"/repairs/summary?issuer={two.id}").get_data(as_text=True)
    assert "บริษัท ทดสอบสอง จำกัด" in sheet.split("doc-sheet")[1] and "0105567000001" in sheet
    csv_text = client.get(f"/repairs/summary.csv?issuer={two.id}").data.decode("utf-8")
    assert "บริษัท ทดสอบสอง จำกัด" in csv_text
    # ตั้งเป็นค่าเริ่มต้น → บริษัทเดิมไม่ใช่ค่าเริ่มต้นแล้ว
    post(client, f"/settings/companies/{two.id}/default", {}, token_page="/settings/companies")
    assert _company(app, "บริษัท ทดสอบสอง จำกัด").is_default and not _company(app, NEXTGEN).is_default
    assert "บริษัท ทดสอบสอง จำกัด" in client.get("/repairs/summary").get_data(as_text=True).split("doc-sheet")[1]
    # ตรวจข้อมูล: เลขภาษีผิด, ชื่อซ้ำ, ปิดใช้บริษัทค่าเริ่มต้นไม่ได้
    post(client, "/settings/companies", {"name": "X", "tax_id": "123"}, token_page="/settings/companies")
    post(client, "/settings/companies", {"name": NEXTGEN}, token_page="/settings/companies")
    with app.app_context():
        assert db.session.execute(select(IssuerCompany)).scalars().all().__len__() == 2
    post(client, f"/settings/companies/{two.id}", {"name": "บริษัท ทดสอบสอง จำกัด"}, token_page="/settings/companies")
    assert _company(app, "บริษัท ทดสอบสอง จำกัด").is_active


def test_logo_upload_used_on_sheet_and_excel(app, client, super_admin):
    login(client, "root")
    c = _company(app, NEXTGEN)
    assert _upload(client, c.id, b"not an image", "x.png").status_code == 302
    assert _company(app, NEXTGEN).logo_key is None  # ไฟล์ไม่ใช่รูป → ไม่บันทึก
    assert _upload(client, c.id, _png((1600, 800))).status_code == 302
    key = _company(app, NEXTGEN).logo_key
    assert key and key.startswith("company-logos/") and key.endswith(".png")
    r = client.get(f"/settings/companies/{c.id}/logo")
    assert r.status_code == 200 and r.mimetype == "image/png"
    assert max(Image.open(io.BytesIO(r.data)).size) == 800  # ย่อแล้ว
    html = client.get("/repairs/summary").get_data(as_text=True)
    assert f"/settings/companies/{c.id}/logo" in html and 'class="doc-logo-img"' in html
    x = client.get("/repairs/summary.xlsx")
    with zipfile.ZipFile(io.BytesIO(x.data)) as z:
        names = z.namelist()
        assert "xl/media/image1.png" in names and "xl/drawings/drawing1.xml" in names
        assert '<drawing r:id="rId1"/>' in z.read("xl/worksheets/sheet1.xml").decode("utf-8")
    # เปลี่ยนโลโก้ → ไฟล์เก่าถูกลบ, ลบโลโก้ → กลับเป็น NG
    _upload(client, c.id, _png())
    with app.app_context():
        assert not get_storage().exists(key)
    post(client, f"/settings/companies/{c.id}/logo/delete", {}, token_page="/settings/companies")
    assert _company(app, NEXTGEN).logo_key is None
    assert client.get(f"/settings/companies/{c.id}/logo").status_code == 404


def test_staff_cannot_manage_companies(app, client, staff):
    login(client, "staff1")
    c = _company(app, NEXTGEN)
    assert post(client, "/settings/companies", {"name": "แอบเพิ่ม"}).status_code == 403
    assert post(client, f"/settings/companies/{c.id}/default", {}).status_code == 403
