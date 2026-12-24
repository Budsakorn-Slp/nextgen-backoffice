"""ส่งต่อหลายเครื่องจากรายการงานซ่อม · รายชื่อปลายทาง · สต็อกที่ส่งต่อไม่นับรวมกับงานที่ยังไม่ปิด"""
from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.master_data import services as master
from app.modules.master_data.models import RepairShop, RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs import stock
from app.modules.repairs.filters import RepairFilter
from app.modules.repairs.models import Repair, StockMove
from tests.conftest import login, post
from tests.test_round4 import two  # noqa: F401


def _status(code) -> int:
    return db.session.execute(select(RepairStatus.id).where(RepairStatus.code == code)).scalar_one()


def _job(rid) -> Repair:
    return db.session.get(Repair, rid, populate_existing=True)


def _go(client, url, data) -> str:
    r = post(client, url, data, token_page="/repairs")
    assert r.status_code == 302
    return client.get(r.headers["Location"]).get_data(as_text=True)


def _send(client, ids, away, **data):
    return _go(client, "/repairs/bulk-status?state=open", {"repair_ids": [str(i) for i in ids], "to_status_id": away, **data})


def _rows(page) -> set[int]:
    return {int(i) for i in re.findall(r'name="repair_ids" value="(\d+)"', page)}


def test_forward_from_list_moves_devices_out_of_the_total(app, client, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    with app.app_context():
        away = _status("PARTNER")
        master.create_named("shop", "บริษัท ซ่อมดี")
    login(client, "staff1")
    page = client.get("/repairs").get_data(as_text=True)
    assert f'value="{away}" data-forward' in page and '<option value="บริษัท ซ่อมดี">' in page and 'value="+new"' in page
    assert '<option value="YB">' not in page.split('name="partner_pick"')[1].split("</select>")[0]  # ร้านของเราเอง

    assert "กรุณาเลือกช่าง / บริษัทที่ส่งต่อ" in _send(client, [j1], away)
    assert "กรุณาเลือกช่าง / บริษัทที่ส่งต่อ" in _send(client, [j1], away, partner_pick="+new", partner_new="  ")
    page = _send(client, [j1, j3], away, partner_pick="บริษัท ซ่อมดี", to_note="ด่วน")
    assert "ส่งต่อแล้ว 2 เครื่อง" in page and _rows(page) == {j2}  # งานที่ยังไม่ปิด = เฉพาะที่อยู่กับเรา
    page = _send(client, [j1, j2], away, partner_pick="+new", partner_new="ช่าง นอก")
    assert "ส่งต่อแล้ว 1 เครื่อง" in page and "ส่งต่อไปแล้ว ต้องกดรับคืนก่อน" in page
    with app.app_context():
        assert [_job(i).partner_name for i in (j1, j2, j3)] == ["บริษัท ซ่อมดี", "ช่าง นอก", "บริษัท ซ่อมดี"]
        docs = {m.repair_id: m.doc_code for m in db.session.execute(select(StockMove).where(StockMove.kind == "TO_PARTNER")).scalars()}
        assert docs[j1] == docs[j3] != docs[j2]  # ส่งพร้อมกัน = ใบส่งเดียว
        assert rs.status_counts()[1] == 0 and rs.open_count_by_customer([two["a"], two["b"]]) == {}
        assert stock.partner_names() == ["ช่าง นอก", "บริษัท ซ่อมดี"]
        assert [(p["name"], p["n"], len(p["companies"])) for p in stock.partner_totals()] == [("บริษัท ซ่อมดี", 2, 2), ("ช่าง นอก", 1, 1)]
        assert [(p["name"], p["n"]) for p in stock.partner_totals(two["b"])] == [("บริษัท ซ่อมดี", 1)]
        code = _job(j1).repair_code

    assert _rows(client.get("/repairs").get_data(as_text=True)) == set()
    assert _rows(client.get(f"/repairs?q={code}").get_data(as_text=True)) == {j1}  # ค้นหายังเจอ
    page = client.get(f"/repairs?status_id={away}").get_data(as_text=True)
    assert _rows(page) == {j1, j2, j3} and "ส่งต่อทุกที่" in page and "/repairs/bulk-receive" in page and 'style="' not in page
    page = client.get("/repairs", query_string={"partner": "ช่าง นอก"}).get_data(as_text=True)
    assert _rows(page) == {j2} and "ส่งต่อทุกที่" in page
    page = client.get("/stock").get_data(as_text=True)
    assert 'id="forwarded"' in page and "ช่าง นอก" in page and 'state=partner' in page and 'style="' not in page
    page = client.get("/").get_data(as_text=True)
    assert re.findall(r'<div class="ov-stat-num">(\d+)</div>', page) == ["3", "0", "0", "0", "3"]
    assert _rows(client.get("/?tab=waiting").get_data(as_text=True)) == set()
    assert _rows(client.get("/?tab=partner").get_data(as_text=True)) == {j1, j2, j3}


def test_receive_back_from_list(app, client, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    with app.app_context():
        rs.bulk_status([j1], _status("REPAIRING"), None, two["user"], True)
        rs.bulk_forward([j1], "ช่าง นอก", None, two["user"])
    login(client, "staff1")
    page = _go(client, "/repairs/bulk-receive", {"repair_ids": [str(j1), str(j2)]})
    assert "รับคืนจากร้านแล้ว 1 เครื่อง" in page and "ไม่ได้ส่งต่ออยู่" in page and _rows(page) == set(two["jobs"])
    with app.app_context():
        assert _job(j1).status.code == "REPAIRING" and _job(j1).partner_name is None and stock.partner_totals() == []


def test_forward_rules(app, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    with app.app_context():
        rs.bulk_close([j1], _status("CLOSED_PASS"), None, two["user"], True)
        done, problems, doc = rs.bulk_forward([j1], "ช่าง นอก", None, two["user"])
        assert done == [] and doc is None and "ปิดงานอยู่แล้ว" in problems[0]
        with pytest.raises(ValidationError, match="เกิน 100"):
            rs.bulk_forward([j2], "ก" * 101, None, two["user"])
        rs.bulk_forward([j2], "ช่าง นอก", None, two["user"])
        master.create_named("shop", "ช่าง นอก")
        shop = db.session.execute(select(RepairShop).where(RepairShop.name == "ช่าง นอก")).scalar_one()
        assert stock.partner_names() == ["ช่าง นอก"]
        master.update_named("shop", shop.id, "ช่าง นอก", False)
        assert stock.partner_names() == []  # ปิดใช้งาน = ไม่ให้เลือกอีก แม้เคยส่ง
        f = RepairFilter.from_args({"partner": " ช่าง  นอก "})
        assert f.partner == "ช่าง นอก" and f.state == "all" and f.to_args()["partner"] == "ช่าง นอก"


def test_forward_needs_edit_permission(app, client, make_user, two):  # noqa: F811
    from tests.test_core_cases import _role
    with app.app_context():
        _role("LOOKER", ("repairs", "view"))
    make_user("looker", "LOOKER")
    login(client, "looker")
    assert "data-forward" not in client.get("/repairs").get_data(as_text=True)
    assert post(client, "/repairs/bulk-receive", {"repair_ids": [str(two["jobs"][0])]}).status_code == 403


def test_stock_cards_open_their_devices(app, client, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    with app.app_context():
        rs.bulk_forward([j1], "ช่าง นอก", None, two["user"])
        rs.bulk_close([j2], _status("CLOSED_PASS"), None, two["user"], True)
        want = {"here": {j2, j3}, "todo": {j3}, "partner": {j1}, "fixed": {j2}}
        totals = stock.totals()
        assert {k: totals[k] for k in want} == {k: len(v) for k, v in want.items()}
    login(client, "staff1")
    for state, ids in want.items():
        page = client.get(f"/stock?state={state}").get_data(as_text=True)
        table = page.split("<tbody>")[-1]
        assert {int(i) for i in re.findall(r'href="/repairs/(\d+)"', table)} == ids, state
        assert page.count('aria-current="true"') == 1 and 'style="' not in page
    page = client.get(f"/stock?state=here&customer_id={two['a']}").get_data(as_text=True)
    assert {int(i) for i in re.findall(r'href="/repairs/(\d+)"', page)} == {j2} and 'name="state" value="here"' in page
    assert client.get("/stock?state=bogus").status_code == 200
