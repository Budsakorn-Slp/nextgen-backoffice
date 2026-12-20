"""ล็อตรับเข้า / ส่งคืน (หลังบ้าน): เข้าล็อตอัตโนมัติ, ตัดล็อตเมื่อพ้นวัน, รหัสล็อต/เคส, ค้นหาย้อนกลับ, ไม่แสดงบนหน้าจอ"""
from datetime import date

import pytest
from sqlalchemy import select, update

from app.core.db import transaction
from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.master_data.models import Brand, DeviceModel, RepairStatus
from app.modules.repairs import lots, stock
from app.modules.repairs import services as rs
from app.modules.repairs.models import Lot, LotItem, Repair
from app.modules.repairs.services import RepairData
from tests.conftest import login

DAY1, DAY2 = date(2026, 12, 15), date(2026, 12, 16)


@pytest.fixture
def day(monkeypatch):
    state = {"today": DAY1}
    monkeypatch.setattr(lots, "local_today", lambda: state["today"])
    return state


@pytest.fixture
def world(app, super_admin):
    with app.app_context():
        brand = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        model = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        a = cs.create_customer(CustomerData(full_name="InCover", customer_type="CORPORATE", phone="021111111"),
                               super_admin)
        b = cs.create_customer(CustomerData(full_name="LOUIN", customer_type="CORPORATE", phone="022222222"),
                               super_admin)
        return {"a": a.id, "b": b.id, "brand": brand.id, "model": model.id, "user": super_admin}


def _receive(w, customer: str, n: int, ref: str | None = None) -> Repair:
    d = ds.create_device(w[customer], DeviceData(brand_id=w["brand"], model_id=w["model"],
                                                 serial_number=f"SNLOT{customer}{n:04d}"), w["user"])
    r = rs.create_repair(w[customer], d.id, RepairData(problem_description="จอแตก"), w["user"])
    if ref:
        with transaction():
            db.session.execute(update(Repair).where(Repair.id == r.id).values(external_ref=ref))
    return r


def _items(repair_id: int) -> list[LotItem]:
    return list(db.session.execute(select(LotItem).where(LotItem.repair_id == repair_id)
                                   .order_by(LotItem.id)).scalars())


def test_codes_format():
    assert lots.lot_code(DAY1, 50, 1) == "20261215-50-001"
    assert lots.case_code("20261215-50-001", 50, 1) == "20261215-50-001-01"
    assert lots.case_code("20261215-100-002", 100, 89) == "20261215-100-002-089"
    assert lots.case_code("20261215-3-003", 3, 2) == "20261215-3-003-02"  # อย่างน้อย 2 หลัก


def test_receive_lots_cut_off_next_day(ctx, world, day):
    a1 = _receive(world, "a", 1, ref="SR-2026-000158")
    a2 = _receive(world, "a", 2)
    a3 = _receive(world, "a", 3)
    b1 = _receive(world, "b", 1)
    open_lots = list(db.session.execute(select(Lot).order_by(Lot.seq)).scalars())
    assert [(lt.direction, lt.status, lt.seq, lt.lot_code) for lt in open_lots] == [
        ("IN", "OPEN", 1, None), ("IN", "OPEN", 2, None)]  # บริษัทละล็อต ยังไม่มีรหัสจนกว่าจะตัด

    day["today"] = DAY2
    _receive(world, "a", 4)  # มีงานเข้าวันใหม่ → ตัดล็อตเมื่อวาน
    db.session.expire_all()
    lot_a, lot_b, lot_new = db.session.execute(select(Lot).order_by(Lot.lot_date, Lot.seq)).scalars()
    assert (lot_a.lot_code, lot_a.qty, lot_a.status) == ("20261215-3-001", 3, "CLOSED")
    assert (lot_b.lot_code, lot_b.qty) == ("20261215-1-002", 1)
    assert (lot_new.lot_date, lot_new.seq, lot_new.status) == (DAY2, 1, "OPEN")
    assert [_items(r.id)[0].case_code for r in (a1, a2, a3, b1)] == [
        "20261215-3-001-01", "20261215-3-001-02", "20261215-3-001-03", "20261215-1-002-01"]
    assert _items(a1.id)[0].external_key == "SR-2026-000158-20261215"  # เลขเคสภายนอก-วันที่
    assert _items(a2.id)[0].external_key is None


def test_return_lot_on_close_and_reopen(ctx, world, day):
    r = _receive(world, "a", 1)
    closed = db.session.execute(select(RepairStatus).where(RepairStatus.is_closed.is_(True))).scalars().first()
    received = db.session.execute(select(RepairStatus).where(RepairStatus.is_initial.is_(True))).scalar_one()
    r = rs.change_status(r.id, closed.id, None, r.version, world["user"], True)
    assert [i.lot.direction for i in _items(r.id)] == ["IN"]  # ปิดงาน = ซ่อมเสร็จ ยังไม่ใช่ส่งคืน
    stock.return_to_company([r.id], None, world["user"])
    assert [i.lot.direction for i in _items(r.id)] == ["IN", "OUT"]
    r = stock.undo_return(r.id, world["user"], True)
    assert [i.lot.direction for i in _items(r.id)] == ["IN"]  # ยกเลิกวันเดียวกัน → ถอนจากล็อตส่งคืน
    r = rs.change_status(r.id, received.id, "ลูกค้าแจ้งว่ายังเสีย", r.version, world["user"], True)
    r = rs.change_status(r.id, closed.id, None, r.version, world["user"], True)
    stock.return_to_company([r.id], None, world["user"])
    day["today"] = DAY2
    with transaction():
        assert lots.close_due() == 2  # ล็อตรับเข้า + ล็อตส่งคืนของเมื่อวาน
    codes = [i.case_code for i in _items(r.id)]
    assert codes == ["20261215-1-001-01", "20261215-1-002-01"]


def test_search_by_code_but_not_shown(app, client, world, day):
    with app.app_context():
        r = _receive(world, "a", 1, ref="SR-TEST-9")
        rid, code = r.id, r.repair_code
        day["today"] = DAY2
        with transaction():
            lots.close_due()
        case = _items(rid)[0].case_code
    login(client, "root")
    for q in (case, "20261215-1-001", "SR-TEST-9-20261215"):
        assert code in client.get(f"/repairs?state=all&q={q}").get_data(as_text=True), q
    assert code not in client.get("/repairs?state=all&q=20261215-9-009").get_data(as_text=True)
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "20261215-1-001" not in detail  # เลขล็อตเก็บหลังบ้าน ไม่แสดง


def test_cli_close_and_trace(app, world, day):
    with app.app_context():
        r = _receive(world, "a", 1)
        code = r.repair_code
    runner = app.test_cli_runner()
    out = runner.invoke(args=["lots", "close", "--today"]).output
    assert "1" in out
    out = runner.invoke(args=["lots", "trace", "20261215-1-001-01"]).output
    assert code in out and "lot=20261215-1-001" in out
