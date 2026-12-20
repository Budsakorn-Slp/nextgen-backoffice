"""Test cases ของ core feature — ID ตรงกับ docs/test-cases.md"""
import io
import re
import subprocess
from datetime import timedelta
from decimal import Decimal

import pytest
from PIL import Image
from sqlalchemy import func, select, update

from app.core.exceptions import DuplicateError, NotFound, ValidationError
from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.customers import services as cs
from app.modules.customers.models import Customer
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.models import Device
from app.modules.devices.services import DeviceData
from app.modules.home import services as home_services
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel, FaultType, ModelFaultPrice, RepairShop, RepairStatus
from app.modules.repairs import export, images
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair, RepairAttachment
from app.modules.repairs.services import ItemData, RepairData
from app.modules.users.models import User
from app.services import ocr
from tests.conftest import csrf_token, login, make_closer, media_file, post

IMEI_A = "490154203237518"
IMEI_B = "352748300326061"


def _png(size=(40, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, (20, 140, 90)).save(buf, "PNG")
    return buf.getvalue()


def _status(code):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


def _fault(name="เปลี่ยนหน้าจอ"):
    return db.session.execute(select(FaultType).where(FaultType.name == name)).scalar_one()


@pytest.fixture
def world(app, super_admin):
    """บริษัท 2 แห่ง + iPhone 15 Plus 1 เครื่อง + QC 1 คน + งานซ่อม 1 งาน"""
    with app.app_context():
        apple = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        co = cs.create_customer(CustomerData(full_name="LOUIN", customer_type="CORPORATE", phone="021111111"),
                                super_admin)
        co2 = cs.create_customer(CustomerData(full_name="Incover", customer_type="CORPORATE", phone="022222222"),
                                 super_admin)
        dev = ds.create_device(co.id, DeviceData(brand_id=apple.id, model_id=m15.id, imei1=IMEI_A,
                                                 serial_number="FPQQ796T1G"), super_admin)
        qc = ms.create_named("qc", "พี่โป้ง")
        repair = rs.create_repair(co.id, dev.id, RepairData(problem_description="จอแตก", qc_id=qc.id), super_admin)
        return {"brand": apple.id, "m15": m15.id, "co": co.id, "co2": co2.id, "device": dev.id, "qc": qc.id,
                "repair": repair.id, "code": repair.repair_code, "user": super_admin}


def _role(code: str, *perms: tuple[str, str]) -> None:
    """สร้าง role ทดสอบที่มีเฉพาะสิทธิ์ที่ระบุ"""
    from app.modules.rbac.models import Permission, Role, RolePermission
    role = Role(code=code, name=code)
    for module, action in perms:
        p = db.session.execute(select(Permission).where(Permission.module == module,
                                                        Permission.action == action)).scalar_one()
        role.role_permissions.append(RolePermission(permission_id=p.id))
    db.session.add(role)
    db.session.commit()


def _page_token(client, path):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)


# ================================================================ AUTH
def test_auth_10_anonymous_redirected_to_login(client):
    for path in ("/repairs", "/repairs/new", "/companies", "/master-data/price-list", "/devices"):
        r = client.get(path)
        assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_auth_11_staff_forbidden_pages(client, staff, world):
    login(client, "staff1")
    assert client.get("/master-data").status_code == 200  # QC ดู/แก้ข้อมูลรุ่นเครื่องได้ (บันทึกผู้แก้ล่าสุด)
    assert post(client, f"/repairs/{world['repair']}/price", {"version": "1", "actual_price": "1"}).status_code == 403
    # QC ไม่เห็นราคาเลย (ใบราคา / ราคาตามรุ่น) — มีหน้าที่รับงานและติ๊กอาการ
    assert client.get("/master-data/price-list").status_code == 403
    assert client.get("/master-data/prices").status_code == 403
    assert client.get("/repairs/new").status_code == 200


# ================================================================ COMPANY
def test_co_01_quick_add_company(app, client, super_admin):
    login(client, "root")
    r = post(client, "/companies", {"full_name": "บริษัท ทดสอบ จำกัด", "phone": ""})
    assert r.status_code == 302
    with app.app_context():
        c = db.session.execute(select(Customer).where(Customer.full_name == "บริษัท ทดสอบ จำกัด")).scalar_one()
        assert c.customer_type == "CORPORATE" and re.fullmatch(r"C\d{2}-00001", c.customer_code)
    page = client.get("/companies?q=ทดสอบ").get_data(as_text=True)
    assert "บริษัท ทดสอบ จำกัด" in page


def test_co_02_company_duplicate_phone_warning(app, client, super_admin):
    login(client, "root")
    assert post(client, "/companies", {"full_name": "A Co", "phone": "021234567"}).status_code == 302
    r = post(client, "/companies", {"full_name": "B Co", "phone": "02-123-4567"})
    assert r.status_code == 409
    with app.app_context():
        first = db.session.execute(select(Customer).where(Customer.full_name == "A Co")).scalar_one()
    r = post(client, "/companies", {"full_name": "B Co", "phone": "021234567", "ack": f"dup:{first.id}"})
    assert r.status_code == 302


def test_co_03_company_invalid_and_csrf(client, super_admin, staff):
    login(client, "root")
    assert post(client, "/companies", {"full_name": "  "}).status_code == 400
    assert client.post("/companies", data={"full_name": "X", "csrf_token": "bad"}).status_code == 400


def test_co_06_customer_form_flows(app, client, super_admin, world):
    login(client, "root")
    assert 'value="0811234567"' in client.get("/customers/new?q=0811234567").get_data(as_text=True)
    assert 'value="นายทดสอบ"' in client.get("/customers/new?q=นายทดสอบ").get_data(as_text=True)
    assert client.get("/customers/new?customer_type=CORPORATE").status_code == 200
    # ฟอร์มไม่ครบ → 400
    assert post(client, "/customers/new", {"customer_type": "INDIVIDUAL", "full_name": ""}).status_code == 400
    # บุคคลไม่มีเบอร์ → error จาก service
    assert post(client, "/customers/new", {"customer_type": "INDIVIDUAL", "full_name": "นาย ก"}).status_code == 400
    # เพิ่มแล้วกลับไปหน้ารับเครื่อง
    r = post(client, "/customers/new?return_to=intake", {"customer_type": "INDIVIDUAL", "full_name": "นาย ข",
                                                         "phone": "0899999999"})
    assert r.status_code == 302 and "/repairs/new?customer_id=" in r.headers["Location"]
    # เบอร์ซ้ำ → 409
    r = post(client, "/customers/new", {"customer_type": "CORPORATE", "full_name": "ซ้ำ", "phone": "021111111"})
    assert r.status_code == 409
    # แก้ไข / ปิด-เปิดใช้งาน
    cid = world["co"]
    assert client.get(f"/customers/{cid}/edit").status_code == 200
    r = post(client, f"/customers/{cid}/edit", {"customer_type": "CORPORATE", "full_name": "LOUIN 2",
                                                "phone": "021111111"})
    assert r.status_code == 302
    assert post(client, f"/customers/{cid}/active", {"active": "0"}).status_code == 302
    assert post(client, f"/customers/{cid}/active", {"active": "1"}).status_code == 302
    assert client.post(f"/customers/{cid}/active", data={"active": "0"}).status_code == 400
    assert "LOUIN 2" in client.get(f"/customers/{cid}").get_data(as_text=True)
    assert client.get("/customers/999999").status_code == 404
    assert client.get("/customers?q=LOUIN&status=active&type=CORPORATE").status_code == 200
    assert client.get("/api/customers/search?q=L").get_json() == {"items": []}
    items = client.get("/api/customers/search?q=LOUIN").get_json()["items"]
    assert items and items[0]["name"] == "LOUIN 2"


# ================================================================ DEVICE
def test_dv_01_create_device_via_routes(app, client, world):
    login(client, "root")
    path = f"/customers/{world['co2']}/devices/new"
    assert client.get(path).status_code == 200
    r = post(client, path, {"brand_id": world["brand"], "model_id": world["m15"], "imei1": IMEI_B})
    assert r.status_code == 302 and "/devices/" in r.headers["Location"]
    r = post(client, path + "?return_to=intake", {"brand_id": world["brand"], "model_text": "iPhone X แปลก",
                                                  "model_id": "", "serial_number": "NEWSN12345"})
    assert r.status_code == 302 and "/repairs/new?" in r.headers["Location"] and "device_id=" in r.headers["Location"]
    # ไม่เลือกรุ่น → 400
    assert post(client, path, {"brand_id": world["brand"], "model_id": ""}).status_code == 400
    assert client.get("/customers/999999/devices/new").status_code == 404


def test_dv_03_duplicate_imei_warning_route(app, client, world):
    login(client, "root")
    path = f"/customers/{world['co2']}/devices/new"
    r = post(client, path, {"brand_id": world["brand"], "model_id": world["m15"], "imei1": IMEI_A})
    assert r.status_code == 409
    r = post(client, path, {"brand_id": world["brand"], "model_id": world["m15"], "imei1": IMEI_A,
                            "ack": f"dup:{world['device']}:{IMEI_A}"})
    assert r.status_code == 302


def test_dv_04_device_validation(ctx, world):
    u, b, m = world["user"], world["brand"], world["m15"]
    samsung = ms.create_brand("Samsung")
    galaxy = ms.create_model(samsung.id, "Galaxy S24")
    cases = [
        DeviceData(brand_id=None, model_id=m),
        DeviceData(brand_id=b, model_id=galaxy.id),
        DeviceData(brand_id=b, model_id=None, model_text=" "),
        DeviceData(brand_id=b, model_id=m, imei1="abc"),
        DeviceData(brand_id=b, model_id=m, imei1=IMEI_B, imei2=IMEI_B),
    ]
    for data in cases:
        with pytest.raises(ValidationError):
            ds.create_device(world["co2"], data, u)
    with pytest.raises(NotFound):
        ds.create_device(999999, DeviceData(brand_id=b, model_id=m), u)
    cs.set_active(world["co2"], False, u)
    with pytest.raises(ValidationError):
        ds.create_device(world["co2"], DeviceData(brand_id=b, model_id=m), u)
    with pytest.raises(NotFound):
        ds.set_active(999999, False, u)


def test_dv_05_edit_transfer_active_routes(app, client, world):
    login(client, "root")
    did = world["device"]
    assert client.get(f"/devices/{did}/edit").status_code == 200
    r = post(client, f"/devices/{did}/edit", {"brand_id": world["brand"], "model_id": world["m15"], "imei1": IMEI_A,
                                              "serial_number": "FPQQ796T1G", "color": "Pink"})
    assert r.status_code == 302
    # เปลี่ยน IMEI ให้ซ้ำเครื่องอื่น → ต้องยืนยัน
    with app.app_context():
        other = ds.create_device(world["co2"], DeviceData(brand_id=world["brand"], model_id=world["m15"],
                                                          imei1=IMEI_B), world["user"])
        other_id = other.id
    r = post(client, f"/devices/{did}/edit", {"brand_id": world["brand"], "model_id": world["m15"], "imei1": IMEI_B})
    assert r.status_code == 409
    assert post(client, f"/devices/{did}/edit", {"brand_id": "", "model_id": ""}).status_code == 400
    # ย้ายเจ้าของ
    assert post(client, f"/devices/{did}/transfer", {"customer_id": world["co2"]}).status_code == 302
    post(client, f"/devices/{did}/transfer", {"customer_id": world["co2"]})  # ลูกค้าเดิม → flash error
    with app.app_context():
        assert db.session.get(Device, did).customer_id == world["co2"]
        with pytest.raises(ValidationError):
            ds.transfer(did, world["co2"], world["user"])
        with pytest.raises(ValidationError):
            ds.transfer(did, 999999, world["user"])
    assert client.post(f"/devices/{did}/transfer", data={"customer_id": world["co"]}).status_code == 400
    # ปิด/เปิดใช้งาน
    assert post(client, f"/devices/{other_id}/active", {"active": "0"}).status_code == 302
    with app.app_context():
        assert db.session.get(Device, other_id).is_active is False
    assert post(client, f"/devices/{other_id}/active", {"active": "1"}).status_code == 302
    assert client.post(f"/devices/{other_id}/active", data={"active": "0"}).status_code == 400
    page = client.get(f"/devices/{did}").get_data(as_text=True)
    assert world["code"] in page


def test_dv_07_device_api_and_404(client, world):
    login(client, "root")
    assert client.get("/devices/999999").status_code == 404
    assert client.get("/devices?q=LOUIN&brand_id=1&model_id=1").status_code == 200
    assert client.get("/api/devices/search?q=F").get_json() == {"items": []}
    items = client.get("/api/devices/search?q=FPQQ796T").get_json()["items"]
    assert items and items[0]["serial"] == "FPQQ796T1G"


# ================================================================ INTAKE
def _intake(client, data, files=None):
    payload = {"csrf_token": _page_token(client, "/repairs/new"), **data}
    payload.update(files or {"photos": media_file()})  # ต้องแนบรูป/วิดีโออย่างน้อย 1 ไฟล์
    return client.post("/repairs/new", data=payload, content_type="multipart/form-data")


def test_in_04_intake_errors(client, world):
    login(client, "root")
    r = _intake(client, {"customer_id": "", "model_id": world["m15"], "serial_number": "AAAA1111",
                         "problem_description": "x"})
    assert r.status_code == 400
    r = client.post("/repairs/new", data={"csrf_token": "bad", "customer_id": world["co"]})
    assert r.status_code == 400
    # เปิดจากหน้าเครื่องเดิม → เติมข้อมูลเครื่อง
    page = client.get(f"/repairs/new?device_id={world['device']}").get_data(as_text=True)
    assert "FPQQ796T1G" in page
    assert client.get("/repairs/import").status_code == 200


def test_in_05_intake_next_and_bad_photo(app, client, world):
    login(client, "root")
    screen = None
    with app.app_context():
        screen = _fault().id
        ms.save_prices(screen, {world["m15"]: "2600"}, world["user"], world["co2"])
    data = {"customer_id": world["co2"], "qc_id": world["qc"], "model_id": world["m15"],
            "serial_number": "NEXTSN0001", "fault_ids": [str(screen)], "then": "next"}
    # ไฟล์เสีย → ตรวจก่อนสร้างงาน ไม่บันทึกงานที่ไม่มีไฟล์แนบ
    r = _intake(client, data, {"photos": (io.BytesIO(b"not an image"), "fake.jpg"),
                               "sticker_photos": (io.BytesIO(_png()), "s.png")})
    assert r.status_code == 400 and "fake.jpg" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(func.count(Repair.id)).where(Repair.customer_id == world["co2"])).scalar() == 0
    r = _intake(client, data, {"sticker_photos": (io.BytesIO(_png()), "s.png"), "photos": media_file()})
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert "/repairs/new?" in loc and f"customer_id={world['co2']}" in loc and f"qc_id={world['qc']}" in loc
    with app.app_context():
        rep = db.session.execute(select(Repair).where(Repair.customer_id == world["co2"])).unique().scalar_one()
        assert rep.estimated_price == Decimal("2600.00") and rep.problem_description == "เปลี่ยนหน้าจอ"
        assert rep.repair_shop.name == "YB"  # มีร้านเดียว → เลือกให้อัตโนมัติ
        kinds = [a.kind for a in db.session.execute(select(RepairAttachment)).scalars()]
        assert sorted(kinds) == ["PHOTO", "STICKER"]


def test_in_07_lookup_api(client, world):
    login(client, "root")
    items = client.get(f"/repairs/api/lookup?q={IMEI_A}").get_json()["items"]
    assert len(items) == 1 and items[0]["customer_id"] == world["co"]
    assert items[0]["open"][0]["code"] == world["code"]
    assert client.get("/repairs/api/lookup?q=ab").get_json() == {"items": []}


def _upload(client, url, data):
    token = _page_token(client, "/repairs/new")
    files = {"file": (io.BytesIO(data), "s.jpg")} if data is not None else {}
    return client.post(url, data=files, headers={"X-CSRFToken": token}, content_type="multipart/form-data")


def test_in_08_ocr_limits(app, client, world, monkeypatch):
    login(client, "root")
    monkeypatch.setitem(app.config, "UPLOAD_MAX_BYTES", 10)
    assert _upload(client, "/repairs/api/ocr", b"x" * 50).status_code == 413
    assert _upload(client, "/repairs/api/photo-search", b"x" * 50).status_code == 413
    monkeypatch.setitem(app.config, "UPLOAD_MAX_BYTES", 15 * 1024 * 1024)

    def bad(raw, models):
        raise ValidationError("ไฟล์ไม่ใช่รูปภาพ")
    monkeypatch.setattr(ocr, "read_sticker", bad)
    assert _upload(client, "/repairs/api/ocr", b"abc").status_code == 422
    assert _upload(client, "/repairs/api/photo-search", b"abc").status_code == 422
    assert _upload(client, "/repairs/api/photo-search", None).status_code == 400

    def unavailable(raw, models):
        raise ocr.OcrUnavailable("no tesseract")
    monkeypatch.setattr(ocr, "read_sticker", unavailable)
    assert _upload(client, "/repairs/api/photo-search", b"abc").status_code == 503


class _Proc:
    def __init__(self, code, out=b""):
        self.returncode, self.stdout = code, out


def test_in_09_tesseract_errors(app, monkeypatch, tmp_path):
    with app.app_context():
        monkeypatch.setitem(app.config, "TESSERACT_CMD", None)
        monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
        monkeypatch.setattr(ocr, "WINDOWS_DEFAULT", str(tmp_path / "missing.exe"))
        assert ocr.tesseract_cmd() is None
        with pytest.raises(ocr.OcrUnavailable):
            ocr.read_text(_png())

        fake = tmp_path / "tesseract.exe"
        fake.write_bytes(b"")
        monkeypatch.setitem(app.config, "TESSERACT_CMD", str(fake))
        assert ocr.tesseract_cmd() == str(fake)

        def timeout(*a, **kw):
            raise subprocess.TimeoutExpired("tesseract", 1)
        monkeypatch.setattr(ocr.subprocess, "run", timeout)
        with pytest.raises(ocr.ServiceError, match="นานเกินไป"):
            ocr.read_text(_png())

        monkeypatch.setattr(ocr.subprocess, "run", lambda *a, **kw: _Proc(1))
        with pytest.raises(ocr.ServiceError, match="ไม่สำเร็จ"):
            ocr.read_text(_png())

        monkeypatch.setattr(ocr.subprocess, "run", lambda *a, **kw: _Proc(0, "SN: ABCD1234EF".encode()))
        assert ocr.read_text(_png((4000, 100))) == "SN: ABCD1234EF"  # รูปใหญ่ถูกย่อ
        data, _ = ocr.read_sticker(_png((800, 600)), [])
        assert data.serial_number == "ABCD1234EF"

        with pytest.raises(ValidationError):
            ocr.read_text(b"not an image")
    # SN ไม่มีป้าย → เดาจาก token ตัวอักษร+ตัวเลข
    assert ocr.parse("XYZ C2RL7N2X32 hello", []).serial_number == "C2RL7N2X32"


def test_in_10_photo_search(app, client, world, monkeypatch):
    login(client, "root")
    result = {}
    monkeypatch.setattr(ocr, "read_sticker", lambda raw, models: (ocr.StickerData(**result), ""))

    result.clear()
    r = _upload(client, "/repairs/api/photo-search", b"img").get_json()
    assert r["found"] is False and r["read"] == []

    result.update(serial_number="NOTFOUND99")
    r = _upload(client, "/repairs/api/photo-search", b"img").get_json()
    assert r["found"] is False and "q=NOTFOUND99" in r["url"]

    result.clear()
    result.update(imei1=IMEI_A)  # มี 1 งาน → ไปหน้างาน
    r = _upload(client, "/repairs/api/photo-search", b"img").get_json()
    assert r["found"] is True and r["url"].endswith(f"/repairs/{world['repair']}")

    with app.app_context():  # เครื่องที่ยังไม่มีงาน → ไปหน้าเครื่อง
        d = ds.create_device(world["co2"], DeviceData(brand_id=world["brand"], model_id=world["m15"],
                                                      serial_number="NOJOB12345"), world["user"])
        did = d.id
        rs.create_repair(world["co"], world["device"], RepairData(problem_description="งานที่สอง"), world["user"],
                         {f"open:{world['repair']}"})
    result.clear()
    result.update(serial_number="NOJOB12345")
    assert _upload(client, "/repairs/api/photo-search", b"img").get_json()["url"].endswith(f"/devices/{did}")

    result.clear()
    result.update(imei1=IMEI_A)  # หลายงาน → ไปหน้ารายการ
    assert "/repairs?" in _upload(client, "/repairs/api/photo-search", b"img").get_json()["url"]


# ================================================================ REPAIR
def test_rp_03_repair_validation_more(ctx, world):
    u, c, d = world["user"], world["co"], world["device"]
    ack = {f"open:{world['repair']}"}

    def make(**kw):
        return rs.create_repair(c, d, RepairData(problem_description=kw.pop("problem", "x"), **kw), u, ack)

    bad = [
        {"battery_health": "abc"}, {"battery_health": "150"},
        {"received_at": utcnow() + timedelta(days=1)},
        {"repair_shop_id": 999999}, {"qc_id": 999999}, {"technician_id": 999999},
        {"items": [ItemData(description="", fault_type_id=999999)]},
        {"items": [ItemData(description="", price="100")]},
        {"items": [ItemData(description=f"i{i}", price="1") for i in range(rs.MAX_ITEMS + 1)]},
        {"problem": ""}, {"problem": "x" * 5001},
    ]
    for kw in bad:
        with pytest.raises(ValidationError):
            make(**kw)
    shop = db.session.execute(select(RepairShop)).scalars().first()
    ms.update_named("shop", shop.id, shop.name, False)
    with pytest.raises(ValidationError):
        make(repair_shop_id=shop.id)
    with pytest.raises(ValidationError):
        rs.create_repair(c, 999999, RepairData(problem_description="x"), u)
    ds.set_active(d, False, u)
    with pytest.raises(ValidationError):
        make()
    r = rs.get(world["repair"])
    assert rs.for_customer(c)[0].id == r.id
    assert rs.open_repairs_for_device(d, exclude_id=r.id) == []


def test_rp_04_status_rules_more(ctx, world):
    u, rid = world["user"], world["repair"]
    with pytest.raises(ValidationError):
        rs.change_status(rid, 999999, None, 1, u, True)
    with pytest.raises(ValidationError):
        rs.change_status(rid, _status("RECEIVED").id, None, 1, u, True)
    r = rs.change_status(rid, _status("CLOSED_PASS").id, "ok", 1, u, False)
    assert r.closed_at is not None
    for approve in (False, True):  # เปลี่ยนผลของงานที่ปิดแล้วไม่ได้ → เปิดงานอีกครั้งก่อน
        with pytest.raises(ValidationError):
            rs.change_status(rid, _status("CLOSED_FAIL").id, None, r.version, u, approve)
    r = rs.change_status(rid, _status("REPAIRING").id, "ผลผิด", r.version, u, True)
    r = rs.change_status(rid, _status("CLOSED_FAIL").id, None, r.version, u, True)
    with pytest.raises(NotFound):
        rs.change_status(999999, _status("RECEIVED").id, None, 1, u, True)
    # สถานะที่ปิดใช้งาน
    custom = ms.create_status("รอตรวจ", False, u)
    ms.set_status_active(custom.id, False, u)
    with pytest.raises(ValidationError):
        rs.change_status(rid, custom.id, "x", r.version, u, True)


def test_rp_05_edit_routes(app, client, staff, world):
    login(client, "root")
    rid = world["repair"]
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    assert "จอแตก" in page
    with app.app_context():
        screen = _fault().id
    tech = make_closer(app)
    token = _page_token(client, f"/repairs/{rid}/edit")
    data = {"csrf_token": token, "version": "1", "problem_description": "จอแตก + แบต", "received_at": "2026-12-01T10:00",
            "item_fault": [str(screen), ""], "item_desc": ["", "ค่าแรง"], "item_price": ["2600", "200"],
            "accessories": ["สายชาร์จ"], "accessories_other": "เคส", "technician_id": str(tech),
            "qc_id": str(world["qc"]), "battery_health": "85", "estimated_price": "2,800"}
    assert client.post(f"/repairs/{rid}/edit", data=data).status_code == 302
    with app.app_context():
        r = db.session.get(Repair, rid)
        assert [i.description for i in r.items] == ["เปลี่ยนหน้าจอ", "ค่าแรง"] and r.version == 2
        assert r.estimated_price == Decimal("2800.00")
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    assert "ค่าแรง" in page
    # version เก่า → 400, วันที่ผิดรูปแบบ → 400, ไม่มีอาการ → 400
    assert client.post(f"/repairs/{rid}/edit", data=data).status_code == 400
    assert client.post(f"/repairs/{rid}/edit", data={**data, "version": "2", "received_at": "bad"}).status_code == 400
    assert client.post(f"/repairs/{rid}/edit", data={**data, "problem_description": ""}).status_code == 400
    assert client.post(f"/repairs/{rid}/edit", data={**data, "version": "x"}).status_code == 400
    assert client.get("/repairs/999999").status_code == 404
    # ปิดงานแล้ว: QC แก้ไม่ได้ → redirect, admin ยังแก้ได้
    with app.app_context():
        rs.change_status(rid, _status("CLOSED_PASS").id, None, 2, world["user"], True)
    client.post("/logout", data={"csrf_token": csrf_token(client, "/")})
    login(client, "staff1")
    r = client.get(f"/repairs/{rid}/edit")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/repairs/{rid}")


def test_rp_08_notes_attachments_more(app, client, world, monkeypatch):
    u, rid = world["user"], world["repair"]
    with app.app_context():
        with pytest.raises(NotFound):
            rs.add_note(999999, "x", u)
        with pytest.raises(ValidationError):
            rs.add_attachments(rid, [], u)
        with pytest.raises(ValidationError):
            rs.add_attachments(rid, [("a.png", _png())], u, "VIDEO")
        with pytest.raises(ValidationError):
            rs.add_attachments(rid, [("a.png", b"")], u)
        monkeypatch.setitem(app.config, "UPLOAD_MAX_BYTES", 10)
        with pytest.raises(ValidationError, match="ใหญ่เกิน"):
            rs.add_attachments(rid, [("a.png", _png())], u)
        monkeypatch.setitem(app.config, "UPLOAD_MAX_BYTES", 15 * 1024 * 1024)
        ico = io.BytesIO()
        Image.new("RGB", (16, 16)).save(ico, "ICO")
        with pytest.raises(ValidationError, match="JPG"):
            rs.add_attachments(rid, [("a.ico", ico.getvalue())], u)
        monkeypatch.setattr(images, "MAX_PIXELS", 10)
        with pytest.raises(ValidationError, match="ความละเอียด"):
            rs.add_attachments(rid, [("a.png", _png())], u)
        monkeypatch.setattr(images, "MAX_PIXELS", 50_000_000)
        monkeypatch.setattr(rs, "MAX_ATTACHMENTS", 1)
        with pytest.raises(ValidationError, match="ไม่เกิน"):
            rs.add_attachments(rid, [("a.png", _png()), ("b.png", _png())], u)
        monkeypatch.setattr(rs, "MAX_ATTACHMENTS", 30)
        assert rs.add_attachments(rid, [("a.png", _png())], u) == 1
        att = db.session.execute(select(RepairAttachment)).scalars().one()
        aid = att.id
        with pytest.raises(NotFound):
            rs.delete_attachment(rid + 1, aid, u)
    login(client, "root")
    r = client.get(f"/repairs/{rid}/attachments/{aid}?thumb=1")
    assert r.status_code == 200 and r.mimetype == "image/webp"
    assert post(client, f"/repairs/{rid}/notes", {"body": "โทรแจ้งลูกค้าแล้ว"}).status_code == 302
    assert post(client, f"/repairs/{rid}/notes", {"body": ""}).status_code == 302  # flash error
    assert client.post(f"/repairs/{rid}/notes", data={"body": "x"}).status_code == 400  # ไม่มี CSRF
    assert post(client, f"/repairs/{rid}/attachments/{aid}/delete").status_code == 302
    assert client.get(f"/repairs/{rid}/attachments/{aid}").status_code == 404
    page = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "โทรแจ้งลูกค้าแล้ว" in page


# ================================================================ PRICE / MASTER DATA
def _price_company(actor=None, name="LOUIN"):
    return cs.create_customer(CustomerData(full_name=name, customer_type="CORPORATE", phone="021111111"), actor).id


def test_pr_02_load_price_list_errors(ctx, super_admin):
    _price_company(super_admin)
    header = ["รายการ", "iPhone 15", "iPhone 15 Plus"]
    with pytest.raises(ValidationError, match="ว่างเปล่า"):
        ms.load_price_list([header])
    with pytest.raises(ValidationError, match="ไม่พบยี่ห้อ"):
        ms.load_price_list([header, ["x", "1", "2"]], brand_name="Nokia")
    with pytest.raises(ValidationError, match="ไม่พบรุ่น"):
        ms.load_price_list([["รายการ", "iPhone 99"], ["x", "1"]])
    with pytest.raises(ValidationError, match="ตัวเลข"):
        ms.load_price_list([header, ["เปลี่ยนหน้าจอ", "abc", "1"]])
    assert db.session.execute(select(ModelFaultPrice)).first() is None
    out = ms.load_price_list([header, ["", ""], ["รายการใหม่ทดสอบ", "1,000"]], super_admin)
    assert out == {"faults_added": 1, "prices_changed": 1}
    with pytest.raises(ValidationError):
        ms.parse_price("-1")
    assert ms.parse_price(None) is None and ms.price_map(None, None) == {}


def test_pr_03_price_list_add_item(app, client, pricer):
    login(client, "pricer1")
    r = post(client, "/master-data/price-list/items", {"name": "เปลี่ยนเสาสัญญาณ", "code": ""})
    assert r.status_code == 302 and "/master-data/price-list/" in r.headers["Location"]
    r = post(client, "/master-data/price-list/items", {"name": "เปลี่ยนมอเตอร์สั่น", "code": "VIB-01"})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.execute(select(FaultType).where(FaultType.code == "VIB-01")).scalar_one()
    for code in ("vib-01", "bad code!"):
        r = post(client, "/master-data/price-list/items", {"name": "อื่น", "code": code})
        assert r.headers["Location"].endswith("/master-data/price-list")
    assert client.post("/master-data/price-list/items", data={"name": "x"}).status_code == 400  # ไม่มี CSRF
    assert client.get("/master-data/price-list").status_code == 200


def test_pr_04_price_item_edit(app, client, pricer):
    login(client, "pricer1")
    with app.app_context():
        co = _price_company()
        fid = _fault().id
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one().id
    path = f"/master-data/price-list/{fid}"
    assert client.get(path).status_code == 200
    assert client.get("/master-data/price-list/999999").status_code == 404
    r = post(client, path, {f"price_{m15}": "2,600"})
    assert r.status_code == 302
    follow = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "1 รุ่นที่เปลี่ยน" in follow
    post(client, path, {f"price_{m15}": "2600"})
    assert "ไม่มีราคาที่เปลี่ยน" in client.get(path).get_data(as_text=True)
    assert post(client, path, {f"price_{m15}": "abc"}).status_code == 200  # flash error ในหน้าเดิม
    assert client.post(path, data={f"price_{m15}": "1"}).status_code == 400  # ไม่มี CSRF
    with app.app_context():
        assert ms.prices_for_fault(fid, co) == {m15: Decimal("2600.00")}


def test_pr_05_price_delete_history(app, client, pricer, make_user):
    with app.app_context():
        fid = _fault().id
        models = db.session.execute(select(DeviceModel).where(DeviceModel.name.in_(["iPhone 15", "iPhone 15 Plus"]))
                                    ).scalars().all()
        ids = [m.id for m in models]
        co = _price_company()
        ms.save_prices(fid, {i: "1500" for i in ids}, None, co)
    login(client, "pricer1")
    path = f"/master-data/price-list/{fid}/delete"
    assert post(client, path, {"customer_id": co, "model_id": ids[0]}).status_code == 302
    post(client, path, {"customer_id": co, "model_id": ids[0]})  # ไม่มีราคาให้ลบแล้ว
    assert post(client, path, {"customer_id": co, "all": "1"}).status_code == 302
    client.post(path, data={"customer_id": co, "all": "1"})  # CSRF หมดอายุ
    with app.app_context():
        assert ms.prices_for_fault(fid, co) == {}
        logs = db.session.execute(select(AuditLog).where(AuditLog.entity_type == "model_fault_price", AuditLog.action == "DELETE")).scalars().all()
        assert len(logs) == 2 and all(log.actor_user_id for log in logs)
        with pytest.raises(NotFound):
            ms.delete_prices(999999, None, None, co)
        with pytest.raises(NotFound):
            ms.save_prices(999999, {}, None, co)
        with pytest.raises(NotFound, match="บริษัท"):
            ms.save_prices(fid, {}, None, 999999)
    assert "Pricer1" in client.get(f"/master-data/price-list/{fid}").get_data(as_text=True)


def test_pr_07_master_data_routes(app, client, super_admin):
    login(client, "root")
    assert post(client, "/master-data/brands", {"name": "Samsung"}).status_code == 302
    post(client, "/master-data/brands", {"name": "Samsung"})  # ซ้ำ → flash
    client.post("/master-data/brands", data={"name": "X"})  # CSRF
    with app.app_context():
        sid = db.session.execute(select(Brand).where(Brand.name == "Samsung")).scalar_one().id
    assert post(client, f"/master-data/brands/{sid}", {"name": "Samsung TH", "is_active": "1"}).status_code == 302
    post(client, "/master-data/brands/999999", {"name": "x"})  # ไม่พบ → flash
    assert post(client, f"/master-data/brands/{sid}/models", {"name": "Galaxy S24"}).status_code == 302
    post(client, "/master-data/brands/999999/models", {"name": "x"})
    with app.app_context():
        mid = db.session.execute(select(DeviceModel).where(DeviceModel.name == "Galaxy S24")).scalar_one().id
        with pytest.raises(DuplicateError):
            ms.create_model(sid, "Galaxy S24")
    assert post(client, f"/master-data/models/{mid}", {"name": "Galaxy S24 Ultra", "is_active": "1"}).status_code == 302
    assert "Galaxy S24 Ultra" in client.get(f"/master-data?brand_id={sid}").get_data(as_text=True)
    # รายชื่อ: ร้าน / อาการ / QC
    for kind in ("shop", "condition", "qc", "fault"):
        assert client.get(f"/master-data/{kind}").status_code == 200
    assert post(client, "/master-data/shop", {"name": "ร้านใหม่"}).status_code == 302
    post(client, "/master-data/shop", {"name": ""})
    client.post("/master-data/shop", data={"name": "x"})
    assert post(client, "/master-data/fault", {"name": "รายการผ่านเมนูเดิม"}).status_code == 302
    with app.app_context():
        shop = db.session.execute(select(RepairShop).where(RepairShop.name == "ร้านใหม่")).scalar_one()
        cond = ms.named_list("condition")[0]
        fault = _fault()
        cid, fid, shop_id = cond.id, fault.id, shop.id
    assert post(client, f"/master-data/shop/{shop_id}", {"name": "ร้านใหม่ 2", "is_active": "1"}).status_code == 302
    assert post(client, f"/master-data/condition/{cid}/fault", {"fault_type_id": fid}).status_code == 302
    post(client, f"/master-data/condition/{cid}/fault", {"fault_type_id": 999999})
    post(client, "/master-data/condition/999999/fault", {})
    with app.app_context():
        assert ms.condition_faults([cond.name, cond.name, "ไม่มี"]) == [fid]
        assert ms.condition_faults([]) == []
    # หน้าราคาแบบเดิม (ตามอาการ)
    assert client.get(f"/master-data/prices?fault_id={fid}").status_code == 200
    with app.app_context():
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one().id
    r = post(client, "/master-data/prices", {"fault_id": fid, f"price_{m15}": "999"})
    assert r.status_code == 200 and "ยังไม่มีบริษัท" in r.get_data(as_text=True)
    with app.app_context():
        co = _price_company()
    assert post(client, "/master-data/prices", {"fault_id": fid, "customer_id": co, f"price_{m15}": "999"}).status_code == 302
    assert post(client, "/master-data/prices", {"fault_id": fid, f"price_{m15}": "bad"}).status_code == 200
    assert client.post("/master-data/prices", data={"fault_id": fid}).status_code == 400


def test_pr_07b_prices_page_needs_edit(client, make_user, app):
    """มีสิทธิ์ดูข้อมูลหลักแต่แก้ไม่ได้ → POST ราคา = 403"""
    with app.app_context():
        _role("VIEWER", ("master_data", "view"))
    make_user("viewer", "VIEWER")
    login(client, "viewer")
    assert post(client, "/master-data/prices", {"fault_id": "1"}).status_code == 403


def test_pr_08_status_master(app, client, super_admin):
    """เพิ่มสถานะด้วยชื่ออย่างเดียว (รหัส/สี/ลำดับอัตโนมัติ) และเปิด/ปิดใช้งาน"""
    login(client, "root")
    url = "/master-data/statuses"
    assert client.get(url).status_code == 200
    assert post(client, url, {"name": "รอตรวจ"}).status_code == 302
    post(client, url, {"name": "รอตรวจ"})  # ชื่อซ้ำ
    post(client, url, {"name": " "})
    client.post(url, data={"name": "ไม่มี CSRF"})
    post(client, url, {"name": "คืนเครื่องไม่ซ่อม", "is_closed": "1"})
    with app.app_context():
        added = list(db.session.execute(select(RepairStatus).where(RepairStatus.is_system.is_(False))
                                        .order_by(RepairStatus.id)).scalars())
        assert [(s.code, s.is_closed, s.is_active) for s in added] == [("ST01", False, True), ("ST02", True, True)]
        assert added[0].sort_order < _status("CLOSED_PASS").sort_order < added[1].sort_order
        sid, extra, first = added[0].id, added[1].id, _status("RECEIVED").id
        passed, failed = _status("CLOSED_PASS").id, _status("CLOSED_FAIL").id
        with pytest.raises(ValidationError):
            ms.set_status_active(first, False, super_admin)  # สถานะเริ่มต้น
        with pytest.raises(NotFound):
            ms.set_status_active(999999, True, super_admin)
        ms.set_status_active(passed, False, super_admin)
        ms.set_status_active(failed, False, super_admin)
        with pytest.raises(ValidationError):
            ms.set_status_active(extra, False, super_admin)  # ต้องเหลือสถานะปิดงานอย่างน้อย 1
    assert post(client, f"{url}/{sid}", {}).status_code == 302
    with app.app_context():
        assert db.session.get(RepairStatus, sid).is_active is False
    post(client, f"{url}/{sid}", {"is_active": "1"})
    with app.app_context():
        assert db.session.get(RepairStatus, sid).is_active is True


# ================================================================ DASHBOARD / SEARCH
def test_db_04_search_and_health(app, client, make_user):
    with app.app_context():
        _role("CUST_ONLY", ("customers", "view"))
        _role("USER_ONLY", ("users", "view"))
        _role("NOTHING")
    for name, code, target in (("cust", "CUST_ONLY", "/customers"), ("usr", "USER_ONLY", "/users"),
                               ("none", "NOTHING", "/")):
        make_user(name, code)
        c = app.test_client()
        login(c, name)
        loc = c.get("/search?q=abc").headers["Location"]
        assert loc.split("?")[0] == target
        if code == "NOTHING":
            assert c.get("/").status_code == 200  # หน้าแรกแบบไม่มีสถิติ
    assert client.get("/healthz").get_json() == {"status": "ok"}


def test_db_06_alerts_and_activity(ctx, make_user, world):
    uid = make_user("locked", "STAFF", must_change=True)
    db.session.execute(update(User).where(User.id == uid).values(locked_until=utcnow() + timedelta(minutes=10)))
    db.session.commit()
    titles = [a["title"] for a in home_services.alerts()]
    assert any("locked" in t for t in titles) and any("ยังไม่ได้ตั้งรหัสผ่าน" in t for t in titles)
    assert len(home_services.recent_activity(3)) == 3


# ================================================================ EXPORT
def test_ex_04_export_with_filters_and_limit(app, client, world, monkeypatch):
    login(client, "root")
    with app.app_context():
        status_id = _status("RECEIVED").id
    args = (f"?status_id={status_id}&date_from=2026-01-01&date_to=2026-12-31&closed_from=2026-01-01"
            f"&closed_to=2026-12-31&qc_id={world['qc']}&q=LOUIN")
    r = client.get("/repairs/export.pdf" + args)
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    r = client.get("/repairs/export.pdf?status_id=999999&qc_id=999999&date_to=2026-12-31&closed_from=2026-01-01")
    assert r.status_code == 200
    monkeypatch.setattr(export, "MAX_EXPORT_ROWS", 0)
    r = client.get("/repairs/export.csv?state=all")
    assert r.status_code == 302 and "/repairs" in r.headers["Location"]
    with app.app_context():
        assert db.session.execute(select(AuditLog).where(AuditLog.action == "EXPORT")).scalars().all()
