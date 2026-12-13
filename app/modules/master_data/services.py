"""Master Data: ยี่ห้อ / รุ่น — ไม่มีการลบ ใช้ Active/Inactive"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import DuplicateError, NotFound, ValidationError
from app.extensions import db
from app.modules.master_data.models import Brand, DeviceModel

AUDIT_FIELDS = ["name", "sort_order", "is_active"]

DEFAULT_MODELS = {
    "Apple": [
        "iPhone 12 mini", "iPhone 12", "iPhone 12 Pro", "iPhone 12 Pro Max",
        "iPhone 13 mini", "iPhone 13", "iPhone 13 Pro", "iPhone 13 Pro Max",
        "iPhone 14", "iPhone 14 Plus", "iPhone 14 Pro", "iPhone 14 Pro Max",
        "iPhone 15", "iPhone 15 Plus", "iPhone 15 Pro", "iPhone 15 Pro Max",
        "iPhone 16", "iPhone 16 Plus", "iPhone 16 Pro", "iPhone 16 Pro Max",
        "iPhone 17", "iPhone 17 Air", "iPhone 17 Pro", "iPhone 17 Pro Max",
    ]
}


def brands(active_only: bool = False) -> list[Brand]:
    stmt = select(Brand).order_by(Brand.sort_order, Brand.name)
    if active_only:
        stmt = stmt.where(Brand.is_active.is_(True))
    return list(db.session.execute(stmt).scalars())


def models(brand_id: int | None = None, active_only: bool = False) -> list[DeviceModel]:
    stmt = select(DeviceModel).order_by(DeviceModel.brand_id, DeviceModel.sort_order, DeviceModel.name)
    if brand_id:
        stmt = stmt.where(DeviceModel.brand_id == brand_id)
    if active_only:
        stmt = stmt.where(DeviceModel.is_active.is_(True))
    return list(db.session.execute(stmt).scalars())


def _name(value: str | None) -> str:
    name = " ".join((value or "").split())
    if not name or len(name) > 100:
        raise ValidationError("กรุณากรอกชื่อ (ไม่เกิน 100 ตัวอักษร)", field="name")
    return name


def _next_order(column, *where) -> int:
    return (db.session.execute(select(func.max(column)).where(*where)).scalar() or 0) + 10


def _create(entity, entity_type: str, label: str):
    try:
        with transaction():
            db.session.add(entity)
            db.session.flush()
            audit.log(AuditAction.CREATE, entity_type, entity.id, after=audit.snapshot(entity, AUDIT_FIELDS),
                      summary=f"เพิ่ม{label} {entity.name}", only_changes=False)
    except IntegrityError as e:
        raise DuplicateError(f"มี{label}ชื่อนี้อยู่แล้ว", field="name") from e
    return entity


def create_brand(name: str) -> Brand:
    return _create(Brand(name=_name(name), sort_order=_next_order(Brand.sort_order)), "brand", "ยี่ห้อ")


def create_model(brand_id: int, name: str) -> DeviceModel:
    if db.session.get(Brand, brand_id) is None:
        raise ValidationError("กรุณาเลือกยี่ห้อ", field="brand_id")
    order = _next_order(DeviceModel.sort_order, DeviceModel.brand_id == brand_id)
    return _create(DeviceModel(brand_id=brand_id, name=_name(name), sort_order=order), "device_model", "รุ่น")


def _update(cls, entity_type: str, label: str, entity_id: int, name: str, is_active: bool):
    try:
        with transaction():
            entity = db.session.get(cls, entity_id)
            if entity is None:
                raise NotFound(f"ไม่พบ{label}")
            before = audit.snapshot(entity, AUDIT_FIELDS)
            entity.name = _name(name)
            entity.is_active = is_active
            db.session.flush()
            audit.log(AuditAction.UPDATE, entity_type, entity.id, before=before,
                      after=audit.snapshot(entity, AUDIT_FIELDS), summary=f"แก้ไข{label} {entity.name}")
    except IntegrityError as e:
        raise DuplicateError(f"มี{label}ชื่อนี้อยู่แล้ว", field="name") from e
    return entity


def update_brand(brand_id: int, name: str, is_active: bool) -> Brand:
    return _update(Brand, "brand", "ยี่ห้อ", brand_id, name, is_active)


def update_model(model_id: int, name: str, is_active: bool) -> DeviceModel:
    return _update(DeviceModel, "device_model", "รุ่น", model_id, name, is_active)


def seed_defaults() -> int:
    """เพิ่มยี่ห้อ/รุ่นเริ่มต้น เฉพาะยี่ห้อที่ยังไม่มีในระบบ (ไม่ทับข้อมูลที่ Admin แก้แล้ว)"""
    added = 0
    with transaction():
        for b_order, (brand_name, names) in enumerate(DEFAULT_MODELS.items()):
            if db.session.execute(select(Brand.id).where(Brand.name == brand_name)).first():
                continue
            brand = Brand(name=brand_name, sort_order=(b_order + 1) * 10)
            db.session.add(brand)
            db.session.flush()
            for i, name in enumerate(names):
                db.session.add(DeviceModel(brand_id=brand.id, name=name, sort_order=(i + 1) * 10))
                added += 1
    return added
