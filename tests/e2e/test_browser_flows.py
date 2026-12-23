"""AUTOMATION (E2E) — ผู้ใช้กดหน้าเว็บจริงในเบราว์เซอร์ ตั้งแต่ login จนรับเครื่อง / นำเข้า / ดูงาน

ข้อมูลตั้งต้นสร้างผ่าน service (บริษัท 2 แห่ง งาน 3 งาน) แล้วให้เบราว์เซอร์ทำงานแบบที่ผู้ใช้ทำ
"""
from __future__ import annotations

import io
import re

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.modules.repairs.models import Repair
from tests.conftest import PASSWORD
from tests.test_round4 import two  # noqa: F401 — fixture ข้อมูลตั้งต้น

MENU = ["/", "/repairs", "/repairs/new", "/repairs/import", "/repairs/intake-report", "/repairs/summary", "/stock",
        "/wages", "/customers", "/companies", "/devices", "/master-data", "/master-data/price-list", "/users",
        "/roles", "/audit", "/settings", "/repairs/box-labels", "/master-data?edit=1", "/master-data/shop?edit=1",
        "/master-data/statuses?edit=1", "/?view=board", "/?view=cards"]


def _login(page, username="root", password=PASSWORD):
    page.goto("/login")
    page.fill("input[name=username]", username)
    page.fill("input[name=password]", password)
    page.click("button[type=submit]")
    page.wait_for_load_state("networkidle")


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (30, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def _count(app) -> int:
    with app.app_context():
        return db.session.execute(select(func.count(Repair.id))).scalar_one()


# ---------------------------------------------------------------- E2E-01 login / logout
def test_e2e01_login_wrong_then_right_then_logout(page, super_admin):
    _login(page, "root", "wrong-pass-1")
    assert "/login" in page.url
    assert page.locator(".alert").count() >= 1
    _login(page)
    assert "/login" not in page.url
    with page.expect_navigation():
        page.locator("form[action$='/logout']").first.evaluate("f => f.requestSubmit()")  # ปุ่มอยู่ในเมนูผู้ใช้
    assert "/login" in page.url
    page.goto("/repairs")
    assert "/login" in page.url  # ออกแล้วเข้าหน้าในระบบไม่ได้


# ---------------------------------------------------------------- E2E-02 ทุกเมนูเปิดได้ ไม่มี error ใน console
def test_e2e02_every_menu_page_opens_without_js_errors(page, two):
    _login(page)
    bad = []
    for url in MENU:
        resp = page.goto(url)
        page.wait_for_load_state("networkidle")
        if resp.status != 200 or page.locator("text=Internal Server Error").count():
            bad.append((url, resp.status))
    assert not bad, bad
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-03 รับเครื่องผ่านหน้าจอ
def test_e2e03_intake_form_creates_job_with_photo(app, page, two):
    before = _count(app)
    _login(page)
    page.goto("/repairs/new")
    page.select_option("#customer_id", str(two["a"]))
    page.select_option("#model_id", str(two["m15"]))
    page.fill("#imei1", "353456789012348")  # ผ่าน checksum (ไม่มีคำเตือน)
    page.fill("#serial_number", "E2ESN0001")
    page.fill("#problem_description", "จอแตก ทดสอบ E2E")
    page.set_input_files("input[name=photos][multiple]", files=[
        {"name": "front.png", "mimeType": "image/png", "buffer": _png()}])
    page.locator("button[name=then][value=view]").click()  # บันทึกรับเครื่อง (ไม่ใช่ บันทึก + รับต่อ)
    page.wait_for_load_state("networkidle")
    confirm = page.locator("button[name=ack], button:has-text('ยืนยัน')")
    if "/repairs/new" in page.url and confirm.count():  # มีคำเตือน (เช่น IMEI ซ้ำ) → กดยืนยัน
        confirm.first.click()
        page.wait_for_load_state("networkidle")
    assert re.search(r"/repairs/\d+$", page.url), page.url
    assert _count(app) == before + 1
    assert page.locator("text=353456789012348").count() >= 1
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-04 ค้นหา แล้วกดเลขที่งานเปิดดู
def test_e2e04_search_then_click_job_number(app, page, two):
    with app.app_context():
        code = db.session.get(Repair, two["jobs"][2]).repair_code
    _login(page)
    page.goto("/repairs")
    page.fill("input[name=q]", code)
    page.keyboard.press("Enter")
    page.wait_for_load_state("networkidle")
    page.locator(f"a:has-text('{code}')").first.click()
    page.wait_for_load_state("networkidle")
    assert page.url.rstrip("/").endswith(f"/repairs/{two['jobs'][2]}"), page.url
    assert page.locator("h1, .page-title").first.is_visible()
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-05 นำเข้าไฟล์ CSV
def test_e2e05_import_csv_sheet(app, page, two):
    before = _count(app)
    csv = ("Lot,7,วันที่,14-11-69\n"
           "ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON,ร้านซ่อม,หมายเหตุ\n"
           "1,iPhone 15 Plus,128GB,Black,E2EIMP0001,356789012345672,จอเป็นเส้น,NON,,\n"
           "2,iPhone 15 Plus,256GB,Blue,E2EIMP0002,,แบตบวม,ORI,,ฝาหลังมีรอย\n")
    _login(page)
    page.goto("/repairs/import")
    page.select_option("#customer_id", str(two["a"]))
    page.set_input_files("#sheet-file, #import-file", files=[
        {"name": "lot7.csv", "mimeType": "text/csv", "buffer": csv.encode("utf-8")}])
    page.wait_for_load_state("networkidle")
    for _ in range(4):  # ตรวจ → (ยืนยันคำเตือน) → นำเข้า
        go = page.locator("#import-go, button[name=action][value=import], button[value=commit]")
        if not go.count() or not go.first.is_visible():
            check = page.locator("button[name=action][value=check], button:has-text('ตรวจ')")
            if check.count() and check.first.is_visible():
                check.first.click()
                page.wait_for_load_state("networkidle")
                continue
            break
        go.first.click()
        page.locator("#import-confirm").click()  # กล่องยืนยันนำเข้า
        page.wait_for_load_state("networkidle")
        if _count(app) > before:
            break
    assert _count(app) == before + 2, page.url
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-06 STAFF ไม่เห็นราคา
def test_e2e06_staff_sees_no_prices(app, page, two):
    _login(page, "staff1")
    for url in ("/", "/repairs", f"/repairs/{two['jobs'][0]}", "/repairs/new"):
        page.goto(url)
        page.wait_for_load_state("networkidle")
        text = page.inner_text("main") if page.locator("main").count() else page.inner_text("body")
        assert "2,600" not in text and "2600" not in text and "3,100" not in text, url
    assert page.locator("a[href$='/master-data/price-list']").count() == 0
    resp = page.goto("/master-data/price-list")
    assert resp.status == 403


# ---------------------------------------------------------------- E2E-07 เปลี่ยนภาษา
def test_e2e07_switch_language(page, two):
    _login(page)
    page.goto("/lang/en?next=/repairs")
    page.wait_for_load_state("networkidle")
    assert "/repairs" in page.url and page.locator("html").get_attribute("lang") == "en"
    assert "Repair" in page.inner_text("body")
    page.goto("/lang/zh?next=/repairs")
    assert page.locator("html").get_attribute("lang") == "zh"
    page.goto("/lang/th?next=/repairs")
    assert page.locator("html").get_attribute("lang") == "th"


# ---------------------------------------------------------------- E2E-08 มือถือ ไม่ล้นจอ
def test_e2e08_mobile_layout_has_no_horizontal_scroll(page, two):
    page.set_viewport_size({"width": 375, "height": 812})
    _login(page)
    wide = []
    for url in ("/", "/repairs", "/repairs/new", f"/repairs/{two['jobs'][0]}", "/stock", "/wages", "/customers"):
        page.goto(url)
        page.wait_for_load_state("networkidle")
        sw = page.evaluate("document.documentElement.scrollWidth")
        if sw > 375 + 2:
            wide.append((url, sw))
    assert not wide, wide


# ---------------------------------------------------------------- E2E-09 กดเมนูแล้วไฮไลต์อันเดียว
def test_e2e09_menu_click_highlights_one_item(page, two):
    _login(page)
    page.goto("/")
    # ไม่ให้เปลี่ยนหน้าจริง (เหมือนเน็ตช้ายังโหลดไม่เสร็จ): ตัวจับคลิกที่ window ทำงานหลังสคริปต์ของหน้า
    page.evaluate("window.addEventListener('click', e => e.preventDefault())")
    page.locator(".sb-link[href$='/repairs']").first.click()
    page.locator(".sb-link[href$='/stock']").first.click()
    state = page.evaluate("[...document.querySelectorAll('.sb-link.is-going')].map(a => a.getAttribute('href'))")
    assert len(state) == 1 and state[0].endswith("/stock"), state


# ---------------------------------------------------------------- E2E-10 ผู้ใช้ใหม่ต้องเปลี่ยนรหัสก่อน
def test_e2e10_new_user_must_change_password_first(page, make_user):
    make_user("newbie", must_change=True)
    _login(page, "newbie")
    assert "/account/password" in page.url
    page.goto("/repairs")
    assert "/account/password" in page.url
    inputs = page.locator("form input[type=password]")
    assert inputs.count() >= 2
    vals = [PASSWORD, "N3w-pass-123", "N3w-pass-123"][-inputs.count():] if inputs.count() == 3 else \
        ["N3w-pass-123", "N3w-pass-123"]
    if inputs.count() == 3:
        vals = [PASSWORD, "N3w-pass-123", "N3w-pass-123"]
    for i, v in enumerate(vals):
        inputs.nth(i).fill(v)
    page.locator("form button[type=submit]").last.click()
    page.wait_for_load_state("networkidle")
    assert "/account/password" not in page.url


# ---------------------------------------------------------------- E2E-11 ใบปะหน้ากล่อง: แก้ข้อความ → ตัวอย่างเปลี่ยน → พิมพ์
def test_e2e11_box_label_edit_and_print(page, two):
    _login(page)
    page.goto(f"/repairs/{two['jobs'][0]}/box-label")
    page.fill("[data-lbl-input=device]", "เครื่องทดสอบ <b>E2E</b>")
    assert "เครื่องทดสอบ <b>E2E</b>" in page.inner_text(".lbl")  # ตัวอย่างเปลี่ยนทันที และไม่กลายเป็น HTML
    page.context.add_init_script("window.print = () => { window.__printed = true }")
    with page.context.expect_page() as popup:
        page.locator("[data-lbl-form] button[type=submit]").click()
    pop = popup.value
    pop.wait_for_load_state("networkidle")
    for _ in range(50):  # wait_for_function ใช้ eval ซึ่ง CSP ของระบบห้ามไว้
        if pop.evaluate("window.__printed === true"):
            break
        pop.wait_for_timeout(100)
    assert pop.evaluate("window.__printed === true")
    assert "เครื่องทดสอบ <b>E2E</b>" in pop.inner_text("body") and pop.locator("svg path").count() >= 1
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-12 ติ๊กหลายงาน → เปลี่ยนสถานะ
def test_e2e12_bulk_change_status(app, page, two):
    _login(page)
    page.goto("/repairs")
    with app.app_context():
        before = {i: db.session.get(Repair, i).status_id for i in two["jobs"]}
    for i in two["jobs"][:2]:
        page.locator(f"input.bulk-check[value='{i}']").check()
    assert page.locator("[data-bulk-count]").first.inner_text() == "2"
    page.locator("[data-bs-target='#bulk-status-modal']").click()  # กดปุ่มก่อน แล้วค่อยเลือกในหน้าต่าง
    options = page.locator("select[name=to_status_id] option").evaluate_all("o => o.map(x => x.value).filter(Boolean)")
    target = next(v for v in options if int(v) != before[two["jobs"][0]])
    page.select_option("select[name=to_status_id]", target)
    page.locator("button[formaction*='bulk-status']").click()
    for _ in range(50):
        page.wait_for_timeout(200)
        with app.app_context():
            now = {i: db.session.get(Repair, i).status_id for i in two["jobs"]}
        if now[two["jobs"][1]] == int(target):
            break
    assert [now[i] for i in two["jobs"]] == [int(target), int(target), before[two["jobs"][2]]]
    page.wait_for_load_state("networkidle")
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-13 เอกสารทุกแบบเปิดพิมพ์ได้ ไม่มี error
def test_e2e13_every_document_type_prints(app, page, two):
    with app.app_context():
        code = db.session.get(Repair, two["jobs"][0]).repair_code
    _login(page)
    page.context.add_init_script("window.print = () => {}")
    for kind in ("summary", "receive", "deliver", "case", "custom"):
        resp = page.goto(f"/repairs/summary/print?doc_type={kind}&job={code}&status=all")
        page.wait_for_load_state("networkidle")
        assert resp.status == 200 and "iPhone 15 Plus" in page.inner_text("body"), kind
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-14 ไฟล์ประกอบหน้าเว็บที่โหลดช้า ต้องไม่ทับ session ใหม่
def test_e2e14_slow_static_file_does_not_undo_the_session(app, page, super_admin, monkeypatch):
    """ไฟล์ที่ขอไว้ก่อนเปิดหน้าแรก แต่ตอบกลับทีหลัง เคยส่งคุกกี้เก่ามาทับ → กดบันทึก / ออกจากระบบแล้วขึ้น "แบบฟอร์มหมดอายุ" """
    import time

    from flask import request
    original = app.view_functions["static"]

    def slow(**kw):
        if request.args.get("slow"):
            time.sleep(1.5)
        return original(**kw)

    monkeypatch.setitem(app.view_functions, "static", slow)
    page.goto("/login")
    status = page.evaluate("""async (password) => {
        const token = html => new DOMParser().parseFromString(html, 'text/html').querySelector('meta[name=csrf-token]').content;
        const send = (url, data) => fetch(url, {method: 'POST', body: new URLSearchParams(data), redirect: 'manual'});
        await send('/login', {username: 'root', password, csrf_token: token(document.documentElement.outerHTML)});
        const late = fetch('/static/css/app.css?slow=1', {cache: 'no-store'});
        await new Promise(r => setTimeout(r, 300));
        const home = token(await (await fetch('/')).text());
        await (await late).text();
        const r = await fetch('/logout', {method: 'POST', body: new URLSearchParams({csrf_token: home})});
        return r.status + ' ' + new URL(r.url).pathname;
    }""", PASSWORD)
    assert status == "200 /login", status
