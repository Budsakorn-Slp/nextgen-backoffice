from datetime import timedelta

from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.auth.models import LoginLog
from tests.conftest import login


def _seed_logins(app, user_id):
    with app.app_context():
        now = utcnow()
        for d in range(7):
            for k in range(d + 1):
                db.session.add(LoginLog(user_id=user_id, username_attempted="root", event="LOGIN",
                                        success=k % 3 != 0, created_at=now - timedelta(days=d, minutes=k)))
        db.session.commit()


def test_dashboard_admin_sees_chart_and_kpis(app, client, super_admin):
    _seed_logins(app, super_admin)
    login(client, "root")
    for rng in ("7", "30"):
        html = client.get(f"/?range={rng}").get_data(as_text=True)
        assert "การเข้าใช้งานระบบ" in html
        assert 'id="login-chart-data"' in html
        assert "ผู้ใช้ตามบทบาท" in html
        assert "เข้าระบบสำเร็จวันนี้" in html


def test_dashboard_staff_has_no_admin_widgets(client, staff):
    login(client, "staff1")
    html = client.get("/").get_data(as_text=True)
    assert "การเข้าใช้งานระบบ" not in html
    assert "ผู้ใช้ตามบทบาท" not in html
    assert "บัญชีของฉัน" in html


def test_no_inline_styles_or_scripts(client, super_admin):
    """CSP ไม่อนุญาต inline style/script — ตรวจว่า template ไม่มี"""
    login(client, "root")
    for path in ["/", "/users", "/roles", "/settings", "/audit"]:
        html = client.get(path).get_data(as_text=True)
        assert 'style="' not in html, path
        assert "<script>" not in html, path


def test_search_redirects(client, super_admin):
    login(client, "root")
    r = client.get("/search?q=abc")
    assert r.status_code == 302 and "/customers?q=abc" in r.headers["Location"]
