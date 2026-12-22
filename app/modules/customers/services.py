"""Customer service: ค้นหา, กันข้อมูลซ้ำ, สร้าง/แก้ไข พร้อมประวัติการเปลี่ยนแปลง"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy import Select, and_, or_, select

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import NotFound, ValidationError
from app.core.normalize import is_valid_phone, normalize_phone, normalize_tax_id, thai_tax_id_ok
from app.core.sequences import next_customer_code
from app.core.warnings import Warn, require_ack
from app.extensions import db
from app.modules.customers.models import Customer

TYPES = {"INDIVIDUAL": "บุคคลธรรมดา", "CORPORATE": "นิติบุคคล"}


@dataclass
class CustomerData:
    full_name: str
    phone: str
    customer_type: str = "INDIVIDUAL"
    alt_phone: str | None = None
    email: str | None = None
    line_id: str | None = None
    tax_id: str | None = None
    branch_code: str | None = None
    address: str | None = None
    subdistrict: str | None = None
    district: str | None = None
    province: str | None = None
    postal_code: str | None = None
    note: str | None = None


AUDIT_FIELDS = ["customer_code", "is_active", *CustomerData.__dataclass_fields__]


def _clean(data: CustomerData) -> tuple[dict, dict]:
    values = {k: ((v or "").strip() or None) for k, v in asdict(data).items()}
    if values["customer_type"] not in TYPES:
        raise ValidationError("ประเภทลูกค้าไม่ถูกต้อง", field="customer_type")
    values["full_name"] = " ".join((values["full_name"] or "").split())
    if not values["full_name"]:
        raise ValidationError("กรุณากรอกชื่อลูกค้า", field="full_name")
    if values["email"]:
        values["email"] = values["email"].lower()

    phone = normalize_phone(values["phone"])
    if not values["phone"] and values["customer_type"] == "CORPORATE":
        phone = None  # บริษัทไม่บังคับเบอร์
    elif not values["phone"]:
        raise ValidationError("กรุณากรอกเบอร์โทรศัพท์", field="phone")
    elif not is_valid_phone(phone):
        raise ValidationError("เบอร์โทรศัพท์ไม่ถูกต้อง", field="phone")
    alt = normalize_phone(values["alt_phone"])
    if values["alt_phone"] and not is_valid_phone(alt):
        raise ValidationError("เบอร์สำรองไม่ถูกต้อง", field="alt_phone")

    if values["tax_id"]:
        values["tax_id"] = normalize_tax_id(values["tax_id"])
        if not values["tax_id"] or len(values["tax_id"]) != 13:
            raise ValidationError("เลขผู้เสียภาษีต้องมี 13 หลัก", field="tax_id")
    if values["customer_type"] != "CORPORATE":
        values["branch_code"] = None
    elif values["branch_code"] and not values["branch_code"].isdigit():
        raise ValidationError("รหัสสาขาต้องเป็นตัวเลข (00000 = สำนักงานใหญ่)", field="branch_code")

    return values, {"phone_normalized": phone, "alt_phone_normalized": alt}


def _warnings(values: dict, normalized: dict, exclude_id: int | None, *, lock: bool) -> list[Warn]:
    """ลูกค้าที่เบอร์หรือเลขภาษีตรงกัน (รวมรายที่ปิดใช้งาน) และเลขภาษีที่ผิดรูปแบบ"""
    warnings: list[Warn] = []
    phones = [p for p in (normalized["phone_normalized"], normalized["alt_phone_normalized"]) if p]
    conditions = [Customer.phone_normalized.in_(phones), Customer.alt_phone_normalized.in_(phones)]
    if values["tax_id"]:
        conditions.append(Customer.tax_id == values["tax_id"])
    if values["customer_type"] == "CORPORATE":
        conditions.append(and_(Customer.customer_type == "CORPORATE", Customer.full_name == values["full_name"]))
    stmt = select(Customer).where(or_(*conditions)).order_by(Customer.id).limit(10)
    if exclude_id:
        stmt = stmt.where(Customer.id != exclude_id)
    if lock:
        stmt = stmt.with_for_update(read=True)  # อ่านข้อมูลล่าสุดที่ commit แล้ว
    for c in db.session.execute(stmt).scalars():
        same = ("เลขผู้เสียภาษี" if values["tax_id"] and c.tax_id == values["tax_id"]
                else "ชื่อบริษัท" if c.full_name == values["full_name"] and c.customer_type == "CORPORATE" else "เบอร์โทร")
        status = "" if c.is_active else " (ปิดใช้งาน)"
        warnings.append(Warn(f"dup:{c.id}", f"{same}ตรงกับ {c.customer_code} {c.full_name} {c.phone or ''}{status}",
                             f"/customers/{c.id}"))
    if values["tax_id"] and not thai_tax_id_ok(values["tax_id"]):
        warnings.append(Warn(f"tax:{values['tax_id']}", "เลขผู้เสียภาษีไม่ผ่านการตรวจเลขท้าย อาจพิมพ์ผิด"))
    return warnings


def get(customer_id: int) -> Customer | None:
    return db.session.get(Customer, customer_id)


def companies(include_id: int | None = None) -> list[Customer]:
    """บริษัท (นิติบุคคล) สำหรับช่องกรอง เรียงตามชื่อ — รวมที่ปิดใช้งาน และลูกค้าที่กำลังกรองอยู่"""
    return list(db.session.execute(
        select(Customer).where(or_(Customer.customer_type == "CORPORATE", Customer.id == (include_id or 0)))
        .order_by(Customer.full_name)).scalars())


def search_stmt(q: str | None = None, status: str | None = None, customer_type: str | None = None) -> Select:
    stmt = select(Customer)
    q = (q or "").strip()
    if q:
        conditions = [Customer.full_name.contains(q, autoescape=True),
                      Customer.customer_code.startswith(q, autoescape=True),
                      Customer.email.contains(q, autoescape=True), Customer.line_id.contains(q, autoescape=True)]
        phone = normalize_phone(q)
        if phone and len(phone) >= 3 and all(ch.isdigit() or ch in " +-()" for ch in q):
            conditions += [Customer.phone_normalized.contains(phone), Customer.alt_phone_normalized.contains(phone),
                           Customer.tax_id.startswith(phone)]
        stmt = stmt.where(or_(*conditions))
    if status == "active":
        stmt = stmt.where(Customer.is_active.is_(True))
    elif status == "inactive":
        stmt = stmt.where(Customer.is_active.is_(False))
    if customer_type in TYPES:
        stmt = stmt.where(Customer.customer_type == customer_type)
    return stmt.order_by(Customer.id.desc())


def _default_prices(customer: Customer, actor_id: int) -> None:
    """บริษัทใหม่ได้ใบราคาเริ่มต้นทันที แล้วค่อยไปแก้เอง"""
    if customer.customer_type == "CORPORATE":
        from app.modules.master_data.services import fill_default_prices
        fill_default_prices(customer.id, actor_id)


def create_customer(data: CustomerData, actor_id: int, acked: set[str] | None = None) -> Customer:
    values, normalized = _clean(data)
    with transaction():
        # ออกรหัสก่อน: แถว sequence ถูกล็อก ทำให้การสร้างลูกค้าเข้าคิวกัน → ตรวจซ้ำได้ถูกต้อง
        code = next_customer_code()
        warnings = _warnings(values, normalized, None, lock=True)
        require_ack(warnings, acked or set())
        customer = Customer(**values, **normalized, customer_code=code, is_active=True,
                            created_by_id=actor_id, updated_by_id=actor_id)
        db.session.add(customer)
        db.session.flush()
        note = " (ยืนยันแม้มีข้อมูลซ้ำ)" if any(w.key.startswith("dup:") for w in warnings) else ""
        audit.log(AuditAction.CREATE, "customer", customer.id, after=audit.snapshot(customer, AUDIT_FIELDS),
                  summary=f"สร้างลูกค้า {code} {customer.full_name}{note}", only_changes=False, actor_id=actor_id)
        _default_prices(customer, actor_id)
    return customer


def _locked(customer_id: int) -> Customer:
    customer = db.session.execute(
        select(Customer).where(Customer.id == customer_id).with_for_update()
    ).scalar_one_or_none()
    if customer is None:
        raise NotFound("ไม่พบลูกค้า")
    return customer


def update_customer(customer_id: int, data: CustomerData, actor_id: int, acked: set[str] | None = None) -> Customer:
    values, normalized = _clean(data)
    with transaction():
        customer = _locked(customer_id)
        phones_changed = (
            {customer.phone_normalized, customer.alt_phone_normalized}
            != {normalized["phone_normalized"], normalized["alt_phone_normalized"]}
        )
        # ถามยืนยันเฉพาะเมื่อแก้ข้อมูลที่ใช้ตรวจซ้ำ
        if phones_changed or customer.tax_id != values["tax_id"]:
            require_ack(_warnings(values, normalized, customer.id, lock=False), acked or set())
        before = audit.snapshot(customer, AUDIT_FIELDS)
        became_company = customer.customer_type != "CORPORATE" and values["customer_type"] == "CORPORATE"
        for key, value in {**values, **normalized}.items():
            setattr(customer, key, value)
        customer.updated_by_id = actor_id
        db.session.flush()
        audit.log(AuditAction.UPDATE, "customer", customer.id, before=before,
                  after=audit.snapshot(customer, AUDIT_FIELDS),
                  summary=f"แก้ไขลูกค้า {customer.customer_code}", actor_id=actor_id)
        if became_company:
            _default_prices(customer, actor_id)
    return customer


RETURN_FIELDS = ["return_full_lot", "warranty_days", "screen_warranty_days"]
_KEEP = object()


def set_return_rules(customer_id: int, full_lot: bool, warranty_days: int | None, actor_id: int,
                     screen_days: int | None | object = _KEEP) -> Customer:
    """บริษัทนี้ต้องส่งคืนครบล็อตไหม และรับประกันกี่วัน (ประกันใหม่ใช้กับเครื่องที่ส่งคืนหลังจากนี้)

    screen_days = ประกันงานหน้าจอ (None = เท่างานซ่อมอื่น · ไม่ส่งมา = คงค่าเดิม)
    """
    if warranty_days is None or not 0 <= warranty_days <= 3650:
        raise ValidationError("จำนวนวันประกันต้องเป็นตัวเลข 0–3650", field="warranty_days")
    if screen_days is not _KEEP and screen_days is not None and not 0 <= screen_days <= 3650:
        raise ValidationError("จำนวนวันประกันต้องเป็นตัวเลข 0–3650", field="screen_warranty_days")
    with transaction():
        customer = _locked(customer_id)
        before = audit.snapshot(customer, RETURN_FIELDS)
        customer.return_full_lot, customer.warranty_days = full_lot, warranty_days
        if screen_days is not _KEEP:
            customer.screen_warranty_days = screen_days
        after = audit.snapshot(customer, RETURN_FIELDS)
        if before != after:
            customer.updated_by_id = actor_id
            audit.log(AuditAction.UPDATE, "customer", customer.id, before=before, after=after, actor_id=actor_id,
                      summary=f"ตั้งค่าการส่งคืนและประกัน {customer.customer_code}")
    return customer


def set_active(customer_id: int, active: bool, actor_id: int) -> Customer:
    with transaction():
        customer = _locked(customer_id)
        if customer.is_active != active:
            customer.is_active = active
            customer.updated_by_id = actor_id
            audit.log(AuditAction.ACTIVATE if active else AuditAction.DEACTIVATE, "customer", customer.id,
                      before={"is_active": not active}, after={"is_active": active},
                      summary=f"{'เปิด' if active else 'ปิด'}การใช้งานลูกค้า {customer.customer_code}",
                      actor_id=actor_id)
    return customer
