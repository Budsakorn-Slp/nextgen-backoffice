"""หน้าโหลด: เปลี่ยนเมนู = หน้าขาวทั้งจอจนหน้าใหม่ครบ · กรองในหน้าเดิม = เฉพาะแถวข้อมูล · ไฟล์ static ใช้ cache"""
import re
from pathlib import Path

from tests.conftest import login

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_loading_screen_is_first_in_body(client, super_admin):
    login(client, "root")
    for url in ("/", "/repairs", "/master-data/shop"):
        page = client.get(url).get_data(as_text=True)
        head, body = page.split("</head>", 1)
        assert "js/boot.js" in head and body.count('id="page-loading"') == 1
        assert body.index('id="page-loading"') < body.index('class="app-layout"')  # ขึ้นก่อนเนื้อหา
        assert 'style="' not in page


def test_loading_rules():
    boot = (STATIC / "js" / "boot.js").read_text(encoding="utf-8")
    app = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    assert "MIN_SHOWN = 400" in boot and 'addEventListener("load", reveal)' in boot and "MAX_WAIT" in boot
    assert "ROWS_DELAY = 250" in app
    assert '[data-ld="page"] .page-loading { display: grid !important; background: #fff;' in css
    assert '[data-ld="same"] .app-main tbody td::after' in css


def test_static_cached_but_pages_never_after_login(client, super_admin):
    login(client, "root")
    r = client.get("/repairs")
    assert r.headers["Cache-Control"] == "no-store"
    url = re.search(r'href="(/static/css/app\.css\?v=\d+)"', r.get_data(as_text=True)).group(1)
    css = client.get(url)
    assert "immutable" in css.headers["Cache-Control"] and "Cookie" not in css.headers.get("Vary", "")


def test_static_files_cached_only_when_version_matches(client):
    page = client.get("/login").get_data(as_text=True)
    url = re.search(r'href="(/static/css/app\.css\?v=\d+)"', page).group(1)
    assert "immutable" in client.get(url).headers["Cache-Control"]
    assert "immutable" not in client.get("/static/css/app.css?v=1").headers.get("Cache-Control", "")
    fonts = re.findall(r'rel="preload" as="font"[^>]*href="([^"]+)"', page)
    assert len(fonts) == 6
    for font in fonts:
        r = client.get(font)
        assert r.status_code == 200 and "max-age=2592000" in r.headers["Cache-Control"]
