"""E2E — เปิดเบราว์เซอร์จริง (Playwright + Edge/Chrome ที่ติดตั้งในเครื่อง) กับเซิร์ฟเวอร์จริงบนพอร์ตว่าง

รัน: pytest -m e2e            (ซ่อนหน้าต่าง)
     E2E_HEADED=1 pytest -m e2e  (เห็นหน้าต่างเบราว์เซอร์)
ไม่มี playwright / ไม่มีเบราว์เซอร์ → ข้ามทั้งชุด
"""
from __future__ import annotations

import os

import pytest

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="session")
def browser():
    with sync_api.sync_playwright() as pw:
        last = None
        for channel in ("msedge", "chrome", None):
            try:
                b = pw.chromium.launch(channel=channel, headless=not os.getenv("E2E_HEADED"))
                break
            except Exception as e:  # noqa: BLE001 — ลองเบราว์เซอร์ถัดไป
                last = e
        else:
            pytest.skip(f"ไม่พบเบราว์เซอร์สำหรับ E2E: {last}")
        yield b
        b.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call":
        item.e2e_failed = rep.failed


@pytest.fixture
def page(request, browser, live_server):
    ctx = browser.new_context(base_url=live_server, locale="th-TH", viewport={"width": 1366, "height": 900})
    p = ctx.new_page()
    p.set_default_timeout(15000)
    p.errors = []  # error ใน console / JS / CSP ระหว่างเทสต์
    p.on("console", lambda m: p.errors.append(m.text) if m.type == "error" else None)
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("dialog", lambda d: d.accept())  # กล่องยืนยัน (confirm) กดตกลงเสมอ
    p.missing = []  # ไฟล์ที่เบราว์เซอร์โหลดไม่เจอ (404) / server error
    p.on("response", lambda r: p.missing.append(f"{r.status} {r.url}") if r.status == 404 or r.status >= 500 else None)
    yield p
    out = os.getenv("E2E_ARTIFACTS")  # เก็บภาพหน้าจอ + HTML ของเทสต์ที่ไม่ผ่าน
    if out and getattr(request.node, "e2e_failed", False):
        os.makedirs(out, exist_ok=True)
        base = os.path.join(out, request.node.name)
        p.screenshot(path=base + ".png", full_page=True)
        with open(base + ".html", "w", encoding="utf-8") as fh:
            fh.write(f"<!-- {p.url} | {p.missing} -->\n" + p.content())
    ctx.close()
