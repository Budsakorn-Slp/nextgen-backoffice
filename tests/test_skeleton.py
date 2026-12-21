"""Skeleton ตอนเปลี่ยนหน้า: โครงอยู่ในทุกหน้าที่มีเมนู (ซ่อนไว้) + boot.js โหลดใน <head> ก่อนเนื้อหา"""
from pathlib import Path

from tests.conftest import login

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_every_app_page_has_hidden_skeleton(client, super_admin):
    login(client, "root")
    for url in ("/", "/repairs", "/master-data/shop"):
        page = client.get(url).get_data(as_text=True)
        head, body = page.split("</head>", 1)
        assert "js/boot.js" in head and 'class="skel-host"' in body
        for kind in ("list", "dashboard", "detail", "form"):
            assert f"sk-kind-{kind}" in body
        main = body.index('<main class="app-main">')
        assert body[main:].split(">", 1)[1].lstrip().startswith('<div class="skel-host">')  # โครงอยู่บนสุดของเนื้อหา
        assert 'style="' not in page


def test_login_page_has_no_skeleton(client):
    page = client.get("/login").get_data(as_text=True)
    assert "skel-host" not in page


def test_timing_rules_in_scripts():
    boot = (STATIC / "js" / "boot.js").read_text(encoding="utf-8")
    app = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "MIN_SHOWN = 400" in boot and "SK_DELAY = 250" in app
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    assert "@keyframes sk-shimmer" in css and "prefers-reduced-motion" in css
