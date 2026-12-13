"""Device service: บันทึกอุปกรณ์ + ดัชนีค้นหา ใน transaction เดียวกัน"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy import Select, or_, select

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import NotFound, ValidationError
from app.core.normalize import imei_problem, normalize_imei, normalize_ref, normalize_serial
from app.core.warnings import Warn, require_ack
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.devices.models import Device, DeviceIdentifier
from app.modules.master_data.models import Brand, DeviceModel

CAPACITIES = ["64GB", "128GB", "256GB", "512GB", "1TB", "2TB"]


@dataclass
class DeviceData:
    brand_id: int
    model_id: int | None = None
    model_text: str | None = None
    capacity: str | None = None
    model_number: str | None = None
    color: str | None = None
    imei1: str | None = None
    imei2: str | None = None
    serial_number: str | None = None
    tag_code: str | None = None
    note: str | None = None


AUDIT_FIELDS = ["customer_id", "is_active", *DeviceData.__dataclass_fields__]


def _clean(data: DeviceData) -> dict:
    values = asdict(data)
    for key, value in values.items():
        if isinstance(value, str):
            values[key] = value.strip() or None
    brand = db.session.get(Brand, values["brand_id"] or 0)
    if brand is None:
        raise ValidationError("กรุณาเลือกยี่ห้อ", field="brand_id")
    values["model_id"] = values["model_id"] or None
    if values["model_id"]:
        model = db.session.get(DeviceModel, values["model_id"])
        if model is None or model.brand_id != brand.id:
            raise ValidationError("รุ่นไม่ตรงกับยี่ห้อที่เลือก", field="model_id")
        values["model_text"] = None
    elif not values["model_text"]:
        raise ValidationError("กรุณาเลือกรุ่น หรือพิมพ์ชื่อรุ่น", field="model_id")

    for key in ("imei1", "imei2"):
        if values[key]:
            values[key] = normalize_imei(values[key])
            if not values[key] or len(values[key]) > 20:
                raise ValidationError("IMEI ต้องเป็นตัวเลข", field=key)
    if values["imei1"] and values["imei1"] == values["imei2"]:
        raise ValidationError("IMEI 1 และ IMEI 2 ต้องไม่เหมือนกัน", field="imei2")
    return values


def _identifiers(values: dict) -> list[tuple[str, str]]:
    pairs = [("IMEI", values["imei1"]), ("IMEI", values["imei2"]),
             ("SERIAL", normalize_serial(values["serial_number"])), ("TAG", normalize_ref(values["tag_code"]))]
    return list(dict.fromkeys((t, v) for t, v in pairs if v))


def _warnings(values: dict, exclude_id: int | None) -> list[Warn]:
    warnings: list[Warn] = []
    for key, label in (("imei1", "IMEI 1"), ("imei2", "IMEI 2")):
        problem = imei_problem(values[key])
        if problem:
            warnings.append(Warn(f"imei:{values[key]}", f"{label}: {problem}"))
    matches = [v for t, v in _identifiers(values) if t != "TAG"]
    if matches:
        stmt = (
            select(Device, DeviceIdentifier.value_normalized)
            .join(DeviceIdentifier, DeviceIdentifier.device_id == Device.id)
            .where(DeviceIdentifier.value_normalized.in_(matches), DeviceIdentifier.id_type.in_(["IMEI", "SERIAL"]))
            .limit(10)
        )
        if exclude_id:
            stmt = stmt.where(Device.id != exclude_id)
        for device, value in db.session.execute(stmt).unique():
            warnings.append(Warn(f"dup:{device.id}:{value}",
                                 f"{value} ตรงกับเครื่อง {device.title} ของ {device.customer.full_name}",
                                 f"/devices/{device.id}"))
    return warnings


def _sync_identifiers(device: Device, values: dict) -> None:
    wanted = set(_identifiers(values))
    current = {(i.id_type, i.value_normalized): i for i in device.identifiers}
    for key in set(current) - wanted:
        device.identifiers.remove(current[key])
    for id_type, value in wanted - set(current):
        device.identifiers.append(DeviceIdentifier(id_type=id_type, value_normalized=value))


def get(device_id: int) -> Device | None:
    return db.session.get(Device, device_id)


def for_customer(customer_id: int) -> list[Device]:
    return list(db.session.execute(
        select(Device).where(Device.customer_id == customer_id).order_by(Device.is_active.desc(), Device.id.desc())
    ).scalars())


def search_stmt(q: str | None = None, brand_id: int | None = None, model_id: int | None = None) -> Select:
    stmt = select(Device).join(Customer, Customer.id == Device.customer_id)
    q = (q or "").strip()
    if q:
        conditions = [Customer.full_name.contains(q, autoescape=True),
                      Customer.customer_code.startswith(q, autoescape=True),
                      Device.model_text.contains(q, autoescape=True),
                      Device.model_id.in_(select(DeviceModel.id).where(DeviceModel.name.contains(q, autoescape=True)))]
        ident = normalize_serial(q)
        if ident and len(ident) >= 4:
            conditions.append(Device.id.in_(
                select(DeviceIdentifier.device_id).where(DeviceIdentifier.value_normalized.contains(ident))
            ))
        stmt = stmt.where(or_(*conditions))
    if brand_id:
        stmt = stmt.where(Device.brand_id == brand_id)
    if model_id:
        stmt = stmt.where(Device.model_id == model_id)
    return stmt.order_by(Device.id.desc())


def create_device(customer_id: int, data: DeviceData, actor_id: int, acked: set[str] | None = None) -> Device:
    values = _clean(data)
    with transaction():
        customer = db.session.get(Customer, customer_id)
        if customer is None:
            raise NotFound("ไม่พบลูกค้า")
        if not customer.is_active:
            raise ValidationError("ลูกค้ารายนี้ถูกปิดการใช้งาน")
        require_ack(_warnings(values, None), acked or set())
        device = Device(**values, customer_id=customer.id, is_active=True,
                        created_by_id=actor_id, updated_by_id=actor_id)
        _sync_identifiers(device, values)
        db.session.add(device)
        db.session.flush()
        audit.log(AuditAction.CREATE, "device", device.id, after=audit.snapshot(device, AUDIT_FIELDS),
                  summary=f"เพิ่มอุปกรณ์ของ {customer.customer_code}", only_changes=False, actor_id=actor_id)
    return device


def _locked(device_id: int) -> Device:
    device = db.session.execute(
        select(Device).where(Device.id == device_id).with_for_update()
    ).unique().scalar_one_or_none()
    if device is None:
        raise NotFound("ไม่พบอุปกรณ์")
    return device


def update_device(device_id: int, data: DeviceData, actor_id: int, acked: set[str] | None = None) -> Device:
    values = _clean(data)
    with transaction():
        device = _locked(device_id)
        old = {k: getattr(device, k) for k in ("imei1", "imei2", "serial_number", "tag_code")}
        if _identifiers(old) != _identifiers(values):
            require_ack(_warnings(values, device.id), acked or set())
        before = audit.snapshot(device, AUDIT_FIELDS)
        for key, value in values.items():
            setattr(device, key, value)
        device.updated_by_id = actor_id
        _sync_identifiers(device, values)
        db.session.flush()
        audit.log(AuditAction.UPDATE, "device", device.id, before=before,
                  after=audit.snapshot(device, AUDIT_FIELDS), summary=f"แก้ไขอุปกรณ์ #{device.id}",
                  actor_id=actor_id)
    return device


def transfer(device_id: int, new_customer_id: int, actor_id: int) -> Device:
    with transaction():
        device = _locked(device_id)
        customer = db.session.get(Customer, new_customer_id)
        if customer is None or not customer.is_active:
            raise ValidationError("กรุณาเลือกลูกค้าที่ใช้งานอยู่")
        if customer.id == device.customer_id:
            raise ValidationError("อุปกรณ์เป็นของลูกค้ารายนี้อยู่แล้ว")
        old_id = device.customer_id
        device.customer = customer
        device.updated_by_id = actor_id
        audit.log(AuditAction.UPDATE, "device", device.id, before={"customer_id": old_id},
                  after={"customer_id": customer.id},
                  summary=f"ย้ายอุปกรณ์ #{device.id} ไปยัง {customer.customer_code}", actor_id=actor_id)
    return device


def set_active(device_id: int, active: bool, actor_id: int) -> Device:
    with transaction():
        device = _locked(device_id)
        if device.is_active != active:
            device.is_active = active
            device.updated_by_id = actor_id
            audit.log(AuditAction.ACTIVATE if active else AuditAction.DEACTIVATE, "device", device.id,
                      before={"is_active": not active}, after={"is_active": active},
                      summary=f"{'เปิด' if active else 'ปิด'}การใช้งานอุปกรณ์ #{device.id}", actor_id=actor_id)
    return device
