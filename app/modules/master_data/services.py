"""Master Data: ยี่ห้อ / รุ่น — ไม่มีการลบ ใช้ Active/Inactive"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import atomic, transaction
from app.core.exceptions import DuplicateError, NotFound, ValidationError
from app.extensions import db
from app.modules.master_data.models import (Closer, Brand, ConditionCheck, DeviceModel, FaultType, ModelFaultPrice,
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
         "condition": (ConditionCheck, "สภาพเครื่องที่ตรวจพบ"), "qc": (QcPerson, "คนรับงาน/QC"),
         "closer": (Closer, "คนปิดงาน")}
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
            extra = {"code": f"R{i + 1:03d}"} if cls is FaultType else {}
            db.session.add(cls(name=name, sort_order=(i + 1) * 10, **extra))
    return True


# ---------------------------------------------------------------- รหัสอ้างอิงรายการซ่อม
_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{0,19}$")


def next_fault_code() -> str:
    """รหัสถัดไปแบบ R001, R002 … (ข้ามรหัสที่ผู้ใช้ตั้งเองรูปแบบอื่น)"""
    used = [int(c[1:]) for c in db.session.execute(select(FaultType.code)).scalars() if re.fullmatch(r"R\d{3,}", c)]
    return f"R{(max(used) + 1) if used else 1:03d}"


def _fault_code(value: str | None) -> str:
    code = (value or "").strip().upper()
    if not code:
        return next_fault_code()
    if not _CODE_RE.match(code):
        raise ValidationError("รหัสอ้างอิงใช้ได้เฉพาะ A-Z 0-9 และ - (ไม่เกิน 20 ตัว)", field="code")
    if db.session.execute(select(FaultType.id).where(FaultType.code == code)).first():
        raise DuplicateError(f"มีรหัส {code} อยู่แล้ว", field="code")
    return code


def create_fault(name: str, code: str | None = None) -> FaultType:
    """เพิ่มรายการซ่อมในใบราคา พร้อมรหัสอ้างอิง (ว่าง = ออกรหัสให้อัตโนมัติ)"""
    fault = FaultType(name=_name(name), code=_fault_code(code), sort_order=_next_order(FaultType.sort_order))
    return _create(fault, "fault_types", "รายการซ่อม")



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
        audit.log(AuditAction.UPDATE, "condition_checks", cond.id, before=before,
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
    if kind == "fault":
        return create_fault(name)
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


# ---------------------------------------------------------------- ใบราคา (แยกตามบริษัท)
def price_companies() -> list:
    """บริษัทที่มีใบราคาของตัวเอง (ลูกค้านิติบุคคล)"""
    from app.modules.customers.models import Customer

    return list(db.session.execute(
        select(Customer).where(Customer.customer_type == "CORPORATE")
        .order_by(Customer.is_active.desc(), Customer.full_name)).scalars())


def price_company(customer_id: int | None):
    """บริษัทของใบราคา — ไม่ระบุ / ไม่พบ → บริษัทแรก (None ถ้ายังไม่มีบริษัท)"""
    rows = price_companies()
    return next((c for c in rows if c.id == customer_id), rows[0] if rows else None)


def _company(customer_id: int):
    from app.modules.customers.models import Customer

    company = db.session.get(Customer, customer_id or 0)
    if company is None:
        raise NotFound("ไม่พบบริษัท")
    return company


def prices_for_fault(fault_type_id: int, customer_id: int | None) -> dict[int, Decimal]:
    rows = db.session.execute(
        select(ModelFaultPrice.model_id, ModelFaultPrice.price).where(
            ModelFaultPrice.fault_type_id == fault_type_id, ModelFaultPrice.customer_id == (customer_id or 0))
    )
    return {m: p for m, p in rows}


def price_map(model_id: int | None, customer_id: int | None) -> dict[int, str]:
    """ราคาของรุ่นหนึ่งในใบราคาของบริษัท {fault_type_id: "1500.00"} สำหรับหน้ารับเครื่อง"""
    if not model_id or not customer_id:
        return {}
    rows = db.session.execute(
        select(ModelFaultPrice.fault_type_id, ModelFaultPrice.price).where(
            ModelFaultPrice.model_id == model_id, ModelFaultPrice.customer_id == customer_id)
    )
    return {f: str(p) for f, p in rows}


def save_prices(fault_type_id: int, raw: dict[int, str], actor_id: int | None, customer_id: int) -> int:
    """บันทึกราคาของอาการหนึ่งหลายรุ่นพร้อมกัน (ในใบราคาของบริษัท) ช่องว่าง = ลบราคา คืนจำนวนรุ่นที่เปลี่ยน"""
    fault = db.session.get(FaultType, fault_type_id)
    if fault is None:
        raise NotFound("ไม่พบอาการเสีย")
    company = _company(customer_id)
    wanted = {int(m): parse_price(v) for m, v in raw.items()}
    valid = set(db.session.execute(select(DeviceModel.id).where(DeviceModel.id.in_(wanted))).scalars())
    with transaction():
        current = {
            p.model_id: p for p in db.session.execute(
                select(ModelFaultPrice).where(ModelFaultPrice.fault_type_id == fault.id,
                                              ModelFaultPrice.customer_id == company.id,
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
                db.session.add(ModelFaultPrice(customer_id=company.id, model_id=model_id, fault_type_id=fault.id,
                                               price=new, updated_by_id=actor_id))
        if after:
            names = dict(db.session.execute(select(DeviceModel.id, DeviceModel.name)
                                            .where(DeviceModel.id.in_([int(k) for k in after]))).all())
            parts = [f"{names.get(int(k), k)} {_fmt(before[k])}→{_fmt(v)}" for k, v in after.items()]
            text = ", ".join(parts)
            audit.log(AuditAction.UPDATE, "model_fault_price", fault.id, before=before,
                      after=after | {"customer_id": company.id},
                      summary=f"[{company.full_name}] แก้ราคา {fault.name}: {text}"[:255], actor_id=actor_id,
                      only_changes=False)
    return len(after)


def save_price_table(raw: dict[tuple[int, int], str], actor_id: int | None, customer_id: int) -> int:
    """บันทึกราคาหลายรายการ × หลายรุ่นทีเดียวจากตารางใบราคา {(fault_id, model_id): ราคา} — ผิดช่องเดียว = ไม่บันทึกเลย"""
    rows: dict[int, dict[int, str]] = {}
    for (fault_id, model_id), value in raw.items():
        rows.setdefault(fault_id, {})[model_id] = value
    with atomic():
        return sum(save_prices(fault_id, rows[fault_id], actor_id, customer_id) for fault_id in sorted(rows))


def copy_prices(from_customer_id: int, to_customer_id: int, actor_id: int | None) -> int:
    """แทนที่ใบราคาของบริษัทปลายทางด้วยใบราคาของอีกบริษัท → จำนวนราคาที่คัดลอก"""
    src, dst = _company(from_customer_id), _company(to_customer_id)
    if src.id == dst.id:
        raise ValidationError("เลือกบริษัทต้นทางที่ไม่ใช่บริษัทนี้")
    from sqlalchemy import delete

    with transaction():
        rows = list(db.session.execute(select(ModelFaultPrice).where(ModelFaultPrice.customer_id == src.id)).scalars())
        if not rows:  # คัดลอกจากใบราคาว่าง = ลบใบราคาปลายทางทิ้งทั้งหมด → ไม่ยอม
            raise ValidationError(f"{src.full_name} ยังไม่มีราคาในใบราคา — เลือกบริษัทต้นทางที่มีราคา",
                                  field="from_customer_id")
        removed = db.session.execute(delete(ModelFaultPrice).where(ModelFaultPrice.customer_id == dst.id)).rowcount
        db.session.flush()
        for p in rows:
            db.session.add(ModelFaultPrice(customer_id=dst.id, model_id=p.model_id, fault_type_id=p.fault_type_id,
                                           price=p.price, updated_by_id=actor_id))
        audit.log(AuditAction.UPDATE, "price_list", dst.id, before={"prices": removed},
                  after={"prices": len(rows), "from_customer_id": src.id}, actor_id=actor_id, only_changes=False,
                  summary=f"คัดลอกใบราคาจาก {src.full_name} → {dst.full_name} ({len(rows)} ราคา)"[:255])
    return len(rows)


def fill_default_prices(customer_id: int, actor_id: int | None) -> int:
    """บริษัทที่ยังไม่มีราคาเลย → ใส่ราคาเริ่มต้นจากใบราคาเดิมในระบบ (บริษัทแรกสุดที่มีราคา) คืนจำนวนราคา

    ไม่บันทึก/ไม่แสดงว่ามาจากบริษัทไหน — จากนั้นแต่ละบริษัทแก้ราคาของตัวเอง ไม่ผูกกัน
    """
    from app.modules.customers.models import Customer

    company = _company(customer_id)
    with transaction():
        has = select(ModelFaultPrice.id).where(ModelFaultPrice.customer_id == company.id).limit(1)
        if company.customer_type != "CORPORATE" or db.session.execute(has).first():
            return 0
        source = db.session.execute(
            select(Customer.id).where(Customer.customer_type == "CORPORATE", Customer.id != company.id,
                                      select(ModelFaultPrice.id).where(ModelFaultPrice.customer_id == Customer.id).exists())
            .order_by(Customer.is_active.desc(), Customer.id).limit(1)).scalar_one_or_none()
        if source is None:
            return 0
        rows = db.session.execute(
            select(ModelFaultPrice.model_id, ModelFaultPrice.fault_type_id, ModelFaultPrice.price)
            .where(ModelFaultPrice.customer_id == source)).all()
        db.session.add_all(ModelFaultPrice(customer_id=company.id, model_id=m, fault_type_id=f, price=p,
                                           updated_by_id=actor_id) for m, f, p in rows)
        audit.log(AuditAction.CREATE, "price_list", company.id, after={"prices": len(rows)}, actor_id=actor_id,
                  only_changes=False, summary=f"ใส่ราคาเริ่มต้นให้ {company.full_name} ({len(rows)} ราคา)"[:255])
    return len(rows)


# ---------------------------------------------------------------- สถานะงานซ่อม
STATUS_COLORS = ("secondary", "dark", "orange", "info", "warning", "primary")  # สีของสถานะที่เพิ่มเอง: ระบบเลือกสีที่ใช้น้อยสุด
DEFAULT_STATUSES = [
    # code, name, color, initial, closed
    ("RECEIVED", "รับเครื่องแล้ว", "info", True, False),
    ("REPAIRING", "กำลังซ่อม", "primary", False, False),
    ("WAIT_APPROVAL", "รออนุมัติราคา", "warning", False, False),
    ("WAIT_PARTS", "รออะไหล่", "orange", False, False),
    ("CLOSED_PASS", "ซ่อมสำเร็จ / ปิดงาน", "success", False, True),
    ("CLOSED_FAIL", "ซ่อมไม่สำเร็จ / ปิดงาน", "danger", False, True),
]
# สถานะที่ระบบตั้งให้เองเท่านั้น (ปุ่มส่งต่อ / เปิดเคลม) — ไม่อยู่ในตัวเลือกเปลี่ยนสถานะ
SYSTEM_STATUSES = [("PARTNER", "ส่งต่อร้านอื่น", "dark", False, False, 45), ("CLAIM", "เคลม", "warning", False, False, 46)]
STATUS_FIELDS = ["code", "name", "color", "sort_order", "is_closed", "is_active"]


def seed_statuses() -> int:
    added = 0
    rows = [(*s, (i + 1) * 10) for i, s in enumerate(DEFAULT_STATUSES)] + SYSTEM_STATUSES
    with transaction():
        existing = set(db.session.execute(select(RepairStatus.code)).scalars())
        for code, name, color, initial, closed, order in rows:
            if code not in existing:
                db.session.add(RepairStatus(code=code, name=name, color=color, sort_order=order,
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


def create_status(name: str, is_closed: bool, actor_id: int) -> RepairStatus:
    """เพิ่มสถานะด้วยชื่ออย่างเดียว — รหัส (ST01, ST02…) สี และลำดับ ระบบกำหนดให้"""
    name = _name(name)
    try:
        with transaction():
            rows = statuses()
            if any(r.name == name for r in rows):
                raise DuplicateError("มีสถานะชื่อนี้อยู่แล้ว", field="name")
            used = [int(m.group(1)) for r in rows if (m := re.fullmatch(r"ST(\d+)", r.code))]
            colors = [r.color for r in rows]
            # งานที่ยังไม่ปิดต่อท้ายกลุ่มเดียวกัน (ก่อนสถานะปิดงาน)
            order = max((r.sort_order for r in rows if r.is_closed == is_closed), default=0) + 1
            status = RepairStatus(code=f"ST{max(used, default=0) + 1:02d}", name=name, is_closed=is_closed,
                                  color=min(STATUS_COLORS, key=colors.count), sort_order=order, is_active=True)
            db.session.add(status)
            db.session.flush()
            audit.log(AuditAction.CREATE, "repair_status", status.id, after=audit.snapshot(status, STATUS_FIELDS),
                      summary=f"เพิ่มสถานะ {status.code}", only_changes=False, actor_id=actor_id)
    except IntegrityError as e:  # เพิ่มพร้อมกันสองคน
        raise DuplicateError("มีคนเพิ่มสถานะพร้อมกัน กรุณาลองใหม่") from e
    return status


def set_status_active(status_id: int, active: bool, actor_id: int) -> RepairStatus:
    """เปิด/ปิดสถานะให้เลือกใช้ — งานที่อยู่ในสถานะนั้นอยู่แล้วไม่เปลี่ยน"""
    with transaction():
        rows = list(db.session.execute(select(RepairStatus).with_for_update()).scalars())
        status = next((r for r in rows if r.id == status_id), None)
        if status is None:
            raise NotFound("ไม่พบสถานะ")
        if status.is_active == active:
            return status
        if not active and status.is_initial:
            raise ValidationError("สถานะเริ่มต้นปิดไม่ได้ เพราะงานที่รับใหม่ต้องใช้")
        if not active and not any(r.is_active and r.id != status.id for r in rows if r.is_closed == status.is_closed):
            raise ValidationError("ต้องเปิดสถานะปิดงานไว้อย่างน้อย 1 สถานะ")
        status.is_active = active
        audit.log(AuditAction.ACTIVATE if active else AuditAction.DEACTIVATE, "repair_status", status.id,
                  before={"is_active": not active}, after={"is_active": active}, actor_id=actor_id,
                  summary=f"เปิดใช้งานสถานะ {status.code}" if active else f"ปิดใช้งานสถานะ {status.code}")
    return status


def load_price_list(rows: list[list[str]], actor_id: int | None = None, brand_name: str = "Apple",
                    customer_ids: list[int] | None = None) -> dict:
    """นำเข้าตารางราคา: แถวแรก = หัวคอลัมน์ (รายการ, ชื่อรุ่น...), แถวถัดไป = ชื่ออาการ + ราคาแต่ละรุ่น

    - customer_ids = ใบราคาของบริษัทไหน (ไม่ระบุ = ทุกบริษัท)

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

    targets = customer_ids if customer_ids is not None else [c.id for c in price_companies()]
    if not targets:
        raise ValidationError("ยังไม่มีบริษัท — เพิ่มบริษัทก่อนนำเข้าใบราคา")
    result = {"faults_added": 0, "prices_changed": 0}
    for name, prices in parsed:
        fault = db.session.execute(select(FaultType).where(FaultType.name == name)).scalar_one_or_none()
        if fault is None:
            fault = create_fault(name)
            result["faults_added"] += 1
        for customer_id in targets:
            result["prices_changed"] += save_prices(
                fault.id, {m: ("" if p is None else str(p)) for m, p in prices.items()}, actor_id, customer_id)
    return result


def _price_text(price: Decimal) -> str:
    return f"{price:.0f}" if price == price.to_integral() else str(price)


def price_matrix(customer_id: int | None) -> dict[int, dict[int, str]]:
    """ใบราคาของบริษัท {model_id: {fault_type_id: "1500"}}"""
    out: dict[int, dict[int, str]] = {}
    for model_id, fault_id, price in db.session.execute(
            select(ModelFaultPrice.model_id, ModelFaultPrice.fault_type_id, ModelFaultPrice.price)
            .where(ModelFaultPrice.customer_id == (customer_id or 0))):
        out.setdefault(model_id, {})[fault_id] = _price_text(price)
    return out


def price_matrix_all() -> dict[int, dict[int, dict[int, str]]]:
    """ใบราคาทุกบริษัท {customer_id: {model_id: {fault_type_id: "1500"}}} — หน้ารับเครื่องเปลี่ยนราคาทันที
    เมื่อเลือกบริษัท / รุ่น"""
    out: dict[int, dict[int, dict[int, str]]] = {}
    for customer_id, model_id, fault_id, price in db.session.execute(
            select(ModelFaultPrice.customer_id, ModelFaultPrice.model_id, ModelFaultPrice.fault_type_id,
                   ModelFaultPrice.price)):
        out.setdefault(customer_id, {}).setdefault(model_id, {})[fault_id] = _price_text(price)
    return out


def _fmt(price) -> str:
    return "ว่าง" if price is None else f"{Decimal(price):,.0f}"


def delete_prices(fault_type_id: int, model_ids: list[int] | None, actor_id: int | None, customer_id: int) -> int:
    """ลบราคาในใบราคาของบริษัท (model_ids=None = ทุกรุ่นของรายการนี้) — บันทึก audit ว่าใครลบ ราคาเดิมเท่าไร"""
    fault = db.session.get(FaultType, fault_type_id)
    if fault is None:
        raise NotFound("ไม่พบรายการซ่อม")
    company = _company(customer_id)
    with transaction():
        stmt = (select(ModelFaultPrice, DeviceModel.name).join(DeviceModel, DeviceModel.id == ModelFaultPrice.model_id)
                .where(ModelFaultPrice.fault_type_id == fault.id, ModelFaultPrice.customer_id == company.id)
                .with_for_update())
        if model_ids is not None:
            stmt = stmt.where(ModelFaultPrice.model_id.in_(model_ids or [0]))
        rows = db.session.execute(stmt).all()
        if not rows:
            return 0
        before = {str(p.model_id): p.price for p, _ in rows}
        text = ", ".join(f"{name} {_fmt(p.price)}" for p, name in rows)
        for p, _ in rows:
            db.session.delete(p)
        audit.log(AuditAction.DELETE, "model_fault_price", fault.id, before=before | {"customer_id": company.id},
                  after=None, summary=f"[{company.full_name}] ลบราคา {fault.name}: {text}"[:255], actor_id=actor_id,
                  only_changes=False)
    return len(rows)


def price_history(fault_type_id: int, limit: int = 30) -> list:
    """ประวัติแก้/ลบราคาของรายการหนึ่ง [(AuditLog, ชื่อผู้ทำ)] ใหม่สุดก่อน"""
    from app.modules.audit.models import AuditLog
    from app.modules.users.models import User
    stmt = (select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.actor_user_id)
            .where(AuditLog.entity_type == "model_fault_price", AuditLog.entity_id == str(fault_type_id))
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit))
    return list(db.session.execute(stmt).all())


def get_fault(fault_id: int) -> FaultType:
    fault = db.session.get(FaultType, fault_id)
    if fault is None:
        raise NotFound("ไม่พบรายการซ่อม")
    return fault
