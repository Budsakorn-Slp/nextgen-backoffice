"""รอบ 10 — บั๊กที่พบใน commit ede8297 (เอกสารส่งออก ใบปะหน้ากล่อง ล็อต + ลำดับ เปลี่ยนสถานะทีละหลายงาน ค่าช่าง)"""
from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook

from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.repairs import services as rs
from app.modules.repairs import sheet_import as si
from app.modules.repairs import stock
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair
from app.modules.wages import export as wage_export
from app.modules.wages import services as wages
from tests.conftest import login, make_closer, post
from tests.test_round4 import _closed_status, two  # noqa: F401
from tests.test_wages import _items

HEAD = "ลำดับ\tรุ่น\tSN\tIMEI\tอาการ"


# ---------------------------------------------------------------- R10-01 เปลี่ยนสถานะ / ปิด / ลบ หลายงาน: กลับไปหน้าเดิม
@pytest.mark.parametrize("back", ["/\t/evil.example", "/\n/evil.example", "//evil.example", "/\\evil.example",
                                  "https://evil.example"])
def test_r1001_bulk_back_stays_inside_the_site(app, client, two, back):  # noqa: F811
    login(client, "root")
    r = post(client, "/repairs/bulk-status", {"back": back, "to_status_id": ""}, token_page="/repairs")
    assert r.status_code == 302 and r.headers["Location"].split("?")[0] == "/repairs", r.headers["Location"]


def test_r1001b_bulk_back_returns_to_overview(client, two):  # noqa: F811
    login(client, "root")
    r = post(client, "/repairs/bulk-status", {"back": "/?tab=open&page=2", "to_status_id": ""}, token_page="/repairs")
    assert r.headers["Location"] == "/?tab=open&page=2"


# ---------------------------------------------------------------- R10-02 พารามิเตอร์ใน URL ชนกับชื่อที่ระบบใช้เอง
@pytest.mark.parametrize("url", [
    "/master-data?endpoint=x", "/master-data/shop?kind=qc", "/master-data/statuses?endpoint=x",
    "/master-data/shop?_external=1&_scheme=javascript", "/master-data?_method=POST&_anchor=x",
    "/repairs/summary?fmt=png", "/repairs/summary?to=gsheet", "/repairs/summary?endpoint=x",
    "/repairs/summary?_external=1&_scheme=javascript"])
def test_r1002_reserved_query_names_do_not_break_pages(client, two, url):  # noqa: F811
    login(client, "root")
    r = client.get(url)
    assert r.status_code == 200
    assert "javascript://" not in r.get_data(as_text=True)


def test_r1002b_bulk_with_reserved_query_names(client, two):  # noqa: F811
    login(client, "root")
    r = post(client, "/repairs/bulk-status?endpoint=x&_external=1&state=open", {"to_status_id": ""}, token_page="/repairs")
    assert r.status_code == 302 and r.headers["Location"].startswith("/repairs?") and "state=open" in r.headers["Location"]


# ---------------------------------------------------------------- R10-03 ตัวเลขแปลก ๆ
@pytest.mark.parametrize("no", ["²", "①", "99999999999"])
def test_r1003_odd_sequence_numbers_do_not_crash_import(app, two, no):  # noqa: F811
    with app.app_context():
        text = f"{HEAD}\n{no}\t15 Plus\tSNODD1\t\tจอแตก\n5\t15 Plus\tSNODD2\t\tจอแตก"
        result = si.run(text, two["a"], None, None, two["user"])
        assert len(result.created) == 2 and not result.failed
        assert db.session.get(Repair, result.created[0][0]).sheet_seq == 1  # อ่านเลขไม่ได้ → ใช้ลำดับแถว
        assert db.session.get(Repair, result.created[1][0]).sheet_seq == 5


@pytest.mark.parametrize("path, data", [
    ("/repairs/bulk-status", {"repair_ids": ["²"]}), ("/repairs/bulk-close", {"repair_ids": ["²"]}),
    ("/repairs/bulk-delete", {"repair_ids": ["²"]})])
def test_r1003b_odd_ids_do_not_crash_bulk(client, two, path, data):  # noqa: F811
    login(client, "root")
    assert post(client, path, data, token_page="/repairs").status_code == 302


# ---------------------------------------------------------------- R10-04 Excel ค่าช่าง: ชื่อที่ขึ้นต้นด้วย = ต้องไม่กลายเป็นสูตร
def test_r1004_wage_export_has_no_formulas(app, client, two):  # noqa: F811
    jid = two["jobs"][0]
    cid = make_closer(app, "=1+1")
    with app.app_context():
        db.session.get(Customer, two["a"]).full_name = '=HYPERLINK("http://evil.example","x")'
        db.session.commit()
        r = db.session.get(Repair, jid)
        rs.change_status(jid, _closed_status().id, None, r.version, two["user"], True, cid)
        today = local_today()
        data = wage_export.build(wages.income(today, cid, today), "x")
    cells = [c for ws in load_workbook(io.BytesIO(data)) for row in ws.iter_rows() for c in row]
    assert not [c.coordinate for c in cells if c.data_type == "f"]
    assert any("HYPERLINK" in str(c.value) for c in cells)  # ข้อความยังอยู่ครบ


# ---------------------------------------------------------------- R10-05 ประกันหน้าจอ: งานบอร์ด / Touch ID ไม่ใช่งานหน้าจอ
class _Item:
    fault_type = None

    def __init__(self, d):
        self.description = d


class _Job:
    def __init__(self, *items, problem=""):
        self.items, self.problem_description = [_Item(i) for i in items], problem


@pytest.mark.parametrize("name, screen", [
    ("เปลี่ยนหน้าจอ", True), ("เปลี่ยนกระจกจอ (ลอกจอ)", True), ("จอทัชไม่ได้", True), ("LCD", True),
    ("Touch screen", True), ("ทัชไม่ติด", True),
    ("ซ่อมบอร์ด เสียหายปานกลาง (Connector, Flash, ROM, RAM, Touch IC, เปลี่ยนอะไหล่)", False),
    ("Face ID / Touch ID ใช้ไม่ได้", False), ("เปลี่ยนแบตเตอรี่", False)])
def test_r1005_screen_job_detection(name, screen):
    assert stock.is_screen_job(_Job(name)) is screen
    assert stock.is_screen_job(_Job(problem=name)) is screen


# ---------------------------------------------------------------- R10-06 STAFF ไม่เห็นราคาในหน้าใหม่ทุกหน้า
def test_r1006_staff_sees_no_price_on_new_pages(app, client, two):  # noqa: F811
    jid = two["jobs"][0]
    with app.app_context():
        _items(jid, [(two["screen"], 2600)], two["user"])
    login(client, "root")
    assert "2,600" in client.get(f"/repairs/{jid}").get_data(as_text=True)  # มีราคาจริง คนมีสิทธิ์เห็น
    client = app.test_client()
    login(client, "staff1")
    for url in ("/", "/?view=board", "/?view=cards", "/repairs", f"/repairs/{jid}", "/repairs/box-labels",
                f"/repairs/{jid}/box-label", f"/repairs/{jid}/box-label/print", f"/repairs/box-labels/batch?ids={jid}",
                f"/repairs/box-labels/print?ids={jid}"):
        r = client.get(url)
        assert r.status_code == 200, url
        html = r.get_data(as_text=True)
        assert "2,600" not in html and "2600" not in html, url
    for url in ("/wages", "/wages/export.xlsx", "/repairs/summary", "/repairs/summary/print", "/repairs/summary.xlsx",
                "/repairs/summary.csv", "/master-data/price-list"):
        assert client.get(url).status_code == 403, url


# ---------------------------------------------------------------- R10-07 รายงานการซ่อม / ใบปะหน้า: ข้อความถูก escape
def test_r1007_case_report_text_is_escaped_and_limited(app, client, two):  # noqa: F811
    jid = two["jobs"][0]
    login(client, "root")
    post(client, f"/repairs/{jid}/case-report", {"damage": "<script>alert(1)</script>"}, token_page=f"/repairs/{jid}")
    with app.app_context():
        code = db.session.get(Repair, jid).repair_code
        assert "script" in db.session.get(Repair, jid).case_report["damage"]
    for url in (f"/repairs/{jid}", f"/repairs/summary/print?doc_type=case&job={code}&status=all"):
        html = client.get(url).get_data(as_text=True)
        assert "&lt;script&gt;alert(1)" in html and "<script>alert(1)" not in html, url
    post(client, f"/repairs/{jid}/case-report", {"damage": "ก" * 2001}, token_page=f"/repairs/{jid}")
    with app.app_context():
        assert "script" in db.session.get(Repair, jid).case_report["damage"]  # ยาวเกิน = ไม่บันทึกทับ
