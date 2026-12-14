"""หลายภาษา: ตัวสลับภาษา, คำแปลในหน้า, การแปลข้อความที่มีค่าแทรก และความครบของคำแปล"""
import json
import re
from pathlib import Path

from app.core.i18n import CATALOG_PATH, translate
from tests.conftest import login

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "app" / "templates"
JS = ROOT / "app" / "static" / "js"
CATALOG = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
PH = re.compile(r"\{\w+\}")


def test_set_language_cookie_and_safe_redirect(client):
    r = client.get("/lang/en?next=/login")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")
    assert "lang=en" in r.headers.get("Set-Cookie", "")
    # ไม่ redirect ออกนอกเว็บ และไม่รับภาษาที่ไม่รู้จัก
    r = client.get("/lang/en?next=//evil.example")
    assert "evil" not in r.headers["Location"]
    r = client.get("/lang/xx?next=/login")
    assert "lang=" not in r.headers.get("Set-Cookie", "")


def test_login_page_in_three_languages(client):
    assert "เข้าสู่ระบบ" in client.get("/login").get_data(as_text=True)
    client.get("/lang/en")
    html = client.get("/login").get_data(as_text=True)
    assert 'lang="en"' in html and "Sign in" in html and "เข้าสู่ระบบ" not in html
    client.get("/lang/zh")
    html = client.get("/login").get_data(as_text=True)
    assert 'lang="zh"' in html and "登录" in html


def test_pages_render_in_english(client, super_admin):
    login(client, "root")
    client.get("/lang/en")
    html = client.get("/").get_data(as_text=True)
    assert "Repair overview" in html and "ADMINISTRATION" in html
    html = client.get("/repairs/import").get_data(as_text=True)
    assert "Check data" in html


def test_i18n_js_catalog(client):
    client.get("/lang/zh")
    body = client.get("/i18n.js").get_data(as_text=True)
    assert 'window.I18N_LANG="zh"' in body and "搜索中…" in body
    client.get("/lang/th")
    assert "window.I18N={}" in client.get("/i18n.js").get_data(as_text=True)


def test_translate_patterns_and_fallback():
    assert translate("รับเครื่องแล้ว เลขที่งาน {repair_code}", "en", repair_code="R-1") == \
        "Device received, job no. R-1"
    # ข้อความที่ประกอบค่าแล้วจาก service ก็แปลได้
    assert translate("IMEI ต้องมี 15 หลัก (กรอกมา 9 หลัก)", "zh") == "IMEI 必须为 15 位（已输入 9 位）"
    assert translate("  บันทึก  ", "en") == "  Save  "
    assert translate("ข้อความที่ไม่มีคำแปล", "en") == "ข้อความที่ไม่มีคำแปล"
    assert translate("บันทึก", "th") == "บันทึก"


def test_catalog_entries_complete_and_placeholders_match():
    for key, entry in CATALOG.items():
        assert entry.get("en") and entry.get("zh"), key
        want = sorted(PH.findall(key))
        assert sorted(PH.findall(entry["en"])) == want, key
        assert sorted(PH.findall(entry["zh"])) == want, key


def test_every_template_and_js_string_is_translated():
    tpl = re.compile(r"""_\(\s*(['"])(.*?)(?<!\\)\1""", re.S)
    js = re.compile(r"""\bt\(\s*(['"])(.*?)(?<!\\)\1""", re.S)
    thai = re.compile("[ก-ฺเ-๛]")  # ไม่นับสัญลักษณ์ ฿ (U+0E3F)
    missing = []
    for path in TEMPLATES.rglob("*.html"):
        for m in tpl.finditer(path.read_text(encoding="utf-8")):
            s = m.group(2).replace("\\'", "'").replace('\\"', '"').strip()
            if thai.search(s) and s not in CATALOG:
                missing.append(f"{path.name}: {s}")
    for path in JS.glob("*.js"):
        for m in js.finditer(path.read_text(encoding="utf-8")):
            s = m.group(2).strip()
            if thai.search(s) and s not in CATALOG:
                missing.append(f"{path.name}: {s}")
    assert not missing, "\n".join(missing)
