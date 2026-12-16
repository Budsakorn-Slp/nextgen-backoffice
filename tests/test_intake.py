"""หน้ารับเครื่องแบบหน้าเดียว"""
import io
import re

import pytest
from PIL import Image
from sqlalchemy import select

from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.models import Device
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel, FaultType
from app.modules.repairs.models import Repair, RepairAttachment
from tests.conftest import login, media_file


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (30, 20), (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def base(app, super_admin):
    with app.app_context():
        apple = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        screen = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนหน้าจอ")).scalar_one()
        battery = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนแบตเตอรี่")).scalar_one()
        louin = cs.create_customer(CustomerData(full_name="LOUIN", customer_type="CORPORATE", phone="021111111",
                                                tax_id="0105561000011"), super_admin, {"tax:"} )
        incover = cs.create_customer(CustomerData(full_name="Incover", customer_type="CORPORATE", phone="022222222"),
                                     super_admin)
        for co in (louin.id, incover.id):  # ใบราคาแยกบริษัท — ทั้งสองบริษัทราคาเท่ากันในชุดทดสอบนี้
            ms.save_prices(screen.id, {m15.id: "2600"}, super_admin, co)
            ms.save_prices(battery.id, {m15.id: "1000"}, super_admin, co)
        qc = ms.create_named("qc", "พี่โป้ง")
        bat = ms.create_named("condition", "แบตเสื่อม")
        ms.set_condition_fault(bat.id, battery.id)
        return {"qc": qc.id, "brand": apple.id, "m15": m15.id, "screen": screen.id, "battery": battery.id,
                "louin": louin.id, "incover": incover.id, "user": super_admin}


def _token(client):
    page = client.get("/repairs/new").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def _submit(client, data, files=None):
    payload = {"csrf_token": _token(client), **data}
    if files:
        payload.update(files)
    else:
        payload["photos"] = media_file()  # ต้องแนบรูป/วิดีโออย่างน้อย 1 ไฟล์
    return client.post("/repairs/new", data=payload, content_type="multipart/form-data")


def test_new_device_with_prices_and_photos(app, client, base):
    login(client, "root")
    page = client.get("/repairs/new").get_data(as_text=True)
    assert "LOUIN" in page and "ผลการตรวจสอบอาการจริง" in page and 'id="price-data"' in page
    assert f'name="fault_ids" value="{base["screen"]}"' in page and 'id="fault-locked"' in page
    assert 'class="step-no' not in page  # ไม่มีเลขนำหน้าหัวข้อ
    assert "R002" not in page and page.count('data-preview="photo-prev"') == 3  # หน้ารับเครื่องไม่แสดงรหัสอ้างอิง
    assert 'style="' not in page and "<script>" not in page
    r = _submit(client, {
        "customer_id": base["louin"], "qc_id": base["qc"], "model_id": base["m15"], "capacity": "128GB",
        "color": "Pink", "serial_number": "fpqq796t1g", "imei1": "352748300326061", "model_number": "MU163TH/A",
        "battery_health": "87%",
        "fault_ids": [str(base["screen"]), str(base["battery"]), str(base["screen"])], "then": "next"},
        {"sticker_photos": [(io.BytesIO(_png()), "sticker.png")], "photos": [(io.BytesIO(_png()), "front.png")],
         "ref_photos": [(io.BytesIO(_png()), "slip.png")]})
    assert r.status_code == 302, r.get_data(as_text=True)[:800]
    assert f"customer_id={base['louin']}" in r.headers["Location"]  # รับเครื่องต่อ: จำบริษัท + QC
    assert f"qc_id={base['qc']}" in r.headers["Location"]
    with app.app_context():
        rep = db.session.execute(select(Repair)).unique().scalar_one()
        assert rep.problem_description == "เปลี่ยนหน้าจอ, เปลี่ยนแบตเตอรี่"
        assert [(i.description, str(i.price)) for i in rep.items] == [("เปลี่ยนหน้าจอ", "2600.00"),
                                                                     ("เปลี่ยนแบตเตอรี่", "1000.00")]
        assert str(rep.estimated_price) == "3600.00"
        assert rep.battery_health == 87
        assert rep.qc.name == "พี่โป้ง" and rep.repair_shop.name == "YB"
        dev = db.session.get(Device, rep.device_id)
        assert dev.customer_id == base["louin"] and dev.model_number == "MU163TH/A" and dev.serial_number == "fpqq796t1g"
        kinds = sorted(a.kind for a in db.session.execute(select(RepairAttachment)).scalars())
        assert kinds == ["PHOTO", "REF", "STICKER"]
    # หน้ารับเครื่องต่อ แสดงงานที่รับวันนี้
    assert "รับจากบริษัทนี้วันนี้" in client.get(r.headers["Location"]).get_data(as_text=True)


def test_lookup_and_auto_match_existing_device(app, client, base):
    with app.app_context():
        d = ds.create_device(base["louin"], DeviceData(brand_id=base["brand"], model_id=base["m15"],
                                                       serial_number="C2RL7N2X32", imei1="490154203237518"), base["user"])
        device_id = d.id
    login(client, "root")
    for q in ("C2RL7N2X32", "c2rl-7n2x32", "490154203237518"):
        items = client.get(f"/repairs/api/lookup?q={q}").get_json()["items"]
        assert [i["id"] for i in items] == [device_id], q
    assert client.get("/repairs/api/lookup?q=3237").get_json()["items"] == []
    # ไม่ได้กดค้นหา แต่กรอก SN ตรงกับเครื่องเดิม → ใช้เครื่องเดิม ไม่สร้างซ้ำ
    r = _submit(client, {"customer_id": base["louin"], "model_id": base["m15"], "serial_number": "C2RL7N2X32",
                         "imei1": "490154203237518", "problem_description": "จอเบิร์น", "then": "view"})
    assert r.status_code == 302, r.get_data(as_text=True)[:800]
    with app.app_context():
        assert db.session.execute(select(Device)).unique().scalars().all().__len__() == 1


def test_device_of_other_company_needs_confirmation_then_moves(app, client, base):
    with app.app_context():
        d = ds.create_device(base["incover"], DeviceData(brand_id=base["brand"], model_id=base["m15"],
                                                         serial_number="L9V04XC30W"), base["user"])
        device_id = d.id
    login(client, "root")
    data = {"customer_id": base["louin"], "device_id": device_id, "model_id": base["m15"],
            "serial_number": "L9V04XC30W", "problem_description": "แบตเสื่อม", "then": "view"}
    r = _submit(client, data)
    assert r.status_code == 409 and "Incover" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(Repair)).first() is None
    r = _submit(client, {**data, "ack": f"owner:{device_id}"})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Device, device_id).customer_id == base["louin"]


def test_validation_errors_keep_input(client, base):
    login(client, "root")
    r = _submit(client, {"customer_id": "", "model_id": base["m15"], "problem_description": "x", "color": "Blue"})
    assert r.status_code == 400 and "กรุณาเลือกบริษัท" in r.get_data(as_text=True)
    assert 'value="Blue"' in r.get_data(as_text=True)
    r = _submit(client, {"customer_id": base["louin"], "model_id": base["m15"], "problem_description": "x",
                         "battery_health": "150"})
    assert r.status_code == 400 and "SOH" in r.get_data(as_text=True)
    r = _submit(client, {"customer_id": base["louin"], "problem_description": "x"})
    assert r.status_code == 400 and "รุ่น" in r.get_data(as_text=True)


def test_condition_master_list(client, super_admin):
    login(client, "root")
    html = client.get("/master-data/condition").get_data(as_text=True)
    assert "ติด iCloud" in html


def test_companies_page_quick_add_without_phone(app, client, super_admin):
    login(client, "root")
    page = client.get("/companies").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    r = client.post("/companies", data={"csrf_token": token, "full_name": "คนจีน LOUIN", "phone": ""})
    assert r.status_code == 302
    html = client.get("/companies").get_data(as_text=True)
    assert "คนจีน LOUIN" in html and 'style="' not in html
    # ชื่อซ้ำ → เตือนให้ยืนยัน
    r = client.post("/companies", data={"csrf_token": token, "full_name": "คนจีน LOUIN"})
    assert r.status_code == 409
    # ปรากฏในช่องบริษัทของหน้ารับเครื่อง
    assert "คนจีน LOUIN" in client.get("/repairs/new").get_data(as_text=True)
    # บุคคลธรรมดายังต้องมีเบอร์
    with app.app_context():
        with pytest.raises(Exception):
            cs.create_customer(CustomerData(full_name="นาย ก", phone=""), super_admin)


def test_qc_list_menu_and_edit_keeps_intake_fields(app, client, base):
    login(client, "root")
    assert "พี่โป้ง" in client.get("/master-data/qc").get_data(as_text=True)
    nav = client.get("/").get_data(as_text=True)
    assert 'href="/companies"' in nav and 'href="/master-data/qc"' in nav
    r = _submit(client, {"customer_id": base["louin"], "qc_id": base["qc"], "model_id": base["m15"],
                         "serial_number": "SNKEEP01", "battery_health": "90", "conditions": ["ติด iCloud"],
                         "problem_description": "x", "then": "view"})
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page).group(1)
    data = {"csrf_token": token, "version": "1", "problem_description": "y", "qc_id": str(base["qc"]),
            "battery_health": "90", "conditions": ["ติด iCloud"]}
    assert client.post(f"/repairs/{rid}/edit", data=data).status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, rid)
        assert rep.battery_health == 90 and rep.conditions == ["ติด iCloud"] and rep.qc_id == base["qc"]
    html = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "พี่โป้ง" in html and "SOH" in html


def test_condition_price_link_page(app, client, base):
    login(client, "root")
    html = client.get("/master-data/condition").get_data(as_text=True)
    assert "ราคาตาม" in html and "เปลี่ยนหน้าจอ" in html and 'style="' not in html
    with app.app_context():
        from app.modules.master_data.models import ConditionCheck
        icloud = db.session.execute(select(ConditionCheck).where(ConditionCheck.name == "ติด iCloud")).scalar_one()
        assert icloud.fault_type_id is None
        cid = icloud.id
    page = client.get("/master-data/condition").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    r = client.post(f"/master-data/condition/{cid}/fault", data={"csrf_token": token, "fault_type_id": base["battery"]})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(ConditionCheck, cid).fault_type_id == base["battery"]
    assert "เพิ่มหลายเครื่อง" in client.get("/repairs/new").get_data(as_text=True)
    assert client.get("/repairs/import").status_code == 200


def test_price_list_pricer_adds_item_with_code_and_prices(app, client, base, staff, pricer):
    other = app.test_client()  # QC ไม่เห็นเมนูใบราคา (คนละ client — logout เป็น POST)
    login(other, "staff1")
    assert 'href="/master-data/price-list"' not in other.get("/").get_data(as_text=True)
    login(client, "pricer1")
    nav = client.get("/").get_data(as_text=True)
    assert 'href="/master-data/price-list"' in nav
    page = client.get("/master-data/price-list").get_data(as_text=True)
    # รหัสอ้างอิงใช้หลังบ้านเท่านั้น ไม่แสดงให้ผู้ใช้เห็น
    assert "R002" not in page and "เปลี่ยนหน้าจอ" in page and "2,600" in page and 'style="' not in page
    assert "R002" not in client.get(f"/master-data/price-list/{base['screen']}").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    # เพิ่มรายการ: รหัสอัตโนมัติ → ไปหน้าใส่ราคาของรายการนั้น
    r = client.post("/master-data/price-list/items", data={"csrf_token": token, "name": "เปลี่ยนลำโพงล่าง"})
    assert r.status_code == 302 and "/master-data/price-list/" in r.headers["Location"]
    client.post("/master-data/price-list/items", data={"csrf_token": token, "name": "เปลี่ยนเลนส์", "code": "cam-01"})
    client.post("/master-data/price-list/items", data={"csrf_token": token, "name": "อื่น", "code": "CAM-01"})
    with app.app_context():
        new = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนลำโพงล่าง")).scalar_one()
        assert new.code.startswith("R") and new.code > "R018"
        assert db.session.execute(select(FaultType.name).where(FaultType.code == "CAM-01")).scalar_one() == "เปลี่ยนเลนส์"
        assert not db.session.execute(select(FaultType).where(FaultType.name == "อื่น")).first()
        new_id = new.id
    url = f"/master-data/price-list/{new_id}"
    co = base["louin"]
    assert client.post(url, data={"csrf_token": token, "customer_id": co,
                                  f"price_{base['m15']}": "450"}).status_code == 302
    bad = client.post(url, data={"csrf_token": token, "customer_id": co, f"price_{base['m15']}": "abc"})
    assert "ราคาต้องเป็นตัวเลข" in bad.get_data(as_text=True)
    with app.app_context():
        assert ms.price_map(base["m15"], co)[new_id] == "450.00"
        assert new_id not in ms.price_map(base["m15"], base["incover"])  # ราคาแยกบริษัท
    # ลบราคา → หายจากใบราคา และมีประวัติว่าใครลบ
    r = client.post(f"{url}/delete", data={"csrf_token": token, "customer_id": co, "model_id": base["m15"]})
    assert r.status_code == 302
    with app.app_context():
        assert new_id not in ms.price_map(base["m15"], co)
    html = client.get(f"{url}?customer_id={co}").get_data(as_text=True)
    assert "ประวัติการแก้ / ลบราคา" in html and "ลบ ·" in html and "450" in html and "LOUIN" in html
    # ลบทุกรุ่นของรายการ (เฉพาะบริษัทนี้)
    client.post(f"/master-data/price-list/{base['screen']}/delete",
                data={"csrf_token": token, "customer_id": co, "all": "1"})
    with app.app_context():
        assert base["screen"] not in ms.price_map(base["m15"], co)
        assert base["screen"] in ms.price_map(base["m15"], base["incover"])
    assert client.get("/master-data/price-list/999999").status_code == 404
    # รายการใหม่ขึ้นในหน้ารับเครื่อง ให้ติ๊กได้
    assert f'name="fault_ids" value="{new_id}"' in other.get("/repairs/new").get_data(as_text=True)  # QC ติ๊กได้


def test_photo_search_finds_repair_from_sticker(app, client, base, staff, monkeypatch):
    from app.services import ocr
    login(client, "root")
    r = _submit(client, {"customer_id": base["louin"], "model_id": base["m15"], "serial_number": "FPQQ796T1G",
                         "imei1": "352748300326061", "problem_description": "x", "then": "view"})
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    client.post("/logout", data={"csrf_token": _token(client)})
    login(client, "staff1")  # คนรับงาน/QC ใช้ค้นหาด้วยรูปได้
    page = client.get("/repairs").get_data(as_text=True)
    assert 'id="photo-search-input"' in page and "photo_search.js" in page
    token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)

    def search(text):
        monkeypatch.setattr(ocr, "read_text", lambda raw: text)
        return client.post("/repairs/api/photo-search", data={"file": (io.BytesIO(_png()), "s.png")},
                           headers={"X-CSRFToken": token}, content_type="multipart/form-data").get_json()

    found = search("iPhone 15 Plus\nSerial No. FPQQ796T 1G")
    assert found["found"] and found["url"] == f"/repairs/{rid}"
    assert search("IMEI 352748300326061")["url"] == f"/repairs/{rid}"
    missing = search("SN: ZZZZ12345678")
    assert not missing["found"] and missing["read"] == ["ZZZZ12345678"] and "q=ZZZZ12345678" in missing["url"]
    assert search("hello")["read"] == []


def test_intake_without_photos_or_videos(app, client, base):
    """รูป / วิดีโอตอนรับเครื่องไม่บังคับ — ไม่แนบเลย หรือแนบแค่รูปก็บันทึกได้"""
    login(client, "root")
    page = client.get("/repairs/new").get_data(as_text=True)
    assert "data-require-media" not in page.split('id="intake-form"')[1].split(">")[0]
    payload = {"csrf_token": _token(client), "customer_id": base["louin"], "model_id": base["m15"],
               "serial_number": "NOMEDIA0001", "fault_ids": [str(base["screen"])], "then": "view"}
    r = client.post("/repairs/new", data=payload, content_type="multipart/form-data")
    assert r.status_code == 302, r.get_data(as_text=True)[:800]
    with app.app_context():
        rep = db.session.execute(select(Repair)).unique().scalar_one()
        assert not db.session.execute(select(RepairAttachment).where(RepairAttachment.repair_id == rep.id)).first()
