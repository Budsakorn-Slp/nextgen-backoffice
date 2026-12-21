"""อ่านแบบฟอร์มส่งมอบอุปกรณ์ (Device Handover Form – InCover) จากไฟล์ PDF

PDF ที่ระบบออกให้มีข้อความจริง (ไม่ใช่รูปสแกน) → อ่านด้วย pypdf ทีละบรรทัด "หัวข้อ  ค่า"
แล้วจับคู่กับหัวข้อที่รู้จัก · ดึงรูปประกอบ (JPEG) ในเอกสารมาแนบเป็นรูปตอนรับเครื่อง
ไม่เขียน log ข้อความในเอกสาร (มีชื่อ / เบอร์โทรลูกค้า)
"""
from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date

from app.core.exceptions import ValidationError

MAX_BYTES = 15 * 1024 * 1024
MAX_PAGES = 10
MAX_PHOTOS = 12

# (คีย์, ป้ายภาษาไทย, รูปแบบหัวข้อในเอกสาร) — เรียงตามลำดับในแบบฟอร์ม
FIELDS: list[tuple[str, str, str]] = [
    ("handover_date", "วันที่ส่งมอบ", r"\(Handover Date\)"),
    ("partner_company", "บริษัท Partner", r"\(Partner Company\)"),
    ("delivered_by", "ผู้ส่งมอบ", r"\(Delivered By\)"),
    ("received_by", "ผู้รับมอบ", r"\(Received By\)"),
    ("service_request_no", "Service Request No.", r"^Service Request No\.?"),
    ("claim_no", "Claim No.", r"^Claim No\.?"),
    ("customer_name", "ชื่อลูกค้า", r"\(Customer Name\)"),
    ("contact_number", "เบอร์โทรศัพท์", r"\(Contact Number\)"),
    ("coverage_start", "วันที่เริ่มการคุ้มครอง", r"\(Coverage Start\)"),
    ("partner_shop", "ร้านค้า Partner", r"\(Partner Shop Name\)"),
    ("service_number", "เลขที่สัญญาบริการ (Service Number)", r"\(Service Number\)"),
    ("hire_purchase_no", "เลขที่สัญญาเช่าซื้อ", r"\(Hire Purchase Agreement No\.?\)"),
    ("device_type", "ประเภทอุปกรณ์", r"\(Device Type\)"),
    ("brand", "ยี่ห้อ", r"\(Brand\)"),
    ("model", "รุ่น", r"\(Model\)"),
    ("color", "สี", r"\(Color\)"),
    ("capacity", "ความจุ", r"^ความจุ"),
    ("serial", "Serial Number", r"^Serial Number"),
    ("imei", "IMEI / IMEI 2", r"^IMEI\s*/\s*IMEI\s*2"),
    ("device_category", "ประเภทเครื่อง", r"^ประเภทเครื่อง(?!การ)"),
    ("condition", "สภาพอุปกรณ์ก่อนส่งมอบ", r"\(Device Condition\)"),
    ("issue", "อาการเสีย / รายละเอียดปัญหา", r"\(Issue Description\)"),
]
LABELS = {k: label for k, label, _ in FIELDS}
_PATTERNS = [(k, re.compile(p)) for k, _, p in FIELDS]
_STOP = re.compile(r"^(\d+\.\s|รายการ\s+รายละเอียด|☐|รูปภาพประกอบ)")
# pypdf แยกสระ/วรรณยุกต์ออกจากพยัญชนะด้วยช่องว่าง (เช่น "ด ำเนินการ", "จอช ้ำ") → ต่อกลับ
_THAI_MARK = re.compile(r"\s+(?=[ัำ-ฺ็-๎])")


@dataclass
class Handover:
    fields: dict[str, str]
    photos: list[tuple[str, bytes]] = field(default_factory=list)

    def get(self, key: str) -> str:
        return self.fields.get(key, "")

    @property
    def imeis(self) -> list[str]:
        return re.findall(r"(?<!\d)\d{15}(?!\d)", self.get("imei"))

    @property
    def handover_day(self) -> date | None:
        return parse_day(self.get("handover_date"))


def clean(text: str) -> str:
    text = _THAI_MARK.sub("", text or "")
    text = " ".join(text.split())
    return "" if text in {"-", "–", "—"} else text


def parse_day(text: str) -> date | None:
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", (text or "").strip())
    if not m:
        return None
    d, mo, y = (int(x) for x in m.groups())
    if y > 2400:
        y -= 543
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def parse_text(text: str) -> dict[str, str]:
    """ข้อความทั้งเอกสาร → {คีย์: ค่า} (บรรทัดถัดไปที่ไม่ใช่หัวข้อใหม่ = ค่าต่อจากบรรทัดก่อน)"""
    out: dict[str, str] = {}
    current = None
    for raw in (text or "").splitlines():
        line = clean(raw)
        if not line:
            continue
        hit = None
        for key, pat in _PATTERNS:
            m = pat.search(line)
            if m and key not in out:
                hit = (key, line[m.end():])
                break
        if hit:
            current = hit[0]
            out[current] = clean(hit[1])
        elif current and not _STOP.match(line) and len(out) < len(FIELDS):
            if current in {"issue", "condition", "customer_name", "partner_shop"}:
                out[current] = clean(f"{out[current]} {line}")
            else:
                current = None
        else:
            current = None
    if out.get("contact_number"):
        out["contact_number"] = out["contact_number"].lstrip("=").strip()
    if out.get("serial"):
        out["serial"] = re.sub(r"\s", "", out["serial"]).upper()
    return {k: out[k] for k, _, _ in FIELDS if out.get(k)}


def read(raw: bytes) -> Handover:
    """เนื้อไฟล์ PDF → Handover — ไม่ใช่ PDF / อ่านไม่ได้ / ไม่ใช่แบบฟอร์มส่งมอบ → ValidationError"""
    if not raw or not raw.startswith(b"%PDF"):
        raise ValidationError("ไฟล์นี้ไม่ใช่ PDF")
    if len(raw) > MAX_BYTES:
        raise ValidationError(f"PDF ใหญ่เกิน {MAX_BYTES // (1024 * 1024)} MB")
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise ValidationError("PDF นี้ใส่รหัสผ่านไว้ อ่านไม่ได้")
        pages = reader.pages[:MAX_PAGES]
        text = "\n".join(p.extract_text() or "" for p in pages)
    except ValidationError:
        raise
    except Exception as e:  # ไฟล์เสีย / โครงสร้างแปลก
        raise ValidationError("อ่านไฟล์ PDF ไม่ได้ ไฟล์อาจเสีย") from e
    fields = parse_text(text)
    if not (fields.get("serial") or fields.get("imei") or fields.get("model")):
        if not text.strip():
            raise ValidationError("ไม่พบข้อมูลเครื่องในเอกสาร — PDF นี้เป็นภาพสแกน ไม่มีตัวหนังสือให้อ่าน "
                                  "ใช้ไฟล์ PDF ต้นฉบับ หรือรับเครื่องที่แท็บ \"เพิ่มทีละเครื่อง\"")
        raise ValidationError("ไม่พบข้อมูลเครื่องในเอกสาร — ไม่มีหัวข้อ รุ่น (Model), Serial Number หรือ IMEI ตามแบบฟอร์มส่งมอบอุปกรณ์ "
                              "(Device Handover Form) ถ้าเป็นตารางหลายเครื่อง ให้ส่งเป็น Excel หรือ CSV")
    return Handover(fields, _photos(pages))


def _photos(pages) -> list[tuple[str, bytes]]:
    """รูปประกอบ: เฉพาะ JPEG (โลโก้หัวกระดาษเป็น PNG) ไม่ซ้ำ ไม่เล็กเกินไป"""
    out, seen = [], set()
    for page in pages:
        try:
            images = list(page.images)
        except Exception:  # pragma: no cover - รูปบางแบบ pypdf อ่านไม่ได้ ข้ามไป
            continue
        for img in images:
            data = img.data
            if not data.startswith(b"\xff\xd8") or len(data) < 2048:
                continue
            digest = hashlib.sha1(data, usedforsecurity=False).hexdigest()  # ใช้ตัดรูปซ้ำเท่านั้น
            if digest in seen:
                continue
            seen.add(digest)
            out.append((f"handover-{len(out) + 1}.jpg", data))
            if len(out) >= MAX_PHOTOS:
                return out
    return out
