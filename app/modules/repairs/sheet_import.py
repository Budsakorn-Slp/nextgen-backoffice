"""รับเครื่องหลายเครื่องจากไฟล์ Excel / CSV หรือลิงก์ Google Sheet

ขั้นตอน
1. parse(): อ่านข้อความ → จับคู่รุ่น/ร้าน/วันที่ → ตรวจแต่ละแถว (ผิด = ข้าม, เตือน = นำเข้าได้)
2. ผู้ใช้ดูตัวอย่าง แล้วกดนำเข้า → run(): อ่านข้อความเดิมอีกครั้ง แล้วรับเครื่องทีละแถวผ่าน intake.run
   (แต่ละแถวบันทึก + audit แยกกัน แถวที่พังไม่ทำให้แถวอื่นหาย)
"""
from __future__ import annotations

import csv
import difflib
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import update

from app.core.exceptions import ServiceError
from app.core.normalize import imei_problem, normalize_imei, normalize_serial
from app.core import xlsx
from app.core.timeutil import format_thai_date, utcnow
from app.extensions import db
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as master
from app.modules.repairs import claims, intake, services, stock
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import ImportBatch, Repair, RepairNote
from app.modules.repairs.services import RepairData, parts_origin
from app.services.ocr import COLORS

MAX_ROWS = 300

# คอลัมน์ของเทมเพลต (ลำดับนี้ใช้เมื่อข้อมูลที่วางไม่มีหัวตาราง)
COLUMNS = [
    ("no", "ลำดับ", "1"),
    ("model", "รุ่น", "16 Pro Max"),
    ("capacity", "ความจุ", "256GB"),
    ("color", "สี", "Black Titanium"),
    ("sn", "SN", "ABCD1234EFGH"),
    ("imei", "IMEI", "356789012345672"),
    ("symptom", "อาการ", "จอเป็นเส้น"),
    ("grade", "ORI/NON", "NON"),
    ("shop", "ร้านซ่อม", "ส่งไป YB"),
    ("note", "หมายเหตุ", "ฝาหลังมีรอย"),  # คอลัมน์สุดท้าย (ไม่บังคับ) → หมายเหตุของงาน
]
# เทมเพลตเคลม = คอลัมน์เดิม + ข้อมูลงานครั้งก่อน (ไม่บังคับ) สำหรับเครื่องจากล็อตเก่าที่ไม่มีข้อมูลในระบบ
REPAIR, CLAIM = "repair", "claim"
MODES = (REPAIR, CLAIM)
CLAIM_COLUMNS = [
    ("old_lot", "ล็อตเดิม", "ล็อต 52"),
    ("old_date", "วันที่ซ่อมครั้งก่อน", "02-09-69"),
    ("old_symptom", "อาการครั้งก่อน", "เปลี่ยนจอ"),
]
_CLAIM_KEYS = {k for k, _, _ in CLAIM_COLUMNS}


def columns_for(mode: str) -> list[tuple[str, str, str]]:
    return COLUMNS + CLAIM_COLUMNS if mode == CLAIM else COLUMNS
# วันที่รับของทั้งล็อตอยู่แถวบนสุดของเทมเพลต (Lot | 6 | วันที่ | 07-12-69) — คอลัมน์ "วันที่" รายเครื่องยังใช้ได้ถ้ามีหัวตาราง
TEMPLATE_LOT = ["Lot", "1", "วันที่", "14-11-69"]
LOT_KEYS = {"lot", "lotno", "lot.", "lotno.", "ล็อต", "ล็อตที่", "เลขล็อต", "ล๊อต", "ล๊อตที่"}
LOT_DATE_KEYS = {"วันที่", "date", "วันที่ส่ง", "วันที่รับ", "วันที่ส่งซ่อม", "วันที่รับเครื่อง"}


def lot_key(cell: str) -> str:
    return re.sub(r"[\s:]", "", (cell or "").lower())


def _is_lot_row(row: list[str]) -> bool:
    """แถวเหนือหัวตารางแบบ "Lot | 6 | วันที่ | 07-12-69" (ชื่อ | ค่า)"""
    cells = [c for c in row if c]
    return bool(cells) and any(lot_key(c) in LOT_KEYS | LOT_DATE_KEYS for c in cells[::2])
_HEADERS = {
    "ลำดับ": "no", "no": "no", "#": "no", "ที่": "no", "no.": "no", "ลำดับที่": "no",
    "รุ่น": "model", "model": "model", "รุ่นเครื่อง": "model", "ชื่อรุ่น": "model",
    "ความจุ": "capacity", "capacity": "capacity", "storage": "capacity",
    "สี": "color", "color": "color", "colour": "color",
    "sn": "sn", "s/n": "sn", "serial": "sn", "serialnumber": "sn",
    "imei": "imei", "imei1": "imei", "imei2": "imei2", "imei/meid": "imei",
    "อาการ": "symptom", "อาการเสีย": "symptom", "symptom": "symptom", "อาการที่แจ้ง": "symptom", "problem": "symptom",
    "ori/non": "grade", "orinon": "grade", "ori": "grade",
    "ร้านซ่อม": "shop", "ร้าน": "shop", "shop": "shop", "ส่งซ่อม": "shop",
    "วันที่": "date", "วันที่รับ": "date", "date": "date", "วันที่รับเครื่อง": "date",
    "หมายเหตุ": "note", "note": "note", "notes": "note", "remark": "note", "remarks": "note",
    "comment": "note", "comments": "note", "หมายเหตุเพิ่มเติม": "note", "รายละเอียดเพิ่มเติม": "note",
    "ล็อตเดิม": "old_lot", "ล็อตก่อน": "old_lot", "ล็อตเก่า": "old_lot", "oldlot": "old_lot",
    "วันที่ซ่อมครั้งก่อน": "old_date", "วันที่ซ่อมก่อน": "old_date", "ซ่อมครั้งก่อน": "old_date",
    "อาการครั้งก่อน": "old_symptom", "อาการเดิม": "old_symptom", "ซ่อมอะไรไป": "old_symptom",
}
# หัวคอลัมน์ที่พบบ่อยแต่ระบบไม่ได้ใช้ → แจ้งเหตุผลให้ผู้นำเข้า
_COMPANY_HEADERS = {"บริษัท", "ลูกค้า", "company", "customer", "ชื่อบริษัท", "ชื่อลูกค้า"}
HEADER_SCAN = 5  # หาหัวตารางใน 5 บรรทัดแรก (ชีตมักมีชื่อล็อต / ชื่อเอกสารอยู่บนสุด)
_REQUIRED = (("model", "รุ่น"), ("symptom", "อาการ"))
_ZEROED_IMEI = re.compile(r"\d{9}0{6}")  # Excel ปัดเลข 15 หลักเป็น ...000000
_SCI = re.compile(r"\d[.,]?\d*E\+?\d+", re.I)  # 3.54564E+14


@dataclass
class Row:
    line: int                      # ลำดับแถวในข้อมูลที่วาง (นับจาก 1 ไม่รวมหัวตาราง)
    raw: dict[str, str]
    model_id: int | None = None
    model_name: str = ""
    brand_id: int = 0
    capacity: str = ""
    color: str = ""
    sn: str = ""
    imei1: str = ""
    imei2: str = ""
    symptom: str = ""
    grade: str = ""
    note: str = ""
    shop_id: int | None = None
    shop_name: str = ""
    claim_code: str = ""          # อยู่ในประกัน (หรือนำเข้าแบบเคลม) → บันทึกเป็นเคลมของงานนี้
    claim_new: bool = False       # นำเข้าแบบเคลมแต่ไม่มีงานเดิมในระบบ → เปิดงานใหม่ในสถานะเคลม
    old_lot: str = ""
    old_date: date | None = None
    old_symptom: str = ""
    received: date | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bad: set[str] = field(default_factory=set)  # ช่องที่ผิด (EDIT_KEYS) → ขอบแดงในตารางตัวอย่าง

    def fail(self, key: str, message: str) -> None:
        self.bad.add(key)
        self.errors.append(message)

    @property
    def ok(self) -> bool:
        return not self.errors


class WrongFormat(ServiceError):
    """ไฟล์ไม่ตรงเทมเพลต — หน้าเว็บขึ้น modal ให้ใช้เทมเพลต และไม่ทำอะไรกับไฟล์นั้นเลย"""

    def __init__(self):
        super().__init__("รูปแบบไฟล์ไม่ตรงกับเทมเพลต")


@dataclass
class Notice:
    level: str     # danger = อ่านผิดช่อง / ขาดคอลัมน์จำเป็น · warning = ข้อมูลอาจผิด · info = ระบบจัดการให้แล้ว
    message: str
    line: int | None = None  # บรรทัดในไฟล์ (นับจาก 1)
    col: str = ""            # ตัวอักษรคอลัมน์แบบ Excel เช่น "C"
    layout: bool = False     # คอลัมน์ไม่ตรงเทมเพลต → ไม่รับไฟล์ (ต่างจากคำเตือนเรื่องข้อมูล)


@dataclass
class Preview:
    rows: list[Row]
    header: bool
    too_many: bool = False
    notices: list[Notice] = field(default_factory=list)

    @property
    def row_problems(self) -> list[tuple[str, list[int]]]:
        """ข้อผิดพลาดรายแถว รวมข้อความเดียวกันไว้ด้วยกัน → [(ข้อความ, [แถว, ...])]"""
        out: dict[str, list[int]] = {}
        for r in self.rows:
            for m in r.errors:
                out.setdefault(m, []).append(r.line)
        return list(out.items())

    @property
    def format_issues(self) -> list[Notice]:
        return [n for n in self.notices if n.level in ("danger", "warning")]

    @property
    def format_problem(self) -> bool:
        """หัวตาราง / คอลัมน์ไม่ตรงเทมเพลต → ไม่รับไฟล์นี้"""
        return any(n.layout for n in self.notices)

    @property
    def signature(self) -> str:
        return cells_sig([edit_cells(r) for r in self.rows])

    @property
    def ready(self) -> list[Row]:
        return [r for r in self.rows if r.ok]

    @property
    def warned(self) -> int:
        return sum(1 for r in self.rows if r.ok and r.warnings)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.rows if not r.ok)


@dataclass
class Result:
    batch_code: str = ""
    created: list[tuple[int, str]] = field(default_factory=list)  # (repair_id, repair_code)
    failed: list[tuple[int, str]] = field(default_factory=list)   # (line, message)
    claimed: list[str] = field(default_factory=list)  # เลขงานเดิมที่กลายเป็นเคลม (รวมอยู่ใน created แล้ว)
    claim_new: list[str] = field(default_factory=list)  # งานใหม่ที่เปิดในสถานะเคลม (ไม่มีประวัติในระบบ)


class _AckAll(set):
    """ยืนยันคำเตือนทุกข้อ — ผู้ใช้เห็นคำเตือนในหน้าตัวอย่างและกดนำเข้าแล้ว"""

    def __contains__(self, item) -> bool:  # noqa: D105
        return True

    def __bool__(self) -> bool:  # กัน `acked or set()` ในชั้น service
        return True


# ---------------------------------------------------------------- อ่านข้อความ
def _key(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip().lower())


def _cells(text: str) -> list[list[str]]:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return []
    delimiter = "\t" if any("\t" in ln for ln in lines) else ","
    return [[_unwrap(c) for c in row] for row in csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)]


def _unwrap(cell: str) -> str:
    """="356789012345672" (วิธีบังคับให้ Excel เก็บเลขเป็นข้อความ) → 356789012345672"""
    cell = cell.strip()
    m = re.fullmatch(r'="(.*)"', cell)
    return m.group(1).strip() if m else cell


def _columns(first: list[str]) -> tuple[list[str | None], bool]:
    mapped = [_HEADERS.get(_key(c)) for c in first]
    if sum(1 for m in mapped if m) >= 2:
        return mapped, True
    return [c for c, _, _ in COLUMNS], False


def _find_header(table: list[list[str]]) -> int | None:
    """บรรทัดที่เป็นหัวตาราง (ใน HEADER_SCAN บรรทัดแรก) หรือ None ถ้าไม่มีหัวตาราง"""
    for i, row in enumerate(table[:HEADER_SCAN]):
        if _columns(row)[1]:
            return i
    return None


def _col_letter(i: int) -> str:
    """0 → A, 25 → Z, 26 → AA (ตรงกับที่เห็นใน Excel / Google Sheet)"""
    out, i = "", i + 1
    while i:
        i, rest = divmod(i - 1, 26)
        out = chr(65 + rest) + out
    return out


def _file_line(text: str, index: int) -> int:
    """แถวที่ index ของ _cells (ข้ามบรรทัดว่างแล้ว) → เลขบรรทัดจริงในไฟล์"""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    filled = [i for i, ln in enumerate(lines, start=1) if ln.strip()]
    return filled[index] if index < len(filled) else index + 1


def _guess_column(name: str, cols: list[str | None]) -> str | None:
    """หัวตารางสะกดผิดเล็กน้อยจากคอลัมน์ที่ยังไม่มีในไฟล์ → ชื่อคอลัมน์ตามเทมเพลต

    ต้องเป็นคำเดิมที่พิมพ์ผิดเท่านั้น (ยาวต่างกันไม่เกิน 1 ตัว) — คนละคำต้องไม่แนะนำ เช่น ราคาซ่อม ≠ ร้านซ่อม, วันที่คืน ≠ วันที่
    """
    key = _key(name)
    near = [k for k, v in _HEADERS.items() if v not in cols and len(k) > 2 and abs(len(k) - len(key)) <= 1]
    hit = difflib.get_close_matches(key, near, 1, 0.75 if key.isascii() else 0.85)
    return _EDIT_LABELS.get(_HEADERS[hit[0]]) if hit else None


def _format_notices(table: list[list[str]], start: int | None, cols: list[str | None],
                    default_date: date | None, text: str = "", mode: str = REPAIR) -> list[Notice]:
    """ตรวจรูปแบบชีตเทียบกับเทมเพลต → ข้อความบอกว่าไม่ตรงตรงไหน ต้องแก้อย่างไร"""
    out: list[Notice] = []
    head_line = _file_line(text, start or 0)
    if start is None:
        out.append(Notice("warning", "ไม่พบหัวตาราง — ระบบอ่านตามลำดับคอลัมน์ของเทมเพลต "
                                     "ถ้าคอลัมน์ในชีตเรียงไม่ตรงตัวอย่าง ข้อมูลจะเข้าผิดช่อง ให้ใส่หัวตารางตามเทมเพลตไว้บรรทัดแรก", line=head_line, layout=True))
        return out
    if start and all(_is_lot_row(r) for r in table[:start] if any(r)):  # แถว Lot / วันที่ ตามเทมเพลต
        out.append(Notice("info", "อ่านเลขล็อตและวันที่รับจากแถวบนสุดแล้ว (ตรวจได้ที่ช่องชื่อล็อตและวันที่รับ)"))
    elif start:
        title = " ".join(c for c in table[0] if c)[:80]
        out.append(Notice("info", f"บรรทัดแรกของชีตไม่ใช่หัวตาราง (\"{title}\") — ระบบข้าม {start} บรรทัดบนให้แล้ว "
                                     "ครั้งต่อไปให้หัวตารางอยู่บรรทัดแรก", line=_file_line(text, 0)))
        if "date" not in cols and default_date is None:
            for row in table[:start]:
                m = re.search(r"\d{1,2}/\d{1,2}/\d{2,4}", " ".join(row))
                if m:
                    out.append(Notice("warning", f"บรรทัดบนสุดมีวันที่ {m.group(0)} แต่ชีตไม่มีคอลัมน์ \"วันที่\" — "
                                                 "ถ้าเป็นวันรับเครื่อง ให้เลือกในช่อง \"วันที่รับ (ถ้าในชีตว่าง)\" ด้านบน", line=_file_line(text, 0)))
                    break
    header, body = table[start], table[start + 1:]
    width = max([len(header), *(len(r) for r in body)])  # ข้อมูลอาจยาวเลยหัวตาราง — ต้องเตือนด้วย ไม่ใช่ทิ้งเงียบ ๆ
    for i in range(width):
        name = header[i] if i < len(header) else ""
        has_data = any(i < len(r) and r[i] for r in body)
        at = {"line": head_line, "col": _col_letter(i), "layout": True}
        if i < len(cols) and cols[i] and cols[i] in cols[:i] and has_data:
            out.append(Notice("warning", f"หัวตาราง \"{name}\" ซ้ำกับคอลัมน์ {_col_letter(cols.index(cols[i]))} — "
                                         "ระบบใช้คอลัมน์แรก คอลัมน์นี้ใช้เฉพาะแถวที่คอลัมน์แรกว่าง", **at))
        if (i < len(cols) and cols[i]) or not has_data:
            continue
        if not name:
            sample = next(r[i] for r in body if i < len(r) and r[i])
            out.append(Notice("warning", f"คอลัมน์ที่ {i + 1} ไม่มีหัวตาราง แต่มีข้อมูล (เช่น \"{sample[:40]}\") — ไม่ได้นำเข้า", **at))
        elif _key(name) in _COMPANY_HEADERS:
            out.append(Notice("warning", f"คอลัมน์ \"{name}\" ไม่ได้ใช้ — ทุกเครื่องในชุดนี้เข้าบริษัทที่เลือกด้านบน "
                                         "ถ้ามีหลายบริษัทให้แยกนำเข้าทีละบริษัท", **at))
        elif guess := _guess_column(name, cols):
            out.append(Notice("warning", f"คอลัมน์ \"{name}\" ไม่ใช่คอลัมน์ของเทมเพลต — ไม่ได้นำเข้า "
                                         f"ถ้าหมายถึง \"{guess}\" ให้แก้ชื่อหัวตารางเป็นชื่อนี้", **at))
        else:
            out.append(Notice("warning", f"คอลัมน์ \"{name}\" ไม่ใช่คอลัมน์ของเทมเพลต — ไม่ได้นำเข้า", **at))
    for key, label in _REQUIRED:
        if key not in cols:
            out.append(Notice("danger", f"ไม่มีคอลัมน์ \"{label}\" ซึ่งต้องมี — เพิ่มคอลัมน์ตามเทมเพลต", line=head_line, layout=True))
    if "sn" not in cols and "imei" not in cols:
        out.append(Notice("warning", "ไม่มีคอลัมน์ SN และ IMEI — ระบบหาเครื่องเดิมไม่ได้", line=head_line))
    if "shop" not in cols:
        out.append(Notice("info", "ไม่มีคอลัมน์ \"ร้านซ่อม\" — ถ้าในระบบมีร้านเดียว จะใช้ร้านนั้นให้"))
    claim_cols = [i for i, c in enumerate(cols) if c in _CLAIM_KEYS]
    if mode != CLAIM and any(i < len(r) and r[i] for r in body for i in claim_cols):
        out.append(Notice("warning", "ไฟล์นี้มีข้อมูลงานครั้งก่อน (เทมเพลตเคลม) — ถ้าเป็นเครื่องที่ส่งมาเคลม "
                                     "ให้เลือก \"เครื่องเคลม\" ด้านบนก่อน ไม่อย่างนั้นจะเปิดเป็นงานซ่อมใหม่ธรรมดา", line=head_line))
    return out


# ---------------------------------------------------------------- แก้ไขในตารางตัวอย่าง
EDIT_KEYS = ["no", "model", "capacity", "color", "sn", "imei", "symptom", "grade", "shop", "date", "note",
             "old_lot", "old_date", "old_symptom"]
_EDIT_LABELS = {**{key: label for key, label, _ in COLUMNS + CLAIM_COLUMNS}, "date": "วันที่"}


def edit_cells(r: Row) -> dict[str, str]:
    """ค่าที่แสดงในช่องแก้ไขของแถว — ค่าที่ระบบจับคู่ได้ใช้ค่าที่จัดรูปแบบแล้ว ที่จับคู่ไม่ได้คงตามต้นฉบับไว้ให้แก้"""
    raw = r.raw
    cells = {"no": str(r.line), "model": r.model_name or raw.get("model", ""), "capacity": r.capacity, "color": r.color,
             "sn": r.sn, "imei": " / ".join(x for x in (raw.get("imei"), raw.get("imei2")) if x), "symptom": r.symptom,
             "grade": r.grade, "shop": r.shop_name or raw.get("shop", ""), "date": raw.get("date", ""), "note": r.note,
             "old_lot": r.old_lot, "old_date": raw.get("old_date", ""), "old_symptom": r.old_symptom}
    return {k: " ".join(v.split()) for k, v in cells.items()}


def cells_from_form(form) -> list[dict[str, str]]:
    """ช่องในตารางตัวอย่างที่ส่งมา (cell_model, cell_sn, ... ชื่อละ 1 ค่าต่อแถว)"""
    columns = {k: form.getlist(f"cell_{k}") for k in EDIT_KEYS}
    count = len(columns["model"])
    if any(len(v) != count for v in columns.values()):  # ส่งมาไม่ครบ → จับคู่แถวไม่ได้
        raise ServiceError("ข้อมูลในตารางส่งมาไม่ครบ กรุณากดตรวจสอบข้อมูลอีกครั้ง")
    return [{k: " ".join(columns[k][i].split()) for k in EDIT_KEYS} for i in range(count)]


def rebuild(text: str, cells: list[dict[str, str]]) -> str:
    """ตารางที่แก้แล้ว → ข้อความชีต: คงบรรทัดเหนือหัวตาราง (ชื่อล็อต) และแถวที่เกิน MAX_ROWS ไว้"""
    table = _cells(text)
    start = _find_header(table)
    body = table[start + 1:] if start is not None else table
    cols = _columns(table[start if start is not None else 0])[0] if table else []
    rows = [[c[k] for k in EDIT_KEYS] for c in cells]
    for extra in body[MAX_ROWS:]:
        raw: dict[str, str] = {}
        for col, value in zip(cols, extra):
            if col and value and not raw.get(col):
                raw[col] = value
        raw["imei"] = " / ".join(x for x in (raw.get("imei"), raw.get("imei2")) if x)
        rows.append([raw.get(k, "") for k in EDIT_KEYS])
    out = io.StringIO()
    w = csv.writer(out, delimiter="\t", lineterminator="\n")
    w.writerows(table[: start or 0])
    w.writerow([_EDIT_LABELS[k] for k in EDIT_KEYS])
    w.writerows(rows)
    return out.getvalue().rstrip("\n")


def text_sig(text: str) -> str:
    flat = "\n".join((text or "").replace("\r\n", "\n").replace("\r", "\n").strip().split("\n"))
    return hashlib.sha256(flat.encode("utf-8")).hexdigest()[:24]


def cells_sig(cells: list[dict[str, str]]) -> str:
    """ลายเซ็นของตารางที่ตรวจแล้ว — ตอนกดนำเข้าถ้าไม่ตรง แปลว่าแก้หลังตรวจ ต้องตรวจใหม่ก่อนบันทึก"""
    return text_sig("\n".join("\t".join(c[k] for k in EDIT_KEYS) for c in cells))


# ---------------------------------------------------------------- จับคู่ค่า
def _model_key(name: str) -> str:
    flat = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    return flat.removeprefix("apple").removeprefix("iphone")


def _capacity(text: str) -> str:
    m = re.search(r"(\d+)\s*(gb|tb|g|t)\b", text or "", re.I)
    if not m:
        return (text or "").strip()
    unit = m.group(2).upper()
    return f"{int(m.group(1))}{'GB' if unit.startswith('G') else 'TB'}"


_COLOR_KEYS = {re.sub(r"[^a-z]", "", c.lower()): c for c in COLORS}


def _color(text: str) -> str:
    text = " ".join((text or "").split())
    return _COLOR_KEYS.get(re.sub(r"[^a-z]", "", text.lower()), text.title() if text.isascii() else text)


def parse_date(text: str) -> date | None:
    """14/11/69 (พ.ศ. 2 หลัก), 14/11/2569, 14/11/2026, 2026-11-14 → date; อ่านไม่ได้ → ValueError"""
    text = (text or "").strip()
    if not text:
        return None
    text = re.sub(r"[ T]\d{1,2}:\d{2}(?::\d{2})?$", "", text)  # เวลาต่อท้าย (จาก Excel) ไม่ใช้
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})", text)
        if not m:
            raise ValueError(text)
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2500  # ปีย่อในเอกสารไทย = พ.ศ.
    if y > 2400:
        y -= 543
    return date(y, mo, d)


def _seq(text: str, row: int) -> int:
    """เลขลำดับในชีต — ไม่มี / ไม่ใช่ตัวเลข (เช่น ①) / ใหญ่เกินช่องเก็บ (INT) → ใช้ลำดับแถว"""
    return int(text) if text.isdecimal() and int(text[:11]) <= 2_147_483_647 and len(text) < 12 else row


def _received_at(day: date | None) -> datetime | None:
    """วันที่ในชีต → เวลารับ (UTC); วันนี้/ว่าง = เวลาตอนบันทึก, วันก่อนหน้า = 09:00 ของวันนั้น"""
    if day is None or day >= local_today():
        return None
    tz = ZoneInfo(current_app.config["APP_TIMEZONE"])
    return datetime.combine(day, time(9, 0), tzinfo=tz).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def check_format(text: str) -> None:  # รูปแบบเหมือนกันทั้งสองเทมเพลต (คอลัมน์เคลมไม่บังคับ)
    """หัวตารางและคอลัมน์ต้องตรงเทมเพลต (ลำดับสลับได้ มีชื่อล็อตเหนือหัวตารางได้) ไม่ตรง → WrongFormat"""
    table = _cells(text)
    start = _find_header(table)
    if not table or start is None or any(
            n.layout for n in _format_notices(table, start, _columns(table[start])[0], None, text)):
        raise WrongFormat()


# ---------------------------------------------------------------- ตรวจทั้งชุด
def parse(text: str, default_date: date | None = None, customer_id: int | None = None, mode: str = REPAIR) -> Preview:
    table = _cells(text)
    if not table:
        return Preview([], False)
    start = _find_header(table)
    cols, header = _columns(table[start if start is not None else 0])
    notices = _format_notices(table, start, cols, default_date, text, mode)
    body = table[start + 1:] if start is not None else table
    too_many = len(body) > MAX_ROWS
    body = body[:MAX_ROWS]

    models = master.models(active_only=True)
    by_key = {_model_key(m.name): m for m in models}
    shops = master.named_list("shop", active_only=True)
    default_shop = shops[0] if len(shops) == 1 else None  # ชีตไม่ระบุร้าน: มีร้านเดียวในระบบก็ใช้ร้านนั้น
    today = local_today()

    rows: list[Row] = []
    seen: dict[str, int] = {}
    skipped: list[str] = []
    zeroed = 0
    for i, cells in enumerate(body, start=1):
        raw: dict[str, str] = {}
        for col, value in zip(cols, cells):
            if col and value and not raw.get(col):
                raw[col] = value
        if not any(v for k, v in raw.items() if k != "no"):
            continue
        if not any(raw.get(k) for k in ("model", "symptom", "sn", "imei", "imei2")):
            skipped.append(next(v for v in raw.values() if v))  # แถวสรุป เช่น "รวมราคา"
            continue
        r = Row(line=_seq(raw.get("no", ""), i), raw=raw)
        rows.append(r)

        # รุ่น
        name = raw.get("model", "")
        model = by_key.get(_model_key(name)) if name else None
        if model is None:
            r.fail("model", f"ไม่พบรุ่น \"{name}\" ในระบบ" if name else "ไม่ได้ระบุรุ่น")
        else:
            r.model_id, r.model_name, r.brand_id = model.id, model.name, model.brand_id

        r.capacity = _capacity(raw.get("capacity", ""))
        r.color = _color(raw.get("color", ""))
        try:
            r.grade = parts_origin(raw.get("grade", "")) or ""
        except ValueError:
            r.warnings.append(f"ORI/NON อ่านไม่ออก \"{raw['grade']}\" (ใช้ ORI หรือ NON) — จะเว้นว่างไว้")
        r.note = " ".join(raw.get("note", "").split())
        if len(r.note) > 1000:
            r.note = r.note[:1000]
            r.warnings.append("หมายเหตุยาวเกิน 1,000 ตัวอักษร — จะเก็บเฉพาะ 1,000 ตัวแรก")

        # SN / IMEI (ช่อง IMEI ใส่ 2 เลขคั่นด้วย / , หรือเว้นวรรคได้)
        r.sn = re.sub(r"\s", "", raw.get("sn", "")).upper()
        if _SCI.search(raw.get("imei", "")) or _SCI.search(raw.get("imei2", "")):
            r.fail("imei", "IMEI ถูกแปลงเป็นเลขยกกำลัง (เช่น 3.5E+14) — ตั้งคอลัมน์ IMEI ในชีตเป็น \"ข้อความ\" แล้วใส่เลขใหม่")
        imeis = [normalize_imei(x) for x in re.split(r"[/,;\s]+", raw.get("imei", "")) if x.strip()]
        if raw.get("imei2"):
            imeis.append(normalize_imei(raw["imei2"]))
        if any(x is None for x in imeis):
            r.fail("imei", "IMEI ต้องเป็นตัวเลข")
        imeis = [x for x in imeis if x]
        r.imei1 = imeis[0] if imeis else ""
        r.imei2 = imeis[1] if len(imeis) > 1 else ""
        if any(_ZEROED_IMEI.fullmatch(x) for x in imeis):
            zeroed += 1
            r.warnings.append("IMEI ลงท้ายด้วย 000000 — เลขท้ายน่าจะหายเพราะ Excel ปัดเลข")
        for x in imeis:
            problem = None if _ZEROED_IMEI.fullmatch(x) else imei_problem(x)
            if problem:
                r.warnings.append(problem)
        if not r.sn and not r.imei1:
            r.warnings.append("ไม่มี SN / IMEI — ค้นหาเครื่องจากรูปสติ๊กเกอร์ไม่ได้")
        for ident in filter(None, (normalize_serial(r.sn) if r.sn else None, r.imei1, r.imei2)):
            if ident in seen:
                r.fail("imei" if ident in (r.imei1, r.imei2) else "sn", f"SN/IMEI ซ้ำกับแถว {seen[ident]}")
                break
            seen[ident] = r.line

        # อาการ
        r.symptom = " ".join(raw.get("symptom", "").split())
        if not r.symptom:
            r.fail("symptom", "ไม่ได้ระบุอาการ")
        elif len(r.symptom) > 1000:
            r.fail("symptom", "อาการยาวเกิน 1,000 ตัวอักษร")

        # ร้านซ่อม: หาชื่อร้านที่อยู่ในข้อความ เช่น "ส่งไป YB" → YB
        shop_text = _key(raw.get("shop", ""))
        if shop_text:
            hits = [s for s in shops if _key(s.name) and _key(s.name) in shop_text]
            shop = max(hits, key=lambda s: len(s.name)) if hits else None
            if shop is None:
                r.fail("shop", f"ไม่พบร้านซ่อม \"{raw['shop']}\"")
        else:
            shop = default_shop
        if shop is not None:
            r.shop_id, r.shop_name = shop.id, shop.name

        # วันที่รับ
        try:
            r.received = parse_date(raw.get("date", "")) or default_date
        except ValueError:
            r.fail("date", f"อ่านวันที่ \"{raw['date']}\" ไม่ได้ (ใช้ วว/ดด/ปป เช่น 14/11/69)")
        if r.received and r.received > today:
            r.fail("date", "วันที่รับเป็นวันในอนาคต")
        elif r.received and r.received < today - timedelta(days=365):
            r.warnings.append("วันที่รับเก่ากว่า 1 ปี")

        # ข้อมูลงานครั้งก่อน (เทมเพลตเคลม)
        r.old_lot = " ".join(raw.get("old_lot", "").split())[:100]
        r.old_symptom = " ".join(raw.get("old_symptom", "").split())[:500]
        try:
            r.old_date = parse_date(raw.get("old_date", ""))
        except ValueError:
            r.fail("old_date", f"อ่านวันที่ซ่อมครั้งก่อน \"{raw['old_date']}\" ไม่ได้ (ใช้ วว/ดด/ปป เช่น 02/09/69)")
        if r.old_date and r.old_date > today:
            r.fail("old_date", "วันที่ซ่อมครั้งก่อนเป็นวันในอนาคต")

        # เครื่องที่มีในระบบแล้ว
        if r.ok and (r.sn or r.imei1):
            device = intake.match_device(_device_data(r))
            if device is not None:
                open_jobs = services.open_repairs_for_device(device.id)
                if open_jobs:
                    r.fail("sn" if r.sn else "imei", f"เครื่องนี้มีงานค้างอยู่แล้ว {open_jobs[0].repair_code} (อาจนำเข้าซ้ำ)")
                elif old := claims.not_returned(device.id, customer_id or device.customer_id):
                    r.fail("sn" if r.sn else "imei", f"งาน {old.repair_code} ปิดแล้วแต่ยังไม่ได้ส่งคืนบริษัท (อาจนำเข้าซ้ำ) — "
                                                     "ถ้าส่งคืนไปแล้ว ให้กดส่งคืนบริษัทที่งานนั้นก่อน")
                elif mode == CLAIM:
                    _claim_row(r, device, customer_id or device.customer_id)
                elif old := claims.covered(device.id, customer_id or device.customer_id):
                    r.claim_code = old.repair_code
                    r.warnings.append(f"เครื่องนี้ยังอยู่ในประกันของงาน {old.repair_code} ถึง "
                                      f"{format_thai_date(claims.warranty_end(old))} — จะบันทึกเป็นเคลมของงานเดิม")
                else:
                    r.warnings.append(f"มีเครื่องนี้ในระบบแล้ว ({device.customer.full_name}) — จะเปิดงานใหม่ให้เครื่องเดิม")
            elif mode == CLAIM:
                r.claim_new = True
        elif r.ok and mode == CLAIM:
            r.claim_new = True
    # ล็อต + ลำดับเครื่อง ต้องไม่ซ้ำ (ใช้อ้างอิงกลับไปที่ชีต) → ลำดับซ้ำในไฟล์ แก้ก่อนนำเข้า
    seqs: dict[int, int] = {}
    for r in rows:
        seqs[r.line] = seqs.get(r.line, 0) + 1
    for r in rows:
        if seqs[r.line] > 1:
            r.fail("no", f"ลำดับ {r.line} ซ้ำกับแถวอื่นในไฟล์ — แก้ลำดับให้ไม่ซ้ำ (ใช้อ้างอิงเครื่องในล็อต)")
    if start is None and rows and not any(r.model_id for r in rows):  # ไม่ใช่ตารางตามเทมเพลตเลย (ส่งผิดไฟล์)
        notices = [Notice("danger", "ไม่พบหัวตาราง และไม่มีแถวไหนที่อ่านรุ่นได้ — ไฟล์นี้น่าจะไม่ใช่ตารางตามเทมเพลต "
                                    "ตรวจว่าเลือกไฟล์ถูก หรือดาวน์โหลดเทมเพลตแล้วย้ายข้อมูลไปใส่", line=_file_line(text, 0), layout=True)]
    if skipped:
        sample = ", ".join(f"\"{v[:30]}\"" for v in skipped[:3])
        notices.append(Notice("info", f"ข้าม {len(skipped)} แถวที่ไม่ใช่ข้อมูลเครื่อง (ไม่มีรุ่น อาการ SN และ IMEI) เช่น {sample}"))
    if zeroed:
        notices.append(Notice("warning", f"IMEI {zeroed} เครื่องลงท้ายด้วย 000000 — คอลัมน์ IMEI ในชีตถูกตั้งเป็นตัวเลข "
                                         "Excel จึงปัดเลขท้ายทิ้ง ให้ตั้งคอลัมน์เป็น \"ข้อความ\" แล้วใส่เลขใหม่"))
    notices.sort(key=lambda n: ("danger", "warning", "info").index(n.level))
    return Preview(rows, header, too_many, notices)


def _claim_row(r: Row, device, customer_id: int) -> None:
    """นำเข้าแบบเคลม + มีเครื่องในระบบ: มีงานเดิมที่ซ่อมสำเร็จ → เคลมของงานนั้น (ในหรือนอกประกัน) ไม่มี → งานใหม่สถานะเคลม"""
    old = claims.claimable(device.id, customer_id)
    if old is None:
        r.claim_new = True
        r.warnings.append(f"มีเครื่องนี้ในระบบแล้ว ({device.customer.full_name}) แต่ไม่มีงานที่ซ่อมสำเร็จของบริษัทนี้ — "
                          "จะเปิดงานใหม่ในสถานะเคลม")
        return
    r.claim_code = old.repair_code
    end = claims.warranty_end(old)
    if local_today() <= end:
        r.warnings.append(f"พบงานเดิม {old.repair_code} อยู่ในประกันถึง {format_thai_date(end)} — จะบันทึกเป็นเคลมของงานเดิม")
    else:
        r.warnings.append(f"พบงานเดิม {old.repair_code} แต่หมดประกันแล้วเมื่อ {format_thai_date(end)} — "
                          "จะบันทึกเป็นเคลมของงานเดิม (นอกประกัน)")


def _device_data(r: Row) -> DeviceData:
    return DeviceData(brand_id=r.brand_id, model_id=r.model_id, capacity=r.capacity or None, color=r.color or None,
                      serial_number=r.sn or None, imei1=r.imei1 or None, imei2=r.imei2 or None)


SOURCES = ("PASTE", "CSV", "GSHEET")


def sheet_id(url: str) -> str | None:
    """เก็บเฉพาะรหัสชีต ไม่เก็บลิงก์เต็ม (ลิงก์แชร์อาจเปิดดูได้ทุกคน)"""
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]{10,})", url or "")
    return m.group(1) if m else None


def _start_batch(preview: Preview, source: str, source_name: str | None, customer_id: int, qc_id: int | None,
                 default_date: date | None, actor_id: int) -> ImportBatch:
    """บันทึกชุดการนำเข้าก่อนเริ่ม (แต่ละแถว commit แยก จึงต้องมีชุดอยู่ก่อน)"""
    batch = ImportBatch(source=source if source in SOURCES else "PASTE", source_name=(source_name or None) and source_name[:255],
                        customer_id=customer_id, qc_id=qc_id, default_date=default_date, total_rows=len(preview.rows),
                        created_by_id=actor_id)
    db.session.add(batch)
    db.session.flush()
    today = local_today()
    batch.batch_code = f"IMP{(today.year + 543) % 100:02d}{today.month:02d}{today.day:02d}-{batch.id:04d}"
    db.session.commit()
    return batch


def _claim(r: Row, customer_id: int, actor_id: int, batch_id: int, mode: str = REPAIR) -> Repair | None:
    """เครื่องที่ยังอยู่ในประกัน (นำเข้าแบบเคลม: มีงานเดิมที่ซ่อมสำเร็จ) → เคลมของงานเดิม (ไม่เปิดงานใหม่) คืนงานเดิม"""
    device = intake.match_device(_device_data(r)) if r.sn or r.imei1 else None
    find = claims.claimable if mode == CLAIM else claims.covered
    old = find(device.id, customer_id) if device else None
    if old:
        symptom = f"{r.symptom} · {r.note}" if r.note else r.symptom
        claims.open_claim(old.id, symptom[:1000], actor_id, batch_id=batch_id)
    return old


def _old_info(r: Row) -> dict:
    """ข้อมูลงานครั้งก่อนที่บริษัทแจ้ง (เก็บใน reported.claim ของงานใหม่ที่เปิดเป็นเคลม)"""
    return {"lot": r.old_lot or None, "date": r.old_date.isoformat() if r.old_date else None,
            "symptom": r.old_symptom or None}


def run(text: str, customer_id: int | None, qc_id: int | None, default_date: date | None, actor_id: int,
        source: str = "PASTE", source_name: str | None = None, mode: str = REPAIR) -> Result:
    if not customer_id:
        raise ServiceError("กรุณาเลือกบริษัทที่ส่งมาซ่อม", field="customer_id")
    check_format(text)
    mode = mode if mode in MODES else REPAIR
    preview = parse(text, default_date, customer_id, mode)
    if not preview.ready:
        raise ServiceError("ไม่มีแถวที่พร้อมนำเข้า")
    batch = _start_batch(preview, source, source_name, customer_id, qc_id, default_date, actor_id)
    result = Result(batch_code=batch.batch_code)
    skipped = [(r.line, "; ".join(r.errors)) for r in preview.rows if not r.ok]
    for r in preview.ready:
        try:
            claimed = _claim(r, customer_id, actor_id, batch.id, mode)
        except ServiceError as e:
            result.failed.append((r.line, e.message))
            continue
        if claimed:
            result.created.append((claimed.id, claimed.repair_code))
            result.claimed.append(claimed.repair_code)
            continue
        repair_data = RepairData(problem_description=r.symptom, received_at=_received_at(r.received),
                                 parts_origin=r.grade or None,
                                 repair_shop_id=r.shop_id, qc_id=qc_id)
        try:
            out = intake.run(customer_id, None, _device_data(r), repair_data, actor_id, _AckAll(),
                             batch_id=batch.id)
        except ServiceError as e:
            result.failed.append((r.line, e.message))
        else:
            result.created.append((out.repair.id, out.repair.repair_code))
            reported = {"symptom": r.symptom, "note": r.note or None}
            if mode == CLAIM:  # ไม่มีงานเดิมในระบบ → งานใหม่ในสถานะเคลม + ข้อมูลงานครั้งก่อนตามที่บริษัทแจ้ง
                reported["claim"] = _old_info(r)
            db.session.execute(update(Repair).where(Repair.id == out.repair.id).values(
                import_batch_id=batch.id, reported=reported, sheet_seq=r.line, sheet_row=dict(r.raw)))
            if mode == CLAIM:
                repair = db.session.get(Repair, out.repair.id)
                stock.set_status(repair, stock.special_status(stock.CLAIM),
                                 "เคลมจากล็อตเก่า (ไม่มีประวัติในระบบ)", actor_id)
                result.claim_new.append(out.repair.repair_code)
            if r.note:  # คอลัมน์หมายเหตุ → หมายเหตุของงาน (แสดงในส่วนหมายเหตุของหน้างาน)
                db.session.add(RepairNote(repair_id=out.repair.id, body=r.note, created_by_id=actor_id))
            db.session.commit()
    batch = db.session.get(ImportBatch, batch.id)
    batch.created_count = len(result.created)
    batch.failed_count = len(skipped) + len(result.failed)
    batch.failed_rows = [[line, msg[:300]] for line, msg in sorted(skipped + result.failed)] or None
    batch.finished_at = utcnow()
    db.session.commit()
    return result


def template_rows(mode: str = REPAIR) -> list[list[str]]:
    """แถวตัวอย่างของเทมเพลต (ไม่รวมหัวตาราง)"""
    if mode == CLAIM:
        return [[ex for _, _, ex in COLUMNS[:6]] + ["จอเป็นเส้นอีกครั้ง", "NON", "ส่งไป YB", "", *(ex for _, _, ex in CLAIM_COLUMNS)],
                ["2", "15 Pro Max", "512GB", "Natural Titanium", "", "", "แบตบวม", "ORI", "ส่งไป YB", "", "", "", ""]]
    return [[ex for _, _, ex in COLUMNS],
            ["2", "15 Pro Max", "512GB", "Natural Titanium", "", "", "ค้างโลโก้", "ORI", "ส่งไป YB", ""]]


def template_xlsx(mode: str = REPAIR) -> bytes:
    """เทมเพลต Excel: ทุกช่องเป็นข้อความรวมแถวว่างครบ MAX_ROWS → พิมพ์ / วาง IMEI แล้วไม่กลายเป็น 3.5E+14"""
    cols, filled = columns_for(mode), template_rows(mode)
    widths = {"no": 7, "model": 20, "color": 20, "sn": 18, "imei": 20, "symptom": 26, "note": 26, "old_date": 20, "old_symptom": 22}
    return xlsx.table([TEMPLATE_LOT, [label for _, label, _ in cols], *filled], [widths.get(k, 13) for k, _, _ in cols],
                      "นำเข้า", head=2, blank_rows=MAX_ROWS - len(filled))


def template_csv(mode: str = REPAIR) -> bytes:
    cols = columns_for(mode)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(TEMPLATE_LOT + [""] * (len(cols) - len(TEMPLATE_LOT)))  # แถวบนสุด: เลขล็อต + วันที่รับของทั้งล็อต
    w.writerow([label for _, label, _ in cols])
    w.writerows(template_rows(mode))
    return ("﻿" + out.getvalue()).encode("utf-8")
