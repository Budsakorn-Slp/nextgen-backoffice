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


def test_ticked_symptoms_on_label(client, jobs, super_admin):  # noqa: F811
    from decimal import Decimal
    from app.modules.repairs.models import RepairItem
    rid = jobs["ids"][0]
    with client.application.app_context():
        db.session.add_all([RepairItem(repair_id=rid, description="เปลี่ยนจอ", price=Decimal("2500"), sort_order=0),
                            RepairItem(repair_id=rid, description="เปลี่ยนแบต", price=Decimal("900"), sort_order=1)])
        db.session.commit()
    login(client, "root")
    page = client.get(f"/repairs/{rid}/box-label").get_data(as_text=True)
    assert 'value="items"' in page and "อาการที่ติ๊ก" in page and "เปลี่ยนจอ, เปลี่ยนแบต" in page
    printed = client.get(f"/repairs/{rid}/box-label/print").get_data(as_text=True)  # ค่าเริ่มต้นพิมพ์ช่องนี้
    assert "เปลี่ยนจอ, เปลี่ยนแบต" in printed and "2,500" not in printed and "2500" not in printed
    off = client.get(f"/repairs/{rid}/box-label/print?fs=1&f=device").get_data(as_text=True)
    assert "เปลี่ยนจอ" not in off


def test_print_many_and_by_lot(client, jobs, super_admin):  # noqa: F811
    from app.modules.repairs.models import ImportBatch
    ids = jobs["ids"]
    with client.application.app_context():
        codes = {i: db.session.get(Repair, i).repair_code for i in ids}
        b = ImportBatch(batch_code="IMP-TEST-1", source="CSV", lot_ref="ล็อต 70", customer_id=db.session.get(Repair, ids[0]).customer_id,
                        total_rows=2, created_count=2, failed_count=0, created_by_id=super_admin)
        db.session.add(b)
        db.session.flush()
        for i in ids[:2]:
            db.session.get(Repair, i).import_batch_id = b.id
        db.session.commit()
        bid = b.id
    login(client, "root")
    page = client.get("/repairs/box-labels").get_data(as_text=True)
    assert 'name="batch_id"' in page and 'class="form-check-input bulk-check"' in page and "data-bulk-submit" in page
    lot = client.get(f"/repairs/box-labels?batch_id={bid}").get_data(as_text=True)
    assert lot.count('bulk-check" type="checkbox" name="ids"') == 2 and "ล็อต 70" in lot
    assert lot.count("checked") >= 3 and codes[ids[2]] not in lot  # ทั้งล็อตติ๊กไว้ให้แล้ว
    # หลายเครื่อง: ตัวอย่างทุกดวง ข้อมูลของแต่ละเครื่อง (ไม่รับข้อความที่แก้)
    q = f"ids={ids[1]}&ids={ids[0]}&ids={ids[1]}&fs=1&f=device&f=sn&note=ล็อต70&v_device=แก้"
    batch = client.get(f"/repairs/box-labels/batch?{q}&back=//evil.example").get_data(as_text=True)
    assert batch.count('<article class="lbl"') == 2 and "แก้" not in batch.split("lbl-stage")[1]
    assert 'href="//evil.example"' not in batch and 'href="/repairs/box-labels"' in batch and 'style="' not in batch
    printed = client.get(f"/repairs/box-labels/print?{q}").get_data(as_text=True)
    assert printed.count('<article class="lbl"') == 2 and printed.index(codes[ids[1]]) < printed.index(codes[ids[0]])
    assert "ล็อต70" in printed and "อาการที่แจ้ง" not in printed
    with client.application.app_context():
        log = db.session.execute(select(AuditLog).where(AuditLog.action == AuditAction.EXPORT)
                                 .order_by(AuditLog.id.desc())).scalars().first()
        assert log.after_data["count"] == 2 and log.after_data["repair_codes"] == [codes[ids[1]], codes[ids[0]]]
    none = client.get("/repairs/box-labels/batch")
    assert none.status_code == 302 and none.location.endswith("/repairs/box-labels")
    assert client.get("/repairs/box-labels/print").status_code == 404
