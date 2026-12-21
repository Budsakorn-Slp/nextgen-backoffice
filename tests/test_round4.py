"""รอบ 4: ใบราคาแยกบริษัท · สิทธิ์ดูราคา · ปิดงานไม่บังคับรูป · ปิดหลายงานจากรายการ · วันที่บันทึก / แก้ไขล่าสุด"""
from __future__ import annotations

import gzip
import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel, FaultType, ModelFaultPrice, RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair
from app.modules.repairs.services import RepairData
from tests.conftest import login, make_closer, post

IMEIS = ["490154203237518", "352748300326061", "350000000000014"]


@pytest.fixture
def two(app, super_admin, staff):
    """2 บริษัท ราคาเปลี่ยนจอ iPhone 15 Plus ต่างกัน + งานเปิดอยู่ 3 งาน (2 งานของ A, 1 งานของ B)"""
    with app.app_context():
        apple = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        screen = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนหน้าจอ")).scalar_one()
        a = cs.create_customer(CustomerData(full_name="Alpha Co", customer_type="CORPORATE", phone="021111111"),
                               super_admin)
        b = cs.create_customer(CustomerData(full_name="Beta Co", customer_type="CORPORATE", phone="022222222"),
                               super_admin)
        ms.save_prices(screen.id, {m15.id: "2600"}, super_admin, a.id)
        ms.save_prices(screen.id, {m15.id: "3100"}, super_admin, b.id)
        jobs = []
        for co, imei in ((a, IMEIS[0]), (a, IMEIS[1]), (b, IMEIS[2])):
            d = ds.create_device(co.id, DeviceData(brand_id=apple.id, model_id=m15.id, imei1=imei), super_admin)
            jobs.append(rs.create_repair(co.id, d.id, RepairData(problem_description="จอแตก"), super_admin).id)
        return {"a": a.id, "b": b.id, "m15": m15.id, "brand": apple.id, "screen": screen.id, "jobs": jobs,
                "user": super_admin}


def _closed_status(code="CLOSED_PASS"):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


# ================================================================ ใบราคาแยกบริษัท
def test_prices_are_per_company(app, two):
    with app.app_context():
        assert ms.price_map(two["m15"], two["a"])[two["screen"]] == "2600.00"
        assert ms.price_map(two["m15"], two["b"])[two["screen"]] == "3100.00"
        assert ms.price_matrix_all()[two["b"]][two["m15"]][two["screen"]] == "3100"
        assert ms.price_matrix(two["a"])[two["m15"]][two["screen"]] == "2600"
        assert ms.price_map(two["m15"], None) == {}


def test_intake_uses_selected_company_price(app, client, two):
    login(client, "root")
    page = client.get("/repairs/new").get_data(as_text=True)
    assert '"3100"' in page and '"2600"' in page  # ราคาทุกบริษัทในหน้า (JS เลือกตามบริษัท)
    r = post(client, "/repairs/new", {"customer_id": two["b"], "brand_id": two["brand"], "model_id": two["m15"],
                                      "serial_number": "BETASN0001", "fault_ids": [str(two["screen"])],
                                      "then": "view"}, token_page="/repairs/new")
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    with app.app_context():
        rep = db.session.get(Repair, int(r.headers["Location"].rsplit("/", 1)[1]))
        assert rep.items[0].price == Decimal("3100.00") and rep.estimated_price == Decimal("3100.00")


def test_copy_prices_between_companies(app, client, two):
    login(client, "root")
    r = post(client, "/master-data/price-list/copy", {"customer_id": two["b"], "from_customer_id": two["a"]},
             token_page="/master-data/price-list")
    assert r.status_code == 302
    with app.app_context():
        assert ms.price_map(two["m15"], two["b"])[two["screen"]] == "2600.00"
    page = client.get(f"/master-data/price-list?customer_id={two['b']}").get_data(as_text=True)
    assert "ใบราคาของ" in page and "Beta Co" in page and "2,600" in page
    with app.app_context():
        with pytest.raises(Exception, match="ไม่ใช่บริษัทนี้"):
            ms.copy_prices(two["a"], two["a"], None)


def test_edit_many_prices_in_the_table(app, client, two, staff):
    login(client, "root")
    url = "/master-data/price-list"
    with app.app_context():
        battery = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนแบตเตอรี่")).scalar_one().id
    screen, m15 = f"p_{two['screen']}_{two['m15']}", two["m15"]
    page = client.get(f"{url}?customer_id={two['a']}").get_data(as_text=True)  # เปิดมา = ดูอย่างเดียว ต้องกดดินสอก่อน
    assert f'name="{screen}"' not in page and "edit=1" in page and "bi-pencil" in page
    page = client.get(f"{url}?customer_id={two['a']}&edit=1").get_data(as_text=True)
    assert f'name="{screen}"' in page and 'value="2,600"' in page
    base = {"customer_id": two["a"], "brand_id": two["brand"]}
    r = post(client, url, {**base, screen: "2,700", f"p_{battery}_{m15}": "950.50"}, token_page=url)
    assert r.status_code == 302
    with app.app_context():
        assert ms.price_map(m15, two["a"]) == {two["screen"]: "2700.00", battery: "950.50"}
        assert ms.price_map(m15, two["b"]) == {two["screen"]: "3100.00"}
    # ช่องเดียวผิด = ไม่บันทึกเลย และคงค่าที่พิมพ์ไว้
    r = post(client, url, {**base, screen: "1111", f"p_{battery}_{m15}": "abc"}, token_page=url)
    assert r.status_code == 200 and 'value="1111"' in r.get_data(as_text=True)
    # บริษัทไม่มีจริง = ไม่บันทึกลงบริษัทอื่น
    post(client, url, {**base, "customer_id": 999999, screen: "1"}, token_page=url)
    post(client, url, {**base, f"p_{battery}_{m15}": ""}, token_page=url)  # ช่องว่าง = ลบราคา
    with app.app_context():
        assert ms.price_map(m15, two["a"]) == {two["screen"]: "2700.00"}
        assert ms.price_map(m15, two["b"]) == {two["screen"]: "3100.00"}


def test_price_table_is_read_only_without_edit_right(app, client, two, make_user):
    from tests.test_core_cases import _role
    with app.app_context():
        _role("PRICEVIEW", ("price_list", "view"))
    make_user("viewer1", "PRICEVIEW")
    login(client, "viewer1")
    url = "/master-data/price-list"
    assert "pm-input" not in client.get(url).get_data(as_text=True)
    r = post(client, url, {"customer_id": two["a"], f"p_{two['screen']}_{two['m15']}": "1"}, token_page=url)
    assert r.status_code in (400, 403)
    with app.app_context():
        assert ms.price_map(two["m15"], two["a"])[two["screen"]] == "2600.00"


def test_new_company_starts_with_default_prices(app, client, two):
    """บริษัทใหม่ได้ราคาจากใบราคาเดิมทันที แก้แล้วไม่กระทบใบเดิม และไม่บอกว่ามาจากบริษัทไหน"""
    from app.modules.audit.models import AuditLog
    with app.app_context():
        new = cs.create_customer(CustomerData(full_name="Gamma Co", customer_type="CORPORATE", phone=""), two["user"]).id
        assert ms.price_map(two["m15"], new) == {two["screen"]: "2600.00"}
        log = db.session.execute(select(AuditLog).where(AuditLog.entity_type == "price_list",
                                                        AuditLog.entity_id == str(new))).scalar_one()
        assert "Alpha" not in log.summary and log.after_data == {"prices": 1}
        ms.save_prices(two["screen"], {two["m15"]: "2900"}, two["user"], new)
        assert ms.price_map(two["m15"], two["a"])[two["screen"]] == "2600.00"
        assert ms.fill_default_prices(new, two["user"]) == 0  # มีราคาแล้ว ไม่ทับ
        person = cs.create_customer(CustomerData(full_name="คุณเอ", phone="0899999999"), two["user"])
        assert ms.price_map(two["m15"], person.id) == {}
        ms.delete_prices(two["screen"], None, two["user"], new)
    login(client, "root")
    page = client.get(f"/master-data/price-list?customer_id={new}").get_data(as_text=True)
    assert "/price-list/defaults" in page and "from_customer_id" not in page
    post(client, "/master-data/price-list/defaults", {"customer_id": new}, token_page="/master-data/price-list")
    page = client.get(f"/master-data/price-list?customer_id={new}").get_data(as_text=True)
    assert "2,600" in page and "/price-list/defaults" not in page


def test_restore_old_seed_copies_prices_to_every_company():
    """ไฟล์ข้อมูลตั้งต้นจากก่อนมีใบราคาแยกบริษัท → ราคาเดิมให้ทุกบริษัทในไฟล์"""
    from app.cli import _company_prices

    data = {"tables": {
        "customers": {"columns": ["id", "customer_type"], "rows": [[1, "CORPORATE"], [2, "INDIVIDUAL"], [3, "CORPORATE"]]},
        "model_fault_prices": {"columns": ["id", "model_id", "fault_type_id", "price"],
                               "rows": [[10, 5, 7, "2600.00"], [11, 5, 8, "1000.00"]]},
    }}
    _company_prices(data)
    t = data["tables"]["model_fault_prices"]
    assert t["columns"] == ["model_id", "fault_type_id", "price", "customer_id"]
    assert sorted(t["rows"]) == sorted([[5, 7, "2600.00", 1], [5, 8, "1000.00", 1],
                                        [5, 7, "2600.00", 3], [5, 8, "1000.00", 3]])
    _company_prices(data)  # รูปแบบใหม่แล้ว → ไม่แตะ
    assert len(t["rows"]) == 4


def test_restore_roundtrip_keeps_company_prices(app, two, tmp_path):
    runner = app.test_cli_runner()
    path = tmp_path / "seed.json.gz"
    assert runner.invoke(args=["data", "export", str(path)]).exit_code == 0
    with gzip.open(path, "rt", encoding="utf-8") as f:
        assert "customer_id" in json.load(f)["tables"]["model_fault_prices"]["columns"]


# ================================================================ สิทธิ์ดูราคา
def test_staff_ticks_faults_without_seeing_prices(app, client, two):
    login(client, "staff1")  # บทบาทคนรับงาน/QC — ไม่มีสิทธิ์ repairs.view_price
    page = client.get("/repairs/new").get_data(as_text=True)
    assert 'id="price-summary-card"' not in page and 'class="tile-price"' not in page
    assert '"3100"' not in page and "ราคาประเมิน (บาท)" not in page
    r = post(client, "/repairs/new", {"customer_id": two["a"], "brand_id": two["brand"], "model_id": two["m15"],
                                      "serial_number": "STAFFSN001", "fault_ids": [str(two["screen"])],
                                      "estimated_price": "1", "then": "view"}, token_page="/repairs/new")
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    rid = int(r.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        rep = db.session.get(Repair, rid)
        # ราคาที่ส่งมาเองถูกเมิน → ระบบคิดจากใบราคาของบริษัท
        assert rep.items[0].price == Decimal("2600.00") and rep.estimated_price == Decimal("2600.00")
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "ติ๊กอาการที่พบ" in detail and "2,600" not in detail and "ราคาประเมิน" not in detail
    assert "บันทึกอาการ" in detail
    # ติ๊กเพิ่มจากหน้างาน → ราคาประเมินคิดให้อัตโนมัติ (ไม่เห็นราคา)
    with app.app_context():
        battery = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนแบตเตอรี่")).scalar_one().id
        ms.save_prices(battery, {two["m15"]: "1000"}, None, two["a"])
        version = db.session.get(Repair, rid).version
    r = post(client, f"/repairs/{rid}/items", {"version": version, "fault_ids": [str(two["screen"]), str(battery)],
                                               "estimated_price": "5"}, token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Repair, rid).estimated_price == Decimal("3600.00")


def test_admin_sees_prices(client, two):
    login(client, "root")
    page = client.get("/repairs/new").get_data(as_text=True)
    assert 'id="price-summary-card"' in page and "ราคาประเมิน (บาท)" in page
    detail = client.get(f"/repairs/{two['jobs'][0]}").get_data(as_text=True)
    assert "ราคาประเมิน" in detail


def test_view_price_permission_in_catalog(app):
    from app.core.permissions_catalog import ACTION_LABELS, MODULES
    assert ACTION_LABELS["view_price"] == "ดูราคา" and "view_price" in MODULES["repairs"][1]


# ================================================================ ปิดงาน
def test_close_job_without_media(app, client, two):
    login(client, "staff1")
    rid = two["jobs"][0]
    with app.app_context():
        closed, version = _closed_status().id, db.session.get(Repair, rid).version
    html = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "data-require-media" not in html
    r = post(client, f"/repairs/{rid}/status", {"status_id": closed, "closer_id": make_closer(client.application), "version": version}, token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Repair, rid).is_closed and rs.media_count(rid, "CLOSE") == 0


def test_bulk_close_selected_jobs(app, client, two):
    login(client, "staff1")
    page = client.get("/repairs").get_data(as_text=True)
    assert 'id="bulk-close"' in page and 'name="repair_ids"' in page and "(3)" in page
    with app.app_context():
        closed = _closed_status().id
    j1, j2, j3 = two["jobs"]
    r = post(client, "/repairs/bulk-close?state=open", {"repair_ids": [str(j1), str(j2)], "status_id": closed, "closer_id": make_closer(client.application),
                                                        "note": "ส่งคืนทั้งล็อต"}, token_page="/repairs")
    assert r.status_code == 302 and "state=open" in r.headers["Location"]
    with app.app_context():
        assert db.session.get(Repair, j1).is_closed and db.session.get(Repair, j2).is_closed
        assert not db.session.get(Repair, j3).is_closed
        hist = rs.status_history(j1)
        assert hist[0].note == "ส่งคืนทั้งล็อต" or hist[-1].note == "ส่งคืนทั้งล็อต"
    # ส่งซ้ำ → งานที่ปิดแล้วถูกข้าม แจ้งเตือน
    post(client, "/repairs/bulk-close", {"repair_ids": [str(j1)], "status_id": closed, "closer_id": make_closer(client.application)}, token_page="/repairs")
    assert "ปิดงานอยู่แล้ว" in client.get("/repairs").get_data(as_text=True)
    # ต้องเลือกสถานะปิดงาน / ต้องเลือกงาน
    with app.app_context():
        initial = db.session.execute(select(RepairStatus).where(RepairStatus.is_initial.is_(True))).scalar_one().id
    post(client, "/repairs/bulk-close", {"repair_ids": [str(j3)], "status_id": initial}, token_page="/repairs")
    assert "กรุณาเลือกผลการปิดงาน" in client.get("/repairs").get_data(as_text=True)
    post(client, "/repairs/bulk-close", {"status_id": closed, "closer_id": make_closer(client.application)}, token_page="/repairs")
    assert "ยังไม่ได้เลือกงาน" in client.get("/repairs").get_data(as_text=True)
    assert client.post("/repairs/bulk-close", data={"repair_ids": [str(j3)], "status_id": closed}).status_code == 400


def test_bulk_close_everything_matching_filter(app, client, two):
    login(client, "root")
    with app.app_context():
        closed = _closed_status().id
    q = "Beta"
    r = post(client, f"/repairs/bulk-close?q={q}", {"all_filtered": "1", "status_id": closed, "closer_id": make_closer(client.application)}, token_page="/repairs")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Repair, two["jobs"][2]).is_closed
        assert not db.session.get(Repair, two["jobs"][0]).is_closed


def test_bulk_close_needs_edit_permission(app, client, make_user, two):
    from tests.test_core_cases import _role
    with app.app_context():
        _role("LOOKER", ("repairs", "view"))
    make_user("looker", "LOOKER")
    login(client, "looker")
    assert 'id="bulk-close"' not in client.get("/repairs").get_data(as_text=True)
    assert post(client, "/repairs/bulk-close", {"repair_ids": [str(two["jobs"][0])]}).status_code == 403


# ================================================================ วันที่
def test_detail_shows_record_and_last_update(app, client, two):
    login(client, "root")
    rid = two["jobs"][0]
    html = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "บันทึกเข้าระบบ" in html and "แก้ไขล่าสุด" in html and "รับทีละเครื่อง" in html
    with app.app_context():
        before = db.session.get(Repair, rid).updated_at
        version = db.session.get(Repair, rid).version
    post(client, f"/repairs/{rid}/notes", {"body": "โทรแจ้งลูกค้าแล้ว"}, token_page=f"/repairs/{rid}")
    with app.app_context():
        db.session.expire_all()
        rep = db.session.get(Repair, rid)
        assert rep.updated_at > before and rep.version == version  # หมายเหตุไม่ทำให้ฟอร์มที่เปิดค้างไว้ใช้ไม่ได้
        assert rep.updated_by.username == "root"
        assert rep.created_at <= rep.updated_at and rep.intake_channel == "FORM" and rep.doc_date is None
