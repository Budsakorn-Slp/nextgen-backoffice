"""รายการสิทธิ์ทั้งหมดของระบบ (source of truth)

- `flask rbac sync` จะเพิ่ม permission ที่ยังไม่มีในฐานข้อมูลตามรายการนี้
- สิทธิ์ของ role ที่สร้างไว้แล้วจะไม่ถูกเขียนทับ (แก้ได้จากหน้า Admin)
- รวมโมดูลของ Phase ถัดไปไว้ด้วย เพื่อให้ตารางสิทธิ์พร้อมใช้ตั้งแต่แรก
"""
from __future__ import annotations

ACTION_LABELS: dict[str, str] = {
    "view": "ดู",
    "create": "สร้าง",
    "edit": "แก้ไข",
    "delete": "ลบ",
    "import": "นำเข้า",
    "export": "ส่งออก",
    "approve": "อนุมัติ",
    "view_price": "ดูราคา",
}

ACTION_ORDER = list(ACTION_LABELS)

# module code → (ชื่อที่แสดง, [actions])
MODULES: dict[str, tuple[str, list[str]]] = {
    "dashboard": ("แดชบอร์ด", ["view"]),
    "customers": ("ลูกค้า", ["view", "create", "edit", "delete", "export"]),
    "devices": ("อุปกรณ์", ["view", "create", "edit", "delete", "export"]),
    # view_price = เห็นราคาตอนติ๊กอาการ / ราคาประเมิน (ไม่มี = ติ๊กอาการได้อย่างเดียว ระบบคิดราคาตามใบราคาให้)
    "repairs": ("งานซ่อม", ["view", "create", "edit", "delete", "export", "approve", "view_price"]),
    "imports": ("นำเข้า Google Sheets", ["view", "import"]),
    "ocr": ("OCR", ["view", "create"]),
    "quotations": ("ใบเสนอราคา", ["view", "create", "edit", "delete", "export", "approve"]),
    "master_data": ("ข้อมูลหลัก (Master Data)", ["view", "create", "edit", "delete"]),
    "price_list": ("ใบราคาซ่อม (รายการซ่อม + ราคา)", ["view", "create", "edit"]),
    "reports": ("รายงาน", ["view", "export"]),
    "users": ("ผู้ใช้งาน", ["view", "create", "edit"]),
    "roles": ("บทบาทและสิทธิ์", ["view", "create", "edit"]),
    "settings": ("ตั้งค่าระบบ", ["view", "edit"]),
    "audit": ("ประวัติการใช้งาน (Audit Log)", ["view", "export"]),
}

SUPER_ADMIN = "SUPER_ADMIN"
STAFF = "STAFF"

_ALL = [(m, a) for m, (_, actions) in MODULES.items() for a in actions]

# สิทธิ์เริ่มต้น (ใช้ตอนสร้าง role ครั้งแรกเท่านั้น) — SUPER_ADMIN ผ่านทุกสิทธิ์โดยไม่ต้องกำหนด
DEFAULT_ROLES: dict[str, dict] = {
    SUPER_ADMIN: {
        "name": "ผู้ดูแลระบบสูงสุด",
        "description": "เข้าถึงได้ทุกส่วนของระบบ",
        "permissions": [],
    },
    STAFF: {
        "name": "คนรับงาน/QC",
        "description": "รับเครื่อง ตรวจสภาพ (QC) ติ๊กอาการ และบันทึกงานซ่อม (ไม่เห็นราคา)",
        # ไม่มี dashboard.view → หน้าภาพรวมเป็นตารางสถานะเครื่องแทนแดชบอร์ด
        "permissions": [
            ("customers", "view"), ("customers", "create"), ("customers", "edit"),
            ("devices", "view"), ("devices", "create"), ("devices", "edit"),
            ("repairs", "view"), ("repairs", "create"), ("repairs", "edit"),
            ("repairs", "delete"),  # ลบงาน = ซ่อนจากรายการ (ข้อมูลยังเก็บไว้ ค้นหาเจอ)
            ("ocr", "view"), ("ocr", "create"),
            # ไม่มี price_list / quotations / repairs.view_price → ไม่เห็นราคาเลย (รับงาน + ติ๊กอาการเท่านั้น)
            ("master_data", "view"), ("master_data", "create"), ("master_data", "edit"),  # ข้อมูลรุ่นเครื่อง (บันทึกผู้แก้ล่าสุด)
        ],
    },
}


def all_permission_keys() -> list[tuple[str, str]]:
    return list(_ALL)


def describe(module: str, action: str) -> str:
    label = MODULES.get(module, (module, []))[0]
    return f"{ACTION_LABELS.get(action, action)} {label}"
