"""Test fixtures — ใช้ MySQL ฐานข้อมูลทดสอบจริง (TEST_DB_NAME) สร้าง schema ผ่าน migration"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import inspect, select, text

os.environ["FLASK_ENV"] = "testing"

from app import create_app  # noqa: E402
from app.core.passwords import hash_password  # noqa: E402
from app.extensions import db  # noqa: E402
from app.modules.rbac.models import Role  # noqa: E402
from app.modules.rbac.services import sync_catalog  # noqa: E402
from app.modules.master_data.services import seed_defaults  # noqa: E402
from app.modules.settings.services import sync_defaults  # noqa: E402
from app.modules.users.models import User  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "Passw0rd-Test-1"
CSRF_RE = re.compile(r'<meta name="csrf-token" content="([^"]+)"')


_FOLDER_MARK = {"unit": "unit", "security": "security", "perf": "perf", "e2e": "e2e"}


def pytest_collection_modifyitems(items):
    """ติดป้ายตามโฟลเดอร์: tests/unit → unit, tests/perf → perf ... ที่เหลือ = integration"""
    for item in items:
        folder = Path(str(item.fspath)).parent.name
        item.add_marker(getattr(pytest.mark, _FOLDER_MARK.get(folder, "integration")))


def _drop_all_tables():
    db.session.execute(text("SET FOREIGN_KEY_CHECKS=0"))
    for table in inspect(db.engine).get_table_names():
        db.session.execute(text(f"DROP TABLE IF EXISTS `{table}`"))
    db.session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
    db.session.commit()


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    app = create_app("testing")
    app.config["LOCAL_STORAGE_PATH"] = str(tmp_path_factory.mktemp("uploads"))
    assert app.config["SQLALCHEMY_DATABASE_URI"].rsplit("/", 1)[-1].startswith("backoffice_test"), \
        "ห้ามรัน test กับฐานข้อมูลจริง"
    with app.app_context():
        _drop_all_tables()
        upgrade(directory=str(ROOT / "migrations"))
    yield app
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def reset_db(app) -> None:
    """ล้างข้อมูลทุกตาราง แล้วใส่ค่าเริ่มต้น (สิทธิ์ / ตั้งค่า / ข้อมูลหลัก) ใหม่"""
    with app.app_context():
        db.session.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        for table in inspect(db.engine).get_table_names():
            if table != "alembic_version":
                db.session.execute(text(f"TRUNCATE TABLE `{table}`"))
        db.session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        db.session.commit()
        sync_catalog()
        sync_defaults()
        seed_defaults()
        db.session.remove()


@pytest.fixture(autouse=True)
def clean_db(app):
    """ล้างข้อมูลทุกตารางก่อนแต่ละ test (TRUNCATE ไม่ trigger BEFORE DELETE)"""
    reset_db(app)
    yield


@pytest.fixture
def live_server(app):
    """เซิร์ฟเวอร์จริง (หลายเธรด) บนพอร์ตว่าง ใช้ฐานข้อมูลทดสอบเดียวกัน — สำหรับ perf / e2e"""
    import threading

    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(5)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def ctx(app):
    with app.app_context():
        yield
        db.session.remove()


@pytest.fixture
def make_user(app):
    def _make(username: str, role_code: str = "STAFF", *, password: str = PASSWORD, active: bool = True,
              must_change: bool = False, full_name: str | None = None) -> int:
        with app.app_context():
            role = db.session.execute(select(Role).where(Role.code == role_code)).scalar_one()
            user = User(username=username, full_name=full_name or username.title(), role_id=role.id,
                        password_hash=hash_password(password), is_active=active,
                        must_change_password=must_change)
            db.session.add(user)
            db.session.commit()
            uid = user.id
            db.session.remove()
            return uid

    return _make


def csrf_token(client, path: str = "/login") -> str:
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"ไม่พบ csrf token ในหน้า {path}"
    return match.group(1)


def login(client, username: str, password: str = PASSWORD, next_url: str | None = None):
    token = csrf_token(client)
    url = "/login" + (f"?next={next_url}" if next_url else "")
    return client.post(url, data={"username": username, "password": password, "csrf_token": token})


def make_closer(app, name: str = "คนปิดทดสอบ", active: bool = True) -> int:
    """ช่าง / คนปิดงาน 1 คน (ปิดงานผ่านหน้าจอต้องเลือกเสมอ)"""
    from app.modules.master_data import services as master
    from app.modules.master_data.models import Closer

    with app.app_context():
        found = db.session.execute(select(Closer).where(Closer.name == name)).scalar_one_or_none()
        cid = found.id if found else master.create_named("closer", name).id
        if not active:
            master.update_named("closer", cid, name, False)
        return cid


def post(client, path: str, data: dict | None = None, token_page: str = "/"):
    """POST พร้อม CSRF token (ดึง token จากหน้าที่ login แล้ว)"""
    payload = dict(data or {})
    payload.setdefault("csrf_token", csrf_token(client, token_page))
    return client.post(path, data=payload)


@pytest.fixture
def super_admin(make_user):
    return make_user("root", "SUPER_ADMIN")


def ensure_admin_role(app) -> None:
    """บทบาทแอดมินถูกลบจากค่าเริ่มต้นแล้ว — เทสต์ที่ต้องการผู้ดูแลที่ไม่ใช่ SUPER_ADMIN สร้างบทบาทนี้เอง"""
    from app.core.permissions_catalog import all_permission_keys
    from app.modules.rbac.models import Permission, RolePermission

    with app.app_context():
        if db.session.execute(select(Role).where(Role.code == "ADMIN")).scalar_one_or_none():
            return
        skip = {("roles", "create"), ("roles", "edit"), ("settings", "edit")}
        perms = {(p.module, p.action): p.id for p in db.session.execute(select(Permission)).scalars()}
        role = Role(code="ADMIN", name="ผู้ดูแลระบบ", description="ทดสอบ", is_system=False, is_active=True)
        role.role_permissions = [RolePermission(permission_id=perms[k]) for k in all_permission_keys()
                                 if k not in skip and k in perms]
        db.session.add(role)
        db.session.commit()
        db.session.remove()


@pytest.fixture
def admin(app, make_user):
    ensure_admin_role(app)
    return make_user("admin1", "ADMIN")


@pytest.fixture
def staff(make_user):
    return make_user("staff1", "STAFF")


@pytest.fixture
def pricer(app, make_user):
    """ผู้ดูแลใบราคา (บทบาทที่ผู้ดูแลระบบให้สิทธิ์ใบราคา + ดูราคา) — STAFF ไม่เห็นราคาแล้ว"""
    from app.modules.rbac.models import Permission, Role, RolePermission

    with app.app_context():
        role = Role(code="PRICER", name="ผู้ดูแลใบราคา")
        for module, action in (("price_list", "view"), ("price_list", "create"), ("price_list", "edit"),
                               ("repairs", "view"), ("repairs", "view_price"), ("master_data", "view")):
            p = db.session.execute(select(Permission).where(Permission.module == module,
                                                            Permission.action == action)).scalar_one()
            role.role_permissions.append(RolePermission(permission_id=p.id))
        db.session.add(role)
        db.session.commit()
    return make_user("pricer1", "PRICER", full_name="Pricer1")


def media_file(name: str = "photo.png"):
    """รูป PNG เล็ก ๆ สำหรับแนบในฟอร์ม (หน้ารับเครื่อง / ปิดงานต้องมีไฟล์อย่างน้อย 1 ไฟล์)"""
    import io as _io

    from PIL import Image as _Image
    buf = _io.BytesIO()
    _Image.new("RGB", (24, 16), (30, 120, 200)).save(buf, "PNG")
    buf.seek(0)
    return (buf, name)


def mp4_bytes(seconds: float, brand: bytes = b"isom", mdat: int = 64) -> bytes:
    """ไฟล์ MP4 จำลอง (ftyp + mdat + moov/mvhd) — moov อยู่ท้ายไฟล์แบบที่มือถือบางรุ่นบันทึก"""
    import struct as _s

    def box(kind: bytes, body: bytes) -> bytes:
        return _s.pack(">I", len(body) + 8) + kind + body
    mvhd = box(b"mvhd", bytes(4) + bytes(8) + _s.pack(">II", 1000, int(seconds * 1000)) + bytes(80))
    return box(b"ftyp", brand + bytes(4) + b"isommp41") + box(b"mdat", bytes(mdat)) + box(b"moov", mvhd)
