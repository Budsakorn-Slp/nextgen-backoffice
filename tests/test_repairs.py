import io
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from app.core.exceptions import NotFound, PermissionDenied, ValidationError
from app.core.timeutil import utcnow
from app.core.warnings import NeedsConfirmation
from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel, FaultType, RepairShop, RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair, RepairAttachment, RepairNote, RepairStatusHistory
from app.modules.repairs.services import ItemData, RepairData, StaleVersion
from tests.conftest import login, make_closer, media_file, post


def _status(code):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


def _fault(name="เปลี่ยนหน้าจอ"):
    return db.session.execute(select(FaultType).where(FaultType.name == name)).scalar_one()


@pytest.fixture
def setup(app, super_admin):
    """ลูกค้า 1 ราย + iPhone 15 Plus 1 เครื่อง"""
    with app.app_context():
        brand = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        model = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        c = cs.create_customer(CustomerData(full_name="สมชาย", phone="0811111111"), super_admin)
        d = ds.create_device(c.id, DeviceData(brand_id=brand.id, model_id=model.id, imei1="490154203237518"),
                             super_admin)
        return {"customer": c.id, "device": d.id, "model": model.id, "user": super_admin}


def _create(s, acked=None, **kw):
    data = RepairData(problem_description=kw.pop("problem", "จอแตก"), **kw)
    return rs.create_repair(s["customer"], s["device"], data, s["user"], acked)


def _png(size=(40, 30), color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- create
def test_create_repair_code_status_history_and_snapshot(ctx, setup):
    fault = _fault()
    ms.save_prices(fault.id, {setup["model"]: "3,500"}, setup["user"], setup["customer"])
    assert ms.price_map(setup["model"], setup["customer"]) == {fault.id: "3500.00"}
    r = _create(setup, items=[ItemData(description="", fault_type_id=fault.id, price="3500"),
                              ItemData(description="", price="")])
    assert re.fullmatch(r"R\d{4}-0001", r.repair_code)
    assert r.status.code == "RECEIVED"
    assert [i.description for i in r.items] == ["เปลี่ยนหน้าจอ"]  # แถวว่างถูกข้าม, ชื่ออาการเติมให้
    hist = rs.status_history(r.id)
    assert len(hist) == 1 and hist[0].from_status_id is None
    # เปลี่ยนราคา master ภายหลัง ไม่กระทบงานเดิม
    ms.save_prices(fault.id, {setup["model"]: "4000"}, setup["user"], setup["customer"])
    db.session.expire_all()
    assert db.session.get(Repair, r.id).items[0].price == Decimal("3500.00")
    assert _create(setup, acked={f"open:{r.id}"}).repair_code.endswith("-0002")


def test_open_repair_on_same_device_needs_confirmation(ctx, setup):
    first = _create(setup)
    with pytest.raises(NeedsConfirmation) as exc:
        _create(setup)
    assert {w.key for w in exc.value.warnings} == {f"open:{first.id}"}
    # ซ่อมสำเร็จแล้วแต่ยังอยู่ในประกัน → แนะนำให้เปิดเคลม
    rs.change_status(first.id, _status("CLOSED_PASS").id, None, first.version, setup["user"], False)
    with pytest.raises(NeedsConfirmation) as exc:
        _create(setup)
    assert {w.key for w in exc.value.warnings} == {f"warranty:{first.id}"}


def test_failed_repair_has_no_warranty_warning(ctx, setup):
    first = _create(setup)
    rs.change_status(first.id, _status("CLOSED_FAIL").id, "ซ่อมไม่ได้", first.version, setup["user"], False)
    _create(setup)


def test_device_must_belong_to_customer(ctx, setup):
    other = cs.create_customer(CustomerData(full_name="อื่น", phone="0822222222"), setup["user"])
    with pytest.raises(ValidationError):
        rs.create_repair(other.id, setup["device"], RepairData(problem_description="x"), setup["user"])


def test_validation(ctx, setup):
    with pytest.raises(ValidationError):
        _create(setup, problem="   ")
    with pytest.raises(ValidationError):
        _create(setup, estimated_price="abc")
    with pytest.raises(ValidationError):
        _create(setup, received_at=utcnow() + timedelta(days=2))
    with pytest.raises(ValidationError):
        _create(setup, items=[ItemData(description="", price="100")])


# ---------------------------------------------------------------- status / price / version
def test_status_change_close_and_reopen_rules(ctx, setup):
    r = _create(setup)
    rs.change_status(r.id, _status("REPAIRING").id, None, 1, setup["user"], False)
    with pytest.raises(StaleVersion):  # version เก่า
        rs.change_status(r.id, _status("WAIT_PARTS").id, None, 1, setup["user"], False)
    rs.change_status(r.id, _status("CLOSED_FAIL").id, "ไม่มีอะไหล่", 2, setup["user"], False)
    r = db.session.get(Repair, r.id)
    assert r.closed_at is not None and r.version == 3

    with pytest.raises(PermissionDenied):  # STAFF เปิดงานคืนไม่ได้
        rs.change_status(r.id, _status("REPAIRING").id, "ลูกค้าขอซ่อมต่อ", 3, setup["user"], False)
    with pytest.raises(ValidationError):  # ต้องมีเหตุผล
        rs.change_status(r.id, _status("REPAIRING").id, "", 3, setup["user"], True)
    rs.change_status(r.id, _status("REPAIRING").id, "ลูกค้าขอซ่อมต่อ", 3, setup["user"], True)
    r = db.session.get(Repair, r.id)
    assert r.closed_at is None
    codes = [(h.from_status.code if h.from_status else None, h.to_status.code) for h in rs.status_history(r.id)]
    assert codes[0] == ("CLOSED_FAIL", "REPAIRING") and len(codes) == 4


def test_update_closed_repair_needs_reopen(ctx, setup):
    r = _create(setup)
    rs.change_status(r.id, _status("CLOSED_PASS").id, None, 1, setup["user"], False)
    for approve in (False, True):
        with pytest.raises(ValidationError):
            rs.update_repair(r.id, RepairData(problem_description="แก้"), 2, setup["user"], approve)
    rs.change_status(r.id, _status("REPAIRING").id, "แก้ข้อมูล", 2, setup["user"], True)
    rs.update_repair(r.id, RepairData(problem_description="แก้"), 3, setup["user"], False)


def test_actual_price_requires_approve_and_is_audited(ctx, setup):
    from app.modules.audit.models import AuditLog
    r = _create(setup)
    with pytest.raises(PermissionDenied):
        rs.set_actual_price(r.id, "1500", 1, setup["user"], False)
    rs.set_actual_price(r.id, "1,500.5", 1, setup["user"], True)
    assert db.session.get(Repair, r.id).actual_price == Decimal("1500.50")
    log = db.session.execute(select(AuditLog).where(AuditLog.summary.like("แก้ราคาซ่อมจริง%"))).scalar_one()
    assert log.after_data == {"actual_price": "1500.50"}


def test_status_history_is_append_only(ctx, setup):
    _create(setup)
    db.session.commit()
    for sql in ("UPDATE repair_status_history SET note='x'", "DELETE FROM repair_status_history"):
        with pytest.raises(OperationalError):
            db.session.execute(text(sql))
        db.session.rollback()


def test_notes_edit_delete_are_audited(ctx, setup, make_user):
    from app.core.exceptions import PermissionDenied as Denied
    from app.modules.audit.models import AuditLog
    r = _create(setup)
    note = rs.add_note(r.id, "ลูกค้าขอรีบ", setup["user"])
    other = make_user("other1")
    with pytest.raises(Denied):
        rs.update_note(r.id, note.id, "แก้โดยคนอื่น", other, False)
    rs.update_note(r.id, note.id, "ลูกค้าขอรีบ ภายในศุกร์", setup["user"], False)
    assert [n.body for n in rs.notes(r.id)] == ["ลูกค้าขอรีบ ภายในศุกร์"]
    rs.delete_note(r.id, note.id, other, True)  # ผู้มีสิทธิ์อนุมัติลบของคนอื่นได้
    assert rs.notes(r.id) == []
    logs = db.session.execute(select(AuditLog).where(AuditLog.entity_type == "repair", AuditLog.entity_id == str(r.id),
                                                     AuditLog.summary.like("%หมายเหตุ%")).order_by(AuditLog.id)).scalars().all()
    assert [l.summary for l in logs] == ["เพิ่มหมายเหตุ: ลูกค้าขอรีบ", "แก้หมายเหตุ: ลูกค้าขอรีบ ภายในศุกร์", "ลบหมายเหตุ: ลูกค้าขอรีบ ภายในศุกร์"]
    assert logs[1].before_data == {"note": "ลูกค้าขอรีบ"} and logs[2].actor_user_id == other


def test_due_date(ctx, setup):
    from datetime import date as _d
    from app.modules.repairs.filters import base_stmt, overdue_clause
    r = _create(setup)
    assert r.due_date is None  # ไม่มีค่าเริ่มต้น
    with pytest.raises(ValidationError):
        rs.update_repair(r.id, RepairData(problem_description="จอแตก", received_at=r.received_at,
                                          due_date=_d(2000, 1, 1)), r.version, setup["user"], True)
    db.session.rollback()
    overdue = lambda: db.session.execute(base_stmt().where(overdue_clause())).unique().scalars().all()  # noqa: E731
    assert overdue() == []
    r.received_at = utcnow() - timedelta(days=30)
    db.session.commit()
    assert overdue() == []  # รับนานแล้วแต่ไม่ได้ตั้งกำหนดส่ง
    r.due_date = (utcnow() - timedelta(days=3)).date()
    db.session.commit()
    assert [x.id for x in overdue()] == [r.id]
    r.due_date = (utcnow() + timedelta(days=3)).date()  # ขยายกำหนดส่ง → ไม่เกินกำหนดแล้ว
    db.session.commit()
    assert overdue() == []


def test_search(ctx, setup):
    r = _create(setup)
    for q in (r.repair_code, r.repair_code.lower(), "สมชาย", "0811111111", "3237518"):
        assert r in db.session.execute(rs.search_stmt(q)).unique().scalars().all(), q
    assert r not in db.session.execute(rs.search_stmt(state="closed")).unique().scalars().all()


def test_transfer_keeps_customer_on_old_repairs(ctx, setup):
    r = _create(setup)
    other = cs.create_customer(CustomerData(full_name="เจ้าของใหม่", phone="0822222222"), setup["user"])
    ds.transfer(setup["device"], other.id, setup["user"])
    assert db.session.get(Repair, r.id).customer_id == setup["customer"]
    assert rs.for_customer(setup["customer"]) == [db.session.get(Repair, r.id)]


# ---------------------------------------------------------------- attachments
def test_attachment_processing_strips_exif_and_rejects_fakes(ctx, setup):
    r = _create(setup)
    # รูปที่มี EXIF (GPS) → ต้องถูกลบออก
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x8825] = {2: (13.0, 45.0, 0.0)}  # GPSInfo
    Image.new("RGB", (64, 48), (0, 120, 200)).save(buf, "JPEG", exif=exif)
    assert rs.add_attachments(r.id, [("a.jpg", buf.getvalue()), ("b.png", _png())], setup["user"]) == 2
    atts = rs.attachments(r.id)
    from app.services.storage import get_storage
    stored = get_storage().open(atts[0].storage_key)
    with Image.open(io.BytesIO(stored)) as img:
        assert img.format == "WEBP" and not img.getexif()
    assert "สมชาย" not in atts[0].storage_key and "490154" not in atts[0].storage_key

    with pytest.raises(ValidationError):
        rs.add_attachments(r.id, [("evil.jpg", b"<?php echo 1; ?>")], setup["user"])
    with pytest.raises(ValidationError):  # ไฟล์ดี + ไฟล์เสีย → ไม่บันทึกเลยสักไฟล์
        rs.add_attachments(r.id, [("ok.png", _png()), ("bad.png", b"GIF89a broken")], setup["user"])
    assert len(rs.attachments(r.id)) == 2

    rs.delete_attachment(r.id, atts[0].id, setup["user"])
    assert len(rs.attachments(r.id)) == 1
    with pytest.raises(NotFound):
        rs.attachment_for(r.id, atts[0].id)


# ---------------------------------------------------------------- routes
def test_intake_flow_via_routes(app, client, setup):
    login(client, "root")
    page = client.get(f"/repairs/new?device_id={setup['device']}").get_data(as_text=True)
    assert "สมชาย" in page and "เครื่องเดิม" in page  # เปิดจากหน้าเครื่อง → เลือกบริษัทและเครื่องให้
    with app.app_context():
        fault_id = _fault().id
    data = {"customer_id": setup["customer"], "device_id": setup["device"], "model_id": setup["model"],
            "imei1": "490154203237518", "problem_description": "จอแตก", "fault_ids": [str(fault_id)],
            "accessories": ["เคส", "ปลอม"], "accessories_other": "สายคล้อง", "estimated_price": "2500",
            "received_at": "2569-01-01T10:00", "then": "view"}
    r = post(client, "/repairs/new", {**data, "photos": media_file()}, token_page="/repairs")
    assert r.status_code == 400  # วันที่ผิดรูปแบบ
    data["received_at"] = ""
    r = post(client, "/repairs/new", {**data, "photos": media_file()}, token_page="/repairs")
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    detail_url = r.headers["Location"]
    html = client.get(detail_url).get_data(as_text=True)
    assert "เคส, สายคล้อง" in html and "ปลอม" not in html
    rid = int(detail_url.rsplit("/", 1)[1])

    # เปลี่ยนสถานะ + version
    with app.app_context():
        st = _status("REPAIRING").id
    assert post(client, f"/repairs/{rid}/status", {"status_id": st, "version": 1}, token_page="/repairs").status_code == 302
    html = post(client, f"/repairs/{rid}/status", {"status_id": st, "version": 1}, token_page="/repairs")
    with app.app_context():
        assert db.session.get(Repair, rid).version == 2

    # อัปโหลดรูปและเปิดดู
    tok_page = client.get(detail_url).get_data(as_text=True)
    token = re.search(r'name="csrf_token" type="hidden" value="([^"]+)"', tok_page) or \
        re.search(r'meta name="csrf-token" content="([^"]+)"', tok_page)
    r = client.post(f"/repairs/{rid}/attachments", data={"csrf_token": token.group(1),
                    "files": [(io.BytesIO(_png()), "x.png")]}, content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        att = db.session.execute(select(RepairAttachment).where(RepairAttachment.stage == "WORK")).scalar_one()
        assert rs.media_count(rid, "INTAKE") == 1  # รูปที่แนบตอนรับเครื่อง
    img = client.get(f"/repairs/{rid}/attachments/{att.id}?thumb=1")
    assert img.status_code == 200 and img.data[:4] == b"RIFF"

    # ประวัติงานซ่อมแสดงในหน้าลูกค้า / อุปกรณ์
    assert "R" in client.get(f"/customers/{setup['customer']}").get_data(as_text=True)
    assert client.get(f"/devices/{setup['device']}").status_code == 200
    assert client.get("/repairs?state=all&q=สมชาย").status_code == 200
    assert client.get(f"/repairs/{rid}/edit").status_code == 200


def test_staff_cannot_set_price_but_can_delete_images(app, client, staff, setup):
    with app.app_context():
        r = _create(setup)
        rs.add_attachments(r.id, [("a.png", _png())], setup["user"])
        att_id = rs.attachments(r.id)[0].id
        rid = r.id
    login(client, "staff1")
    assert client.get(f"/repairs/{rid}").status_code == 200
    assert post(client, f"/repairs/{rid}/price", {"actual_price": "1", "version": 1}, token_page="/repairs").status_code == 403
    # คนรับงาน/QC ลบงานและรูป/วิดีโอได้ (สิทธิ์ลบงานซ่อม — ผู้ใช้ตัดสินใจ 18/12/2569) ลบแบบซ่อน ไฟล์ยังเก็บไว้
    assert post(client, f"/repairs/{rid}/attachments/{att_id}/delete", {}, token_page="/repairs").status_code == 302
    # STAFF ดูข้อมูลหลัก (รุ่นเครื่อง) ได้ แต่แก้ไม่ได้
    assert client.get("/master-data").status_code == 200
    # QC แก้ข้อมูลรุ่นเครื่องได้ และหน้าแสดงว่าใครแก้ล่าสุด
    with app.app_context():
        from app.modules.master_data import services as md
        mid = md.create_model(md.create_brand("BrandQC").id, "ModelQC").id
        bid = md.models()[-1].brand_id
    assert post(client, f"/master-data/models/{mid}", {"name": "ModelQC 2", "is_active": "1"},
                token_page="/master-data").status_code == 302
    page = client.get(f"/master-data?brand_id={bid}").get_data(as_text=True)
    assert "ModelQC 2" in page and "แก้ล่าสุด" in page and "Staff1" in page
    assert post(client, f"/repairs/{rid}/notes", {"body": "โน้ต"}, token_page="/repairs").status_code == 302


def test_attachment_of_other_repair_is_404(app, client, setup):
    with app.app_context():
        a = _create(setup)
        b = _create(setup, acked={f"open:{a.id}"})
        rs.add_attachments(a.id, [("a.png", _png())], setup["user"])
        att_id = rs.attachments(a.id)[0].id
        b_id = b.id
    login(client, "root")
    assert client.get(f"/repairs/{b_id}/attachments/{att_id}").status_code == 404


def test_master_data_pages(client, super_admin, app):
    login(client, "root")
    for path in ("/master-data/fault", "/master-data/shop", "/master-data/prices", "/master-data/statuses"):
        assert client.get(path).status_code == 200, path
    assert post(client, "/master-data/statuses", {"name": "รอลูกค้ารับ"},
                token_page="/master-data/statuses").status_code == 302
    with app.app_context():
        st = _status("RECEIVED")
        with pytest.raises(ValidationError):
            ms.set_status_active(st.id, False, super_admin)
        assert db.session.execute(select(RepairShop)).scalars().first().name == "YB"


def test_load_yb_price_list(ctx, super_admin):
    import csv
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "data" / "price_lists" / "yb_2569.csv"
    rows = list(csv.reader(path.open(encoding="utf-8-sig")))
    with pytest.raises(ValidationError, match="ยังไม่มีบริษัท"):
        ms.load_price_list(rows, super_admin)
    co = cs.create_customer(CustomerData(full_name="YB Partner", customer_type="CORPORATE", phone="021111111"),
                            super_admin)
    result = ms.load_price_list(rows, super_admin)  # ไม่ระบุบริษัท → ทุกบริษัท
    assert result["prices_changed"] == 14 * 24
    model = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
    screen = _fault("เปลี่ยนหน้าจอ")
    assert ms.price_map(model.id, co.id)[screen.id] == "2600.00"
    assert ms.load_price_list(rows, super_admin)["prices_changed"] == 0  # โหลดซ้ำไม่เปลี่ยน
    bad = [rows[0], ["เปลี่ยนหน้าจอ", "abc"]]
    with pytest.raises(ValidationError):
        ms.load_price_list(bad, super_admin)
    with pytest.raises(ValidationError):
        ms.load_price_list([["x", "iPhone 99"], ["a", "1"]], super_admin)


def test_edit_tick_faults_for_imported_job(app, client, setup):
    """งานที่นำเข้าจากชีต (ยังไม่มีรายการซ่อม) → ติ๊กอาการในหน้าแก้ไขได้ ราคาตามใบราคาของรุ่น"""
    from app.modules.master_data.models import ModelFaultPrice
    with app.app_context():
        screen, battery = _fault().id, _fault("เปลี่ยนแบตเตอรี่").id
        for fid, price in ((screen, "4500"), (battery, "1800")):
            row = db.session.execute(select(ModelFaultPrice).where(
                ModelFaultPrice.customer_id == setup["customer"],
                ModelFaultPrice.model_id == setup["model"], ModelFaultPrice.fault_type_id == fid)).scalar_one_or_none()
            if row is None:
                db.session.add(ModelFaultPrice(customer_id=setup["customer"], model_id=setup["model"],
                                               fault_type_id=fid, price=Decimal(price)))
            else:
                row.price = Decimal(price)
        db.session.commit()
        rid = _create(setup, problem="แบตเสื่อม").id
    login(client, "root")
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert 'name="fault_ids"' in detail and 'action="/repairs/%d/items"' % rid in detail  # ติ๊กอาการได้จากหน้ารายละเอียด
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    assert 'name="fault_ids"' in page and 'id="symptoms"' in page
    received = re.search(r'name="received_at"[^>]*value="([^"]+)"', page).group(1)

    def save(version, fault_ids, extra=None):
        data = {"problem_description": "แบตเสื่อม", "received_at": received, "version": version,
                "fault_ids": [str(f) for f in fault_ids], "estimated_price": ""}
        data.update(extra or {})
        r = post(client, f"/repairs/{rid}/edit", data, token_page=f"/repairs/{rid}/edit")
        assert r.status_code == 302, r.get_data(as_text=True)[:800]
        db.session.remove()
        return db.session.get(Repair, rid)

    with app.app_context():
        rep = save(1, [screen, battery], {"item_fault": [""], "item_desc": ["ค่าแรง"], "item_price": ["200"]})
        assert sorted((i.fault_type_id, i.price) for i in rep.items if i.fault_type_id) == \
            sorted([(screen, Decimal("4500")), (battery, Decimal("1800"))])
        assert [i.description for i in rep.items if not i.fault_type_id] == ["ค่าแรง"]
        # ราคาในใบราคาเปลี่ยนภายหลัง → งานเดิมยังใช้ราคา snapshot · เอาติ๊กออก = ลบรายการนั้น
        db.session.execute(ModelFaultPrice.__table__.update().where(
            ModelFaultPrice.fault_type_id == screen).values(price=Decimal("9999")))
        db.session.commit()
        rep = save(rep.version, [screen])
        assert [(i.fault_type_id, i.price) for i in rep.items] == [(screen, Decimal("4500"))]


def test_edit_assignee_card_is_name_and_date_and_keeps_shop(app, client, setup):
    tech = make_closer(app)
    with app.app_context():
        shop = db.session.execute(select(RepairShop)).scalars().first()
        rid = _create(setup, repair_shop_id=shop.id, technician_id=tech).id
    login(client, "root")
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    assert 'name="qc_id"' in page and 'name="received_at"' in page
    assert 'name="repair_shop_id"' not in page and 'name="technician_id"' not in page
    received = re.search(r'name="received_at"[^>]*value="([^"]+)"', page).group(1)
    r = post(client, f"/repairs/{rid}/edit", {"problem_description": "จอแตก", "received_at": received, "version": 1},
             token_page=f"/repairs/{rid}/edit")
    assert r.status_code == 302, r.get_data(as_text=True)[:800]
    with app.app_context():
        rep = db.session.get(Repair, rid)
        assert rep.repair_shop_id == shop.id and rep.technician_id == tech


def test_parts_origin_field(ctx, setup):
    assert rs.parts_origin(" ori ") == "ORI" and rs.parts_origin("ไม่แท้") == "NON" and rs.parts_origin("") is None
    with pytest.raises(ValueError):
        rs.parts_origin("maybe")
    rep = _create(setup, parts_origin="NON")
    assert rep.parts_origin == "NON"
    with pytest.raises(ValidationError):
        _create(setup, parts_origin="X", acked={f"open:{rep.id}"})
