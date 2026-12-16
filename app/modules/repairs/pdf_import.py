"""แท็บ "เพิ่มด้วย PDF": อ่านแบบฟอร์มส่งมอบอุปกรณ์ → เติมฟอร์มรับเครื่อง → ผูกไฟล์ PDF กับงาน

ขั้นตอน
1. upload(): ตรวจ/อ่าน PDF แล้วเก็บไฟล์ใน storage ทันที (key สุ่ม ไม่มีข้อมูลลูกค้าใน key)
   ฟอร์มถือแค่ token ที่ลงลายเซ็น (กันแก้ key) — ไม่ต้องอัปโหลดซ้ำตอนกดบันทึก
2. ผู้ใช้ตรวจทานข้อมูลเทียบกับเอกสาร ติ๊กอาการ (รวมราคาตามรุ่น) แนบไฟล์/เขียนหมายเหตุ
3. link(): งานที่สร้างได้ external_ref = เลขที่สัญญาบริการ (Service Number) + source_doc = ข้อมูลทั้งหมดที่อ่านได้
   และไฟล์ PDF เป็นไฟล์แนบประเภท DOC → ค้นหาด้วยเลข SR / เปิดเอกสารเทียบย้อนหลังได้
"""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select, update

from app.core.db import transaction
from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.master_data import services as master
from app.modules.repairs import handover_pdf, services
from app.modules.repairs.filters import local_today
from app.modules.repairs.models import Repair
from app.modules.repairs.sheet_import import _capacity, _color, _model_key
from app.services.storage import get_storage, new_key

TOKEN_MAX_AGE = 24 * 3600
LOCAL_INPUT_FMT = "%Y-%m-%dT%H:%M"
# ข้อมูลเครื่องที่เทียบกับงานได้ (คีย์ในเอกสาร → ชื่อ)
COMPARE = [("model", "รุ่น"), ("capacity", "ความจุ"), ("color", "สี"), ("serial", "Serial Number"), ("imei", "IMEI")]


def _signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.secret_key, salt="handover-pdf")


def _doc(token: str, key: str, name: str, size: int, raw: bytes, parsed: handover_pdf.Handover,
         with_photos: bool = True) -> dict:
    return {"token": token, "key": key, "name": name, "size": size, "raw": raw,
            "fields": parsed.fields, "labels": handover_pdf.LABELS, "ref": parsed.get("service_number"),
            "photos": parsed.photos if with_photos else [], "day": parsed.handover_day}


def upload(file) -> dict:
    if file is None or not file.filename:
        raise ValidationError("กรุณาเลือกไฟล์ PDF", field="pdf")
    raw = file.read(handover_pdf.MAX_BYTES + 1)
    parsed = handover_pdf.read(raw)
    if parsed.get("service_number"):
        ensure_new(parsed.get("service_number"))
    key = new_key("repair-docs", "pdf")
    get_storage().save(key, raw, "application/pdf")
    name = (file.filename or "handover.pdf").replace("\\", "/").rsplit("/", 1)[-1][:255]
    token = _signer().dumps({"k": key, "n": name})
    return _doc(token, key, name, len(raw), raw, parsed)


def load(token: str, with_photos: bool = True) -> dict:
    """token จากฟอร์ม → อ่าน PDF จาก storage ใหม่ (ข้อมูลเอกสารมาจากไฟล์จริงเสมอ)"""
    try:
        data = _signer().loads(token or "", max_age=TOKEN_MAX_AGE)
        key, name = data["k"], data["n"]
    except (BadSignature, KeyError, TypeError) as e:
        raise ValidationError("ไฟล์ PDF หมดอายุหรือไม่ถูกต้อง กรุณาอัปโหลดใหม่") from e
    if not key.startswith("repair-docs/"):
        raise ValidationError("ไฟล์ PDF ไม่ถูกต้อง กรุณาอัปโหลดใหม่")
    try:
        raw = get_storage().open(key)
    except Exception as e:
        raise ValidationError("ไม่พบไฟล์ PDF ที่อัปโหลดไว้ กรุณาอัปโหลดใหม่") from e
    return _doc(token, key, name, len(raw), raw, handover_pdf.read(raw), with_photos)


def ensure_new(ref: str) -> None:
    """เอกสารเดิม (Service Number ซ้ำ) รับเข้าไปแล้ว → ไม่ให้รับซ้ำ"""
    code = db.session.execute(select(Repair.repair_code).where(Repair.external_ref == ref)).scalar()
    if code:
        raise ValidationError(f"เอกสาร {ref} รับเข้าระบบแล้ว (งาน {code}) — ค้นหาด้วยเลข {ref} ได้ที่รายการซ่อม")


def _company_id(doc: dict) -> int | None:
    """เลือกบริษัทให้อัตโนมัติ: ผู้ส่งมอบ → บริษัท Partner → InCover (เจ้าของแบบฟอร์ม)"""
    from app.modules.repairs import intake

    companies = intake.companies(None)
    for want in (doc["fields"].get("delivered_by"), doc["fields"].get("partner_company"), "incover"):
        key = (want or "").lower().replace(" ", "")
        if not key:
            continue
        for c in companies:
            name = c.full_name.lower().replace(" ", "")
            if key in name or name in key:
                return c.id
    return None


def form_values(doc: dict, shops, customer_id: str | None = None, qc_id: str | None = None) -> dict:
    """ข้อมูลในเอกสาร → ค่าเริ่มต้นของฟอร์มรับเครื่อง (ผู้ใช้แก้ได้ก่อนบันทึก)"""
    f = doc["fields"]
    v: dict = {"customer_id": customer_id or _company_id(doc) or "", "qc_id": qc_id or "",
               "fault_ids": [], "conditions": [], "accessories": [],
               "capacity": _capacity(f.get("capacity", "")), "color": _color(f.get("color", "")),
               "serial_number": f.get("serial", ""), "problem_description": f.get("issue", "")}
    imeis = handover_pdf.Handover(f).imeis
    v["imei1"], v["imei2"] = (imeis + ["", ""])[:2]
    model = {_model_key(m.name): m for m in master.models(active_only=True)}.get(_model_key(f.get("model", "")))
    if model is not None:
        v |= {"model_id": model.id, "brand_id": model.brand_id}
    else:
        v["model_text"] = f.get("model", "")
    notes = [f"ประเภทเครื่อง: {f['device_category']}" if f.get("device_category") else "",
             f"สภาพก่อนส่งมอบ: {f['condition']}" if f.get("condition") else ""]
    v["condition_note"] = "\n".join(n for n in notes if n)
    day = doc.get("day")
    if day and day < local_today():  # ส่งมอบวันก่อน → วันที่รับ = วันส่งมอบ 09:00
        v["received_at"] = datetime.combine(day, time(9, 0)).strftime(LOCAL_INPUT_FMT)
    return v


def link(repair_id: int, doc: dict, actor_id: int) -> None:
    """ผูกเอกสารกับงาน: เลขอ้างอิง + ข้อมูลที่อ่านได้ + ไฟล์ PDF"""
    with transaction():
        values = {"source_doc": {"type": "HANDOVER", "file": doc["name"], "fields": doc["fields"]}}
        if doc.get("ref"):
            values["external_ref"] = doc["ref"][:100]
        db.session.execute(update(Repair).where(Repair.id == repair_id).values(**values))
    services.attach_document(repair_id, doc["key"], doc["name"], doc["size"], actor_id)


def compare(repair: Repair) -> list[dict]:
    """เทียบข้อมูลเครื่องในงานกับเอกสารต้นทาง → [{label, doc, job, ok}]"""
    f = (repair.source_doc or {}).get("fields") or {}
    d = repair.device
    job = {"model": d.model_name or "", "capacity": d.capacity or "", "color": d.color or "",
           "serial": d.serial_number or "", "imei": " / ".join(x for x in (d.imei1, d.imei2) if x)}
    norm = {"model": _model_key, "capacity": _capacity, "color": lambda s: _color(s).lower(),
            "serial": lambda s: (s or "").replace(" ", "").upper()}
    out = []
    for key, label in COMPARE:
        doc_value = f.get(key, "")
        if not doc_value:
            continue
        if key == "imei":
            ok = set(handover_pdf.Handover(f).imeis) <= {d.imei1, d.imei2}
        else:
            fn = norm[key]
            ok = fn(doc_value) == fn(job[key])
        out.append({"label": label, "doc": doc_value, "job": job[key], "ok": ok})
    return out


__all__ = ["upload", "load", "ensure_new", "form_values", "link", "compare"]
