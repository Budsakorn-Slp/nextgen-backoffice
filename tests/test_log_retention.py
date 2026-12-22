"""log งานซ่อมเก็บ 6 เดือนหลังซ่อมสำเร็จ (นับจาก is_updated) แล้วลบถาวร · ภาพรวมแยกตามบริษัท"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from flask import Flask
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.repairs import log_retention as lr
from app.modules.repairs import services as rs
from app.modules.master_data.models import RepairStatus
from app.modules.repairs.models import Repair, RepairNote, RepairStatusHistory
from tests.conftest import login, make_closer
from tests.test_round4 import _closed_status, two  # noqa: F401


def _close(rid, user, code="CLOSED_PASS"):
    rs.change_status(rid, _closed_status(code).id, None, db.session.get(Repair, rid).version, user, True)


def _age(rid, days):
    db.session.execute(text("UPDATE repairs SET is_updated = :t WHERE id = :i"),
                       {"t": utcnow() - timedelta(days=days), "i": rid})
    db.session.commit()


def _logs(rid):
    n = db.session.execute(select(func.count()).select_from(RepairStatusHistory)
                           .where(RepairStatusHistory.repair_id == rid)).scalar()
    return n + db.session.execute(select(func.count()).select_from(AuditLog).where(
        AuditLog.entity_type.in_(("repair", "repair_attachment")), AuditLog.entity_id == str(rid))).scalar()


def test_is_updated_follows_every_change(app, two):  # noqa: F811
    rid, user, tech = two["jobs"][0], two["user"], make_closer(app)
    with app.app_context():
        def moved(action):
            _age(rid, 10)
            action()
            db.session.expire_all()
            return utcnow() - db.session.get(Repair, rid).is_updated < timedelta(minutes=1)

        def ver():
            return db.session.get(Repair, rid).version
        assert moved(lambda: rs.add_note(rid, "โทรแจ้งลูกค้า", user))
        note = rs.notes(rid)[0].id
        assert moved(lambda: rs.update_note(rid, note, "แก้", user, True))
        assert moved(lambda: rs.delete_note(rid, note, user, True))
        assert moved(lambda: rs.set_actual_price(rid, "500", ver(), user, True))
        assert moved(lambda: rs.assign_technician(rid, tech, ver(), user, True))
        assert moved(lambda: _close(rid, user))
        assert moved(lambda: rs.delete_repair(rid, user))


def test_purges_only_successful_jobs_past_six_months(app, two):  # noqa: F811
    a, b, c = two["jobs"]
    user = two["user"]
    with app.app_context():
        rs.add_note(a, "หมายเหตุยังอยู่", user)
        _close(a, user)
        _close(b, user, "CLOSED_FAIL")
        for rid in (a, b, c):
            _age(rid, 200)
        others = db.session.execute(select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_type.notin_(("repair", "repair_attachment")))).scalar()
        before_b, before_c, had = _logs(b), _logs(c), _logs(a)
        assert lr.due_count() == 1
        assert lr.purge() == (1, had)
        assert _logs(a) == 0 and _logs(b) == before_b and _logs(c) == before_c
        assert db.session.get(Repair, a) is not None
        assert db.session.execute(select(RepairNote.body).where(RepairNote.repair_id == a)).scalar() == "หมายเหตุยังอยู่"
        row = db.session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)).scalar()
        assert row.entity_type == "repair_log" and row.actor_user_id is None and len(row.after_data["repairs"]) == 1
        assert db.session.execute(select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_type.notin_(("repair", "repair_attachment")))).scalar() == others + 1
        assert lr.purge() == (0, 0) and lr.due_count() == 0  # รอบถัดไปไม่ลบซ้ำ ไม่เพิ่ม log


def test_update_after_closing_restarts_the_count(app, two):  # noqa: F811
    rid, user = two["jobs"][0], two["user"]
    with app.app_context():
        _close(rid, user)
        _age(rid, 170)
        assert lr.purge() == (0, 0)
        _age(rid, 200)
        reopen = db.session.execute(select(RepairStatus.id).where(RepairStatus.code == "REPAIRING")).scalar_one()
        rs.change_status(rid, reopen, "แก้ซ้ำ", db.session.get(Repair, rid).version, user, True)
        _close(rid, user)
        assert lr.purge() == (0, 0) and _logs(rid) > 0


def test_attachment_logs_belong_to_the_right_job(app, client, two):  # noqa: F811
    """log ลบรูปแบบเก่าเก็บเลขรูปใน entity_id — ต้องไม่ลบ/แสดงข้ามงาน"""
    a, b, _ = two["jobs"]
    user = two["user"]
    with app.app_context():
        db.session.add(AuditLog(action="DELETE", entity_type="repair_attachment", entity_id=str(a),
                                before_data={"repair_id": b}, summary="รูปของงาน b"))
        db.session.add(AuditLog(action="DELETE", entity_type="repair_attachment", entity_id=str(b),
                                before_data={"repair_id": a}, summary="รูปของงาน a"))
        db.session.commit()
        _close(a, user)
        _age(a, 200)
    login(client, "root")
    assert "รูปของงาน b" not in client.get(f"/repairs/{a}").get_data(as_text=True)
    with app.app_context():
        lr.purge()
        left = set(db.session.execute(select(AuditLog.summary).where(AuditLog.entity_type == "repair_attachment")).scalars())
        assert left == {"รูปของงาน b"}


def test_database_refuses_early_or_unrelated_deletes(app, two):  # noqa: F811
    a, b, _ = two["jobs"]
    with app.app_context():
        _close(a, two["user"])
        _age(a, 170)
        for sql in (f"DELETE FROM repair_status_history WHERE repair_id = {a}",
                    f"DELETE FROM audit_logs WHERE entity_type = 'repair' AND entity_id = '{a}'",
                    "DELETE FROM audit_logs WHERE entity_type = 'customer'"):
            with pytest.raises(OperationalError, match="append-only"):
                db.session.execute(text(sql))
            db.session.rollback()
        _age(a, 200)
        with pytest.raises(OperationalError, match="append-only"):
            db.session.execute(text(f"UPDATE audit_logs SET summary = 'x' WHERE entity_id = '{a}'"))
        db.session.rollback()


def test_expiry_date_and_page_text(app, client, two):  # noqa: F811
    rid = two["jobs"][0]
    with app.app_context():
        r = db.session.get(Repair, rid)
        assert lr.expires_at(r) is None
        _close(rid, two["user"])
        r.is_updated = datetime(2026, 8, 31, 5)
        assert lr.expires_at(r) == datetime(2027, 2, 28, 5)  # สิ้นเดือน
        db.session.rollback()
    login(client, "root")
    assert "เก็บประวัติของงานนี้ถึง" in client.get(f"/repairs/{rid}").get_data(as_text=True)
    with app.app_context():
        _age(rid, 200)
        lr.purge()
    page = client.get(f"/repairs/{rid}").get_data(as_text=True)
    assert "ระบบลบประวัติของงานนี้ตามกำหนด" in page and "ยังไม่มีประวัติ" in page
    assert "เก็บประวัติของงานนี้ถึง" not in client.get(f"/repairs/{two['jobs'][1]}").get_data(as_text=True)


def test_daily_run_survives_errors_and_runs_once(app, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("db")
    mini = Flask("mini")
    mini.config.update(SQLALCHEMY_DATABASE_URI=app.config["SQLALCHEMY_DATABASE_URI"])
    db.init_app(mini)
    mini.get("/")(lambda: "ok")
    monkeypatch.setattr(lr, "purge", boom)
    lr.init_log_retention(mini)
    c = mini.test_client()
    assert c.get("/").data == b"ok" and c.get("/").data == b"ok" and len(calls) == 1


def test_purge_command(app, two):  # noqa: F811
    rid = two["jobs"][0]
    with app.app_context():
        _close(rid, two["user"])
        _age(rid, 200)
    run = app.test_cli_runner()
    assert "1 งาน" in run.invoke(args=["logs", "purge"]).output
    with app.app_context():
        assert _logs(rid) > 0
    assert run.invoke(args=["logs", "purge", "--yes"]).exit_code == 0
    with app.app_context():
        assert _logs(rid) == 0


def _chips(page):
    nav = page[page.index('class="ov-companies"'):]
    nav = nav[:nav.index("</nav>")]
    return [(re.sub(r"<[^>]+>|\s+", " ", m).split(), "active" in cls) for cls, m in
            re.findall(r'<a class="ov-company ([^"]*)".*?>(.*?)</a>', nav, re.S)]


def test_overview_by_company(app, client, two):  # noqa: F811
    login(client, "root")
    page = client.get("/?view=list").get_data(as_text=True)
    assert _chips(page) == [(["ทุกบริษัท", "3"], True), (["Alpha", "Co", "2"], False), (["Beta", "Co", "1"], False)]
    page = client.get(f"/?view=list&customer_id={two['b']}").get_data(as_text=True)
    assert _chips(page) == [(["ทุกบริษัท", "3"], False), (["Alpha", "Co", "2"], False), (["Beta", "Co", "1"], True)]
    assert '<div class="ov-stat-num">1</div>' in page
    with app.app_context():
        _close(two["jobs"][0], two["user"])
    page = client.get("/?tab=done&view=list").get_data(as_text=True)  # จำนวนตามแท็บที่เปิด และลิงก์คงแท็บไว้
    assert _chips(page) == [(["ทุกบริษัท", "1"], True), (["Alpha", "Co", "1"], False), (["Beta", "Co", "0"], False)]
    assert re.search(rf'href="/\?tab=done&amp;customer_id={two["a"]}"', page)  # ตาราง = ค่าเริ่มต้น ไม่ต้องมี view
