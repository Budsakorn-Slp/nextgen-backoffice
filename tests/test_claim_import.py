"""นำเข้าเครื่องเคลม (เทมเพลตเคลม): มีงานเดิม → เคลมของงานเดิม · ไม่มีงานเดิม (ล็อตเก่า) → งานใหม่สถานะเคลม"""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import func, select

from app.extensions import db
from app.modules.repairs import sheet_import as si
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair, RepairClaim
from tests.conftest import login
from tests.test_round4 import IMEIS, two  # noqa: F401
from tests.test_stock_claims import _job, returned  # noqa: F401

HEAD = "ลำดับ\tรุ่น\tSN\tIMEI\tอาการ\tล็อตเดิม\tวันที่ซ่อมครั้งก่อน\tอาการครั้งก่อน"
NEW_IMEI = "356789012345672"


def _sheet(*rows: str) -> str:
    return "\n".join([HEAD, *rows])


def test_template_has_claim_columns(app, client, two):  # noqa: F811
    login(client, "root")
    lines = client.get("/repairs/import/template.csv?mode=claim").data.decode("utf-8-sig").splitlines()
    assert "ล็อตเดิม" in lines[1] and "วันที่ซ่อมครั้งก่อน" in lines[1] and "อาการครั้งก่อน" in lines[1]
    assert "ล็อตเดิม" not in client.get("/repairs/import/template.csv").data.decode("utf-8-sig")
    page = client.get("/repairs/import?mode=claim").get_data(as_text=True)
    assert 'name="mode" value="claim"' in page and "ดาวน์โหลดเทมเพลตเคลม" in page and "template.xlsx?mode=claim" in page
    assert 'style="' not in page


def test_old_lot_device_opens_new_job_as_claim(app, two):  # noqa: F811
    with app.app_context():
        text = _sheet(f"1\t15 Plus\tSNOLDLOT1\t{NEW_IMEI}\tจอดับอีกแล้ว\tล็อต 52\t02/09/69\tเปลี่ยนจอ")
        row = si.parse(text, None, two["a"], si.CLAIM).rows[0]
        assert row.ok and row.claim_new and row.old_lot == "ล็อต 52" and row.old_date == date(2026, 9, 2)
        result = si.run(text, two["a"], None, None, two["user"], mode=si.CLAIM)
        assert len(result.created) == 1 and result.claim_new == [result.created[0][1]] and not result.claimed
        r = _job(result.created[0][0])
        assert r.status.code == "CLAIM" and r.claim_count == 0
        assert r.old_claim == {"lot": "ล็อต 52", "date": date(2026, 9, 2), "symptom": "เปลี่ยนจอ"}
        assert r.reported["symptom"] == "จอดับอีกแล้ว"


def test_same_file_in_repair_mode_is_a_normal_job_and_warns(app, two):  # noqa: F811
    with app.app_context():
        text = _sheet(f"1\t15 Plus\tSNOLDLOT1\t{NEW_IMEI}\tจอดับ\tล็อต 52\t02/09/69\tเปลี่ยนจอ")
        preview = si.parse(text, None, two["a"])
        assert not preview.rows[0].claim_new and any("เทมเพลตเคลม" in n.message for n in preview.notices)
        result = si.run(text, two["a"], None, None, two["user"])
        r = _job(result.created[0][0])
        assert r.status.code != "CLAIM" and r.old_claim is None


def test_known_device_becomes_claim_even_after_warranty(app, returned):  # noqa: F811
    rid = returned["job"]
    with app.app_context():
        _job(rid).warranty_until = local_today() - timedelta(days=1)
        db.session.commit()
        text = _sheet(f"1\t15 Plus\t\t{IMEIS[0]}\tจอดับ\t\t\t")
        row = si.parse(text, None, returned["a"], si.CLAIM).rows[0]
        assert row.ok and row.claim_code == _job(rid).repair_code and not row.claim_new
        assert any("หมดประกันแล้ว" in w for w in row.warnings)
        jobs = db.session.execute(select(func.count(Repair.id))).scalar()
        result = si.run(text, returned["a"], None, None, returned["user"], mode=si.CLAIM)
        assert result.claimed == [_job(rid).repair_code] and not result.claim_new
        assert db.session.execute(select(func.count(Repair.id))).scalar() == jobs  # ไม่เปิดงานใหม่
        claim = db.session.execute(select(RepairClaim)).scalar_one()
        assert claim.repair_id == rid and claim.in_warranty is False and _job(rid).status.code == "CLAIM"


def test_bad_previous_date_is_flagged(app, two):  # noqa: F811
    with app.app_context():
        row = si.parse(_sheet(f"1\t15 Plus\tSNX1\t{NEW_IMEI}\tจอดับ\t\t31/02/69\t"), None, two["a"], si.CLAIM).rows[0]
        assert not row.ok and "old_date" in row.bad


def test_claim_import_pages(app, client, two):  # noqa: F811
    login(client, "root")
    page = client.get("/repairs/import?mode=claim").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    text = _sheet(f"1\t15 Plus\tSNOLDLOT1\t{NEW_IMEI}\tจอดับ\tล็อต 52\t02/09/69\tเปลี่ยนจอ")
    html = client.post("/repairs/import", data={"csrf_token": token, "mode": "claim", "sheet_text": text,
                                                "customer_id": two["a"], "action": "preview"}).get_data(as_text=True)
    assert "เคลมจากล็อตเก่า — เปิดงานใหม่ในสถานะเคลม" in html and 'name="cell_old_lot"' in html
    r = client.post("/repairs/import", data={"csrf_token": token, "mode": "claim", "sheet_text": text,
                                             "customer_id": two["a"], "action": "import"})
    assert r.status_code == 302 and "mode=claim" in r.headers["Location"]
    done = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "เปิดงานใหม่ในสถานะเคลม" in done
    with app.app_context():
        rid = db.session.execute(select(Repair.id).order_by(Repair.id.desc())).scalars().first()
    detail = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "เคลมจากล็อตเก่า · ไม่มีประวัติในระบบ" in detail and "ล็อต 52" in detail and "เปลี่ยนจอ" in detail
