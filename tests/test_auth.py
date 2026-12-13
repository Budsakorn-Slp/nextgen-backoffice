from sqlalchemy import select

from app.extensions import db
from app.modules.auth.models import LoginLog
from app.modules.users.models import User
from tests.conftest import PASSWORD, csrf_token, login, post


def _logs(app, username):
    with app.app_context():
        return db.session.execute(
            select(LoginLog).where(LoginLog.username_attempted == username).order_by(LoginLog.id)
        ).scalars().all()


def test_login_success_and_logged(app, client, staff):
    r = login(client, "staff1")
    assert r.status_code == 302 and r.headers["Location"] == "/"
    assert client.get("/").status_code == 200
    logs = _logs(app, "staff1")
    assert logs[-1].success is True and logs[-1].event == "LOGIN"


def test_login_username_is_case_insensitive(client, staff):
    assert login(client, "  STAFF1 ").status_code == 302


def test_wrong_password_generic_error(app, client, staff):
    r = login(client, "staff1", "wrong-password-1")
    assert r.status_code == 401
    assert "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง" in r.get_data(as_text=True)
    assert _logs(app, "staff1")[-1].failure_reason == "bad_password"


def test_unknown_user_same_message(app, client):
    r = login(client, "nobody")
    assert r.status_code == 401
    assert "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง" in r.get_data(as_text=True)
    assert _logs(app, "nobody")[-1].failure_reason == "unknown_user"


def test_account_locks_after_max_failures(app, client, staff):
    for _ in range(app.config["LOGIN_MAX_FAILED"]):
        login(client, "staff1", "wrong-password-1")
    # รหัสถูกก็เข้าไม่ได้ระหว่างถูกล็อก
    assert login(client, "staff1").status_code == 401
    assert _logs(app, "staff1")[-1].failure_reason == "locked"
    with app.app_context():
        assert db.session.execute(select(User).where(User.username == "staff1")).scalar_one().locked_until


def test_inactive_user_cannot_login(app, client, make_user):
    make_user("gone", active=False)
    assert login(client, "gone").status_code == 401
    assert _logs(app, "gone")[-1].failure_reason == "inactive"


def test_login_without_csrf_rejected(client, staff):
    r = client.post("/login", data={"username": "staff1", "password": PASSWORD})
    assert r.status_code == 400


def test_open_redirect_blocked(client, staff):
    r = login(client, "staff1", next_url="//evil.example.com/x")
    assert r.headers["Location"] == "/"
    client.post("/logout", data={"csrf_token": csrf_token(client, "/")})
    r = login(client, "staff1", next_url="/account/password")
    assert r.headers["Location"] == "/account/password"


def test_logout_requires_post(client, staff):
    login(client, "staff1")
    assert client.get("/logout").status_code == 405
    r = post(client, "/logout")
    assert r.status_code == 302
    assert client.get("/").status_code == 302  # ออกจากระบบแล้ว


def test_must_change_password_forces_redirect(client, make_user):
    make_user("newbie", must_change=True)
    r = login(client, "newbie")
    assert r.headers["Location"] == "/account/password"
    assert client.get("/").headers["Location"] == "/account/password"
    r = post(client, "/account/password", {
        "current_password": PASSWORD, "new_password": "BrandNew-Pass-2", "confirm_password": "BrandNew-Pass-2",
    }, token_page="/account/password")
    assert r.status_code == 302
    assert client.get("/").status_code == 200


def test_password_policy_enforced(client, staff):
    login(client, "staff1")
    r = post(client, "/account/password", {
        "current_password": PASSWORD, "new_password": "short1", "confirm_password": "short1",
    }, token_page="/account/password")
    assert r.status_code == 400
    assert "อย่างน้อย" in r.get_data(as_text=True)


def test_change_password_logs_out_other_sessions(app, staff):
    c1, c2 = app.test_client(), app.test_client()
    login(c1, "staff1")
    login(c2, "staff1")
    assert c2.get("/").status_code == 200
    r = post(c1, "/account/password", {
        "current_password": PASSWORD, "new_password": "BrandNew-Pass-2", "confirm_password": "BrandNew-Pass-2",
    }, token_page="/account/password")
    assert r.status_code == 302
    assert c1.get("/").status_code == 200          # session ที่เปลี่ยนรหัสยังใช้ได้
    assert c2.get("/").status_code == 302          # session อื่นหลุด


def test_security_headers(client):
    r = client.get("/login")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
