"""คนปิดงาน (รายชื่อ + เลือกตอนปิด), modal ยืนยันนำเข้า, บล็อกสีฟ้าของข้อมูลนำเข้า, ภาพรวมแบบการ์ดของแอดมินสูงสุด"""
from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.master_data import services as master
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs.models import ImportBatch, Repair
from tests.conftest import login
from tests.test_round4 import post, two  # noqa: F401


def _status(code):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


def _get(client, url):
    r = client.get(url)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)


def _column(page, key):
    part = page[page.index(f'aria-labelledby="kb-{key}"'):]
    return part[:part.index("</section>")]


def _names(html):
    return re.findall(r'<h3 class="kb-name"><a[^>]*>([^<]+)<', html)


def test_closer_list_and_close_one_job(app, client, two):  # noqa: F811
    login(client, "root")
    post(client, "/master-data/closer", {"name": "สมชาย ปิดงาน"})
    page = _get(client, "/master-data/closer")
    assert "สมชาย ปิดงาน" in page and 'href="/master-data/closer"' in _get(client, "/master-data/qc")
    with app.app_context():
        cid = master.named_list("closer")[0].id
        closed, rid = _status("CLOSED_PASS").id, two["jobs"][0]
        version = db.session.get(Repair, rid).version
    page = _get(client, f"/repairs/{rid}")
    assert f'<option value="{cid}">สมชาย ปิดงาน</option>' in page
    post(client, f"/repairs/{rid}/status", {"status_id": closed, "version": version, "closer_id": cid}, token_page=f"/repairs/{rid}")
    page = _get(client, f"/repairs/{rid}")
    assert re.search(r"<dt>คนปิดงาน</dt><dd>สมชาย ปิดงาน</dd>", page)
    with app.app_context():
        r = db.session.get(Repair, rid)
        assert r.closer_id == cid
        log = db.session.execute(select(AuditLog).where(AuditLog.entity_type == "repair", AuditLog.entity_id == str(rid))
                                 .order_by(AuditLog.id.desc())).scalars().first()
        assert log.after_data["closer"] == "สมชาย ปิดงาน"
        r = rs.change_status(rid, _status("RECEIVED").id, "ยังเสีย", r.version, two["user"], True, cid)
        assert r.closer_id is None  # เปิดงานอีกครั้ง → ล้าง


def test_close_without_or_with_bad_closer(app, two):  # noqa: F811
    with app.app_context():
        closed = _status("CLOSED_PASS").id
        c = master.create_named("closer", "คนเก่า")
        master.update_named("closer", c.id, "คนเก่า", False)
        rid = two["jobs"][0]
        for bad in (c.id, 999999):
            with pytest.raises(ValidationError):
                rs.change_status(rid, closed, None, db.session.get(Repair, rid).version, two["user"], True, bad)
            with pytest.raises(ValidationError):
                rs.bulk_close([rid], closed, None, two["user"], True, bad)
        assert db.session.get(Repair, rid).closed_at is None
        assert rs.change_status(rid, closed, None, db.session.get(Repair, rid).version, two["user"], True).closer_id is None


def test_bulk_close_with_closer(app, client, two):  # noqa: F811
    with app.app_context():
        cid, closed = master.create_named("closer", "ปิดรวม").id, _status("CLOSED_PASS").id
    login(client, "root")
    assert 'name="closer_id"' in _get(client, "/repairs")
    post(client, "/repairs/bulk-close", {"repair_ids": [str(i) for i in two["jobs"][:2]], "status_id": closed, "closer_id": cid},
         token_page="/repairs")
    with app.app_context():
        assert [db.session.get(Repair, i).closer_id for i in two["jobs"]] == [cid, cid, None]


def test_imported_job_is_blue(app, client, two):  # noqa: F811
    login(client, "root")
    rid = two["jobs"][0]
    assert "blue-block" not in _get(client, f"/repairs/{rid}")
    with app.app_context():
        b = ImportBatch(source="CSV", created_by_id=two["user"])
        db.session.add(b)
        db.session.flush()
        db.session.get(Repair, rid).import_batch_id = b.id
        db.session.commit()
    page = _get(client, f"/repairs/{rid}")
    assert 'src-block' in page and "นำเข้าจากชีต" in page and "ข้อมูลต้นฉบับ" in page
    assert page.index("ข้อมูลต้นฉบับ") < page.index("ข้อมูลของร้าน")  # ต้นฉบับอยู่บน ของร้านอยู่ล่าง


def test_import_asks_in_modal(app, client, two):  # noqa: F811
    login(client, "root")
    text = "รุ่น\tSN\tอาการ\niPhone 13\tSNMODAL001\tจอแตก"
    page = post(client, "/repairs/import", {"action": "preview", "sheet_text": text, "customer_id": two["a"]}).get_data(as_text=True)
    if 'id="import-go"' not in page:
        pytest.fail(re.sub(r"<[^>]+>|\s+", " ", page[page.index('id="import-preview"'):])[:1500])
    assert 'data-bs-target="#import-modal"' in page and page.count('name="action" value="import"') == 1
    modal = page[page.index('id="import-modal"'):]
    assert modal.index('value="import"') < modal.index("</form>")  # ปุ่มยืนยันอยู่ในฟอร์มนำเข้า


def test_board_for_super_admin(app, client, two):  # noqa: F811
    with app.app_context():
        r = db.session.get(Repair, two["jobs"][0])
        rs.set_actual_price(r.id, "1500", r.version, two["user"], True)
        rs.change_status(r.id, _status("CLOSED_PASS").id, None, db.session.get(Repair, r.id).version, two["user"], True)
    login(client, "root")
    assert "ov-table2" in _get(client, "/")  # ค่าเริ่มต้น = ตาราง
    page = _get(client, "/?view=board")
    assert "ov-table2" not in page and 'style="' not in page
    assert _names(_column(page, "done")) == ["Alpha Co"] and "฿1,500" in _column(page, "done")
    assert sorted(_names(_column(page, "waiting"))) == ["Alpha Co", "Beta Co"] and _names(_column(page, "repairing")) == []
    link = re.search(r'stretched-link" href="([^"]+)">Alpha Co', _column(page, "done")).group(1).replace("&amp;", "&")
    jobs = _get(client, link)  # กดเข้าไป → งานของบริษัทนั้นในกลุ่มนั้น แบบตาราง
    assert "ov-table2" in jobs and "kb-board" not in jobs
    cards = _get(client, f"/?customer_id={two['a']}&view=cards")
    assert len(_names(cards)) == 2 and "kb-grid" in cards and "view=cards" in cards
    table = _get(client, f"/?customer_id={two['a']}")
    assert "ov-table2" in table and "kb-grid" not in table
    assert "kb-board" in _get(client, "/?view=board&date_from=2000-01-01")


def test_other_roles_keep_table(app, client, two, staff):  # noqa: F811
    login(client, "staff1")
    for url in ("/", "/?view=cards", f"/?customer_id={two['a']}"):
        page = _get(client, url)
        assert "ov-table2" in page and "kb-" not in page
