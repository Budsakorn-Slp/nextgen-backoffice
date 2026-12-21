"""ใบปะหน้ากล่อง 100 × 75 มม.: เลือกข้อมูล · แก้ข้อความก่อนพิมพ์ (ไม่เปลี่ยนงาน) · บาร์โค้ด Code 128 · บันทึกประวัติการพิมพ์"""
from sqlalchemy import select

from app.core.audit import AuditAction
from app.modules.audit.models import AuditLog
from app.extensions import db
from app.modules.repairs import box_label
from app.modules.repairs.models import Repair
from tests.conftest import login
from tests.test_dashboard import jobs  # noqa: F401  (fixture)


def test_code128_checksum_and_patterns():
    assert len(box_label._PATTERNS) == 107 and len(set(box_label._PATTERNS)) == 107
    assert all(sum(map(int, p)) == 11 for p in box_label._PATTERNS[:106]) and sum(map(int, box_label._PATTERNS[106])) == 13
    # ตัวอย่างมาตรฐาน: "PJJ123C" → ผลรวมตรวจสอบ 879 mod 103 = 55
    assert box_label.code128_values("PJJ123C") == [104, 48, 42, 42, 17, 18, 19, 35, 55, 106]
    svg = box_label.code128_svg('A"<b>')
    assert svg.startswith("<svg") and "<b>" not in svg


def test_label_page_preview_and_print(client, jobs, super_admin):  # noqa: F811
    rid = jobs["ids"][0]
    login(client, "root")
    with client.application.app_context():
        r = db.session.get(Repair, rid)
        code, model = r.repair_code, r.device.title
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert f"/repairs/{rid}/box-label" in detail
    page = client.get(f"/repairs/{rid}/box-label").get_data(as_text=True)
    assert 'class="lbl"' in page and code in page and model in page and "<svg" in page and 'style="' not in page
    assert 'name="v_symptom"' in page and 'target="_blank"' in page and "box_label.js" in page
    # เลือกเฉพาะรุ่น + แก้ข้อความ + หมายเหตุ → หน้าพิมพ์มีแค่นั้น
    url = f"/repairs/{rid}/box-label/print?fs=1&f=device&f=sn&v_device=iPhone  แก้<เอง>&note=ห้ามวางซ้อน"
    printed = client.get(url).get_data(as_text=True)
    assert "iPhone แก้&lt;เอง&gt;" in printed and "ห้ามวางซ้อน" in printed and code in printed
    assert "อาการที่แจ้ง" not in printed and "data-print-now" in printed and 'style="' not in printed
    with client.application.app_context():
        assert db.session.get(Repair, rid).device.title == model  # แก้บนสติกเกอร์ไม่เปลี่ยนงาน
        log = db.session.execute(select(AuditLog).where(AuditLog.action == AuditAction.EXPORT)
                                 .order_by(AuditLog.id.desc())).scalars().first()
        assert log.after_data["format"] == "box-label" and code in log.summary


def test_label_requires_login(client, jobs):  # noqa: F811
    r = client.get(f"/repairs/{jobs['ids'][0]}/box-label")
    assert r.status_code in (302, 401)


def test_export_menu_and_label_picker(client, jobs, super_admin):  # noqa: F811
    login(client, "root")
    with client.application.app_context():
        r = db.session.get(Repair, jobs["ids"][1])
        code, sn = r.repair_code, r.device.serial_number
    home = client.get("/repairs/summary").get_data(as_text=True)
    assert 'data-sb-tip="Export"' in home and "ใบสรุปงานซ่อม" not in home and "/repairs/box-labels" in home
    page = client.get("/repairs/box-labels").get_data(as_text=True)
    assert "เครื่องที่รับล่าสุด" in page and code in page and 'style="' not in page
    assert "intake-tab active" in page and "bi-upc-scan" in page
    found = client.get(f"/repairs/box-labels?q={sn}").get_data(as_text=True)
    assert code in found and f"/repairs/{jobs['ids'][1]}/box-label" in found
    hit = client.get(f"/repairs/box-labels?q={code.lower()}")  # ยิงบาร์โค้ดเลขที่งาน → ไปหน้าใบปะหน้าเลย
    assert hit.status_code == 302 and hit.location.endswith(f"/repairs/{jobs['ids'][1]}/box-label")
    label = client.get(f"/repairs/{jobs['ids'][1]}/box-label").get_data(as_text=True)
    assert "intake-tab active" not in label  # หน้าใบปะหน้าเดี่ยวไม่มีแท็บ แต่เมนู Export ยัง active
    assert 'sb-link active" href="/repairs/summary"' in label
