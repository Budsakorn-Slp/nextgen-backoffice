"""รายละเอียดการซ่อมรายเครื่อง (ต่อท้ายใบสรุปรายการซ่อม) — ส่งให้บริษัท / ประกันพิจารณาการเปลี่ยนอะไหล่

ร้านกรอกเองที่หน้าใบสรุป (ช่องพิมพ์ทีละเครื่อง) หรือที่หน้างาน เก็บใน repairs.case_report
ช่องที่ระบบรู้อยู่แล้วเติมให้อัตโนมัติ (ยี่ห้อ / รุ่น / IMEI, อาการที่ตรวจพบ, รายการอะไหล่, อาการที่บริษัทแจ้ง)
ช่องที่กรอกเองแล้วจะใช้ค่าที่กรอก · ล้างช่องให้ว่าง = กลับไปใช้ค่าอัตโนมัติ
รูปประกอบ: case_report["photos"] = เลขไฟล์แนบของงานที่เลือกให้ขึ้นในเอกสาร (ตามลำดับที่แนบ)
"""
from __future__ import annotations

from sqlalchemy import select

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.repairs.models import Repair, RepairAttachment

PHOTO_KINDS = ("PHOTO", "STICKER", "REF")

# คีย์ → (หัวข้อ, ความยาวสูงสุด, หลายบรรทัด)
FIELDS: dict[str, tuple[str, int, bool]] = {
    "customer_name": ("Customer Name", 200, False),
    "damage": ("ความเสียหายที่ YB ตรวจพบ", 2000, True),
    "part_reasons": ("สาเหตุที่ต้องเปลี่ยนอะไหล่แต่ละรายการ", 2000, True),
    "parts": ("รายการอะไหล่ที่เปลี่ยน", 2000, True),
    "cause": ("สาเหตุและอาการเสียที่เกี่ยวข้อง", 2000, True),
    "necessity": ("เหตุผลความจำเป็นในการเปลี่ยนอะไหล่", 2000, True),
    "duration": ("ระยะเวลาประมาณการในการซ่อม", 100, False),
}


def device_line(r: Repair) -> str:
    """รายละเอียดมือถือ: ยี่ห้อ / รุ่น / IMEI (เติมอัตโนมัติเสมอ)"""
    d = r.device
    ident = " / ".join(x for x in (d.imei1, d.imei2) if x) or d.serial_number or "-"
    model = " ".join(x for x in (d.model_name, d.capacity, d.color) if x)
    return f"{d.brand.name} / {model} / IMEI {ident}" if (d.imei1 or d.imei2) else f"{d.brand.name} / {model} / SN {ident}"


def auto(r: Repair) -> dict[str, str]:
    """ค่าที่ระบบเติมให้ ถ้ายังไม่ได้กรอกเอง"""
    items = [i.description for i in r.items]
    found = [*items, *(r.conditions or [])]
    if r.condition_note:
        found.append(r.condition_note)
    doc_fields = (r.source_doc or {}).get("fields") or {}
    return {
        "customer_name": doc_fields.get("customer_name") or "",
        "damage": ", ".join(dict.fromkeys(found)),
        "parts": "\n".join(f"{n}. {name}" for n, name in enumerate(items, start=1)),
        "cause": (r.reported or {}).get("symptom") or r.problem_description or "",
    }


def values(r: Repair) -> dict[str, str]:
    """ค่าที่ใช้แสดง / พิมพ์: ที่กรอกเอง ไม่มี → ค่าอัตโนมัติ"""
    saved, filled = r.case_report or {}, auto(r)
    return {k: saved.get(k) or filled.get(k, "") for k in FIELDS}


def edited(r: Repair) -> set[str]:
    return {k for k, v in (r.case_report or {}).items() if v}


def photos(repairs: list[Repair]) -> dict[int, list[int]]:
    """รูปที่เลือกให้ขึ้นในเอกสาร ต่องาน (query เดียว · ไม่มีงานไหนเลือกรูป = ไม่ query)"""
    want = {r.id: list((r.case_report or {}).get("photos") or []) for r in repairs}
    ids = [i for v in want.values() for i in v]
    if not ids:
        return {}
    live = {(rid, aid) for rid, aid in db.session.execute(
        select(RepairAttachment.repair_id, RepairAttachment.id)
        .where(RepairAttachment.id.in_(ids), RepairAttachment.deleted_at.is_(None)))}
    return {rid: [i for i in v if (rid, i) in live] for rid, v in want.items()}


def photo_choices(repair: Repair) -> list[tuple[int, bool]]:
    """รูปทั้งหมดของงาน (ไม่รวมวิดีโอ / PDF): (เลขไฟล์, ขึ้นในเอกสารไหม) — รูปที่เลือกอยู่หน้า ตามลำดับในเอกสาร"""
    chosen = photos([repair]).get(repair.id, [])
    rest = db.session.execute(select(RepairAttachment.id).where(
        RepairAttachment.repair_id == repair.id, RepairAttachment.deleted_at.is_(None),
        RepairAttachment.kind.in_(PHOTO_KINDS), RepairAttachment.id.not_in(chosen or [0])).order_by(RepairAttachment.id)).scalars()
    return [(i, True) for i in chosen] + [(i, False) for i in rest]


def _photo_ids(repair: Repair, raw: str) -> list[int]:
    ids = list(dict.fromkeys(int(x) for x in raw.split(",") if x.strip().isdigit()))
    ours = {i for i, _ in photo_choices(repair)}
    if any(i not in ours for i in ids):
        raise ValidationError("ไม่พบรูปภาพ")
    return ids


def save(repair_id: int, form, actor_id: int, partial: bool = False) -> Repair:
    """บันทึกจากฟอร์ม — ค่าที่ตรงกับค่าอัตโนมัติไม่เก็บ (ข้อมูลงานเปลี่ยน ค่าอัตโนมัติตามไปด้วย) · partial = แก้เฉพาะช่องที่ส่งมา ช่องอื่นคงเดิม"""
    from app.modules.repairs import services

    with transaction():
        repair = services._not_deleted(services._locked(repair_id, None))
        filled = auto(repair)
        data = {}
        for key, (label, limit, multi) in FIELDS.items():
            if partial and key not in form:
                if (repair.case_report or {}).get(key):
                    data[key] = repair.case_report[key]
                continue
            raw = (form.get(key) or "").replace("\r\n", "\n").strip()
            if not multi:
                raw = " ".join(raw.split())
            if len(raw) > limit:
                raise ValidationError(f"{label} ยาวเกิน {limit} ตัวอักษร", field=key)
            if raw and raw != filled.get(key, "").strip():
                data[key] = raw
        before = repair.case_report or {}
        shots = _photo_ids(repair, form["photos"]) if partial and "photos" in form else before.get("photos")
        if shots:
            data["photos"] = shots
        if data != before:
            repair.case_report = data or None
            services._bump(repair, actor_id)
            audit.log(AuditAction.UPDATE, "repair", repair.id, before={"case_report": before},
                      after={"case_report": data}, actor_id=actor_id,
                      summary=f"{repair.repair_code}: แก้รายละเอียดการซ่อม")
    return repair
