"""รายการเพิ่มเติม (นอกใบราคา): สรุปรวมทุกงาน ดูรายเครื่อง ตัวกรอง สิทธิ์ดูราคา คำแนะนำชื่อ · ปุ่มย้ายเข้าล็อตเมื่อยังไม่มีล็อต"""
from __future__ import annotations

import re

import pytest

from app.extensions import db
from app.modules.repairs import extra_items
from app.modules.repairs import services as rs
from app.modules.repairs.filters import RepairFilter
from app.modules.repairs.models import Repair
from app.modules.repairs.services import ItemData, data_from
from tests.conftest import login
from tests.test_core_cases import _role
from tests.test_round4 import _closed_status, two  # noqa: F401 — fixture

URL = "/repairs/extra-items"


def _set(repair_id, user, *items):
    r = db.session.get(Repair, repair_id)
    data = data_from(r)
    data.items = [ItemData(description=d, price=p, fault_type_id=f) for d, p, f in items]
    rs.update_repair(repair_id, data, r.version, user, True)


@pytest.fixture
def jobs(app, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    with app.app_context():
        _set(j1, two["user"], ("", "2600", two["screen"]), ("จอร้านเรา", "2500", None), ("ปู", "10", None))
        _set(j2, two["user"], ("จอร้านเรา  ", "1500", None), ("ปู่", "20", None))
        _set(j3, two["user"], ("จอร้านเรา", "", None), ("Tape", "50", None), ("tape", "50", None))
    return two


def _groups(**args):
    return {g.name: (g.times, int(g.total), g.unpriced) for g in extra_items.groups(RepairFilter.from_args({"state": "all", **args}))}


def test_groups_count_only_items_outside_the_price_list(app, jobs):
    with app.app_context():
        assert _groups() == {"จอร้านเรา": (3, 4000, 1), "Tape": (2, 100, 0), "ปู": (1, 10, 0), "ปู่": (1, 20, 0)}
        assert _groups(customer_id=jobs["b"]) == {"จอร้านเรา": (1, 0, 1), "Tape": (2, 100, 0)}
        assert _groups(date_to="2020-01-01") == {}
        assert extra_items.suggestions()[0] == "จอร้านเรา" and len(extra_items.suggestions()) == 4
        rs.bulk_close([jobs["jobs"][1]], _closed_status().id, None, jobs["user"], True)
        assert _groups(state="closed")["จอร้านเรา"] == (1, 1500, 0)
        rs.delete_repair(jobs["jobs"][0], jobs["user"])  # งานที่ลบแล้วไม่นับ
        assert "ปู" not in _groups() and "ปู" not in extra_items.suggestions()


def test_page_and_drill_down(app, client, jobs):
    login(client, "root")
    page = client.get(URL).get_data(as_text=True)
    assert "จอร้านเรา" in page and "4,000.00" in page and "เปลี่ยนหน้าจอ" not in page and 'style="' not in page
    with app.app_context():
        codes = [db.session.get(Repair, i).repair_code for i in jobs["jobs"]]
    page = client.get(URL, query_string={"name": "จอร้านเรา"}).get_data(as_text=True)
    assert all(c in page for c in codes) and "2,500.00" in page
    page = client.get(URL, query_string={"name": "จอร้านเรา", "customer_id": jobs["b"]}).get_data(as_text=True)
    assert codes[2] in page and codes[0] not in page
    page = client.get(URL, query_string={"name": "ปู"}).get_data(as_text=True)
    assert codes[0] in page and codes[1] not in page  # วรรณยุกต์ต่างกัน = คนละรายการ
    for bad in ({"by": "closed", "from": "x", "to": "9"}, {"name": "ไม่มี"}, {"batch_id": "abc", "customer_id": "-1"}, {"by": "closed", "from": "2020-01-01"}):
        assert client.get(URL, query_string=bad).status_code == 200
    detail = client.get(f"/repairs/{jobs['jobs'][2]}").get_data(as_text=True)
    assert re.search(r'<datalist id="extra-names"><option value="จอร้านเรา">', detail)


def test_prices_hidden_without_the_right(app, client, jobs, make_user):
    with app.app_context():
        _role("LOOKER", ("repairs", "view"))
        _role("NOBODY", ("customers", "view"))
    make_user("looker", "LOOKER")
    make_user("nobody", "NOBODY")
    login(client, "looker")
    for args in ({}, {"name": "จอร้านเรา"}):
        page = client.get(URL, query_string=args).get_data(as_text=True)
        assert "จอร้านเรา" in page and "4,000" not in page and "2,500" not in page and "ยังไม่ใส่ราคา" not in page
    client.get("/lang/th")
    other = app.test_client()
    login(other, "nobody")
    assert other.get(URL).status_code == 403


def test_move_to_lot_button_explains_when_there_is_no_lot(client, two):  # noqa: F811
    login(client, "root")
    page = client.get("/repairs").get_data(as_text=True)
    assert 'id="bulk-lot-modal"' in page and "ยังไม่มีล็อตให้เลือก" in page and 'name="join_batch"' not in page
    page = client.get(f"/repairs/{two['jobs'][0]}").get_data(as_text=True)
    assert 'data-bs-target="#panel-lot"' in page and "ยังไม่มีล็อตให้เลือก" in page
