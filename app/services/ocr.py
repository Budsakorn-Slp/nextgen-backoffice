"""OCR รูปสติ๊กเกอร์หลังเครื่อง ด้วย Tesseract (รันบนเซิร์ฟเวอร์ รูปไม่ออกนอกระบบ)

- อ่านข้อความด้วย tesseract (ภาษาอังกฤษ — ข้อมูลบนสติ๊กเกอร์เป็นตัวอังกฤษ/ตัวเลข)
- แยกช่องด้วย regex: รุ่น, ความจุ, สี, Model Number, SOH, SN, IMEI
- ไม่เก็บรูปและไม่ log ข้อความที่อ่านได้ (มีข้อมูลเครื่องของลูกค้า)
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.exceptions import ServiceError, ValidationError

WINDOWS_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
COLORS = ["Black", "White", "Blue", "Green", "Pink", "Purple", "Red", "Yellow", "Gold", "Silver", "Graphite",
          "Sierra Blue", "Pacific Blue", "Alpine Green", "Deep Purple", "Space Black", "Space Gray", "Midnight",
          "Starlight", "Natural Titanium", "Black Titanium", "White Titanium", "Blue Titanium", "Desert Titanium",
          "Ultramarine", "Teal", "Lavender", "Sage", "Mist Blue", "Cosmic Orange", "Deep Blue", "Sky Blue",
          "Light Gold", "Cloud White"]


class OcrUnavailable(ServiceError):
    """ยังไม่ได้ติดตั้ง Tesseract บนเซิร์ฟเวอร์"""


@dataclass
class StickerData:
    model_id: int | None = None
    model_name: str | None = None
    capacity: str | None = None
    color: str | None = None
    model_number: str | None = None
    battery_health: str | None = None
    serial_number: str | None = None
    imei1: str | None = None
    imei2: str | None = None
    imei_unsure: bool | None = None  # IMEI ที่อ่านได้ไม่ผ่าน checksum — ให้คนตรวจเทียบกับสติ๊กเกอร์

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "")}


# ---------------------------------------------------------------- tesseract
def tesseract_cmd() -> str | None:
    configured = current_app.config.get("TESSERACT_CMD")
    for cand in (configured, shutil.which("tesseract"), WINDOWS_DEFAULT if os.name == "nt" else None):
        if cand and (os.path.isfile(cand) or shutil.which(cand)):
            return cand
    return None


def _prepare(raw: bytes) -> bytes:
    """หมุนตาม EXIF, ขาวดำ, ขยายให้ตัวอักษรเล็กอ่านได้, เพิ่ม contrast"""
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise ValidationError("ไฟล์ไม่ใช่รูปภาพ") from e
    if img.width * img.height > 60_000_000:
        raise ValidationError("รูปใหญ่เกินไป")
    img = ImageOps.exif_transpose(img).convert("L")
    long_side = max(img.size)
    if long_side < 2000:
        scale = 2000 / long_side
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    elif long_side > 3200:
        img.thumbnail((3200, 3200))
    img = ImageOps.autocontrast(img, cutoff=1)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def read_text(raw: bytes) -> str:
    cmd = tesseract_cmd()
    if not cmd:
        raise OcrUnavailable("ยังไม่ได้ติดตั้งโปรแกรมอ่านรูป (Tesseract) บนเซิร์ฟเวอร์ — กรอกข้อมูลเองได้")
    png = _prepare(raw)
    try:
        proc = subprocess.run([cmd, "stdin", "stdout", "-l", "eng", "--psm", "6"], input=png, capture_output=True,
                              timeout=current_app.config.get("OCR_TIMEOUT", 30), check=False)
    except subprocess.TimeoutExpired as e:
        raise ServiceError("อ่านรูปนานเกินไป ลองถ่ายใหม่ให้เห็นสติ๊กเกอร์ชัดขึ้น") from e
    if proc.returncode != 0:
        current_app.logger.warning("tesseract exit %s", proc.returncode)
        raise ServiceError("อ่านรูปไม่สำเร็จ ลองใหม่อีกครั้ง หรือกรอกเอง")
    return proc.stdout.decode("utf-8", "replace")


# ---------------------------------------------------------------- แยกช่อง
def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


# ตัวอักษรที่ OCR มักอ่านสลับกับตัวเลข และตัวเลขที่หน้าตาคล้ายกัน
LETTER_DIGIT = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1", "Z": "2", "S": "5",
                              "B": "8", "G": "6", "T": "7"})
DIGIT_LOOKALIKE = {"0": "689", "1": "7", "2": "7", "3": "85", "4": "9", "5": "63", "6": "850", "7": "12",
                   "8": "3609", "9": "804"}


def _imei_candidates(up: str) -> list[str]:
    """กลุ่มตัวเลข 15 หลัก (อนุญาตช่องว่างคั่น และตัวอักษรที่หน้าตาเหมือนตัวเลขได้ไม่เกิน 2 ตัว)"""
    out = []
    for m in re.finditer(r"(?<![A-Z0-9])([0-9OQDILZSBGT|][0-9OQDILZSBGT| ]{13,21}[0-9OQDILZSBGT|])(?![A-Z0-9])", up):
        raw = m.group(1).replace(" ", "")
        if len(raw) == 15 and sum(not c.isdigit() for c in raw) <= 2:
            out.append(raw.translate(LETTER_DIGIT))
    return out


def _fix_one_digit(digits: str) -> str | None:
    """IMEI ไม่ผ่าน Luhn → ลองแก้ตัวเลขที่หน้าตาคล้ายกันทีละ 1 ตำแหน่ง ใช้ได้เมื่อมีคำตอบเดียวเท่านั้น"""
    fixes = {digits[:i] + alt + digits[i + 1:] for i, ch in enumerate(digits) for alt in DIGIT_LOOKALIKE[ch]}
    valid = [f for f in fixes if _luhn(f)]
    return valid[0] if len(valid) == 1 else None


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _best_name(text: str, names: list[str]) -> str | None:
    """ชื่อที่ยาวที่สุดที่พบในข้อความ (เทียบแบบไม่สนช่องว่าง/ตัวพิมพ์) — iPhone 15 Plus ชนะ iPhone 15"""
    flat = _squash(text)
    hits = [n for n in names if _squash(n) and _squash(n) in flat]
    return max(hits, key=lambda n: len(_squash(n))) if hits else None


def parse(text: str, models: list[tuple[int, str]] | None = None) -> StickerData:
    d = StickerData()
    up = text.upper()

    # IMEI: 15 หลักที่ผ่าน Luhn ก่อน → ไม่ผ่านให้ลองแก้ตัวเลขที่ OCR มักอ่านผิด → ยังไม่ผ่านก็เติมแต่ติดธงให้ตรวจ
    candidates = list(dict.fromkeys(_imei_candidates(up)))
    valid = [c for c in candidates if _luhn(c)]
    if not valid:
        valid = [f for f in dict.fromkeys(_fix_one_digit(c) for c in candidates) if f]
    imeis = valid or candidates
    if imeis:
        d.imei1 = imeis[0]
        if len(imeis) > 1:
            d.imei2 = imeis[1]
        if not _luhn(d.imei1):
            d.imei_unsure = True

    # Model Number เช่น MU163TH/A, MTP03TH/A
    mn = re.search(r"\b([A-Z0-9]{4,6}[A-Z]{2}/[A-Z])\b", up)
    if mn:
        d.model_number = mn.group(1)

    # SN: ตามหลังคำว่า SN / S/N / SERIAL
    # (OCR มักเว้นวรรคกลางคำ เช่น "FPQQ796T 1G" → รวมให้ก่อน)
    sn = re.search(r"\b(?:S/?N|SERIAL(?:[ \t]*(?:NO|NUMBER))?)\b\.?[ \t]*[:#.\-]?[ \t]*([A-Z0-9][A-Z0-9 \t]{6,18}[A-Z0-9])", up)
    sn_raw = re.split(r"\s(?:IMEI|MODEL|SOH|COLOU?R|BATTERY|MEID)", sn.group(1))[0] if sn else ""
    sn_value = re.sub(r"\s", "", sn_raw)
    if 8 <= len(sn_value) <= 14:
        d.serial_number = sn_value
    else:  # ไม่มีป้าย → token ตัวอักษร+ตัวเลข 10–12 ตัวที่ไม่ใช่ Model Number / IMEI
        for tok in re.findall(r"\b[A-Z0-9]{10,12}\b", up):
            if re.search(r"[A-Z]", tok) and re.search(r"\d", tok) and not (d.model_number or "").startswith(tok):
                d.serial_number = tok
                break

    cap = re.search(r"\b(\d{2,4})\s?(GB|TB)\b", up)
    if cap:
        d.capacity = f"{int(cap.group(1))}{cap.group(2)}"

    soh = re.search(r"(?:SOH|BATTERY(?:\s*HEALTH)?|BH|MAX(?:IMUM)?\s*CAPACITY)\D{0,8}(\d{2,3})\s*%?", up)
    pct = soh.group(1) if soh else None
    if pct is None:
        m = re.search(r"\b(\d{2,3})\s?%", up)
        pct = m.group(1) if m else None
    if pct and 40 <= int(pct) <= 100:
        d.battery_health = pct

    d.color = _best_name(text, COLORS)
    if models:
        name = _best_name(text, [n for _, n in models])
        if name:
            d.model_name = name
            d.model_id = next(i for i, n in models if n == name)
    return d


def read_sticker(raw: bytes, models: list[tuple[int, str]]) -> tuple[StickerData, str]:
    text = read_text(raw)
    return parse(text, models), text
