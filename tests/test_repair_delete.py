"""ลบงานซ่อมจากรายการ (ไอคอนถังขยะ + modal ยืนยัน) — ลบแบบซ่อน: ข้อมูลยังอยู่ ค้นหาเจอ กู้คืนไม่ได้ รับเครื่องเดิมใหม่ไม่นับว่าซ้ำ"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.repairs import pdf_import
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair
from app.modules.repairs.services import RepairData
from tests.conftest import login, post
from tests.test_round4 import IMEIS, _closed_status, two  # noqa: F401


def _imei_of(app, repair_id):
    with app.app_context():
        return db.session.get(Repair, repair_id).device.imei1


def test_list_has_action_column_with_edit_and_trash(client, two):  # noqa: F811
    login(client, "root")
    page = client.get("/repairs").get_data(as_text=True)
    jid = two["jobs"][0]
    assert ">Action</th>" in page and 'id="delete-modal"' in page
    assert f'href="/repairs/{jid}/edit"' not in page and "bi-pencil" in page  # ดินสอ = หน้างานเดียวกับเลขงาน
    assert f'data-delete-url="/repairs/{jid}/delete"' in page and "bi-trash3" in page
    assert "ยืนยันว่าจะลบงานนี้ ใช่ไหม?" in page


def test_staff_can_delete_by_default(app, client, two):  # noqa: F811
    login(client, "staff1")  # คนรับงาน/QC ลบงานได้ (ค่าเริ่มต้น)
    page = client.get("/repairs").get_data(as_text=True)
    assert "bi-pencil" in page and "data-delete-url" in page and 'id="delete-modal"' in page
    r = post(client, f"/repairs/{two['jobs'][0]}/delete", {"next": "/repairs"}, token_page="/repairs")
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Repair, two["jobs"][0]).deleted_at is not None


def test_no_trash_without_delete_permission(app, client, make_user, two):  # noqa: F811
    from tests.test_core_cases import _role
    with app.app_context():
        _role("EDITOR_ONLY", ("repairs", "view"), ("repairs", "edit"))
    make_user("editor1", "EDITOR_ONLY")
    login(client, "editor1")
    page = client.get("/repairs").get_data(as_text=True)
    assert "bi-pencil" in page and "data-delete-url" not in page and "bulk-delete" not in page
    detail = client.get(f"/repairs/{two['jobs'][0]}").get_data(as_text=True)
    assert "data-delete-url" not in detail
    r = post(client, f"/repairs/{two['jobs'][0]}/delete", {"next": "/repairs"}, token_page="/repairs")
    assert r.status_code == 403
    r = post(client, "/repairs/bulk-delete", {"repair_ids": str(two["jobs"][0])}, token_page="/repairs")
    assert r.status_code == 403


def test_trash_button_on_job_page(app, client, two):  # noqa: F811
    login(client, "root")
    jid = two["jobs"][0]
    page = client.get(f"/repairs/{jid}").get_data(as_text=True)
    assert f'data-delete-url="/repairs/{jid}/delete"' in page and 'id="delete-modal"' in page
    r = post(client, f"/repairs/{jid}/delete", {"next": f"/repairs/{jid}?"}, token_page=f"/repairs/{jid}")
    assert r.status_code == 302 and r.headers["Location"].endswith("/repairs")  # ลบจากหน้างาน → กลับรายการ


def test_bulk_delete_selected_jobs(app, client, two):  # noqa: F811
    login(client, "root")
    page = client.get("/repairs").get_data(as_text=True)
    assert 'id="bulk-delete-modal"' in page and 'formaction="/repairs/bulk-delete' in page
    a1, a2, b1 = two["jobs"]
    with app.app_context():
        rs.change_status(b1, _closed_status().id, None, db.session.get(Repair, b1).version, two["user"], True)
    assert f'value="{b1}" form="bulk-close"' in client.get("/repairs?state=all").get_data(as_text=True)  # งานปิดแล้วก็ลบได้
    r = client.post("/repairs/bulk-delete?state=all", data={
        "csrf_token": __import__("tests.conftest", fromlist=["csrf_token"]).csrf_token(client, "/repairs"),
        "repair_ids": [str(a1), str(b1)]})
    assert r.status_code == 302 and "state=all" in r.headers["Location"]
    with app.app_context():
        assert db.session.get(Repair, a1).deleted_at and db.session.get(Repair, b1).deleted_at
        assert db.session.get(Repair, a2).deleted_at is None
        done, problems = rs.bulk_delete([a1], two["user"])
        assert done == [] and "ถูกลบไปแล้ว" in problems[0]


def test_bulk_delete_everything_matching_filter(app, client, two):  # noqa: F811
    login(client, "root")
    from tests.conftest import csrf_token
    r = client.post("/repairs/bulk-delete?q=Alpha+Co", data={
        "csrf_token": csrf_token(client, "/repairs"), "all_filtered": "1"})
    assert r.status_code == 302
    with app.app_context():
        gone = {rid for rid in two["jobs"] if db.session.get(Repair, rid).deleted_at}
    assert gone == set(two["jobs"][:2])  # เฉพาะงานของบริษัท A ตามตัวกรอง


def test_delete_hides_from_list_but_search_finds_it(app, client, two):  # noqa: F811
    login(client, "root")
    jid = two["jobs"][0]
    with app.app_context():
        code = db.session.get(Repair, jid).repair_code
    r = post(client, f"/repairs/{jid}/delete", {"next": "/repairs?state=all"}, token_page="/repairs")
    assert r.status_code == 302 and r.headers["Location"].endswith("/repairs?state=all")
    with app.app_context():
        rep = db.session.get(Repair, jid)
        assert rep.deleted_at is not None and rep.deleted_by_id == two["user"]  # ข้อมูลยังอยู่
    assert "ลบงาน" in client.get("/repairs").get_data(as_text=True)  # ข้อความแจ้งผล (แสดงครั้งเดียว)
    for url in ("/repairs", "/repairs?state=all", f"/repairs?customer_id={two['a']}"):
        assert code not in client.get(url).get_data(as_text=True), url
    found = client.get(f"/repairs?q={code}").get_data(as_text=True)
    assert code in found and "ลบแล้ว" in found and f'data-delete-url="/repairs/{jid}/delete"' not in found
    found = client.get(f"/repairs?q={IMEIS[0]}").get_data(as_text=True)
    assert code in found  # ค้นด้วย IMEI ก็เจอ
    detail = client.get(f"/repairs/{jid}").get_data(as_text=True)
    assert "งานนี้ถูกลบแล้ว (ไม่ใช้งาน)" in detail and f"/repairs/{jid}/edit" not in detail


def test_deleted_job_cannot_be_changed_or_restored(app, client, two):  # noqa: F811
    login(client, "root")
    jid = two["jobs"][1]
    with app.app_context():
        rs.delete_repair(jid, two["user"])
        rep = db.session.get(Repair, jid)
        with pytest.raises(ValidationError, match="ถูกลบไปแล้ว"):
            rs.delete_repair(jid, two["user"])  # ลบซ้ำไม่ได้ (ไม่มีทางกู้คืน)
        with pytest.raises(ValidationError, match="ถูกลบแล้ว"):
            rs.add_note(jid, "ทดสอบ", two["user"])
        with pytest.raises(ValidationError, match="ถูกลบแล้ว"):
            rs.change_status(jid, _closed_status().id, None, rep.version, two["user"], True)
    r = client.get(f"/repairs/{jid}/edit")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/repairs/{jid}")
    done, problems = None, None
    with app.app_context():
        done, problems = rs.bulk_close([jid], _closed_status().id, None, two["user"], True)
    assert done == [] and "งานถูกลบแล้ว" in problems[0]


def test_same_device_can_be_received_again_without_duplicate_warning(app, two):  # noqa: F811
    jid = two["jobs"][2]
    with app.app_context():
        device_id = db.session.get(Repair, jid).device_id
        assert [r.id for r in rs.open_repairs_for_device(device_id)] == [jid]  # ยังไม่ลบ → นับว่ามีงานค้าง
        rs.delete_repair(jid, two["user"])
        assert rs.open_repairs_for_device(device_id) == []
        new = rs.create_repair(two["b"], device_id, RepairData(problem_description="จอแตก"), two["user"])
        assert new.id != jid and new.deleted_at is None  # เปิดเป็นงานใหม่ ไม่ต้องยืนยันว่าซ้ำ


def test_same_pdf_document_can_be_received_again(app, two):  # noqa: F811
    with app.app_context():
        d = ds.create_device(two["a"], DeviceData(brand_id=two["brand"], model_id=two["m15"],
                                                  imei1="356938035643809"), two["user"])
        rep = rs.create_repair(two["a"], d.id, RepairData(problem_description="จอแตก"), two["user"],
                               external_ref="SR-DEL-0001")
        with pytest.raises(ValidationError, match="รับเข้าระบบแล้ว"):
            pdf_import.ensure_new("SR-DEL-0001")
        rs.delete_repair(rep.id, two["user"])
        pdf_import.ensure_new("SR-DEL-0001")  # เอกสารเดิมรับเข้าใหม่ได้
        again = rs.create_repair(two["a"], d.id, RepairData(problem_description="จอแตก"), two["user"],
                                 external_ref="SR-DEL-0001")
        old = db.session.get(Repair, rep.id)
        assert old.external_ref is None and old.deleted_ref == "SR-DEL-0001" and again.external_ref == "SR-DEL-0001"
        ids = db.session.execute(select(Repair.id).where(
            (Repair.external_ref == "SR-DEL-0001") | (Repair.deleted_ref == "SR-DEL-0001"))).scalars().all()
        assert sorted(ids) == sorted([rep.id, again.id])


def test_deleted_jobs_not_counted(app, client, two):  # noqa: F811
    with app.app_context():
        before = sum(n for _, n in rs.status_counts()[0])
        rs.delete_repair(two["jobs"][0], two["user"])
        assert sum(n for _, n in rs.status_counts()[0]) == before - 1
        assert rs.open_count_by_customer([two["a"]]) == {two["a"]: 1}


def test_delete_rejects_external_next_url(client, two):  # noqa: F811
    login(client, "root")
    r = post(client, f"/repairs/{two['jobs'][0]}/delete", {"next": "https://evil.example/x"}, token_page="/repairs")
    assert r.status_code == 302 and r.headers["Location"].endswith("/repairs")


def test_staff_overview_shows_no_price(app, client, two):  # noqa: F811
    """คนรับงาน/QC ไม่เห็นราคาเลย — หน้าภาพรวม (ตารางสถานะ) ไม่มีคอลัมน์ค่าซ่อม และประวัติไม่แสดงการแก้ราคา"""
    jid = two["jobs"][0]
    with app.app_context():
        rep = db.session.get(Repair, jid)
        rs.set_actual_price(jid, "2100", rep.version, two["user"], True)
    login(client, "staff1")
    page = client.get("/").get_data(as_text=True)
    assert "ค่าซ่อม" not in page and "฿2,100" not in page and "2,100" not in page
    detail = client.get(f"/repairs/{jid}").get_data(as_text=True)
    assert "แก้ราคาซ่อมจริง" not in detail and "2100" not in detail and "2,100" not in detail
    admin = app.test_client()
    login(admin, "root")
    assert "฿2,100" in admin.get("/").get_data(as_text=True)
    assert "แก้ราคาซ่อมจริง" in admin.get(f"/repairs/{jid}").get_data(as_text=True)
