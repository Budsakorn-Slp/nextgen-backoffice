"""SECURITY — ตรวจความปลอดภัยทั้งระบบแบบอัตโนมัติ (pytest -m security)

ไล่ทุก route ใน url_map: ต้อง login / ต้องมีสิทธิ์ / POST ต้องมี CSRF token
และตรวจ open redirect, XSS, SQL injection, header, cookie, session, การล็อกบัญชี, ไฟล์อัปโหลด
"""
from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from app.extensions import db
from app.modules.customers import services as cs
from app.modules.customers.services import CustomerData
from app.modules.devices import services as ds
from app.modules.devices.services import DeviceData
from app.modules.master_data.models import Brand, DeviceModel
from app.modules.rbac.models import Role
from app.modules.repairs import services as rs
from app.modules.repairs.services import RepairData
from tests.conftest import PASSWORD, csrf_token, login, media_file, post

# เข้าได้โดยไม่ต้อง login (ลิงก์ใบตรวจรับเครื่องป้องกันด้วย token ที่เซ็นแล้ว)
PUBLIC = {"auth.login", "static", "home.healthz", "i18n_js", "set_language", "share.view", "share.media", "share.pdf"}
# login แล้วเข้าได้ทุกคนแม้ไม่มีสิทธิ์ใดเลย
ANY_USER = PUBLIC | {"home.index", "home.search", "auth.change_password", "auth.logout"}
SAMPLE = {"kind": "shop", "fmt": "csv", "code": "th", "token": "x", "filename": "css/app.css"}


def _rules(app, method: str):
    out = []
    for rule in app.url_map.iter_rules():
        if method not in rule.methods:
            continue
        if method == "POST" and "GET" in rule.methods and rule.endpoint in PUBLIC:
            continue
        values = {a: SAMPLE.get(a, 1) for a in rule.arguments}
        with app.test_request_context():
            from flask import url_for
            out.append((rule.endpoint, url_for(rule.endpoint, **values)))
    return sorted(set(out))


def _no_perm_user(app, make_user) -> int:
    with app.app_context():
        db.session.add(Role(code="NOPERM", name="ไม่มีสิทธิ์", is_system=False, is_active=True))
        db.session.commit()
    return make_user("noperm", "NOPERM")


# ---------------------------------------------------------------- SEC-01..04 การเข้าถึง
def test_sec01_every_route_needs_login(app, client):
    leaks = []
    for method in ("GET", "POST"):
        for endpoint, url in _rules(app, method):
            if endpoint in PUBLIC:
                continue
            resp = client.open(url, method=method)
            ok = resp.status_code in (400, 401, 403, 404, 405) or (
                resp.status_code == 302 and "/login" in resp.headers["Location"])
            if not ok:
                leaks.append((method, url, resp.status_code))
    assert not leaks, f"route ที่เข้าได้โดยไม่ login: {leaks}"


def test_sec02_user_without_permissions_is_refused_everywhere(app, client, make_user):
    _no_perm_user(app, make_user)
    login(client, "noperm")
    token = csrf_token(client, "/")
    leaks = []
    for method in ("GET", "POST"):
        for endpoint, url in _rules(app, method):
            if endpoint in ANY_USER:
                continue
            resp = client.open(url, method=method, data={"csrf_token": token} if method == "POST" else None)
            if resp.status_code != 403:
                leaks.append((method, url, resp.status_code))
    assert not leaks, f"route ที่ไม่ตรวจสิทธิ์: {leaks}"


def test_sec03_every_protected_view_declares_a_permission(app):
    """ทุก view ที่ไม่ใช่หน้าสาธารณะ/หน้าส่วนตัว ต้องผ่าน @require_permission (ตรวจที่ backend)"""
    missing = []
    for endpoint, view in app.view_functions.items():
        if endpoint in ANY_USER:
            continue
        if not getattr(view, "_required_permission", None):
            missing.append(endpoint)
    assert not missing, f"view ที่ไม่มี @require_permission: {missing}"


def test_sec04_home_and_search_hide_data_from_user_without_rights(app, client, make_user, super_admin):
    with app.app_context():
        cs.create_customer(CustomerData(full_name="ความลับบริษัท", phone="021111111"), super_admin)
    _no_perm_user(app, make_user)
    login(client, "noperm")
    for url in ("/", "/search?q=ความลับ"):
        resp = client.get(url, follow_redirects=True)
        assert resp.status_code in (200, 403)
        assert "ความลับบริษัท" not in resp.get_data(as_text=True)


# ---------------------------------------------------------------- SEC-05 CSRF
def test_sec05_every_post_needs_csrf_token(app, client, super_admin):
    login(client, "root")
    missing = []
    for endpoint, url in _rules(app, "POST"):
        if endpoint in ("auth.login",):
            continue
        resp = client.post(url, data={})
        if resp.status_code != 400:
            missing.append((url, resp.status_code))
    assert not missing, f"POST ที่ไม่ตรวจ CSRF: {missing}"
    resp = client.post("/login", data={"username": "root", "password": PASSWORD})
    assert resp.status_code in (200, 400) and "Location" not in resp.headers  # login เองก็ต้องมี token


# ---------------------------------------------------------------- SEC-06 open redirect
def _stays_on_site(loc: str) -> bool:
    """Location ที่เบราว์เซอร์จะพาไปเว็บอื่นไม่ได้ (/%5Cevil.com เป็นแค่ path ภายในที่ไม่มีอยู่ ไม่ใช่เว็บอื่น)"""
    from urllib.parse import urlsplit
    if "\\" in loc or any(ord(c) < 32 for c in loc) or loc.startswith("//"):
        return False
    parts = urlsplit(loc)
    return parts.scheme in ("", "http") and parts.netloc in ("", "localhost")


EVIL = ["//evil.com", "https://evil.com", "/\\evil.com", "/%5Cevil.com", "/\t/evil.com", "%2F%2Fevil.com",
        "javascript:alert(1)"]


@pytest.mark.parametrize("target", EVIL)
def test_sec06_language_switch_never_redirects_off_site(client, target):
    resp = client.get("/lang/en", query_string={"next": target})
    assert resp.status_code == 302
    assert _stays_on_site(resp.headers["Location"]), resp.headers["Location"]


@pytest.mark.parametrize("target", EVIL)
def test_sec07_login_never_redirects_off_site(client, super_admin, target):
    token = csrf_token(client)
    resp = client.post("/login", query_string={"next": target},
                       data={"username": "root", "password": PASSWORD, "csrf_token": token})
    assert resp.status_code == 302 and _stays_on_site(resp.headers["Location"]), resp.headers["Location"]


def test_sec08_safe_next_still_works(client, super_admin):
    resp = login(client, "root", next_url="/repairs?tab=all")
    assert resp.headers["Location"].endswith("/repairs?tab=all")
    assert client.get("/lang/en?next=/repairs").headers["Location"].endswith("/repairs")


# ---------------------------------------------------------------- SEC-09..10 XSS / SQL injection
XSS = '<script>alert("x")</script><img src=x onerror=alert(1)>'


def _job_with(app, super_admin, text: str) -> int:
    with app.app_context():
        apple = db.session.execute(select(Brand).where(Brand.name == "Apple")).scalar_one()
        m15 = db.session.execute(select(DeviceModel).where(DeviceModel.name == "iPhone 15 Plus")).scalar_one()
        co = cs.create_customer(CustomerData(full_name=text, customer_type="CORPORATE", phone="021111111",
                                             address=text), super_admin)
        d = ds.create_device(co.id, DeviceData(brand_id=apple.id, model_id=m15.id, imei1="490154203237518",
                                               color=text[:40]), super_admin)
        return rs.create_repair(co.id, d.id, RepairData(problem_description=text), super_admin).id


def test_sec09_user_text_is_escaped_on_every_page(app, client, super_admin):
    rid = _job_with(app, super_admin, XSS)
    login(client, "root")
    pages = ["/", "/repairs", f"/repairs/{rid}", f"/repairs/{rid}/edit", "/customers", "/companies", "/devices",
             "/stock", "/search?q=script", "/audit", "/repairs/intake-report", "/repairs/summary", "/repairs/new",
             "/repairs/import", "/master-data/price-list", "/wages"]
    for url in pages:
        html = client.get(url, follow_redirects=True).get_data(as_text=True)
        assert "<script>alert" not in html and "<img src=x onerror" not in html, url
    hits = client.get("/api/customers/search?q=script")
    assert hits.status_code == 200 and hits.mimetype == "application/json"


SQLI = ["' OR 1=1 -- ", "\" OR \"\"=\"", "%' OR '1'='1", "1; DROP TABLE users; --", "\\", "%", "_", "' UNION SELECT 1 --"]


@pytest.mark.parametrize("q", SQLI)
def test_sec10_search_boxes_are_injection_safe(app, client, super_admin, q):
    _job_with(app, super_admin, "บริษัทปกติ")
    login(client, "root")
    for url in ("/repairs", "/customers", "/devices", "/companies", "/search", "/stock", "/audit"):
        resp = client.get(url, query_string={"q": q}, follow_redirects=True)
        assert resp.status_code == 200, (url, q)
        body = re.sub(r"<option[^>]*>.*?</option>", "", resp.get_data(as_text=True), flags=re.S)  # ตัวเลือกในตัวกรอง
        assert "บริษัทปกติ" not in body or url in ("/companies", "/stock", "/audit"), (url, q)  # คำค้นแปลก ๆ ต้องไม่ได้ทุกแถว
    for url in ("/api/customers/search", "/api/devices/search"):
        resp = client.get(url, query_string={"q": q})
        assert resp.status_code == 200 and resp.json is not None
    with app.app_context():
        from app.modules.users.models import User
        assert db.session.execute(select(User)).first() is not None  # ตาราง users ยังอยู่


# ---------------------------------------------------------------- SEC-11..12 header / cookie
def test_sec11_security_headers(client, super_admin):
    for resp in (client.get("/login"), (login(client, "root"), client.get("/repairs"))[1]):
        h = resp.headers
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["X-Frame-Options"] == "DENY"
        assert h["Referrer-Policy"] == "same-origin"
        csp = h["Content-Security-Policy"]
        assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
        assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert resp.headers["Cache-Control"] == "no-store"  # หน้าที่ login แล้วห้าม cache


def test_sec12_session_cookie_flags(app, client, super_admin):
    resp = login(client, "root")
    cookie = next(c for c in resp.headers.getlist("Set-Cookie") if c.startswith("bo_session="))
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    from app.config import ProductionConfig
    assert ProductionConfig.SESSION_COOKIE_SECURE is True
    assert ProductionConfig.DEBUG is False and ProductionConfig.TESTING is False
    assert ProductionConfig.REMEMBER_COOKIE_DURATION.total_seconds() == 0


def test_sec13_no_inline_scripts_in_pages(client, super_admin):
    """CSP ห้าม inline script — หน้าเว็บต้องไม่มี <script> ที่ไม่มี src และไม่มี onclick= ฯลฯ"""
    login(client, "root")
    for url in ("/login", "/", "/repairs", "/repairs/new", "/customers", "/stock", "/master-data/price-list"):
        html = client.get(url, follow_redirects=True).get_data(as_text=True)
        # <script type="application/json"> เป็นข้อมูล (ใช้ |tojson ซึ่ง escape < > &) ไม่ใช่โค้ดที่รัน
        assert not re.search(r"<script(?![^>]*\b(?:src=|type=\"application/json\"))[^>]*>", html), url
        assert not re.search(r"\son(click|load|error|change|submit|input)=", html, re.I), url


# ---------------------------------------------------------------- SEC-14..17 บัญชี / session
def test_sec14_login_errors_do_not_reveal_which_part_is_wrong(client, super_admin):
    token = csrf_token(client)
    a = client.post("/login", data={"username": "root", "password": "wrong-1", "csrf_token": token})
    b = client.post("/login", data={"username": "nobody", "password": "wrong-1", "csrf_token": token})
    msg = lambda r: re.findall(r'class="[^"]*alert[^"]*"[^>]*>(.*?)<', r.get_data(as_text=True), re.S)  # noqa: E731
    assert a.status_code == b.status_code and msg(a) == msg(b)


def test_sec15_account_locks_after_failed_logins(app, client, make_user):
    make_user("victim")
    token = csrf_token(client)
    for _ in range(app.config["LOGIN_MAX_FAILED"]):
        client.post("/login", data={"username": "victim", "password": "nope-1", "csrf_token": token})
    resp = client.post("/login", data={"username": "victim", "password": PASSWORD, "csrf_token": token})
    assert resp.status_code != 302  # รหัสถูกแล้วก็ยังเข้าไม่ได้จนกว่าจะพ้นเวลาล็อก


def test_sec16_old_session_cookie_dies_after_logout_elsewhere_or_deactivation(app, client, make_user, super_admin):
    uid = make_user("worker")
    login(client, "worker")
    assert client.get("/").status_code == 200
    with app.app_context():
        from app.modules.users.models import User
        u = db.session.get(User, uid)
        u.is_active = False
        db.session.commit()
    resp = client.get("/repairs")
    assert resp.status_code in (302, 401, 403) and (resp.status_code != 302 or "/login" in resp.headers["Location"])


def test_sec17_logout_needs_post_and_clears_session(client, super_admin):
    login(client, "root")
    assert client.get("/logout").status_code == 405  # ลิงก์/รูปจากเว็บอื่นสั่ง logout ไม่ได้
    post(client, "/logout")
    resp = client.get("/repairs")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]


def test_sec18_must_change_password_blocks_everything_else(client, make_user):
    make_user("fresh", must_change=True)
    login(client, "fresh")
    for url in ("/", "/repairs", "/customers"):
        resp = client.get(url)
        assert resp.status_code == 302 and "/account/password" in resp.headers["Location"]


# ---------------------------------------------------------------- SEC-19..21 ไฟล์
def test_sec19_upload_rejects_fake_image(app, client, super_admin):
    rid = _job_with(app, super_admin, "บริษัทไฟล์")
    login(client, "root")
    import io
    bad = (io.BytesIO(b"<html><script>alert(1)</script></html>"), "photo.jpg")
    resp = post(client, f"/repairs/{rid}/attachments", {"files": bad}, token_page=f"/repairs/{rid}")
    with app.app_context():
        from app.modules.repairs.models import RepairAttachment
        assert db.session.execute(select(RepairAttachment)).first() is None, resp.status_code


def test_sec20_attachment_served_with_safe_headers(app, client, super_admin):
    rid = _job_with(app, super_admin, "บริษัทรูป")
    login(client, "root")
    post(client, f"/repairs/{rid}/attachments", {"files": media_file()}, token_page=f"/repairs/{rid}")
    with app.app_context():
        from app.modules.repairs.models import RepairAttachment
        att = db.session.execute(select(RepairAttachment)).scalar_one()
        aid = att.id
    resp = client.get(f"/repairs/{rid}/attachments/{aid}")
    assert resp.status_code == 200 and resp.mimetype.startswith("image/")
    assert resp.headers["X-Content-Type-Options"] == "nosniff" and resp.headers["Cache-Control"] in ("no-store", "private, max-age=300")
    assert client.get(f"/repairs/{rid + 999}/attachments/{aid}").status_code == 404  # รูปต้องตรงกับงาน


def test_sec21_share_link_rejects_forged_tokens(client):
    for token in ("x", "eyJhbGciOiJub25lIn0.e30.", "1" * 200, "../../etc/passwd"):
        assert client.get(f"/s/{token}").status_code in (404, 410)
        assert client.get(f"/s/{token}/pdf").status_code in (404, 410)


def test_sec22_errors_do_not_leak_internals(client, super_admin):
    login(client, "root")
    for url in ("/repairs/999999", "/nope", "/repairs?page=99999999999999999999", "/customers/abc"):
        html = client.get(url).get_data(as_text=True)
        assert "Traceback" not in html and "sqlalchemy" not in html.lower() and "pymysql" not in html.lower(), url


def test_sec23_oversized_request_is_refused(app, client, super_admin):
    login(client, "root")
    limit = app.config["MAX_CONTENT_LENGTH"]
    resp = client.post("/repairs/api/ocr", data=b"x" * 10, headers={"Content-Length": str(limit + 1),
                                                                 "Content-Type": "application/octet-stream"})
    assert resp.status_code in (400, 413)


# ---------------------------------------------------------------- SEC-24 พารามิเตอร์ขยะใน URL ต้องไม่ทำให้หน้าไหนพัง
def test_sec24_junk_query_on_every_page_never_500(app, client, super_admin):
    from urllib.parse import urlencode

    _job_with(app, super_admin, "บริษัทขยะ")
    login(client, "root")
    ids = ("ids", "batch_id", "customer_id", "brand_id", "model_id", "device_id", "qc_id", "shop_id", "status_id", "page",
           "per_page", "issuer", "f")
    words = ("q", "tab", "view", "state", "sort", "mode", "period", "day", "month", "date", "date_from", "date_to", "doc_type",
             "photos", "vat", "cols", "job", "back", "edit", "status")
    names = ("endpoint", "kind", "fmt", "to", "filename", "code", "repair_id", "_external", "_scheme", "_anchor", "_method")
    probes = [urlencode({k: "²" for k in ids + words}), urlencode({k: "9" * 30 for k in ids + words}),
              urlencode({k: "%00'\"<x>\\" for k in words}), urlencode({k: "x" for k in names})]
    bad = []
    for endpoint, url in _rules(app, "GET"):
        if endpoint in ("static", "auth.logout"):
            continue
        for q in probes:
            if (code := client.get(f"{url}?{q}").status_code) >= 500:
                bad.append((url, q[:40], code))
    assert not bad, bad


# ---------------------------------------------------------------- SEC-25 คุกกี้ session
def test_sec25_only_pages_renew_the_session_cookie(app, client, super_admin):
    """ไฟล์ประกอบหน้า / รูป / JSON ไม่ส่งคุกกี้ (กันคุกกี้เก่าทับใหม่) แต่เปิดหน้าเว็บต้องต่ออายุ session เหมือนเดิม"""
    fresh = app.test_client()
    assert "Set-Cookie" not in fresh.get("/static/css/app.css").headers
    rid = _job_with(app, super_admin, "บริษัทคุกกี้")
    login(client, "root")
    post(client, f"/repairs/{rid}/attachments", {"files": media_file()}, token_page=f"/repairs/{rid}")
    with app.app_context():
        from app.modules.repairs.models import RepairAttachment
        aid = db.session.execute(select(RepairAttachment.id)).scalar_one()
    client.get("/")
    for url in ("/static/css/app.css", "/i18n.js?l=th", "/api/customers/search?q=x", f"/repairs/{rid}/attachments/{aid}"):
        r = client.get(url)
        assert r.status_code == 200 and "Set-Cookie" not in r.headers, url
    for url in ("/", "/repairs"):
        cookie = client.get(url).headers["Set-Cookie"]
        assert "bo_session=" in cookie and "Expires=" in cookie and "HttpOnly" in cookie, url
    assert client.get("/repairs").status_code == 200
