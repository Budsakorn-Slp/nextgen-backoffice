"""รายงานการซ่อมรายเครื่อง (ใบสรุปรายการซ่อม แบบรายละเอียด) — ส่งให้บริษัท / ประกันพิจารณาการเปลี่ยนอะไหล่

ร้านกรอกเองที่หน้างาน (กรอบ "รายงานการซ่อม") เก็บใน repairs.case_report
ช่องที่ระบบรู้อยู่แล้วเติมให้อัตโนมัติ (ยี่ห้อ / รุ่น / IMEI, อาการที่ตรวจพบ, รายการอะไหล่, อาการที่บริษัทแจ้ง)
ช่องที่กรอกเองแล้วจะใช้ค่าที่กรอก · ล้างช่องให้ว่าง = กลับไปใช้ค่าอัตโนมัติ
"""
from __future__ import annotations

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import ValidationError
from app.modules.repairs.models import Repair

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
PHOTO_NOTE = "รบกวนแนบรูปภาพประกอบความเสียหาย หรือจุดที่ตรวจพบความผิดปกติ (ถ้ามี) เพื่อใช้เป็นข้อมูลประกอบการพิจารณาด้วยครับ"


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


def save(repair_id: int, form, actor_id: int) -> Repair:
    """บันทึกจากฟอร์ม — ค่าที่ตรงกับค่าอัตโนมัติไม่เก็บ (ข้อมูลงานเปลี่ยน ค่าอัตโนมัติตามไปด้วย)"""
    from app.modules.repairs import services

    with transaction():
        repair = services._not_deleted(services._locked(repair_id, None))
        filled = auto(repair)
        data = {}
        for key, (label, limit, multi) in FIELDS.items():
            raw = (form.get(key) or "").replace("\r\n", "\n").strip()
            if not multi:
                raw = " ".join(raw.split())
            if len(raw) > limit:
                raise ValidationError(f"{label} ยาวเกิน {limit} ตัวอักษร", field=key)
            if raw and raw != filled.get(key, "").strip():
                data[key] = raw
        before = repair.case_report or {}
        if data != before:
            repair.case_report = data or None
            services._bump(repair, actor_id)
            audit.log(AuditAction.UPDATE, "repair", repair.id, before={"case_report": before},
                      after={"case_report": data}, actor_id=actor_id,
                      summary=f"{repair.repair_code}: แก้รายงานการซ่อม")
    return repair
