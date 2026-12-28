"""เครื่องที่คีย์ทีละเครื่อง → อยู่กับล็อตที่นำเข้า (ชีตมาทั้งล็อต แต่บางเครื่องคีย์ไปก่อน จึงนำเข้าติดซ้ำ)"""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.repairs import import_lots, intake, lot_move, sheet_import, stock
from app.modules.repairs import services as rs
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import ImportBatch, Lot, LotItem, Repair, StockMove
from tests.conftest import login, post
from tests.test_core_cases import _role
from tests.test_round4 import IMEIS, _closed_status, two  # noqa: F401 — fixture

SHEET = "\n".join([
    "ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON",
    "1,15 Plus,128GB,Pink,SNMOVE0001,,จอเสีย,NON",
    f"2,15 Plus,128GB,Black,,{IMEIS[0]},แบตเสื่อม,ORI",
    "3,15 Plus,128GB,Pink,SNMOVE0003,,จอเสีย,NON",
    f"5,15 Plus,128GB,Black,,{IMEIS[1]},แบตเสื่อม,ORI",
])


@pytest.fixture
def lot(app, two):  # noqa: F811
    """ล็อต 70 ของบริษัท A: 4 แถว นำเข้าได้ 2 · อีก 2 แถวติดซ้ำกับงานที่คีย์ไว้ก่อน"""
    with app.app_context():
        r = sheet_import.run(SHEET, two["a"], None, None, two["user"])
        import_lots.tag(r.batch_code, "", "ล็อต 70")
        assert len(r.created) == 2
        batch = db.session.execute(select(ImportBatch)).scalar_one()
        return {**two, "batch": batch.id, "rows": [i for i, _ in r.created]}


def _job(i) -> Repair:
    db.session.expire_all()
    return db.session.get(Repair, i)


def test_waiting_jobs_move_with_their_sheet_numbers(app, client, lot):
    j1, j2, j3 = lot["jobs"]
    login(client, "root")
    page = client.get(f"/repairs?batch_id={lot['batch']}").get_data(as_text=True)
    assert 'id="lot-waiting"' in page and 'style="' not in page
    r = post(client, "/repairs/bulk-lot", {"join_batch": lot["batch"], "repair_ids": [j1, j2],
                                           "back": f"/repairs?batch_id={lot['batch']}&state=all"}, token_page="/repairs")
    assert r.status_code == 302 and f"batch_id={lot['batch']}" in r.headers["Location"]
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "ย้ายล็อตแล้ว 2 เครื่อง" in page and 'id="lot-waiting"' not in page
    with app.app_context():
        a, b = _job(j1), _job(j2)
        assert (a.sheet_seq, b.sheet_seq) == (2, 5) and "ล็อต 70" in a.lot_text
        assert a.problem_description == "จอแตก" and a.intake_channel == "FORM" and a.added_to_lot
        assert import_lots.progress(lot["batch"]) == (4, 0)
        # ล็อตในเมนูสต็อกย้ายตาม: ล็อตของไฟล์ = 4 เครื่อง ล็อตรับทีละเครื่องเดิมว่าง
        stock_lot = _job(lot["rows"][0]).lot_id
        assert a.lot_id == b.lot_id == stock_lot
        assert stock.lot_counts([stock_lot])[stock_lot]["wait"] == 4
        assert db.session.execute(select(LotItem).where(LotItem.repair_id == j1)).scalar_one().lot_id == stock_lot
        assert db.session.execute(select(StockMove).where(StockMove.repair_id == j1, StockMove.kind == "LOT")).unique().scalar_one()
        # ประวัติการรับเครื่อง: ยังนับเป็นรับทีละเครื่อง
        with app.test_request_context():
            assert intake.history(local_today())["counts"]["single"] == 3
    assert "ย้ายล็อต" in client.get(f"/repairs/{j1}").get_data(as_text=True)


def test_rules_of_moving(app, lot):
    j1, j2, j3 = lot["jobs"]
    user, batch = lot["user"], lot["batch"]
    with app.app_context():
        done, problems = lot_move.bulk_move([j3, lot["rows"][0], j1], str(batch), user)
        assert len(done) == 1 and len(problems) == 2  # บริษัทอื่น / มาจากชีตเอง
        assert _job(j3).import_batch_id is None
        with pytest.raises(ValidationError):
            lot_move.move(j2, batch, user, seq=1)  # ลำดับมีเจ้าของแล้ว
        with pytest.raises(ValidationError):
            lot_move.move(j2, batch, user, seq=0)
        with pytest.raises(ValidationError):
            lot_move.move(j2, 999999, user)
        for bad in ("", "x", None):
            with pytest.raises(ValidationError):
                lot_move.bulk_move([j2], bad, user)
        rs.bulk_close([j2], _closed_status().id, None, user, True)  # ปิดงานแล้วก็ย้ายได้
        assert lot_move.move(j2, batch, user, seq=9).sheet_seq == 9
        assert lot_move.move(j2, batch, user, seq=4).sheet_seq == 4  # แก้ลำดับในล็อตเดิม
        assert _job(j2).is_closed
        # เอาออก → กลับไปล็อตของวันที่รับทีละเครื่อง
        lot_move.bulk_move([j2], lot_move.NO_LOT, user)
        r = _job(j2)
        assert r.import_batch_id is None and r.sheet_seq is None and r.lot.import_batch_id is None
        # ลำดับของงานที่ลบแล้วใช้ซ้ำได้
        rs.delete_repair(lot["rows"][1], user)
        assert lot_move.move(j2, batch, user, seq=3).sheet_seq == 3
        rs.delete_repair(j2, user)
        with pytest.raises(ValidationError):
            lot_move.move(j2, batch, user)


def test_move_into_a_lot_that_was_already_cut(app, lot):
    j1 = lot["jobs"][0]
    with app.app_context():
        for x in db.session.execute(select(Lot)).unique().scalars():
            x.lot_date = local_today() - timedelta(days=1)
        db.session.commit()
        lot_move.move(j1, lot["batch"], lot["user"])
        item = db.session.execute(select(LotItem).where(LotItem.repair_id == j1)).scalar_one()
        assert item.lot.status == "CLOSED" and item.case_no == 3 and item.case_code.startswith(item.lot.lot_code)


def test_single_intake_can_choose_a_lot(app, client, lot):
    login(client, "root")
    page = client.get(f"/repairs/new?customer_id={lot['a']}").get_data(as_text=True)
    assert 'name="join_batch"' in page
    form = {"customer_id": lot["a"], "brand_id": lot["brand"], "model_id": lot["m15"], "serial_number": "SINGLE00001",
            "problem_description": "จอดับ", "join_batch": lot["batch"], "then": "next"}
    r = post(client, "/repairs/new", form, token_page="/repairs/new")
    assert r.status_code == 302 and f"join_batch={lot['batch']}" in r.headers["Location"]  # คีย์เครื่องต่อไปในล็อตเดิม
    with app.app_context():
        rep = db.session.execute(select(Repair).order_by(Repair.id.desc()).limit(1)).unique().scalar_one()
        assert rep.import_batch_id == lot["batch"] and rep.sheet_seq == 6  # ต่อท้าย ไม่ทับแถวที่ติดซ้ำ
        n = rep.id
    # ล็อตของบริษัทอื่น → ไม่บันทึกอะไรเลย
    r = post(client, "/repairs/new", {**form, "customer_id": lot["b"], "serial_number": "SINGLE00002"}, token_page="/repairs/new")
    assert r.status_code == 400 and "ล็อตที่เลือกเป็นของบริษัทอื่น" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(Repair.id).order_by(Repair.id.desc()).limit(1)).scalar() == n


def test_move_from_the_job_page(app, client, lot):
    j1 = lot["jobs"][0]
    login(client, "root")
    assert 'id="panel-lot"' in client.get(f"/repairs/{j1}").get_data(as_text=True)
    assert 'id="panel-lot"' not in client.get(f"/repairs/{lot['rows'][0]}").get_data(as_text=True)
    url, page = f"/repairs/{j1}/lot", f"/repairs/{j1}"
    for seq, ok in (("abc", False), ("1", False), ("7", True)):
        post(client, url, {"join_batch": lot["batch"], "seq": seq}, token_page=page)
        with app.app_context():
            assert (_job(j1).sheet_seq == 7) is ok
    post(client, url, {"join_batch": "0"}, token_page=page)
    with app.app_context():
        assert _job(j1).import_batch_id is None


def test_viewer_cannot_move(app, client, lot, make_user):
    j1 = lot["jobs"][0]
    with app.app_context():
        _role("LOOKER", ("repairs", "view"))
    make_user("looker", "LOOKER")
    login(client, "looker")
    page = client.get(f"/repairs?batch_id={lot['batch']}").get_data(as_text=True)
    assert 'id="lot-waiting"' not in page and "bulk-lot-modal" not in page
    assert 'id="panel-lot"' not in client.get(f"/repairs/{j1}").get_data(as_text=True)
    for url in ("/repairs/bulk-lot", f"/repairs/{j1}/lot"):
        assert post(client, url, {"join_batch": lot["batch"], "repair_ids": [j1]}).status_code == 403
