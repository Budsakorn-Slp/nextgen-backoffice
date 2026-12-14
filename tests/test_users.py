from sqlalchemy import func, select

from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.rbac.models import Role
from app.modules.users.models import User
from tests.conftest import PASSWORD, login, post


def _role_id(app, code):
    with app.app_context():
        return db.session.execute(select(Role.id).where(Role.code == code)).scalar_one()


def _user(app, username):
    with app.app_context():
        u = db.session.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if u is not None:
            db.session.expunge(u)
        return u


def _new_user_payload(app, username, role="STAFF", **extra):
    data = {"username": username, "full_name": "ทดสอบ ระบบ", "email": "", "phone": "",
            "role_id": _role_id(app, role), "password": "TempPass-12345", "confirm_password": "TempPass-12345"}
    data.update(extra)
    return data


def test_admin_creates_user_with_audit(app, client, admin):
    login(client, "admin1")
    r = post(client, "/users/new", _new_user_payload(app, "tech01"))
    assert r.status_code == 302
    user = _user(app, "tech01")
    assert user is not None and user.must_change_password
    with app.app_context():
        log = db.session.execute(
            select(AuditLog).where(AuditLog.entity_type == "user", AuditLog.entity_id == str(user.id))
        ).scalar_one()
        assert log.action == "CREATE"
        assert "password_hash" not in (log.after_data or {})
        assert log.actor_user_id is not None


def test_duplicate_username_rejected_case_insensitive(app, client, admin, staff):
    login(client, "admin1")
    r = post(client, "/users/new", _new_user_payload(app, "STAFF1"))
    assert r.status_code == 400
    assert "ชื่อผู้ใช้นี้มีอยู่แล้ว" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.execute(select(func.count(User.id)).where(User.username == "staff1")).scalar_one() == 1


def test_duplicate_email_rejected(app, client, admin):
    login(client, "admin1")
    assert post(client, "/users/new", _new_user_payload(app, "user01", email="a@x.com")).status_code == 302
    r = post(client, "/users/new", _new_user_payload(app, "user02", email="A@X.com"))
    assert r.status_code == 400
    assert "อีเมลนี้ถูกใช้แล้ว" in r.get_data(as_text=True)


def test_admin_cannot_create_super_admin(app, client, admin):
    login(client, "admin1")
    r = post(client, "/users/new", _new_user_payload(app, "boss", role="SUPER_ADMIN"))
    assert r.status_code == 400
    assert _user(app, "boss") is None


def test_admin_cannot_manage_super_admin_account(app, client, admin, super_admin):
    login(client, "admin1")
    r = post(client, f"/users/{super_admin}/active", {"active": "0"})
    assert r.status_code == 302
    assert _user(app, "root").is_active is True
    r = post(client, f"/users/{super_admin}/reset-password",
             {"new_password": "Hijack-Pass-123", "confirm_password": "Hijack-Pass-123"})
    assert _user(app, "root").must_change_password is False


def test_cannot_deactivate_self(app, client, super_admin):
    login(client, "root")
    post(client, f"/users/{super_admin}/active", {"active": "0"})
    assert _user(app, "root").is_active is True


def test_cannot_change_own_role(app, client, super_admin):
    login(client, "root")
    r = post(client, f"/users/{super_admin}/edit",
             {"full_name": "Root", "email": "", "phone": "", "role_id": _role_id(app, "STAFF")})
    assert r.status_code == 400
    assert _user(app, "root").role_id == _role_id(app, "SUPER_ADMIN")


def test_deactivate_user_kills_session(app, admin, staff):
    a, s = app.test_client(), app.test_client()
    login(a, "admin1")
    login(s, "staff1")
    assert s.get("/").status_code == 200
    post(a, f"/users/{staff}/active", {"active": "0"})
    assert _user(app, "staff1").is_active is False
    assert s.get("/").status_code == 302


def test_reset_password_forces_change(app, admin, staff):
    a, s = app.test_client(), app.test_client()
    login(a, "admin1")
    login(s, "staff1")
    r = post(a, f"/users/{staff}/reset-password",
             {"new_password": "Reset-Pass-1234", "confirm_password": "Reset-Pass-1234", "force_change": "y"})
    assert r.status_code == 302
    assert _user(app, "staff1").must_change_password is True
    assert s.get("/").status_code == 302                      # session เดิมหลุด
    assert login(s, "staff1", PASSWORD).status_code == 401   # รหัสเดิมใช้ไม่ได้
    assert login(s, "staff1", "Reset-Pass-1234").headers["Location"] == "/account/password"


def test_set_password_without_forced_change(app, admin, staff):
    a, s = app.test_client(), app.test_client()
    login(a, "admin1")
    assert "#password" in a.get("/users").get_data(as_text=True)  # ปุ่มตั้งรหัสผ่านในหน้ารายการ
    r = post(a, f"/users/{staff}/reset-password", {"new_password": "Easy1234", "confirm_password": "Easy1234"})
    assert r.status_code == 302
    assert _user(app, "staff1").must_change_password is False
    assert login(s, "staff1", "Easy1234").headers["Location"] != "/account/password"  # ใช้งานได้ทันที


def test_user_list_search_and_pagination(app, client, admin, make_user):
    for i in range(25):
        make_user(f"bulk{i:02d}")
    login(client, "admin1")
    html = client.get("/users?q=bulk&per_page=10").get_data(as_text=True)
    assert "ทั้งหมด 25 รายการ" in html
    assert "bulk00" in html and "bulk15" not in html
