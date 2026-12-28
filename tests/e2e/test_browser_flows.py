"""AUTOMATION (E2E) — ผู้ใช้กดหน้าเว็บจริงในเบราว์เซอร์ ตั้งแต่ login จนรับเครื่อง / นำเข้า / ดูงาน

ข้อมูลตั้งต้นสร้างผ่าน service (บริษัท 2 แห่ง งาน 3 งาน) แล้วให้เบราว์เซอร์ทำงานแบบที่ผู้ใช้ทำ
"""
from __future__ import annotations

import io
import os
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
    for kind in ("summary", "receive", "deliver", "custom"):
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


# ---------------------------------------------------------------- E2E-15 ตัวอย่าง A4 เปลี่ยนทันที ไม่โหลดหน้าใหม่
def test_e2e15_document_preview_updates_without_reload(app, page, two):
    _login(page)
    page.goto("/repairs/summary?status=all&details=all&date_from=2000-01-01")
    page.wait_for_load_state("networkidle")
    page.evaluate("window.sameDocument = true")
    sheet = page.locator(".doc-sheet-page").first
    label = "SN / IMEI"
    assert label in sheet.inner_text()

    def settled():
        page.wait_for_selector(".doc-preview[aria-busy='false']")

    page.locator("#col-sn").click()
    settled()
    assert label not in sheet.inner_text() and page.evaluate("document.activeElement.id") == "col-sn"
    page.locator("#note").press_sequentially("ทดสอบพิมพ์สด", delay=20)
    settled()
    assert "ทดสอบพิมพ์สด" in page.locator(".doc-preview").inner_text() and page.input_value("#note") == "ทดสอบพิมพ์สด"
    pdf = page.locator("[data-live-head] a[href*='/summary/print']").first.get_attribute("href")
    assert "cols=sn" not in pdf and "cols=detail" in pdf and "note=" in pdf  # ไฟล์ที่ดาวน์โหลด = ตัวอย่าง
    page.select_option("#doc_type", "custom")  # หัวเอกสารเปลี่ยน → ช่องของเอกสารนั้นขึ้นมา ค่าที่กรอกไว้ยังอยู่
    page.wait_for_selector("#custom_title")
    settled()
    assert page.input_value("#note") == "ทดสอบพิมพ์สด"
    page.fill("#custom_title", "ใบทดลอง")
    page.press("#custom_title", "Enter")
    settled()
    assert "ใบทดลอง" in page.locator(".doc-sheet-page").first.inner_text()
    assert page.evaluate("window.sameDocument") is True and "custom_title=" in page.url
    assert not page.errors, (page.errors, page.missing)
    page.reload()
    assert page.input_value("#custom_title") == "ใบทดลอง"


# ---------------------------------------------------------------- E2E-16 พิมพ์รายละเอียดทีละเครื่อง ต่อท้ายใบสรุป
def test_e2e16_type_details_per_device_into_summary(app, page, two):
    _login(page)
    page.goto("/repairs/summary?status=all&date_from=2000-01-01")
    page.wait_for_load_state("networkidle")
    sheets = page.locator(".doc-sheet-page")
    blocks = page.locator(".doc-sheet-page .case-block")
    assert blocks.count() == 0
    saved = "[data-detail-status]:has-text('บันทึกแล้ว')"

    def write(step, text):
        page.locator(f"[data-detail-step='{step}']").click()
        page.wait_for_selector("[data-detail-fields]:not([disabled])")
        page.locator("#dt-necessity").press_sequentially(text, delay=15)
        page.wait_for_selector(f".doc-sheet-page .case-block:has-text('{text}')")  # ขึ้นในเอกสารก่อนบันทึก
        page.locator("#dt-duration").click()
        page.wait_for_selector(saved)

    page.locator("[data-left='details']").click()  # เปิดมาที่เครื่องแรกเลย
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    page.select_option("[data-detail-pick]", index=2)
    write(1, "เหตุผลเครื่องสาม")
    page.select_option("[data-detail-pick]", index=2)
    write(-1, "เหตุผลเครื่องหนึ่ง")
    assert blocks.count() == 2 and [b.split()[1] for b in blocks.locator(".case-head").all_inner_texts()] == ["1", "3"]
    page.locator("#dt-necessity").fill("")  # ล้างช่อง = เครื่องนี้ไม่แสดง
    page.locator("#dt-duration").click()
    page.wait_for_selector(saved)
    page.wait_for_timeout(300)
    assert blocks.count() == 1
    page.locator("#dt-duration").press_sequentially("3 วัน")
    page.locator("[data-left='form']").click()
    page.locator("#details").select_option("all")  # ตัวอย่างโหลดแผ่นใหม่ ข้อความที่พิมพ์ต้องยังอยู่
    page.wait_for_selector(".doc-preview[aria-busy='false']")
    page.wait_for_selector("[data-live-head]:not(.is-saving)")
    assert blocks.count() == 3 and "3 วัน" in sheets.first.inner_text() + sheets.last.inner_text()
    assert page.input_value("#dt-duration") == "3 วัน"
    with app.app_context():
        rows = sorted(str(db.session.get(Repair, i).case_report) for i in two["jobs"])
    assert sum("เหตุผลเครื่องสาม" in r for r in rows) == 1 and sum("3 วัน" in r for r in rows) == 1
    assert not page.errors, (page.errors, page.missing)


def test_e2e17_attach_photos_per_device_in_summary(app, page, two):
    _login(page)
    page.goto("/repairs/summary?status=all&date_from=2000-01-01")
    page.wait_for_load_state("networkidle")
    page.locator("[data-left='details']").click()
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    page.set_input_files("#dt-files", files=[{"name": f"{n}.png", "mimeType": "image/png", "buffer": _png()} for n in range(2)])
    page.wait_for_selector("[data-live-head]:not(.is-saving)")
    page.set_input_files("#dt-files", files=[{"name": "clip.mp4", "mimeType": "video/mp4", "buffer": b"x"}])  # วิดีโอ: ไม่ส่ง แจ้งข้อความ
    page.wait_for_selector("[data-detail-status].text-danger:has-text('เฉพาะรูปภาพ')")
    page.set_input_files("#dt-files", files=[{"name": "clip.mp4", "mimeType": "video/mp4", "buffer": b"x"},
                                             {"name": "4.png", "mimeType": "image/png", "buffer": _png()}])  # ปนกัน: รูปขึ้น และยังแจ้งเรื่องวิดีโอ
    page.wait_for_selector("[data-live-head]:not(.is-saving)")
    page.wait_for_selector("[data-detail-status].text-danger:has-text('เฉพาะรูปภาพ')")
    page.set_input_files("#dt-files", files=[{"name": "5.png", "mimeType": "image/png", "buffer": _png()}])
    page.locator("[data-detail-step='1']").click()  # ไปเครื่องถัดไประหว่างอัปโหลด → เครื่องแรกต้องขึ้นครบ
    page.wait_for_selector("[data-live-head]:not(.is-saving)")
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    shots = page.locator(".doc-sheet-page .case-shots img")
    assert shots.count() == 4 and page.locator(".doc-sheet-page .case-block").count() == 1
    page.locator("[data-detail-step='-1']").click()
    page.wait_for_selector("[data-shot-id]")
    page.locator("[data-shot-id]").first.click()  # เอาออกจากเอกสาร
    page.wait_for_selector("[data-detail-status]:has-text('บันทึกแล้ว')")
    assert shots.count() == 3 and page.locator("[data-shot-id]").count() == 4
    page.reload()
    page.wait_for_load_state("networkidle")
    assert shots.count() == 3 and all(shots.evaluate_all("els => els.map(e => e.naturalWidth > 0)"))
    page.locator("[data-left='details']").click()
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    for on in (False, True):  # ติ๊กแนบ / ไม่แนบรูปของเครื่องนี้ · ไม่มีรูปและไม่ได้พิมพ์ = ไม่แสดงเครื่อง
        page.locator("[data-detail-show='photos']").set_checked(on)
        page.wait_for_selector("[data-live-head]:not(.is-saving)")
        assert (shots.count(), page.locator(".doc-sheet-page .case-block").count()) == ((3, 1) if on else (0, 0))
    assert not page.errors, (page.errors, page.missing)


def test_e2e18_untick_to_hide_heading_or_device(app, page, two):
    _login(page)
    page.goto("/repairs/summary?status=all&date_from=2000-01-01&details=all")
    page.wait_for_load_state("networkidle")
    page.locator("[data-left='details']").click()
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    saved = "[data-live-head]:not(.is-saving)"
    blocks = page.locator(".doc-sheet-page .case-block")
    names = page.locator(".doc-sheet-page .case-block th:has-text('Customer Name')")
    assert blocks.count() == 3 and names.count() == 3
    page.locator("[data-detail-show='customer_name']").uncheck()
    page.locator("[data-detail-show='device']").uncheck()
    page.wait_for_selector(saved)
    assert names.count() == 2 and blocks.count() == 3
    page.locator("#dt-show-all").uncheck()
    page.wait_for_selector(saved)
    assert blocks.count() == 2
    page.reload()
    page.wait_for_load_state("networkidle")
    assert blocks.count() == 2
    page.locator("[data-left='details']").click()
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    page.locator("#dt-show-all").check()
    page.locator("[data-detail-show='customer_name']").check()
    page.wait_for_selector(saved)
    assert blocks.count() == 3 and names.count() == 3 and not page.is_checked("[data-detail-show='device']")
    assert "1" in blocks.first.locator(".case-head").inner_text()  # กลับมาอยู่ลำดับเดิม
    page.locator("[data-detail-pick]").scroll_into_view_if_needed()
    if os.environ.get("SHOT"):
        page.screenshot(path=os.environ["SHOT"])
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-19 ล้างข้อความแล้วเปลี่ยนเครื่องทันที → เครื่องเดิมหายจากตัวอย่าง (ตรงกับ PDF)
def test_e2e19_clear_text_then_next_device(page, two):
    _login(page)
    page.goto("/repairs/summary?status=all&date_from=2000-01-01")
    page.wait_for_load_state("networkidle")
    page.locator("[data-left='details']").click()
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    blocks = page.locator(".doc-sheet-page .case-block")
    page.fill("#dt-necessity", "พิมพ์ผิดเครื่อง")
    page.locator("#dt-duration").click()
    page.wait_for_selector("[data-detail-status]:has-text('บันทึกแล้ว')")
    assert blocks.count() == 1
    page.fill("#dt-necessity", "")
    page.locator("[data-detail-step='1']").click()
    page.wait_for_selector("[data-detail-fields]:not([disabled])")
    page.wait_for_selector("[data-live-head]:not(.is-saving)")
    assert blocks.count() == 0
    page.reload()
    page.wait_for_load_state("networkidle")
    assert blocks.count() == 0
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-20 ปิดหลายงานในหน้าต่าง + รายการซ่อม → ระบุรายการทีหลัง → ลบหลายงาน
def test_e2e20_bulk_close_fill_items_and_delete(app, page, two):
    from sqlalchemy import select

    from app.modules.master_data import services as master
    from app.modules.repairs.models import RepairItem
    from app.modules.wages import services as wages
    j1, j2, j3 = two["jobs"]
    with app.app_context():
        closer = master.create_named("closer", "ช่างอี").id
        wages.save_rates({(two["screen"], closer): "500"}, two["user"])
    _login(page)

    def jobs(*ids):
        with app.app_context():
            return [(r.is_closed, r.is_active, db.session.scalar(select(db.func.count(RepairItem.id)).where(RepairItem.repair_id == r.id)))
                    for r in (db.session.get(Repair, i) for i in ids)]

    def until(ids, want):
        for _ in range(50):
            if jobs(*ids) == want:
                break
            page.wait_for_timeout(200)
        assert jobs(*ids) == want
        page.wait_for_load_state("networkidle")

    def close(rid, fault):
        page.goto("/repairs")
        page.locator(f"input.bulk-check[value='{rid}']").check()
        page.locator("[data-bs-target='#bulk-close-modal']").click()
        page.select_option("#bulk-close-modal select[name=closer_id]", str(closer))
        if fault:
            page.locator(f"#bulk-close-modal input[name=fault_ids][value='{two['screen']}']").check()
        page.wait_for_selector("#bulk-close-modal.show")
        page.locator("#bulk-close-modal input[name=note]").press("Enter")  # Enter = ยืนยันของหน้าต่างนี้ ไม่ใช่ปุ่มอื่น
    close(j1, True)
    until([j1, j2, j3], [(True, True, 1), (False, True, 0), (False, True, 0)])
    close(j2, False)
    until([j2], [(True, True, 0)])
    page.goto(f"/wages/{closer}")  # งานที่ลืมระบุรายการ → ระบุจากหน้ารายได้ช่าง
    page.locator(f"input.bulk-check[value='{j2}']").check()
    page.locator("[data-bs-target='#wage-fill-modal']").click()
    page.locator(f"#wage-fill-modal input[value='{two['screen']}']").check()
    page.locator("#wage-fill-modal button[type=submit]").click()
    until([j2], [(True, True, 1)])
    assert "1,000" in page.locator(".wage-big").inner_text()
    page.goto("/repairs")
    page.locator(f"input.bulk-check[value='{j3}']").check()
    page.locator("form#bulk-close [data-bs-target*='delete']").click()
    page.locator(".modal.show button.btn-danger").click()
    until([j3], [(False, False, 0)])
    assert page.locator(f"a[href='/repairs/{j3}']").count() == 0
    assert not page.errors, (page.errors, page.missing)


# ---------------------------------------------------------------- E2E-21 ติ๊กหลายงาน → ส่งต่อร้านอื่น (เลือก / เพิ่มชื่อปลายทาง)
def test_e2e21_bulk_forward_to_partner(app, page, two):
    j1, j2, j3 = two["jobs"]
    _login(page)

    def open_modal(jid):
        page.goto("/repairs")
        page.locator(f"input.bulk-check[value='{jid}']").check()
        page.locator("[data-bs-target='#bulk-status-modal']").click()
        page.wait_for_selector("#bulk-status-modal.show")
        assert not page.locator("[data-forward-box]").is_visible()
        page.select_option("select[name=to_status_id]", page.locator("option[data-forward]").get_attribute("value"))
        assert page.locator("[data-forward-box]").is_visible() and confirm.is_disabled()

    confirm = page.locator("button[formaction*='bulk-status']")
    open_modal(j1)  # ยังไม่มีรายชื่อ → เปิดช่องพิมพ์ชื่อให้เลย
    page.fill("[data-forward-new]", "ช่าง นอก")
    assert confirm.is_enabled()
    confirm.click()
    page.wait_for_selector("text=ส่งต่อแล้ว 1 เครื่อง")
    open_modal(j2)  # ชื่อที่เคยส่งอยู่ในรายการให้เลือก
    assert not page.locator("[data-forward-new]").is_visible()
    page.select_option("[data-forward-pick]", "ช่าง นอก")
    confirm.click()
    page.wait_for_selector("text=ส่งต่อแล้ว 1 เครื่อง")
    assert page.locator("input.bulk-check").count() == 1  # เหลือเฉพาะเครื่องที่อยู่กับเรา
    with app.app_context():
        assert [db.session.get(Repair, i).partner_name for i in (j1, j2, j3)] == ["ช่าง นอก", "ช่าง นอก", None]


# ---------------------------------------------------------------- E2E-22 เมนู Export: เลือกรายเครื่องเอง
def test_e2e22_pick_devices_for_export(app, page, two):
    j1, j2, j3 = two["jobs"]
    with app.app_context():
        imei = {i: db.session.get(Repair, i).device.imei1 for i in two["jobs"]}
    _login(page)
    page.goto("/repairs/summary")
    page.locator("[data-bs-target='#device-picker']").click()
    page.locator(f"#pick-{j1}").check()
    page.fill("#device-picker [name=q]", imei[j3])  # ค้นหาเครื่องอื่นต่อ ที่ติ๊กไว้ไม่หาย
    page.wait_for_selector(f"#pick-{j1}", state="detached")
    page.locator(f"#pick-{j3}").check()
    assert page.locator("[data-pick-count]").inner_text() == "2"
    page.locator("[data-pick-only]").click()
    page.wait_for_selector(f"#pick-{j1}")
    assert page.locator("[data-pick]:checked").count() == 2
    page.locator("[data-pick-apply]").click()
    page.wait_for_selector(f".doc-sheet-page >> text={imei[j3]}")
    assert page.locator(".doc-sheet-page", has_text=imei[j1]).count() and not page.locator(".doc-sheet-page", has_text=imei[j2]).count()
    assert f"picks={j1}.{j3}" in page.url and f"picks={j1}.{j3}" in page.locator("a[href*='summary.xlsx']").get_attribute("href")
    page.locator(f"[data-pick-remove='{j1}']").click()
    page.wait_for_selector(f"[data-pick-remove='{j1}']", state="detached")
    page.locator("[data-pick-clear]").click()
    page.wait_for_selector("#batch_id")
    assert page.locator("#date_from").input_value()  # เงื่อนไขเดิมกลับมา

    page.goto("/repairs/intake-report")  # เอกสารนี้ 1 บริษัท
    page.locator("[data-bs-target='#device-picker']").click()
    page.locator(f"#pick-{j1}").check()
    page.locator(f"#pick-{j3}").click()
    assert page.locator("[data-pick-error]").is_visible() and not page.locator(f"#pick-{j3}").is_checked()
    page.locator("[data-pick-apply]").click()
    page.wait_for_url(f"**picks={j1}")
    assert page.locator("[name=ids]:checked").count() == 1

    page.goto("/repairs/box-labels")
    page.locator("[data-bs-target='#device-picker']").click()
    page.wait_for_selector(f"#pick-{j1}")
    page.locator("[data-pick-page]").check()
    page.locator("[data-pick-apply]").click()
    page.wait_for_url("**picks=*")
    assert page.locator(".bulk-check:checked").count() == 3 and page.locator("[data-bulk-submit]").is_enabled()


# ---------------------------------------------------------------- E2E-23 เครื่องที่คีย์ทีละเครื่อง → ย้ายเข้าล็อต
def test_e2e23_move_single_devices_into_a_lot(app, page, two):
    from app.modules.repairs import import_lots, sheet_import
    j1, j2, j3 = two["jobs"]
    with app.app_context():
        r = sheet_import.run("ลำดับ,รุ่น,ความจุ,สี,SN,IMEI,อาการ,ORI/NON\n1,15 Plus,128GB,Pink,SNE2E00023,,จอเสีย,NON",
                             two["a"], None, None, two["user"])
        import_lots.tag(r.batch_code, "", "ล็อต 70")
        batch = db.session.get(Repair, r.created[0][0]).import_batch_id
    _login(page)
    page.goto("/repairs/new")  # เลือกบริษัทอื่น → ล็อตของบริษัท A เลือกไม่ได้ · เลือกล็อตก่อน = เติมบริษัทให้
    page.select_option("#join_batch", str(batch))
    assert page.locator("#customer_id").input_value() == str(two["a"])
    page.select_option("#customer_id", str(two["b"]))
    assert page.locator("#join_batch").input_value() == ""
    assert page.locator(f"#join_batch option[value='{batch}']").is_disabled()

    page.goto("/repairs")
    for i in (j1, j2):
        page.locator(f".bulk-check[value='{i}']").check()
    page.locator("[data-bs-target='#bulk-lot-modal']").click()
    page.select_option("#bulk-lot-modal-lot", str(batch))
    page.locator("#bulk-lot-modal [type=submit]").click()
    page.wait_for_selector(".alert-success, .toast")
    with app.app_context():
        assert {db.session.get(Repair, i).import_batch_id for i in (j1, j2)} == {batch}
    page.goto(f"/repairs/{j1}")
    page.locator("[data-bs-target='#panel-lot']").click()
    page.wait_for_selector("#panel-lot.show")
    page.select_option("#join_batch", "0")
    page.locator("#panel-lot [type=submit]").click()
    page.wait_for_load_state("networkidle")
    with app.app_context():
        assert db.session.get(Repair, j1).import_batch_id is None
