"""รับเครื่องแบบหน้าเดียว: เลือกบริษัท + QC → หา/สร้างเครื่องจาก SN/IMEI → เปิดงานซ่อม

ลำดับการบันทึก
1. ตรวจข้อมูลงานซ่อมก่อน (ผิด → ยังไม่แตะข้อมูลเครื่อง)
2. รวมคำเตือนทั้งหมด (เครื่องเป็นของบริษัทอื่น, มีงานค้าง) → ต้องติ๊กยืนยันครั้งเดียว
3. ย้ายเจ้าของ / แก้ข้อมูลเครื่อง / สร้างเครื่องใหม่ → เปิดงาน (แต่ละขั้น audit ของตัวเอง)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from sqlalchemy import func, select

from app.core.exceptions import ValidationError
from app.core.normalize import normalize_imei, normalize_ref, normalize_serial
from app.core.warnings import Warn, require_ack
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.devices import services as device_services
from app.modules.devices.models import Device, DeviceIdentifier
from app.modules.devices.services import DeviceData
from app.modules.master_data import services as master
from app.modules.master_data.models import FaultType
from app.modules.repairs import services
from app.modules.repairs.models import Repair
from app.modules.repairs.services import ItemData, RepairData


@dataclass
class IntakeResult:
    repair: Repair
    device: Device
    new_device: bool


def companies(include_id: int | None = None) -> list[Customer]:
    """บริษัทที่ส่งซ่อม (ลูกค้านิติบุคคลที่ใช้งานอยู่) + ลูกค้าที่ระบุมา (ถ้าเป็นบุคคล)"""
    rows = list(db.session.execute(
        select(Customer).where(Customer.is_active.is_(True), Customer.customer_type == "CORPORATE")
        .order_by(Customer.full_name)).scalars())
    if include_id and all(c.id != include_id for c in rows):
        extra = db.session.get(Customer, include_id)
        if extra is not None and extra.is_active:
            rows.insert(0, extra)
    return rows


def lookup(q: str) -> list[Device]:
    """หาเครื่องจาก SN / IMEI / Barcode แบบตรงตัว (ใช้ตอนสแกน)"""
    q = (q or "").strip()
    keys = {normalize_serial(q), normalize_ref(q)}
    if q and all(ch.isdigit() or ch in " -" for ch in q):
        keys.add(normalize_imei(q))
    keys = {k for k in keys if k and len(k) >= 4}
    if not keys:
        return []
    return list(db.session.execute(
        select(Device).where(Device.is_active.is_(True), Device.id.in_(
            select(DeviceIdentifier.device_id).where(DeviceIdentifier.value_normalized.in_(keys))))
        .limit(5)).unique().scalars())


def match_device(data: DeviceData) -> Device | None:
    """เครื่องที่ IMEI/SN ตรงกับที่กรอก (กันสร้างเครื่องซ้ำเมื่อผู้ใช้ไม่ได้กดค้นหา)"""
    found: dict[int, Device] = {}
    for value in (data.imei1, data.imei2, data.serial_number):
        for d in lookup(value or ""):
            found[d.id] = d
    return next(iter(found.values())) if len(found) == 1 else None


def build_items(model_id: int | None, fault_ids: list[int]) -> list[ItemData]:
    """รายการซ่อมจากอาการที่ติ๊ก ราคาตามใบราคา ณ วันนี้ (เก็บเป็น snapshot ในงาน)"""
    prices = master.price_map(model_id)
    faults = {f.id: f for f in db.session.execute(select(FaultType).where(FaultType.id.in_(fault_ids or [0]))).scalars()}
    return [ItemData(description=faults[i].name, fault_type_id=i, price=prices.get(i, ""))
            for i in dict.fromkeys(fault_ids) if i in faults]


def _device_changed(device: Device, data: DeviceData) -> bool:
    current = {k: getattr(device, k) for k in asdict(data)}
    for k, v in asdict(data).items():
        new = (v.strip() or None) if isinstance(v, str) else v
        if k in ("imei1", "imei2") and new:
            new = normalize_imei(new)
        if new != current[k]:
            return True
    return False


def run(customer_id: int | None, device_id: int | None, device_data: DeviceData, repair_data: RepairData,
        actor_id: int, acked: set[str], external_ref: str | None = None) -> IntakeResult:
    customer = db.session.get(Customer, customer_id or 0)
    if customer is None or not customer.is_active:
        raise ValidationError("กรุณาเลือกบริษัทที่ส่งมาซ่อม", field="customer_id")
    services._clean(repair_data)  # ตรวจข้อมูลงานก่อนแตะข้อมูลเครื่อง

    device = db.session.get(Device, device_id) if device_id else match_device(device_data)
    if device is not None and not device.is_active:
        raise ValidationError("เครื่องนี้ถูกปิดการใช้งาน")

    warnings: list[Warn] = []
    if device is not None:
        if device.customer_id != customer.id:
            warnings.append(Warn(f"owner:{device.id}", f"เครื่องนี้บันทึกไว้เป็นของ {device.customer.full_name} "
                                                        f"— จะย้ายมาเป็นของ {customer.full_name}", f"/devices/{device.id}"))
        warnings += [Warn(f"open:{r.id}", f"เครื่องนี้มีงานที่ยังไม่ปิด {r.repair_code} ({r.status.name})",
                          f"/repairs/{r.id}") for r in services.open_repairs_for_device(device.id)]
    require_ack(warnings, acked)

    new_device = device is None
    if device is None:
        device = device_services.create_device(customer.id, device_data, actor_id, acked)
    else:
        if device.customer_id != customer.id:
            device = device_services.transfer(device.id, customer.id, actor_id)
        if _device_changed(device, device_data):
            device = device_services.update_device(device.id, device_data, actor_id, acked)
    repair = services.create_repair(customer.id, device.id, repair_data, actor_id, acked, external_ref)
    return IntakeResult(repair, device, new_device)


def recent_for(customer_id: int, limit: int = 5) -> list[Repair]:
    """งานที่รับจากบริษัทนี้วันนี้ (แสดงใต้ฟอร์ม เวลารับเป็นล็อต)"""
    from app.modules.repairs.filters import local_today, utc_bounds

    lo, hi = utc_bounds(local_today(), local_today())
    return list(db.session.execute(
        select(Repair).where(Repair.customer_id == customer_id, Repair.received_at >= lo, Repair.received_at < hi)
        .order_by(Repair.id.desc()).limit(limit)).unique().scalars())


def count_today(customer_id: int) -> int:
    from app.modules.repairs.filters import local_today, utc_bounds

    lo, hi = utc_bounds(local_today(), local_today())
    return db.session.execute(select(func.count(Repair.id)).where(
        Repair.customer_id == customer_id, Repair.received_at >= lo, Repair.received_at < hi)).scalar_one()
