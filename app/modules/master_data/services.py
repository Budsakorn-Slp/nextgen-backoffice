"""Master Data: ยี่ห้อ / รุ่น — ไม่มีการลบ ใช้ Active/Inactive"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import DuplicateError, NotFound, ValidationError
from app.extensions import db
from app.modules.master_data.models import (Brand, ConditionCheck, DeviceModel, FaultType, ModelFaultPrice,
                                            QcPerson, RepairShop, RepairStatus)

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


def _seed_brands() -> int:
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


def seed_defaults() -> int:
    """seed ข้อมูลตั้งต้นทั้งหมด (เรียกซ้ำได้ ไม่ทับของเดิม) คืนจำนวนรุ่นที่เพิ่ม"""
    added = _seed_brands()
    seed_statuses()
    _seed_named(FaultType, DEFAULT_FAULTS)
    if _seed_named(ConditionCheck, DEFAULT_CONDITIONS):
        _link_default_conditions()
    _seed_named(RepairShop, DEFAULT_SHOPS)
    return added


# ---------------------------------------------------------------- ร้านซ่อม / อาการเสีย
DEFAULT_SHOPS = ["YB"]
# ตรงกับรายการในใบราคา YB (data/price_lists/yb_2569.csv) + อาการที่ไม่มีราคากลาง
DEFAULT_FAULTS = [
    "เปลี่ยนกระจกจอ (ลอกจอ)", "เปลี่ยนหน้าจอ", "เปลี่ยนบอดี้", "เปลี่ยนแบตเตอรี่", "เปลี่ยนกระจกหลัง",
    "เปลี่ยนกระจกกล้องหลัง", "เปลี่ยนกล้องหน้า", "เปลี่ยนสแกนใบหน้า", "เปลี่ยนกล้องหลัง", "เปลี่ยนพอร์ตชาร์จ",
    "เปลี่ยนถาดซิม", "ซ่อมบอร์ด เสียหายน้อย (ไม่เปลี่ยนอะไหล่)",
    "ซ่อมบอร์ด เสียหายปานกลาง (Connector, Flash, ROM, RAM, Touch IC, เปลี่ยนอะไหล่)",
    "ซ่อมบอร์ด เสียหายหนัก (เปลี่ยนยกบอร์ด)", "ลำโพง / ไมค์", "ปุ่มกด", "ตกน้ำ", "อื่น ๆ",
]
NAMED = {"shop": (RepairShop, "ร้านซ่อม"), "fault": (FaultType, "อาการเสีย"),
         "condition": (ConditionCheck, "สภาพเครื่องที่ตรวจพบ"), "qc": (QcPerson, "คนรับงาน/QC")}
DEFAULT_CONDITIONS = [
    "หน้าจอเบิร์น", "จอแตก", "จอ/ฝาหลังแตก", "Body มีรอย", "ติด iCloud", "Face ID / Touch ID ใช้ไม่ได้",
    "พอร์ตชาร์จมีปัญหา", "กล้องไม่โฟกัส", "ลำโพง/ไมโครโฟนมีปัญหา", "ปุ่มกดใช้งานไม่ได้", "เครื่องค้างบ่อย",
    "เครื่องเปิดไม่ติด",
]


# อาการเริ่มต้น → รายการในใบราคา YB (เหมือนใน migration 7d2e4c1a9f30)
DEFAULT_CONDITION_LINKS = {
    "หน้าจอเบิร์น": "เปลี่ยนหน้าจอ", "จอแตก": "เปลี่ยนหน้าจอ", "จอ/ฝาหลังแตก": "เปลี่ยนกระจกหลัง",
    "Face ID / Touch ID ใช้ไม่ได้": "เปลี่ยนสแกนใบหน้า", "พอร์ตชาร์จมีปัญหา": "เปลี่ยนพอร์ตชาร์จ",
    "กล้องไม่โฟกัส": "เปลี่ยนกล้องหลัง", "ลำโพง/ไมโครโฟนมีปัญหา": "ลำโพง / ไมค์", "ปุ่มกดใช้งานไม่ได้": "ปุ่มกด",
}


def _seed_named(cls, names: list[str]) -> bool:
    with transaction():
        if db.session.execute(select(func.count(cls.id))).scalar_one():
            return False
        for i, name in enumerate(names):
            db.session.add(cls(name=name, sort_order=(i + 1) * 10))
    return True


def _link_default_conditions() -> None:
    with transaction():
        faults = {f.name: f.id for f in db.session.execute(select(FaultType)).scalars()}
        for c in db.session.execute(select(ConditionCheck)).scalars():
            fault = DEFAULT_CONDITION_LINKS.get(c.name)
            if fault in faults and c.fault_type_id is None:
                c.fault_type_id = faults[fault]


def set_condition_fault(condition_id: int, fault_type_id: int | None) -> ConditionCheck:
    """ผูก/เลิกผูก อาการ → รายการซ่อมในใบราคา"""
    with transaction():
        cond = db.session.get(ConditionCheck, condition_id)
        if cond is None:
            raise NotFound("ไม่พบอาการ")
        if fault_type_id is not None:
            fault = db.session.get(FaultType, fault_type_id)
            if fault is None or not fault.is_active:
                raise ValidationError("รายการซ่อมไม่ถูกต้อง")
        before = {"fault_type_id": cond.fault_type_id}
        cond.fault_type_id = fault_type_id
        db.session.flush()
        audit.log(AuditAction.UPDATE, "condition_check", cond.id, before=before,
                  after={"fault_type_id": fault_type_id}, summary=f"ผูกราคาอาการ {cond.name}")
    return cond


def condition_faults(names: list[str]) -> list[int]:
    """อาการที่ติ๊ก → fault_type_id ที่ผูกไว้ (ไม่ซ้ำ ตามลำดับที่ติ๊ก)"""
    if not names:
        return []
    rows = db.session.execute(select(ConditionCheck.name, ConditionCheck.fault_type_id)
                              .where(ConditionCheck.name.in_(names), ConditionCheck.fault_type_id.is_not(None)))
    by_name = dict(rows.all())
    out: list[int] = []
    for n in names:
        f = by_name.get(n)
        if f and f not in out:
            out.append(f)
    return out


def named_list(kind: str, active_only: bool = False) -> list:
    cls, _ = NAMED[kind]
    stmt = select(cls).order_by(cls.sort_order, cls.name)
    if active_only:
        stmt = stmt.where(cls.is_active.is_(True))
    return list(db.session.execute(stmt).scalars())


def create_named(kind: str, name: str):
    cls, label = NAMED[kind]
    return _create(cls(name=_name(name), sort_order=_next_order(cls.sort_order)), cls.__tablename__, label)


def update_named(kind: str, entity_id: int, name: str, is_active: bool):
    cls, label = NAMED[kind]
    return _update(cls, cls.__tablename__, label, entity_id, name, is_active)


# ---------------------------------------------------------------- ราคาตามรุ่น × อาการ
def parse_price(value) -> Decimal | None:
    text = str(value if value is not None else "").replace(",", "").strip()
    if not text:
        return None
    try:
        price = Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation as e:
        raise ValidationError("ราคาต้องเป็นตัวเลข") from e
    if price < 0 or price >= Decimal("10000000"):
        raise ValidationError("ราคาต้องอยู่ระหว่าง 0 – 9,999,999.99")
    return price


def prices_for_fault(fault_type_id: int) -> dict[int, Decimal]:
    rows = db.session.execute(
        select(ModelFaultPrice.model_id, ModelFaultPrice.price).where(ModelFaultPrice.fault_type_id == fault_type_id)
    )
    return {m: p for m, p in rows}


def price_map(model_id: int | None) -> dict[int, str]:
    """ราคาแนะนำของรุ่นหนึ่ง {fault_type_id: "1500.00"} สำหรับหน้ารับเครื่อง"""
    if not model_id:
        return {}
    rows = db.session.execute(
        select(ModelFaultPrice.fault_type_id, ModelFaultPrice.price).where(ModelFaultPrice.model_id == model_id)
    )
    return {f: str(p) for f, p in rows}


def save_prices(fault_type_id: int, raw: dict[int, str], actor_id: int | None) -> int:
    """บันทึกราคาของอาการหนึ่งหลายรุ่นพร้อมกัน ช่องว่าง = ลบราคา คืนจำนวนรุ่นที่เปลี่ยน"""
    fault = db.session.get(FaultType, fault_type_id)
    if fault is None:
        raise NotFound("ไม่พบอาการเสีย")
    wanted = {int(m): parse_price(v) for m, v in raw.items()}
    valid = set(db.session.execute(select(DeviceModel.id).where(DeviceModel.id.in_(wanted))).scalars())
    with transaction():
        current = {
            p.model_id: p for p in db.session.execute(
                select(ModelFaultPrice).where(ModelFaultPrice.fault_type_id == fault.id,
                                              ModelFaultPrice.model_id.in_(valid)).with_for_update()
            ).scalars()
        }
        before, after = {}, {}
        for model_id in valid:
            new, row = wanted[model_id], current.get(model_id)
            old = row.price if row else None
            if old == new:
                continue
            before[str(model_id)], after[str(model_id)] = old, new
            if new is None:
                db.session.delete(row)
            elif row:
                row.price, row.updated_by_id = new, actor_id
            else:
                db.session.add(ModelFaultPrice(model_id=model_id, fault_type_id=fault.id, price=new,
                                               updated_by_id=actor_id))
        if after:
            audit.log(AuditAction.UPDATE, "model_fault_price", fault.id, before=before, after=after,
                      summary=f"แก้ราคาซ่อม '{fault.name}' {len(after)} รุ่น", actor_id=actor_id, only_changes=False)
    return len(after)


# ---------------------------------------------------------------- สถานะงานซ่อม
STATUS_COLORS = {
    "secondary": "เทา", "primary": "น้ำเงิน", "info": "ฟ้า", "warning": "เหลือง",
    "orange": "ส้ม", "success": "เขียว", "danger": "แดง", "dark": "ดำ",
}
DEFAULT_STATUSES = [
    # code, name, color, initial, closed
    ("RECEIVED", "รับเครื่องแล้ว", "info", True, False),
    ("REPAIRING", "กำลังซ่อม", "primary", False, False),
    ("WAIT_APPROVAL", "รออนุมัติราคา", "warning", False, False),
    ("WAIT_PARTS", "รออะไหล่", "orange", False, False),
    ("CLOSED_PASS", "ซ่อมสำเร็จ / ปิดงาน", "success", False, True),
    ("CLOSED_FAIL", "ซ่อมไม่สำเร็จ / ปิดงาน", "danger", False, True),
]
STATUS_FIELDS = ["code", "name", "color", "sort_order", "is_closed", "is_active"]


def seed_statuses() -> int:
    added = 0
    with transaction():
        existing = set(db.session.execute(select(RepairStatus.code)).scalars())
        for i, (code, name, color, initial, closed) in enumerate(DEFAULT_STATUSES):
            if code not in existing:
                db.session.add(RepairStatus(code=code, name=name, color=color, sort_order=(i + 1) * 10,
                                            is_initial=initial, is_closed=closed, is_system=True))
                added += 1
    return added


def statuses(active_only: bool = False) -> list[RepairStatus]:
    stmt = select(RepairStatus).order_by(RepairStatus.sort_order, RepairStatus.id)
    if active_only:
        stmt = stmt.where(RepairStatus.is_active.is_(True))
    return list(db.session.execute(stmt).scalars())


def initial_status() -> RepairStatus:
    status = db.session.execute(select(RepairStatus).where(RepairStatus.is_initial.is_(True))).scalars().first()
    if status is None:
        raise ValidationError("ยังไม่ได้ตั้งค่าสถานะเริ่มต้น (รัน flask rbac sync)")
    return status


def _status_values(name: str, color: str, sort_order) -> dict:
    if color not in STATUS_COLORS:
        raise ValidationError("สีไม่ถูกต้อง", field="color")
    try:
        order = int(sort_order)
    except (TypeError, ValueError) as e:
        raise ValidationError("ลำดับต้องเป็นตัวเลข", field="sort_order") from e
    return {"name": _name(name), "color": color, "sort_order": order}


def create_status(code: str, name: str, color: str, is_closed: bool, actor_id: int) -> RepairStatus:
    code = (code or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,29}", code):
        raise ValidationError("รหัสใช้ A-Z, 0-9, _ (2–30 ตัว)", field="code")
    values = _status_values(name, color, _next_order(RepairStatus.sort_order))
    try:
        with transaction():
            status = RepairStatus(code=code, is_closed=is_closed, **values)
            db.session.add(status)
            db.session.flush()
            audit.log(AuditAction.CREATE, "repair_status", status.id, after=audit.snapshot(status, STATUS_FIELDS),
                      summary=f"เพิ่มสถานะ {code}", only_changes=False, actor_id=actor_id)
    except IntegrityError as e:
        raise DuplicateError("มีรหัสสถานะนี้อยู่แล้ว", field="code") from e
    return status


def update_status(status_id: int, name: str, color: str, sort_order, is_active: bool, actor_id: int) -> RepairStatus:
    values = _status_values(name, color, sort_order)
    with transaction():
        status = db.session.get(RepairStatus, status_id)
        if status is None:
            raise NotFound("ไม่พบสถานะ")
        if status.is_system and not is_active:
            raise ValidationError("สถานะของระบบปิดใช้งานไม่ได้")
        before = audit.snapshot(status, STATUS_FIELDS)
        for k, v in values.items():
            setattr(status, k, v)
        status.is_active = is_active
        db.session.flush()
        audit.log(AuditAction.UPDATE, "repair_status", status.id, before=before,
                  after=audit.snapshot(status, STATUS_FIELDS), summary=f"แก้ไขสถานะ {status.code}", actor_id=actor_id)
    return status


def load_price_list(rows: list[list[str]], actor_id: int | None = None, brand_name: str = "Apple") -> dict:
    """นำเข้าตารางราคา: แถวแรก = หัวคอลัมน์ (รายการ, ชื่อรุ่น...), แถวถัดไป = ชื่ออาการ + ราคาแต่ละรุ่น

    - อาการที่ยังไม่มีจะถูกสร้างใหม่, รุ่นต้องมีอยู่แล้ว (ชื่อตรงกัน) ไม่งั้นแจ้ง error ทั้งไฟล์
    - ตรวจทั้งไฟล์ก่อน ถ้ามีค่าผิดจะไม่บันทึกอะไรเลย
    """
    if len(rows) < 2:
        raise ValidationError("ไฟล์ราคาว่างเปล่า")
    header = [h.strip() for h in rows[0][1:]]
    brand = db.session.execute(select(Brand).where(Brand.name == brand_name)).scalar_one_or_none()
    if brand is None:
        raise ValidationError(f"ไม่พบยี่ห้อ {brand_name}")
    by_name = {m.name: m.id for m in models(brand.id)}
    missing = [h for h in header if h not in by_name]
    if missing:
        raise ValidationError("ไม่พบรุ่น: " + ", ".join(missing))
    parsed = []
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        name = _name(row[0])
        values = row[1:] + [""] * (len(header) - len(row) + 1)
        try:
            prices = {by_name[h]: parse_price(v) for h, v in zip(header, values)}
        except ValidationError as e:
            raise ValidationError(f"{name}: {e.message}") from e
        parsed.append((name, prices))

    result = {"faults_added": 0, "prices_changed": 0}
    for name, prices in parsed:
        fault = db.session.execute(select(FaultType).where(FaultType.name == name)).scalar_one_or_none()
        if fault is None:
            fault = _create(FaultType(name=name, sort_order=_next_order(FaultType.sort_order)), "fault_types",
                            "อาการเสีย")
            result["faults_added"] += 1
        result["prices_changed"] += save_prices(
            fault.id, {m: ("" if p is None else str(p)) for m, p in prices.items()}, actor_id)
    return result


def price_matrix() -> dict[int, dict[int, str]]:
    """ราคาทุกรุ่น {model_id: {fault_type_id: "1500"}} — หน้ารับเครื่องใช้เปลี่ยนราคาทันทีเมื่อเลือกรุ่น"""
    out: dict[int, dict[int, str]] = {}
    for model_id, fault_id, price in db.session.execute(
            select(ModelFaultPrice.model_id, ModelFaultPrice.fault_type_id, ModelFaultPrice.price)):
        out.setdefault(model_id, {})[fault_id] = f"{price:.0f}" if price == price.to_integral() else str(price)
    return out
