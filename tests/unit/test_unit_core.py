"""UNIT — ฟังก์ชันล้วนของระบบ (ไม่ใช้ฐานข้อมูล / เซิร์ฟเวอร์)

แต่ละเทสต์ตรวจฟังก์ชันเดียว ด้วยค่าปกติ ค่าขอบ และค่าที่ผิด
"""
from __future__ import annotations

import io
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.core import normalize as nz
from app.core import timeutil as tu
from app.core.exceptions import ValidationError


# ---------------------------------------------------------------- normalize
@pytest.mark.parametrize("raw, want", [
    ("081-234-5678", "0812345678"), ("+66 81 234 5678", "0812345678"), ("66812345678", "0812345678"),
    ("02 123 4567", "021234567"), ("+66 2 123 4567", "021234567"), ("", None), (None, None), ("abc", None),
])
def test_u01_normalize_phone(raw, want):
    assert nz.normalize_phone(raw) == want


@pytest.mark.parametrize("phone, ok", [
    ("0812345678", True), ("021234567", True), ("14155552671", True),
    ("081234567890", False), ("12345", False), (None, False), ("", False),
])
def test_u02_valid_phone(phone, ok):
    assert nz.is_valid_phone(phone) is ok


def test_u03_imei_rules():
    assert nz.imei_problem(None) is None
    assert nz.imei_problem("490154203237518") is None
    assert "15 หลัก" in nz.imei_problem("4901542032375")
    assert "checksum" in nz.imei_problem("490154203237519")
    assert nz.normalize_imei(" 49-015420-323751-8 ") == "490154203237518"
    assert nz.normalize_imei("--") is None


def test_u04_serial_ref_tax():
    assert nz.normalize_serial(" f2l-xk1 23 ") == "F2LXK123"
    assert nz.normalize_serial("  ") is None
    assert nz.normalize_ref("cne-002 0581") == "CNE0020581"
    assert nz.normalize_tax_id("0-1055-36092-64-1") == "0105536092641"
    assert nz.thai_tax_id_ok("0105536092641")
    assert not nz.thai_tax_id_ok("0105536092642")      # เลขท้ายผิด
    assert not nz.thai_tax_id_ok("010553609264")       # 12 หลัก
    assert not nz.thai_tax_id_ok("01055360926a1")


# ---------------------------------------------------------------- เวลา / ปี พ.ศ.
def test_u05_thai_dates():
    assert tu.format_thai_date(None) == "-"
    assert tu.format_thai_date(date(2026, 1, 5)) == "05/01/2569"
    # 18:00 UTC = 01:00 ของวันถัดไปเวลาไทย
    assert tu.format_thai_date(datetime(2026, 12, 20, 18, 0)) == "21/12/2569"
    assert tu.format_thai_datetime(datetime(2026, 12, 20, 18, 5, 9)) == "21/12/2569 01:05"
    assert tu.format_thai_datetime(datetime(2026, 12, 20, 18, 5, 9), seconds=True) == "21/12/2569 01:05:09"
    assert tu.utcnow().tzinfo is None


@pytest.mark.parametrize("text, want", [
    ("21/12/2569", date(2026, 12, 21)), ("21/12/2026", date(2026, 12, 21)), ("2026-12-21", date(2026, 12, 21)),
    ("", None), ("   ", None), (None, None),
])
def test_u06_parse_thai_date(text, want):
    assert tu.parse_thai_date(text) == want


@pytest.mark.parametrize("bad", ["31/02/2569", "21-13-2026", "abc", "1/2"])
def test_u07_parse_thai_date_rejects(bad):
    with pytest.raises(ValueError):
        tu.parse_thai_date(bad)


# ---------------------------------------------------------------- รหัสผ่าน
def test_u08_password_policy(bare_app):
    from app.core.passwords import validate_password_policy as check
    for bad, user in (("ab1", None), ("abcd", None), ("1234", None), ("root12", "root"), ("a1" * 65, None)):
        with pytest.raises(ValidationError):
            check(bad, username=user)
    check("abc1")
    check("Passw0rd", username="staff")


def test_u09_password_hash_roundtrip(bare_app):
    from app.core.passwords import hash_password, needs_rehash, verify_password
    h = hash_password("Secr3t-pass")
    assert h.startswith("$argon2id$") and "Secr3t-pass" not in h
    assert verify_password(h, "Secr3t-pass")
    assert not verify_password(h, "secr3t-pass")
    assert not verify_password("not-a-hash", "x")
    assert needs_rehash("not-a-hash")
    assert not needs_rehash(h)
    assert hash_password("same1") != hash_password("same1")  # มี salt ทุกครั้ง


# ---------------------------------------------------------------- อ่านไฟล์ตาราง (นำเข้า)
def test_u10_file_kind():
    from app.modules.repairs.import_files import kind
    assert kind("lot.PDF") == "pdf"
    assert kind("renamed.csv", b"%PDF-1.7") == "pdf"   # ดูเนื้อไฟล์ก่อนนามสกุล
    for name in ("a.csv", "a.tsv", "a.txt", "a.xlsx", "a.xls"):
        assert kind(name) == "table"
    for bad in ("virus.exe", "noext", None):
        with pytest.raises(ValidationError):
            kind(bad)


def test_u11_cell_to_text():
    from app.modules.repairs.import_files import _cell
    assert _cell(None) == ""
    assert _cell(True) == "TRUE"
    assert _cell(354564000000000.0) == "354564000000000"   # เลข IMEI ใน Excel ไม่เป็น 3.5E+14
    assert _cell(1.5) == "1.5"
    assert _cell(datetime(2026, 11, 14, 10, 30)) == "14/11/2026"
    assert _cell(date(2026, 11, 14)) == "14/11/2026"
    assert _cell("  a\tb   c ") == "a b c"


def test_u12_table_text_csv_and_encodings():
    from app.modules.repairs.import_files import table_text
    assert table_text("a.csv", "\ufeffรุ่น,อาการ\niPhone 13,จอแตก\n".encode("utf-8")) == "รุ่น\tอาการ\niPhone 13\tจอแตก"
    assert table_text("a.csv", "รุ่น,อาการ\n".encode("cp874")) == "รุ่น\tอาการ"   # ไฟล์ Excel ไทยแบบเก่า
    assert table_text("a.tsv", b"a\tb,c\n") == "a\tb,c"                          # คั่นด้วย Tab
    assert table_text("a.csv", b"x,y,,\n\n\n") == "x\ty"                          # ตัดช่อง/แถวว่างท้าย


@pytest.mark.parametrize("name, data, msg", [
    ("a.csv", b"", "เลือกไฟล์"),
    ("a.csv", b"x" * (5 * 1024 * 1024 + 1), "5 MB"),
    ("a.xlsx", b"not excel", "Excel"),
    ("a.csv", b"\n\n", "ไม่มีข้อมูล"),
])
def test_u13_table_text_rejects(name, data, msg):
    from app.modules.repairs.import_files import table_text
    with pytest.raises(ValidationError, match=msg):
        table_text(name, data)


def test_u14_table_text_real_xlsx_keeps_long_numbers():
    from openpyxl import Workbook

    from app.modules.repairs.import_files import table_text
    wb = Workbook()
    wb.active.append(["รุ่น", "IMEI", "วันที่"])
    wb.active.append(["iPhone 13", 490154203237518, datetime(2026, 11, 14)])
    buf = io.BytesIO()
    wb.save(buf)
    assert table_text("lot.xlsx", buf.getvalue()) == "รุ่น\tIMEI\tวันที่\niPhone 13\t490154203237518\t14/11/2026"


# ---------------------------------------------------------------- แยกช่องจากชีต
@pytest.mark.parametrize("text, want", [
    ("14/11/69", date(2026, 11, 14)), ("14/11/2569", date(2026, 11, 14)), ("14-11-2026", date(2026, 11, 14)),
    ("14.11.2569", date(2026, 11, 14)), ("2026-11-14", date(2026, 11, 14)), ("2026-11-14 10:30", date(2026, 11, 14)),
    ("14/11/2026 09:15:00", date(2026, 11, 14)), ("", None),
])
def test_u15_sheet_parse_date(text, want):
    from app.modules.repairs.sheet_import import parse_date
    assert parse_date(text) == want


@pytest.mark.parametrize("bad", ["abc", "14/11", "32/11/2569", "14/13/69"])
def test_u16_sheet_parse_date_rejects(bad):
    from app.modules.repairs.sheet_import import parse_date
    with pytest.raises(ValueError):
        parse_date(bad)


def test_u17_sheet_value_cleanup():
    from app.modules.repairs.sheet_import import _capacity, _cells, _col_letter, _color, _unwrap, text_sig
    assert [_capacity(x) for x in ("128 gb", "256G", "1tb", "1 T", "ไม่ระบุ", "")] == \
        ["128GB", "256GB", "1TB", "1TB", "ไม่ระบุ", ""]
    assert _color("black") == "Black" and _color(" rose   gold ") == "Rose Gold" and _color("ดำ") == "ดำ"
    assert [_col_letter(i) for i in (0, 25, 26, 51, 701, 702)] == ["A", "Z", "AA", "AZ", "ZZ", "AAA"]
    assert _unwrap(' ="356789012345672" ') == "356789012345672" and _unwrap("abc") == "abc"
    assert _cells("a,b\r\n\r\nc,d") == [["a", "b"], ["c", "d"]]
    assert _cells("a\tb,c") == [["a", "b,c"]]
    assert _cells("   \n") == []
    assert text_sig("a\r\nb\n") == text_sig("a\nb") != text_sig("a\nc")


# ---------------------------------------------------------------- OCR สติกเกอร์
def _luhn_fix(first14: str) -> str:
    from app.core.normalize import luhn_ok
    return next(first14 + d for d in "0123456789" if luhn_ok(first14 + d))


def test_u18_ocr_parse_sticker():
    from app.services.ocr import parse
    imei2 = _luhn_fix("35678901234567")
    text = ("iPhone 15 Pro Max 256GB Natural Titanium\nMU163TH/A\nSN: F2LXK1234ABC\n"
            f"IMEI 490154203237518\nIMEI2 {imei2[:2]} {imei2[2:8]} {imei2[8:]}\nBattery 87%")
    d = parse(text, [(1, "iPhone 15"), (2, "iPhone 15 Pro Max")])
    assert (d.imei1, d.imei2) == ("490154203237518", imei2) and not d.imei_unsure
    assert d.model_number == "MU163TH/A" and d.serial_number == "F2LXK1234ABC"
    assert d.capacity == "256GB" and d.battery_health == "87" and d.color == "Natural Titanium"
    assert (d.model_id, d.model_name) == (2, "iPhone 15 Pro Max")   # ชื่อยาวสุดชนะ


def test_u19_ocr_fixes_lookalike_letters_and_flags_unsure():
    from app.services.ocr import parse
    assert parse("IMEI 49015420323751B").imei1 == "490154203237518"     # B → 8
    bad = parse("IMEI 111111111111111")                                  # ไม่ผ่าน Luhn และแก้ไม่ได้แบบเดียว
    assert bad.imei1 and (bad.imei_unsure or len(bad.imei1) == 15)
    assert parse("battery 12%").battery_health is None                   # ค่านอกช่วง 40–100 ไม่ใช้
    assert parse("no data here").imei1 is None


# ---------------------------------------------------------------- เงิน / เอกสาร
@pytest.mark.parametrize("amount, want", [
    ("0", "ศูนย์บาทถ้วน"), ("1", "หนึ่งบาทถ้วน"), ("11", "สิบเอ็ดบาทถ้วน"), ("21", "ยี่สิบเอ็ดบาทถ้วน"),
    ("101", "หนึ่งร้อยเอ็ดบาทถ้วน"), ("1250.50", "หนึ่งพันสองร้อยห้าสิบบาทห้าสิบสตางค์"),
    ("0.25", "ยี่สิบห้าสตางค์"), ("1000000", "หนึ่งล้านบาทถ้วน"), ("21000000", "ยี่สิบเอ็ดล้านบาทถ้วน"),
    ("1000001", "หนึ่งล้านเอ็ดบาทถ้วน"), ("-5", "ลบห้าบาทถ้วน"), ("10.005", "สิบบาทหนึ่งสตางค์"),
])
def test_u20_baht_text(amount, want):
    from app.modules.repairs.summary import baht_text
    assert baht_text(Decimal(amount)) == want


def test_u21_summary_helpers():
    from app.modules.repairs.summary import _money, default_doc_no
    assert default_doc_no(date(2026, 12, 21)) == "RS691221"
    assert _money(None) == "-" and _money(Decimal("1234.5")) == "1,234.50"


@pytest.mark.parametrize("raw, want", [
    ("=1+1", "'=1+1"), ("+cmd", "'+cmd"), ("@SUM(A1)", "'@SUM(A1)"), ("-x", "'-x"), ("\t=x", "'\t=x"),
    ("-5", "-5"), ("+66", "+66"), ("abc", "abc"), (None, ""), (12, "12"),
])
def test_u22_csv_formula_injection_guard(raw, want):
    from app.modules.repairs.export import _safe
    assert _safe(raw) == want


# ---------------------------------------------------------------- แปลภาษา
def test_u23_translate():
    from app.core.i18n import translate
    assert translate(None) == ""
    assert translate("เข้าสู่ระบบ", "th") == "เข้าสู่ระบบ"
    assert translate("เข้าสู่ระบบ", "en") == "Sign in" and translate("เข้าสู่ระบบ", "zh") == "登录"
    assert translate("  เข้าสู่ระบบ ", "en") == "  Sign in "                  # เว้นวรรคหน้า/หลังคงเดิม
    assert translate("Export {fmt} งานซ่อม {n} งาน", "en", fmt="CSV", n=3) == "Export CSV 3 repair jobs"
    assert translate("Export CSV งานซ่อม 3 งาน", "en") == "Export CSV 3 repair jobs"   # ข้อความที่ประกอบแล้ว
    assert translate("ข้อความที่ไม่มีในคลัง", "en") == "ข้อความที่ไม่มีในคลัง"
    assert translate("แถว {n}", "th", n=3) == "แถว 3"


# ---------------------------------------------------------------- สิทธิ์ / ไฟล์
def test_u24_staff_never_sees_prices():
    from app.core.permissions_catalog import DEFAULT_ROLES, STAFF, all_permission_keys
    keys = all_permission_keys()
    assert len(keys) == len(set(keys))
    staff = set(DEFAULT_ROLES[STAFF]["permissions"])
    assert ("repairs", "view_price") not in staff
    assert not {k for k in staff if k[0] in ("price_list", "roles", "users", "settings")}
    assert staff <= set(keys)


@pytest.mark.parametrize("key", ["../etc/passwd", "a/../../b", "/abs", "a//b", "", ".hidden", "a\\b", "a b", "x" * 600])
def test_u25_storage_key_rejects_traversal(key, tmp_path):
    from app.services.storage.local import LocalStorage
    with pytest.raises(ValueError):
        LocalStorage(str(tmp_path)).path_for(key)


def test_u26_storage_key_ok(tmp_path):
    from app.services.storage.local import LocalStorage
    s = LocalStorage(str(tmp_path))
    s.save("repairs/1/a.jpg", b"x", "image/jpeg")
    assert s.exists("repairs/1/a.jpg") and s.open("repairs/1/a.jpg") == b"x"
    s.delete("repairs/1/a.jpg")
    assert not s.exists("repairs/1/a.jpg")


@pytest.mark.parametrize("target, ok", [
    ("/repairs", True), ("/repairs?page=2", True), (None, False), ("", False), ("repairs", False),
    ("//evil.com", False), ("https://evil.com", False), ("/\\evil.com", False), ("/\t/evil.com", False),
    ("/\n/evil.com", False), ("javascript:alert(1)", False),
])
def test_u27_safe_redirect_target(target, ok):
    from app.core.security import safe_next
    assert (safe_next(target) is not None) is ok
