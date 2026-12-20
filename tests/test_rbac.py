import re

import pytest
from sqlalchemy import select

from app.core.permissions_catalog import ACTION_LABELS, MODULES
from app.extensions import db
from app.modules.rbac.models import Role
from app.modules.users.models import User
from tests.conftest import ensure_admin_role, login, post

PUBLIC_ENDPOINTS = {"auth.login", "static", "home.healthz",
                    "set_language", "i18n_js",  # เลือกภาษา / คำแปลใช้ได้ตั้งแต่หน้า login
                    "share.view", "share.media", "share.pdf"}  # ลิงก์ใบตรวจรับเครื่องของบริษัท — ใช้ token แทนการ login


def _role_id(app, code):
    with app.app_context():
        return db.session.execute(select(Role.id).where(Role.code == code)).scalar_one()


def _perm_keys(app, code):
    with app.app_context():
        role = db.session.execute(select(Role).where(Role.code == code)).scalar_one()
        return {f"{rp.permission.module}:{rp.permission.action}" for rp in role.role_permissions}


def test_every_non_public_route_requires_login(app, client):
    """ป้องกันการลืมใส่ decorator: เรียกทุก route โดยไม่ login ต้องถูกส่งไปหน้า login"""
    for rule in app.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS:
            continue
        path = re.sub(r"<any\(([^,)]+)[^>]*>", r"\1", rule.rule)  # <any(a, b):x> → a
        path = re.sub(r"<(?:int:)?[^>]+>", "1", path)
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            r = client.open(path, method=method)
            assert r.status_code in (302, 400, 401), f"{method} {rule.rule} → {r.status_code}"
            if r.status_code == 302:
                assert "/login" in r.headers["Location"], f"{method} {rule.rule}"


def test_staff_forbidden_on_admin_pages(client, staff):
    login(client, "staff1")
    for path in ["/users", "/users/new", "/roles", "/settings", "/audit", "/audit/logins"]:
        assert client.get(path).status_code == 403, path


def test_staff_direct_post_forbidden(app, client, staff):
    """ซ่อนปุ่มอย่างเดียวไม่พอ — ยิง POST ตรงต้องได้ 403"""
    login(client, "staff1")
    r = post(client, "/users/new", {"username": "hacker", "full_name": "x", "role_id": _role_id(app, "SUPER_ADMIN"),
                                    "password": "Abcdefgh12345", "confirm_password": "Abcdefgh12345"})
    assert r.status_code == 403
    with app.app_context():
        assert db.session.execute(select(User).where(User.username == "hacker")).scalar_one_or_none() is None


def test_admin_can_view_admin_pages(client, admin):
    login(client, "admin1")
    for path in ["/users", "/users/new", "/roles", "/settings", "/audit"]:
        assert client.get(path).status_code == 200, path


def test_admin_cannot_edit_settings_or_roles(app, client, admin):
    login(client, "admin1")
    assert post(client, "/settings", {"repair.stale_days": "9"}).status_code == 403
    staff_role = _role_id(app, "STAFF")
    assert post(client, f"/roles/{staff_role}", {"name": "x", "is_active": "y"}).status_code == 403


def test_super_admin_grants_permission_effective_immediately(app, super_admin, staff):
    sa, st = app.test_client(), app.test_client()
    login(sa, "root")
    login(st, "staff1")
    assert st.get("/users").status_code == 403

    staff_role = _role_id(app, "STAFF")
    keys = _perm_keys(app, "STAFF") | {"users:view"}
    r = post(sa, f"/roles/{staff_role}", {"name": "คนรับงาน/QC", "is_active": "y", "perm": sorted(keys)})
    assert r.status_code == 302
    assert st.get("/users").status_code == 200      # มีผลทันที ไม่ต้อง login ใหม่


def test_cannot_edit_own_role(app, client, make_user):
    # ให้ ADMIN มีสิทธิ์ roles.edit แล้วลองแก้ role ตัวเอง
    from app.core.db import transaction
    from app.modules.rbac.models import Permission, RolePermission

    ensure_admin_role(app)
    make_user("admin2", "ADMIN")
    with app.app_context():
        role = db.session.execute(select(Role).where(Role.code == "ADMIN")).scalar_one()
        perm = db.session.execute(select(Permission).where(Permission.module == "roles", Permission.action == "edit")).scalar_one()
        with transaction():
            role.role_permissions.append(RolePermission(permission_id=perm.id))
    before = _perm_keys(app, "ADMIN")
    login(client, "admin2")
    r = post(client, f"/roles/{_role_id(app, 'ADMIN')}",
             {"name": "ผู้ดูแลระบบ", "is_active": "y", "perm": sorted(before | {"settings:edit"})})
    assert r.status_code == 400
    assert "ไม่สามารถแก้ไขบทบาทที่ตัวเองใช้อยู่ได้" in r.get_data(as_text=True)
    assert _perm_keys(app, "ADMIN") == before


def test_unknown_permission_rejected(app, client, super_admin):
    login(client, "root")
    staff_role = _role_id(app, "STAFF")
    before = _perm_keys(app, "STAFF")
    r = post(client, f"/roles/{staff_role}", {"name": "คนรับงาน/QC", "is_active": "y", "perm": ["users:hack"]})
    assert r.status_code == 400
    assert _perm_keys(app, "STAFF") == before


def test_cannot_deactivate_role_in_use(app, client, super_admin, staff):
    login(client, "root")
    staff_role = _role_id(app, "STAFF")
    r = post(client, f"/roles/{staff_role}", {"name": "คนรับงาน/QC", "perm": sorted(_perm_keys(app, "STAFF"))})
    assert r.status_code == 400
    assert "ยังมีผู้ใช้" in r.get_data(as_text=True)


@pytest.mark.parametrize("module", list(MODULES))
def test_catalog_actions_are_known(module):
    assert set(MODULES[module][1]) <= set(ACTION_LABELS)
