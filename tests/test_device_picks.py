"""เมนู Export: เลือกรายเครื่องเอง ข้ามล็อต / บริษัท / สถานะ (picks=1.2.3) — ใบสรุป ใบตรวจรับเครื่อง ใบปะหน้ากล่อง"""
from __future__ import annotations

import re

import pytest

from app.extensions import db
from app.modules.repairs import services as rs
from app.modules.repairs.filters import PICKS_MAX, parse_picks
from app.modules.repairs.models import Repair
from tests.conftest import login
from tests.test_round4 import _closed_status, two  # noqa: F401


def _imeis(app, ids):
    with app.app_context():
        return [db.session.get(Repair, i).device.imei1 for i in ids]


def _sheet(page: str) -> str:
    return page.split("data-fit-sheet")[1]


def test_parse_picks():
    assert parse_picks("12.15.12.x..²,80") == (12, 15, 80)
    assert parse_picks(None) == parse_picks("") == parse_picks("abc") == ()
    assert len(parse_picks(".".join(str(i) for i in range(1, 900)))) == PICKS_MAX


def test_summary_of_picked_devices(app, client, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    i1, i2, i3 = _imeis(app, two["jobs"])
    login(client, "root")
    # งานยังไม่ปิด + วันที่ในฟอร์มไม่ตรง: เลือกเองต้องได้ครบ ไม่สนเงื่อนไขอื่น
    url = f"/repairs/summary?cols_set=1&cols=sn&date_from=2020-01-01&date_to=2020-01-02&customer_id={two['b']}&picks={j1}.{j3}"
    page = client.get(url).get_data(as_text=True)
    sheet = _sheet(page)
    assert i1 in sheet and i3 in sheet and i2 not in sheet and 'style="' not in page
    assert f'name="picks" value="{j1}.{j3}"' in page and f'data-pick-remove="{j3}"' in page
    assert 'value="2020-01-01"' in page and f'<option value="{two["b"]}" selected>' in page  # เงื่อนไขเดิมยังอยู่ในฟอร์ม
    sheet = _sheet(client.get(f"/repairs/summary?picks={j1}.{j2}").get_data(as_text=True))
    assert "Alpha Co" in sheet  # บริษัทเดียวกันหมด → ขึ้นหัวเอกสาร
    assert i1 in client.get(f"/repairs/summary/print?picks={j1}").get_data(as_text=True)
    assert i2 not in client.get(f"/repairs/summary.csv?picks={j1}").get_data(as_text=True)
    assert client.get(f"/repairs/summary.xlsx?picks={j1}.{j3}").status_code == 200
    assert i1 in client.get(f"/repairs/summary?doc_type=deliver&picks={j1}").get_data(as_text=True)
    with app.app_context():
        rs.bulk_delete([j1], two["user"])
    page = client.get(f"/repairs/summary?picks={j1}").get_data(as_text=True)
    assert i1 not in page and "data-pick-clear" in page


def test_intake_report_and_labels_of_picked_devices(app, client, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    login(client, "root")
    page = client.get(f"/repairs/intake-report?picks={j1}.{j2}").get_data(as_text=True)
    assert {int(i) for i in re.findall(r'name="ids" value="(\d+)" checked', page)} == {j1, j2} and "data-single" in page
    r = client.get(f"/repairs/intake-report/preview?picks={j1}.{j3}&ids={j1}&ids={j3}")
    assert r.status_code == 302 and f"picks={j1}.{j3}" in r.headers["Location"]  # หลายบริษัท → กลับมาที่เลือกไว้เดิม
    page = client.get(f"/repairs/box-labels?picks={j1}.{j3}").get_data(as_text=True)
    assert {int(i) for i in re.findall(r'name="ids" value="(\d+)"[^>]*checked', page)} == {j1, j3}


def test_device_picker_list(app, client, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    _, i2, _ = _imeis(app, two["jobs"])
    with app.app_context():
        rs.bulk_close([j2], _closed_status().id, None, two["user"], True)
        rs.bulk_forward([j1], "ช่าง นอก", None, two["user"])
    login(client, "root")

    def ids(query):
        page = client.get("/repairs/device-picker?" + query).get_data(as_text=True)
        assert 'style="' not in page
        return {int(i) for i in re.findall(r'id="pick-(\d+)"', page)}
    assert ids("") == {j1, j2, j3}  # ทุกสถานะ รวมปิดแล้วและส่งต่อ
    assert ids(f"q={i2}") == {j2} and ids(f"customer_id={two['b']}") == {j3}
    assert ids(f"only=1&picks={j1}.{j3}") == {j1, j3} and ids("only=1&picks=") == set()
    assert client.get("/repairs/device-picker?page=abc&batch_id=x&status_id=²").status_code == 200


@pytest.mark.parametrize("url", ["/repairs/summary", "/repairs/intake-report", "/repairs/box-labels"])
def test_every_export_tab_offers_the_picker(client, two, url):  # noqa: F811
    login(client, "root")
    page = client.get(url).get_data(as_text=True)
    assert 'data-bs-target="#device-picker"' in page and "device_picker.js" in page and page.count("data-pick-form") == 1
    assert client.get(url + "?picks=99999999").status_code == 200
