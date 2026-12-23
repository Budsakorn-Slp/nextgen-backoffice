"""รอบ 11 — commit 58a793b / 6e72664 / 78118dc: ใบสรุปสด + รายละเอียดและรูปรายเครื่อง · ระบุรายการซ่อมทีหลัง
ปรับค่าแรงเดือนนี้ · งานที่ลบหายจากทุกที่ · ไฟล์ static เก็บในเบราว์เซอร์"""
from __future__ import annotations

import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import select, text

from app.extensions import db
from app.modules.repairs import services as rs
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair
from app.modules.wages import services as ws
from tests.conftest import csrf_token, login, media_file, post
from tests.test_round4 import two  # noqa: F401
from tests.test_wages import _close, _income, _items, _reopen, _rows, _status, shop  # noqa: F401

BASE = "/repairs/summary?status=all&date_from=2000-01-01"


def _head(client):
    return {"X-CSRFToken": csrf_token(client, "/repairs")}


def _sheet(client, extra=""):
    r = client.get(BASE + extra)
    assert r.status_code == 200, extra
    return r.get_data(as_text=True).split("<article")[1].split("</article>")[0]


def _attach(app, rid, user, n, stage="INTAKE"):
    with app.app_context():
        rs.save_media(rid, rs.prepare_media([(f"{i}.png", media_file()[0].getvalue()) for i in range(n)]), user, stage=stage)
        return [a.id for a in sorted(rs.attachments(rid), key=lambda a: a.id)]


# ---------------------------------------------------------------- R11-01 เลขรูปแปลก ๆ ต้องได้ข้อความผิดพลาด ไม่ใช่หน้า 500
@pytest.mark.parametrize("raw", ["²", "①", "9" * 30, "1,²", "๑"])
def test_r1101_odd_photo_ids_are_refused(client, two, raw):  # noqa: F811
    login(client, "root")
    r = client.post(f"/repairs/{two['jobs'][0]}/case-report.json", data={"photos": raw}, headers=_head(client))
    assert r.status_code == 400 and r.json["error"]


# ---------------------------------------------------------------- R11-02 ลบรูปเดียวที่เลือกไว้ → รูปที่เอาออกแล้วต้องไม่กลับมาเอง
def test_r1102_deleting_the_chosen_photo_keeps_the_others_out(app, client, two):  # noqa: F811
    a = two["jobs"][0]
    ids = _attach(app, a, two["user"], 3)
    login(client, "root")
    client.post(f"/repairs/{a}/case-report.json", data={"photos": str(ids[0])}, headers=_head(client))
    assert _sheet(client).count("?thumb=1") == 1
    with app.app_context():
        rs.delete_attachment(a, ids[0], two["user"])
    assert "?thumb=1" not in _sheet(client)
    data = client.get(f"/repairs/{a}/case-report.json").json
    assert [(p["id"], p["on"]) for p in data["photos"]] == [(ids[1], False), (ids[2], False)]


# ---------------------------------------------------------------- R11-03 ปิดไม่ได้ → ต้องไม่ใส่รายการซ่อมค้างไว้
def test_r1103_failed_bulk_close_leaves_the_job_untouched(app, shop):  # noqa: F811
    j1, j2, _ = shop["jobs"]
    with app.app_context():
        for rid in (j1, j2):
            _items(rid, [], shop["user"])
        db.session.execute(text("UPDATE repairs SET status_id = :s WHERE id = :i"), {"s": _status("PARTNER"), "i": j1})
        db.session.commit()
        done, problems = rs.bulk_close([j1, j2], _status("CLOSED_PASS"), None, shop["user"], True, shop["ca"],
                                       fault_ids=[shop["screen"]])
        assert len(done) == 1 and len(problems) == 1
        db.session.expire_all()
        assert not db.session.get(Repair, j1).items and not db.session.get(Repair, j1).is_closed
        assert db.session.get(Repair, j2).is_closed and len(db.session.get(Repair, j2).items) == 1
        done, problems = rs.bulk_close([j1], _status("CLOSED_PASS"), "ก" * 501, shop["user"], True, shop["ca"],
                                       fault_ids=[shop["screen"]])
        assert not done and problems and not db.session.get(Repair, j1).items


# ---------------------------------------------------------------- R11-04 ระบุรายการซ่อมหลายงาน
def test_r1104_bulk_items_edge_cases(app, client, shop):  # noqa: F811
    j1, j2, j3 = shop["jobs"]
    with app.app_context():
        for rid in shop["jobs"]:
            _items(rid, [], shop["user"])
        rs.delete_repair(j3, shop["user"])
    login(client, "root")
    r = post(client, "/repairs/bulk-items", {"repair_ids": [str(j1), str(j3), "²", "999999"], "back": "/\t/evil.example",
                                             "fault_ids": [str(shop["screen"]), str(shop["screen"]), "x", "99999999"]}, token_page="/repairs")
    assert r.status_code == 302 and r.headers["Location"].split("?")[0] == "/repairs"
    page = client.get("/repairs").get_data(as_text=True)
    assert "ระบุรายการซ่อมแล้ว 1 งาน" in page and "ระบุรายการซ่อมไม่ได้ 1 งาน" in page
    with app.app_context():
        assert [i.fault_type_id for i in db.session.get(Repair, j1).items] == [shop["screen"]]
        assert not db.session.get(Repair, j3).items and _rows(j1) == []  # ยังไม่ปิด = ยังไม่มีค่าแรง
    # ไม่เลือกรายการ / มีแต่รายการที่ไม่มีจริง → ไม่บันทึกอะไร
    for faults in ([], ["99999999"]):
        post(client, "/repairs/bulk-items", {"repair_ids": str(j2), "fault_ids": faults}, token_page="/repairs")
    with app.app_context():
        assert not db.session.get(Repair, j2).items


def test_r1104b_bulk_items_reaches_no_price_for_staff(app, client, shop):  # noqa: F811
    j1 = shop["jobs"][0]
    with app.app_context():
        _items(j1, [], shop["user"])
    login(client, "staff1")
    assert client.get(f"/wages/{shop['ca']}").status_code == 403
    post(client, "/repairs/bulk-items", {"repair_ids": str(j1), "fault_ids": str(shop["screen"])}, token_page="/repairs")
    for url in ("/repairs", f"/repairs/{j1}", f"/repairs/{j1}/case-report.json"):
        assert "2600" not in (body := client.get(url).get_data(as_text=True)) and "2,600" not in body, url
    assert client.get("/repairs/summary").status_code == 403


# ---------------------------------------------------------------- R11-05 ปรับค่าแรงงานที่ปิดเดือนนี้
def test_r1105_apply_to_month_touches_only_paid_jobs_of_this_month(app, shop):  # noqa: F811
    j1, j2, j3 = shop["jobs"]
    today = local_today()
    with app.app_context():
        _close(j1, shop["ca"], shop["user"])
        _close(j2, shop["cb"], shop["user"])
        _close(j3, shop["ca"], shop["user"])
        rs.delete_repair(j3, shop["user"])
        ws.save_rates({(shop["screen"], shop["ca"]): "1500"}, shop["user"])
        assert ws.apply_to_month(today, shop["user"]) == 1
        assert ws.apply_to_month(today, shop["user"]) == 0  # กดซ้ำไม่เปลี่ยนอะไร
        assert _rows(j1)[0][2] == 1500 and _rows(j2)[0][2] == 800 and _income(shop["ca"]).amount == 1500
        ws.save_rates({(shop["screen"], shop["ca"]): ""}, shop["user"])  # ลบอัตรา ≠ ล้างค่าแรงที่ปิดไปแล้ว
        assert ws.apply_to_month(today, shop["user"]) == 0 and _rows(j1)[0][2] == Decimal("1500")
        _reopen(j1, shop["user"])
        assert ws.apply_to_month(today, shop["user"]) == 0 and _rows(j1) == []


# ---------------------------------------------------------------- R11-06 สิทธิ์ / งานที่ลบ / ไฟล์ผิดชนิด ของช่องพิมพ์ในใบสรุป
def test_r1106_case_report_endpoints_guard(app, client, two, make_user):  # noqa: F811
    from tests.conftest import mp4_bytes
    a, b = two["jobs"][:2]
    login(client, "root")
    head = _head(client)
    r = client.post(f"/repairs/{a}/case-report/photos", data={"files": (io.BytesIO(mp4_bytes(3)), "v.mp4")}, headers=head)
    assert r.status_code == 400 and r.json["error"]
    assert client.post(f"/repairs/{a}/case-report/photos", data={}, headers=head).status_code == 400
    assert client.get("/repairs/999999/case-report.json").status_code == 404
    with app.app_context():
        rs.delete_repair(b, two["user"])
    assert client.post(f"/repairs/{b}/case-report.json", data={"damage": "x"}, headers=head).status_code == 400
    assert client.post(f"/repairs/{b}/case-report/photos", data={"files": media_file()}, headers=head).status_code == 400
    with app.app_context():
        assert db.session.get(Repair, b).case_report is None and not rs.attachments(b) and not rs.attachments(a)
    anon = app.test_client()
    assert anon.get(f"/repairs/{a}/case-report.json").status_code in (302, 401)


def test_r1106b_photo_limit_per_job(app, client, two, monkeypatch):  # noqa: F811
    a = two["jobs"][0]
    monkeypatch.setattr(rs, "MAX_ATTACHMENTS", 2)
    _attach(app, a, two["user"], 2)
    login(client, "root")
    r = client.post(f"/repairs/{a}/case-report/photos", data={"files": media_file()}, headers=_head(client))
    assert r.status_code == 400 and "2" in r.json["error"]


# ---------------------------------------------------------------- R11-07 ข้อความที่พิมพ์: ไม่กลายเป็น HTML / สูตร Excel
def test_r1107_typed_details_are_plain_text(client, two):  # noqa: F811
    login(client, "root")
    client.post(f"/repairs/{two['jobs'][0]}/case-report.json",
                data={"damage": "<img src=x onerror=alert(1)>", "duration": "=1+1", "cause": "บรรทัด 1\r\nบรรทัด 2"}, headers=_head(client))
    html = _sheet(client)
    assert "<img src=x" not in html and "&lt;img src=x" in html and "บรรทัด 1\nบรรทัด 2" in html
    ws_ = load_workbook(io.BytesIO(client.get(BASE.replace("summary?", "summary.xlsx?")).data)).active
    cells = [c for row in ws_.iter_rows() for c in row if c.value == "=1+1"]
    assert cells and all(c.data_type == "s" for c in cells)


# ---------------------------------------------------------------- R11-08 ลิงก์เก่า / ค่าแปลกในเงื่อนไขใบสรุป
@pytest.mark.parametrize("extra", ["&doc_type=case&photos=all", "&details=zzz&shots=zzz", "&crows_set=1&crows=zzz", "&crows_set=1&shots=none",
                                   "&details=none", "&doc_type=receive&details=all&shots=all", "&doc_type=custom&details=all", "&batch_id=²&issuer=²"])
def test_r1108_summary_accepts_any_options(client, two, extra):  # noqa: F811
    login(client, "root")
    _sheet(client, extra)
    for page in ("summary/print?", "summary.xlsx?", "summary.csv?"):
        assert client.get(BASE.replace("summary?", page) + extra).status_code == 200, (page, extra)


def test_r1108b_photo_stage_filter_and_detail_link(app, client, two):  # noqa: F811
    a = two["jobs"][0]
    _attach(app, a, two["user"], 1, "INTAKE")
    _attach(app, a, two["user"], 2, "CLOSE")
    login(client, "root")
    assert [_sheet(client, f"&shots={s}").count("?thumb=1") for s in ("intake", "close", "all", "none")] == [1, 2, 3, 0]
    page = client.get(f"/repairs/{a}").get_data(as_text=True)
    assert "doc_type=case" not in page and "details=all" in page


# ---------------------------------------------------------------- R11-09 งานที่ลบ: ค้นหาไม่เจอไม่ว่าทางไหน แต่ประวัติยังอยู่
def test_r1109_deleted_job_is_not_found_anywhere(app, client, two):  # noqa: F811
    a = two["jobs"][0]
    with app.app_context():
        r = db.session.get(Repair, a)
        r.external_ref = "CONTRACT-77"
        db.session.commit()
        code, imei = r.repair_code, r.device.imei1
    login(client, "root")
    assert code in client.get(f"/repairs?q={code}").get_data(as_text=True)
    with app.app_context():
        rs.delete_repair(a, two["user"])
    link = f'href="/repairs/{a}"'
    for q in (code, imei, "CONTRACT-77"):
        for url in ("/repairs?q=", "/repairs?state=all&q=", "/?q=", "/repairs/box-labels?q=", "/repairs/intake-report?q=", "/repairs/summary?status=all&q=", "/stock?q="):
            assert link not in client.get(url + q).get_data(as_text=True), (url, q)
        assert code not in client.get(f"/repairs/export.csv?state=all&q={q}").get_data(as_text=True)
    assert code in client.get("/audit").get_data(as_text=True)


# ---------------------------------------------------------------- R11-10 cache ของไฟล์ static
def test_r1110_static_cache_headers(app, client):
    page = client.get("/login").get_data(as_text=True)
    url = next(p.split('"')[0] for p in page.split('href="')[1:] if "css/app.css" in p)
    assert "immutable" in client.get(url).headers["Cache-Control"]
    for other in ("/static/css/app.css", "/static/css/app.css?v=1", "/static/css/app.css?v=²"):  # ไม่ใช่เวอร์ชันปัจจุบัน → ห้ามจำยาว
        assert "immutable" not in client.get(other).headers.get("Cache-Control", ""), other
    assert client.get("/static/css/none.css?v=1").status_code == 404
    fonts = [p.split('"')[0] for p in page.split('href="')[1:] if ".woff2" in p.split('"')[0]]
    assert len(fonts) == 6
    for f in fonts:
        r = client.get(f)
        assert r.status_code == 200 and "max-age=2592000" in r.headers["Cache-Control"] and "Set-Cookie" not in r.headers
    for private in ("/", "/login"):
        assert "max-age=31536000" not in client.get(private).headers.get("Cache-Control", "")


# ---------------------------------------------------------------- R11-11 รอบของล็อตนับจากรอบที่ยังมีงานอยู่
def test_r1111_lot_round_after_middle_round_is_deleted(app, client, two):  # noqa: F811
    from app.modules.repairs.models import ImportBatch
    login(client, "root")

    def bring(sn):
        sheet = f"ลำดับ\tรุ่น\tSN\tIMEI\tอาการ\n1\tiPhone 15 Plus\t{sn}\t\tจอแตก"
        r = post(client, "/repairs/import", {"customer_id": two["a"], "default_date": "2026-11-26", "lot_ref": "LOT R11",
                                             "sheet_text": sheet, "action": "import"}, token_page="/repairs/import")
        assert r.status_code == 302, r.get_data(as_text=True)[:500]
        with app.app_context():
            b = db.session.execute(select(ImportBatch).order_by(ImportBatch.id.desc())).scalars().first()
            return b.id, b.lot_round
    first, n1 = bring("SNR1100001")
    second, n2 = bring("SNR1100002")
    assert (n1, n2) == (1, 2)
    with app.app_context():
        for rid in db.session.execute(select(Repair.id).where(Repair.import_batch_id == first)).scalars().all():
            rs.delete_repair(rid, two["user"])
    assert bring("SNR1100003")[1] == 3  # รอบ 2 ยังอยู่ → ถัดไปคือรอบ 3 ไม่ซ้ำเลขรอบ


# ---------------------------------------------------------------- R11-12 ค้นด้วยรูปสติ๊กเกอร์: ต้องไม่พาไปงานที่ลบแล้ว
def test_r1112_photo_search_skips_deleted_jobs(app, client, two, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from app.services import ocr
    a = two["jobs"][0]
    with app.app_context():
        imei = db.session.get(Repair, a).device.imei1
    monkeypatch.setattr(ocr, "read_sticker", lambda raw, models: (SimpleNamespace(to_dict=lambda: {"imei1": imei}), ""))
    login(client, "root")

    def search():
        return client.post("/repairs/api/photo-search", data={"file": media_file()}, headers=_head(client)).json["url"]
    assert search() == f"/repairs/{a}"
    with app.app_context():
        rs.delete_repair(a, two["user"])
    assert search().startswith("/devices/")
