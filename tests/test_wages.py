"""ค่าแรงช่าง: ตั้งต่อช่าง × รายการซ่อม → ปิดงานแล้วเป็นรายได้ของช่างคนนั้น (ล็อกยอด ณ วันปิด)"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.master_data import services as master
from app.modules.master_data.models import FaultType, RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair
from app.modules.repairs.services import ItemData
from app.modules.wages import services as ws
from app.modules.wages.models import RepairWage
from tests.conftest import login
from tests.test_round4 import post, two  # noqa: F401


def _status(code):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one().id


def _items(rid, items, user):
    """ใส่รายการซ่อม [(fault_id, ราคา)]"""
    r = db.session.get(Repair, rid)
    data = rs.data_of(r) if hasattr(rs, "data_of") else None
    if data is None:
        data = rs.RepairData(problem_description=r.problem_description, received_at=r.received_at)
    data.items = [ItemData(description=db.session.get(FaultType, f).name, price=str(p), fault_type_id=f)
                  for f, p in items]
    return rs.update_repair(rid, data, r.version, user, True)


def _close(rid, closer, user, code="CLOSED_PASS", note=None):
    r = db.session.get(Repair, rid)
    return rs.change_status(rid, _status(code), note, r.version, user, True, closer)


def _reopen(rid, user):
    """งานที่ปิดแล้วแก้ไม่ได้ → เปิดงานอีกครั้งก่อน"""
    return rs.change_status(rid, _status("REPAIRING"), "แก้รายการ", db.session.get(Repair, rid).version, user, True)


def _rows(rid):
    return [(w.closer_id, w.fault_type_id, w.amount) for w in db.session.execute(
        select(RepairWage).where(RepairWage.repair_id == rid).order_by(RepairWage.id)).scalars()]


@pytest.fixture
def shop(app, two):  # noqa: F811
    """ช่าง A เปลี่ยนจอได้ 1,000 · ช่าง B ได้ 800"""
    with app.app_context():
        a, b = master.create_named("closer", "ช่าง A").id, master.create_named("closer", "ช่าง B").id
        battery = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนแบตเตอรี่")).scalar_one().id
        ws.save_rates({(two["screen"], a): "1,000", (two["screen"], b): "800", (battery, a): "200"}, two["user"])
        for rid in two["jobs"]:
            _items(rid, [(two["screen"], 3000)], two["user"])
        return two | {"ca": a, "cb": b, "battery": battery}


def _income(closer):
    return ws.income(local_today().replace(day=1), closer)[0]


def test_each_technician_gets_own_wage(app, shop):
    j1, j2, j3 = shop["jobs"]
    with app.app_context():
        _close(j1, shop["ca"], shop["user"])
        _close(j2, shop["cb"], shop["user"])
        _items(j3, [(shop["screen"], 3000), (shop["battery"], 900)], shop["user"])
        _close(j3, shop["ca"], shop["user"])
        people = ws.income(local_today().replace(day=1))
        assert [(p.closer.name, p.amount, len(p.jobs)) for p in people] == [
            ("ช่าง A", Decimal("2200"), 2), ("ช่าง B", Decimal("800"), 1)]
        a = people[0]
        assert {w.name: (w.count, w.amount) for w in a.works.values()} == {
            "เปลี่ยนหน้าจอ": (2, Decimal("2000")), "เปลี่ยนแบตเตอรี่": (1, Decimal("200"))}
        assert a.rest == a.price - a.amount


def test_closed_jobs_keep_amount_when_rate_changes(app, shop):
    j1, j2, _ = shop["jobs"]
    with app.app_context():
        _close(j1, shop["ca"], shop["user"])
        ws.save_rates({(shop["screen"], shop["ca"]): "1200"}, shop["user"])
        _close(j2, shop["ca"], shop["user"])
        assert _rows(j1)[0][2] == 1000 and _rows(j2)[0][2] == 1200
        # งานที่ปิดแล้วแก้รายการไม่ได้ · เปิดอีกครั้ง แก้ แล้วปิดใหม่ → คิดด้วยอัตราปัจจุบัน
        with pytest.raises(ValidationError):
            _items(j1, [(shop["screen"], 3000), (shop["battery"], 900)], shop["user"])
        assert [r[2] for r in _rows(j1)] == [1000]
        _reopen(j1, shop["user"])
        _items(j1, [(shop["screen"], 3000), (shop["battery"], 900)], shop["user"])
        _close(j1, shop["ca"], shop["user"])
        assert [r[2] for r in _rows(j1)] == [1200, 200]


def test_reopen_fail_and_delete_do_not_pay(app, shop):
    j1, j2, j3 = shop["jobs"]
    with app.app_context():
        _close(j1, shop["ca"], shop["user"])
        r = db.session.get(Repair, j1)
        rs.change_status(j1, _status("RECEIVED"), "ยังเสีย", r.version, shop["user"], True)
        assert _rows(j1) == []
        _close(j1, shop["cb"], shop["user"])  # ปิดใหม่โดยช่างอีกคน
        assert _rows(j1) == [(shop["cb"], shop["screen"], Decimal("800.00"))]
        _close(j2, shop["ca"], shop["user"], "CLOSED_FAIL")
        assert _rows(j2) == []
        _close(j3, shop["ca"], shop["user"])
        rs.delete_repair(j3, shop["user"])
        assert _income(shop["ca"]).amount == 0


def test_missing_rate_is_filled_once(app, shop):
    j1, j2, j3 = shop["jobs"]
    with app.app_context():
        _items(j1, [(shop["battery"], 900)], shop["user"])
        _close(j1, shop["cb"], shop["user"])  # ช่าง B ยังไม่มีค่าแรงแบต
        assert _income(shop["cb"]).missing == 1
        ws.save_rates({(shop["battery"], shop["cb"]): "150"}, shop["user"])
        ws.save_rates({(shop["battery"], shop["cb"]): "999"}, shop["user"])
        assert _rows(j1)[0][2] == 150 and _income(shop["cb"]).missing == 0
        # งานที่ไม่มีรายการซ่อม (นำเข้าจากชีต) → แจ้งเตือน แล้วเปิดงานอีกครั้งมาติ๊กรายการได้
        _items(j2, [], shop["user"])
        _close(j2, shop["ca"], shop["user"])
        assert _rows(j2) == [(shop["ca"], None, None)]
        _reopen(j2, shop["user"])
        _items(j2, [(shop["screen"], 3000)], shop["user"])
        _close(j2, shop["ca"], shop["user"])
        assert _rows(j2) == [(shop["ca"], shop["screen"], Decimal("1000.00"))]
        _close(j3, None, shop["user"])
        assert ws.unassigned(local_today().replace(day=1)) == 1


def test_one_bad_cell_saves_nothing(app, shop):
    with app.app_context():
        with pytest.raises(ValidationError):
            ws.save_rates({(shop["screen"], shop["ca"]): "5", (shop["battery"], shop["ca"]): "abc"}, shop["user"])
        assert ws.rates_of(shop["ca"])[shop["screen"]] == 1000
        assert ws.save_rates({(shop["screen"], shop["ca"]): ""}, shop["user"]) == 1
        assert shop["screen"] not in ws.rates_of(shop["ca"])
        assert ws.save_rates({(999999, shop["ca"]): "5", (shop["screen"], 999999): "5"}, shop["user"]) == 0


def test_months():
    from datetime import date
    today = date(2026, 12, 20)
    assert ws.parse_month("2026-11", today) == date(2026, 11, 1)
    for bad in (None, "", "x", "2027-01", "1999-01", "2026-13"):
        assert ws.parse_month(bad, today) == date(2026, 12, 1)
    assert ws.months(today)[:2] == [date(2026, 12, 1), date(2026, 11, 1)]


def test_pages_and_rights(app, client, shop, make_user):
    with app.app_context():
        _close(shop["jobs"][0], shop["ca"], shop["user"])
    login(client, "root")
    page = client.get("/wages").get_data(as_text=True)
    assert "ช่าง A" in page and "1,000" in page and 'style="' not in page
    assert "1,000" in client.get(f"/wages/{shop['ca']}").get_data(as_text=True)
    assert client.get("/wages/999999").status_code == 404
    assert client.get("/wages?month=bad").status_code == 200
    field = f"p_{shop['screen']}_{shop['cb']}"
    assert f'name="{field}"' in client.get("/wages/rates").get_data(as_text=True)
    assert post(client, "/wages/rates", {field: "850"}, token_page="/wages/rates").status_code == 302
    r = post(client, "/wages/rates", {field: "x1"}, token_page="/wages/rates")
    assert r.status_code == 200 and 'value="x1"' in r.get_data(as_text=True)
    with app.app_context():
        assert ws.rates_of(shop["cb"])[shop["screen"]] == 850
    make_user("qc9", "STAFF")  # คนรับงาน/QC ไม่เห็นค่าแรง
    other = app.test_client()
    login(other, "qc9")
    assert other.get("/wages").status_code == 403 and other.get("/wages/rates").status_code == 403
    assert 'href="/wages' not in other.get("/repairs").get_data(as_text=True)


def test_parse_period():
    from datetime import date, timedelta
    today = date(2026, 12, 21)
    p = ws.parse_period({}, today)
    assert (p.kind, p.start, p.end, p.args) == ("month", date(2026, 12, 1), date(2026, 12, 31), {"month": "2026-12"})
    p = ws.parse_period({"month": "2026-02"}, today)
    assert (p.start, p.end) == (date(2026, 2, 1), date(2026, 2, 28))
    p = ws.parse_period({"period": "day", "day": "2026-12-05"}, today)
    assert (p.kind, p.start, p.end) == ("day", date(2026, 12, 5), date(2026, 12, 5))
    assert p.args == {"period": "day", "day": "2026-12-05"}
    for bad in ("", "x", "2026-12-22", "1999-01-01"):  # ผิดรูปแบบ / อนาคต / เก่าเกินรายการ → วันนี้
        assert ws.parse_period({"period": "day", "day": bad}, today).start == today
    p = ws.parse_period({"period": "range", "date_from": "2026-12-10", "date_to": "2026-12-01"}, today)
    assert (p.kind, p.start, p.end) == ("range", date(2026, 12, 1), date(2026, 12, 10))  # สลับให้
    p = ws.parse_period({"period": "range", "date_from": "2026-11-15", "date_to": "2027-05-01"}, today)
    assert (p.start, p.end) == (date(2026, 11, 15), today)  # ไม่ไปอนาคต
    p = ws.parse_period({"period": "range"}, today)
    assert (p.start, p.end) == (date(2026, 12, 1), today)  # ไม่ใส่วัน = ต้นเดือนถึงวันนี้
    p = ws.parse_period({"period": "range", "date_from": "2000-01-01", "date_to": "2026-12-21"}, today)
    assert (p.start, p.end) == (today - timedelta(days=365), today)  # เลือกได้ไม่เกิน 1 ปี
    assert ws.parse_period({"period": "zzz", "month": "2026-11"}, today).kind == "month"
    # เลื่อนวัน / เดือน
    day = ws.parse_period({"period": "day", "day": "2026-12-21"}, today)
    assert day.shift(-1, today) == {"period": "day", "day": "2026-12-20"} and day.shift(1, today) is None
    month = ws.parse_period({"month": "2026-11"}, today)
    assert month.shift(-1, today) == {"month": "2026-10"} and month.shift(1, today) == {"month": "2026-12"}
    assert ws.parse_period({}, today).shift(1, today) is None
    assert ws.parse_period({"period": "range"}, today).shift(1, today) is None


def test_income_by_day_and_range(app, client, shop):
    from datetime import timedelta
    today = local_today()
    with app.app_context():
        _close(shop["jobs"][0], shop["ca"], shop["user"])
        _close(shop["jobs"][1], shop["ca"], shop["user"])
        old = db.session.get(Repair, shop["jobs"][1])
        old.closed_at -= timedelta(days=3)  # ปิดเมื่อ 3 วันก่อน
        db.session.commit()
        three = today - timedelta(days=3)
        assert ws.income(today, shop["ca"], today)[0].amount == 1000
        assert ws.income(three, shop["ca"], three)[0].amount == 1000
        assert ws.income(three, shop["ca"], today)[0].amount == 2000
        assert ws.income(today - timedelta(days=2), shop["ca"], today - timedelta(days=1))[0].amount == 0
    login(client, "root")
    page = client.get(f"/wages?period=day&day={today.isoformat()}").get_data(as_text=True)
    assert "ค่าแรงช่างรวม</span><b>1,000</b>" in page and 'value="day" autocomplete="off" data-autosubmit checked' in page
    assert f'/wages/{shop["ca"]}?period=day&amp;day={today.isoformat()}' in page
    assert "วันก่อนหน้า" in page
    rng = f"period=range&date_from={three.isoformat()}&date_to={today.isoformat()}"
    page = client.get(f"/wages?{rng}").get_data(as_text=True)
    assert "ค่าแรงช่างรวม</span><b>2,000</b>" in page and f'/wages/{shop["ca"]}?period=range&amp;date_from={three.isoformat()}' in page
    person = client.get(f"/wages/{shop['ca']}?{rng}").get_data(as_text=True)
    assert "2,000" in person and f'href="/wages?period=range&amp;date_from={three.isoformat()}' in person
    empty = client.get(f"/wages/{shop['ca']}?period=day&day={(today - timedelta(days=1)).isoformat()}")
    assert empty.status_code == 200 and "ยังไม่มีงานที่ปิดในช่วงนี้" in empty.get_data(as_text=True)
    for url in ("/wages?period=day&day=bad", "/wages?period=range&date_from=x&date_to=y", "/wages?period=weird"):
        assert client.get(url).status_code == 200, url


def test_closed_job_without_items_gets_price_and_wage(app, client, shop):
    """งานนำเข้าจากชีตที่ปิดไปโดยไม่มีรายการซ่อม → ระบุทีหลังได้จากหน้ารายได้ช่าง ราคาและค่าแรงขึ้นทันที"""
    j1, j2, j3 = shop["jobs"]
    with app.app_context():
        for rid in (j1, j2, j3):
            _items(rid, [], shop["user"])
        r = db.session.get(Repair, j1)
        model, customer = r.device.model_id, r.customer_id
        master.save_prices(shop["screen"], {model: "3500"}, shop["user"], customer)
        _close(j1, shop["ca"], shop["user"])
        assert _rows(j1) == [(shop["ca"], None, None)]
    login(client, "root")
    url = f"/wages/{shop['ca']}"
    page = client.get(url).get_data(as_text=True)
    assert "ยังไม่ระบุรายการซ่อม" in page and f'value="{j1}" form="wage-fill"' in page and 'style="' not in page
    r = post(client, "/repairs/bulk-items", {"repair_ids": str(j1), "fault_ids": str(shop["screen"]), "back": url}, token_page=url)
    assert r.status_code == 302 and r.headers["Location"].endswith(url)
    with app.app_context():
        assert _rows(j1) == [(shop["ca"], shop["screen"], Decimal("1000.00"))]
        a = _income(shop["ca"])
        assert (a.amount, a.price, a.missing) == (1000, 3500, 0)
        done, problems = rs.bulk_fill_items([j1], [shop["battery"]], shop["user"])  # มีรายการแล้ว = ไม่ทับ
        assert not done and len(problems) == 1 and len(_rows(j1)) == 1
        with pytest.raises(ValidationError):
            rs.bulk_fill_items([j2], [], shop["user"])
    # ปิดหลายงาน: เลือกรายการซ่อมในหน้าต่างปิดงานได้เลย
    with app.app_context():
        closed = _status("CLOSED_PASS")
    post(client, "/repairs/bulk-close", {"repair_ids": [str(j2)], "status_id": closed, "closer_id": shop["cb"],
                                         "fault_ids": [str(shop["screen"])]}, token_page="/repairs")
    with app.app_context():
        assert _rows(j2) == [(shop["cb"], shop["screen"], Decimal("800.00"))]
        rs.bulk_close([j3], _status("CLOSED_FAIL"), None, shop["user"], True, shop["cb"], fault_ids=[shop["screen"]])
        assert db.session.get(Repair, j3).is_closed and not db.session.get(Repair, j3).items  # ซ่อมไม่สำเร็จ = ไม่คิดเงิน


def test_new_rate_can_update_jobs_closed_this_month(app, client, shop):
    from datetime import timedelta

    j1, j2, _ = shop["jobs"]
    with app.app_context():
        _close(j1, shop["ca"], shop["user"])
        _close(j2, shop["ca"], shop["user"])
        db.session.get(Repair, j2).closed_at -= timedelta(days=40)  # ปิดเดือนก่อน
        db.session.commit()
    login(client, "root")
    cell = f"p_{shop['screen']}_{shop['ca']}"
    assert 'name="apply_month" value="1" checked' in client.get("/wages/rates").get_data(as_text=True)
    post(client, "/wages/rates", {cell: "1100"}, token_page="/wages/rates")  # ไม่ติ๊ก = งานเก่าคงเดิม
    with app.app_context():
        assert _rows(j1)[0][2] == 1000
    post(client, "/wages/rates", {cell: "1300", "apply_month": "1"}, token_page="/wages/rates")
    with app.app_context():
        assert _rows(j1)[0][2] == 1300 and _rows(j2)[0][2] == 1000
