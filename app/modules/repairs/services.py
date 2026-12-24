"""Repair service — รับเครื่อง, แก้ไข, เปลี่ยนสถานะ, ราคา, หมายเหตุ, รูปภาพ

กติกาสำคัญ
- ทุกการเปลี่ยนแปลงอยู่ใน transaction เดียวกับ audit log / ประวัติสถานะ
- ล็อกแถวงานซ่อม (SELECT ... FOR UPDATE) + ตรวจ version กันสองคนบันทึกทับกัน
- งานที่ปิดแล้ว: แก้ไข/เปิดกลับมา/แก้ราคาจริง ต้องมีสิทธิ์อนุมัติ (repairs.approve)
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from flask import current_app
from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import lazyload

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import atomic, transaction
from app.core.exceptions import DuplicateError, NotFound, PermissionDenied, ServiceError, ValidationError
from app.core.normalize import normalize_phone, normalize_serial
from app.core.sequences import be_year, next_value
from app.core.timeutil import format_thai_date, to_local, utcnow
from app.core.warnings import Warn, require_ack
from app.extensions import db
from app.modules.customers.models import Customer
from app.modules.devices.models import Device, DeviceIdentifier
from app.modules.master_data import services as master
from app.modules.master_data.models import Closer, FaultType, QcPerson, RepairShop, RepairStatus
from app.modules.repairs import images, lots, media, stock
from app.modules.repairs.models import LotItem, Repair, RepairAttachment, RepairItem, RepairNote, RepairStatusHistory
from app.services.storage import get_storage, new_key

log = logging.getLogger(__name__)

ACCESSORY_CHOICES = ["ซิมการ์ด", "ถาดซิม", "เคส", "สายชาร์จ", "หัวชาร์จ", "กล่อง", "ฟิล์ม/กระจกกันรอย"]
MAX_ITEMS = 20
MAX_ATTACHMENTS = 30
ATTACHMENT_KINDS = {"STICKER": "สติ๊กเกอร์หลังเครื่อง", "PHOTO": "สภาพเครื่อง", "REF": "ภาพแนบอ้างอิง"}
ATTACHMENT_STAGES = {"INTAKE": "ตอนรับเครื่อง", "WORK": "ระหว่างงาน", "CLOSE": "ตอนปิดงาน"}
AUDIT_FIELDS = ["received_at", "problem_description", "accessories", "condition_note", "repair_shop_id",
                "technician_id", "qc_id", "estimated_price", "battery_health", "conditions", "parts_origin", "due_date"]


class StaleVersion(ValidationError):
    def __init__(self):
        super().__init__("งานนี้ถูกแก้ไขโดยผู้ใช้อื่นระหว่างที่คุณเปิดหน้าอยู่ กรุณาโหลดหน้าใหม่แล้วลองอีกครั้ง")


@dataclass
class ItemData:
    description: str
    fault_type_id: int | None = None
    price: str | None = None


@dataclass
class RepairData:
    problem_description: str
    received_at: datetime | None = None
    accessories: str | None = None
    condition_note: str | None = None
    repair_shop_id: int | None = None
    technician_id: int | None = None
    qc_id: int | None = None
    estimated_price: str | None = None
    items: list[ItemData] = field(default_factory=list)
    battery_health: str | int | None = None
    conditions: list[str] | None = None
    parts_origin: str | None = None  # ORI / NON
    due_date: date | None = None  # กำหนดส่ง (ว่าง = ไม่กำหนด)
    reported: str | None = None  # อาการที่บริษัทแจ้ง เก็บเป็นต้นฉบับตอนรับเครื่อง (None = ใช้ problem_description)


def data_from(repair: Repair) -> RepairData:
    """ข้อมูลงานปัจจุบันในรูป RepairData — ใช้แก้บางส่วน (เช่น ติ๊กอาการจากหน้ารายละเอียด) โดยคงค่าอื่นไว้"""
    return RepairData(
        problem_description=repair.problem_description or "", received_at=repair.received_at,
        accessories=repair.accessories, condition_note=repair.condition_note, repair_shop_id=repair.repair_shop_id,
        technician_id=repair.technician_id, qc_id=repair.qc_id,
        estimated_price="" if repair.estimated_price is None else str(repair.estimated_price),
        items=[ItemData(description=i.description, fault_type_id=i.fault_type_id,
                        price="" if i.price is None else str(i.price)) for i in repair.items],
        battery_health=repair.battery_health, conditions=list(repair.conditions or []),
        parts_origin=repair.parts_origin, due_date=repair.due_date)


# ---------------------------------------------------------------- helpers
def next_repair_code(now: datetime | None = None) -> str:
    """R6912-0001 — ปี พ.ศ. 2 หลัก + เดือน, เริ่มนับใหม่ทุกเดือน"""
    local = to_local(now or utcnow())
    period = f"{be_year(now) % 100:02d}{local.month:02d}"
    return f"R{period}-{next_value('repair', period):04d}"


def _text(value: str | None, limit: int, label: str, field_name: str, required: bool = False) -> str | None:
    text = (value or "").strip()
    if required and not text:
        raise ValidationError(f"กรุณากรอก{label}", field=field_name)
    if len(text) > limit:
        raise ValidationError(f"{label}ยาวเกิน {limit} ตัวอักษร", field=field_name)
    return text or None


PARTS_ORIGINS = ("ORI", "NON")


def parts_origin(value) -> str | None:
    """ORI / NON (รับ ori, original, แท้, non, ไม่แท้ ได้) → "ORI" | "NON" | None; อ่านไม่ออก → ValueError"""
    text = re.sub(r"[\s.\-_]", "", str(value or "")).upper()
    if not text:
        return None
    if text in ("ORI", "ORIGINAL", "แท้", "O"):
        return "ORI"
    if text in ("NON", "NONORI", "NONORIGINAL", "ไม่แท้", "N"):
        return "NON"
    raise ValueError(value)


def _parts_origin(value) -> str | None:
    try:
        return parts_origin(value)
    except ValueError:
        raise ValidationError("ORI/NON ต้องเป็น ORI หรือ NON", field="parts_origin") from None


def _soh(value) -> int | None:
    text = str(value if value is not None else "").replace("%", "").strip()
    if not text:
        return None
    if not text.isdigit() or not 0 <= int(text) <= 100:
        raise ValidationError("SOH ต้องเป็นตัวเลข 0–100", field="battery_health")
    return int(text)


def _clean(data: RepairData) -> tuple[dict, list[dict]]:
    values = {
        "problem_description": _text(data.problem_description, 5000, "อาการเสีย", "problem_description", True),
        "accessories": _text(data.accessories, 500, "อุปกรณ์ที่ให้มา", "accessories"),
        "condition_note": _text(data.condition_note, 5000, "สภาพเครื่อง", "condition_note"),
        "repair_shop_id": data.repair_shop_id or None,
        "technician_id": data.technician_id or None,
        "qc_id": data.qc_id or None,
        "estimated_price": master.parse_price(data.estimated_price),
        "battery_health": _soh(data.battery_health),
        "parts_origin": _parts_origin(data.parts_origin),
        "conditions": [c.strip()[:100] for c in dict.fromkeys(data.conditions or []) if c and c.strip()][:30] or None,
    }
    received = data.received_at or utcnow()
    if received > utcnow():
        raise ValidationError("วันรับเครื่องต้องไม่เป็นวันในอนาคต", field="received_at")
    values["received_at"] = received
    values["due_date"] = data.due_date or None
    if values["due_date"] and values["due_date"] < to_local(received).date():
        raise ValidationError("กำหนดส่งต้องไม่ก่อนวันรับเครื่อง", field="due_date")
    if values["repair_shop_id"]:
        shop = db.session.get(RepairShop, values["repair_shop_id"])
        if shop is None:
            raise ValidationError("ไม่พบร้านซ่อม", field="repair_shop_id")
    if values["qc_id"] and db.session.get(QcPerson, values["qc_id"]) is None:
        raise ValidationError("ไม่พบรายชื่อ QC", field="qc_id")
    if values["technician_id"]:
        tech = db.session.get(Closer, values["technician_id"])
        if tech is None:
            raise ValidationError("ไม่พบช่างที่เลือก หรือถูกปิดใช้งานแล้ว", field="technician_id")

    items = []
    for i, item in enumerate(data.items[:MAX_ITEMS + 1]):
        desc = (item.description or "").strip()
        fault = db.session.get(FaultType, item.fault_type_id) if item.fault_type_id else None
        if item.fault_type_id and fault is None:
            raise ValidationError("ไม่พบประเภทอาการเสีย")
        if not desc and fault is not None:
            desc = fault.name
        price = master.parse_price(item.price)
        if not desc and price is None:
            continue  # แถวว่าง
        if not desc:
            raise ValidationError("กรุณาระบุรายการซ่อมของแถวที่มีราคา")
        items.append({"description": desc[:255], "fault_type_id": fault.id if fault else None, "price": price,
                      "sort_order": (i + 1) * 10})
    if len(items) > MAX_ITEMS:
        raise ValidationError(f"รายการซ่อมได้ไม่เกิน {MAX_ITEMS} รายการ")
    return values, items


def _items_snapshot(items) -> list[str]:
    return [f"{i['description'] if isinstance(i, dict) else i.description}: "
            f"{(i['price'] if isinstance(i, dict) else i.price) or '-'}" for i in items]


def _locked(repair_id: int, version: int | None) -> Repair:
    repair = db.session.execute(
        select(Repair).where(Repair.id == repair_id).with_for_update()
    ).unique().scalar_one_or_none()
    if repair is None:
        raise NotFound("ไม่พบงานซ่อม")
    _not_deleted(repair)
    if version is not None and repair.version != version:
        raise StaleVersion()
    return repair


DELETED_MESSAGE = "งานนี้ถูกลบแล้ว แก้ไขไม่ได้ — ถ้าจะรับเครื่องนี้อีก ให้เปิดเป็นงานใหม่"


def _not_deleted(repair: Repair | None) -> Repair:
    if repair is None:
        raise NotFound("ไม่พบงานซ่อม")
    if repair.is_deleted:
        raise ValidationError(DELETED_MESSAGE)
    return repair


CLOSED_MESSAGE = "งานนี้ปิดแล้ว ดูได้อย่างเดียว — กดเปิดงานอีกครั้งก่อนถึงจะแก้ไขได้"


def _not_locked(repair: Repair | None) -> Repair:
    """งานที่เคยเคลม / ปิดแล้ว: ดูได้อย่างเดียว (เคลม = บันทึกในรอบเคลม · ปิดแล้ว = เปิดงานอีกครั้งก่อน)"""
    repair = _not_deleted(repair)
    if repair.claim_count:
        raise ValidationError("งานนี้เปิดเคลมแล้ว ข้อมูลเดิมแก้ไขไม่ได้ — บันทึกในกรอบเคลมแทน")
    if repair.is_closed:
        raise ValidationError(CLOSED_MESSAGE)
    return repair


def delete_repair(repair_id: int, actor_id: int) -> Repair:
    """ลบงาน (ซ่อน): ข้อมูลยังเก็บไว้ แต่ไม่แสดงในรายการ ผลค้นหา หรือตัวเลือกล็อต ไม่นับเป็นงานเปิด และกู้คืนไม่ได้

    เลขอ้างอิงภายนอก (เลขที่สัญญาในเอกสาร PDF) ย้ายไป deleted_ref → เอกสาร / เครื่องเดิมรับเข้าใหม่ได้โดยไม่ถือว่าซ้ำ
    """
    with transaction():
        repair = db.session.execute(
            select(Repair).where(Repair.id == repair_id).with_for_update()).unique().scalar_one_or_none()
        if repair is None:
            raise NotFound("ไม่พบงานซ่อม")
        if repair.is_deleted:
            raise ValidationError("งานนี้ถูกลบไปแล้ว")
        repair.is_active = False
        repair.deleted_at = utcnow()
        repair.deleted_by_id = actor_id
        if repair.external_ref:
            repair.deleted_ref, repair.external_ref = repair.external_ref, None
        stock.log_move(repair, "DELETE", actor_id)
        _bump(repair, actor_id)
        audit.log(AuditAction.DELETE, "repair", repair.id, before={"status": repair.status.code, "is_active": True},
                  after={"is_active": False, "deleted_ref": repair.deleted_ref}, actor_id=actor_id,
                  summary=f"ลบงานซ่อม {repair.repair_code} (ซ่อนจากรายการ ข้อมูลยังเก็บไว้)")
    return repair


def bulk_delete(repair_ids: list[int], actor_id: int) -> tuple[list[str], list[str]]:
    """ลบ (ซ่อน) หลายงานพร้อมกันจากรายการ → (เลขงานที่ลบแล้ว, ข้อความงานที่ลบไม่ได้) — บันทึก audit แยกทีละงาน"""
    ids = list(dict.fromkeys(int(i) for i in repair_ids))
    if not ids:
        raise ValidationError("ยังไม่ได้เลือกงาน")
    if len(ids) > BULK_CLOSE_MAX:
        raise ValidationError(f"ลบได้ครั้งละไม่เกิน {BULK_CLOSE_MAX} งาน")
    done, problems = [], []
    for rid in ids:
        try:
            done.append(delete_repair(rid, actor_id).repair_code)
        except NotFound:
            continue
        except ServiceError as e:
            code = db.session.execute(select(Repair.repair_code).where(Repair.id == rid)).scalar()
            problems.append(f"{code}: {e.message}")
    return done, problems


def _touch(repair_id: int, actor_id: int | None) -> None:
    """บันทึกเวลา/ผู้แก้ไขล่าสุดของงาน (หมายเหตุ ไฟล์แนบ ฯลฯ) โดยไม่เปลี่ยน version ของฟอร์ม"""
    db.session.execute(update(Repair).where(Repair.id == repair_id)
                       .values(updated_at=utcnow(), is_updated=utcnow(), updated_by_id=actor_id).execution_options(synchronize_session=False))


def _bump(repair: Repair, actor_id: int) -> None:
    repair.version += 1
    repair.updated_by_id = actor_id


# ---------------------------------------------------------------- queries
def get(repair_id: int) -> Repair | None:
    return db.session.get(Repair, repair_id)


def open_repairs_for_device(device_id: int, exclude_id: int | None = None) -> list[Repair]:
    stmt = (select(Repair).join(Repair.status).where(Repair.device_id == device_id, RepairStatus.is_closed.is_(False),
                                                     Repair.is_active.is_(True))  # งานที่ลบแล้วไม่นับว่าซ้ำ
            .order_by(Repair.id.desc()))
    if exclude_id:
        stmt = stmt.where(Repair.id != exclude_id)
    return list(db.session.execute(stmt).unique().scalars())


def history_stmt(customer_id: int | None = None, device_id: int | None = None) -> Select:
    """ประวัติงานซ่อมของลูกค้า / เครื่อง (ไม่รวมงานที่ลบแล้ว) — ใช้กับ paginate"""
    stmt = select(Repair).where(Repair.is_active.is_(True)).options(lazyload(Repair.items))
    if customer_id is not None:
        stmt = stmt.where(Repair.customer_id == customer_id)
    if device_id is not None:
        stmt = stmt.where(Repair.device_id == device_id)
    return stmt.order_by(Repair.received_at.desc(), Repair.id.desc())


def for_customer(customer_id: int) -> list[Repair]:
    return list(db.session.execute(history_stmt(customer_id=customer_id)).unique().scalars())


def search_stmt(q: str | None = None, status_id: int | None = None, state: str | None = None,
                shop_id: int | None = None, technician_id: int | None = None) -> Select:
    """ค้นหาแบบง่าย (คงไว้ให้โค้ดเดิม) — ใช้ RepairFilter เดียวกับหน้ารายการ"""
    from app.modules.repairs.filters import RepairFilter, base_stmt

    f = RepairFilter(q=(q or "").strip(), state=state if state in ("open", "closed") else "all",
                     status_id=status_id, shop_id=shop_id, technician_id=technician_id)
    return f.order(f.apply(base_stmt(), None, 0))


def status_history(repair_id: int) -> list[RepairStatusHistory]:
    return list(db.session.execute(
        select(RepairStatusHistory).where(RepairStatusHistory.repair_id == repair_id)
        .order_by(RepairStatusHistory.id.desc())
    ).unique().scalars())


def notes(repair_id: int) -> list[RepairNote]:
    return list(db.session.execute(
        select(RepairNote).where(RepairNote.repair_id == repair_id, RepairNote.deleted_at.is_(None))
        .order_by(RepairNote.id.desc())
    ).unique().scalars())


def attachments(repair_id: int) -> list[RepairAttachment]:
    return list(db.session.execute(
        select(RepairAttachment).where(RepairAttachment.repair_id == repair_id, RepairAttachment.deleted_at.is_(None))
        .order_by(RepairAttachment.id)
    ).unique().scalars())


def technicians() -> list[Closer]:
    """ช่าง = รายชื่อคนปิดงานที่เปิดใช้งาน (ข้อมูลหลัก)"""
    return master.named_list("closer", active_only=True)


# ---------------------------------------------------------------- commands
def create_repair(customer_id: int, device_id: int, data: RepairData, actor_id: int,
                  acked: set[str] | None = None, external_ref: str | None = None, batch_id: int | None = None,
                  lot_item: LotItem | None = None) -> Repair:
    """batch_id = ไฟล์นำเข้า (ได้ล็อตของตัวเอง) · lot_item = ที่ของเครื่องนี้ในล็อตเดิม (งานใหม่จากเคลมนอกเงื่อนไข)
    external_ref = เลขอ้างอิงภายนอก (เช่น Service Number ในเอกสาร PDF) — ใส่ในคำสั่งเดียวกับการสร้างงาน
    เพื่อให้ unique constraint กันการรับเอกสารเดียวกันซ้ำ แม้สองคนกดบันทึกพร้อมกัน"""
    values, items = _clean(data)
    told = data.problem_description if data.reported is None else data.reported
    values["reported"] = {"symptom": (told or "").strip() or None, "note": None}
    try:
        return _create_repair(customer_id, device_id, values, items, actor_id, acked, external_ref, batch_id,
                              lot_item)
    except IntegrityError as e:
        if external_ref and "external_ref" in str(e.orig):
            raise DuplicateError(f"เอกสาร {external_ref} รับเข้าระบบแล้ว") from e
        raise


def warranty_warnings(device_id: int, customer_id: int) -> list[Warn]:
    """เครื่องนี้ยังอยู่ในประกันงานเดิม → แนะนำให้เปิดเคลมแทนการรับเป็นงานใหม่"""
    from app.modules.repairs import claims

    old = claims.covered(device_id, customer_id)
    return [Warn(f"warranty:{old.id}", f"เครื่องนี้ยังอยู่ในประกันของงาน {old.repair_code} ถึง "
                                       f"{format_thai_date(claims.warranty_end(old))} — ถ้ากลับมาเคลม ให้เปิดงานเดิมแล้วกดเปิดเคลม",
                 f"/repairs/{old.id}")] if old else []


def _create_repair(customer_id, device_id, values, items, actor_id, acked, external_ref, batch_id, lot_item) -> Repair:
    with transaction():
        customer = db.session.get(Customer, customer_id)
        device = db.session.get(Device, device_id)
        if customer is None or not customer.is_active:
            raise ValidationError("กรุณาเลือกลูกค้าที่ใช้งานอยู่")
        if device is None or device.customer_id != customer.id:
            raise ValidationError("อุปกรณ์ไม่ใช่ของลูกค้ารายนี้")
        if not device.is_active:
            raise ValidationError("อุปกรณ์นี้ถูกปิดการใช้งาน")
        if values["repair_shop_id"] and not db.session.get(RepairShop, values["repair_shop_id"]).is_active:
            raise ValidationError("ร้านซ่อมนี้ถูกปิดใช้งาน", field="repair_shop_id")
        # เครื่องเดิมยังมีงานค้าง → เตือนและต้องยืนยัน (ไม่บล็อก)
        warnings = [Warn(f"open:{r.id}", f"เครื่องนี้มีงานที่ยังไม่ปิด {r.repair_code} ({r.status.name})",
                         f"/repairs/{r.id}") for r in open_repairs_for_device(device.id)]
        require_ack(warnings + warranty_warnings(device.id, customer.id), acked or set())

        status = master.initial_status()
        now = utcnow()
        repair = Repair(repair_code=next_repair_code(), customer_id=customer.id, device_id=device.id,
                        received_by_id=actor_id, status_id=status.id, status_changed_at=now,
                        created_by_id=actor_id, updated_by_id=actor_id, version=1,
                        external_ref=(external_ref or None) and external_ref[:100], **values)
        repair.items = [RepairItem(**i) for i in items]
        db.session.add(repair)
        db.session.flush()
        db.session.add(RepairStatusHistory(repair_id=repair.id, from_status_id=None, to_status_id=status.id,
                                           changed_by_id=actor_id, changed_at=now, note="รับเครื่อง"))
        if lot_item is not None:
            lot_item.repair_id, repair.lot_id = repair.id, lot_item.lot_id
        else:
            lots.add(repair, lots.IN, batch_id)
        stock.log_move(repair, "IN", actor_id)
        after = audit.snapshot(repair, AUDIT_FIELDS) | {"repair_code": repair.repair_code, "customer_id": customer.id,
                                                        "device_id": device.id, "items": _items_snapshot(items)}
        audit.log(AuditAction.CREATE, "repair", repair.id, after=after, only_changes=False, actor_id=actor_id,
                  summary=f"รับเครื่อง {repair.repair_code} ({customer.customer_code})"
                          + (" ยืนยันแม้มีงานค้าง" if warnings else ""))
    return repair


def update_repair(repair_id: int, data: RepairData, version: int, actor_id: int, can_approve: bool) -> Repair:
    values, items = _clean(data)
    with transaction():
        repair = _not_locked(_locked(repair_id, version))
        before = audit.snapshot(repair, AUDIT_FIELDS) | {"items": _items_snapshot(repair.items)}
        for k, v in values.items():
            setattr(repair, k, v)
        if _items_snapshot(repair.items) != _items_snapshot(items) or \
                [i.fault_type_id for i in repair.items] != [i["fault_type_id"] for i in items]:
            repair.items = [RepairItem(**i) for i in items]
            _sync_wages(repair)
        after = audit.snapshot(repair, AUDIT_FIELDS) | {"items": _items_snapshot(items)}
        if audit.diff(before, after) != ({}, {}):
            _bump(repair, actor_id)
            db.session.flush()
            audit.log(AuditAction.UPDATE, "repair", repair.id, before=before, after=after, actor_id=actor_id,
                      summary=f"แก้ไขงานซ่อม {repair.repair_code}")
    return repair


def assign_technician(repair_id: int, technician_id: int | None, version: int, actor_id: int,
                      can_approve: bool) -> Repair:
    """ระบุช่างที่รับงานต่อ (หน้างาน) — ว่าง = ยังไม่ระบุ · บันทึกประวัติว่าเปลี่ยนจากใครเป็นใคร"""
    with transaction():
        repair = _not_locked(_locked(repair_id, version))
        if (technician_id or None) == repair.technician_id:
            return repair
        tech = db.session.get(Closer, technician_id) if technician_id else None
        if technician_id and (tech is None or not tech.is_active):
            raise ValidationError("ไม่พบช่างที่เลือก หรือถูกปิดใช้งานแล้ว", field="technician_id")
        old = repair.technician
        repair.technician = tech
        _bump(repair, actor_id)
        db.session.flush()
        none = "ยังไม่ระบุ"
        audit.log(AuditAction.UPDATE, "repair", repair.id, before={"technician": old.name if old else None},
                  after={"technician": tech.name if tech else None}, actor_id=actor_id,
                  summary=f"ช่างที่รับงานต่อ {repair.repair_code}: {old.name if old else none} → "
                          f"{tech.name if tech else none}")
    return repair


def _closer(closer_id: int | None) -> Closer | None:
    if not closer_id:
        return None
    closer = db.session.get(Closer, closer_id)
    if closer is None or not closer.is_active:
        raise ValidationError("ไม่พบชื่อคนปิดงาน หรือถูกปิดใช้งานแล้ว", field="closer_id")
    return closer


def _sync_wages(repair: Repair) -> None:
    """ค่าแรงช่างตามคนปิดงานและรายการซ่อม (ดู modules/wages)"""
    from app.modules.wages.services import sync
    sync(repair)


def need_closer(closer_id: int | None) -> None:
    """หน้าจอบังคับเลือกคนปิดงานทุกครั้งที่ปิดงาน / ปิดเคลม"""
    if not closer_id:
        raise ValidationError("กรุณาเลือกคนปิดงานก่อนปิดงาน", field="closer_id")


def change_status(repair_id: int, to_status_id: int, note: str | None, version: int, actor_id: int,
                  can_approve: bool, closer_id: int | None = None) -> Repair:
    note = _text(note, 500, "หมายเหตุ", "note")
    with transaction():
        repair = _locked(repair_id, version)
        target = db.session.get(RepairStatus, to_status_id)
        if target is None or not target.is_active:
            raise ValidationError("สถานะไม่ถูกต้อง")
        current = repair.status
        if target.id == current.id:
            raise ValidationError("งานอยู่ในสถานะนี้อยู่แล้ว")
        if target.code in (stock.PARTNER, stock.CLAIM):
            raise ValidationError("สถานะนี้ระบบตั้งให้เอง — ใช้ปุ่ม ส่งต่อร้านอื่น หรือ เปิดเคลม")
        if current.code == stock.PARTNER:
            raise ValidationError("เครื่องยังอยู่ที่ร้านส่งต่อ กดรับคืนจากร้านก่อนเปลี่ยนสถานะ")
        if repair.returned_at:
            raise ValidationError("เครื่องส่งคืนบริษัทแล้ว — ถ้ากลับมาอีกให้กดเปิดเคลม ถ้ากดส่งคืนผิดให้ยกเลิกการส่งคืน")
        if repair.claim_count:
            raise ValidationError("งานเคลมเปิดและปิดได้ที่กรอบเคลมเท่านั้น")
        reopening = current.is_closed and not target.is_closed
        if reopening:
            if not can_approve:
                raise PermissionDenied("เปิดงานที่ปิดแล้วได้เฉพาะผู้มีสิทธิ์อนุมัติ")
            if not note:
                raise ValidationError("กรุณาระบุเหตุผลที่เปิดงานอีกครั้ง", field="note")
        if current.is_closed and target.is_closed:
            raise ValidationError(CLOSED_MESSAGE)
        closer = _closer(closer_id) if target.is_closed else None
        now = utcnow()
        repair.status_id = target.id
        repair.status = target
        repair.status_changed_at = now
        repair.closed_at = now if target.is_closed else None
        if closer is not None or not target.is_closed:  # เปิดงานอีกครั้ง → ล้างคนปิดงาน (ของเดิมอยู่ในประวัติ)
            repair.closer_id = closer.id if closer else None
            repair.closer = closer
        before = {"status": current.code}
        after = {"status": target.code, "note": note} | ({"closer": closer.name} if closer else {})
        if closer is not None and not repair.technician_id:  # ไม่ได้ระบุช่างไว้ → คนที่ปิดงานคือช่างของงานนี้
            repair.technician_id, repair.technician = closer.id, closer
            before["technician"], after["technician"] = None, closer.name
        _sync_wages(repair)
        _bump(repair, actor_id)
        db.session.add(RepairStatusHistory(repair_id=repair.id, from_status_id=current.id, to_status_id=target.id,
                                           changed_by_id=actor_id, changed_at=now, note=note))
        audit.log(AuditAction.STATUS_CHANGE, "repair", repair.id, before=before, after=after,
                  actor_id=actor_id, only_changes=False,
                  summary=f"{repair.repair_code}: {current.name} → {target.name}"
                          + (" (เปิดงานอีกครั้ง)" if reopening else ""))
    return repair


BULK_CLOSE_MAX = 500


def fill_items(repair_id: int, fault_ids: list[int], actor_id: int) -> Repair:
    """ระบุรายการซ่อมให้งานที่ยังไม่มีเลย (เช่นนำเข้าจากชีต) — ราคาตามใบราคาของบริษัท ค่าแรงตามอัตราของช่างที่ปิด

    ทำได้แม้ปิดงานแล้ว เพราะยังไม่เคยมีรายการ / ยอดเดิมให้เปลี่ยน · งานที่มีรายการอยู่แล้วต้องเปิดงานอีกครั้งก่อนแก้
    """
    from app.modules.repairs.intake import build_items

    with transaction():
        repair = _locked(repair_id, None)
        if repair.claim_count:
            raise ValidationError("งานนี้เปิดเคลมแล้ว ข้อมูลเดิมแก้ไขไม่ได้ — บันทึกในกรอบเคลมแทน")
        if repair.items:
            raise ValidationError("มีรายการซ่อมอยู่แล้ว")
        items = build_items(repair.device.model_id, fault_ids, repair.customer_id)
        if not items:
            raise ValidationError("กรุณาเลือกรายการซ่อม")
        if len(items) > MAX_ITEMS:
            raise ValidationError(f"รายการซ่อมได้ไม่เกิน {MAX_ITEMS} รายการ")
        repair.items = [RepairItem(description=i.description[:255], fault_type_id=i.fault_type_id,
                                   price=master.parse_price(i.price), sort_order=(n + 1) * 10) for n, i in enumerate(items)]
        _sync_wages(repair)
        _bump(repair, actor_id)
        db.session.flush()
        audit.log(AuditAction.UPDATE, "repair", repair.id, before={"items": []}, after={"items": _items_snapshot(repair.items)},
                  actor_id=actor_id, summary=f"ระบุรายการซ่อม {repair.repair_code}")
    return repair


def bulk_fill_items(repair_ids: list[int], fault_ids: list[int], actor_id: int) -> tuple[list[str], list[str]]:
    """ระบุรายการซ่อมชุดเดียวกันให้หลายงาน → (เลขงานที่ใส่แล้ว, ข้อความงานที่ใส่ไม่ได้)"""
    ids = list(dict.fromkeys(repair_ids))
    if not ids:
        raise ValidationError("ยังไม่ได้เลือกงาน")
    if not fault_ids:
        raise ValidationError("กรุณาเลือกรายการซ่อม")
    if len(ids) > BULK_CLOSE_MAX:
        raise ValidationError(f"เปลี่ยนได้ครั้งละไม่เกิน {BULK_CLOSE_MAX} งาน")
    done, problems = [], []
    for rid in ids:
        repair = db.session.get(Repair, rid)
        if repair is None:
            continue
        code = repair.repair_code
        try:
            fill_items(rid, fault_ids, actor_id)
            done.append(code)
        except ServiceError as e:
            problems.append(f"{code}: {e.message}")
    return done, problems


def bulk_close(repair_ids: list[int], to_status_id: int, note: str | None, actor_id: int,
               can_approve: bool, closer_id: int | None = None,
               closer_required: bool = False, fault_ids: list[int] | None = None) -> tuple[list[str], list[str]]:
    """ปิดงานหลายงานพร้อมกัน (จากรายการงานซ่อม) → (เลขงานที่ปิดแล้ว, ข้อความงานที่ปิดไม่ได้)

    แต่ละงานบันทึกแยกกัน (ประวัติสถานะ / audit / ล็อตส่งคืนเหมือนปิดทีละงาน) — งานที่ปิดอยู่แล้วข้าม
    fault_ids = รายการซ่อมที่ใส่ให้เฉพาะงานที่ยังไม่มีรายการ (ไม่มีรายการ = ไม่มีราคาและค่าแรง)
    """
    target = db.session.get(RepairStatus, to_status_id or 0)
    if target is None or not target.is_active or not target.is_closed:
        raise ValidationError("กรุณาเลือกผลการปิดงาน", field="status_id")
    _closer(closer_id)
    ids = list(dict.fromkeys(int(i) for i in repair_ids))
    if not ids:
        raise ValidationError("ยังไม่ได้เลือกงาน")
    if len(ids) > BULK_CLOSE_MAX:
        raise ValidationError(f"ปิดได้ครั้งละไม่เกิน {BULK_CLOSE_MAX} งาน")
    if closer_required:
        need_closer(closer_id)
    done, problems = [], []
    for rid in ids:
        repair = db.session.get(Repair, rid)
        if repair is None:
            continue
        if repair.is_deleted:
            problems.append(f"{repair.repair_code}: งานถูกลบแล้ว")
            continue
        if repair.is_closed:
            problems.append(f"{repair.repair_code}: ปิดงานอยู่แล้ว")
            continue
        try:
            with atomic():  # ปิดไม่ได้ → รายการซ่อมที่เพิ่งใส่ต้องไม่ค้างอยู่
                if fault_ids and target.code != "CLOSED_FAIL" and not repair.items and not repair.claim_count:
                    fill_items(rid, fault_ids, actor_id)
                change_status(rid, target.id, note, repair.version, actor_id, can_approve, closer_id)
            done.append(repair.repair_code)
        except ServiceError as e:
            problems.append(f"{repair.repair_code}: {e.message}")
    return done, problems


def bulk_status(repair_ids: list[int], to_status_id: int, note: str | None, actor_id: int,
                can_approve: bool) -> tuple[list[str], list[str]]:
    """เปลี่ยนสถานะระหว่างซ่อม (ยังไม่ปิดงาน) หลายงานพร้อมกัน → (เลขงานที่เปลี่ยนแล้ว, ข้อความงานที่เปลี่ยนไม่ได้)

    ปิดงานใช้ bulk_close (ต้องเลือกคนปิดงาน) · งานที่ปิดแล้ว / อยู่สถานะนี้อยู่แล้ว ข้าม (แจ้งในรายการที่เปลี่ยนไม่ได้)
    """
    target = db.session.get(RepairStatus, to_status_id or 0)
    if target is None or not target.is_active or target.is_closed or target.code in (stock.PARTNER, stock.CLAIM):
        raise ValidationError("กรุณาเลือกสถานะที่จะเปลี่ยน", field="to_status_id")
    ids = list(dict.fromkeys(int(i) for i in repair_ids))
    if not ids:
        raise ValidationError("ยังไม่ได้เลือกงาน")
    if len(ids) > BULK_CLOSE_MAX:
        raise ValidationError(f"เปลี่ยนได้ครั้งละไม่เกิน {BULK_CLOSE_MAX} งาน")
    done, problems = [], []
    for rid in ids:
        repair = db.session.get(Repair, rid)
        if repair is None:
            continue
        if repair.is_deleted:
            problems.append(f"{repair.repair_code}: งานถูกลบแล้ว")
        elif repair.is_closed:
            problems.append(f"{repair.repair_code}: ปิดงานอยู่แล้ว")
        elif repair.status_id == target.id:  # บอกด้วย ไม่งั้นกดแล้วเงียบ ไม่รู้ว่าทำไมไม่เปลี่ยน
            problems.append(f"{repair.repair_code}: อยู่สถานะนี้อยู่แล้ว")
        else:
            try:
                change_status(rid, target.id, note, repair.version, actor_id, can_approve)
                done.append(repair.repair_code)
            except ServiceError as e:
                problems.append(f"{repair.repair_code}: {e.message}")
    return done, problems


def _bulk_split(repair_ids: list[int], reason) -> tuple[list[Repair], list[str]]:
    """แยกงานที่ทำได้ กับข้อความของงานที่ทำไม่ได้ · reason(repair) → เหตุผลที่ทำไม่ได้ หรือ None"""
    ids = list(dict.fromkeys(int(i) for i in repair_ids))
    if not ids:
        raise ValidationError("ยังไม่ได้เลือกงาน")
    if len(ids) > BULK_CLOSE_MAX:
        raise ValidationError(f"เปลี่ยนได้ครั้งละไม่เกิน {BULK_CLOSE_MAX} งาน")
    ready, problems = [], []
    for rid in ids:
        repair = db.session.get(Repair, rid)
        if repair is None:
            continue
        why = "งานถูกลบแล้ว" if repair.is_deleted else reason(repair)
        if why:
            problems.append(f"{repair.repair_code}: {why}")
        else:
            ready.append(repair)
    return ready, problems


def is_forward(status_id: int | None) -> bool:
    status = db.session.get(RepairStatus, status_id or 0)
    return status is not None and status.is_active and status.code == stock.PARTNER


def bulk_forward(repair_ids: list[int], partner: str | None, note: str | None,
                 actor_id: int) -> tuple[list[str], list[str], str | None]:
    """ส่งต่อหลายงานในใบส่งเดียว → (เลขงานที่ส่ง, ข้อความงานที่ส่งไม่ได้, เลขใบส่ง) · งานที่ส่งไม่ได้ข้าม"""
    if not (partner or "").strip():
        raise ValidationError("กรุณาเลือกช่าง / บริษัทที่ส่งต่อ", field="partner_name")

    def reason(r: Repair) -> str | None:
        if r.is_closed:
            return "ปิดงานอยู่แล้ว"
        return "ส่งต่อไปแล้ว ต้องกดรับคืนก่อนจึงส่งที่อื่นได้" if r.status.code == stock.PARTNER else None

    ready, problems = _bulk_split(repair_ids, reason)
    doc = stock.send_to_partner([r.id for r in ready], partner, note, actor_id)[0] if ready else None
    return [r.repair_code for r in ready], problems, doc


def bulk_receive(repair_ids: list[int], actor_id: int) -> tuple[list[str], list[str]]:
    """รับคืนจากร้านหลายงานพร้อมกัน (กลับไปสถานะก่อนส่งต่อ) · งานที่ไม่ได้ส่งต่ออยู่ข้าม"""
    ready, problems = _bulk_split(repair_ids, lambda r: None if r.status.code == stock.PARTNER else "ไม่ได้ส่งต่ออยู่")
    if ready:
        stock.receive_from_partner([r.id for r in ready], None, actor_id)
    return [r.repair_code for r in ready], problems


def set_actual_price(repair_id: int, price: str | None, version: int, actor_id: int, can_approve: bool) -> Repair:
    if not can_approve:
        raise PermissionDenied("แก้ราคาซ่อมจริงได้เฉพาะผู้มีสิทธิ์อนุมัติ")
    value = master.parse_price(price)
    with transaction():
        repair = _not_locked(_locked(repair_id, version))
        if repair.actual_price != value:
            old = repair.actual_price
            repair.actual_price = value
            _bump(repair, actor_id)
            audit.log(AuditAction.UPDATE, "repair", repair.id, before={"actual_price": old},
                      after={"actual_price": value}, actor_id=actor_id,
                      summary=f"แก้ราคาซ่อมจริง {repair.repair_code}: {old or '-'} → {value or '-'}")
    return repair


def add_note(repair_id: int, body: str, actor_id: int) -> RepairNote:
    text = _text(body, 5000, "หมายเหตุ", "body", True)
    with transaction():
        _not_locked(db.session.get(Repair, repair_id))
        _touch(repair_id, actor_id)  # แก้ไขล่าสุด = เวลาที่มีการเปลี่ยนแปลงใด ๆ ของงาน
        note = RepairNote(repair_id=repair_id, body=text, created_by_id=actor_id)
        db.session.add(note)
        audit.log(AuditAction.CREATE, "repair", repair_id, after={"note": text}, only_changes=False, actor_id=actor_id,
                  summary=f"เพิ่มหมายเหตุ: {_short(text)}")
    return note


def _own_note(repair_id: int, note_id: int, actor_id: int, can_approve: bool) -> RepairNote:
    note = db.session.get(RepairNote, note_id)
    if note is None or note.repair_id != repair_id or note.deleted_at is not None:
        raise NotFound("ไม่พบหมายเหตุ")
    _not_locked(db.session.get(Repair, repair_id))
    if note.created_by_id != actor_id and not can_approve:
        raise PermissionDenied("แก้/ลบได้เฉพาะหมายเหตุของตัวเอง")
    return note


def _short(text: str, n: int = 60) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def update_note(repair_id: int, note_id: int, body: str, actor_id: int, can_approve: bool) -> RepairNote:
    """แก้หมายเหตุ — ข้อความเดิม/ใหม่บันทึกใน audit (แสดงในประวัติการเปลี่ยนแปลงของงาน)"""
    text = _text(body, 5000, "หมายเหตุ", "body", True)
    with transaction():
        note = _own_note(repair_id, note_id, actor_id, can_approve)
        if note.body == text:
            return note
        _touch(repair_id, actor_id)  # แก้ไขล่าสุด = เวลาที่มีการเปลี่ยนแปลงใด ๆ ของงาน
        before = note.body
        note.body, note.updated_at, note.updated_by_id = text, utcnow(), actor_id
        audit.log(AuditAction.UPDATE, "repair", repair_id, before={"note": before}, after={"note": text},
                  actor_id=actor_id, summary=f"แก้หมายเหตุ: {_short(text)}")
    return note


def delete_note(repair_id: int, note_id: int, actor_id: int, can_approve: bool) -> None:
    """ลบแบบซ่อน — ข้อความที่ลบเก็บใน audit"""
    with transaction():
        note = _own_note(repair_id, note_id, actor_id, can_approve)
        note.deleted_at, note.deleted_by_id = utcnow(), actor_id
        _touch(repair_id, actor_id)  # แก้ไขล่าสุด = เวลาที่มีการเปลี่ยนแปลงใด ๆ ของงาน
        audit.log(AuditAction.DELETE, "repair", repair_id, before={"note": note.body}, only_changes=False,
                  actor_id=actor_id, summary=f"ลบหมายเหตุ: {_short(note.body)}")


@dataclass
class PreparedMedia:
    """ไฟล์ที่ตรวจ/แปลงแล้ว พร้อมบันทึก (รูป = WebP ในหน่วยความจำ, วิดีโอ = stream เดิม)"""
    name: str | None
    image: images.ProcessedImage | None = None
    video: media.VideoInfo | None = None
    stream: object = None


def _read_head(item) -> tuple[str | None, object]:
    """รับได้ทั้ง (ชื่อ, bytes) และ FileStorage ของ Flask → (ชื่อ, stream ที่ seek ได้)"""
    if isinstance(item, tuple):
        name, raw = item
        return name, io.BytesIO(raw)
    stream = item.stream
    stream.seek(0)
    return item.filename, stream


def prepare_media(files: list) -> list[PreparedMedia]:
    """ตรวจ/แปลงไฟล์ทั้งหมดก่อนบันทึก — มีไฟล์ใดผิด โยน ValidationError และไม่บันทึกอะไรเลย

    รูป: รับไฟล์ต้นฉบับได้ถึง UPLOAD_MAX_BYTES แล้วย่อ/บีบอัดให้ไฟล์ที่เก็บไม่เกิน 6 MB
    วิดีโอ: MP4 / MOV ไม่เกิน VIDEO_MAX_BYTES และยาวไม่เกิน 1 นาที 30 วินาที
    """
    image_limit = current_app.config["UPLOAD_MAX_BYTES"]
    video_limit = current_app.config["VIDEO_MAX_BYTES"]
    out: list[PreparedMedia] = []
    for item in files:
        name, stream = _read_head(item)
        head = stream.read(16)
        stream.seek(0)
        try:
            if media.is_video(head):
                out.append(PreparedMedia(name, video=media.inspect(stream, video_limit), stream=stream))
                continue
            raw = stream.read(image_limit + 1)
            if len(raw) > image_limit:
                raise ValidationError(f"รูปใหญ่เกิน {image_limit // (1024 * 1024)} MB")
            out.append(PreparedMedia(name, image=images.process(raw)))
        except ValidationError as e:
            raise ValidationError(f"{name or 'ไฟล์'}: {e.message}") from e
    return out


def media_counts(repair_ids: list[int]) -> dict[int, int]:
    """จำนวนไฟล์แนบของหลายงานในคำสั่งเดียว"""
    return {rid: n for rid, n in db.session.execute(
        select(RepairAttachment.repair_id, func.count(RepairAttachment.id))
        .where(RepairAttachment.repair_id.in_(repair_ids or [0]), RepairAttachment.deleted_at.is_(None))
        .group_by(RepairAttachment.repair_id))}


def media_count(repair_id: int, stage: str | None = None) -> int:
    stmt = select(func.count(RepairAttachment.id)).where(RepairAttachment.repair_id == repair_id,
                                                           RepairAttachment.deleted_at.is_(None))
    if stage:
        stmt = stmt.where(RepairAttachment.stage == stage)
    return db.session.execute(stmt).scalar() or 0


def save_media(repair_id: int, prepared: list[PreparedMedia], actor_id: int, kind: str = "PHOTO",
               stage: str = "WORK", claim_id: int | None = None, in_report: tuple[str, ...] = ()) -> int:
    """บันทึกไฟล์ที่ผ่าน prepare_media แล้ว (รูปใช้ kind ที่ส่งมา วิดีโอเป็น VIDEO เสมอ)

    in_report = รูปประกอบเอกสาร (แนบจากหน้าใบสรุป): แนบได้แม้ปิดงานแล้ว และขึ้นท้ายใบสรุปทันที ต่อจากรูปที่ขึ้นอยู่ (ช่วงที่ถ่ายตามที่ส่งมา)
    """
    if not prepared:
        raise ValidationError("กรุณาเลือกรูปหรือวิดีโอ")
    if kind not in ATTACHMENT_KINDS or stage not in ATTACHMENT_STAGES:
        raise ValidationError("ประเภทไฟล์แนบไม่ถูกต้อง")
    storage = get_storage()
    saved_keys: list[str] = []
    added: list[RepairAttachment] = []
    try:
        with transaction():
            repair = _locked(repair_id, None)
            if claim_id is None and not in_report:
                _not_locked(repair)
            existing = sum(a.claim_id == claim_id for a in attachments(repair.id))
            if existing + len(prepared) > MAX_ATTACHMENTS:
                raise ValidationError(f"แนบไฟล์ได้ไม่เกิน {MAX_ATTACHMENTS} ไฟล์ต่องาน (มีแล้ว {existing})")
            _touch(repair_id, actor_id)  # แก้ไขล่าสุด = เวลาที่มีการเปลี่ยนแปลงใด ๆ ของงาน
            if in_report:
                from app.modules.repairs import case_report
                shown = case_report.photos([repair], in_report)[repair.id]
            for p in prepared:
                if p.video:
                    v = p.video
                    key = new_key("repairs", v.extension)
                    storage.save_stream(key, p.stream, v.content_type)
                    saved_keys.append(key)
                    db.session.add(RepairAttachment(
                        repair_id=repair.id, claim_id=claim_id, kind="VIDEO", stage=stage, storage_key=key,
                        original_name=(p.name or "")[:255] or None, content_type=v.content_type,
                        size_bytes=v.size, duration_ms=v.duration_ms, uploaded_by_id=actor_id))
                    continue
                img = p.image
                key = new_key("repairs", img.extension)
                thumb_key = key.rsplit(".", 1)[0] + "_t." + img.extension
                storage.save(key, img.data, img.content_type)
                saved_keys.append(key)
                storage.save(thumb_key, img.thumb, img.content_type)
                saved_keys.append(thumb_key)
                added.append(RepairAttachment(
                    repair_id=repair.id, claim_id=claim_id, kind=kind, stage=stage, storage_key=key, thumb_key=thumb_key,
                    original_name=(p.name or "")[:255] or None, content_type=img.content_type,
                    size_bytes=len(img.data), width=img.width, height=img.height, uploaded_by_id=actor_id))
                db.session.add(added[-1])
            if in_report:
                db.session.flush()
                repair.case_report = (repair.case_report or {}) | {"photos": [*shown, *(a.id for a in added)]}
            n_video = sum(1 for p in prepared if p.video)
            parts = [f"รูป {len(prepared) - n_video} รูป" if len(prepared) > n_video else "",
                     f"วิดีโอ {n_video} ไฟล์" if n_video else ""]
            audit.log(AuditAction.CREATE, "repair_attachment", repair.id, actor_id=actor_id, only_changes=False,
                      after={"count": len(prepared), "videos": n_video, "stage": stage},
                      summary=f"แนบ{' '.join(x for x in parts if x)} ({ATTACHMENT_STAGES[stage]}) {repair.repair_code}")
    except Exception:
        # DB ไม่สำเร็จ → ลบไฟล์ที่อัปโหลดไปแล้ว ไม่ให้มีไฟล์ค้าง
        for key in saved_keys:
            try:
                storage.delete(key)
            except Exception:  # pragma: no cover - log แล้วไปต่อ
                log.exception("ลบไฟล์ค้างไม่สำเร็จ: %s", key)
        raise
    return len(prepared)


def attach_document(repair_id: int, storage_key: str, name: str, size: int, actor_id: int) -> RepairAttachment:
    """ผูกไฟล์ PDF ต้นทางที่อัปโหลดไว้แล้วใน storage เข้ากับงาน (เก็บไว้อ้างอิง / ตรวจทานย้อนหลัง)"""
    with transaction():
        repair = _locked(repair_id, None)
        _touch(repair_id, actor_id)  # แก้ไขล่าสุด = เวลาที่มีการเปลี่ยนแปลงใด ๆ ของงาน
        att = RepairAttachment(repair_id=repair.id, kind="DOC", stage="INTAKE", storage_key=storage_key,
                               original_name=(name or "")[:255] or None, content_type="application/pdf",
                               size_bytes=size, uploaded_by_id=actor_id)
        db.session.add(att)
        db.session.flush()
        audit.log(AuditAction.CREATE, "repair_attachment", repair.id, actor_id=actor_id, only_changes=False,
                  after={"kind": "DOC", "original_name": att.original_name},
                  summary=f"แนบเอกสารต้นทาง (PDF) {repair.repair_code}")
    return att


def add_attachments(repair_id: int, files: list, actor_id: int, kind: str = "PHOTO", stage: str = "WORK") -> int:
    """files = [(ชื่อไฟล์เดิม, เนื้อไฟล์)] หรือ FileStorage — ตรวจทั้งหมดก่อน ถ้ามีไฟล์ใดผิด จะไม่บันทึกเลย"""
    if not files:
        raise ValidationError("กรุณาเลือกรูปหรือวิดีโอ")
    if kind not in ATTACHMENT_KINDS or stage not in ATTACHMENT_STAGES:
        raise ValidationError("ประเภทไฟล์แนบไม่ถูกต้อง")
    return save_media(repair_id, prepare_media(files), actor_id, kind, stage)


def delete_attachment(repair_id: int, attachment_id: int, actor_id: int) -> None:
    """ลบแบบซ่อน (ไฟล์ยังอยู่ใน storage เพื่อตรวจสอบย้อนหลังได้)"""
    with transaction():
        att = db.session.get(RepairAttachment, attachment_id)
        if att is None or att.repair_id != repair_id or att.deleted_at is not None:
            raise NotFound("ไม่พบรูปภาพ")
        repair = _not_deleted(db.session.get(Repair, repair_id))
        if not repair.open_claim or att.claim_id != repair.open_claim.id:
            _not_locked(repair)
        att.deleted_at = utcnow()
        report = repair.case_report or {}
        if attachment_id in (report.get("photos") or []):  # เอาออกจากเอกสารด้วย
            left = [i for i in report["photos"] if i != attachment_id]
            from app.modules.repairs import case_report
            db.session.flush()
            if not left and not case_report.photo_choices(repair):  # ไม่เหลือรูปแล้ว → รูปที่ถ่ายใหม่ขึ้นเองตามปกติ
                repair.case_report = {k: v for k, v in report.items() if k != "photos"} or None
            else:  # [] = รูปที่เหลือเคยเอาออกจากเอกสารแล้ว ต้องไม่กลับมาเอง
                repair.case_report = report | {"photos": left}
        _touch(repair_id, actor_id)  # แก้ไขล่าสุด = เวลาที่มีการเปลี่ยนแปลงใด ๆ ของงาน
        att.deleted_by_id = actor_id
        audit.log(AuditAction.DELETE, "repair_attachment", repair_id, before={"repair_id": repair_id, "attachment_id": att.id,
                  "original_name": att.original_name}, actor_id=actor_id, only_changes=False,
                  summary=f"ลบรูปของงานซ่อม #{repair_id}")


def remove_own_attachment(repair_id: int, attachment_id: int, actor_id: int) -> None:
    """คนที่อัปโหลดเอาไฟล์ระหว่างงานของตัวเองออกได้ ถ้างานยังไม่ปิด"""
    att = attachment_for(repair_id, attachment_id)
    repair = _not_locked(db.session.get(Repair, repair_id))
    if att.uploaded_by_id != actor_id or att.stage != "WORK" or att.claim_id or att.is_doc or repair.is_closed:
        raise PermissionDenied("ลบได้เฉพาะไฟล์ที่ตัวเองอัปโหลด และงานยังไม่ปิด")
    delete_attachment(repair_id, attachment_id, actor_id)


def attachment_for(repair_id: int, attachment_id: int) -> RepairAttachment:
    att = db.session.get(RepairAttachment, attachment_id)
    if att is None or att.repair_id != repair_id or att.deleted_at is not None:
        raise NotFound("ไม่พบรูปภาพ")
    return att


def total_items(items) -> Decimal | None:
    prices = [i.price for i in items if i.price is not None]
    return sum(prices, Decimal("0")) if prices else None


def open_count_by_customer(customer_ids: list[int]) -> dict[int, int]:
    if not customer_ids:
        return {}
    rows = db.session.execute(
        select(Repair.customer_id, func.count(Repair.id)).join(Repair.status)
        .where(Repair.customer_id.in_(customer_ids), RepairStatus.is_closed.is_(False), RepairStatus.code != stock.PARTNER,
               Repair.is_active.is_(True))
        .group_by(Repair.customer_id))
    return {c: n for c, n in rows}


def status_counts() -> tuple[list[tuple[RepairStatus, int]], int]:
    """[(สถานะ, จำนวนงาน)] เรียงตามลำดับสถานะ + จำนวนงานที่ยังไม่ปิดและอยู่กับเรา (ไม่รวมที่ส่งต่อ)"""
    counts = dict(db.session.execute(select(Repair.status_id, func.count(Repair.id)).where(Repair.is_active.is_(True))
                                     .group_by(Repair.status_id)).all())
    statuses = db.session.execute(select(RepairStatus).order_by(RepairStatus.sort_order, RepairStatus.id)).scalars()
    rows = [(st, counts.get(st.id, 0)) for st in statuses if st.is_active or counts.get(st.id)]
    return rows, sum(n for st, n in rows if not st.is_closed and st.code != stock.PARTNER)
