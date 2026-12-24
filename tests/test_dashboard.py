"""Phase 4: Dashboard งานซ่อม + ตัวกรองกลาง"""
import re
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.auth.models import LoginLog
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.master_data.models import Brand, DeviceModel, RepairStatus
from app.modules.repairs import services as rs
from app.modules.repairs.filters import RepairFilter, base_stmt, local_today
from app.modules.repairs.models import Repair
from app.modules.repairs.services import RepairData
from tests.conftest import login


def _status(code):
    return db.session.execute(select(RepairStatus).where(RepairStatus.code == code)).scalar_one()


@pytest.fixture
def jobs(app, super_admin, staff):
    """6 งาน บนคนละเครื่อง:
    0 RECEIVED วันนี้ (staff ดูแล) · 1 REPAIRING รับ 10 วันก่อน (ค้าง) · 2 WAIT_PARTS รับ 3 วันก่อน
    3 WAIT_APPROVAL รับ 20 วันก่อน (ค้าง) · 4 CLOSED_PASS รับ 5 วันก่อน ปิดเมื่อวาน · 5 CLOSED_FAIL รับ 40 วันก่อน ปิด 35 วันก่อน
    """
    with app.app_context():
        brand = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        m13 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 13")).scalar_one()
        c = cs.create_customer(CustomerData(full_name="สมหญิง ทดสอบ", phone="0822222222"), super_admin)
        now = utcnow()
        plan = [("RECEIVED", 0, None, staff), ("REPAIRING", 10, None, None), ("WAIT_PARTS", 3, None, None),
                ("WAIT_APPROVAL", 20, None, None), ("CLOSED_PASS", 5, 1, None), ("CLOSED_FAIL", 40, 35, None)]
        ids = []
        for i, (code, age, closed_age, tech) in enumerate(plan):
            d = ds.create_device(c.id, DeviceData(brand_id=brand.id, model_id=(m15 if i % 2 == 0 else m13).id,
                                                  serial_number=f"SN-DASH-{i}"), super_admin)
            r = rs.create_repair(c.id, d.id, RepairData(problem_description="ทดสอบ"),
                                 super_admin, None)
            ids.append(r.id)
            values = {"technician_user_id": tech, "status_id": _status(code).id, "received_at": now - timedelta(days=age, minutes=5)}
            if age >= 10:
                values["due_date"] = (now - timedelta(days=2)).date()
            if closed_age is not None:
                values["closed_at"] = now - timedelta(days=closed_age)
            db.session.execute(update(Repair).where(Repair.id == r.id).values(**values))
        db.session.commit()
        return {"ids": ids, "staff": staff, "m13": m13.id}


def _list_ids(args, user_id=None, stale_days=7):
    f = RepairFilter.from_args(args)
    return {r.id for r in db.session.execute(f.apply(base_stmt(), user_id, stale_days)).unique().scalars()}


def test_list_filters(ctx, jobs):
    """ตัวกรองรายการงาน: งานค้าง / ช่วงวันที่รับ / ช่วงวันที่ปิด / เปิด-ปิด"""
    today, ids = local_today(), jobs["ids"]
    assert _list_ids({"stale": "1"}) == {ids[1], ids[3]}
    assert _list_ids({"date_from": (today - timedelta(days=29)).isoformat(), "date_to": today.isoformat(),
                      "state": "all"}) == {ids[i] for i in range(5)}
    assert _list_ids({"closed_from": (today - timedelta(days=29)).isoformat(), "closed_to": today.isoformat()}) == {ids[4]}
    assert _list_ids({"state": "open"}) == {ids[i] for i in range(4)}
    assert _list_ids({"state": "all"}) == set(ids)


def test_scope_mine_and_model_filter(ctx, jobs):
    assert _list_ids({"mine": "1"}, user_id=jobs["staff"]) == {jobs["ids"][0]}
    assert _list_ids({"model_id": str(jobs["m13"]), "state": "all"}) == {jobs["ids"][i] for i in (1, 3, 5)}
    assert _list_ids({"q": "SN-DASH-2"}) == {jobs["ids"][2]}



def test_bad_query_args_are_ignored(ctx):
    f = RepairFilter.from_args({"status_id": "x", "date_from": "99/99/9999", "sort": "drop", "state": "zzz"})
    assert f.status_id is None and f.date_from is None and f.sort == "received_desc" and f.state == "open"


def test_list_page_tolerates_bad_args(client, jobs, super_admin):
    login(client, "root")
    assert client.get("/repairs?stale=1").status_code == 200
    html = client.get("/repairs?stale=1&model_id=999999&date_from=bad").get_data(as_text=True)
    assert "ไม่พบรายการ" in html


def test_login_chart_moved_to_audit(app, client, super_admin):
    with app.app_context():
        now = utcnow()
        for d in range(3):
            db.session.add(LoginLog(user_id=super_admin, username_attempted="root", event="LOGIN",
                                    success=d != 1, created_at=now - timedelta(days=d)))
        db.session.commit()
    login(client, "root")
    html = client.get("/audit/logins").get_data(as_text=True)
    assert 'id="login-chart-data"' in html and "การเข้าระบบ 30 วันล่าสุด" in html


def test_no_inline_styles_or_scripts(client, super_admin):
    """CSP ไม่อนุญาต inline style/script — ตรวจว่า template ไม่มี"""
    login(client, "root")
    for path in ["/", "/users", "/roles", "/settings", "/audit", "/audit/logins", "/repairs"]:
        html = client.get(path).get_data(as_text=True)
        assert 'style="' not in html, path
        assert "<script>" not in html, path


def test_search_redirects(client, super_admin):
    login(client, "root")
    r = client.get("/search?q=abc")
    assert r.status_code == 302 and "/repairs?" in r.headers["Location"] and "q=abc" in r.headers["Location"]
    r = client.get("/search?q=R6912-0001")
    assert r.status_code == 302 and "/repairs?" in r.headers["Location"]


def test_overview_tabs_counts_and_search(client, jobs):
    """หน้าแรก = ภาพรวมงานซ่อม (ทุกคนที่ดูงานซ่อมได้ รวมคนรับงาน/QC)"""
    login(client, "staff1")
    html = client.get("/").get_data(as_text=True)
    assert "ภาพรวมงานซ่อม" in html and 'style="' not in html and "<script>" not in html
    assert 'href="/dashboard"' not in html  # QC ไม่มีสิทธิ์ดูสถิติเชิงลึก
    assert ">MENU<" in html and ">ADMINISTRATION<" not in html and 'href="/users"' not in html  # เมนูตามสิทธิ์
    nums = re.findall(r'<div class="ov-stat-num">(\d+)</div>', html)
    assert nums == ["6", "3", "2", "1", "0"]  # ทั้งหมด / รอดำเนินการ / ซ่อมเสร็จ / กำลังซ่อม / ส่งต่อ
    assert '<span class="ov-tab-count">2</span>' in html  # เกินกำหนดส่งที่ตั้งไว้ ในเมนูสถานะ
    codes = lambda h: set(re.findall(r'class="ov-code stretched-link"[^>]*>([^<]+)<', h))  # noqa: E731
    with client.application.app_context():
        code = {r.id: r.repair_code for r in db.session.execute(select(Repair)).scalars()}
    ids = jobs["ids"]
    assert codes(html) == {code[i] for i in ids}
    assert codes(client.get("/?tab=repairing").get_data(as_text=True)) == {code[ids[1]]}
    assert codes(client.get("/?tab=waiting").get_data(as_text=True)) == {code[ids[i]] for i in (0, 2, 3)}
    assert codes(client.get("/?tab=overdue").get_data(as_text=True)) == {code[ids[1]], code[ids[3]]}
    assert codes(client.get("/?tab=done").get_data(as_text=True)) == {code[ids[4]], code[ids[5]]}
    assert codes(client.get("/?q=SN-DASH-2").get_data(as_text=True)) == {code[ids[2]]}
    assert client.get("/?tab=bogus&sort=price_desc&per_page=10").status_code == 200


def test_stats_menu_removed(client, jobs, admin):
    login(client, "admin1")
    html = client.get("/").get_data(as_text=True)
    assert "ภาพรวมงานซ่อม" in html and 'href="/dashboard"' not in html
    assert ">ADMINISTRATION<" in html and 'href="/users"' in html
    assert client.get("/dashboard").status_code == 404
