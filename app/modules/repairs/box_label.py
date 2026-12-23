"""ใบปะหน้ากล่อง (สติกเกอร์ 100 × 75 มม. แบบใบปะหน้าพัสดุ) — พิมพ์ตอนรับเครื่อง แปะที่กล่อง

เลือกได้ว่าจะพิมพ์ข้อมูลอะไร และแก้ข้อความก่อนพิมพ์ได้ (แก้เฉพาะบนสติกเกอร์ ไม่เปลี่ยนข้อมูลงาน)
บาร์โค้ด Code 128 ของเลขที่งาน สร้างเป็น SVG เอง (ไม่ต้องใช้ไลบรารีเพิ่ม) ยิงสแกนเนอร์ค้นงานได้
"""
from __future__ import annotations

from dataclasses import dataclass

from markupsafe import escape

from app.core.timeutil import format_thai_date, to_local
from app.modules.repairs.models import Repair

# ข้อมูลที่เลือกพิมพ์ได้ (เรียงตามตำแหน่งบนสติกเกอร์) · เลขที่งาน + บาร์โค้ด พิมพ์เสมอ
FIELDS = {
    "customer": "บริษัท",
    "lot": "ล็อต",
    "ref": "เลขอ้างอิงบริษัท",
    "received": "วันที่รับ",
    "device": "รุ่นเครื่อง",
    "sn": "SN / IMEI",
    "symptom": "อาการที่แจ้ง",
    "items": "อาการที่ติ๊ก",
    "soh": "SOH",
    "origin": "ORI / NON",
    "conditions": "สภาพที่ตรวจพบ",
    "accessories": "อุปกรณ์ที่มากับเครื่อง",
    "condition_note": "หมายเหตุสภาพ",
    "qc": "ผู้ตรวจ (QC)",
    "shop": "ร้านซ่อม",
    "due": "กำหนดส่ง",
}
DEFAULT_FIELDS = ("customer", "lot", "received", "device", "sn", "symptom", "items", "soh", "origin", "conditions", "qc")
SHORT = {"received", "soh", "origin", "qc", "shop", "due", "lot", "ref"}  # ช่องเล็ก วางคู่กันได้ 2 ช่องต่อแถว
MAX_VALUE = 160
MAX_NOTE = 120


def _lot(r: Repair) -> str:
    b = r.import_batch
    if not b:
        return ""
    name, day = b.short_name
    return " · ".join(x for x in (name, day, f"ลำดับ {r.sheet_seq}" if r.sheet_seq else "") if x)


def values(r: Repair) -> dict[str, str]:
    """ค่าจากงาน (ก่อนแก้)"""
    d = r.device
    return {
        "customer": r.customer.full_name if r.customer else "",
        "lot": _lot(r),
        "ref": r.ref_display or "",
        "received": format_thai_date(to_local(r.received_at).date()) if r.received_at else "",
        "device": d.title if d else "",
        "sn": " / ".join(x for x in ((d.serial_number, d.imei1) if d else ()) if x),
        "symptom": " ".join((r.problem_description or "").split()),
        "items": ", ".join(i.description for i in r.items),  # อาการที่ร้านตรวจพบและติ๊กไว้ (ไม่แสดงราคา)
        "soh": f"{r.battery_health}%" if r.battery_health is not None else "",
        "origin": r.parts_origin or "",
        "conditions": ", ".join(r.conditions or []),
        "accessories": r.accessories or "",
        "condition_note": " ".join((r.condition_note or "").split()),
        "qc": r.qc.name if r.qc else "",
        "shop": r.repair_shop.name if r.repair_shop else "",
        "due": format_thai_date(r.due_date) if r.due_date else "",
    }


@dataclass
class Line:
    key: str
    label: str
    value: str
    short: bool


@dataclass
class Label:
    code: str
    lines: list[Line]
    note: str
    fields: tuple[str, ...]
    edits: dict[str, str]  # ค่าที่แสดงในช่องแก้ไข (ทุกฟิลด์)
    query: dict  # พารามิเตอร์สำหรับลิงก์หน้าพิมพ์

    @property
    def short_keys(self) -> set[str]:
        return SHORT

    def barcode(self) -> str:
        return code128_svg(self.code)


MAX_BATCH = 300  # พิมพ์พร้อมกันได้ครั้งละไม่เกิน


def build(r: Repair, args, editable: bool = True) -> Label:
    """args = request.args: f (ฟิลด์ที่เลือก, มี fs=1 เมื่อส่งฟอร์มแล้ว) · v_<key> (ข้อความที่แก้) · note
    editable=False (พิมพ์หลายเครื่อง) = ใช้ข้อมูลของแต่ละงานตามจริง ไม่รับข้อความที่แก้"""
    base = values(r)
    fields = tuple(k for k in FIELDS if k in args.getlist("f")) if args.get("fs") else DEFAULT_FIELDS
    edits = {}
    for k in FIELDS:
        raw = args.get(f"v_{k}") if editable else None
        edits[k] = " ".join(raw.split())[:MAX_VALUE] if raw is not None else base[k]
    note = " ".join((args.get("note") or "").split())[:MAX_NOTE]
    lines = [Line(k, FIELDS[k], edits[k], k in SHORT) for k in fields if edits[k]]
    query = {"fs": "1", "f": list(fields), "note": note}
    query.update({f"v_{k}": v for k, v in edits.items() if v != base[k]})  # ส่งเฉพาะที่แก้
    return Label(code=r.repair_code, lines=lines, note=note, fields=fields, edits=edits, query=query)


# ---------------------------------------------------------------- Code 128 (ชุด B: ตัวอักษร ASCII 32–127)
_PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 "
    "113222 123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 "
    "212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 "
    "113123 113321 133121 313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 "
    "314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 "
    "241211 221114 413111 241112 134111 111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 "
    "214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 114131 311141 411131 211412 211214 "
    "211232 2331112"
).split()
START_B, STOP = 104, 106


def code128_values(text: str) -> list[int]:
    data = [ord(c) - 32 for c in text if 32 <= ord(c) < 128]
    check = (START_B + sum(i * v for i, v in enumerate(data, 1))) % 103
    return [START_B, *data, check, STOP]


def code128_svg(text: str, height: int = 40) -> str:
    """SVG บาร์โค้ด (หน่วย = โมดูล, มีขอบเงียบ 10 โมดูลซ้ายขวา) — ย่อขยายด้วย CSS ได้โดยไม่เบลอ"""
    x, bars = 10, []
    for v in code128_values(text):
        for i, w in enumerate(_PATTERNS[v]):
            w = int(w)
            if i % 2 == 0:
                bars.append(f"M{x} 0h{w}v{height}h-{w}z")
            x += w
    width = x + 10
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" preserveAspectRatio="none" '
            f'role="img" aria-label="{escape(text)}"><path d="{"".join(bars)}" fill="#000"/></svg>')
