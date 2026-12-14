import re

import pytest

from app.core.warnings import NeedsConfirmation
from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.models import Customer
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.models import Device, DeviceIdentifier
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel
from tests.conftest import login, post

GOOD_IMEI = "490154203237518"


def _apple(app):
    with app.app_context():
        brand = db.session.query(Brand).filter_by(name="Apple").one()
        model = db.session.query(DeviceModel).filter_by(brand_id=brand.id, name="iPhone 15 Plus").one()
        return brand.id, model.id


# ---------------- services ----------------

def test_customer_code_sequence_and_audit(ctx, super_admin):
    a = cs.create_customer(CustomerData(full_name="สมชาย ใจดี", phone="081-111-1111"), super_admin)
    b = cs.create_customer(CustomerData(full_name="สมหญิง", phone="0822222222"), super_admin)
    assert re.fullmatch(r"C\d{2}-00001", a.customer_code)
    assert b.customer_code.endswith("-00002")
    assert a.phone_normalized == "0811111111"


def test_duplicate_phone_requires_confirmation(ctx, super_admin):
    first = cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin)
    with pytest.raises(NeedsConfirmation) as exc:
        cs.create_customer(CustomerData(full_name="B", phone="+66 81 111 1111"), super_admin)
    keys = {w.key for w in exc.value.warnings}
    assert keys == {f"dup:{first.id}"}
    second = cs.create_customer(CustomerData(full_name="B", phone="0811111111"), super_admin, acked=keys)
    assert second.id != first.id
    assert db.session.query(Customer).count() == 2


def test_alt_phone_also_checked_and_new_warning_needs_new_ack(ctx, super_admin):
    a = cs.create_customer(CustomerData(full_name="A", phone="0811111111", alt_phone="0899999999"), super_admin)
    b = cs.create_customer(CustomerData(full_name="B", phone="0822222222"), super_admin)
    with pytest.raises(NeedsConfirmation):
        cs.update_customer(b.id, CustomerData(full_name="B", phone="0899999999"), super_admin)
    # ยืนยันคำเตือนอื่นไม่ได้แทน
    with pytest.raises(NeedsConfirmation):
        cs.update_customer(b.id, CustomerData(full_name="B", phone="0899999999"), super_admin, acked={"dup:999"})
    cs.update_customer(b.id, CustomerData(full_name="B", phone="0899999999"), super_admin, acked={f"dup:{a.id}"})


def test_update_without_phone_change_skips_duplicate_check(ctx, super_admin):
    cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin)
    b = cs.create_customer(CustomerData(full_name="B", phone="0811111111"), super_admin,
                           acked={f"dup:{db.session.query(Customer).first().id}"})
    updated = cs.update_customer(b.id, CustomerData(full_name="B ใหม่", phone="081-111-1111"), super_admin)
    assert updated.full_name == "B ใหม่"


def test_customer_validation(ctx, super_admin):
    from app.core.exceptions import ValidationError
    with pytest.raises(ValidationError):
        cs.create_customer(CustomerData(full_name="  ", phone="0811111111"), super_admin)
    with pytest.raises(ValidationError):
        cs.create_customer(CustomerData(full_name="A", phone="12"), super_admin)
    with pytest.raises(ValidationError):
        cs.create_customer(CustomerData(full_name="A", phone="0811111111", tax_id="123"), super_admin)
    c = cs.create_customer(CustomerData(full_name="A", phone="0811111111", branch_code="00000"), super_admin)
    assert c.branch_code is None  # บุคคลธรรมดาไม่มีสาขา


def test_search_by_phone_name_code(ctx, super_admin):
    c = cs.create_customer(CustomerData(full_name="สมชาย ใจดี", phone="081-234-5678"), super_admin)
    for q in ("5678", "081 234", "สมชาย", c.customer_code):
        assert c in db.session.execute(cs.search_stmt(q)).scalars().all(), q
    assert not db.session.execute(cs.search_stmt("%")).scalars().all()


def test_device_imei_warnings_and_identifiers(app, ctx, super_admin):
    brand_id, model_id = _apple(app)
    owner = cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin)
    d = ds.create_device(owner.id, DeviceData(brand_id=brand_id, model_id=model_id, imei1=GOOD_IMEI,
                                              serial_number="f2l-xk123", tag_code="CNE 0001"), super_admin)
    idents = {(i.id_type, i.value_normalized) for i in db.session.query(DeviceIdentifier).filter_by(device_id=d.id)}
    assert idents == {("IMEI", GOOD_IMEI), ("SERIAL", "F2LXK123"), ("TAG", "CNE0001")}

    # IMEI ซ้ำ → ต้องยืนยัน
    with pytest.raises(NeedsConfirmation) as exc:
        ds.create_device(owner.id, DeviceData(brand_id=brand_id, model_id=model_id, imei1=GOOD_IMEI), super_admin)
    ds.create_device(owner.id, DeviceData(brand_id=brand_id, model_id=model_id, imei1=GOOD_IMEI), super_admin,
                     acked={w.key for w in exc.value.warnings})

    # IMEI เลขท้ายผิด → ต้องยืนยัน
    with pytest.raises(NeedsConfirmation):
        ds.create_device(owner.id, DeviceData(brand_id=brand_id, model_id=model_id, imei1="490154203237519"),
                         super_admin)

    # ค้นด้วยเลขสติกเกอร์ / serial บางส่วน
    for q in ("CNE0001", "cne 0001", "XK123", "3237518"):
        assert d in db.session.execute(ds.search_stmt(q)).unique().scalars().all(), q


def test_device_update_syncs_identifiers_and_model_must_match_brand(app, ctx, super_admin):
    from app.core.exceptions import ValidationError
    brand_id, model_id = _apple(app)
    other = ms.create_brand("Samsung")
    owner = cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin)
    d = ds.create_device(owner.id, DeviceData(brand_id=brand_id, model_id=model_id, imei1=GOOD_IMEI), super_admin)
    with pytest.raises(ValidationError):
        ds.update_device(d.id, DeviceData(brand_id=other.id, model_id=model_id), super_admin)
    ds.update_device(d.id, DeviceData(brand_id=other.id, model_text="Galaxy S24", serial_number="R5CX1"), super_admin)
    idents = {(i.id_type, i.value_normalized) for i in db.session.query(DeviceIdentifier).filter_by(device_id=d.id)}
    assert idents == {("SERIAL", "R5CX1")}


def test_transfer_device(app, ctx, super_admin):
    from app.core.exceptions import ValidationError
    brand_id, model_id = _apple(app)
    a = cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin)
    b = cs.create_customer(CustomerData(full_name="B", phone="0822222222"), super_admin)
    d = ds.create_device(a.id, DeviceData(brand_id=brand_id, model_id=model_id), super_admin)
    ds.transfer(d.id, b.id, super_admin)
    assert db.session.get(Device, d.id).customer_id == b.id
    with pytest.raises(ValidationError):
        ds.transfer(d.id, b.id, super_admin)
    cs.set_active(a.id, False, super_admin)
    with pytest.raises(ValidationError):
        ds.transfer(d.id, a.id, super_admin)


def test_master_data_unique_and_seed_idempotent(ctx, super_admin):
    from app.core.exceptions import DuplicateError
    assert ms.seed_defaults() == 0
    assert db.session.query(DeviceModel).count() == 24
    with pytest.raises(DuplicateError):
        ms.create_brand("Apple")


# ---------------- routes / permissions ----------------

def test_customer_create_flow_with_duplicate_confirmation(client, super_admin):
    login(client, "root")
    data = {"customer_type": "INDIVIDUAL", "full_name": "สมชาย", "phone": "0811111111"}
    r = post(client, "/customers/new", data, token_page="/customers/new")
    assert r.status_code == 302
    r = post(client, "/customers/new", dict(data, full_name="สมชาย 2"), token_page="/customers/new")
    assert r.status_code == 409
    html = r.get_data(as_text=True)
    assert "ตรวจสอบแล้ว ยืนยันบันทึกข้อมูลนี้" in html
    ack = re.search(r'name="ack" id="ack" value="([^"]+)"', html).group(1)
    r = post(client, "/customers/new", dict(data, full_name="สมชาย 2", ack=ack), token_page="/customers/new")
    assert r.status_code == 302


def test_device_pages_and_transfer_route(app, client, super_admin):
    brand_id, model_id = _apple(app)
    login(client, "root")
    with app.app_context():
        a = cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin).id
        b = cs.create_customer(CustomerData(full_name="B", phone="0822222222"), super_admin).id
    r = post(client, f"/customers/{a}/devices/new",
             {"brand_id": brand_id, "model_id": model_id, "imei1": GOOD_IMEI}, token_page="/customers")
    assert r.status_code == 302
    device_url = r.headers["Location"]
    assert client.get(device_url).status_code == 200
    assert client.get(f"/customers/{a}").status_code == 200
    assert client.get("/devices?q=3237518").get_data(as_text=True).count("iPhone 15 Plus") >= 1
    r = post(client, device_url + "/transfer", {"customer_id": b}, token_page="/customers")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.query(Device).one().customer_id == b


def test_staff_permissions(client, staff, super_admin, app):
    with app.app_context():
        cid = cs.create_customer(CustomerData(full_name="A", phone="0811111111"), super_admin).id
    login(client, "staff1")
    assert client.get("/customers").status_code == 200
    assert client.get(f"/customers/{cid}/edit").status_code == 200
    assert client.get("/master-data").status_code == 200  # ดูข้อมูลรุ่นเครื่องได้ (แก้ไม่ได้)
    assert client.get("/master-data/statuses").status_code == 200
    r = post(client, f"/customers/{cid}/active", {"active": "0"}, token_page="/customers")
    assert r.status_code == 302  # STAFF มีสิทธิ์ edit ลูกค้า


def test_api_search_requires_login_and_returns_json(client, super_admin, app):
    r = client.get("/api/customers/search?q=สม")
    assert r.status_code == 401 and r.is_json
    with app.app_context():
        cs.create_customer(CustomerData(full_name="สมชาย", phone="0811111111"), super_admin)
    login(client, "root")
    items = client.get("/api/customers/search?q=สมชาย").get_json()["items"]
    assert items and items[0]["name"] == "สมชาย"


def test_master_data_routes(client, super_admin, app):
    login(client, "root")
    r = post(client, "/master-data/brands", {"name": "Samsung"}, token_page="/master-data")
    assert r.status_code == 302
    with app.app_context():
        bid = db.session.query(Brand).filter_by(name="Samsung").one().id
    post(client, f"/master-data/brands/{bid}/models", {"name": "Galaxy S24"}, token_page="/master-data")
    assert "Galaxy S24" in client.get(f"/master-data?brand_id={bid}").get_data(as_text=True)
