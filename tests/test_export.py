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
