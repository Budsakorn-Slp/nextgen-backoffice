"""บริษัทผู้ออกเอกสาร (หัวบิล / ใบสรุปรายการซ่อม)

- มีได้หลายบริษัท, บริษัทที่เปิดใช้ 1 บริษัทเป็นค่าเริ่มต้น (เลือกบริษัทอื่นได้ตอนออกเอกสาร)
- โลโก้: ตรวจชนิดจากเนื้อไฟล์ (Pillow) → ย่อ → บันทึกเป็น PNG (Excel ฝังรูป WebP ไม่ได้) ใน storage (R2 / local)
  ฐานข้อมูลเก็บแค่ key; เปลี่ยนโลโก้แล้วลบไฟล์เก่าทิ้ง
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select, update

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import NotFound, ValidationError
from app.extensions import db
from app.modules.settings.models import IssuerCompany
from app.services.storage import get_storage, new_key

FIELDS = ["name", "address", "phone", "tax_id", "is_active", "is_default", "sort_order"]
LOGO_MAX_UPLOAD = 5 * 1024 * 1024
LOGO_MAX_SIDE = 800
LOGO_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP"}

DEFAULT_COMPANY = {  # สร้างให้อัตโนมัติเมื่อยังไม่มีบริษัทเลย (ติดตั้งใหม่)
    "name": "บริษัท เน็กซ์เจน เอ็กซ์เพิร์ต จำกัด",
    "address": "25/3 หมู่ 4 ตำบลบางแม่นาง อำเภอบางใหญ่ จังหวัดนนทบุรี 11140",
    "phone": "082-2189806",
}


@dataclass
class Issuer:
    """ข้อมูลหัวเอกสารที่ใช้ตอนแสดง / ส่งออก (ไม่ผูกกับ session ของฐานข้อมูล)"""
    id: int | None
    name: str
    address: str
    phone: str
    tax_id: str
    logo_key: str | None

    def get(self, key, default=None):  # ให้ใช้แบบ dict ได้เหมือน company เดิม
        return getattr(self, key, default) or default


def _issuer(c: IssuerCompany | None) -> Issuer:
    if c is None:
        return Issuer(None, "", "", "", "", None)
    return Issuer(c.id, c.name, c.address or "", c.phone or "", c.tax_id or "", c.logo_key)


def all_companies(active_only: bool = False) -> list[IssuerCompany]:
    q = select(IssuerCompany).order_by(IssuerCompany.is_default.desc(), IssuerCompany.sort_order, IssuerCompany.name)
    if active_only:
        q = q.where(IssuerCompany.is_active.is_(True))
    return list(db.session.execute(q).scalars())


def get(company_id: int) -> IssuerCompany:
    c = db.session.get(IssuerCompany, company_id)
    if c is None:
        raise NotFound("ไม่พบบริษัท")
    return c


def for_document(company_id: int | None) -> Issuer:
    """บริษัทที่เลือก (ต้องเปิดใช้) หรือบริษัทค่าเริ่มต้น / บริษัทแรกที่เปิดใช้"""
    active = all_companies(active_only=True)
    chosen = next((c for c in active if c.id == company_id), None) if company_id else None
    return _issuer(chosen or (active[0] if active else None))


def ensure_default() -> bool:
    if db.session.execute(select(func.count()).select_from(IssuerCompany)).scalar():
        return False
    db.session.add(IssuerCompany(**DEFAULT_COMPANY, is_default=True, is_active=True, sort_order=0))
    return True


def _clean(data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise ValidationError("กรุณากรอกชื่อบริษัท", field="name")
    if len(name) > 150:
        raise ValidationError("ชื่อบริษัทยาวเกิน 150 ตัวอักษร", field="name")
    address = (data.get("address") or "").strip()
    if len(address) > 500:
        raise ValidationError("ที่อยู่ยาวเกิน 500 ตัวอักษร", field="address")
    phone = (data.get("phone") or "").strip()
    if len(phone) > 50:
        raise ValidationError("เบอร์โทรยาวเกิน 50 ตัวอักษร", field="phone")
    tax_id = re.sub(r"[\s-]", "", data.get("tax_id") or "")
    if tax_id and not re.fullmatch(r"\d{13}", tax_id):
        raise ValidationError("เลขประจำตัวผู้เสียภาษีต้องเป็นตัวเลข 13 หลัก", field="tax_id")
    try:
        sort_order = int(data.get("sort_order") or 0)
    except ValueError:
        sort_order = 0
    return {"name": name, "address": address or None, "phone": phone or None, "tax_id": tax_id or None,
            "is_active": data.get("is_active") in ("1", "on", True), "sort_order": sort_order}


def _name_taken(name: str, exclude_id: int | None = None) -> bool:
    q = select(IssuerCompany.id).where(IssuerCompany.name == name)
    if exclude_id:
        q = q.where(IssuerCompany.id != exclude_id)
    return db.session.execute(q).first() is not None


def _make_default(company: IssuerCompany) -> None:
    db.session.execute(update(IssuerCompany).where(IssuerCompany.id != company.id).values(is_default=False))
    company.is_default = True
    company.is_active = True


def create(data: dict, actor_id: int) -> IssuerCompany:
    values = _clean(data)
    if _name_taken(values["name"]):
        raise ValidationError("มีบริษัทชื่อนี้แล้ว", field="name")
    with transaction():
        first = not db.session.execute(select(func.count()).select_from(IssuerCompany)).scalar()
        c = IssuerCompany(**values, is_default=False)
        db.session.add(c)
        db.session.flush()
        if first or data.get("is_default") in ("1", "on"):
            _make_default(c)
        audit.log(AuditAction.CREATE, "issuer_companies", c.id, after=audit.snapshot(c, FIELDS),
                  summary=f"เพิ่มบริษัทผู้ออกเอกสาร {c.name}", actor_id=actor_id)
    return c


def update_company(company_id: int, data: dict, actor_id: int) -> IssuerCompany:
    c = get(company_id)
    values = _clean(data)
    if _name_taken(values["name"], c.id):
        raise ValidationError("มีบริษัทชื่อนี้แล้ว", field="name")
    if c.is_default and not values["is_active"]:
        raise ValidationError("บริษัทค่าเริ่มต้นปิดใช้ไม่ได้ — ตั้งบริษัทอื่นเป็นค่าเริ่มต้นก่อน", field="is_active")
    with transaction():
        before = audit.snapshot(c, FIELDS)
        for k, v in values.items():
            setattr(c, k, v)
        if data.get("is_default") in ("1", "on") and not c.is_default:
            _make_default(c)
        audit.log(AuditAction.UPDATE, "issuer_companies", c.id, before=before, after=audit.snapshot(c, FIELDS),
                  summary=f"แก้ไขบริษัทผู้ออกเอกสาร {c.name}", actor_id=actor_id)
    return c


def set_default(company_id: int, actor_id: int) -> IssuerCompany:
    c = get(company_id)
    with transaction():
        _make_default(c)
        audit.log(AuditAction.UPDATE, "issuer_companies", c.id, after={"is_default": True},
                  summary=f"ตั้ง {c.name} เป็นบริษัทค่าเริ่มต้น", actor_id=actor_id, only_changes=False)
    return c


def process_logo(raw: bytes) -> bytes:
    if not raw:
        raise ValidationError("ไฟล์ว่างเปล่า", field="logo")
    if len(raw) > LOGO_MAX_UPLOAD:
        raise ValidationError("ไฟล์โลโก้ใหญ่เกิน 5 MB", field="logo")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in LOGO_FORMATS:
                raise ValidationError("โลโก้รองรับ JPG, PNG, WebP", field="logo")
            if probe.width * probe.height > 40_000_000:
                raise ValidationError("รูปมีความละเอียดสูงเกินไป", field="logo")
            probe.verify()
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGBA")
            img.thumbnail((LOGO_MAX_SIDE, LOGO_MAX_SIDE))
            buf = io.BytesIO()
            img.save(buf, "PNG", optimize=True)  # บันทึกใหม่ = ไม่มี EXIF / ข้อมูลแฝง
            return buf.getvalue()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
        raise ValidationError("ไฟล์ไม่ใช่รูปภาพ หรือไฟล์เสีย", field="logo") from e


def set_logo(company_id: int, raw: bytes, actor_id: int) -> IssuerCompany:
    c = get(company_id)
    png = process_logo(raw)
    storage = get_storage()
    key = new_key("company-logos", "png")
    storage.save(key, png, "image/png")
    old = c.logo_key
    try:
        with transaction():
            c.logo_key = key
            audit.log(AuditAction.UPDATE, "issuer_companies", c.id, after={"logo": "เปลี่ยนโลโก้"},
                      summary=f"เปลี่ยนโลโก้ {c.name}", actor_id=actor_id, only_changes=False)
    except Exception:
        storage.delete(key)
        raise
    if old:
        try:
            storage.delete(old)
        except Exception:  # noqa: BLE001 — ไฟล์เก่าลบไม่ได้ไม่ใช่ปัญหาของผู้ใช้
            pass
    return c


def remove_logo(company_id: int, actor_id: int) -> IssuerCompany:
    c = get(company_id)
    old = c.logo_key
    if not old:
        return c
    with transaction():
        c.logo_key = None
        audit.log(AuditAction.UPDATE, "issuer_companies", c.id, after={"logo": "ลบโลโก้"},
                  summary=f"ลบโลโก้ {c.name}", actor_id=actor_id, only_changes=False)
    try:
        get_storage().delete(old)
    except Exception:  # noqa: BLE001
        pass
    return c


def logo_bytes(key: str | None) -> bytes | None:
    if not key:
        return None
    try:
        return get_storage().open(key)
    except Exception:  # noqa: BLE001 — ไฟล์หาย (เช่นเครื่องทดสอบล้างไฟล์) → ใช้โลโก้ตัวอักษรแทน
        return None
