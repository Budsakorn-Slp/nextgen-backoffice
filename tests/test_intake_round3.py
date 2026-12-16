"""รอบคอมมิต f43e09d · 5bd88eb · 8fbbf2a + งานที่ยังไม่ commit (ตรวจรูปแบบชีต)

- FIX: บันทึกเอกสาร PDF เดียวกันพร้อมกันจริง (สองเธรด) / เปิดงานซ้ำวันถัดไป
- IH: ประวัติการรับเครื่อง (ทีละเครื่อง / PDF / หลายเครื่อง), วันเวลารับในรายการซ่อม
- TAB: แท็บวิธีรับเครื่อง
- IMS: ข้อความแจ้งรูปแบบชีตไม่ตรงเทมเพลต
"""
import re
import threading

import pytest
from datetime import datetime, time, timedelta

from sqlalchemy import event, func, select, update

from app.core.i18n import translate
from app.core.timeutil import to_local
from app.extensions import db
from app.modules.devices.models import Device
from app.modules.repairs import sheet_import as si
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import ImportBatch, LotItem, Repair, RepairAttachment
from tests.conftest import csrf_token, login
from tests.test_pdf_import import _csrf, _read, handover_bytes, world  # noqa: F401
from tests.test_pdf_lots_cases import _save, _token, _viewer_role, lines_with

TEMPLATE_HEADER = ",".join(label for _, label, _ in si.COLUMNS)


def _local_utc(day, hh, mm):
    """เวลาไทยของวันนั้น → datetime UTC แบบที่เก็บในฐานข้อมูล"""
    from zoneinfo import ZoneInfo

    return datetime.combine(day, time(hh, mm), ZoneInfo("Asia/Bangkok")).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


# ═════════════════════════════════════════════ FIX — บันทึก PDF เดียวกันพร้อมกันจริง
def _race(app, client, world):  # noqa: F811
    """สองคนอ่านเอกสารเดียวกันแล้วกดบันทึกพร้อมกัน → (ผลของแต่ละคน)"""
    login(client, "root")
    page_a = _read(client, handover_bytes()).get_data(as_text=True)
    other = app.test_client()  # คนที่สอง (อีกเครื่อง / อีก session)
    login(other, "root")
    page_b = _read(other, handover_bytes()).get_data(as_text=True)

    # ทั้งสองคำขอผ่านการตรวจเลขเอกสารซ้ำ (ensure_new) ก่อนที่อีกฝั่งจะบันทึก แล้วค่อยสร้างงานพร้อมกัน
    gate = threading.Barrier(2, timeout=3)

    def after(conn, cursor, statement, params, context, executemany):
        s = statement.lower()
        if "select repairs.repair_code" in s and "external_ref" in s:
            try:
                gate.wait()
            except threading.BrokenBarrierError:
                pass

    with app.app_context():
        engine = db.engine
    event.listen(engine, "after_cursor_execute", after)
    results = {}

    def save(name, c, page):
        results[name] = _save(c, page, world)

    threads = [threading.Thread(target=save, args=("a", client, page_a)),
               threading.Thread(target=save, args=("b", other, page_b))]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
    finally:
        event.remove(engine, "after_cursor_execute", after)
    return results


def test_fix_01_same_pdf_saved_by_two_people_at_once(app, client, world):  # noqa: F811
    results = _race(app, client, world)
    codes = sorted(r.status_code for r in results.values())
    assert codes == [302, 400], codes
    loser = next(r for r in results.values() if r.status_code == 400).get_data(as_text=True)
    with app.app_context():
        reps = db.session.execute(select(Repair)).unique().scalars().all()
        assert len(reps) == 1 and reps[0].external_ref == "SR-TEST-000001"
        assert f"รับเข้าระบบแล้ว (งาน {reps[0].repair_code})" in loser  # บอกเลขงานของอีกคน
        assert _token(loser)  # เอกสารยังอยู่บนหน้า
        assert [a.kind for a in db.session.execute(select(RepairAttachment)).scalars()] == ["DOC"]
        assert db.session.execute(select(func.count(LotItem.id))).scalar() == 1  # ล็อตไม่มีงานเกิน


def test_fix_01b_no_leftover_device_after_race(app, client, world):  # noqa: F811
    _race(app, client, world)
    with app.app_context():
        assert db.session.execute(select(func.count(Device.id))).scalar() == 1


def test_fix_02_duplicate_ref_error_only_for_external_ref(app, world, super_admin):  # noqa: F811
    """IntegrityError อื่น (ไม่ใช่ external_ref) ต้องไม่ถูกแปลงเป็นข้อความ "รับเข้าระบบแล้ว" """
    import pytest

    from app.core.exceptions import DuplicateError
    from app.modules.devices import services as ds
    from app.modules.devices.services import DeviceData
    from app.modules.repairs import services as rs
    from app.modules.repairs.services import RepairData

    with app.app_context():
        dev = ds.create_device(world["incover"], DeviceData(brand_id=1, model_id=world["m15"],
                                                            serial_number="SNFIX0000001"), super_admin)
        rs.create_repair(world["incover"], dev.id, RepairData(problem_description="จอ"), super_admin,
                         external_ref="SR-X-1")
        with pytest.raises(DuplicateError, match="SR-X-1 รับเข้าระบบแล้ว"):
            rs.create_repair(world["incover"], dev.id, RepairData(problem_description="จอ"), super_admin,
                             acked={f"open:{r.id}" for r in rs.open_repairs_for_device(dev.id)},
                             external_ref="SR-X-1")
        assert db.session.execute(select(func.count(Repair.id))).scalar() == 1
        long_ref = "R" * 150  # ยาวเกินคอลัมน์ → ตัดเหลือ 100 ตัวอักษร
        rep = rs.create_repair(world["incover"], dev.id, RepairData(problem_description="จอ"), super_admin,
                               acked={f"open:{r.id}" for r in rs.open_repairs_for_device(dev.id)},
                               external_ref=long_ref)
        assert rep.external_ref == "R" * 100


# ═════════════════════════════════════════════ IH — ประวัติการรับเครื่อง
def test_ih_10_pdf_single_and_failed_batch_rows(app, client, world, super_admin):  # noqa: F811
    login(client, "root")
    assert _save(client, _read(client, handover_bytes()).get_data(as_text=True), world).status_code == 302
    with app.app_context():
        # นำเข้าชีตที่ไม่ผ่านเลย → 1 แถวในประวัติ ใช้ชื่อบริษัทจากชุดนำเข้า
        res = si.run(f"{TEMPLATE_HEADER}\n1,15 Plus,,,SNOK00001,,จอ,,,\n2,15 Plus,,,SNBAD0001,,,,,",
                     world["incover"], None, None, super_admin)
        assert len(res.created) == 1
        batch_code = res.batch_code
    page = client.get("/repairs/intake-history").get_data(as_text=True)
    assert "bi-file-earmark-pdf\"></i> PDF" in page and "SR" not in re.sub(r"<[^>]+>", "", page).split("PDF", 1)[0][-5:]
    assert batch_code in page and "สร้างงาน 1 / 2" in page and "ไม่ผ่าน 1" in page
    assert re.search(r'รวม <b class="text-body">2</b>.*?หลายเครื่อง 1 · PDF 1', page, re.S)
    assert 'aria-hidden="true"><i class="bi bi-chevron-right">' in page  # วันนี้ → ปุ่มวันถัดไปปิด


def test_ih_11_day_boundary_uses_thai_time(app, client, world, super_admin):  # noqa: F811
    login(client, "root")
    assert _save(client, _read(client, handover_bytes()).get_data(as_text=True), world).status_code == 302
    client.get("/repairs")  # อ่านข้อความแจ้ง "รับเครื่องแล้ว" ทิ้ง
    today = local_today()
    yesterday = today - timedelta(days=1)
    with app.app_context():
        code = db.session.execute(select(Repair.repair_code)).scalar_one()
        # บันทึกเมื่อวาน 23:59 เวลาไทย (= 16:59 UTC เมื่อวาน)
        db.session.execute(update(Repair).values(created_at=_local_utc(yesterday, 23, 59)))
        db.session.commit()
    assert code not in client.get("/repairs/intake-history").get_data(as_text=True)
    page = client.get(f"/repairs/intake-history?date={yesterday.isoformat()}").get_data(as_text=True)
    assert code in page and "23:59" in page
    assert f'date={today.isoformat()}' in page  # ดูวันก่อนหน้า → มีปุ่มไปวันถัดไป
    with app.app_context():
        db.session.execute(update(Repair).values(created_at=_local_utc(today, 0, 1)))
        db.session.commit()
    assert code in client.get("/repairs/intake-history").get_data(as_text=True)


def test_ih_12_permissions_and_escaping(app, client, world, make_user, super_admin):  # noqa: F811
    with app.app_context():
        res = si.run(f"{TEMPLATE_HEADER}\n1,15 Plus,,,SNXSS0001,,<script>x</script>,,,", world["incover"], None,
                     None, super_admin)
        db.session.execute(update(ImportBatch).values(failed_rows=[[1, "<img src=x onerror=alert(1)>"]]))
        db.session.commit()
        assert res.batch_code
    _viewer_role(app)
    make_user("viewer", "VIEWER")
    viewer = app.test_client()
    login(viewer, "viewer")
    page = viewer.get("/repairs/intake-history")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "กลับไปรับเครื่อง" not in html  # ดูได้ แต่ไม่มีปุ่มรับเครื่อง
    assert "<img src=x" not in html and "&lt;img src=x" in html and "<script>x" not in html
    anon = app.test_client()
    assert anon.get("/repairs/intake-history").status_code in (302, 401)


def test_ih_13_list_shows_received_date_and_time_in_each_language(app, client, world):  # noqa: F811
    login(client, "root")
    _save(client, _read(client, handover_bytes()).get_data(as_text=True), world, received_at="2026-12-12T09:00")
    page = client.get("/repairs?state=all").get_data(as_text=True)
    cell = re.search(r'data-label="วันเวลารับเครื่อง"[^>]*><div>([^<]+)<div[^>]*><i class="bi bi-clock"></i> ([^<]+)<', page)
    assert cell and cell.groups() == ("12/12/2569", "09:00")
    client.get("/lang/en")
    page = client.get("/repairs?state=all").get_data(as_text=True)
    assert "12/12/2026" in page and "วันเวลารับเครื่อง" not in page


# ═════════════════════════════════════════════ TAB — แท็บวิธีรับเครื่อง
def test_tab_01_receive_mode_tabs_active_and_history_icon(client, world):  # noqa: F811
    login(client, "root")
    for path in ("/repairs/new", "/repairs/import", "/repairs/import-pdf"):
        html = client.get(path).get_data(as_text=True)
        nav = re.search(r'<nav[^>]*วิธีรับเครื่อง[\s\S]*?</nav>|<ul[^>]*nav-underline[\s\S]*?</ul>', html)
        assert nav, path
        active = re.findall(r'<a[^>]*class="[^"]*\bactive\b[^"]*"[^>]*href="([^"]+)"|<a[^>]*href="([^"]+)"[^>]*class="[^"]*\bactive\b',
                            nav.group(0))
        hrefs = [a or b for a, b in active]
        # PDF ยุบเข้าหน้านำเข้ารวมแล้ว → แท็บที่ active คือ "เพิ่มหลายเครื่อง / ไฟล์"
        assert hrefs == [{"/repairs/import-pdf": "/repairs/import"}.get(path, path)], (path, hrefs)
        assert 'aria-current="page"' in nav.group(0)
        assert 'href="/repairs/intake-history"' in html


# ═════════════════════════════════════════════ IMS — ตรวจรูปแบบชีต (งานที่ยังไม่ commit)
def test_ims_01_messy_sheet_imports_only_device_rows(app, client, world, super_admin):  # noqa: F811
    text = "\n".join([
        "ส่งซ่อม ล็อต 12 01/12/69,,,,,,,,,",
        TEMPLATE_HEADER,
        "1,15 Plus,128 GB,Pink,SNMESS0001,,จอเสีย,NON,,",
        "2,15 Plus,128 GB,Black,SNMESS0002,,จอเสีย,NON,,",
        ",,,,,,,รวม 2 เครื่อง,,",
    ])
    with app.app_context():
        p = si.parse(text, local_today())
        assert len(p.rows) == 2 and all(r.ok for r in p.rows)
        assert not any("วันที่ 01/12/69" in n.message for n in p.notices)  # เลือกวันที่รับไว้แล้ว → ไม่เตือน
        res = si.run(text, world["incover"], None, local_today(), super_admin)
        assert len(res.created) == 2 and res.failed == []
        batch = db.session.execute(select(ImportBatch)).scalar_one()
        assert batch.failed_count == 0  # แถวรวม/ชื่อล็อต ไม่นับเป็นแถวที่ไม่ผ่าน


def test_ims_02_header_lower_than_five_lines_not_found(app):
    text = "\n".join(["หัวเอกสาร"] * 5 + [TEMPLATE_HEADER, "1,15 Plus,,,SNLOW0001,,จอ,,,"])
    with app.app_context():
        p = si.parse(text)
        assert "ไม่พบหัวตาราง" in p.notices[0].message and p.format_problem


def test_ims_03_data_column_beyond_header_is_reported(app):
    """ชีตมีข้อมูลในคอลัมน์ท้ายที่ไม่มีหัวตาราง (หัวตารางสั้นกว่าข้อมูล) → ควรแจ้งว่าไม่ได้นำเข้า"""
    text = "\n".join([TEMPLATE_HEADER, "1,15 Plus,,,SNEXTRA001,,จอ,,,,,,LOUIN"])
    with app.app_context():
        p = si.parse(text)
        assert any("คอลัมน์ที่ 13" in n.message and "LOUIN" in n.message for n in p.notices), \
            [n.message for n in p.notices]


def test_ims_04_notices_translated_to_english_and_chinese(app):
    text = "\n".join([
        "ส่งซ่อมYB ล็อต 70 26/11/69,,,,,,,,,",
        "ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON,สถานะ,",
        "1,15 Plus,128 GB,Pink,SNLAY00001,354564000000000,จอเสีย,NON,รอส่งYB,luoin",
        "2,15 Plus,128 GB,Black,SNLAY00002,3.54564E+14,จอเสีย,NON,รอส่งYB,mint",
        ",,,,,,,รวมราคา,,",
    ])
    with app.app_context():
        p = si.parse(text)
        msgs = [n.message for n in p.notices] + [m for r in p.rows for m in r.errors + r.warnings]
        msgs += [n.message for n in si.parse("ลำดับ,SN,IMEI,บริษัท\n1,SNX,,LOUIN").notices]
    missing = [(lang, m) for m in msgs for lang in ("en", "zh") if translate(m, lang) == m]
    assert missing == []


def test_ims_05_preview_page_template_hint_only_when_format_wrong(app, client, world):  # noqa: F811
    login(client, "root")
    token = csrf_token(client, "/repairs/import")
    good = si.template_csv().decode("utf-8").lstrip("﻿")
    page = client.post("/repairs/import", data={"csrf_token": token, "sheet_text": good, "action": "preview",
                                                "customer_id": world["incover"]}).get_data(as_text=True)
    assert "รูปแบบชีตไม่ตรงกับเทมเพลต" not in page and 'id="template-hint"' not in page
    assert "หมายเหตุการอ่านชีต" in page or "import-notices" not in page  # มีแค่ข้อความ info (ถ้ามี)
