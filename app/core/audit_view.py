"""แปลง audit log เป็นข้อความที่อ่านรู้เรื่องในหน้างาน: แก้อะไร จากอะไรเป็นอะไร ทำจากเครื่องไหน"""
from __future__ import annotations

from datetime import date, datetime

from app.core.i18n import translate
from app.extensions import db

LABELS = {
    "received_at": "วันที่รับเครื่อง", "problem_description": "อาการ", "accessories": "อุปกรณ์ที่ให้มา",
    "condition_note": "สภาพเครื่อง", "repair_shop_id": "ร้านซ่อม", "technician": "ช่างที่รับงานต่อ", "qc_id": "QC",
    "estimated_price": "ราคาประเมิน", "battery_health": "สุขภาพแบต", "conditions": "สภาพเครื่อง",
    "parts_origin": "ORI/NON", "due_date": "กำหนดส่ง", "items": "รายการซ่อม", "actual_price": "ราคาซ่อมจริง",
    "note": "หมายเหตุ", "closer": "คนปิดงาน", "claim_items": "อาการที่ตรวจพบ", "claim_note": "หมายเหตุ",
    "count": "จำนวนไฟล์", "original_name": "ชื่อไฟล์",
}
PRICES = {"estimated_price", "actual_price"}


def _name(key: str, value) -> str:
    """เลขอ้างอิง → ชื่อ"""
    from app.modules.master_data.models import QcPerson, RepairShop

    model = {"repair_shop_id": RepairShop, "qc_id": QcPerson}.get(key)
    row = db.session.get(model, value) if model and isinstance(value, int) else None
    return row.name if row else str(value)


def _show(key: str, value, prices: bool) -> str:
    if value is None or value == "" or value == []:
        return "-"
    if key == "items" and isinstance(value, list):  # "เปลี่ยนจอ: 2500" → ตัดราคาออกถ้าไม่มีสิทธิ์ดูราคา
        return ", ".join(str(v) if prices else str(v).rsplit(": ", 1)[0] for v in value)
    if isinstance(value, list):
        return ", ".join(translate(str(v)) for v in value)
    if key in ("received_at", "due_date"):
        from app.core.timeutil import format_thai_date, format_thai_datetime
        try:
            return format_thai_datetime(datetime.fromisoformat(value)) if key == "received_at" else format_thai_date(date.fromisoformat(value))
        except (ValueError, TypeError):
            return str(value)
    return _name(key, value)


def changes(log, prices: bool) -> list[dict]:
    """[{label, before, after}] เฉพาะช่องที่คนอ่านเข้าใจ"""
    before, after = log.before_data or {}, log.after_data or {}
    out = []
    for key, label in LABELS.items():
        if (key not in before and key not in after) or (key in PRICES and not prices):
            continue
        if log.action == "CREATE" and after.get(key) in (None, "", []):
            continue
        a, b = _show(key, before.get(key), prices), _show(key, after.get(key), prices)
        if a != b:
            out.append({"label": label, "before": a if key in before else None, "after": b if key in after else "-"})
    return out


def place(log) -> str:
    """ทำจากที่ไหน: ชนิดเครื่อง · เบราว์เซอร์ · IP"""
    ua = log.user_agent or ""
    if not ua and not log.ip_address:
        return ""
    device = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                  ("Macintosh", "Mac"), ("Linux", "Linux")) if k in ua), "")
    browser = next((n for k, n in (("Edg", "Edge"), ("OPR/", "Opera"), ("Line/", "LINE"), ("CriOS", "Chrome"),
                                   ("Chrome/", "Chrome"), ("Firefox/", "Firefox"), ("Safari/", "Safari")) if k in ua), "")
    return " · ".join(x for x in (device, browser, f"IP {log.ip_address}" if log.ip_address else "") if x)
