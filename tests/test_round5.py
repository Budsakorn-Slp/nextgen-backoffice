"""รอบ 5: ตารางงานซ่อม (อาการต้นทาง / YB) · ติ๊กเปลี่ยนสถานะ · ซ่อนนำเข้าเครื่องเคลม · เอกสารรับ / ส่งเครื่องแยกแผ่น
รายงานการซ่อมรายเครื่อง · ประกันหน้าจอแยกจากงานอื่น (แสดงวันเริ่ม – หมด) · รายได้ช่างมี SN / IMEI + Export Excel"""
import io
from datetime import timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from app.extensions import db
from app.modules.customers import services as cs
from app.modules.master_data.models import RepairStatus
from app.modules.repairs import claims, stock
from app.modules.repairs import services as rs
from app.modules.repairs.models import Repair
from tests.conftest import csrf_token, login, make_closer
from tests.test_core_cases_v2 import job  # noqa: F401 — fixture
from tests.test_round4 import _closed_status, post, two  # noqa: F401


def _open_status(app):
    with app.app_context():
        return db.session.execute(select(RepairStatus).where(
            RepairStatus.is_closed.is_(False), RepairStatus.is_initial.is_(False), RepairStatus.is_active.is_(True),
            RepairStatus.code.not_in(["PARTNER", "CLAIM"]))).scalars().first().id


def test_list_shows_imei_and_both_symptoms(app, client, two):
    with app.app_context():
        r = db.session.get(Repair, two["jobs"][0])
        r.reported = {"symptom": "บริษัทแจ้ง เครื่องดับ"}
        db.session.commit()
    login(client, "staff1")
    page = client.get("/repairs").get_data(as_text=True)
    assert "อาการเสีย" in page and "บริษัทแจ้ง เครื่องดับ" in page and ">ที่พบ<" in page and "sym-found" in page and "IMEI" in page
    assert 'style="' not in page
    # อาการที่พบยังเท่ากับต้นทาง (นำเข้ามาแล้วยังไม่ได้กรอก) → แสดง "-"
    with app.app_context():
        r = db.session.get(Repair, two["jobs"][0])
        r.reported = {"symptom": "จอแตก"}
        db.session.commit()
        assert r.found_symptom == "" and db.session.get(Repair, two["jobs"][1]).found_symptom in ("", "จอแตก")
    page = client.get("/repairs").get_data(as_text=True)
    assert 'class="sym-empty"' in page


def test_bulk_change_status(app, client, two):
    login(client, "staff1")
    target = _open_status(app)
    page = client.get("/repairs").get_data(as_text=True)
    assert 'name="to_status_id"' in page and "/repairs/bulk-status" in page
    j1, j2, j3 = two["jobs"]
    r = post(client, "/repairs/bulk-status?state=open", {"repair_ids": [str(j1), str(j2)], "to_status_id": target},
             token_page="/repairs")
    assert r.status_code == 302 and "state=open" in r.headers["Location"]
    with app.app_context():
        assert db.session.get(Repair, j1).status_id == target and db.session.get(Repair, j2).status_id == target
        assert db.session.get(Repair, j3).status_id != target
    client.get("/repairs")  # ล้าง flash
    # เลือกสถานะเดิมซ้ำ → ต้องบอก ไม่เงียบ
    post(client, "/repairs/bulk-status", {"repair_ids": [str(j1)], "to_status_id": target}, token_page="/repairs")
    assert "อยู่สถานะนี้อยู่แล้ว" in client.get("/repairs").get_data(as_text=True)
    post(client, "/repairs/bulk-status", {"repair_ids": [str(j1)], "to_status_id": ""}, token_page="/repairs")
    assert "กรุณาเลือกสถานะที่จะเปลี่ยน" in client.get("/repairs").get_data(as_text=True)
    # สถานะปิดงาน / สถานะที่ระบบตั้งเอง เลือกไม่ได้ (ต้องใช้ปุ่มปิดงาน)
    with app.app_context():
        closed = _closed_status().id
    post(client, "/repairs/bulk-status", {"repair_ids": [str(j3)], "to_status_id": closed}, token_page="/repairs")
    assert "กรุณาเลือกสถานะที่จะเปลี่ยน" in client.get("/repairs").get_data(as_text=True)
    # งานที่ปิดแล้วข้าม
    cid = make_closer(app)
    with app.app_context():
        job = db.session.get(Repair, j3)
        rs.change_status(j3, closed, None, job.version, two["user"], True, cid)
    post(client, "/repairs/bulk-status", {"repair_ids": [str(j3)], "to_status_id": target}, token_page="/repairs")
    assert "ปิดงานอยู่แล้ว" in client.get("/repairs").get_data(as_text=True)


def test_claim_import_option_hidden(client, super_admin):
    login(client, "root")
    page = client.get("/repairs/import").get_data(as_text=True)
    assert "mode=claim" not in page and "import-mode-claim" not in page
    assert 'name="mode" value="claim"' in client.get("/repairs/import?mode=claim").get_data(as_text=True)


def test_handover_sheet_separate_template(app, client, two):
    login(client, "root")
    base = "/repairs/summary?status=all&customer_id=%d&date_by=received&date_from=2000-01-01" % two["a"]
    page = client.get(base + "&doc_type=receive&sender=คุณเอ&receiver=คุณบี&courier=Grab&plate=1กข 1234&driver=สมชาย 081")
    html = page.get_data(as_text=True)
    sheet = html[html.index('data-doc="handover"'):html.index("</article>")]
    for text in ("ผู้ส่ง", "ผู้รับ", "คุณเอ", "คุณบี", "Grab", "1กข 1234", "สมชาย 081", "ผู้ขนส่ง / คนขับ", "Alpha Co"):
        assert text in sheet, text
    assert "ราคา" not in sheet and 'name="plate"' in html and 'style="' not in html
    printed = client.get(base.replace("/summary?", "/summary/print?") + "&doc_type=deliver").get_data(as_text=True)
    assert "data-handover-pick" in printed and "data-no-auto" in printed and 'data-doc="handover"' in printed
    # ใบสรุปปกติยังเป็นแผ่นเดิม ไม่มีช่องรูปตอนรับ-ส่ง
    assert "data-handover-pick" not in client.get(base.replace("/summary?", "/summary/print?")).get_data(as_text=True)


def test_case_report_auto_fill_save_and_print(app, client, two):
    jid = two["jobs"][0]
    with app.app_context():
        r = db.session.get(Repair, jid)
        r.reported = {"symptom": "เครื่องตกน้ำ"}
        r.source_doc = {"type": "HANDOVER", "fields": {"customer_name": "นาย ทดสอบ"}}
        db.session.commit()
        code = r.repair_code
    login(client, "root")
    page = client.get(f"/repairs/{jid}").get_data(as_text=True)
    assert 'id="case-report"' in page and "นาย ทดสอบ" in page and "เครื่องตกน้ำ" in page and "IMEI" in page
    post(client, f"/repairs/{jid}/case-report", {"customer_name": "นาย ทดสอบ", "necessity": "บอร์ดช็อต ต้องเปลี่ยน",
                                                  "duration": "3-5 วัน", "cause": "เครื่องตกน้ำ"}, token_page=f"/repairs/{jid}")
    with app.app_context():
        assert db.session.get(Repair, jid).case_report == {"necessity": "บอร์ดช็อต ต้องเปลี่ยน", "duration": "3-5 วัน"}
    base = f"/repairs/summary?job={code}&status=all"
    html = client.get(base).get_data(as_text=True)
    assert "รายงานการซ่อม" not in html and 'value="case"' not in html  # หัวเอกสารนี้เลิกใช้ ย้ายมาต่อท้ายใบสรุป
    sheet = html[html.index('<article class="doc-sheet"'):html.index("</article>")]
    for text in ("ใบสรุปรายการซ่อม", "Customer Name", "นาย ทดสอบ", "บอร์ดช็อต ต้องเปลี่ยน", "3-5 วัน", "เครื่องตกน้ำ",
                 "ความเสียหายที่ YB ตรวจพบ"):
        assert text in sheet, text
    assert sheet.count('class="case-block"') == 1
    from openpyxl import load_workbook as load
    cells = [str(c) for row in load(io.BytesIO(client.get(base.replace("summary?", "summary.xlsx?")).data)).active.iter_rows(values_only=True) for c in row]
    assert any("บอร์ดช็อต ต้องเปลี่ยน" in c for c in cells)
    # ช่องพิมพ์ในหน้าใบสรุป: บันทึกเฉพาะช่องที่ส่ง ช่องอื่นคงเดิม
    url = f"/repairs/{jid}/case-report.json"
    r = client.post(url, data={"damage": "จอแตก มุมขวา"}, headers={"X-CSRFToken": csrf_token(client, "/repairs")})
    assert r.status_code == 200 and r.json["edited"] and r.json["values"]["damage"] == "จอแตก มุมขวา"
    assert client.get(url).json["values"]["necessity"] == "บอร์ดช็อต ต้องเปลี่ยน"
    r = client.post(url, data={"damage": "ก" * 2001}, headers={"X-CSRFToken": csrf_token(client, "/repairs")})
    assert r.status_code == 400 and r.json["error"]
    assert client.post(url, data={"damage": "x"}).status_code == 400  # ไม่มี CSRF
    # ล้างช่อง = กลับไปใช้ค่าอัตโนมัติ
    post(client, f"/repairs/{jid}/case-report", {}, token_page=f"/repairs/{jid}")
    with app.app_context():
        assert db.session.get(Repair, jid).case_report is None
    assert 'data-detail-cell="damage"' not in client.get(base).get_data(as_text=True).split("<article")[1]  # ยังไม่กรอก = ไม่แสดง
    assert 'data-detail-cell="damage"' in client.get(base + "&details=all").get_data(as_text=True).split("<article")[1]


def test_photos_per_device_in_summary(app, client, two):
    """แนบรูปทีละเครื่องจากหน้าใบสรุป: ได้แม้ปิดงานแล้ว · ขึ้นท้ายใบสรุป · เลือก / เอาออกได้ · ลบรูป = ออกจากเอกสาร"""
    from app.modules.repairs import services as rs
    from tests.conftest import media_file, mp4_bytes

    a, b = two["jobs"][:2]
    cid = make_closer(app)
    with app.app_context():
        target = db.session.execute(select(RepairStatus).where(RepairStatus.code == "CLOSED_PASS")).scalar_one().id
        rs.change_status(a, target, None, db.session.get(Repair, a).version, two["user"], True, cid)
    login(client, "root")
    head = {"X-CSRFToken": csrf_token(client, "/repairs")}
    up, url = f"/repairs/{a}/case-report/photos", f"/repairs/{a}/case-report.json"
    r = client.post(up, data={"files": [media_file("1.png"), media_file("2.png")]}, headers=head)
    assert r.status_code == 200 and not r.json["edited"] and [p["on"] for p in r.json["photos"]] == [True, True]
    one, two_ = [p["id"] for p in r.json["photos"]]
    base = "/repairs/summary?status=all&date_from=2000-01-01"

    def sheet(extra=""):
        return client.get(base + extra).get_data(as_text=True).split("<article")[1].split("</article>")[0]
    assert sheet().count('class="case-shots"') == 1 and f"/attachments/{one}?thumb=1" in sheet() and f"/attachments/{two_}?" in sheet()
    assert "case-shots" not in sheet("&shots=none")  # ไม่แนบรูปทั้งเอกสาร
    assert client.get(base.replace("summary?", "summary.xlsx?")).status_code == 200
    # แก้ข้อความ รูปต้องไม่หาย · เอารูปออกจากเอกสาร รูปยังอยู่ในงาน
    assert [p["on"] for p in client.post(url, data={"duration": "3 วัน"}, headers=head).json["photos"]] == [True, True]
    post(client, f"/repairs/{a}/case-report", {"duration": "4 วัน"}, token_page=f"/repairs/{a}")
    r = client.post(url, data={"photos": str(two_)}, headers=head)
    assert [(p["id"], p["on"]) for p in r.json["photos"]] == [(two_, True), (one, False)] and r.json["values"]["duration"] == "4 วัน"
    assert f"/attachments/{one}?" not in sheet()
    # รูปของงานอื่น / ไฟล์ที่ไม่ใช่รูป / ไม่มี CSRF
    assert client.post(f"/repairs/{b}/case-report.json", data={"photos": str(one)}, headers=head).status_code == 400
    assert client.post(up, data={"files": (io.BytesIO(b"not an image"), "x.png")}, headers=head).status_code == 400
    assert client.post(up, data={"files": media_file("3.png")}).status_code == 400
    r = client.post(up, data={"files": (io.BytesIO(mp4_bytes(5)), "clip.mp4")}, headers=head)  # วิดีโอแนบในเอกสารไม่ได้
    assert r.status_code == 400 and "เฉพาะรูปภาพ" in r.json["error"]
    assert len(client.get(url).json["photos"]) == 2
    r = client.post(f"/repairs/{b}/case-report/photos", data={"files": media_file("b.png")}, headers=head)
    with app.app_context():
        rs.delete_attachment(b, r.json["photos"][0]["id"], two["user"])
        assert db.session.get(Repair, b).case_report is None


def test_existing_photos_appear_by_themselves(app, client, two):
    """รูปที่มีอยู่แล้วของงานขึ้นท้ายใบสรุปเอง (ไม่เกิน 6) · เครื่องที่ไม่มีรูปไม่แสดง · ติ๊กไม่แนบได้ · ถ่ายเพิ่มต่อท้าย"""
    from tests.conftest import media_file

    a, b = two["jobs"][:2]
    with app.app_context():
        rs.save_media(a, rs.prepare_media([(f"{n}.png", media_file()[0].getvalue()) for n in range(8)]), two["user"], stage="INTAKE")
    login(client, "root")
    head = {"X-CSRFToken": csrf_token(client, "/repairs")}
    url, base = f"/repairs/{a}/case-report.json", "/repairs/summary?status=all&date_from=2000-01-01"

    def sheet(extra=""):
        return client.get(base + extra).get_data(as_text=True).split("<article")[1].split("</article>")[0]
    html = sheet()
    assert html.count('class="case-block"') == 1 and html.count("?thumb=1") == 6
    assert sheet("&details=all").count('class="case-block"') == 3 and sheet("&details=all").count("?thumb=1") == 6
    assert "case-block" not in sheet("&shots=close") and "case-block" not in sheet("&shots=none")
    client.post(url, data={"hide": "photos"}, headers=head)  # ติ๊กไม่แนบเฉพาะเครื่องนี้
    assert "case-block" not in sheet()
    client.post(url, data={"hide": ""}, headers=head)
    r = client.post(f"/repairs/{a}/case-report/photos", data={"files": media_file("more.png")}, headers=head)
    assert sum(p["on"] for p in r.json["photos"]) == 7 and len(r.json["photos"]) == 9 and sheet().count("?thumb=1") == 7
    client.post(url, data={"photos": ""}, headers=head)  # เอาออกทุกรูป = ไม่กลับมาเอง
    assert "case-block" not in sheet()


def test_hide_headings_or_whole_device_in_summary(app, client, two):
    a = two["jobs"][0]
    login(client, "root")
    head = {"X-CSRFToken": csrf_token(client, "/repairs")}
    url, base = f"/repairs/{a}/case-report.json", "/repairs/summary?status=all&date_from=2000-01-01"

    def sheet(extra=""):
        return client.get(base + extra).get_data(as_text=True).split("<article")[1].split("</article>")[0]
    assert client.post(url, data={"hide": "duration"}, headers=head).json["edited"] is False  # ซ่อนอย่างเดียว = ยังไม่ถือว่ากรอก
    client.post(url, data={"necessity": "เหตุผลหนึ่ง", "customer_name": "ชื่อลับ"}, headers=head)
    r = client.post(url, data={"hide": "customer_name,device,xx"}, headers=head)
    assert r.json["hide"] == ["device", "customer_name"] and r.json["values"]["customer_name"] == "ชื่อลับ"
    html = sheet()
    assert "เหตุผลหนึ่ง" in html and "ชื่อลับ" not in html and "รายละเอียดมือถือ" not in html
    assert sheet("&details=all").count("รายละเอียดมือถือ") == 2  # เครื่องอื่นยังแสดงครบ
    rows = load_workbook(io.BytesIO(client.get(base.replace("summary?", "summary.xlsx?")).data)).active.iter_rows(values_only=True)
    text = " ".join(str(c) for row in rows for c in row)
    assert "เหตุผลหนึ่ง" in text and "ชื่อลับ" not in text
    post(client, f"/repairs/{a}/case-report", {"necessity": "เหตุผลสอง"}, token_page=f"/repairs/{a}")  # แก้ที่หน้างาน ที่ซ่อนไว้คงเดิม
    assert client.get(url).json["hide"] == ["device", "customer_name"]
    client.post(url, data={"hide": "*"}, headers=head)
    assert "case-block" not in sheet() and sheet("&details=all").count('class="case-block"') == 2
    client.post(url, data={"hide": ""}, headers=head)
    assert "เหตุผลสอง" in sheet() and "Customer Name" in sheet()


def test_screen_warranty_separate_and_shown_after_close(app, client, two):
    jid = two["jobs"][0]  # อาการ "จอแตก" = งานหน้าจอ
    cid = make_closer(app)
    with app.app_context():
        cs.set_return_rules(two["a"], False, 30, two["user"], 90)
        r = db.session.get(Repair, jid)
        rs.change_status(jid, _closed_status().id, None, r.version, two["user"], True, cid)
        r = db.session.get(Repair, jid)
        info = claims.warranty_info(r)
        assert info["screen"] and info["days"] == 90 and info["end"] - info["start"] == timedelta(days=90)
        assert stock.warranty_days(r.customer, None) == 30
        cs.set_return_rules(two["a"], False, 30, two["user"], None)  # ว่าง = เท่างานอื่น
        assert claims.warranty_info(db.session.get(Repair, jid))["days"] == 30
        cs.set_return_rules(two["a"], False, 30, two["user"], 90)
    login(client, "root")
    page = client.get(f"/repairs/{jid}").get_data(as_text=True)
    assert "ประกันงานซ่อม" in page and "งานหน้าจอ" in page and "(90 วัน)" in page
    companies = client.get("/companies").get_data(as_text=True)
    # ช่องอยู่คนละคอลัมน์ ผูกกับฟอร์มของแถวด้วย form="…" → ต้องบันทึกได้ครบ
    fid = f'rules-{two["a"]}'
    assert f'<form id="{fid}"' in companies and companies.count(f'form="{fid}"') == 3
    assert f'form="{fid}" type="number" name="screen_warranty_days"' in companies


def test_wages_show_imei_and_export(app, client, two):
    jid = two["jobs"][0]
    cid = make_closer(app, "ช่างเอ")
    with app.app_context():
        from app.modules.repairs.models import ImportBatch
        b = ImportBatch(batch_code="IMP691222-0099", source="PASTE", lot_ref="ล็อต 12", created_by_id=two["user"])
        db.session.add(b)
        db.session.flush()
        r = db.session.get(Repair, jid)
        r.import_batch_id, r.sheet_seq = b.id, 5
        db.session.commit()
        rs.change_status(jid, _closed_status().id, None, r.version, two["user"], True, cid)
        imei = r.device.imei1
    login(client, "root")
    page = client.get(f"/wages/{cid}").get_data(as_text=True)
    assert 'class="lot-chip"' in page and "ล็อต 12" in page and ">ลำดับ 5<" in page
    assert imei in page and "SN / IMEI" in page and f"/wages/{cid}/export.xlsx" in page
    assert "/wages/export.xlsx" in client.get("/wages").get_data(as_text=True)
    for url in ("/wages/export.xlsx", f"/wages/{cid}/export.xlsx"):
        resp = client.get(url)
        assert resp.status_code == 200 and "spreadsheetml" in resp.mimetype
        wb = load_workbook(io.BytesIO(resp.data))
        assert wb.sheetnames == ["สรุปรายคน", "สรุปรายบริษัท", "รายละเอียด"]
        detail = [[c.value for c in row] for row in wb["รายละเอียด"].iter_rows(min_row=5)]
        assert any(imei in row for row in detail) and any("Alpha Co" in row for row in detail)
        assert ["ล็อต", "ลำดับ"] == [c.value for c in wb["รายละเอียด"][4]][4:6]
        assert any(row[4] == "ล็อต 12" and row[5] == 5 for row in detail)
    with app.app_context():
        b = db.session.get(Repair, jid).import_batch
        b.lot_ref, b.sheet_title = "ส่งซ่อมYB ล็อต 70 26/11/69", None
        assert b.short_name == ("ล็อต 70", "26/11/69")
        b.lot_ref = "ล็อตA-3"
        assert b.short_name == ("ล็อต A-3", "")
        companies = [row[0] for row in wb["สรุปรายบริษัท"].iter_rows(min_row=5, values_only=True)]
        assert "Alpha Co" in companies and "รวม Alpha Co" in companies


def test_overview_table_is_default_with_imei_symptoms_and_bulk(app, client, two):
    with app.app_context():
        r = db.session.get(Repair, two["jobs"][0])
        r.reported = {"symptom": "บริษัทแจ้ง เปิดไม่ติด"}
        db.session.commit()
    login(client, "root")
    page = client.get("/").get_data(as_text=True)
    assert "ov-table2" in page and "kb-board" not in page and "IMEI" in page and "บริษัทแจ้ง เปิดไม่ติด" in page
    assert 'id="ov-bulk"' in page and 'form="ov-bulk"' in page and 'name="back"' in page and 'style="' not in page
    target = _open_status(app)
    r = post(client, "/repairs/bulk-status", {"repair_ids": [str(two["jobs"][0])], "to_status_id": target,
                                              "back": "/?tab=all"}, token_page="/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/?tab=all")
    with app.app_context():
        assert db.session.get(Repair, two["jobs"][0]).status_id == target
    r = post(client, "/repairs/bulk-status", {"repair_ids": [str(two["jobs"][1])], "to_status_id": target,
                                              "back": "//evil.example"}, token_page="/")
    assert "evil" not in r.headers["Location"]


def test_lot_and_sheet_sequence_shown_and_searchable(app, client, job):  # noqa: F811
    from tests.test_import_lots import SHEET
    from app.modules.repairs.models import ImportBatch

    login(client, "root")
    base = {"customer_id": job["co"], "lot_ref": "70", "default_date": "2026-11-26"}
    # ลำดับซ้ำในไฟล์ → แถวนั้นไม่ผ่าน
    dup = SHEET.replace("\n2,15 Plus", "\n1,15 Plus")
    page = post(client, "/repairs/import", {**base, "sheet_text": dup, "action": "preview"},
                token_page="/repairs/import").get_data(as_text=True)
    assert "ลำดับ 1 ซ้ำกับแถวอื่นในไฟล์" in page
    sheet = SHEET.replace("\n2,15 Plus", "\n7,15 Plus")  # ใช้เลขลำดับตามชีต ไม่ใช่ลำดับแถว
    assert post(client, "/repairs/import", {**base, "sheet_text": sheet, "action": "import"},
                token_page="/repairs/import").status_code == 302
    with app.app_context():
        batch = db.session.execute(select(ImportBatch)).scalar_one()
        rows = {r.sheet_seq: r for r in db.session.execute(select(Repair).where(Repair.import_batch_id == batch.id)).scalars()}
        assert set(rows) == {1, 7} and rows[7].sheet_row["sn"] == "SNLOT00002"
        code7, id7 = rows[7].repair_code, rows[7].id
    listing = client.get(f"/repairs?batch_id={batch.id}").get_data(as_text=True)
    assert 'class="lot-chip"' in listing and ">ลำดับ 7<" in listing and "ล็อต 70</span>" in listing
    assert '<span class="lot-chip-date">26/11/69</span>' in listing and 'style="' not in listing
    assert listing.index(">ลำดับ 1<") < listing.index(">ลำดับ 7<")  # ดูทีละล็อต = เรียงตามลำดับในชีต
    found = client.get("/repairs?q=70/7&state=all").get_data(as_text=True)
    assert code7 in found and found.count('class="lot-chip"') == 1
    detail = client.get(f"/repairs/{id7}").get_data(as_text=True)
    assert "แถวลำดับที่ 7 ในชีต" in detail and batch.batch_code in detail
    assert ">ลำดับ 7<" in client.get("/").get_data(as_text=True)


def test_bulk_json_chunks(app, client, two):
    login(client, "staff1")
    target = _open_status(app)
    token = csrf_token(client, "/repairs")
    hdr = {"X-Bulk": "1"}
    r = client.post("/repairs/bulk-status?state=open", headers=hdr,
                    data={"csrf_token": token, "all_filtered": "1", "ids_only": "1", "to_status_id": target})
    assert r.status_code == 200 and sorted(r.get_json()["ids"]) == sorted(two["jobs"])
    r = client.post("/repairs/bulk-status", headers=hdr,
                    data={"csrf_token": token, "repair_ids": [str(i) for i in two["jobs"]], "to_status_id": target})
    assert r.get_json() == {"done": 3, "problems": []}
    r = client.post("/repairs/bulk-status", headers=hdr,
                    data={"csrf_token": token, "repair_ids": [str(i) for i in range(1, 102)], "to_status_id": target})
    assert r.status_code == 400 and "100" in r.get_json()["error"]


def test_download_menu_pdf_png_and_receive_counts_open_jobs(app, client, two):
    login(client, "root")
    page = client.get("/repairs/summary?doc_type=receive&cols_set=1&date_from=2000-01-01").get_data(as_text=True)
    assert "fmt=png" in page and "PNG (รูปภาพ)" in page and "PDF (A4)" in page
    assert "ไม่มีงานตามเงื่อนไขนี้" not in page  # เอกสารรับเครื่อง: งานยังไม่ปิด ก็ต้องขึ้น (ค่าเริ่มต้นทุกสถานะ)
    printed = client.get("/repairs/summary/print?fmt=png&doc_type=summary&status=all&date_from=2000-01-01").get_data(as_text=True)
    assert "data-png-now" in printed and "data-auto" in printed and "/i18n.js" in printed and 'style="' not in printed
    assert "data-auto" not in client.get("/repairs/summary/print?status=all").get_data(as_text=True)


def test_handover_and_case_columns_toggle_and_custom_headings(app, client, two):
    login(client, "root")
    base = "/repairs/summary?status=all&cols_set=1&date_from=2000-01-01"
    page = client.get(base + "&doc_type=receive").get_data(as_text=True)
    assert 'name="hcols"' in page and "ช่องตรวจ (ติ๊ก)" in page and 'name="extra"' in page
    sheet = page[page.index('data-doc="handover"'):]
    assert "อุปกรณ์ที่มาด้วย" in sheet and "ho-check" in sheet
    # ปิด "ตรวจ" กับ "อุปกรณ์ที่มาด้วย" + เพิ่มหัวข้อเอง
    page = client.get(base + "&doc_type=receive&hcols_set=1&hcols=sn&hcols=symptom&extra=สภาพเครื่อง&extra=").get_data(as_text=True)
    sheet = page[page.index('data-doc="handover"'):]
    assert "อุปกรณ์ที่มาด้วย" not in sheet and "ho-check" not in sheet and ">สภาพเครื่อง</th>" in sheet
    assert 'style="' not in page
    # ใบสรุปรายการซ่อม: ไม่มีตัวเลือกนี้ (ใช้คอลัมน์ของตัวเอง)
    page = client.get(base + "&doc_type=summary").get_data(as_text=True)
    assert 'name="hcols"' not in page and 'name="extra"' not in page
    # รายละเอียดรายเครื่องท้ายใบสรุป: เลือกหัวข้อที่แสดงได้
    page = client.get(base + "&details=all&crows_set=1&crows=device&crows=damage").get_data(as_text=True)
    sheet = page[page.index('<article class="doc-sheet"'):page.index("</article>")]
    assert "Customer Name" not in sheet and "รายละเอียดมือถือ" in sheet and sheet.count('class="case-block"') == 3


def test_lot_order_and_chip_in_every_export_menu(app, client, job):  # noqa: F811
    from tests.test_import_lots import SHEET
    from app.modules.repairs.models import ImportBatch

    login(client, "root")
    sheet = SHEET.replace("\n1,15 Plus", "\n9,15 Plus").replace("\n2,15 Plus", "\n4,15 Plus")  # ลำดับ 9 มาก่อน 4 ในไฟล์
    assert post(client, "/repairs/import", {"customer_id": job["co"], "lot_ref": "70", "default_date": "2026-11-26",
                                            "sheet_text": sheet, "action": "import"}, token_page="/repairs/import").status_code == 302
    with app.app_context():
        bid = db.session.execute(select(ImportBatch.id)).scalar_one()
        jobs = {r.sheet_seq: r for r in db.session.execute(select(Repair).where(Repair.import_batch_id == bid)).scalars()}
        assert jobs[4].lot_text == "ล็อต 70 · 26/11/69 · ลำดับ 4"
        ids = [jobs[9].id, jobs[4].id]
    # ใบตรวจรับเครื่อง: เรียงตามลำดับในชีต + ป้าย
    page = client.get(f"/repairs/intake-report?batch_id={bid}").get_data(as_text=True)
    assert page.index(">ลำดับ 4<") < page.index(">ลำดับ 9<")
    prev = client.get("/repairs/intake-report/preview?" + "&".join(f"ids={i}" for i in ids)).get_data(as_text=True)
    assert "ล็อต 70 · 26/11/69 · ลำดับ 4" in prev and prev.index("ลำดับ 4") < prev.index("ลำดับ 9")
    # ใบปะหน้ากล่อง
    labels = client.get(f"/repairs/box-labels?batch_id={bid}").get_data(as_text=True)
    assert labels.index(">ลำดับ 4<") < labels.index(">ลำดับ 9<")
    # ใบสรุป / เอกสารรับเครื่อง: เลือกทั้งล็อต → คอลัมน์ลำดับ = ลำดับในชีต
    doc = client.get(f"/repairs/summary?batch_id={bid}&doc_type=receive").get_data(as_text=True)
    sheet_html = doc[doc.index('data-doc="handover"'):]
    assert '<td class="c-center">4</td>' in sheet_html and '<td class="c-center">9</td>' in sheet_html
    assert sheet_html.index('<td class="c-center">4</td>') < sheet_html.index('<td class="c-center">9</td>')


def test_same_lot_again_gets_round_and_keeps_sheet_numbers(app, client, job):  # noqa: F811
    from tests.test_import_lots import SHEET
    from app.modules.repairs.models import ImportBatch

    login(client, "root")
    from tests.test_import_lots import TITLE
    base = {"customer_id": job["co"], "default_date": "2026-11-26", "action": "import",
            "lot_title_seen": TITLE}  # ผ่านหน้าตัวอย่างแล้ว → ใช้ชื่อล็อตที่ผู้ใช้พิมพ์ ไม่เติมจากหัวชีตทับ
    for lot, sn in (("70", "SNLOT0000"), ("ล็อต 70", "SNAGAIN00"), ("71", "SNOTHER00")):
        sheet = SHEET.replace("SNLOT0000", sn)
        assert post(client, "/repairs/import", {**base, "lot_ref": lot, "sheet_text": sheet},
                    token_page="/repairs/import").status_code == 302
    with app.app_context():
        b1, b2, b3 = db.session.execute(select(ImportBatch).order_by(ImportBatch.id)).scalars()
        assert [(b.lot_key, b.lot_round) for b in (b1, b2, b3)] == [("70", 1), ("70", 2), ("71", 1)]
        assert b1.short_name == ("ล็อต 70", "26/11/69") and b2.short_name == ("ล็อต 70 · รอบ 2", "26/11/69")
        again = db.session.execute(select(Repair).where(Repair.import_batch_id == b2.id, Repair.sheet_seq == 1)).scalar_one()
        assert again.lot_text == "ล็อต 70 · รอบ 2 · 26/11/69 · ลำดับ 1"  # เลขตามชีตของลูกค้า ไม่รันต่อเอง
        code2, first = again.repair_code, db.session.execute(
            select(Repair.repair_code).where(Repair.import_batch_id == b1.id, Repair.sheet_seq == 1)).scalar_one()
    both = client.get("/repairs?q=70/1&state=all").get_data(as_text=True)
    assert code2 in both and first in both
    only = client.get("/repairs?q=70-2/1&state=all").get_data(as_text=True)
    assert code2 in only and first not in only and "ล็อต 70 · รอบ 2" in only
    only1 = client.get("/repairs?q=70-1/1&state=all").get_data(as_text=True)
    assert first in only1 and code2 not in only1


def test_lot_disappears_everywhere_when_all_its_jobs_are_deleted(app, client, job):  # noqa: F811
    from tests.test_import_lots import SHEET, TITLE
    from app.modules.repairs.models import ImportBatch

    login(client, "root")
    base = {"customer_id": job["co"], "default_date": "2026-11-26", "lot_ref": "LOTDEL 70", "sheet_text": SHEET, "lot_title_seen": TITLE}
    assert post(client, "/repairs/import", {**base, "action": "import"}, token_page="/repairs/import").status_code == 302
    menus = ("/repairs?state=all", "/repairs/summary", "/repairs/intake-report", "/repairs/box-labels")
    with app.app_context():
        bid = db.session.execute(select(ImportBatch.id)).scalar_one()
        ids = list(db.session.execute(select(Repair.id).where(Repair.import_batch_id == bid)).scalars())
        actor = db.session.get(Repair, ids[0]).received_by_id
        rs.delete_repair(ids[0], actor)
    left = f"{len(ids) - 1} เครื่อง"
    for url in menus:  # ลบบางเครื่อง: ล็อตยังอยู่ จำนวน = ที่เหลือจริง
        page = client.get(url).get_data(as_text=True)
        option = page[page.index(f'<option value="{bid}"', page.index('name="batch_id"')):].split("</option>")[0]
        assert "LOTDEL 70" in option and left in option, url
    with app.app_context():
        for i in ids[1:]:
            rs.delete_repair(i, actor)
    for url in menus + (f"/repairs/intake-report?batch_id={bid}", f"/repairs/summary?batch_id={bid}", "/repairs/intake-history"):
        page = client.get(url).get_data(as_text=True)
        assert f'<option value="{bid}"' not in page.split('name="batch_id"')[-1].split("</select>")[0], url
    assert "LOTDEL 70" not in client.get("/repairs/intake-history").get_data(as_text=True)
    # นำเข้าล็อตเดิมใหม่: ไม่เตือนว่าเคยนำเข้า และเป็นรอบ 1 ไม่ใช่รอบ 2
    check = post(client, "/repairs/import", {**base, "action": "preview"}, token_page="/repairs/import").get_data(as_text=True)
    assert "ล็อตนี้เคยนำเข้าแล้ว" not in check
    assert post(client, "/repairs/import", {**base, "action": "import"}, token_page="/repairs/import").status_code == 302
    with app.app_context():
        assert db.session.execute(select(ImportBatch.lot_round).where(ImportBatch.id != bid)).scalar_one() == 1


def test_bulk_actions_ask_in_a_window_first(app, client, two):  # noqa: F811
    """แถบเลือกมีแค่ปุ่ม — ช่าง / สถานะ เลือกในหน้าต่างหลังกดปุ่ม แล้วค่อยยืนยัน"""
    login(client, "root")
    page = client.get("/repairs").get_data(as_text=True)
    bar = page[page.index('id="bulk-close"'):].split("</form>")[0]
    assert "<select" not in bar and "#bulk-close-modal" in bar and "#bulk-status-modal" in bar
    window = page[page.index('id="bulk-close-modal"'):page.index('id="bulk-status-modal"')]
    assert 'name="closer_id" form="bulk-close" required' in window and "ยืนยันปิดงาน" in window
    home = client.get("/").get_data(as_text=True)
    bar = home[home.index('id="ov-bulk"'):].split("</form>")[0]
    assert "<select" not in bar and "#ov-status-modal" in bar and 'name="to_status_id" form="ov-bulk"' in home
    with app.app_context():
        target = db.session.execute(select(RepairStatus.id).where(RepairStatus.code == "WAIT_PARTS")).scalar() or db.session.execute(
            select(RepairStatus.id).where(RepairStatus.is_closed.is_(False), RepairStatus.is_initial.is_(False),
                                          RepairStatus.code.not_in(["PARTNER", "CLAIM"]))).scalars().first()
    # ช่องหมายเหตุของหน้าต่างปิดงาน (note) ติดมาด้วยเสมอ → ต้องใช้ของหน้าต่างเปลี่ยนสถานะ (to_note)
    post(client, "/repairs/bulk-status", {"repair_ids": [str(two["jobs"][0])], "to_status_id": target, "note": "", "to_note": "รออะไหล่จอ"},
         token_page="/repairs")
    assert "รออะไหล่จอ" in client.get(f"/repairs/{two['jobs'][0]}").get_data(as_text=True)
