"""คำแปลครบทุกภาษา: ข้อความที่ระบบแจ้งผู้ใช้จาก Python (flash / error / คำเตือน / ประวัติ) ต้องมี en และ zh

test_i18n ตรวจข้อความใน template และ JS แล้ว ไฟล์นี้ตรวจฝั่ง Python ซึ่งแปลตอนแสดงผล
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from app.core.i18n import CATALOG_PATH, LANGS, translate
from tests.conftest import login

APP = Path(__file__).resolve().parent.parent / "app"
TH = re.compile("[ก-๙]")
CALLS = {"flash", "Warn", "Notice", "fail", "DataRequired", "Length", "Regexp", "EqualTo"}
SKIP_FILES = {"cli.py"}  # ใช้ในเครื่องผู้ดูแลเท่านั้น
SKIP_TEXT = ("SECRET_KEY", "STORAGE_BACKEND", "ตั้งค่า R2")  # ตั้งค่าเซิร์ฟเวอร์ผิด → ขึ้นใน log ตอนเปิดระบบ ผู้ใช้ไม่เห็น


def _text(node) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "7" for v in node.values)
    return None


def _messages():
    for path in sorted(APP.rglob("*.py")):
        if path.name in SKIP_FILES:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", "")
            args = list(node.args) if name in CALLS or name.endswith("Error") or name in {"NotFound", "PermissionDenied"} else []
            args += [k.value for k in node.keywords if k.arg in ("summary", "message")]
            for arg in args:
                text = _text(arg)
                if text and TH.search(text) and not text.startswith(SKIP_TEXT):
                    yield f"{path.relative_to(APP)}:{node.lineno}", text


@pytest.mark.parametrize("lang", [x for x in LANGS if x != "th"])
def test_python_messages_have_translations(lang):
    missing = [f"{where}: {text}" for where, text in _messages() if TH.search(translate(text, lang))]
    assert not missing, "\n".join(missing)


def test_catalog_has_every_language():
    data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    langs = [x for x in LANGS if x != "th"]
    assert not [k for k, v in data.items() if any(not (v.get(x) or "").strip() for x in langs)]


def test_select_options_follow_language(client, super_admin):
    login(client, "root")
    client.get("/lang/en")
    page = client.get("/users/new").get_data(as_text=True)
    assert translate("— เลือกบทบาท —", "en") in page and "เลือกบทบาท" not in page
    page = client.get("/master-data/statuses").get_data(as_text=True)
    assert "Always on" in page and "ใช้งานเสมอ" not in page


def test_composed_messages_and_price_history():
    """ข้อความที่ต่อหลายส่วน และประวัติราคาหลายรุ่นในบรรทัดเดียว"""
    for text in ("ปิดไม่ได้ 2 งาน: R6912-0001: งานถูกลบแล้ว · R6912-0002: ปิดงานอยู่แล้ว".split(": ", 1)[1].split(" · ")
                 + ["ลบผู้ใช้ somchai แล้ว (เก็บประวัติเดิมไว้) — สร้างผู้ใช้ชื่อ somchai ใหม่ได้",
                    "ตั้งรหัสผ่านใหม่ของ somchai แล้ว ผู้ใช้ต้องตั้งรหัสใหม่เมื่อเข้าสู่ระบบ",
                    "แนบรูป 2 รูป วิดีโอ 1 ไฟล์ (ตอนรับเครื่อง) R6912-0001",
                    "[Alpha] แก้ราคา เปลี่ยนหน้าจอ: iPhone 15 ว่าง→3,100, iPhone 14 2,000→ว่าง"]):
        for lang in ("en", "zh"):
            assert not TH.search(translate(text, lang)), translate(text, lang)
