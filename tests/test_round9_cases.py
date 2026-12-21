"""รอบ 9 (34fd995 … 74d5236): ล็อต/ส่งต่อ/ส่งคืน/เคลม · ค่าแรงช่าง · ลิงก์ใบตรวจรับเครื่อง · บทบาท/สถานะ · ปิดงานดูอย่างเดียว

เทสต์ที่นี่เน้นกรณีขอบที่ชุดเดิมยังไม่ครอบคลุม — ดูรายการ STK / CLM / WAG / SHR / ROL / STS / LCK ใน docs/test-cases.md
"""
from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.exceptions import ServiceError, ValidationError
from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.master_data import services as master
from app.modules.master_data.models import RepairStatus
from app.modules.rbac import services as rbac
from app.modules.rbac.models import Role
from app.modules.repairs import claims, intake_report, stock
from app.modules.repairs import services as rs
from app.modules.repairs.models import Lot, Repair, ShareLink
from app.modules.users.models import User
from app.modules.wages import services as ws
from app.modules.wages.models import CloserWage
from tests.conftest import login, make_closer, post
from tests.test_round4 import IMEIS, two  # noqa: F401


def _job(rid) -> Repair:
    return db.session.get(Repair, rid, populate_existing=True)


def _st(code) -> RepairStatus:
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


def _move(rid, code, user, closer=None, note="ทดสอบ"):
    return rs.change_status(rid, _st(code).id, note, _job(rid).version, user, True, closer)


def _counts(lot_id):
    return stock.lot_counts([lot_id])[lot_id]


# ================================================================ STK: ล็อต / ส่งต่อ / ส่งคืน
def test_stk01_bulk_close_skips_device_at_partner(app, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    u, tech = two["user"], make_closer(app, "ช่างบี")
    with app.app_context():
        stock.send_to_partner([j1], "ร้านซี", None, u)
        done, problems = rs.bulk_close([j1, j2], _st("CLOSED_PASS").id, None, u, True, tech, closer_required=True)
        assert done == [_job(j2).repair_code] and len(problems) == 1 and "ร้านส่งต่อ" in problems[0]
        assert _job(j1).status.code == "PARTNER"


def test_stk02_send_and_return_limits(app, two):  # noqa: F811
    u = two["user"]
    with app.app_context():
        with pytest.raises(ValidationError, match="ไม่เกิน"):
            stock.send_to_partner(list(range(1, stock.MAX_UNITS + 2)), "ร้าน", None, u)
        with pytest.raises(ValidationError, match="500"):
            stock.send_to_partner(two["jobs"][:1], "ร้าน", "x" * 501, u)
        with pytest.raises(ValidationError, match="ยังไม่ได้เลือก"):
            stock.return_to_company([], None, u)


def test_stk03_deleted_job_cannot_be_moved(app, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    u = two["user"]
    with app.app_context():
        lot_id = _job(j1).lot_id
        rs.delete_repair(j2, u)
        with pytest.raises(ValidationError, match="ถูกลบ"):
            stock.send_to_partner([j1, j2], "ร้าน", None, u)
        assert _counts(lot_id)["total"] == 1  # งานที่ลบไม่นับในล็อต
        assert "DELETE" in [m.kind for m in stock.moves(repair_id=j2)]


def test_stk04_out_lot_and_bad_doc_are_404(app, client, two):  # noqa: F811
    j1 = two["jobs"][0]
    with app.app_context():
        _move(j1, "CLOSED_PASS", two["user"])
        stock.return_to_company([j1], None, two["user"])
        out = db.session.execute(select(Lot.id).where(Lot.direction == "OUT")).scalar()
    login(client, "root")
    assert client.get(f"/stock/lots/{out}").status_code == 404
    for bad in ("XX0000-0001", "PT12-1", "PT0000-0001"):
        assert client.get(f"/stock/docs/{bad}.xlsx").status_code == 404


def test_stk05_unknown_action_and_expired_form(app, client, two):  # noqa: F811
    j1 = two["jobs"][0]
    login(client, "root")
    r = post(client, "/stock/action", {"repair_id": j1, "action": "fly"}, token_page=f"/repairs/{j1}")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/repairs/{j1}")
    assert "ไม่รู้จักรายการที่เลือก" in client.get(f"/repairs/{j1}").get_data(as_text=True)
    r = client.post("/stock/action", data={"repair_id": j1, "action": "send", "partner_name": "x"})
    assert r.status_code in (302, 400)
    with app.app_context():
        assert _job(j1).status.code != "PARTNER"


def test_stk06_return_lot_button_returns_only_finished(app, client, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    with app.app_context():
        _move(j1, "CLOSED_PASS", two["user"])
        lot_id = _job(j1).lot_id
    login(client, "root")
    url = f"/stock/lots/{lot_id}"
    post(client, "/stock/action", {"lot_id": lot_id, "action": "return_lot"}, token_page=url)
    with app.app_context():
        assert _job(j1).returned_at and not _job(j2).returned_at
        c = _counts(lot_id)
        assert (c["returned"], c["todo"]) == (1, 1)


def test_stk07_customer_filter_on_stock_pages(app, client, two):  # noqa: F811
    login(client, "root")
    for url in (f"/stock?customer_id={two['a']}", "/stock?customer_id=abc", "/stock?show=all",
                f"/stock/log?customer_id={two['b']}&kind=NOPE", "/stock?page=99999"):
        assert client.get(url).status_code == 200, url


# ================================================================ CLM: เคลม
def test_clm01_claim_before_return_keeps_device_in_same_lot(app, two):  # noqa: F811
    """ปิดงานแล้วแต่ยังไม่ส่งคืน (เครื่องยังอยู่ที่ร้าน) แล้วเปิดเคลม → ไม่ควรขึ้นว่าล็อตเดิม 'ส่งคืนแล้ว'"""
    j1 = two["jobs"][0]
    u = two["user"]
    with app.app_context():
        _move(j1, "CLOSED_PASS", u)
        lot_id = _job(j1).lot_id
        db.session.get(Lot, lot_id).lot_date -= timedelta(days=3)  # รับเข้ามาหลายวันแล้ว
        db.session.commit()
        claims.open_claim(j1, "จอกระพริบ", u)
        r = _job(j1)
        assert r.lot_id == lot_id  # เครื่องไม่เคยออกจากร้าน = ล็อตเดิม
        c = _counts(lot_id)
        assert c["returned"] == 0 and c["claim"] == 1


def test_clm02_claim_symptom_and_note_limits(app, two):  # noqa: F811
    j1 = two["jobs"][0]
    u = two["user"]
    with app.app_context():
        _move(j1, "CLOSED_PASS", u)
        stock.return_to_company([j1], None, u)
        for bad in ("", "   ", "x" * 1001):
            with pytest.raises(ValidationError):
                claims.open_claim(j1, bad, u)
        claim = claims.open_claim(j1, "เสียงไม่ออก", u)
        with pytest.raises(ValidationError):
            claims.save_claim(j1, claim.id, [], "x" * 501, u)
        with pytest.raises(ServiceError):
            claims.save_claim(two["jobs"][1], claim.id, [], "ผิดงาน", u)  # เคลมของงานอื่น
        with pytest.raises(ValidationError):
            claims.close_claim(j1, claim.id, "MAYBE", None, None, u)


def test_clm03_expired_warranty_claim_is_marked(app, two):  # noqa: F811
    j1 = two["jobs"][0]
    u = two["user"]
    with app.app_context():
        _move(j1, "CLOSED_PASS", u)
        stock.return_to_company([j1], None, u)
        r = _job(j1)
        r.warranty_until = r.warranty_until - timedelta(days=400)
        db.session.commit()
        assert claims.open_claim(j1, "หมดประกัน", u).in_warranty is False


def test_clm04_claim_form_needs_closer_on_page(app, client, two):  # noqa: F811
    j1 = two["jobs"][0]
    with app.app_context():
        _move(j1, "CLOSED_PASS", two["user"])
        stock.return_to_company([j1], None, two["user"])
        claim = claims.open_claim(j1, "จอดับ", two["user"]).id
    login(client, "root")
    url = f"/repairs/{j1}"
    page = client.get(url).get_data(as_text=True)
    assert f"/claims/{claim}" in page
    post(client, f"{url}/claims/{claim}", {"action": "close", "outcome": "FIXED"}, token_page=url)
    assert "กรุณาเลือกคนปิดงาน" in client.get(url).get_data(as_text=True)


# ================================================================ WAG: ค่าแรงช่าง
def test_wag01_rates_validation_is_all_or_nothing(app, two):  # noqa: F811
    tech = make_closer(app, "ช่างซี")
    with app.app_context():
        with pytest.raises(ValidationError):
            ws.save_rates({(two["screen"], tech): "abc"}, two["user"])
        with pytest.raises(ValidationError):
            ws.save_rates({(two["screen"], tech): "100", (two["screen"], tech + 999): "-5"}, two["user"])
        assert db.session.execute(select(CloserWage)).first() is None
        assert ws.save_rates({(two["screen"], tech): "1,250"}, two["user"]) == 1
        assert ws.rates_of(tech)[two["screen"]] == 1250
        assert ws.save_rates({(two["screen"], tech): "1250"}, two["user"]) == 0
        assert ws.save_rates({(two["screen"], tech): ""}, two["user"]) == 1  # ว่าง = ลบ
        assert ws.rates_of(tech) == {}


def test_wag02_reopen_removes_wage_and_reclose_by_other_pays_other(app, two):  # noqa: F811
    j1 = two["jobs"][0]
    u = two["user"]
    a, b = make_closer(app, "ช่างหนึ่ง"), make_closer(app, "ช่างสอง")
    with app.app_context():
        ws.save_rates({(two["screen"], a): "300", (two["screen"], b): "450"}, u)
        r = _job(j1)
        rs.update_repair(j1, rs.RepairData(problem_description="จอแตก", received_at=r.received_at, items=[
            rs.ItemData(description="เปลี่ยนหน้าจอ", price="2600", fault_type_id=two["screen"])]), r.version, u, True)
        _move(j1, "CLOSED_PASS", u, a)
        month = utcnow().date().replace(day=1)
        month = ws.parse_month(None, ws.local_today()) if hasattr(ws, "local_today") else month
        assert ws.income(month, a)[0].amount == 300
        _move(j1, "REPAIRING", u, note="เปิดใหม่")
        assert ws.income(month, a)[0].amount == 0
        _move(j1, "CLOSED_PASS", u, b)
        assert ws.income(month, a)[0].amount == 0 and ws.income(month, b)[0].amount == 450
        _move(j1, "REPAIRING", u, note="อีกครั้ง")
        _move(j1, "CLOSED_FAIL", u, b)
        assert ws.income(month, b)[0].amount == 0  # ซ่อมไม่สำเร็จไม่มีค่าแรง


def test_wag03_pages_and_permissions(app, client, two, make_user):  # noqa: F811
    tech = make_closer(app, "ช่างดี")
    make_user("acc1", "ACCOUNTING") if _has_role(app, "ACCOUNTING") else None
    login(client, "root")
    for url in ("/wages", "/wages?month=2026-13", "/wages?month=abc", "/wages?month=2099-01", f"/wages/{tech}",
                "/wages/rates"):
        assert client.get(url).status_code == 200, url
    assert client.get("/wages/999999").status_code == 404
    staff = app.test_client()
    login(staff, "staff1")
    for url in ("/wages", f"/wages/{tech}", "/wages/rates"):
        assert staff.get(url).status_code == 403, url
    assert post(staff, "/wages/rates", {f"p_{two['screen']}_{tech}": "1"}).status_code == 403
    if _has_role(app, "ACCOUNTING"):
        acc = app.test_client()
        login(acc, "acc1")
        assert acc.get("/wages/rates").status_code == 200
        assert post(acc, "/wages/rates", {f"p_{two['screen']}_{tech}": "1"}, token_page="/wages/rates").status_code == 403


def _has_role(app, code):
    with app.app_context():
        return db.session.execute(select(Role.id).where(Role.code == code)).first() is not None


# ================================================================ SHR: ลิงก์ใบตรวจรับเครื่อง
def test_shr01_link_lifecycle(app, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    u = two["user"]
    with app.app_context():
        with pytest.raises(ValidationError, match="หลายบริษัท"):
            intake_report.create_link([j1, j3], u)
        with pytest.raises(ValidationError):
            intake_report.create_link([], u)
        link = intake_report.create_link([j1, j2], u)
        again = intake_report.create_link([j2, j1, j1], u)  # ชุดเดิม (เรียงต่าง / ซ้ำ) = ลิงก์เดิม
        assert again.id == link.id
        token = intake_report.token(link)
        assert intake_report.open_link(token).id == link.id
        assert intake_report.open_link(token[:-2] + "xx") is None
        assert intake_report.open_link("garbage") is None
        rs.delete_repair(j2, u)
        assert [r.id for r in intake_report.link_repairs(link)] == [j1]
        intake_report.revoke(link.id, u)
        assert intake_report.open_link(token) is None
        with pytest.raises(ServiceError):
            intake_report.revoke(999999, u)


def test_shr02_public_page_no_price_and_gone_after_expiry(app, client, two):  # noqa: F811
    j1 = two["jobs"][0]
    with app.app_context():
        r = _job(j1)
        rs.update_repair(j1, rs.RepairData(problem_description="จอแตก", received_at=r.received_at, items=[
            rs.ItemData(description="เปลี่ยนหน้าจอ", price="2600", fault_type_id=two["screen"])]), r.version,
            two["user"], True)
        link = intake_report.create_link([j1], two["user"])
        token = intake_report.token(link)
    anon = app.test_client()
    page = anon.get(f"/s/{token}")
    body = page.get_data(as_text=True)
    assert page.status_code == 200 and "2,600" not in body and "2600" not in body and "เปลี่ยนหน้าจอ" in body
    assert page.headers["X-Robots-Tag"].startswith("noindex") and page.headers["Cache-Control"] == "no-store"
    assert anon.get(f"/s/{token}/media/999999").status_code == 404
    assert anon.get(f"/s/{token}?q=" + "x" * 500).status_code == 200
    assert anon.get(f"/s/{token}?page=abc").status_code == 200
    with app.app_context():
        assert db.session.get(ShareLink, link.id).view_count == 1
        db.session.get(ShareLink, link.id).expires_at = utcnow() - timedelta(seconds=1)
        db.session.commit()
    assert anon.get(f"/s/{token}").status_code == 404
    assert anon.get(f"/s/{token}/pdf").status_code == 404


def test_shr03_staff_without_export_cannot_make_links(app, client, two):  # noqa: F811
    login(client, "staff1")
    r = post(client, "/repairs/intake-report/link", {"ids": two["jobs"][:1]})
    assert r.status_code in (302, 403)
    with app.app_context():
        perms = rbac.role_permission_keys(db.session.execute(select(Role).where(Role.code == "STAFF")).scalar_one()) \
            if hasattr(rbac, "role_permission_keys") else None
        if r.status_code == 302:
            assert perms is None or "repairs:export" in perms
        else:
            assert db.session.execute(select(ShareLink)).first() is None


# ================================================================ ROL / STS: บทบาท · สถานะ
def test_rol01_role_by_name_only(app, two):  # noqa: F811
    with app.app_context():
        actor = db.session.get(User, two["user"])
        a = rbac.create_role(rbac.RoleData(name="  ช่าง   หน้าร้าน ", template="TECHNICIAN", code="TECHNICIAN"), actor)
        assert a.name == "ช่าง หน้าร้าน" and a.code == "TECHNICIAN"  # รหัสแม่แบบยังว่าง = ใช้รหัสแม่แบบ
        b = rbac.create_role(rbac.RoleData(name="ช่าง กะดึก", template="TECHNICIAN", code="TECHNICIAN"), actor)
        c = rbac.create_role(rbac.RoleData(name="ผู้ช่วย"), actor)
        assert re.fullmatch(r"ROLE\d{2}", b.code) and int(c.code[4:]) == int(b.code[4:]) + 1
        for bad in ("", "   "):
            with pytest.raises(ValidationError):
                rbac.create_role(rbac.RoleData(name=bad), actor)
        with pytest.raises(ServiceError, match="ชื่อนี้"):
            rbac.create_role(rbac.RoleData(name="ช่าง หน้าร้าน"), actor)
        with pytest.raises(ValidationError):
            rbac.create_role(rbac.RoleData(name="x", code="NOPE"), actor)


def test_sts01_statuses_by_name_and_guards(app, two):  # noqa: F811
    u = two["user"]
    with app.app_context():
        s = master.create_status("รออะไหล่ต่างประเทศ", False, u)
        assert re.fullmatch(r"ST\d{2}", s.code) and s.color
        with pytest.raises(ServiceError):
            master.create_status("รออะไหล่ต่างประเทศ", False, u)
        with pytest.raises(ValidationError):
            master.set_status_active(_st("RECEIVED").id, False, u)
        closed = [x for x in master.statuses() if x.is_closed and x.is_active]
        for x in closed[:-1]:
            master.set_status_active(x.id, False, u)
        with pytest.raises(ValidationError):
            master.set_status_active(closed[-1].id, False, u)
        master.set_status_active(s.id, False, u)
        assert s.id not in [x.id for x in master.statuses() if x.is_active]


# ================================================================ LCK: ปิดงาน = ดูอย่างเดียว
def test_lck01_closed_job_cannot_change_photos_or_items_via_http(app, client, two):  # noqa: F811
    j1 = two["jobs"][0]
    with app.app_context():
        _move(j1, "CLOSED_PASS", two["user"])
        v = _job(j1).version
    login(client, "root")
    url = f"/repairs/{j1}"
    post(client, f"{url}/notes", {"body": "หลังปิด"}, token_page=url)
    post(client, f"{url}/actual-price", {"actual_price": "999", "version": v}, token_page=url)
    with app.app_context():
        r = _job(j1)
        assert r.version == v and r.actual_price != 999 and not rs.notes(j1)


def test_clm05_claim_before_return_then_new_job_keeps_one_device(app, two):  # noqa: F811
    j1 = two["jobs"][0]
    u = two["user"]
    with app.app_context():
        _move(j1, "CLOSED_PASS", u)
        lot_id = _job(j1).lot_id
        db.session.get(Lot, lot_id).lot_date -= timedelta(days=3)
        db.session.commit()
        total = _counts(lot_id)["total"]
        claim = claims.open_claim(j1, "ตกน้ำ", u)
        claim = claims.close_claim(j1, claim.id, "NEW_JOB", None, None, u)
        new = _job(claim.new_repair_id)
        c = _counts(lot_id)
        assert new.lot_id == lot_id and c["total"] == total and c["returned"] == 0
        assert stock.state_of(_job(j1)) == "returned"


def test_clm06_second_claim_before_return_stays_in_claim_lot(app, two):  # noqa: F811
    """เส้นทางจริงบนหน้าจอ: ส่งคืน → เคลมรอบ 1 → ปิดเคลม (ยังไม่ส่งคืน) → ปุ่มเปิดเคลมยังขึ้น → เคลมรอบ 2"""
    j1 = two["jobs"][0]
    u = two["user"]
    with app.app_context():
        _move(j1, "CLOSED_PASS", u)
        stock.return_to_company([j1], None, u)
        first = claims.open_claim(j1, "จอดับ", u)
        claim_lot = _job(j1).lot_id
        claims.close_claim(j1, first.id, "FIXED", None, None, u)
        db.session.get(Lot, claim_lot).lot_date -= timedelta(days=2)
        db.session.commit()
        claims.open_claim(j1, "จอดับอีก", u)
        assert _job(j1).lot_id == claim_lot and _counts(claim_lot)["returned"] == 0


def test_ui01_menu_spinner_moves_to_last_clicked_item(app, client, two):  # noqa: F811
    js = open("app/static/js/app.js", encoding="utf-8").read()
    assert 'going.classList.remove("is-going")' in js.split("function startLoading")[1].split("if (timer)")[0]


def test_lrt01_due_query_has_no_collation_clash(app):
    """ฐานข้อมูลที่ตั้ง utf8mb4_unicode_ci (MariaDB ของ Render ฟรี) — CAST(id AS CHAR) ชน collation ของ audit_logs"""
    from app.modules.repairs import log_retention

    with app.app_context():
        sql = str(log_retention._due_stmt().compile(db.engine)).upper()
        assert "CAST(REPAIRS.ID AS CHAR" not in sql and "CONCAT(REPAIRS.ID)" in sql
        db.session.execute(db.text("SET SESSION collation_connection = 'utf8mb4_general_ci'"))
        try:
            assert log_retention.due_count() == 0  # คนละ collation กับตาราง ก็ยังไม่ error
        finally:
            db.session.rollback()
            db.session.close()
