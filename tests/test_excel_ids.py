"""IMEI / SN ในไฟล์ export และเทมเพลต ต้องเห็นเลขครบใน Excel (ไม่ใช่ 3.56789E+14) และไม่กลายเป็นสูตร"""
from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook

from app.extensions import db
from app.modules.repairs import import_lots
from app.modules.repairs import sheet_import as si
from app.modules.repairs.export import excel_id
from app.modules.repairs.models import Repair
from tests.conftest import csrf_token, login
from tests.test_round4 import IMEIS, two  # noqa: F401


def _cells(data: bytes):
    return [c for row in load_workbook(io.BytesIO(data)).active.iter_rows() for c in row]


@pytest.mark.parametrize("raw, want", [("356789012345672", "\t356789012345672"), ("12E45678", "\t12E45678"),
                                       ("ABCD1234EFGH", "ABCD1234EFGH"), ("SN1 / 356789012345672", "SN1 / 356789012345672"),
                                       ("=1+1", "'=1+1"), ("", ""), (None, "")])
def test_excel_id(raw, want):
    assert excel_id(raw) == want


@pytest.mark.parametrize("mode", [si.REPAIR, si.CLAIM])
def test_template_xlsx_is_text_everywhere_and_round_trips(app, client, two, mode):  # noqa: F811
    login(client, "staff1")
    r = client.get(f"/repairs/import/template.xlsx?mode={mode}")
    assert r.status_code == 200 and "spreadsheetml" in r.mimetype and ".xlsx" in r.headers["Content-Disposition"]
    cells = _cells(r.data)
    assert all(c.number_format == "@" and c.data_type != "f" for c in cells)
    assert max(c.row for c in cells) == si.MAX_ROWS + 2  # แถวว่างที่ผู้ใช้จะพิมพ์ต่อเป็นข้อความด้วย
    assert "356789012345672" in [c.value for c in cells]
    up = client.post("/repairs/import/file", data={"import_file": (io.BytesIO(r.data), "t.xlsx")},
                     headers={"X-CSRFToken": csrf_token(client, "/repairs/import")}, content_type="multipart/form-data")
    text = up.get_json()["text"]
    with app.app_context():
        p = si.parse(text, mode=mode)
        assert len(p.ready) == 2 and p.rows[0].imei1 == "356789012345672"
        assert import_lots.lot_fields(text) == ("Lot 1", "14-11-69")
    for m in ("", "?mode=claim"):
        assert "template.xlsx" in client.get(f"/repairs/import{m}").get_data(as_text=True)


def test_old_template_csv_still_imports(app, two):  # noqa: F811
    with app.app_context():
        text = si.template_csv().decode("utf-8-sig")
        assert si.parse(text).rows[0].imei1 == "356789012345672"


def test_template_csv_uploads_back(app, client, two):  # noqa: F811
    login(client, "staff1")
    raw = client.get("/repairs/import/template.csv").data
    up = client.post("/repairs/import/file", data={"import_file": (io.BytesIO(raw), "t.csv")},
                     headers={"X-CSRFToken": csrf_token(client, "/repairs/import")}, content_type="multipart/form-data")
    with app.app_context():
        assert si.parse(up.get_json()["text"]).rows[0].imei1 == "356789012345672"


def test_job_list_exports_show_full_imei(app, client, two):  # noqa: F811
    login(client, "root")
    with app.app_context():
        db.session.get(Repair, two["jobs"][0]).estimated_price = 2600
        db.session.commit()
    r = client.get("/repairs/export.xlsx?state=all")
    assert r.status_code == 200
    cells = _cells(r.data)
    found = [c for c in cells if c.value == IMEIS[0]]
    assert found and found[0].number_format == "@" and found[0].data_type == "s"
    assert any(c.value == 2600 and c.data_type == "n" for c in cells)  # ราคายังรวมยอดใน Excel ได้
    for url in ("/repairs/export.csv?state=all", "/repairs/summary.csv?status=all&cols_set=1&cols=sn"):
        assert f"\t{IMEIS[0]}" in client.get(url).data.decode("utf-8-sig"), url
        sheet = client.get(url + "&to=gsheet").data.decode("utf-8")  # Google Sheet แสดงเลขครบอยู่แล้ว
        assert IMEIS[0] in sheet and "\t" not in sheet
    rows = list(csv.reader(io.StringIO(client.get("/repairs/export.csv?state=all").data.decode("utf-8-sig"))))
    assert len(rows) == 4
    page = client.get("/repairs/summary").get_data(as_text=True)
    assert "/repairs/export.xlsx" in page


def test_summary_and_list_xlsx_ids_are_text(client, two):  # noqa: F811
    login(client, "root")
    cells = _cells(client.get("/repairs/summary.xlsx?status=all&cols_set=1&cols=sn").data)
    found = [c for c in cells if IMEIS[0] in str(c.value)]
    assert found and all(c.number_format == "@" for c in found)


def test_xlsx_list_needs_export_right_and_has_no_formula(app, client, two):  # noqa: F811
    with app.app_context():
        db.session.get(Repair, two["jobs"][0]).customer.full_name = "=1+1"
        db.session.commit()
    login(client, "root")
    cells = _cells(client.get("/repairs/export.xlsx?state=all").data)
    assert any(c.value == "=1+1" for c in cells) and not any(c.data_type == "f" for c in cells)
    staff = app.test_client()
    login(staff, "staff1")
    assert staff.get("/repairs/export.xlsx").status_code == 403
