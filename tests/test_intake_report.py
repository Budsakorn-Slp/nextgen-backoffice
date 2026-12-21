"""ใบตรวจรับเครื่อง: ต้นฉบับที่แจ้ง ↔ ที่ร้านตรวจ · ลิงก์สาธารณะ · PDF · ดินสอ = หน้างานเดียวกับเลขงาน"""
import io
import re
from datetime import timedelta

from PIL import Image

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.repairs import intake_report as ir
from app.modules.repairs import services as rs
from app.modules.repairs import sheet_import
from app.modules.repairs.models import Repair, RepairItem, RepairNote, ShareLink
from tests.conftest import csrf_token, login, media_file
from tests.test_round4 import post, two  # noqa: F401

PAGE = "/repairs/intake-report"


def _jpg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 80), (30, 90, 160)).save(out, "JPEG")
    return out.getvalue()


def _photo(rid, uid, stage="WORK", kind="PHOTO"):
    rs.add_attachments(rid, [("a.jpg", _jpg())], uid, kind, stage)
    return rs.attachments(rid)[-1].id


def _link(app, two, ids=None):  # noqa: F811
    with app.app_context():
        link = ir.create_link(ids or two["jobs"][:1], two["user"])
        return link.id, f"/s/{ir.token(link)}"


def test_pencil_opens_same_page_as_code(client, two):  # noqa: F811
    login(client, "root")
    page = client.get("/repairs").get_data(as_text=True)
    jid = two["jobs"][0]
    pencil = re.search(r'<a class="btn btn-sm btn-light" href="([^"]+)"[^>]*>\s*<i class="bi bi-pencil">', page)
    assert pencil and pencil.group(1).startswith("/repairs/") and not pencil.group(1).endswith("/edit")
    assert f"/repairs/{jid}/edit" not in page
    assert f"/repairs/{jid}/edit" in client.get(f"/repairs/{jid}").get_data(as_text=True)  # ยังแก้ไขได้จากหน้างาน


def test_original_is_kept_after_editing(app, two):  # noqa: F811
    with app.app_context():
        r = db.session.get(Repair, two["jobs"][0])
        first = r.reported["symptom"]
        assert first
        r.problem_description = "แก้ทีหลัง"
        db.session.add(RepairItem(repair_id=r.id, description="ฝาหลังแตก"))
        db.session.add(RepairNote(repair_id=r.id, body="ขอบบุบ", created_by_id=two["user"]))
        db.session.commit()
        d = ir.devices([db.session.get(Repair, r.id)])[0]
        assert d.symptom == first and "ฝาหลังแตก" in d.found and d.notes == ["ขอบบุบ"] and d.media == []


def test_sheet_import_keeps_symptom_and_note(app, two):  # noqa: F811
    with app.app_context():
        cid = db.session.get(Repair, two["jobs"][0]).customer_id
        text = "รุ่น\tSN\tอาการ\tหมายเหตุ\niPhone 13\tSHEETSN001\tจอแตก\tฝาหลังมีรอย"
        out = sheet_import.run(text, cid, None, None, two["user"])
        r = db.session.get(Repair, out.created[0][0])
        assert r.reported == {"symptom": "จอแตก", "note": "ฝาหลังมีรอย"}
        d = ir.devices([r])[0]
        assert d.told_note == "ฝาหลังมีรอย" and d.notes == []  # ไม่แสดงซ้ำในกรอบล่าง


def test_page_one_device_and_empty_fields(client, two):  # noqa: F811
    login(client, "root")
    page = client.get(f"{PAGE}?repair_id={two['jobs'][0]}").get_data(as_text=True)
    assert page.count('name="ids"') == 1 and "ใบตรวจรับเครื่อง" in page
    assert client.get(PAGE).status_code == 200
    found = client.get(f"{PAGE}?batch_id=999&q=iPhone 15 Plus").get_data(as_text=True)
    assert found.count('name="ids"') == 3  # ค้นหาไม่ติดล็อตที่เลือกอยู่
    assert 'name="customer_id"' not in page and 'name="date_from"' not in page
    assert client.get(f"{PAGE}?batch_id=&repair_id=x&link_id=1&endpoint=a").status_code == 200


def test_link_is_public_and_shows_only_its_jobs(app, client, two):  # noqa: F811
    with app.app_context():
        one, other = two["jobs"][:2]
        codes = [db.session.get(Repair, x).repair_code for x in (one, other)]
        db.session.get(Repair, one).estimated_price = 98765
        db.session.commit()
        ok, close = _photo(one, two["user"]), _photo(one, two["user"], "CLOSE")
        foreign = _photo(other, two["user"])
    link_id, url = _link(app, two)
    r = client.get(url)
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and codes[0] in page and codes[1] not in page
    assert "98765" not in page and "98,765" not in page
    assert r.headers["Referrer-Policy"] == "no-referrer" and "noindex" in r.headers["X-Robots-Tag"]
    assert client.get(f"{url}/media/{ok}?thumb=1").status_code in (200, 302)
    assert client.get(f"{url}/media/{close}").status_code == 404
    assert client.get(f"{url}/media/{foreign}").status_code == 404
    pdf = client.get(f"{url}/pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    with app.app_context():
        assert db.session.get(ShareLink, link_id).view_count == 1


def test_dead_links(app, client, two):  # noqa: F811
    link_id, url = _link(app, two)
    assert client.get(url[:-2] + "xx").status_code == 404 and client.get("/s/abc").status_code == 404
    with app.app_context():
        db.session.get(ShareLink, link_id).expires_at = utcnow() - timedelta(minutes=1)
        db.session.commit()
    r = client.get(url)
    assert r.status_code == 404 and "ลิงก์นี้ใช้ไม่ได้แล้ว" in r.get_data(as_text=True)
    assert client.get(f"{url}/pdf").status_code == 404
    link_id, url = _link(app, two)
    login(client, "root")
    post(client, f"{PAGE}/link/{link_id}/revoke", {})
    assert client.get(url).status_code == 404


def test_create_link_and_pdf_from_page(app, client, two):  # noqa: F811
    login(client, "root")
    ids = two["jobs"][:1]
    for _ in range(2):  # กดซ้ำ = ลิงก์เดิม
        r = post(client, f"{PAGE}/link?repair_id={ids[0]}", {"ids": ids})
        assert r.status_code == 302 and "made=" in r.location
    with app.app_context():
        assert db.session.query(ShareLink).count() == 1
    r = post(client, f"{PAGE}.pdf", {"ids": ids})
    assert r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    assert post(client, f"{PAGE}.pdf", {}).status_code == 302


def test_one_company_per_report(app, client, two):  # noqa: F811
    login(client, "root")
    post(client, f"{PAGE}/link", {"ids": two["jobs"]})  # งานที่ 3 เป็นของอีกบริษัท
    with app.app_context():
        assert db.session.query(ShareLink).count() == 0


def test_login_required(client, two):  # noqa: F811
    assert client.get(PAGE).status_code == 302
    assert client.post(f"{PAGE}/link").status_code in (302, 400)


def test_preview_before_link_or_pdf(app, client, two):  # noqa: F811
    a, b, other = two["jobs"]
    with app.app_context():
        photo = _photo(a, two["user"])
        db.session.get(Repair, a).estimated_price = 98765
        db.session.commit()
    login(client, "root")
    page = client.get(f"{PAGE}?q=iPhone").get_data(as_text=True)
    assert f'action="{PAGE}/preview"' in page and f"{PAGE}.pdf" not in page  # ต้องผ่านหน้าตัวอย่างก่อน
    page = client.get(f"{PAGE}/preview?q=iPhone&ids={a}&ids={b}").get_data(as_text=True)
    assert page.count('class="rp-device rd-device"') == 2 and f"/repairs/{a}/attachments/{photo}?thumb=1" in page
    assert f'action="{PAGE}/link?q=iPhone"' in page and f'action="{PAGE}.pdf?q=iPhone"' in page
    assert "98765" not in page and "98,765" not in page
    with app.app_context():
        assert db.session.query(ShareLink).count() == 0  # แค่ดูตัวอย่าง ยังไม่สร้างอะไร
    back = client.get(f"{PAGE}?q=iPhone&ids={b}").get_data(as_text=True)
    assert re.search(rf'value="{b}" checked', back) and not re.search(rf'value="{a}" checked', back)
    for bad in ("", "ids=x", f"ids={a}&ids={other}"):
        assert client.get(f"{PAGE}/preview?{bad}").status_code == 302


def _send(client, url, data):
    data["csrf_token"] = csrf_token(client, "/repairs")
    return client.post(url, data=data, headers={"X-Requested-With": "XMLHttpRequest"}, content_type="multipart/form-data")


def test_photo_uploads_at_once_and_x_removes_it(app, client, two):  # noqa: F811
    """เลือก/ลากไฟล์ = อัปโหลดทันที (JSON) ขึ้นในใบตรวจรับ · กากบาท = ลบ"""
    jid, other = two["jobs"][:2]
    url = f"/repairs/{jid}"
    login(client, "staff1")
    page = client.get(url).get_data(as_text=True)
    assert "data-auto-upload" in page and 'data-drop-zone="work-form"' in page and "bi-upload" not in page
    assert _send(client, f"{url}/attachments", {"files": media_file()}).get_json() == {"ok": True}
    bad = _send(client, f"{url}/attachments", {"files": (io.BytesIO(b"not an image"), "x.jpg")})
    assert bad.status_code == 400 and bad.get_json()["error"]
    with app.app_context():
        mine = rs.attachments(jid)[-1].id
        theirs = _photo(jid, two["user"])
        uploader = rs.attachment_for(jid, mine).uploaded_by_id
    assert uploader != two["user"]
    page = client.get(url).get_data(as_text=True)
    assert f"/attachments/{mine}/remove" in page or f"/attachments/{mine}/delete" in page
    assert _send(client, f"{url}/attachments/{theirs}/remove", {}).status_code == 400  # ของคนอื่น
    assert _send(client, f"/repairs/{other}/attachments/{mine}/remove", {}).status_code == 400
    assert _send(client, f"{url}/attachments/{mine}/remove", {}).get_json() == {"ok": True}
    with app.app_context():
        assert [a.id for a in rs.attachments(jid)] == [theirs]
    boss = app.test_client()
    login(boss, "root")
    assert f"attachments/{theirs}?thumb=1" in boss.get(f"{PAGE}/preview?ids={jid}").get_data(as_text=True)


def test_doc_info_lot_number():
    from types import SimpleNamespace as NS
    from unittest.mock import patch
    for ref, no in (("ส่งซ่อม YB ล็อต 70", "70"), ("Lot 12/", "12"), ("ล็อตพิเศษ", None), (None, None)):
        with patch.object(ir, "lot_title", return_value=ref):
            info = ir.doc_info([NS(received_at=None)])
        assert (info.lot_ref, info.lot_no, info.first, info.total) == (ref, no, None, 1)


def test_report_looks_like_a_document(app, client, two):  # noqa: F811
    with app.app_context():
        mine = db.session.get(Repair, two["jobs"][0]).customer_id
        jobs = [j for j in two["jobs"] if db.session.get(Repair, j).customer_id == mine]
        assert len(jobs) >= 2
        link = ir.create_link(jobs, two["user"])
        url = f"/s/{ir.token(link)}"
        codes = [db.session.get(Repair, x).repair_code for x in jobs]
    n = len(jobs)
    page = client.get(url).get_data(as_text=True)
    for text in ("ใบตรวจรับและบันทึกสภาพเครื่อง", "DEVICE RECEIVING", "ผู้ส่ง", "วันที่รับเครื่อง", "จำนวนเครื่องที่รับ",
                 "ข้อมูลที่ได้รับแจ้งจากผู้ส่ง", "ผลการตรวจสอบจากร้าน", "ภาพถ่ายประกอบการตรวจรับ", "ผู้ตรวจรับ", "ผู้รับทราบ",
                 "data-rd-print", "js/report_view.js", f"รายการเครื่อง ({n})"):
        assert text in page, text
    assert page.count('class="rp-device rd-device"') == n and f'id="d-{n}"' in page and f"01 / {n:02d}" in page
    assert all(c in page for c in codes) and 'style="' not in page
    found = client.get(f"{url}?q={codes[-1]}").get_data(as_text=True)  # ค้นหาแล้วเลขลำดับยังเป็นของเอกสารเดิม
    assert f'id="d-{n}"' in found and f"{n:02d} / {n:02d}" in found and 'id="d-1"' not in found
    pdf = client.get(f"{url}/pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
