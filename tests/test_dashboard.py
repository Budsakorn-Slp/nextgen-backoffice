"""Phase 4: Dashboard งานซ่อม + ตัวกรองกลาง"""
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
from app.modules.home import repair_stats
from app.modules.home.repair_stats import Period, Scope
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
            r = rs.create_repair(c.id, d.id, RepairData(problem_description="ทดสอบ", technician_id=tech),
                                 super_admin, None)
            ids.append(r.id)
            values = {"status_id": _status(code).id, "received_at": now - timedelta(days=age, minutes=5)}
            if closed_age is not None:
                values["closed_at"] = now - timedelta(days=closed_age)
            db.session.execute(update(Repair).where(Repair.id == r.id).values(**values))
        db.session.commit()
        return {"ids": ids, "staff": staff, "m13": m13.id}


def _list_ids(args, user_id=None, stale_days=7):
    f = RepairFilter.from_args(args)
    return {r.id for r in db.session.execute(f.apply(base_stmt(), user_id, stale_days)).unique().scalars()}


def test_stats_snapshot_and_period(ctx, jobs):
    st = repair_stats.compute(Scope(), Period.from_args("30", None, None), 7)
    assert st.total == 6 and st.open_total == 4
    assert st.received_today == 1
    assert st.stale == 2
    assert st.by_code == {"RECEIVED": 1, "REPAIRING": 1, "WAIT_PARTS": 1, "WAIT_APPROVAL": 1}
    assert st.received_period == 5          # งานที่รับ 40 วันก่อนอยู่นอกช่วง
    assert st.closed_period == 1            # ปิดเมื่อวาน; ปิด 35 วันก่อนอยู่นอกช่วง
    assert sum(st.series["received"]) == 5 and sum(st.series["closed"]) == 1
    assert len(st.series["buckets"]) == 30 and not st.series["monthly"]
    qcs = {r["name"]: r for r in st.by_qc}
    assert qcs["ยังไม่ระบุ QC"]["open"] == 4 and qcs["ยังไม่ระบุ QC"]["stale"] == 2


def test_stats_match_list_filters(ctx, jobs):
    """ตัวเลข Dashboard = จำนวนแถวในหน้ารายการเมื่อกดลิงก์"""
    st = repair_stats.compute(Scope(), Period.from_args("30", None, None), 7)
    today = local_today()
    assert len(_list_ids({"stale": "1"})) == st.stale
    assert len(_list_ids({"date_from": (today - timedelta(days=29)).isoformat(),
                          "date_to": today.isoformat(), "state": "all"})) == st.received_period
    assert len(_list_ids({"closed_from": (today - timedelta(days=29)).isoformat(),
                          "closed_to": today.isoformat()})) == st.closed_period
    assert len(_list_ids({"state": "open"})) == st.open_total
    assert len(_list_ids({"state": "all"})) == st.total


def test_scope_mine_and_model_filter(ctx, jobs):
    st = repair_stats.compute(Scope(mine_user_id=jobs["staff"]), Period.from_args("7", None, None), 7)
    assert st.total == 1 and st.by_code == {"RECEIVED": 1}
    assert _list_ids({"mine": "1"}, user_id=jobs["staff"]) == {jobs["ids"][0]}
    assert _list_ids({"model_id": str(jobs["m13"]), "state": "all"}) == {jobs["ids"][i] for i in (1, 3, 5)}
    assert _list_ids({"q": "SN-DASH-2"}) == {jobs["ids"][2]}



def test_period_presets_and_monthly(ctx):
    p = Period.from_args("90", None, None)
    assert p.days == 90 and p.monthly
    p = Period.from_args("bogus", None, None)
    assert p.days == 30 and p.key == "30"
    today = local_today()
    p = Period.from_args(None, today - timedelta(days=800), today)
    assert p.days == 366 and p.key == "custom"
    assert Period.from_args("month", None, None).start == today.replace(day=1)


def test_bad_query_args_are_ignored(ctx):
    f = RepairFilter.from_args({"status_id": "x", "date_from": "99/99/9999", "sort": "drop", "state": "zzz"})
    assert f.status_id is None and f.date_from is None and f.sort == "received_desc" and f.state == "open"


def test_dashboard_page_and_links(client, jobs, super_admin):
    login(client, "root")
    for rng in ("7", "30", "90", "month"):
        r = client.get(f"/?range={rng}")
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert 'id="repair-chart-data"' in html and "สาเหตุหลักของการซ่อม" in html
        assert 'style="' not in html and "<script>" not in html
    html = client.get("/?date_from=2025-01-01&date_to=2025-12-31&mine=1").get_data(as_text=True)
    assert "รายเดือน" in html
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


def test_stats_causes_and_prices(ctx, jobs, super_admin):
    from app.modules.master_data.models import FaultType
    from app.modules.repairs.services import ItemData
    screen = db.session.execute(select(FaultType).where(FaultType.name == "เปลี่ยนหน้าจอ")).scalar_one()
    # งาน 0 (เปิด) ใส่รายการซ่อม + ราคา + สภาพ; งาน 4 (ปิดผ่าน) ใส่ราคาจริง
    r0 = rs.get(jobs["ids"][0])
    rs.update_repair(r0.id, RepairData(problem_description="จอ", technician_id=jobs["staff"], estimated_price="2600",
                                       items=[ItemData(description="", fault_type_id=screen.id, price="2600")],
                                       conditions=["ติด iCloud"]), r0.version, super_admin, True)
    db.session.execute(update(Repair).where(Repair.id == jobs["ids"][4]).values(actual_price=1500))
    db.session.commit()
    st = repair_stats.compute(Scope(), Period.from_args("30", None, None), 7)
    assert st.top_faults[0]["name"] == "เปลี่ยนหน้าจอ" and st.top_faults[0]["count"] == 1
    assert int(st.top_faults[0]["value"]) == 2600
    assert st.top_conditions == [("ติด iCloud", 1)]
    assert int(st.open_value) == 2600 and int(st.closed_value) == 1500


def test_staff_overview_is_status_table(client, jobs):
    """คนรับงาน/QC (ไม่มีสิทธิ์ dashboard.view) → หน้าภาพรวมเป็นตารางสถานะเครื่อง"""
    login(client, "staff1")
    html = client.get("/").get_data(as_text=True)
    assert "สถานะเครื่อง" in html and "มูลค่างานที่กำลังซ่อม" not in html
    assert "SN-DASH-0" in html and "SN-DASH-3" in html      # งานเปิด
    assert "SN-DASH-4" not in html                            # งานปิดแล้ว ไม่อยู่ในค่าเริ่มต้น
    assert "ยังไม่ปิดงาน <span class=\"status-count\">4</span>" in html

    with client.application.app_context():
        closed = _status("CLOSED_PASS").id
    html = client.get(f"/?status_id={closed}").get_data(as_text=True)
    assert "SN-DASH-4" in html and "SN-DASH-0" not in html

    html = client.get("/?q=SN-DASH-2").get_data(as_text=True)
    assert "SN-DASH-2" in html and "SN-DASH-1" not in html


def test_admin_still_sees_dashboard(client, jobs, admin):
    login(client, "admin1")
    html = client.get("/").get_data(as_text=True)
    assert "มูลค่างานที่กำลังซ่อม" in html and "สรุปตาม QC" in html
