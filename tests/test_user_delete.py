"""ลบบัญชีผู้ใช้ — เฉพาะ SUPER_ADMIN, ชื่อผู้ใช้เดิมนำกลับมาสร้างใหม่ได้"""
from sqlalchemy import select

from app.extensions import db
from app.modules.audit.models import AuditLog
from app.modules.auth.models import LoginLog
from app.modules.rbac.models import Role
from app.modules.users.models import User
from tests.conftest import login, post


def _user(app, user_id):
    with app.app_context():
        u = db.session.get(User, user_id)
        if u is not None:
            db.session.expunge(u)
        return u


def _new_user(app, client, username, email=""):
    with app.app_context():
        role_id = db.session.execute(select(Role.id).where(Role.code == "STAFF")).scalar_one()
    return post(client, "/users/new", {
        "username": username, "full_name": "ทดสอบ ใหม่", "email": email, "phone": "", "role_id": role_id,
        "password": "TempPass-12345", "confirm_password": "TempPass-12345"})


def _delete_logs(app, user_id):
    with app.app_context():
        return db.session.execute(select(AuditLog).where(
            AuditLog.entity_type == "user", AuditLog.entity_id == str(user_id), AuditLog.action == "DELETE"
        )).scalars().all()


def test_super_admin_hard_deletes_unreferenced_user_and_reuses_name(app, client, super_admin, staff):
    login(client, "root")
    page = client.get(f"/users/{staff}").get_data(as_text=True)
    assert f"/users/{staff}/delete" in page and "data-confirm" in page

    r = post(client, f"/users/{staff}/delete")
    assert r.status_code == 302 and r.headers["Location"].endswith("/users")
    assert _user(app, staff) is None  # ไม่มีอะไรอ้างอิง → ลบแถวจริง
    logs = _delete_logs(app, staff)
    assert len(logs) == 1 and logs[0].after_data["mode"] == "hard"
    assert logs[0].before_data["username"] == "staff1"

    assert _new_user(app, client, "staff1").status_code == 302
    with app.app_context():
        assert db.session.execute(select(User).where(User.username == "staff1")).scalar_one().id != staff


def test_referenced_user_is_released_not_removed(app, client, super_admin, make_user):
    target = make_user("adminkaew")
    with app.app_context():
        db.session.get(User, target).email = "kaew@example.com"
        db.session.commit()
    other = app.test_client()
    login(other, "adminkaew")  # สร้าง login_logs ที่อ้าง users.id ไว้
    assert other.get("/").status_code == 200
    with app.app_context():
        assert db.session.execute(select(LoginLog).where(LoginLog.user_id == target)).first() is not None
        old_version = db.session.get(User, target).session_version

    login(client, "root")
    r = post(client, f"/users/{target}/delete")
    assert r.status_code == 302

    u = _user(app, target)
    assert u is not None  # มีประวัติอ้างอิง → เก็บแถวไว้
    assert u.username == f"adminkaew__deleted_{target}"
    assert u.email is None and not u.is_active and u.deleted_at is not None
    assert u.session_version == old_version + 1
    logs = _delete_logs(app, target)
    assert len(logs) == 1 and logs[0].after_data["mode"] == "released"

    # session ของผู้ใช้ที่ถูกลบหลุดทันที
    assert other.get("/").status_code in (302, 401)
    # ไม่แสดงในรายการปกติ แต่ดูได้ด้วยตัวกรอง "ลบแล้ว"
    assert "adminkaew__deleted_" not in client.get("/users").get_data(as_text=True)
    assert "adminkaew__deleted_" in client.get("/users?status=deleted").get_data(as_text=True)
    # หน้ารายละเอียดยังเปิดได้ แต่ไม่มีปุ่มลบ/จัดการอีก
    page = client.get(f"/users/{target}").get_data(as_text=True)
    assert f"/users/{target}/delete" not in page and f"/users/{target}/active" not in page
    # ชื่อและอีเมลเดิมนำมาสร้างใหม่ได้
    assert _new_user(app, client, "adminkaew", email="kaew@example.com").status_code == 302
    # บัญชีที่ลบแล้วเปิดใช้งานกลับไม่ได้ / ลบซ้ำไม่ได้
    post(client, f"/users/{target}/active", {"active": "1"})
    assert not _user(app, target).is_active
    post(client, f"/users/{target}/delete")
    assert len(_delete_logs(app, target)) == 1


def test_non_super_admin_cannot_delete(app, client, admin, staff):
    login(client, "admin1")  # มีสิทธิ์ users.edit แต่ไม่ใช่ SUPER_ADMIN
    assert f"/users/{staff}/delete" not in client.get(f"/users/{staff}").get_data(as_text=True)
    assert post(client, f"/users/{staff}/delete").status_code == 403
    assert _user(app, staff) is not None


def test_staff_cannot_delete(app, client, staff, make_user):
    victim = make_user("victim1")
    login(client, "staff1")
    assert post(client, f"/users/{victim}/delete").status_code == 403
    assert _user(app, victim) is not None


def test_cannot_delete_self(app, client, super_admin):
    login(client, "root")
    assert f"/users/{super_admin}/delete" not in client.get(f"/users/{super_admin}").get_data(as_text=True)
    r = post(client, f"/users/{super_admin}/delete")
    assert r.status_code == 302
    u = _user(app, super_admin)
    assert u is not None and u.is_active and u.deleted_at is None
    assert _delete_logs(app, super_admin) == []


def test_delete_requires_csrf(app, client, super_admin, staff):
    login(client, "root")
    assert client.post(f"/users/{staff}/delete").status_code == 400
    assert _user(app, staff) is not None

