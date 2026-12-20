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
    "dashboard": ("หน้าสรุปตัวเลข", ["view"]),
    "customers": ("ลูกค้า", ["view", "create", "edit", "delete", "export"]),
    "devices": ("เครื่องของลูกค้า", ["view", "create", "edit", "delete", "export"]),
    # view_price = เห็นราคาตอนติ๊กอาการ / ราคาประเมิน (ไม่มี = ติ๊กอาการได้อย่างเดียว ระบบคิดราคาตามใบราคาให้)
    "repairs": ("งานซ่อม", ["view", "create", "edit", "delete", "export", "approve", "view_price"]),
    "imports": ("นำเข้า Google Sheets", ["view", "import"]),
    "ocr": ("อ่านข้อมูลจากรูปถ่าย (OCR)", ["view", "create"]),
    "quotations": ("ใบเสนอราคา", ["view", "create", "edit", "delete", "export", "approve"]),
    "master_data": ("ข้อมูลตั้งต้น (ยี่ห้อ รุ่น ร้านซ่อม อาการ)", ["view", "create", "edit", "delete"]),
    "price_list": ("ใบราคาซ่อม (รายการซ่อม + ราคา)", ["view", "create", "edit"]),
    "wages": ("ค่าแรงและรายได้ช่าง", ["view", "edit"]),
    "reports": ("รายงาน", ["view", "export"]),
    "users": ("บัญชีผู้ใช้", ["view", "create", "edit"]),
    "roles": ("บทบาทและสิทธิ์", ["view", "create", "edit"]),
    "settings": ("ตั้งค่าระบบ", ["view", "edit"]),
    "audit": ("ประวัติว่าใครทำอะไร", ["view", "export"]),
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


_STAFF_PERMS = DEFAULT_ROLES[STAFF]["permissions"]

# แม่แบบบทบาท: เลือกในหน้าเพิ่มบทบาท → ได้รหัส ชื่อ และสิทธิ์เริ่มต้นทันที (ปรับเพิ่ม/ลดได้ภายหลัง)
ROLE_TEMPLATES: dict[str, dict] = {
    "TECHNICIAN": {
        "name": "ช่างซ่อม",
        "description": "ดูงานที่ได้รับ อัปเดตสถานะ ติ๊กอาการ และแนบรูป (ไม่เห็นราคา ลบงานไม่ได้)",
        "permissions": [("repairs", "view"), ("repairs", "edit"), ("devices", "view"), ("customers", "view"),
                        ("master_data", "view")],
    },
    "RECEPTION": {
        "name": "คนรับเครื่อง",
        "description": "รับเครื่องเข้า เพิ่มลูกค้าและเครื่อง ดูความคืบหน้างาน (ไม่เห็นราคา ลบงานไม่ได้)",
        "permissions": [k for k in _STAFF_PERMS if k != ("repairs", "delete")
                        and k not in (("master_data", "create"), ("master_data", "edit"))],
    },
    "QC": {
        "name": "ผู้ตรวจงาน (QC)",
        "description": "รับเครื่อง ตรวจสภาพ ติ๊กอาการ ปิดงาน และลบงานที่รับผิดได้ (ไม่เห็นราคา)",
        "permissions": list(_STAFF_PERMS),
    },
    "ACCOUNTING": {
        "name": "บัญชี / การเงิน",
        "description": "ดูงานและราคา พิมพ์ใบสรุป ส่งออกไฟล์ (แก้ไขงานไม่ได้)",
        "permissions": [("repairs", "view"), ("repairs", "view_price"), ("repairs", "export"), ("customers", "view"),
                        ("customers", "export"), ("devices", "view"), ("price_list", "view"), ("wages", "view"), ("reports", "view"),
                        ("reports", "export")],
    },
    "MANAGER": {
        "name": "ผู้จัดการ",
        "description": "ทำได้ทุกอย่างเกี่ยวกับงานซ่อม ลูกค้า และราคา (จัดการบัญชีผู้ใช้และตั้งค่าระบบไม่ได้)",
        "permissions": [k for k in _ALL if k[0] not in ("users", "roles", "settings", "audit")],
    },
    "VIEWER": {
        "name": "ดูอย่างเดียว",
        "description": "ดูงานซ่อม ลูกค้า และเครื่องได้ แต่แก้ไขอะไรไม่ได้ (ไม่เห็นราคา)",
        "permissions": [("repairs", "view"), ("customers", "view"), ("devices", "view")],
    },
}


def all_permission_keys() -> list[tuple[str, str]]:
    return list(_ALL)


def describe(module: str, action: str) -> str:
    label = MODULES.get(module, (module, []))[0]
    return f"{ACTION_LABELS.get(action, action)} {label}"
