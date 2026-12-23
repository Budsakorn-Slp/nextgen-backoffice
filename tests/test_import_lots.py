"""LT — ชื่อล็อตของลูกค้าจากหัวชีต: เก็บไว้สืบกลับ · เตือนนำเข้าซ้ำ · กรองรายการ · ใบสรุป A4 ทั้งล็อต"""
import re
from datetime import date

from sqlalchemy import select

from app.extensions import db
from app.modules.repairs import import_lots
from app.modules.repairs.models import ImportBatch, Repair
from tests.conftest import login, post
from tests.test_core_cases_v2 import job  # noqa: F401 — fixture

TITLE = "ส่งซ่อมYB ล็อต 70 26/11/69"
SHEET = "\n".join([
    f"{TITLE},,,,,,,",
    "ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON",
    "1,15 Plus,128 GB,Pink,SNLOT00001,,จอเสีย,NON",
    "2,15 Plus,128 GB,Black,SNLOT00002,,แบตเสื่อม,ORI",
])


def _value(page: str, name: str) -> str:
    m = re.search(rf'name="{name}"[^>]*value="([^"]*)"', page) or re.search(rf'value="([^"]*)"[^>]*name="{name}"', page)
    return m.group(1) if m else ""


def test_lt_01_title_parsing(app):
    with app.app_context():
        assert import_lots.sheet_title(SHEET) == TITLE
        assert import_lots.sheet_title(SHEET.split("\n", 1)[1]) == ""  # หัวตารางอยู่บรรทัดแรก → ไม่มีหัวชีต
        assert import_lots.sheet_title("") == ""
    today = date(2026, 12, 16)
    assert import_lots.title_date(TITLE, today) == date(2026, 11, 26)  # 69 = พ.ศ. 2569
    assert import_lots.title_date("ล็อต 5 วันที่ 01/12/2026", today) == date(2026, 12, 1)
    assert import_lots.title_date("ล็อต 31/02/69", today) is None  # วันที่ไม่มีจริง
    assert import_lots.title_date("ล็อต 26/12/69", today) is None  # อนาคต
    assert import_lots.title_date("ล็อต 70", today) is None
    assert import_lots.clean_ref("  YB   ล็อต 70 ") == "YB ล็อต 70" and len(import_lots.clean_ref("x" * 300)) == 100


def test_lt_02_import_keeps_lot_and_list_summary_filter_by_it(app, client, job):  # noqa: F811
    login(client, "root")
    form = {"customer_id": job["co"], "sheet_text": SHEET, "action": "preview"}
    page = post(client, "/repairs/import", form, token_page="/repairs/import").get_data(as_text=True)
    # หัวชีต → เติมชื่อล็อต + วันที่รับให้ (แก้ได้) และยังไม่เคยนำเข้า
    assert _value(page, "lot_ref") == TITLE and _value(page, "lot_title_seen") == TITLE
    assert _value(page, "default_date") == "2026-11-26" and "เติมวันที่รับจากหัวชีตให้แล้ว" in page
    assert "ล็อตนี้เคยนำเข้าแล้ว" not in page

    # ผู้ใช้แก้ชื่อล็อตและล้างวันที่ → ระบบไม่เติมทับ
    keep = {**form, "lot_title_seen": TITLE, "lot_ref": "YB ล็อต 70", "default_date": ""}
    page = post(client, "/repairs/import", keep, token_page="/repairs/import").get_data(as_text=True)
    assert _value(page, "lot_ref") == "YB ล็อต 70" and _value(page, "default_date") == ""

    resp = post(client, "/repairs/import", {**keep, "default_date": "2026-11-26", "action": "import"},
                token_page="/repairs/import")
    assert resp.status_code == 302
    with app.app_context():
        batch = db.session.execute(select(ImportBatch)).scalar_one()
        assert (batch.lot_ref, batch.sheet_title, batch.created_count) == ("YB ล็อต 70", TITLE, 2)
        jobs = list(db.session.execute(select(Repair).where(Repair.import_batch_id == batch.id)).scalars())
        assert len(jobs) == 2
        batch_id, codes = batch.id, [r.repair_code for r in jobs]
        other = db.session.get(Repair, job["repair"]).repair_code
    done = client.get("/repairs/import?done=1").get_data(as_text=True)
    assert "YB ล็อต 70" in done and f"/repairs?batch_id={batch_id}" in done and "ใบสรุป A4 ทั้งล็อต" in done

    # นำเข้าซ้ำ: เตือนก่อน (ไม่บล็อก — เครื่องที่ยังมีงานเปิดอยู่ ระบบตรวจแยกรายแถวตามเดิม)
    page = post(client, "/repairs/import", keep, token_page="/repairs/import").get_data(as_text=True)
    assert "ล็อตนี้เคยนำเข้าแล้ว" in page and batch.batch_code in page

    # รายการงานซ่อม: กรองเฉพาะล็อต (รวมงานที่ปิดแล้ว) + แถบล็อต + พิมพ์ทั้งล็อต
    listing = client.get(f"/repairs?batch_id={batch_id}").get_data(as_text=True)
    assert all(c in listing for c in codes) and other not in listing
    assert "ล็อต: YB ล็อต 70" in listing and "ปิดงานแล้ว 0 จาก 2 เครื่อง" in listing and f"หัวชีต: {TITLE}" in listing
    assert f"/repairs/summary?batch_id={batch_id}" in listing and "ยกเลิกกรองล็อต" in listing
    found = client.get("/repairs?q=ล็อต+70&state=all").get_data(as_text=True)  # ค้นด้วยชื่อล็อต
    assert all(c in found for c in codes) and other not in found
    exported = client.get(f"/repairs/export.csv?batch_id={batch_id}").data.decode("utf-8-sig")
    assert all(c in exported for c in codes) and other not in exported

    # หน้างาน → ลิงก์กลับไปทั้งล็อต · ประวัติรับเครื่องแสดงชื่อล็อต
    with app.app_context():
        rid = db.session.execute(select(Repair.id).where(Repair.repair_code == codes[0])).scalar_one()
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert f"/repairs?batch_id={batch_id}" in detail and "ล็อต 70</span>" in detail and "YB ล็อต 70 ·" in detail
    assert "YB ล็อต 70" in client.get("/repairs/intake-history").get_data(as_text=True)

    # ใบสรุป A4: เลือกล็อต = ทุกเครื่องในล็อต ไม่สนช่วงวันที่ ใช้บริษัทของล็อต
    summary = client.get(f"/repairs/summary?batch_id={batch_id}&status=all").get_data(as_text=True)
    assert all(s in summary for s in ("SNLOT00001", "SNLOT00002")) and "จอแตก" not in summary
    assert "YB ล็อต 70" in summary and "ปิดงานแล้ว 0 จาก 2 เครื่อง" in summary and "LOUIN" in summary
    closed_only = client.get(f"/repairs/summary?batch_id={batch_id}").get_data(as_text=True)
    assert "SNLOT00001" not in closed_only  # ค่าเริ่มต้น = งานที่ปิดแล้ว
    csv_text = client.get(f"/repairs/summary.csv?batch_id={batch_id}&status=all").data.decode("utf-8-sig")
    assert "ล็อต,YB ล็อต 70" in csv_text and "SNLOT00002" in csv_text
