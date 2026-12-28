"""ล็อต / ยอดเครื่อง · ส่งต่อร้านอื่น · ส่งคืนบริษัท (ครบล็อต / ทยอย) · เคลม · นำเข้าซ้ำในระยะประกัน"""
from __future__ import annotations

import io
import re
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.core.exceptions import PermissionDenied, ServiceError, ValidationError
from app.core.warnings import NeedsConfirmation
from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.models import Customer
from app.modules.master_data import services as master
from app.modules.master_data.models import RepairStatus
from app.modules.rbac.models import Permission, Role, RolePermission
from app.modules.repairs import claims, sheet_import, stock
from app.modules.repairs import services as rs
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair, RepairClaim, StockMove
from app.modules.repairs.services import RepairData
from app.modules.wages import services as ws
from tests.conftest import csrf_token, login, make_closer, media_file, post
from tests.test_round4 import IMEIS, two  # noqa: F401


def _job(rid) -> Repair:
    return db.session.get(Repair, rid, populate_existing=True)


def _move(rid, code, user, closer=None, note="ทดสอบ"):
    status = db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()
    return rs.change_status(rid, status.id, note, _job(rid).version, user, True, closer)


def _counts(rid):
    lot_id = _job(rid).lot_id
    return stock.lot_counts([lot_id])[lot_id]


def _kinds(rid):
    return [m.kind for m in reversed(stock.moves(repair_id=rid))]


# ================================================================ ยอดของล็อต + ส่งต่อ
def test_lot_balance_follows_every_step(app, two):  # noqa: F811
    j1, j2, j3 = two["jobs"]
    user = two["user"]
    with app.app_context():
        assert _job(j1).lot_id == _job(j2).lot_id != _job(j3).lot_id  # คนละบริษัท คนละล็อต
        c = _counts(j1)
        assert (c["total"], c["todo"], c["partner"], c["fixed"], c["returned"]) == (2, 2, 0, 0, 0)

        _move(j1, "REPAIRING", user)
        doc, n = stock.send_to_partner([j1], "  ร้าน   ช่างเอ ", "จอแตก", user)
        assert n == 1 and re.fullmatch(r"PT\d{4}-\d{4}", doc)
        c = _counts(j1)
        assert (c["total"], c["todo"], c["partner"]) == (2, 1, 1)
        assert _job(j1).partner_name == "ร้าน ช่างเอ" and stock.partner_names() == ["ร้าน ช่างเอ"]

        with pytest.raises(ValidationError, match="ส่งต่อไปแล้ว"):
            stock.send_to_partner([j1, j2], "ร้านบี", None, user)
        assert stock.state_of(_job(j2)) == "wait"  # ผิดเครื่องเดียว ไม่ส่งทั้งชุด
        with pytest.raises(ValidationError, match="รับคืนจากร้าน"):
            _move(j1, "CLOSED_PASS", user)

        assert stock.receive_from_partner([j1], None, user) == 1
        assert _job(j1).status.code == "REPAIRING" and _job(j1).partner_name is None  # กลับสถานะเดิม
        _move(j1, "CLOSED_PASS", user)
        assert _counts(j1)["fixed"] == 1 and _job(j1).returned_at is None
        doc, _ = stock.return_to_company([j1], None, user)
        c = _counts(j1)
        assert (c["total"], c["todo"], c["fixed"], c["returned"]) == (2, 1, 0, 1)
        assert _kinds(j1) == ["IN", "TO_PARTNER", "FROM_PARTNER", "RETURN"]
        assert _job(j1).warranty_until == local_today() + timedelta(days=90)
        assert stock.totals(two["a"])["here"] == 1


def test_bad_partner_input(app, two):  # noqa: F811
    with app.app_context():
        for ids, name in (([], "ก"), (two["jobs"][:1], "  "), (two["jobs"][:1], "x" * 101), ([999999], "ก")):
            with pytest.raises(ValidationError):
                stock.send_to_partner(ids, name, None, two["user"])
        with pytest.raises(ValidationError, match="ร้านส่งต่อ"):
            stock.receive_from_partner(two["jobs"][:1], None, two["user"])
        for code in ("PARTNER", "CLAIM"):  # เลือกสถานะพิเศษเองไม่ได้
            with pytest.raises(ValidationError):
                _move(two["jobs"][0], code, two["user"])


def test_log_cannot_be_changed(app, two):  # noqa: F811
    with app.app_context():
        for sql in ("UPDATE stock_moves SET note='x'", "DELETE FROM stock_moves"):
            with pytest.raises(Exception):
                db.session.execute(db.text(sql))
            db.session.rollback()
        assert db.session.execute(select(func.count(StockMove.id))).scalar() == 3


# ================================================================ ส่งคืน: ครบล็อต / ทยอย
def test_full_lot_company_must_wait_for_every_device(app, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    user = two["user"]
    with app.app_context():
        cs.set_return_rules(two["a"], True, 30, user)
        _move(j1, "CLOSED_PASS", user)
        with pytest.raises(ValidationError, match="ยังขาด 1 เครื่อง"):
            stock.return_to_company([j1], None, user)
        stock.send_to_partner([j2], "ร้านบี", None, user)
        with pytest.raises(ValidationError, match="ยังขาด 1 เครื่อง"):  # อยู่ร้านอื่นก็นับว่ายังขาด
            stock.return_to_company([j1], None, user)
        stock.receive_from_partner([j2], None, user)
        _move(j2, "CLOSED_FAIL", user)  # ซ่อมไม่ได้ก็นับว่าครบ
        with pytest.raises(ValidationError, match="ยังไม่ได้เลือกอีก 1"):
            stock.return_to_company([j1], None, user)
        assert stock.return_to_company(stock.returnable_ids(_job(j1).lot_id), None, user)[1] == 2
        assert _job(j1).warranty_until == local_today() + timedelta(days=30)
        assert _job(j2).warranty_until is None  # ซ่อมไม่สำเร็จ ไม่มีประกัน


def test_return_refuses_open_twice_and_mixed_companies(app, two):  # noqa: F811
    j1, _, j3 = two["jobs"]
    user = two["user"]
    with app.app_context():
        with pytest.raises(ValidationError, match="ยังไม่ปิดงาน"):
            stock.return_to_company([j1], None, user)
        _move(j1, "CLOSED_PASS", user)
        _move(j3, "CLOSED_PASS", user)
        with pytest.raises(ValidationError, match="บริษัทเดียว"):
            stock.return_to_company([j1, j3], None, user)
        stock.return_to_company([j1], None, user)
        with pytest.raises(ValidationError, match="ส่งคืนไปแล้ว"):
            stock.return_to_company([j1], None, user)
        with pytest.raises(ValidationError):  # ส่งคืนแล้วเปลี่ยนสถานะไม่ได้
            _move(j1, "RECEIVED", user)
        with pytest.raises(PermissionDenied):
            stock.undo_return(j1, user, False)
        stock.undo_return(j1, user, True)
        assert stock.state_of(_job(j1)) == "fixed" and _kinds(j1)[-1] == "UNDO_RETURN"
        _move(j1, "RECEIVED", user)


# ================================================================ เคลม
@pytest.fixture
def returned(app, two):  # noqa: F811
    """งานแรกซ่อมจอ 2,600 ช่าง A ปิดงานและส่งคืนแล้ว"""
    with app.app_context():
        user, rid = two["user"], two["jobs"][0]
        tech = master.create_named("closer", "ช่าง A").id
        ws.save_rates({(two["screen"], tech): "500"}, user)
        r = _job(rid)
        rs.update_repair(rid, RepairData(problem_description="จอแตก", received_at=r.received_at, items=[
            rs.ItemData(description="เปลี่ยนหน้าจอ", price="2600", fault_type_id=two["screen"])]), r.version, user, True)
        _move(rid, "CLOSED_PASS", user, tech)
        stock.return_to_company([rid], None, user)
        return two | {"job": rid, "tech": tech}


def _wage(w):
    return ws.income(local_today().replace(day=1), w["tech"])[0].amount


def test_claim_keeps_old_job_and_costs_nothing(app, returned):
    rid, user = returned["job"], returned["user"]
    with app.app_context():
        before = _job(rid)
        closed_at, closer, price, code = before.closed_at, before.closer_id, before.actual_price, before.repair_code
        claim = claims.open_claim(rid, "จอกระพริบ", user)
        r = _job(rid)
        assert (r.repair_code, r.status.code, r.returned_at, claim.in_warranty) == (code, "CLAIM", None, True)
        assert (r.closed_at, r.closer_id, r.actual_price) == (closed_at, closer, price)
        assert _wage(returned) == 500  # ค่าแรงรอบแรกไม่ถูกหัก
        for change in (lambda: rs.update_repair(rid, RepairData(problem_description="แก้"), r.version, user, True),
                       lambda: _move(rid, "CLOSED_PASS", user),
                       lambda: claims.open_claim(rid, "ซ้ำ", user)):
            with pytest.raises(ValidationError):
                change()
        claims.save_claim(rid, claim.id, [returned["screen"], 999999], "ลองเปลี่ยนสายแพ", user)
        assert stock.symptoms(_job(rid)) == "เปลี่ยนหน้าจอ"

        stock.send_to_partner([rid], "ร้านบี", None, user)  # ส่งต่อระหว่างเคลมได้
        with pytest.raises(ValidationError, match="รับคืนจากร้าน"):
            claims.close_claim(rid, claim.id, "FIXED", None, None, user)
        stock.receive_from_partner([rid], None, user)
        assert _job(rid).status.code == "CLAIM"
        claims.close_claim(rid, claim.id, "FIXED", None, returned["tech"], user)
        r = _job(rid)
        assert (r.status.code, r.closed_at, r.actual_price, _wage(returned)) == ("CLOSED_PASS", closed_at, price, 500)
        with pytest.raises(ValidationError, match="ปิดแล้ว"):
            claims.save_claim(rid, claim.id, [], "x", user)
        until = r.warranty_until
        stock.return_to_company([rid], None, user)
        assert _job(rid).warranty_until == until  # เคลมแล้วไม่ต่ออายุประกัน
        assert claims.open_claim(rid, "อีกครั้ง", user).round_no == 2


def test_claim_rejected_or_new_job(app, returned):
    rid, user = returned["job"], returned["user"]
    with app.app_context():
        claim = claims.open_claim(rid, "ตกน้ำ", user)
        claims.save_claim(rid, claim.id, [returned["screen"]], None, user)
        with pytest.raises(ValidationError):
            claims.close_claim(rid, claim.id, "", None, None, user)
        total = _counts(rid)["total"]
        lot_id = _job(rid).lot_id
        claim = claims.close_claim(rid, claim.id, "NEW_JOB", "นอกเงื่อนไข", None, user)
        new = _job(claim.new_repair_id)
        assert new.repair_code != _job(rid).repair_code and new.status.code == "RECEIVED"
        assert [(i.fault_type_id, i.price) for i in new.items] == [(returned["screen"], 2600)]  # คิดราคาตามใบราคา
        assert claims.source_of(new.id).repair_id == rid
        assert new.lot_id == lot_id and stock.lot_counts([lot_id])[lot_id]["total"] == total  # ไม่นับเครื่องซ้ำ
        assert stock.state_of(_job(rid)) == "returned"
        assert _kinds(rid)[-1] == "NEW_JOB"
        with pytest.raises(ValidationError):
            stock.undo_return(rid, user, True)


def test_open_claim_needs_successful_closed_job(app, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    with app.app_context():
        with pytest.raises(ValidationError):
            claims.open_claim(j1, "x", two["user"])
        _move(j2, "CLOSED_FAIL", two["user"])
        with pytest.raises(ValidationError):
            claims.open_claim(j2, "x", two["user"])


def test_partner_job_pays_no_wage(app, returned):
    j2, user = returned["jobs"][1], returned["user"]
    with app.app_context():
        r = _job(j2)
        rs.update_repair(j2, RepairData(problem_description="จอแตก", received_at=r.received_at, items=[
            rs.ItemData(description="เปลี่ยนหน้าจอ", price="2600", fault_type_id=returned["screen"])]), r.version, user, True)
        stock.send_to_partner([j2], "ร้านบี", None, user)
        stock.receive_from_partner([j2], None, user)
        _move(j2, "CLOSED_PASS", user, returned["tech"])
        assert _wage(returned) == 500  # เฉพาะงานแรก


# ================================================================ นำเข้าซ้ำในระยะประกัน
def _sheet(imei):
    return f"ลำดับ\tรุ่น\tIMEI\tอาการ\n1\t15 Plus\t{imei}\tจอดับ"


def test_reimport_within_warranty_becomes_claim(app, returned):
    rid, user = returned["job"], returned["user"]
    with app.app_context():
        preview = sheet_import.parse(_sheet(IMEIS[0]), None, returned["a"])
        assert preview.rows[0].claim_code == _job(rid).repair_code and preview.rows[0].ok
        jobs = db.session.execute(select(func.count(Repair.id))).scalar()
        first_lot = _job(rid).lot_id
        result = sheet_import.run(_sheet(IMEIS[0]), returned["a"], None, None, user)
        assert result.claimed == [_job(rid).repair_code] and not result.failed
        assert db.session.execute(select(func.count(Repair.id))).scalar() == jobs  # ไม่เปิดงานใหม่
        r = _job(rid)
        assert r.status.code == "CLAIM" and r.open_claim.symptom == "จอดับ"
        assert r.problem_description == "จอแตก"  # อาการเดิมยังอยู่
        assert r.lot_id != first_lot and stock.lot_counts([first_lot])[first_lot]["returned"] == 1


def test_reimport_after_warranty_is_a_new_job(app, returned):
    rid, user = returned["job"], returned["user"]
    with app.app_context():
        _job(rid).warranty_until = local_today() - timedelta(days=1)
        db.session.commit()
        result = sheet_import.run(_sheet(IMEIS[0]), returned["a"], None, None, user)
        assert result.claimed == [] and len(result.created) == 1 and result.created[0][0] != rid
        assert db.session.execute(select(func.count(RepairClaim.id))).scalar() == 0


def test_receiving_again_by_hand_warns(app, returned):
    with app.app_context():
        r = _job(returned["job"])
        with pytest.raises(NeedsConfirmation):
            rs.create_repair(r.customer_id, r.device_id, RepairData(problem_description="x"), returned["user"])


# ================================================================ หน้าจอ + สิทธิ์
def test_pages_flow(app, client, returned):
    rid, j2 = returned["job"], returned["jobs"][1]
    with app.app_context():
        lot_id = _job(j2).lot_id
    login(client, "root")
    page = client.get("/stock").get_data(as_text=True)
    assert f"/stock/lots/{lot_id}" in page and "data-back" in page and 'id="page-loading"' in page
    assert "data-back" not in client.get("/").get_data(as_text=True)
    assert client.get("/stock/lots/999999").status_code == 404
    lot_url = f"/stock/lots/{lot_id}"
    r = post(client, "/stock/action", {"lot_id": lot_id, "repair_ids": [j2], "action": "send",
                                       "partner_name": "ร้านบี", "note": "ด่วน"}, token_page=lot_url)
    assert r.status_code == 302
    page = client.get(f"{lot_url}?state=partner").get_data(as_text=True)
    assert "ร้านบี" in page and "2,600" not in page
    doc = re.search(r"/stock/docs/(PT\d{4}-\d{4})\.xlsx", page).group(0)
    file = client.get(doc)
    assert file.status_code == 200
    from openpyxl import load_workbook
    cells = [c.value for row in load_workbook(io.BytesIO(file.data)).active for c in row]
    assert IMEIS[1] in cells and "ร้านบี" in cells
    assert client.get("/stock/docs/PT0000-9999.xlsx").status_code == 404
    assert client.get("/stock/log?kind=TO_PARTNER").status_code == 200
    page = client.get(f"/repairs/{j2}").get_data(as_text=True)
    assert "อยู่ที่ร้าน" in page and 'value="receive"' in page

    detail = f"/repairs/{rid}"
    assert 'id="panel-claim"' in client.get(detail).get_data(as_text=True)
    assert post(client, f"{detail}/claims", {"symptom": "จอดับ"}, token_page=detail).status_code == 302
    page = client.get(detail).get_data(as_text=True)
    assert "old-block" in page and "claim-block" in page and 'name="claim_faults"' in page and 'style="' not in page
    claim_id = re.search(rf"/repairs/{rid}/claims/(\d+)", page).group(1)
    post(client, f"{detail}/claims/{claim_id}", {"claim_faults": [returned["screen"]], "claim_note": "ok",
                                                 "action": "close", "outcome": "NEW_JOB"}, token_page=detail)
    with app.app_context():
        assert claims.for_repair(rid)[0].outcome is None and not claims.for_repair(rid)[0].items  # ไม่เลือกคนปิดงาน → ไม่บันทึก
    post(client, f"{detail}/claims/{claim_id}", {"claim_faults": [returned["screen"]], "claim_note": "ok", "action": "close",
                                                 "outcome": "NEW_JOB", "closer_id": returned["tech"]}, token_page=detail)
    page = client.get(detail).get_data(as_text=True)
    assert "นอกเงื่อนไข เปิดงานซ่อมใหม่" in page and "claim-block" not in page
    with app.app_context():
        new = claims.for_repair(rid)[0].new_repair_id
    assert "เปิดต่อจากเคลมของงาน" in client.get(f"/repairs/{new}").get_data(as_text=True)
    assert client.get(f"/repairs/{rid}/edit").status_code == 302
    for lang in ("en", "zh"):
        client.get(f"/lang/{lang}")
        for url in ("/stock", lot_url, "/stock/log", detail):
            assert client.get(url).status_code == 200


def test_return_rules_page(app, client, two):  # noqa: F811
    login(client, "root")
    url = f"/companies/{two['a']}/return-rules"
    assert post(client, url, {"full_lot": "1", "warranty_days": "45"}, token_page="/companies").status_code == 302
    post(client, url, {"full_lot": "1", "warranty_days": "-1"}, token_page="/companies")
    with app.app_context():
        c = db.session.get(Customer, two["a"])
        assert (c.return_full_lot, c.warranty_days) == (True, 45)


def test_qc_can_work_but_never_sees_price(app, client, returned):
    login(client, "staff1")
    detail = f"/repairs/{returned['job']}"
    with app.app_context():
        lot_id = _job(returned["jobs"][1]).lot_id
    for url in ("/stock", f"/stock/lots/{lot_id}", "/stock/log", detail):
        page = client.get(url)
        assert page.status_code == 200 and "2,600" not in page.get_data(as_text=True), url
    post(client, f"{detail}/claims", {"symptom": "จอดับ"}, token_page=detail)
    page = client.get(detail).get_data(as_text=True)
    assert "claim-block" in page and "2,600" not in page
    assert app.test_client().get("/stock").status_code == 302


def test_view_only_user_cannot_move_devices(app, client, returned, make_user):
    with app.app_context():
        role = Role(code="VIEWER", name="ดูอย่างเดียว", is_active=True)
        view = db.session.execute(select(Permission).where(Permission.module == "repairs",
                                                           Permission.action == "view")).scalar_one()
        role.role_permissions = [RolePermission(permission_id=view.id)]
        db.session.add(role)
        db.session.commit()
        lot_id = _job(returned["jobs"][1]).lot_id
    make_user("view7", "VIEWER")
    login(client, "view7")
    page = client.get(f"/stock/lots/{lot_id}")
    assert page.status_code == 200 and 'name="repair_ids"' not in page.get_data(as_text=True)
    assert 'id="stock-form"' not in client.get(f"/repairs/{returned['jobs'][1]}").get_data(as_text=True)
    r = post(client, "/stock/action", {"repair_id": returned["jobs"][1], "action": "send", "partner_name": "x"})
    assert r.status_code == 403


def test_closing_needs_a_closer(app, client, two):  # noqa: F811
    j1, j2, _ = two["jobs"]
    login(client, "root")
    with app.app_context():
        closed = db.session.execute(select(RepairStatus.id).where(RepairStatus.code == "CLOSED_PASS")).scalar_one()
        version = _job(j1).version
    page = client.get(f"/repairs/{j1}").get_data(as_text=True)
    assert re.search(r'name="closer_id" required', page)
    assert page.count('data-bs-parent="#job-panels"') == 4  # เปลี่ยนสถานะ / ปิดงาน / ส่งต่อ / ย้ายเข้าล็อต เปิดได้ทีละแผง
    post(client, f"/repairs/{j1}/status", {"status_id": closed, "version": version}, token_page=f"/repairs/{j1}")
    assert "กรุณาเลือกคนปิดงานก่อนปิดงาน" in client.get(f"/repairs/{j1}").get_data(as_text=True)
    post(client, "/repairs/bulk-close", {"repair_ids": [j1, j2], "status_id": closed}, token_page="/repairs")
    assert "กรุณาเลือกคนปิดงานก่อนปิดงาน" in client.get("/repairs").get_data(as_text=True)
    with app.app_context():
        assert not _job(j1).is_closed and not _job(j2).is_closed


def test_return_is_confirmed_in_a_modal(app, client, two):  # noqa: F811
    j1 = two["jobs"][0]
    with app.app_context():
        _move(j1, "CLOSED_PASS", two["user"])
        lot_id = _job(j1).lot_id
    login(client, "root")
    detail = f"/repairs/{j1}"
    page = client.get(detail).get_data(as_text=True)
    assert 'data-bs-target="#return-modal"' in page and page.count('value="return"') == 1  # ปุ่มส่งจริงอยู่ใน modal เท่านั้น
    page = client.get(f"/stock/lots/{lot_id}").get_data(as_text=True)
    assert 'id="return-picked"' in page and 'id="return-all"' in page
    assert page.count('value="return"') == 1 and page.count('value="return_lot"') == 1
    post(client, "/stock/action", {"repair_id": j1, "action": "return"}, token_page=detail)
    assert 'id="return-modal"' not in client.get(detail).get_data(as_text=True)
    with app.app_context():
        assert _job(j1).returned_at


def test_closed_job_is_view_only_until_reopened(app, client, two):  # noqa: F811
    """ปิดงานแล้ว = ทึบ ดูได้อย่างเดียว แม้มีสิทธิ์อนุมัติ · เปิดงานอีกครั้งแล้วแก้ได้ · ช่างขึ้นตามคนปิดงาน"""
    jid, tech, u = two["jobs"][0], make_closer(app, "ช่างเอก"), two["user"]
    with app.app_context():
        note = rs.add_note(jid, "ก่อนปิด", u).id
        ids = {s.code: s.id for s in db.session.execute(select(RepairStatus)).scalars()}
        version = _job(jid).version
    login(client, "root")
    url = f"/repairs/{jid}"
    post(client, f"{url}/status", {"status_id": ids["CLOSED_PASS"], "version": version, "closer_id": tech}, token_page=url)
    page = client.get(url).get_data(as_text=True)
    assert "old-block" in page and "กดเปิดงานอีกครั้งถึงจะแก้ไขได้" in page and "เปิดงานอีกครั้ง</button>" in page
    assert re.search(r'<dd id="technician">\s*ช่างเอก', page)
    for gone in ("data-auto-upload", 'name="technician_id"', 'name="actual_price"', f"{url}/notes", "data-media-del", f"{url}/items"):
        assert gone not in page, gone
    with app.app_context():
        job = _job(jid)
        assert job.technician_id == tech == job.closer_id
        v = job.version
        for call in (lambda: rs.add_note(jid, "x", u), lambda: rs.update_note(jid, note, "x", u, True),
                     lambda: rs.delete_note(jid, note, u, True), lambda: rs.set_actual_price(jid, "1", v, u, True),
                     lambda: rs.assign_technician(jid, None, v, u, True),
                     lambda: rs.update_repair(jid, rs.data_from(_job(jid)), v, u, True),
                     lambda: rs.change_status(jid, ids["CLOSED_FAIL"], None, v, u, True),
                     lambda: rs.add_attachments(jid, [("a.png", media_file()[0].read())], u)):
            with pytest.raises(ServiceError):
                call()
        assert _job(jid).version == v and rs.notes(jid)[0].body == "ก่อนปิด"
    assert client.get(f"{url}/edit").status_code == 302
    post(client, f"{url}/status", {"status_id": ids["REPAIRING"], "version": v, "note": "ลูกค้าแจ้งแก้"}, token_page=url)
    page = client.get(url).get_data(as_text=True)
    assert "old-block" not in page and "data-auto-upload" in page


def test_history_says_who_what_when_where(app, client, staff, two):  # noqa: F811
    jid, tech = two["jobs"][0], make_closer(app, "ช่างเอก")
    url = f"/repairs/{jid}"
    login(client, "root")
    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/126.0 Safari/537"}
    client.post(f"{url}/notes", data={"csrf_token": csrf_token(client, "/"), "body": "โทรแจ้งแล้ว"}, headers=ua)
    post(client, f"{url}/technician", {"technician_id": tech, "version": 1}, token_page=url)
    with app.app_context():
        rs.set_actual_price(jid, "4321", 2, two["user"], True)
    page = client.get(url).get_data(as_text=True)
    assert "เพิ่มหมายเหตุ: โทรแจ้งแล้ว" in page and "Windows · Chrome · IP 127.0.0.1" in page
    assert "ยังไม่ระบุ → ช่างเอก" in page and "(root)" in page and "4321" in page
    qc = app.test_client()
    login(qc, "staff1")  # ไม่มีสิทธิ์ดูราคา / ประวัติการใช้งาน → ไม่เห็นราคาและ IP
    page = qc.get(url).get_data(as_text=True)
    assert "เพิ่มหมายเหตุ: โทรแจ้งแล้ว" in page and "4321" not in page and "IP 127" not in page
