from datetime import date, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from app.core import timeutil
from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.settings import services as settings_service
from app.services.storage.local import LocalStorage
from tests.conftest import login, post


# ---------- audit log: append-only ----------

@pytest.mark.parametrize("table", ["audit_logs", "login_logs"])
def test_append_only_tables_reject_update_and_delete(app, client, staff, table):
    login(client, "staff1")  # สร้าง login_logs
    with app.app_context():
        if table == "audit_logs":
            db.session.execute(text(
                "INSERT INTO audit_logs (action, entity_type, created_at) VALUES ('TEST', 'test', NOW(6))"))
            db.session.commit()
        for sql in (f"UPDATE {table} SET created_at = NOW(6)", f"DELETE FROM {table}"):
            with pytest.raises(OperationalError, match="append-only"):
                db.session.execute(text(sql))
            db.session.rollback()


def test_audit_pages_render(app, client, super_admin):
    login(client, "root")
    post(client, "/settings", {k: v for k, v in [("repair.stale_days", "10"), ("tax.vat_rate", "7")]})
    html = client.get("/audit?entity_type=system_settings").get_data(as_text=True)
    assert "แก้ไขการตั้งค่า" in html
    with app.app_context():
        log_id = db.session.execute(select(AuditLog.id).order_by(AuditLog.id.desc())).scalars().first()
    assert client.get(f"/audit/{log_id}").status_code == 200
    assert client.get("/audit/logins?result=success").status_code == 200
    assert client.get("/audit?date_from=01/12/2569&date_to=31/12/2569").status_code == 200


# ---------- settings ----------

def test_settings_validation(app, client, super_admin):
    login(client, "root")
    r = post(client, "/settings", {"tax.vat_rate": "150", "repair.stale_days": "7"})
    assert r.status_code == 400
    with app.app_context():
        assert str(settings_service.get("tax.vat_rate")) == "7.00"


def test_settings_update_and_audit(app, client, super_admin):
    login(client, "root")
    r = post(client, "/settings", {"tax.vat_rate": "7", "repair.stale_days": "14", "company.name": "ร้านทดสอบ",
                                   "tax.price_includes_vat": "1"})
    assert r.status_code == 302
    with app.app_context():
        assert settings_service.get("repair.stale_days") == 14
        assert settings_service.get("tax.price_includes_vat") is True
        log = db.session.execute(select(AuditLog).where(AuditLog.entity_type == "system_settings")).scalar_one()
        assert log.after_data["repair.stale_days"] == 14
        assert "company.name" not in log.after_data  # ข้อมูลกิจการย้ายไปหน้าบริษัทผู้ออกเอกสาร


# ---------- time / พ.ศ. ----------

def test_thai_date_format_and_parse():
    utc = datetime(2026, 12, 13, 20, 30)  # 03:30 ของวันที่ 14 ตามเวลาไทย
    assert timeutil.format_thai_date(utc) == "14/12/2569"
    assert timeutil.format_thai_datetime(utc) == "14/12/2569 03:30"
    assert timeutil.parse_thai_date("13/12/2569") == date(2026, 12, 13)
    assert timeutil.parse_thai_date("2026-12-13") == date(2026, 12, 13)
    assert timeutil.parse_thai_date("") is None


# ---------- storage ----------

def test_local_storage_roundtrip_and_traversal(tmp_path):
    s = LocalStorage(str(tmp_path))
    s.save("repairs/2026/12/abc.txt", b"hello", "text/plain")
    assert s.open("repairs/2026/12/abc.txt") == b"hello"
    s.delete("repairs/2026/12/abc.txt")
    assert not s.exists("repairs/2026/12/abc.txt")
    for bad in ["../secret.txt", "/etc/passwd", "a/../../b", ""]:
        with pytest.raises(ValueError):
            s.save(bad, b"x", "text/plain")


def test_healthz(client):
    assert client.get("/healthz").get_json() == {"status": "ok"}
