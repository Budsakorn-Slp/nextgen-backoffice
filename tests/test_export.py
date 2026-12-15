"""Export CSV / PDF + โฟลว์ปิดงาน + เมนู"""
import csv
import io

from sqlalchemy import select

from app.extensions import db
from app.modules.master_data.models import RepairStatus
from tests.conftest import login, media_file, post
from tests.test_dashboard import jobs  # noqa: F401  (fixture)


def _status(code):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


def test_export_csv_follows_filter(client, jobs, super_admin):  # noqa: F811
    login(client, "root")
    r = client.get("/repairs/export.csv?state=all")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    assert "attachment" in r.headers["Content-Disposition"]
    text = r.data.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert rows[0][0] == "เลขที่งาน" and len(rows) == 7
    open_rows = list(csv.reader(io.StringIO(client.get("/repairs/export.csv").data.decode("utf-8").lstrip("﻿"))))
    assert len(open_rows) == 5  # header + 4 งานเปิด
    from app.modules.repairs.export import LIST_COLUMNS
    assert rows[0] == [c[0] for c in LIST_COLUMNS]  # template เดียวกับ PDF
    g = client.get("/repairs/export.csv?state=all&to=gsheet")
    assert g.status_code == 200 and not g.data.decode("utf-8").startswith("﻿")
    assert "google-sheet" in g.headers["Content-Disposition"]
    assert list(csv.reader(io.StringIO(g.data.decode("utf-8"))))[1:] == rows[1:]


def test_csv_formula_injection_guard():
    from app.modules.repairs.export import _safe
    assert _safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _safe("-5.00") == "-5.00" and _safe("ปกติ") == "ปกติ"


def test_export_pdf_list_and_job(client, jobs, super_admin):  # noqa: F811
    login(client, "root")
    r = client.get("/repairs/export.pdf?state=all")
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    r = client.get(f"/repairs/{jobs['ids'][0]}/export.pdf")
    assert r.status_code == 200 and r.data.startswith(b"%PDF")


def test_export_needs_permission(client, jobs):  # noqa: F811
    login(client, "staff1")  # คนรับงาน/QC ไม่มีสิทธิ์ export (ค่าเริ่มต้น)
    assert client.get("/repairs/export.csv").status_code == 403
    assert client.get(f"/repairs/{jobs['ids'][0]}/export.pdf").status_code == 403


def test_detail_flow_and_close(client, jobs, super_admin):  # noqa: F811
    login(client, "root")
    rid = jobs["ids"][1]  # REPAIRING
    html = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "panel-close" in html and "ปิดงาน" in html and 'style="' not in html
    with client.application.app_context():
        closed = _status("CLOSED_PASS").id
        from app.modules.repairs.models import Repair
        version = db.session.get(Repair, rid).version
    # ปิดงานโดยไม่แนบไฟล์ → ไม่ผ่าน
    post(client, f"/repairs/{rid}/status", {"status_id": closed, "version": version}, token_page=f"/repairs/{rid}")
    assert "ปิดงานต้องแนบรูปหรือวิดีโอ" in client.get(f"/repairs/{rid}").get_data(as_text=True)
    r = post(client, f"/repairs/{rid}/status", {"status_id": closed, "version": version, "close_files": media_file()},
             token_page=f"/repairs/{rid}")
    assert r.status_code == 302
    html = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "ปิดงานแล้ว" in html and "ใบสรุปงาน PDF" in html


def test_customer_menu_removed(client, super_admin):
    login(client, "root")
    html = client.get("/").get_data(as_text=True)
    assert 'href="/customers"' not in html and 'href="/companies"' in html


# ---------------------------------------------------------------- ตัวกรองรายการ + ใบสรุปรายการซ่อม
def test_list_filter_status_with_state_and_text_search(client, jobs, super_admin):  # noqa: F811
    from tests.test_dashboard import _list_ids
    ids = jobs["ids"]
    with client.application.app_context():
        closed = _status("CLOSED_PASS").id
        # แท็บสถานะ (ไม่ระบุ state) → ดูตามสถานะ · ระบุ state ขัดกัน → ไม่พบ (ไม่ใช่เมินตัวเลือก)
        assert _list_ids({"status_id": str(closed)}) == {ids[4]}
        assert _list_ids({"status_id": str(closed), "state": "open"}) == set()
        # ค้นหาจากชื่อรุ่นได้
        assert _list_ids({"q": "iPhone 13", "state": "all"}) == {ids[1], ids[3], ids[5]}
    login(client, "root")
    html = client.get("/repairs").get_data(as_text=True)
    assert "data-autosubmit" in html and "/repairs/summary" in html and "bi-download" not in html


def test_repair_summary_closed_only(client, jobs, super_admin):  # noqa: F811
    from decimal import Decimal
    from sqlalchemy import update
    from app.modules.repairs.models import Repair
    from app.modules.repairs.filters import local_today
    ids = jobs["ids"]
    with client.application.app_context():
        db.session.execute(update(Repair).where(Repair.id.in_([ids[1], ids[4]])).values(actual_price=Decimal("1070")))
        db.session.commit()
    login(client, "root")
    start = (local_today().replace(day=1).replace(year=local_today().year - 1)).isoformat()
    base = f"/repairs/summary?date_from={start}&date_to={local_today().isoformat()}"
    first = client.get(base + "&cols_set=1&cols=code").get_data(as_text=True)
    assert "เลขที่งาน" not in first.split("doc-table")[1] and 'value="code"' not in first  # ไม่แสดง เลือกไม่ได้
    html = client.get(base).get_data(as_text=True)
    assert "ใบสรุปรายการซ่อม" in html and 'style="' not in html
    assert "SN-DASH-4" in html  # ค่าเริ่มต้นแสดง SN / IMEI
    with client.application.app_context():
        c_pass = db.session.get(Repair, ids[4]).repair_code
    assert "SN-DASH-4" in html and "SN-DASH-5" in html and "SN-DASH-1" not in html  # เฉพาะงานที่ปิดแล้ว
    assert c_pass not in html  # เลขที่งานไม่อยู่ในใบสรุป
    assert "1,070.00" in html and "หนึ่งพันเจ็ดสิบบาทถ้วน" in html
    vat = client.get(base + "&vat=incl").get_data(as_text=True)
    assert "1,000.00" in vat and "70.00" in vat
    cols = client.get(base + "&cols_set=1&cols=detail").get_data(as_text=True)
    assert "SN-DASH-4" not in cols and "ทดสอบ" in cols
    r = client.get(base.replace("/summary?", "/summary.csv?"))
    assert r.status_code == 200 and r.mimetype == "text/csv"
    rows = list(csv.reader(io.StringIO(r.data.decode("utf-8").lstrip("﻿"))))
    assert rows[0][0] == "ใบสรุปรายการซ่อม" and ["ลูกค้า", "ทุกบริษัท"] in rows  # หัวเอกสารเหมือนหน้าตัวอย่าง
    head = rows.index(next(x for x in rows if x and x[0] == "ลำดับ"))
    assert rows[head][-1] == "ราคา (บาท)" and "เลขที่งาน" not in rows[head]
    assert {rows[head + 1][3], rows[head + 2][3]} == {"SN-DASH-4", "SN-DASH-5"}
    assert any(x[-2:] == ["จำนวนเงินรวมทั้งสิ้น", "1070.00"] for x in rows)
    assert rows[-1][-1] == "หนึ่งพันเจ็ดสิบบาทถ้วน"
    # ดาวน์โหลด PDF = แผ่น A4 template เดียวกับหน้าตัวอย่าง (บันทึกเป็น PDF จากเบราว์เซอร์)
    printed = client.get(base.replace("/summary?", "/summary/print?")).get_data(as_text=True)
    sheet = html[html.index('<article class="doc-sheet"'):html.index("</article>")]
    assert "NextGen Backoffice" not in sheet and ">NG<" in sheet  # ไม่ใช้ชื่อเว็บแทนชื่อกิจการ
    assert sheet in printed and "data-print-now" in printed and 'style="' not in printed
    # Excel จัดหน้า A4: ไฟล์ .xlsx จริง มีหัวเอกสาร ตาราง ยอดรวม ตั้งค่าพิมพ์ A4
    import zipfile
    x = client.get(base.replace("/summary?", "/summary.xlsx?") + "&note=ชำระ <30> วัน")
    assert x.status_code == 200 and x.data[:2] == b"PK" and x.headers["Content-Disposition"].endswith('.xlsx"')
    with zipfile.ZipFile(io.BytesIO(x.data)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "xl/styles.xml" in z.namelist() and "Print_Titles" in z.read("xl/workbook.xml").decode("utf-8")
    assert 'paperSize="9"' in sheet and "ใบสรุปรายการซ่อม" in sheet and "SN-DASH-4" in sheet
    assert "<v>1070.00</v>" in sheet and "หนึ่งพันเจ็ดสิบบาทถ้วน" in sheet and "ชำระ &lt;30&gt; วัน" in sheet
    assert c_pass not in sheet
    g = client.get(base.replace("/summary?", "/summary.csv?") + "&to=gsheet")
    assert g.status_code == 200 and not g.data.decode("utf-8").startswith("\ufeff")
    assert "google-sheet" in g.headers["Content-Disposition"]
    # เลือกทุกสถานะ → มีงานที่ยังไม่ปิดด้วย (ช่วงวันที่ตามวันรับเครื่อง)
    every = client.get(base + "&status=all&date_by=received").get_data(as_text=True)
    assert "SN-DASH-1" in every and "SN-DASH-4" in every
    with client.application.app_context():
        received = str(_status("RECEIVED").id)
    rec = client.get(base + "&status=" + received).get_data(as_text=True)  # สถานะยังไม่ปิด → ใช้วันที่รับเครื่องอัตโนมัติ
    assert "SN-DASH-0" in rec and "SN-DASH-4" not in rec and "ช่วงวันที่รับเครื่อง" in rec


def test_repair_summary_permission_and_menu(client, jobs, super_admin):  # noqa: F811
    login(client, "staff1")
    assert client.get("/repairs/summary").status_code == 403
    assert "/repairs/summary" not in client.get("/repairs").get_data(as_text=True)


def test_baht_text():
    from decimal import Decimal
    from app.modules.repairs.summary import baht_text
    assert baht_text(Decimal("0")) == "ศูนย์บาทถ้วน"
    assert baht_text(Decimal("21")) == "ยี่สิบเอ็ดบาทถ้วน"
    assert baht_text(Decimal("1250.50")) == "หนึ่งพันสองร้อยห้าสิบบาทห้าสิบสตางค์"
    assert baht_text(Decimal("11000000")) == "สิบเอ็ดล้านบาทถ้วน"
    assert baht_text(Decimal("101")) == "หนึ่งร้อยเอ็ดบาทถ้วน"
