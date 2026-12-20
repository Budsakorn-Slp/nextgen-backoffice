"""รอบ 7 (6213cf6 … fabdf92): เคสละเอียดของการลบงาน/ลบหลายงาน · ช่าง · ตารางแก้ไขก่อนนำเข้า · แถว Lot ·
แม่แบบบทบาท · แบ่งหน้า · ลบผู้ใช้ — เฉพาะกรณีที่ test_repair_delete / test_round6 / test_user_delete ยังไม่ครอบ"""
from __future__ import annotations

import io
import re
from datetime import date

import pytest
from sqlalchemy import func, select

from app.core.exceptions import ServiceError
from app.core.i18n import translate
from app.core.permissions_catalog import ROLE_TEMPLATES
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.repairs import import_lots, sheet_import as si, stock
from app.modules.repairs import services as rs
from app.modules.repairs.models import ImportBatch, Repair, RepairAttachment, RepairNote
from app.modules.users import services as us
from app.modules.users.models import User
from tests.conftest import csrf_token, login, make_closer, media_file, post
from tests.test_round4 import IMEIS, _closed_status, two  # noqa: F401
from tests.test_round6 import SHEET, _count, _fields, _more_jobs, _submit, _text, preview  # noqa: F401

THAI = re.compile("[ก-ฺเ-๛]")
HEADER = "ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\tORI/NON\tร้านซ่อม\tหมายเหตุ"


def _rep(app, rid):
    with app.app_context():
        r = db.session.get(Repair, rid)
        return {"code": r.repair_code, "version": r.version, "status": r.status_id, "tech": r.technician_id,
                "active": r.is_active, "problem": r.problem_description, "price": r.actual_price}


def _active(app):
    with app.app_context():
        return set(db.session.execute(select(Repair.id).where(Repair.is_active.is_(True))).scalars())


def _bulk(client, url, **data):
    return client.post(url, data={"csrf_token": csrf_token(client, "/repairs"), **data})


def _import(client, text, customer_id, action="preview", **extra):
    return client.post("/repairs/import", data={"csrf_token": csrf_token(client, "/repairs/import"),
                                                "sheet_text": text, "customer_id": customer_id, "action": action, **extra})


def _close(rid, user):
    rs.change_status(rid, _closed_status().id, None, db.session.get(Repair, rid).version, user, True)


def _imported():
    """งานที่มาจากการนำเข้า (ต้องอยู่ใน app context)"""
    return list(db.session.execute(select(Repair).where(Repair.import_batch_id.isnot(None))
                                   .order_by(Repair.id)).unique().scalars())


# ================================================================ DEL — ลบงาน
def test_del_01_every_action_on_deleted_job_is_refused(app, client, two):  # noqa: F811
    """ยิงทุก action ของหน้างานตรง ๆ (ข้ามหน้าเว็บ) ใส่งานที่ลบแล้ว → ไม่มีอะไรเปลี่ยน"""
    jid = two["jobs"][0]
    with app.app_context():
        note_id = rs.add_note(jid, "โน้ตเดิม", two["user"]).id
        f, name = media_file()
        rs.add_attachments(jid, [(name, f.read())], two["user"])
        att_id = db.session.execute(select(RepairAttachment.id)).scalar_one()
        rs.delete_repair(jid, two["user"])
        closed = _closed_status().id
    before = _rep(app, jid)
    login(client, "root")
    v = before["version"]
    u = f"/repairs/{jid}"
    calls = [
        (f"{u}/status", {"status_id": closed, "version": v}),
        (f"{u}/status", {"status_id": closed, "version": v, "close_files": media_file()}),
        (f"{u}/technician", {"technician_id": make_closer(app), "version": v}),
        (f"{u}/items", {"fault_ids": str(two["screen"]), "version": v}),
        (f"{u}/price", {"actual_price": "999", "version": v}),
        (f"{u}/notes", {"body": "แอบเพิ่ม"}),
        (f"{u}/notes/{note_id}", {"body": "แอบแก้"}),
        (f"{u}/notes/{note_id}/delete", {}),
        (f"{u}/attachments", {"files": media_file(), "kind": "PHOTO"}),
        (f"{u}/attachments/{att_id}/delete", {}),
        (f"{u}/edit", {"version": v, "problem_description": "แอบแก้"}),
    ]
    for url, data in calls:
        r = client.post(url, data={"csrf_token": csrf_token(client, "/repairs"), **data},
                        content_type="multipart/form-data")
        assert r.status_code == 302, url
    assert _rep(app, jid) == before
    with app.app_context():
        assert db.session.execute(select(RepairNote.body)).scalars().all() == ["โน้ตเดิม"]
        assert db.session.execute(select(func.count(RepairAttachment.id))
                                  .where(RepairAttachment.deleted_at.is_(None))).scalar_one() == 1


def test_del_02_deleted_job_page_is_read_only(app, client, two):  # noqa: F811
    jid = two["jobs"][0]
    with app.app_context():
        rs.delete_repair(jid, two["user"])
    login(client, "root")
    page = _text(client, f"/repairs/{jid}")
    for action in ("status", "technician", "items", "notes", "attachments", "delete"):
        assert f'/repairs/{jid}/{action}"' not in page, action
    assert "ลบเมื่อ" in page and "Root" in page


def test_del_17_deleted_job_page_has_no_price_box(app, client, two):  # noqa: F811
    jid = two["jobs"][0]
    with app.app_context():
        rs.delete_repair(jid, two["user"])
    login(client, "root")
    assert 'name="actual_price"' not in _text(client, f"/repairs/{jid}")


def test_del_03_stale_form_loses_to_delete(app, two):  # noqa: F811
    """คนหนึ่งเปิดหน้างานค้างไว้ อีกคนลบ → บันทึกไม่ได้ งานไม่กลับมา"""
    jid = two["jobs"][0]
    tech = make_closer(app)
    with app.app_context():
        version = db.session.get(Repair, jid).version
        rs.delete_repair(jid, two["user"])
        with pytest.raises(ServiceError):
            rs.assign_technician(jid, tech, version, two["user"], True)
        assert db.session.get(Repair, jid).is_active is False


@pytest.mark.parametrize("url", ["/repairs/export.csv?state=all", "/repairs/export.csv?state=all&q={code}",
                                 "/repairs/summary.csv?status=all"])
def test_del_04_exports_exclude_deleted(app, client, two, url):  # noqa: F811
    jid = two["jobs"][0]
    url = url.format(code=_rep(app, jid)["code"])
    login(client, "root")
    assert IMEIS[0] in client.get(url).get_data().decode("utf-8-sig")  # ก่อนลบมี (กันเทสผ่านเปล่า)
    with app.app_context():
        rs.delete_repair(jid, two["user"])
    body = client.get(url).get_data().decode("utf-8-sig")
    assert IMEIS[0] not in body
    assert "q=" in url or IMEIS[1] in body


def test_del_05_bulk_delete_respects_company_filter(app, client, two):  # noqa: F811
    """อันตรายสุด: "เลือกทุกงานตามตัวกรอง" + กรองบริษัท → ลบเฉพาะบริษัทนั้น (ทั้งลิงก์ในหน้าและปลายทาง)"""
    login(client, "root")
    page = _text(client, f"/repairs?customer_id={two['b']}")
    action = re.search(r'formaction="([^"]*bulk-delete[^"]*)"', page).group(1).replace("&amp;", "&")
    assert f"customer_id={two['b']}" in action
    assert re.search(r'data-total="(\d+)"', page).group(1) == "1"
    assert _bulk(client, action, all_filtered="1").status_code == 302
    assert _active(app) == set(two["jobs"][:2])


def test_del_06_bulk_delete_all_filtered_skips_closed_jobs(app, client, two):  # noqa: F811
    a1 = two["jobs"][0]
    with app.app_context():
        _close(a1, two["user"])
    login(client, "root")
    _bulk(client, "/repairs/bulk-delete?state=all", all_filtered="1")
    assert _active(app) == {a1}  # ข้อความบนหน้าบอก "ทุกงานที่ยังไม่ปิด"


def test_del_07_bulk_delete_bad_input(app, client, two):  # noqa: F811
    login(client, "root")
    everything = set(two["jobs"])
    r = _bulk(client, "/repairs/bulk-delete")
    assert r.status_code == 302 and _active(app) == everything
    _bulk(client, "/repairs/bulk-delete", repair_ids=["abc", "-1", "999999"])
    assert _active(app) == everything
    r = client.post("/repairs/bulk-delete", data={"csrf_token": csrf_token(client, "/repairs"),
                                                  "repair_ids": [str(i) for i in range(1, 502)]}, follow_redirects=True)
    assert "ไม่เกิน 500" in r.get_data(as_text=True) and _active(app) == everything  # เกินเพดาน → ไม่ลบบางส่วน
    one = str(two["jobs"][0])
    _bulk(client, "/repairs/bulk-delete", repair_ids=[one, one])
    assert _active(app) == everything - {two["jobs"][0]}
    with app.app_context():  # ส่งซ้ำ → audit แถวเดียว
        assert db.session.execute(select(func.count(AuditLog.id)).where(
            AuditLog.action == "DELETE", AuditLog.entity_type == "repair")).scalar_one() == 1


def test_del_08_bulk_mixed_result_is_reported(app, client, two):  # noqa: F811
    a1, a2, _ = two["jobs"]
    with app.app_context():
        rs.delete_repair(a1, two["user"])
    login(client, "root")
    _bulk(client, "/repairs/bulk-delete", repair_ids=[str(a1), str(a2)])
    page = _text(client, "/repairs")
    assert "ลบงานแล้ว 1 งาน" in page and "ลบไม่ได้ 1 งาน" in page and _rep(app, a1)["code"] in page


def test_del_09_delete_needs_csrf_post_and_login(app, client, two):  # noqa: F811
    login(client, "root")
    jid = two["jobs"][0]
    assert client.post(f"/repairs/{jid}/delete").status_code == 400
    assert client.post("/repairs/bulk-delete", data={"repair_ids": str(jid)}).status_code == 400
    assert client.get(f"/repairs/{jid}/delete").status_code == 405
    assert post(client, "/repairs/999999/delete").status_code == 302  # ไม่มีงานนี้ → แจ้งเตือน ไม่ 500
    guest = app.test_client()
    r = guest.post(f"/repairs/{jid}/delete", data={"csrf_token": csrf_token(guest)})
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert _active(app) == set(two["jobs"])


@pytest.mark.parametrize("bad", ["//evil.example", "javascript:alert(1)", "https:/repairs", "/repairs\\@evil.example",
                                 " /repairs", "/users"])
def test_del_10_next_url_never_leaves_repairs(client, two, bad):  # noqa: F811
    login(client, "root")
    r = post(client, f"/repairs/{two['jobs'][0]}/delete", {"next": bad}, token_page="/repairs")
    assert r.status_code == 302 and r.headers["Location"].startswith("/repairs")


def test_del_11_intake_ignores_deleted_job(app, client, two):  # noqa: F811
    """สแกนเครื่องที่งานเดิมถูกลบ → เจอเครื่อง แต่ไม่เตือนว่ามีงานค้าง และรับเข้าใหม่ได้ทันที"""
    login(client, "staff1")
    url = f"/repairs/api/lookup?q={IMEIS[0]}"
    assert len(client.get(url).get_json()["items"][0]["open"]) == 1
    with app.app_context():
        rs.delete_repair(two["jobs"][0], two["user"])
    item = client.get(url).get_json()["items"][0]
    assert item["open"] == [] and item["customer_id"] == two["a"]
    r = client.post("/repairs/new", data={
        "csrf_token": csrf_token(client, "/repairs/new"), "customer_id": two["a"], "brand_id": two["brand"],
        "model_id": two["m15"], "imei1": IMEIS[0], "problem_description": "จอแตก", "then": "view"})
    assert r.status_code == 302 and len(_active(app)) == 3


def test_del_12_photo_search_reaches_the_active_job(app, client, two, monkeypatch):  # noqa: F811
    """ถ่ายสติ๊กเกอร์เครื่องที่เคยลบงานแล้วรับใหม่ → งานใหม่ต้องอยู่ในผลที่เปิด"""
    from app.services import ocr
    jid = two["jobs"][0]
    with app.app_context():
        device_id = db.session.get(Repair, jid).device_id
        rs.delete_repair(jid, two["user"])
        new = rs.create_repair(two["a"], device_id, rs.RepairData(problem_description="จอแตก"), two["user"]).id
    login(client, "staff1")
    token = csrf_token(client, "/repairs")
    monkeypatch.setattr(ocr, "read_text", lambda raw: f"IMEI {IMEIS[0]}")
    out = client.post("/repairs/api/photo-search", data={"file": media_file()}, headers={"X-CSRFToken": token},
                      content_type="multipart/form-data").get_json()
    assert out["found"]
    assert out["url"] == f"/repairs/{new}" or f'href="/repairs/{new}"' in _text(client, out["url"])


def test_del_13_import_lot_progress_and_reimport(app, two):  # noqa: F811
    """ลบงานในล็อตนำเข้า → ตัวเลขความคืบหน้าลดลง และนำชีตเดิมเข้าใหม่ได้เฉพาะเครื่องที่ไม่มีงานค้าง"""
    text = HEADER + "\n" + "\n".join(f"{i}\t15 Plus\t\t\tSNRE{i:06d}\t\tจอแตก\t\t\t" for i in (1, 2, 3))
    with app.app_context():
        first = si.run(text, two["a"], None, None, two["user"])
        batch = db.session.execute(select(ImportBatch.id)).scalar_one()
        ids = [i for i, _ in first.created]
        assert import_lots.progress(batch) == (3, 0) and not si.parse(text).ready
        rs.delete_repair(ids[0], two["user"])
        _close(ids[1], two["user"])
        assert import_lots.progress(batch) == (2, 1)
        assert [r.line for r in si.parse(text).ready] == [1]  # ปิดแล้วแต่ยังไม่ส่งคืน → ไม่ให้เข้าซ้ำ
        stock.return_to_company([ids[1]], None, two["user"])
        assert [r.line for r in si.parse(text).ready] == [1, 2]
        again = si.run(text, two["a"], None, None, two["user"])
        # งานที่ปิดแล้วยังอยู่ในประกัน → กลับมาเป็นเคลมของงานเดิม จึงนับเป็นงานเปิดอีกครั้ง
        assert len(again.created) == 2 and len(again.claimed) == 1 and import_lots.progress(batch) == (2, 0)


def test_del_14_import_result_page_pages_and_hides_deleted(app, client, two):  # noqa: F811
    login(client, "root")
    text = HEADER + "\n" + "\n".join(f"{i}\t15 Plus\t\t\tSNDN{i:06d}\t\tจอแตก\t\t\t" for i in range(1, 13))
    assert _import(client, text, two["a"], "import").status_code == 302
    page = _text(client, "/repairs/import?done=1")
    ids = sorted({int(i) for i in re.findall(r'href="/repairs/(\d+)#symptoms"', page)})
    assert len(ids) == 10 and "page=2" in page
    with app.app_context():
        rs.delete_repair(ids[0], two["user"])
    assert f'href="/repairs/{ids[0]}#symptoms"' not in _text(client, "/repairs/import?done=1")


def test_del_15_search_by_original_document_ref_after_delete(app, client, two):  # noqa: F811
    """ลบงานที่มาจาก PDF แล้ว ยังค้นด้วยเลขเอกสารเจอ"""
    with app.app_context():
        device_id = db.session.get(Repair, two["jobs"][0]).device_id
        rs.delete_repair(two["jobs"][0], two["user"])
        rid = rs.create_repair(two["a"], device_id, rs.RepairData(problem_description="x"), two["user"],
                               external_ref="SR-R7-0001").id
        rs.delete_repair(rid, two["user"])
    login(client, "root")
    page = _text(client, "/repairs?q=SR-R7-0001&state=all")
    assert f'href="/repairs/{rid}"' in page and "ลบแล้ว" in page


# ================================================================ TEC — ช่างที่รับงานต่อ
def test_tec_01_closed_job_is_locked_for_everyone(app, client, two):  # noqa: F811
    tech = make_closer(app, "ช่างหนึ่ง")
    jid = two["jobs"][0]
    with app.app_context():
        _close(jid, two["user"])
    v = _rep(app, jid)["version"]
    login(client, "staff1")
    post(client, f"/repairs/{jid}/technician", {"technician_id": tech, "version": v})
    assert _rep(app, jid)["tech"] is None
    boss = app.test_client()
    login(boss, "root")
    post(boss, f"/repairs/{jid}/technician", {"technician_id": tech, "version": v})
    assert _rep(app, jid)["tech"] is None


def test_tec_02_same_value_is_a_no_op(app, two):  # noqa: F811
    jid, tech = two["jobs"][0], make_closer(app)
    with app.app_context():
        rs.assign_technician(jid, tech, 1, two["user"], True)
        n = db.session.execute(select(func.count(AuditLog.id))).scalar_one()
        rs.assign_technician(jid, tech, 2, two["user"], True)
        assert db.session.get(Repair, jid).version == 2
        assert db.session.execute(select(func.count(AuditLog.id))).scalar_one() == n
        with pytest.raises(ServiceError):
            rs.assign_technician(jid, 999999, 2, two["user"], True)


def test_tec_03_filter_by_technician(app, client, two):  # noqa: F811
    tech = make_closer(app, "ช่างหนึ่ง")
    jid = two["jobs"][1]
    with app.app_context():
        rs.assign_technician(jid, tech, 1, two["user"], True)
    login(client, "root")
    page = _text(client, f"/repairs?technician_id={tech}")
    assert set(re.findall(r'href="/repairs/(\d+)"', page)) == {str(jid)}
    assert "ช่างหนึ่ง" in page


def test_tec_04_name_survives_when_technician_is_turned_off(app, client, two):  # noqa: F811
    """ปิดใช้งานช่าง → งานเดิมยังแสดงชื่อช่าง แต่เลือกช่างคนนี้ให้งานอื่นไม่ได้"""
    tech = make_closer(app, "ช่างลาออก")
    a, b = two["jobs"][:2]
    with app.app_context():
        rs.assign_technician(a, tech, 1, two["user"], True)
    make_closer(app, "ช่างลาออก", active=False)
    login(client, "root")
    assert re.search(rf'<option value="{tech}" selected>ช่างลาออก', _text(client, f"/repairs/{a}"))
    assert "ช่างลาออก" not in _text(client, f"/repairs/{b}")


# ================================================================ PRV — ตารางแก้ไขก่อนนำเข้า
def test_prv_01_html_in_cells_is_escaped(client, two):  # noqa: F811
    login(client, "root")
    evil = '"><script>alert(1)</script>'
    page = _import(client, f"{HEADER}\n1\t'><script>alert(1)</script>\t\t\tSNXSS00001\t\tx\t\t<b>\t<img src=x onerror=1>",
                   two["a"]).get_data(as_text=True)
    page2 = _submit(client, _fields(page), "recheck", model={0: evil}, note={0: evil}, symptom={0: evil},
                    shop={0: evil}).get_data(as_text=True)
    for html in (page, page2):
        assert "<script>alert(1)" not in html and "<img src=x" not in html and "&lt;script&gt;" in html


@pytest.mark.parametrize("value", ['จอ 6.1" แตก', '"จอแตก"', "จอแตก, เปิดไม่ติด", "=1+1", "'จอแตก", 'a""b', "จอ | แตก;x"])
def test_prv_02_special_characters_survive_editing(app, client, two, preview, value):  # noqa: F811
    """เครื่องหมายคำพูด คอมมา สูตร ในช่องที่แก้ → ค่าที่บันทึกตรงกับที่พิมพ์ และไม่เลื่อนช่อง"""
    page = _submit(client, _fields(preview), "recheck", symptom={0: value}, note={0: value}).get_data(as_text=True)
    assert _submit(client, _fields(page), "import").status_code == 302
    with app.app_context():
        rep, = _imported()
        assert rep.problem_description == value and rep.device.serial_number == "SNEDIT0001"
        assert db.session.execute(select(RepairNote.body)).scalar_one() == value


def test_prv_03_comma_sheet_can_be_edited(app, client, two):  # noqa: F811
    login(client, "root")
    page = _import(client, HEADER.replace("\t", ",") + "\n1,Nokia,128GB,Black,SNCSV00001,,จอแตก,NON,YB,โน้ต", two["a"]).get_data(as_text=True)
    page = _submit(client, _fields(page), "recheck", model={0: "15 Plus"}).get_data(as_text=True)
    assert "นำเข้า 1 เครื่อง" in page
    assert _submit(client, _fields(page), "import").status_code == 302
    with app.app_context():
        rep, = _imported()
        assert (rep.device.serial_number, rep.parts_origin, rep.repair_shop.name) == ("SNCSV00001", "NON", "YB")


def test_prv_04_two_imeis_stay_in_place(app, client, two):  # noqa: F811
    login(client, "root")
    a, b = "356938035643809", "352099001761481"
    page = _import(client, f"รุ่น\tIMEI\tIMEI2\tอาการ\n15 Plus\t{a}\t{b}\tจอแตก", two["a"]).get_data(as_text=True)
    assert f'value="{a} / {b}"' in page
    page = _submit(client, _fields(page), "recheck", color={0: "Black"}).get_data(as_text=True)
    assert _submit(client, _fields(page), "import").status_code == 302
    with app.app_context():
        rep, = _imported()
        assert (rep.device.imei1, rep.device.imei2) == (a, b)


def _drop_row(fields, index):
    """เหมือนกดกากบาท: ช่องของแถวนั้นหายไปจากฟอร์มทั้งแถว"""
    seen, out = {}, []
    for name, value in fields:
        if name.startswith("cell_"):
            seen[name] = seen.get(name, -1) + 1
            if seen[name] == index:
                continue
        out.append((name, value))
    return out


def test_prv_05_removed_row_is_not_imported(app, client, two, preview):  # noqa: F811
    before = _count(app)
    r = _submit(client, _drop_row(_fields(preview), 1), "import")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and _count(app) == before and "Galaxy S99" not in page
    assert re.findall(r'name="cell_no" value="(\d+)"', page) == ["1", "3"]  # เลขแถวเดิมไม่เปลี่ยน


def test_prv_06_removing_every_row_imports_nothing(app, client, two, preview):  # noqa: F811
    before = _count(app)
    fields = [f for f in _fields(preview) if not f[0].startswith("cell_")]
    for action in ("recheck", "import"):
        r = _submit(client, fields, action)
        assert r.status_code in (200, 400) and _count(app) == before
        assert 'name="cell_sn"' not in r.get_data(as_text=True)


def test_prv_07_forged_signature_still_validated(app, client, two, preview):  # noqa: F811
    """ปลอมลายเซ็นให้ตรงกับข้อมูลที่แก้ → ข้ามขั้นตรวจได้ แต่ต้องไม่ได้รุ่นที่ไม่มีในระบบ"""
    fields = [(n, "Galaxy S99" if n == "cell_model" else v) for n, v in _fields(preview)]
    columns = [[v for n, v in fields if n == f"cell_{k}"] for k in si.EDIT_KEYS]
    cells = [dict(zip(si.EDIT_KEYS, row)) for row in zip(*columns)]
    _submit(client, [(n, si.cells_sig(cells) if n == "checked_rows" else v) for n, v in fields], "import")
    with app.app_context():
        assert "Galaxy S99" not in {r.device.model_name for r in _imported()}


def test_prv_08_duplicate_sn_created_by_editing_is_caught(client, two, preview):  # noqa: F811
    page = _submit(client, _fields(preview), "recheck", model={1: "15 Plus"}, sn={1: "SNEDIT0001"}).get_data(as_text=True)
    assert "ซ้ำกับแถว 1" in page


def test_prv_09_staff_can_fix_and_import_without_seeing_price(app, client, two):  # noqa: F811
    login(client, "staff1")
    page = _import(client, SHEET, two["a"]).get_data(as_text=True)
    assert "2600" not in page and "2,600" not in page and "฿" not in page
    page = _submit(client, _fields(page), "recheck", model={1: "15 Plus"}).get_data(as_text=True)
    assert _submit(client, _fields(page), "import").status_code == 302
    done = _text(client, "/repairs/import?done=1")
    assert "฿" not in done and len(set(re.findall(r'href="/repairs/(\d+)#symptoms"', done))) == 2


def test_prv_10_blank_company_keeps_table(app, client, two):  # noqa: F811
    """ลืมเลือกบริษัท → แจ้งเตือน แต่ข้อมูลในตารางยังอยู่ครบ"""
    login(client, "root")
    page = _import(client, SHEET, "").get_data(as_text=True)
    before = _count(app)
    r = _submit(client, _fields(page), "import")
    body = r.get_data(as_text=True)
    assert r.status_code == 400 and _count(app) == before
    assert "กรุณาเลือกบริษัท" in body and 'value="SNEDIT0001"' in body


def test_prv_11_gsheet_edits_are_not_refetched(app, client, two, monkeypatch):  # noqa: F811
    """ดึงจากลิงก์ Google Sheet แล้วแก้ในตาราง → ตอนนำเข้าใช้ค่าที่แก้ ไม่ดึงชีตมาทับ"""
    from app.modules.repairs import gsheet
    calls = []
    monkeypatch.setattr(gsheet, "fetch", lambda url: calls.append(url) or SHEET)
    url = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd/edit"
    login(client, "root")
    page = _import(client, "", two["a"], "fetch", sheet_url=url).get_data(as_text=True)
    page = _submit(client, _fields(page), "recheck", sn={0: "SNGS000001"}).get_data(as_text=True)
    assert _submit(client, _fields(page), "import").status_code == 302 and len(calls) == 1
    with app.app_context():
        rep, = _imported()
        assert rep.device.serial_number == "SNGS000001"
        assert db.session.execute(select(ImportBatch.source)).scalar_one() == "GSHEET"


# ================================================================ LOT — แถว Lot / วันที่ บนสุด
@pytest.mark.parametrize("row, want", [
    ("Lot\t6.00\tวันที่\t07-12-69", ("Lot 6", "07-12-69")),
    ("ล็อตที่\t12\tวันที่รับ\t7/12/2569", ("ล็อตที่ 12", "7/12/2569")),
    ("วันที่\t07-12-69\tLot\t6", ("Lot 6", "07-12-69")),
    ("Lot:\tA-01\t\t\tDate:\t07.12.69", ("Lot A-01", "07.12.69")),
    ("LOT\t6.50", ("LOT 6.50", "")),
    ("\tLot\t\t6\t", ("Lot 6", "")),
])
def test_ltr_01_top_row_variants(ctx, row, want):
    assert import_lots.lot_fields(f"{row}\n{HEADER}\n1\t15 Plus") == want


def test_ltr_02_blank_lot_number(ctx):
    """ใช้เทมเพลตแต่เว้นเลขล็อตว่าง → ชื่อล็อตต้องว่าง ไม่ใช่หยิบคำว่า "วันที่" มาเป็นเลขล็อต"""
    assert import_lots.lot_fields(f"Lot\t\tวันที่\t07-12-69\n{HEADER}") == ("", "07-12-69")


def test_ltr_09_blank_lot_number_leaves_name_empty_on_page(client, two):  # noqa: F811
    login(client, "root")
    row = "1\t15 Plus\t\t\tSNBL000001\t\tจอแตก\t\t\t"
    for top, want in (("Lot\t\tวันที่\t07-12-69", ""), ("ส่งซ่อมYB ล็อต 70", "ส่งซ่อมYB ล็อต 70")):
        page = _import(client, f"{top}\n{HEADER}\n{row}", two["a"]).get_data(as_text=True)
        assert dict(_fields(page))["lot_ref"] == want


def test_ltr_03_blank_date(ctx):
    assert import_lots.lot_fields(f"Lot\t6\tวันที่\t\n{HEADER}") == ("Lot 6", "")


def test_ltr_04_date_parsing_edges():
    today = date(2026, 12, 20)
    assert import_lots.title_date("7-12-69", today) == date(2026, 12, 7)
    assert import_lots.title_date("07.12.2569", today) == date(2026, 12, 7)
    for bad in ("31-12-69", "99-99-69", "1234-12-69", "", "07-12"):
        assert import_lots.title_date(bad, today) is None, bad


def test_ltr_05_column_date_beats_lot_date(app, client, two):  # noqa: F811
    login(client, "root")
    text = ("Lot\t6\tวันที่\t07-12-69\nรุ่น\tSN\tอาการ\tวันที่\n15 Plus\tSNDT000001\tจอแตก\t05/12/69\n"
            "15 Plus\tSNDT000002\tจอแตก\t")
    page = _import(client, text, two["a"]).get_data(as_text=True)
    assert 'value="2026-12-07"' in page
    _submit(client, _fields(page), "import")
    with app.app_context():
        got = {r.device.serial_number: r.received_at.date().isoformat() for r in _imported()}
    assert got == {"SNDT000001": "2026-12-05", "SNDT000002": "2026-12-07"}


def test_ltr_06_future_lot_date_is_not_silently_replaced(client, two):  # noqa: F811
    """วันที่ในแถว Lot เป็นวันในอนาคต (พิมพ์ปีผิด) → ต้องมีคำเตือน ไม่ใช่รับเข้าเป็นวันนี้เงียบ ๆ"""
    login(client, "root")
    page = _import(client, f"Lot\t6\tวันที่\t07-12-79\n{HEADER}\n1\t15 Plus\t\t\tSNFU000001\t\tจอแตก\t\t\t",
                   two["a"]).get_data(as_text=True)
    shown = page.split('id="import-preview"')[-1]
    assert "เป็นวันในอนาคต" in shown
    # เลือกวันที่รับเองแล้ว → ไม่เตือนซ้ำ
    fields = [(n, "2026-12-07" if n == "default_date" else v) for n, v in _fields(page)]
    assert "เป็นวันในอนาคต" not in _submit(client, fields, "recheck").get_data(as_text=True)


def test_ltr_10_unreadable_lot_date_is_warned(client, two):  # noqa: F811
    login(client, "root")
    page = _import(client, f"Lot\t6\tวันที่\t99-99-69\n{HEADER}\n1\t15 Plus\t\t\tSNUR000001\t\tจอแตก\t\t\t",
                   two["a"]).get_data(as_text=True)
    assert "อ่านไม่ได้ — ยังไม่ได้ใช้" in page


def test_ltr_07_template_file_round_trip(app, client, two):  # noqa: F811
    """ดาวน์โหลดเทมเพลต → อัปโหลดกลับ → อ่านได้ทุกแถว ไม่มีคำเตือนรูปแบบ"""
    login(client, "staff1")
    raw = client.get("/repairs/import/template.csv").get_data()
    r = client.post("/repairs/import/file", data={"import_file": (io.BytesIO(raw), "t.csv")},
                    headers={"X-CSRFToken": csrf_token(client, "/repairs/import")}, content_type="multipart/form-data")
    text = r.get_json()["text"]
    with app.app_context():
        p = si.parse(text)
        assert len(p.ready) == 2 and all(n.level == "info" for n in p.notices)
        assert import_lots.lot_fields(text) == ("Lot 1", "14-11-69")


def test_ltr_08_very_long_note_is_kept_or_warned(app, two):  # noqa: F811
    """หมายเหตุยาวเกิน 1,000 ตัวอักษร → ถ้าตัดต้องบอกผู้ใช้"""
    with app.app_context():
        row = si.parse(f"{HEADER}\n1\t15 Plus\t\t\tSNLN000001\t\tจอแตก\t\t\t{'ก' * 1200}").rows[0]
    assert len(row.note) == 1200 or any("หมายเหตุ" in m for m in row.warnings + row.errors)


# ================================================================ ROL — แม่แบบบทบาท ใช้งานได้ตามคำอธิบาย
@pytest.fixture
def as_template(app, client, super_admin, make_user):
    def _make(code):
        login(client, "root")
        assert post(client, "/roles/new", {"template": code, "name": ROLE_TEMPLATES[code]["name"]}).status_code == 302
        uid = make_user(f"u_{code.lower()}", code)
        c = app.test_client()
        login(c, f"u_{code.lower()}")
        return c, uid
    return _make


PAGES = {  # หน้า → บทบาทที่เปิดได้ (ที่เหลือต้อง 403)
    "/repairs": set(ROLE_TEMPLATES),
    "/customers": set(ROLE_TEMPLATES),
    "/repairs/new": {"RECEPTION", "QC", "MANAGER"},
    "/repairs/import": {"RECEPTION", "QC", "MANAGER"},
    "/repairs/export.csv": {"ACCOUNTING", "MANAGER"},
    "/master-data/price-list": {"ACCOUNTING", "MANAGER"},
    "/users": set(), "/roles": set(), "/audit": set(), "/settings": set(),
}


@pytest.mark.parametrize("code", list(ROLE_TEMPLATES))
def test_rol_01_pages_each_template_can_open(as_template, code):
    c, _ = as_template(code)
    got = {url: c.get(url).status_code for url in PAGES}
    assert got == {url: 200 if code in allowed else 403 for url, allowed in PAGES.items()}


@pytest.mark.parametrize("code", list(ROLE_TEMPLATES))
def test_rol_02_price_visibility_matches_description(app, two, as_template, code):  # noqa: F811
    """ราคาในใบราคา (2,600 / 3,100) และราคาจริง (2,117) เห็นเฉพาะบัญชีกับผู้จัดการ ในทุกหน้าที่เปิดได้"""
    jid = two["jobs"][0]
    with app.app_context():
        rs.set_actual_price(jid, "2117", 1, two["user"], True)
    c, _ = as_template(code)
    seen = []
    for url in ("/", "/?tab=waiting", "/repairs", f"/repairs/{jid}", f"/repairs/{jid}/edit", "/repairs/intake-history",
                f"/customers/{two['a']}", "/repairs/new", "/repairs/import", "/repairs/summary?status=all", "/companies"):
        r = c.get(url, follow_redirects=True)
        if r.status_code == 200 and re.search(r"2,?117|2,?600|3,?100", r.get_data(as_text=True)):
            seen.append(url)
    assert bool(seen) == (code in ("ACCOUNTING", "MANAGER")), seen


def test_rol_03_technician_template_can_do_its_job(app, two, as_template):  # noqa: F811
    c, _ = as_template("TECHNICIAN")
    jid, tech = two["jobs"][0], make_closer(app)
    with app.app_context():
        current = db.session.get(Repair, jid).status_id
        status = next(s.id for s, _ in rs.status_counts()[0] if not s.is_closed and s.id != current)
    post(c, f"/repairs/{jid}/technician", {"technician_id": tech, "version": 1})
    post(c, f"/repairs/{jid}/status", {"status_id": status, "version": 2})
    got = _rep(app, jid)
    assert got["tech"] == tech and got["status"] == status
    post(c, f"/repairs/{jid}/items", {"fault_ids": str(two["screen"]), "version": got["version"]})
    c.post(f"/repairs/{jid}/attachments", data={"csrf_token": csrf_token(c, "/"), "files": media_file(), "kind": "PHOTO"},
           content_type="multipart/form-data")
    with app.app_context():
        assert [i.fault_type_id for i in db.session.get(Repair, jid).items] == [two["screen"]]
        assert rs.media_count(jid) == 1
    assert post(c, f"/repairs/{jid}/delete").status_code == 403


def test_rol_04_reception_template_can_receive_but_not_delete(app, two, as_template):  # noqa: F811
    c, _ = as_template("RECEPTION")
    r = c.post("/repairs/new", data={"csrf_token": csrf_token(c, "/repairs/new"), "customer_id": two["a"],
                                     "brand_id": two["brand"], "model_id": two["m15"], "serial_number": "SNRCP00001",
                                     "fault_ids": str(two["screen"]), "then": "view"})
    assert r.status_code == 302 and _count(app) == 4
    assert post(c, f"/repairs/{two['jobs'][0]}/delete").status_code == 403


@pytest.mark.parametrize("code", ["ACCOUNTING", "VIEWER"])
def test_rol_05_read_only_templates_cannot_change_anything(app, two, as_template, code):  # noqa: F811
    c, _ = as_template(code)
    jid = two["jobs"][0]
    for path in ("status", "technician", "items", "price", "notes", "attachments", "delete"):
        assert post(c, f"/repairs/{jid}/{path}", {"version": 1}).status_code == 403, path
    assert post(c, "/repairs/bulk-delete", {"all_filtered": "1"}).status_code == 403
    assert post(c, "/repairs/bulk-close", {"all_filtered": "1"}).status_code == 403
    assert "bulk-check" not in _text(c, "/repairs") and _active(app) == set(two["jobs"])


# ================================================================ PAG — แบ่งหน้า
@pytest.mark.parametrize("qs, rows", [("page=0", 10), ("page=-5", 10), ("page=abc", 10), ("per_page=3", 3),
                                      ("per_page=-1", 1), ("per_page=abc", 10), ("per_page=9999", 15), ("page=999", 5),
                                      ("page=99999999999999999999", 5)])
def test_pag_01_strange_page_values(app, client, two, qs, rows):  # noqa: F811
    with app.app_context():
        _more_jobs(two, 12)
    login(client, "root")
    for url in ("/repairs/intake-history", "/repairs"):
        page = _text(client, f"{url}?{qs}")
        assert len(set(re.findall(r'href="/repairs/(\d+)"', page))) == rows, url


def test_pag_02_filters_stay_in_pager_links(app, client, two):  # noqa: F811
    with app.app_context():
        _more_jobs(two, 12)
    login(client, "root")
    for url in (f"/repairs?customer_id={two['b']}&sort=received_asc&state=all", f"/?customer_id={two['b']}&tab=waiting",
                f"/repairs/intake-history?kind=single&customer_id={two['b']}"):
        page = _text(client, url)
        link = next(h for h in re.findall(r'class="page-link" href="([^"]+)"', page) if "page=2" in h)
        for part in url.split("?")[1].split("&"):
            assert part in link, (url, link)


def test_pag_03_no_job_lost_or_repeated_between_pages(app, client, two):  # noqa: F811
    """งานที่รับเวลาเดียวกันทั้งล็อต → ทุกงานต้องขึ้นครบ ไม่ซ้ำข้ามหน้า"""
    with app.app_context():
        ids = _more_jobs(two, 22)
        when = db.session.get(Repair, ids[0]).received_at
        db.session.execute(Repair.__table__.update().values(received_at=when, created_at=when))
        db.session.commit()
    login(client, "root")
    for url in ("/repairs?state=all", "/repairs?sort=received_asc", "/?view=list", "/repairs/intake-history?"):
        seen = []
        for n in (1, 2, 3):
            seen += dict.fromkeys(re.findall(r'href="/repairs/(\d+)"', _text(client, f"{url}&page={n}")))
        assert len(seen) == 25 and len(set(seen)) == 25, url


def test_pag_04_deleting_last_row_of_last_page(app, client, two):  # noqa: F811
    with app.app_context():
        _more_jobs(two, 8)  # รวม 11 งาน → หน้า 2 มี 1 งาน
    login(client, "root")
    last = re.findall(r'data-delete-url="/repairs/(\d+)/delete"', _text(client, "/repairs?page=2"))
    assert len(last) == 1
    r = post(client, f"/repairs/{last[0]}/delete", {"next": "/repairs?page=2"}, token_page="/repairs")
    page = _text(client, r.headers["Location"])
    assert "ไม่พบรายการ" not in page and len(set(re.findall(r'href="/repairs/(\d+)"', page))) == 10


def test_pag_05_history_bad_filters_do_not_crash(client, two):  # noqa: F811
    login(client, "root")
    for qs in ("kind=hack", "customer_id=abc", "customer_id=999999", "kind=pdf", "day=2020-01-01", "day=xx", "page=9"):
        assert client.get(f"/repairs/intake-history?{qs}").status_code == 200, qs


# ================================================================ USR — ลบผู้ใช้
def test_usr_01_old_credentials_stop_working(app, client, super_admin, make_user):
    target = make_user("leaver")
    login(app.test_client(), "leaver")
    login(client, "root")
    post(client, f"/users/{target}/delete")
    for name in ("leaver", "LEAVER", f"leaver__deleted_{target}"):
        c = app.test_client()
        login(c, name)
        r = c.get("/")
        assert r.status_code == 302 and "/login" in r.headers["Location"], name


def test_usr_02_longest_username_is_released(app, client, super_admin, make_user):
    name = "a" * 50
    target = make_user(name)
    login(app.test_client(), name)
    login(client, "root")
    assert post(client, f"/users/{target}/delete").status_code == 302
    with app.app_context():
        u = db.session.get(User, target)
        assert len(u.username) <= 50 and u.username.endswith(f"__deleted_{target}") and u.deleted_at


def test_usr_03_new_user_with_same_name_is_a_different_person(app, client, two, make_user):  # noqa: F811
    """ชื่อเดิมสร้างใหม่: session เก่าใช้ไม่ได้ และงานเก่ายังเป็นของคนเดิม"""
    old = make_user("kaew", full_name="แก้วคนเก่า")
    stale = app.test_client()
    login(stale, "kaew")
    with app.app_context():
        rs.add_note(two["jobs"][0], "งานของคนเดิม", old)
    login(client, "root")
    post(client, f"/users/{old}/delete")
    new = make_user("kaew", full_name="แก้วคนใหม่")
    assert new != old and stale.get("/").status_code == 302
    c = app.test_client()
    login(c, "kaew")
    assert c.get("/").status_code == 200
    page = _text(client, f"/repairs/{two['jobs'][0]}")
    assert "แก้วคนเก่า" in page and "แก้วคนใหม่" not in page


def test_usr_04_every_edit_on_deleted_account_is_refused(app, client, super_admin, make_user):
    target = make_user("leaver")
    login(app.test_client(), "leaver")
    login(client, "root")
    post(client, f"/users/{target}/delete")

    def state():
        with app.app_context():
            u = db.session.get(User, target)
            return u.username, u.full_name, u.password_hash, u.session_version, u.is_active, u.role_id
    before = state()
    posts = {"reset-password": {"new_password": "Another-12345", "confirm_password": "Another-12345"}, "unlock": {},
             "active": {"active": "1"}, "edit": {"username": "leaver", "full_name": "x", "email": "", "phone": "",
                                                 "role_id": before[5]}}
    for path, data in posts.items():
        assert post(client, f"/users/{target}/{path}", data).status_code < 500, path
    assert state() == before


def test_usr_05_super_admin_can_delete_another_super_admin(app, client, super_admin, make_user):
    other = make_user("root2", "SUPER_ADMIN")
    login(client, "root")
    post(client, f"/users/{other}/delete")
    with app.app_context():
        assert db.session.get(User, other) is None
    assert client.get("/").status_code == 200 and post(client, "/users/999999/delete").status_code in (302, 404)


def test_usr_06_deleted_user_still_named_in_history(app, client, two, make_user):  # noqa: F811
    """ลบคนรับเครื่องแล้ว ประวัติการรับเครื่อง / หน้างาน / หน้าประวัติว่าใครทำอะไร ยังเปิดได้และมีชื่อ"""
    uid = make_user("recv", full_name="คนรับเก่า")
    with app.app_context():
        device_id = db.session.get(Repair, two["jobs"][0]).device_id
        rs.delete_repair(two["jobs"][0], two["user"])
        rid = rs.create_repair(two["a"], device_id, rs.RepairData(problem_description="x"), uid).id
        us.delete_user(uid, db.session.get(User, two["user"]))
    login(client, "root")
    assert "คนรับเก่า" in _text(client, "/repairs/intake-history") and "คนรับเก่า" in _text(client, f"/repairs/{rid}")
    assert client.get("/audit").status_code == 200


# ================================================================ TRN — คำแปลของข้อความใหม่
@pytest.mark.parametrize("lang", ["en", "zh"])
@pytest.mark.parametrize("message", [
    "ลบงาน R6912-0001 แล้ว (ยังค้นหาเจอ แต่กู้คืนไม่ได้)",
    "ลบงานแล้ว 3 งาน (ยังค้นหาเจอ แต่กู้คืนไม่ได้)",
    "ลบไม่ได้ 1 งาน: R6912-0001: งานนี้ถูกลบไปแล้ว",
    "ยังไม่ได้เลือกงาน",
    'วันที่ในแถวบนสุด "07-12-79" เป็นวันในอนาคต — ยังไม่ได้ใช้ ให้เลือกในช่อง "วันที่รับ (ถ้าในชีตว่าง)" ด้านบน '
    "ถ้าเว้นว่างจะบันทึกเป็นเวลาที่นำเข้า",
    "หมายเหตุยาวเกิน 1,000 ตัวอักษร — จะเก็บเฉพาะ 1,000 ตัวแรก",
    "ลบได้ครั้งละไม่เกิน 500 งาน",
    "บันทึกช่างที่รับงานต่อแล้ว",
    "ไม่พบช่างที่เลือก หรือบัญชีถูกปิดใช้งาน",
    "งานที่ปิดแล้ว แก้ไขได้เฉพาะผู้มีสิทธิ์อนุมัติ",
    "ข้อมูลในตารางส่งมาไม่ครบ กรุณากดตรวจสอบข้อมูลอีกครั้ง",
    "ไม่สามารถลบบัญชีของตัวเองได้",
    "ลบผู้ใช้ somchai แล้ว (เก็บประวัติเดิมไว้) — สร้างผู้ใช้ชื่อ somchai ใหม่ได้",
    "บัญชีนี้ถูกลบแล้ว แก้ไขไม่ได้",
    "เฉพาะผู้ดูแลระบบสูงสุดเท่านั้นที่ลบผู้ใช้ได้",
])
def test_trn_01_new_messages_are_translated(lang, message):
    assert not THAI.search(translate(message, lang)), translate(message, lang)


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_trn_02_role_templates_are_translated(lang):
    left = [s for spec in ROLE_TEMPLATES.values() for s in (spec["name"], spec["description"])
            if THAI.search(translate(s, lang))]
    assert not left


def test_trn_03_new_screens_render_in_english(app, client, two, preview):  # noqa: F811
    client.get("/lang/en")
    with app.app_context():
        rs.delete_repair(two["jobs"][0], two["user"])
    assert "ยืนยัน" not in _text(client, "/repairs")
    assert "งานนี้ถูกลบแล้ว" not in _text(client, f"/repairs/{two['jobs'][0]}")
    page = _import(client, SHEET, two["a"]).get_data(as_text=True)
    assert not THAI.search(page.split('id="import-table"')[1].split("<tbody>")[0])
