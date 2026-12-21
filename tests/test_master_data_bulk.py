"""ข้อมูลหลัก: เปิดมาดูอย่างเดียว → ดินสอ (?edit=1) → แก้หลายแถว → บันทึกทีเดียว (ผิดแถวเดียว = ไม่บันทึกเลย)"""
from __future__ import annotations

from sqlalchemy import select

from app.extensions import db
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel, RepairShop, RepairStatus
from tests.conftest import login, post


def _shops(app, *names):
    with app.app_context():
        return [ms.create_named("shop", n).id for n in names]


def test_view_first_then_pencil(app, client, super_admin):
    a, = _shops(app, "ร้านหนึ่ง")
    login(client, "root")
    page = client.get("/master-data/shop").get_data(as_text=True)
    assert "ร้านหนึ่ง" in page and f'name="name_{a}"' not in page and "edit=1" in page and 'style="' not in page
    page = client.get("/master-data/shop?edit=1").get_data(as_text=True)
    assert f'name="name_{a}"' in page and f'name="active_{a}"' in page and 'action="/master-data/shop/save?edit=1"' in page
    assert "js/md_edit.js" in page and "บันทึกทั้งหมด" in page
    r = client.get("/master-data/shop/save?page=1")  # ลิงก์ในหน้าที่บันทึกไม่ผ่าน → กลับหน้าแก้ไข
    assert r.status_code == 302 and "/master-data/shop?" in r.location and "edit=1" in r.location


def test_save_many_rows_at_once(app, client, super_admin):
    a, b, c = _shops(app, "ร้าน A", "ร้าน B", "ร้าน C")
    login(client, "root")
    r = post(client, "/master-data/shop/save?edit=1", {f"name_{a}": "ร้าน A ใหม่", f"active_{a}": "1",
                                                       f"name_{b}": "ร้าน B", f"active_{b}": "0"},
             token_page="/master-data/shop?edit=1")
    assert r.status_code == 302 and r.location.endswith("/master-data/shop")
    with app.app_context():
        got = {s.id: (s.name, s.is_active) for s in db.session.execute(select(RepairShop)).scalars()}
    assert got[a] == ("ร้าน A ใหม่", True) and got[b] == ("ร้าน B", False) and got[c] == ("ร้าน C", True)
    # ชื่อซ้ำแถวเดียว → ไม่บันทึกแถวอื่นด้วย และคงค่าที่พิมพ์ไว้
    r = post(client, "/master-data/shop/save?edit=1", {f"name_{c}": "ร้าน C แก้", f"active_{c}": "1",
                                                       f"name_{b}": "ร้าน A ใหม่", f"active_{b}": "0"},
             token_page="/master-data/shop?edit=1")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and 'value="ร้าน C แก้"' in page and "มีร้านซ่อมชื่อนี้อยู่แล้ว" in page
    with app.app_context():
        assert db.session.get(RepairShop, c).name == "ร้าน C"
    client.post("/master-data/shop/save", data={f"name_{c}": "x"})  # ไม่มี CSRF
    with app.app_context():
        assert db.session.get(RepairShop, c).name == "ร้าน C"


def test_brand_and_models_saved_together(app, client, super_admin):
    with app.app_context():
        apple = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one().id
        m = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 12 mini")).scalar_one().id
    login(client, "root")
    url = f"/master-data/save?brand_id={apple}&edit=1"
    r = post(client, url, {f"b_name_{apple}": "Apple Inc", f"b_active_{apple}": "1",
                           f"name_{m}": "iPhone 12 mini", f"active_{m}": "0"}, token_page="/master-data?edit=1")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Brand, apple).name == "Apple Inc" and db.session.get(DeviceModel, m).is_active is False
    page = client.get(f"/master-data?brand_id={apple}").get_data(as_text=True)
    assert "Apple Inc" in page and 'name="b_name_' not in page


def test_statuses_turn_on_before_off(app, client, super_admin):
    login(client, "root")
    with app.app_context():
        by = {s.code: s for s in db.session.execute(select(RepairStatus)).scalars()}
        passed, failed = by["CLOSED_PASS"].id, by["CLOSED_FAIL"].id
        ms.set_status_active(failed, False, super_admin)
    # ปิด "ซ่อมสำเร็จ" + เปิด "ซ่อมไม่สำเร็จ" พร้อมกัน — ต้องเปิดก่อนปิด จึงยังมีสถานะปิดงานเหลือ
    r = post(client, "/master-data/statuses/save?edit=1", {f"active_{passed}": "0", f"active_{failed}": "1"},
             token_page="/master-data/statuses?edit=1")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(RepairStatus, passed).is_active is False and db.session.get(RepairStatus, failed).is_active


def test_condition_price_link_in_bulk(app, client, super_admin):
    with app.app_context():
        cond = ms.named_list("condition")[0]
        fault = ms.named_list("fault", active_only=True)[0]
        cid, fid, name = cond.id, fault.id, cond.name
    login(client, "root")
    r = post(client, "/master-data/condition/save?edit=1", {f"name_{cid}": name, f"active_{cid}": "1", f"fault_{cid}": str(fid)},
             token_page="/master-data/condition?edit=1")
    assert r.status_code == 302
    with app.app_context():
        assert ms.named_list("condition")[0].fault_type_id == fid


def test_no_edit_right_means_view_only(app, client, make_user, super_admin):
    """บทบาทช่าง (แม่แบบ TECHNICIAN) ดูข้อมูลหลักได้แต่แก้ไม่ได้"""
    from app.modules.users.models import User
    from app.modules.rbac import services as rbac
    with app.app_context():
        code = rbac.create_role(rbac.RoleData(name="ช่างทดสอบ", code="TECHNICIAN", template="TECHNICIAN"),
                                db.session.get(User, super_admin)).code
    make_user("viewer", code)
    a, = _shops(app, "ร้านดู")
    login(client, "viewer")
    page = client.get("/master-data/shop?edit=1")
    if page.status_code == 403:  # บางบทบาทไม่เห็นข้อมูลหลักเลย
        return
    html = page.get_data(as_text=True)
    assert f'name="name_{a}"' not in html and "bi-pencil" not in html
    assert post(client, "/master-data/shop/save", {f"name_{a}": "x"}, token_page="/master-data/shop").status_code == 403
