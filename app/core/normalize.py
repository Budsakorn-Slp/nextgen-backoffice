"""Normalize ข้อมูลก่อนเก็บ/ค้นหา (เบอร์โทร, IMEI, Serial)

ค่าที่ normalize แล้วใช้สำหรับค้นหาและตรวจซ้ำเท่านั้น — ค่าที่แสดงผลยังเก็บตามที่ผู้ใช้กรอก
"""
from __future__ import annotations

import re

_NON_DIGIT = re.compile(r"\D+")
_NON_ALNUM = re.compile(r"[^0-9A-Za-z]+")


def digits(value: str | None) -> str:
    return _NON_DIGIT.sub("", value or "")


def normalize_phone(value: str | None) -> str | None:
    """'093-698-1460', '+66 93 698 1460', '66936981460' → '0936981460'"""
    d = digits(value)
    if not d:
        return None
    if d.startswith("66") and len(d) in (10, 11):  # +66 ตามด้วยเบอร์ที่ตัด 0 หน้า
        d = "0" + d[2:]
    return d


def is_valid_phone(normalized: str | None) -> bool:
    """เบอร์ไทย: มือถือ 10 หลัก (0X...) หรือบ้าน 9 หลัก (02...) — เบอร์ต่างประเทศ 7-15 หลักไม่ขึ้นต้นด้วย 0"""
    if not normalized:
        return False
    if normalized.startswith("0"):
        return len(normalized) in (9, 10)
    return 7 <= len(normalized) <= 15


def luhn_ok(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def normalize_imei(value: str | None) -> str | None:
    d = digits(value)
    return d or None


def imei_problem(normalized: str | None) -> str | None:
    """คืนข้อความปัญหา (ภาษาไทย) หรือ None ถ้า IMEI ถูกต้อง"""
    if not normalized:
        return None
    if len(normalized) != 15:
        return f"IMEI ต้องมี 15 หลัก (กรอกมา {len(normalized)} หลัก)"
    if not luhn_ok(normalized):
        return "IMEI ไม่ผ่านการตรวจเลขท้าย (checksum) อาจพิมพ์ผิด"
    return None


def normalize_serial(value: str | None) -> str | None:
    s = _NON_ALNUM.sub("", value or "").upper()
    return s or None


def normalize_ref(value: str | None) -> str | None:
    """เลขอ้างอิงทั่วไป (เช่นเลขบนสติกเกอร์ CNE0020581)"""
    s = _NON_ALNUM.sub("", value or "").upper()
    return s or None


def normalize_tax_id(value: str | None) -> str | None:
    d = digits(value)
    return d or None


def thai_tax_id_ok(tax_id: str) -> bool:
    """เลขประจำตัวผู้เสียภาษี / บัตรประชาชน 13 หลัก + check digit"""
    if len(tax_id) != 13 or not tax_id.isdigit():
        return False
    total = sum(int(tax_id[i]) * (13 - i) for i in range(12))
    return (11 - total % 11) % 10 == int(tax_id[12])
