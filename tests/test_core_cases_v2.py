"""Test cases รอบอัปเดต (หมายเหตุแก้/ลบได้, กำหนดส่ง, ORI/NON, นำเข้าจาก Google Sheet, หลายภาษา)
ID ตรงกับ docs/test-cases.md"""
import io
import re
import urllib.error
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from app.core.exceptions import NotFound, PermissionDenied, ServiceError, ValidationError
from app.core.i18n import js_catalog, translate
from app.core.timeutil import to_local, utcnow
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as ms
from app.modules.master_data.models import Brand, DeviceModel, FaultType, RepairStatus
from app.modules.repairs import gsheet, stock
from app.modules.repairs import services as rs
from app.modules.repairs import sheet_import as si
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair, RepairNote
from app.modules.repairs.services import ItemData, RepairData
from tests.conftest import csrf_token, login, make_closer, post

IMEI_A = "490154203237518"


@pytest.fixture
def job(app, super_admin, staff):
    with app.app_context():
        apple = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        co = cs.create_customer(CustomerData(full_name="LOUIN", customer_type="CORPORATE", phone="021111111"),
                                super_admin)
        dev = ds.create_device(co.id, DeviceData(brand_id=apple.id, model_id=m15.id, imei1=IMEI_A), super_admin)
        qc = ms.create_named("qc", "พี่โป้ง")
        shop = ms.named_list("shop")[0]
        r = rs.create_repair(co.id, dev.id, RepairData(problem_description="จอแตก", qc_id=qc.id,
                                                       repair_shop_id=shop.id), super_admin)
        return {"repair": r.id, "co": co.id, "device": dev.id, "m15": m15.id, "brand": apple.id, "qc": qc.id,
                "root": super_admin, "staff": staff}


def _edit_payload(client, rid, **extra):
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page).group(1)
    version = re.search(r'name="version"[^>]*value="(\d+)"', page).group(1)
    return {"csrf_token": token, "version": version, "problem_description": "จอแตก", **extra}


# ================================================================ NT — หมายเหตุภายใน
def test_nt_01_note_edit_delete_routes_and_ownership(app, client, job):
    rid = job["repair"]
    login(client, "staff1")
    assert post(client, f"/repairs/{rid}/notes", {"body": "โทรแจ้งลูกค้าแล้ว"}).status_code == 302
    with app.app_context():
        nid = db.session.execute(select(RepairNote.id)).scalar_one()
        other = rs.add_note(rid, "โน้ตของ root", job["root"]).id
    assert post(client, f"/repairs/{rid}/notes/{nid}", {"body": "โทรแจ้งแล้ว รอตอบ"}).status_code == 302
    post(client, f"/repairs/{rid}/notes/{other}", {"body": "แก้ของคนอื่น"})  # ไม่ใช่ของตัวเอง → flash
    post(client, f"/repairs/{rid}/notes/{other}/delete")
    with app.app_context():
        assert db.session.get(RepairNote, nid).body == "โทรแจ้งแล้ว รอตอบ"
        assert db.session.get(RepairNote, other).deleted_at is None
    assert post(client, f"/repairs/{rid}/notes/{nid}/delete").status_code == 302
    assert client.get(f"/repairs/{rid}").status_code == 200
    with app.app_context():
        assert db.session.get(RepairNote, nid).deleted_at is not None
        summaries = [a.summary for a in db.session.execute(select(AuditLog).where(
            AuditLog.entity_type == "repair", AuditLog.entity_id == str(rid))).scalars()]
        assert any("แก้หมายเหตุ" in s for s in summaries) and any("ลบหมายเหตุ" in s for s in summaries)


def test_nt_02_note_rules_service(ctx, job):
    rid, root, staff = job["repair"], job["root"], job["staff"]
    n = rs.add_note(rid, "a", staff)
    assert rs.update_note(rid, n.id, "a", staff, False).body == "a"  # ไม่เปลี่ยน → ไม่บันทึก
    with pytest.raises(ValidationError):
        rs.update_note(rid, n.id, "  ", staff, False)
    with pytest.raises(PermissionDenied):
        rs.delete_note(rid, n.id, root + 999, False)
    rs.update_note(rid, n.id, "x" * 80, root, True)  # ผู้อนุมัติแก้ของคนอื่นได้
    rs.delete_note(rid, n.id, root, True)
    for fn in (lambda: rs.update_note(rid, n.id, "b", staff, True), lambda: rs.delete_note(rid, 999999, staff, True),
               lambda: rs.delete_note(rid + 1, n.id, staff, True)):
        with pytest.raises(NotFound):
            fn()
    assert rs.notes(rid) == []


# ================================================================ DD — กำหนดส่ง / ORI-NON / ติ๊กอาการในหน้าแก้ไข
def test_dd_01_due_date_and_parts_origin_via_edit(app, client, job):
    rid = job["repair"]
    login(client, "root")
    due = (local_today() + timedelta(days=3)).isoformat()
    r = client.post(f"/repairs/{rid}/edit", data=_edit_payload(client, rid, due_date=due, parts_origin="ori"))
    assert r.status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, rid)
        assert rep.due_date.isoformat() == due and rep.parts_origin == "ORI"
    assert due in client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    # รูปแบบวันที่ผิด / ORI-NON ผิด → 400
    assert client.post(f"/repairs/{rid}/edit", data=_edit_payload(client, rid, due_date="31/02")).status_code == 400
    assert client.post(f"/repairs/{rid}/edit",
                       data=_edit_payload(client, rid, parts_origin="maybe")).status_code == 400
    # ว่าง = กลับไปใช้ค่าเริ่มต้น (วันรับ + วันค้าง)
    assert client.post(f"/repairs/{rid}/edit", data=_edit_payload(client, rid, due_date="")).status_code == 302
    with app.app_context():
        rep = db.session.get(Repair, rid)
        assert rep.due_date is None and rep.parts_origin == "ORI"  # ไม่ส่งช่อง ORI/NON = คงค่าเดิม
        assert rep.due_date is None  # ไม่มีค่าเริ่มต้น
    tech = make_closer(app)
    # ผู้ดูแล/ร้าน/QC ที่ถูกปิดใช้งาน ยังแสดงในหน้าแก้ไขของงานเดิม
    with app.app_context():
        shop = rep.repair_shop
        ms.update_named("shop", shop.id, shop.name, False)
        ms.update_named("qc", job["qc"], "พี่โป้ง", False)
        db.session.execute(db.update(Repair).where(Repair.id == rid).values(
            technician_id=tech, conditions=["อาการพิเศษ"]))
        from app.modules.users.models import User
        db.session.get(User, job["staff"]).is_active = False
        db.session.commit()
    page = client.get(f"/repairs/{rid}/edit").get_data(as_text=True)
    assert "พี่โป้ง" in page and "อาการพิเศษ" in page  # ผู้ดูแล/ร้านไม่แสดงในฟอร์ม แต่ต้องไม่หลุด


def test_dd_02_overview_tabs_and_export_tab(app, client, job):
    login(client, "root")
    with app.app_context():
        repairing = db.session.execute(select(RepairStatus).where(RepairStatus.code == "REPAIRING")).scalar_one().id
        rs.change_status(job["repair"], repairing, None, 1, job["root"], True)
    for tab in ("all", "repairing", "waiting", "overdue", "done"):
        assert client.get(f"/?tab={tab}").status_code == 200
        r = client.get(f"/repairs/export.csv?state=all&tab={tab}")
        assert r.status_code == 200
        body = r.data.decode("utf-8-sig")
        assert (job_code(app, job) in body) == (tab in ("all", "repairing"))


def job_code(app, job):
    with app.app_context():
        return db.session.get(Repair, job["repair"]).repair_code


# ================================================================ IM — นำเข้าหลายเครื่องจากชีต
HEADER = "ลำดับ\tรุ่น\tความจุ\tสี\tSN\tIMEI\tอาการ\tORI/NON\tร้านซ่อม\tวันที่\tIMEI2\tหมายเหตุ"


def _sheet(*rows):
    return "\n".join([HEADER, *["\t".join(r) for r in rows]])


def test_im_01_parse_edge_cases(ctx, job):
    today = local_today()
    old = (today - timedelta(days=400)).strftime("%d/%m/%Y")
    future = (today + timedelta(days=5)).isoformat()
    text = _sheet(
        ["1", "15 Plus", "1TB", "สีชมพู", "", "ABC", "จอ", "??", "", "", "", ""],
        ["2", "15 Plus", "", "", "SNOLD00001", "", "แบต", "N", "", old, "", "มีรอย"],
        ["3", "15 Plus", "", "", "SNFUT00001", "", "แบต", "O", "", future, "", ""],
        ["4", "15 Plus", "", "", "", IMEI_A, "x" * 1001, "", "", "", "", ""],
        ["5", "15 Plus", "", "", "SNTWO00001", "352748300326061", "จอ", "", "", "", "356789012345672", ""],
        ["", "", "", "", "", "", "", "", "", "", "", ""],
    )
    p = si.parse(text)
    r1, r2, r3, r4, r5 = p.rows
    assert "IMEI ต้องเป็นตัวเลข" in r1.errors and "ORI/NON อ่านไม่ออก" in r1.warnings[0]
    assert r1.capacity == "1TB" and r1.color == "สีชมพู"
    assert r2.ok and "เก่ากว่า 1 ปี" in r2.warnings[0] and r2.grade == "NON" and r2.note == "มีรอย"
    assert "วันที่รับเป็นวันในอนาคต" in r3.errors
    assert "ยาวเกิน" in r4.errors[0]
    assert (r5.imei1, r5.imei2) == ("352748300326061", "356789012345672")
    assert p.warned == 1 and len(p.ready) == 2
    # เครื่องที่มีอยู่แล้วแต่ไม่มีงานค้าง → เตือนว่าจะเปิดงานใหม่ให้เครื่องเดิม
    closed = db.session.execute(select(RepairStatus).where(RepairStatus.code == "CLOSED_PASS")).scalar_one().id
    rs.change_status(job["repair"], closed, None, 1, job["root"], True)
    again = _sheet(["1", "15 Plus", "", "", "", IMEI_A, "จอ", "", "", "", "", ""])
    assert "ยังไม่ได้ส่งคืนบริษัท" in si.parse(again).rows[0].errors[0]
    stock.return_to_company([job["repair"]], None, job["root"])
    assert "ยังอยู่ในประกัน" in si.parse(again).rows[0].warnings[0]
    db.session.get(Repair, job["repair"]).warranty_until = today - timedelta(days=1)  # หมดประกัน
    db.session.commit()
    p = si.parse(again)
    assert p.rows[0].ok and "มีเครื่องนี้ในระบบแล้ว" in p.rows[0].warnings[0]
    # เกินจำนวนแถว
    big = _sheet(*[[str(i), "15 Plus", "", "", f"SNBIG{i:05d}", "", "จอ", "", "", "", "", ""] for i in range(1, 6)])
    old_max = si.MAX_ROWS
    si.MAX_ROWS = 3
    try:
        p = si.parse(big)
        assert p.too_many and len(p.rows) == 3
    finally:
        si.MAX_ROWS = old_max
    with pytest.raises(ValueError):
        si.parse_date("14 พ.ย.")
    assert si.parse_date("") is None


def test_im_02_run_rules(app, ctx, job):
    with pytest.raises(ServiceError, match="บริษัท"):
        si.run("x", None, None, None, job["root"])
    with pytest.raises(ServiceError, match="ไม่มีแถว"):
        si.run(_sheet(["1", "Galaxy", "", "", "", "", "จอ", "", "", "", "", ""]), job["co"], None, None, job["root"])
    yesterday = local_today() - timedelta(days=1)
    text = _sheet(["1", "15 Plus", "", "", "SNRUN00001", "", "จอ", "", "", "", "", ""])
    res = si.run(text, job["co"], job["qc"], yesterday, job["root"])
    assert len(res.created) == 1 and not res.failed
    rep = db.session.get(Repair, res.created[0][0])
    assert rep.qc_id == job["qc"] and rep.received_at < utcnow() - timedelta(hours=3)
    # บริษัทถูกปิดใช้งาน → แถวล้มเหลวแต่ไม่ล้มทั้งชุด
    cs.set_active(job["co"], False, job["root"])
    res = si.run(_sheet(["7", "15 Plus", "", "", "SNRUN00002", "", "จอ", "", "", "", "", ""]), job["co"], None, None,
                 job["root"])
    assert res.created == [] and res.failed[0][0] == 7


def test_im_03_import_route_options_and_errors(app, client, job, monkeypatch):
    login(client, "staff1")
    assert f'value="{job["co"]}"' in client.get(f"/repairs/import?customer_id={job['co']}").get_data(as_text=True)
    assert client.post("/repairs/import", data={"sheet_text": "x"}).status_code == 400  # ไม่มี CSRF
    text = _sheet(["1", "15 Plus", "", "", "SNROUTE001", "", "จอ", "", "", "", "", ""])
    token = csrf_token(client, "/repairs/import")
    r = client.post("/repairs/import", data={"csrf_token": token, "sheet_text": text, "action": "preview",
                                             "customer_id": job["co"], "default_date": "bad-date"})
    assert r.status_code == 200 and "SNROUTE001" in r.get_data(as_text=True)
    r = client.post("/repairs/import", data={"csrf_token": token, "sheet_text": text, "action": "import",
                                             "customer_id": job["co"], "qc_id": job["qc"],
                                             "default_date": (local_today() - timedelta(days=2)).strftime("%d/%m/%Y")})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.execute(select(func.count(Repair.id))).scalar_one() == 2

    def broken(link):
        raise ServiceError("ดึงข้อมูลจาก Google Sheet ไม่สำเร็จ ลองใหม่อีกครั้ง", field="sheet_url")
    monkeypatch.setattr(gsheet, "fetch", broken)
    r = client.post("/repairs/import", data={"csrf_token": token, "sheet_url": "https://docs.google.com/x",
                                             "action": "fetch"})
    assert r.status_code == 400 and "ไม่สำเร็จ" in r.get_data(as_text=True)


# ================================================================ GS — ดึงชีตจากลิงก์ (กัน SSRF)
SID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
LINK = f"https://docs.google.com/spreadsheets/d/{SID}/edit"


class _Resp:
    def __init__(self, body, ctype="text/csv"):
        self.body, self.headers = body, {"Content-Type": ctype}

    def read(self, n):
        return self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_gs_01_fetch_errors_and_download(monkeypatch):
    assert gsheet._google_host("docs.google.com") and gsheet._google_host("doc-0s.googleusercontent.com")
    assert not gsheet._google_host("accounts.google.com") and not gsheet._google_host(None)
    with pytest.raises(ServiceError):
        gsheet.export_url("https://docs.google.com/document/d/" + SID)

    handler = gsheet._OnlyGoogle()
    with pytest.raises(ServiceError, match="ทุกคนที่มีลิงก์"):
        handler.redirect_request(None, None, 302, "Found", {}, "https://accounts.google.com/login")

    def raiser(exc):
        def _f(url):
            raise exc
        return _f
    for exc, msg in ((urllib.error.HTTPError(LINK, 403, "x", {}, None), "ทุกคนที่มีลิงก์"),
                     (urllib.error.HTTPError(LINK, 500, "x", {}, None), "ไม่สำเร็จ"),
                     (urllib.error.URLError("dns"), "ไม่สำเร็จ"), (TimeoutError(), "ไม่สำเร็จ"),
                     (ServiceError(gsheet.NOT_SHARED), "ทุกคนที่มีลิงก์")):
        monkeypatch.setattr(gsheet, "_download", raiser(exc))
        with pytest.raises(ServiceError, match=msg):
            gsheet.fetch(LINK)
    monkeypatch.setattr(gsheet, "_download", lambda url: ("text/csv", b"x" * (gsheet.MAX_BYTES + 1)))
    with pytest.raises(ServiceError, match="มากเกินไป"):
        gsheet.fetch(LINK)

    class _Opener:
        def open(self, req, timeout):
            assert req.full_url.endswith("/export?format=csv") and timeout == gsheet.TIMEOUT
            return _Resp("﻿รุ่น,อาการ\n".encode("utf-8"), "text/csv; charset=utf-8")
    monkeypatch.undo()
    monkeypatch.setattr(gsheet.urllib.request, "build_opener", lambda *h: _Opener())
    assert gsheet.fetch(LINK) == "รุ่น,อาการ\n"


# ================================================================ I18N
def test_i18n_01_translate_and_catalog(client, super_admin):
    assert translate("เข้าสู่ระบบ", "th") == "เข้าสู่ระบบ"
    assert translate("เข้าสู่ระบบ", "en") != "เข้าสู่ระบบ"
    assert translate("ข้อความที่ไม่มีในคำแปล xyz", "zh") == "ข้อความที่ไม่มีในคำแปล xyz"
    assert isinstance(js_catalog("en"), dict) and js_catalog("en")
    login(client, "root")
    for lang in ("en", "zh", "th"):
        client.get(f"/lang/{lang}")
        for path in ("/", "/repairs", "/repairs/new", "/repairs/import", "/companies", "/master-data/price-list"):
            assert client.get(path).status_code == 200, (lang, path)


# ================================================================ OPS
def test_ops_01_healthz_db_error(client, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("db down")
    monkeypatch.setattr(db.session, "execute", boom)
    r = client.get("/healthz")
    assert r.status_code == 503 and r.get_json() == {"status": "db_error"}


# ================================================================ MIG — ย้ายข้อมูลตั้งต้นขึ้นเครื่องใหม่ (flask data)
def test_mig_01_data_export_restore_roundtrip(app, job, tmp_path):
    runner = app.test_cli_runner()
    path = tmp_path / "seed.json.gz"
    with app.app_context():
        ms.save_prices(db.session.execute(select(FaultType)).scalars().first().id, {job["m15"]: "1,234.50"}, None,
                       job["co"])
    r = runner.invoke(args=["data", "export", str(path)])
    assert r.exit_code == 0 and "customers 1" in r.output and "users 2" in r.output
    # เครื่องที่มีงานซ่อมแล้ว → ไม่ยอมทับ / ไม่ใส่ --yes → ไม่ทำ
    assert "--yes" in runner.invoke(args=["data", "restore", str(path)]).output
    r = runner.invoke(args=["data", "restore", str(path), "--yes"])
    assert r.exit_code != 0 and "เครื่องใหม่" in r.output
    # จำลองเครื่องใหม่: ไม่มีเครื่อง/งาน และข้อมูลตั้งต้นต่างจากไฟล์
    with app.app_context():
        db.session.execute(db.text("SET FOREIGN_KEY_CHECKS=0"))
        for t in ("repair_items", "repairs", "device_identifiers", "devices", "customers", "qc_people"):
            db.session.execute(db.text(f"DELETE FROM {t}"))
        db.session.execute(db.text("SET FOREIGN_KEY_CHECKS=1"))
        db.session.commit()
    # --if-empty (เครื่องจริง): มีผู้ใช้อยู่แล้ว → ข้าม ไม่ทับข้อมูล
    r = runner.invoke(args=["data", "restore", str(path), "--yes", "--if-empty"])
    assert r.exit_code == 0 and "ข้าม" in r.output
    with app.app_context():
        assert not ms.named_list("qc")
    # ไฟล์มีบริษัทผู้ออกเอกสาร (issuer_companies) ด้วย
    import gzip
    import json
    assert "issuer_companies" in json.loads(gzip.open(path, "rt", encoding="utf-8").read())["tables"]
    r = runner.invoke(args=["data", "restore", str(path), "--yes"])
    assert r.exit_code == 0, r.output
    with app.app_context():
        assert cs.get(job["co"]).full_name == "LOUIN"
        assert ms.named_list("qc")[0].name == "พี่โป้ง"
        assert str(ms.price_map(job["m15"], job["co"])[
            db.session.execute(select(FaultType)).scalars().first().id]) == "1234.50"
    # ไฟล์จากฐานข้อมูลคนละเวอร์ชัน → ปฏิเสธ
    import gzip
    import json
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    data["alembic"] = "old"
    bad = tmp_path / "old.json.gz"
    with gzip.open(bad, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    assert "เวอร์ชัน" in runner.invoke(args=["data", "restore", str(bad), "--yes"]).output
    del data["tables"]["customers"]
    data["alembic"] = json.loads(gzip.open(path, "rt", encoding="utf-8").read())["alembic"]
    with gzip.open(bad, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    assert "ไม่มีตาราง" in runner.invoke(args=["data", "restore", str(bad), "--yes"]).output
    # ไฟล์จากเวอร์ชันก่อนหน้า (export ก่อนมี migration ใหม่) → นำเข้าได้
    data = json.loads(gzip.open(path, "rt", encoding="utf-8").read())
    with app.app_context():
        from alembic.script import ScriptDirectory
        from flask import current_app
        script = ScriptDirectory.from_config(current_app.extensions["migrate"].migrate.get_config())
        data["alembic"] = script.get_revision(data["alembic"]).down_revision
    with gzip.open(bad, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    r = runner.invoke(args=["data", "restore", str(bad), "--yes"])
    assert r.exit_code == 0, r.output
    # คอลัมน์ที่ไม่มีในเครื่องนี้ → ปฏิเสธ
    data["tables"]["qc_people"]["columns"].append("no_such_col")
    data["tables"]["qc_people"]["rows"] = [row + [None] for row in data["tables"]["qc_people"]["rows"]]
    with gzip.open(bad, "wt", encoding="utf-8") as f:
        json.dump(data, f)
    assert "no_such_col" in runner.invoke(args=["data", "restore", str(bad), "--yes"]).output


# ================================================================ IH — ประวัติการรับเครื่อง + วันเวลารับในรายการซ่อม
def test_ih_01_intake_history_and_received_time(app, client, job):
    code = job_code(app, job)
    with app.app_context():
        res = si.run(_sheet(["1", "15 Plus", "", "", "SNHIST0001", "", "จอ", "", "", "", "", ""],
                            ["2", "", "", "", "SNHIST0002", "", "จอ", "", "", "", "", ""]), job["co"], None, None, job["root"],
                     source="GSHEET")
        batch_repair = db.session.get(Repair, res.created[0][0])
        batch_code, batch_repair_code = res.batch_code, batch_repair.repair_code
        received = to_local(db.session.get(Repair, job["repair"]).received_at)
    login(client, "staff1")
    intake_page = client.get("/repairs/new").get_data(as_text=True)
    assert 'href="/repairs/intake-history"' in intake_page and "bi-clock-history" in intake_page
    for path in ("/repairs/import", "/repairs/import-pdf"):
        assert "bi-clock-history" in client.get(path).get_data(as_text=True)

    page = client.get("/repairs/intake-history").get_data(as_text=True)
    assert code in page and "ทีละเครื่อง" in page  # รับทีละเครื่อง → 1 แถวต่องาน
    assert batch_code in page and batch_repair_code in page and "Google Sheet" in page  # นำเข้าชีต → 1 แถวต่อครั้ง
    assert "สร้างงาน 1 / 2" in page and "ไม่ผ่าน 1" in page and "แถว 2:" in page
    assert "รวม <b class=\"text-body\">2</b>" in page
    # วันอื่น / วันที่ผิดรูปแบบ / วันอนาคต
    old = client.get(f"/repairs/intake-history?date={(local_today() - timedelta(days=3)).isoformat()}")
    assert code not in old.get_data(as_text=True) and "ยังไม่มีการรับเครื่องในวันนี้" in old.get_data(as_text=True)
    for bad in ("x", (local_today() + timedelta(days=9)).isoformat()):
        assert code in client.get(f"/repairs/intake-history?date={bad}").get_data(as_text=True)

    # รายการซ่อม: มีคอลัมน์วันเวลารับเครื่อง (วันที่ + เวลา)
    listing = client.get("/repairs").get_data(as_text=True)
    assert "วันเวลารับเครื่อง" in listing and received.strftime("%H:%M") in listing


def test_im_04_sheet_layout_notices_and_template_hint(app, client, job):
    """ชีตที่มีชื่อล็อตเหนือหัวตาราง / คอลัมน์เกิน / แถวรวม / IMEI ถูก Excel ปัด → แจ้งว่าไม่ตรงตรงไหน + ตัวอย่างเทมเพลต"""
    text = "\n".join([
        "ส่งซ่อมYB ล็อต 70 26/11/69,,,,,,,,,",
        "ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON,สถานะ,",
        "1,15 Plus,128 GB,Pink,SNLAY00001,354564000000000,จอเสีย,NON,รอส่งYB,luoin",
        "2,15 Plus,128 GB,Black,SNLAY00002,3.54564E+14,จอเสีย,NON,รอส่งYB,mint",
        ",,,,,,,รวมราคา,,",
    ])
    with app.app_context():
        p = si.parse(text)
        msgs = [n.message for n in p.notices]
        assert p.header and len(p.rows) == 2 and p.format_problem
        assert any("ส่งซ่อมYB ล็อต 70 26/11/69" in m and "ข้าม 1 บรรทัด" in m for m in msgs)
        assert any("วันที่ 26/11/69" in m for m in msgs)  # วันที่อยู่ในหัวชีต แต่ไม่มีคอลัมน์วันที่
        assert any('คอลัมน์ "สถานะ"' in m for m in msgs)
        assert any("คอลัมน์ที่ 10" in m and "luoin" in m for m in msgs)
        assert any("รวมราคา" in m for m in msgs) and any("IMEI 1 เครื่องลงท้ายด้วย 000000" in m for m in msgs)
        assert p.rows[0].ok and any("000000" in w for w in p.rows[0].warnings)
        assert not any("checksum" in w for w in p.rows[0].warnings)
        assert not p.rows[1].ok and "เลขยกกำลัง" in p.rows[1].errors[0]
        assert p.notices[0].level == "warning" and p.notices[-1].level == "info"  # เรียงจากเรื่องสำคัญก่อน
        # เทมเพลตถูกต้อง → ไม่มีคำเตือนรูปแบบ
        ok = si.parse(si.template_csv().decode("utf-8"))
        assert not ok.format_problem and all(r.ok for r in ok.rows)
        # ขาดคอลัมน์จำเป็น / ไม่มีหัวตาราง / คอลัมน์บริษัท
        p = si.parse("ลำดับ,SN,IMEI,บริษัท\n1,SNX,,LOUIN")
        assert p.notices[0].level == "danger" and 'ไม่มีคอลัมน์ "รุ่น"' in p.notices[0].message
        assert any('คอลัมน์ "บริษัท" ไม่ได้ใช้' in n.message for n in p.notices)
        assert "ไม่พบหัวตาราง" in si.parse("1,15 Plus,,,SNY,,จอ").notices[0].message

    login(client, "staff1")
    token = csrf_token(client, "/repairs/import")
    r = client.post("/repairs/import", data={"csrf_token": token, "sheet_text": text, "action": "preview",
                                             "customer_id": job["co"]})
    page = r.get_data(as_text=True)  # คอลัมน์ไม่ตรงเทมเพลต → modal อย่างเดียว
    assert r.status_code == 400 and "data-open" in page and "SNLAY00001" not in page
