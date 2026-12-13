"""System settings — ค่าตั้งค่าที่แก้ได้จากหน้า Admin โดยไม่ต้องแก้โค้ด

เพิ่ม setting ใหม่: เพิ่มใน REGISTRY แล้วรัน `flask rbac sync`
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from flask import g, has_request_context
from sqlalchemy import select

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import ValidationError
from app.extensions import db
from app.modules.settings.models import SystemSetting


@dataclass(frozen=True)
class SettingDef:
    key: str
    label: str
    type: str  # str | text | int | decimal | bool
    default: Any
    group: str
    help: str = ""
    min: float | None = None
    max: float | None = None
    max_length: int = 255
    pattern: str | None = None


REGISTRY: dict[str, SettingDef] = {
    s.key: s
    for s in [
        SettingDef("company.name", "ชื่อร้าน / บริษัท", "str", "", "ข้อมูลกิจการ", max_length=150),
        SettingDef("company.address", "ที่อยู่", "text", "", "ข้อมูลกิจการ", max_length=500),
        SettingDef("company.phone", "เบอร์โทรศัพท์", "str", "", "ข้อมูลกิจการ", max_length=50),
        SettingDef("company.tax_id", "เลขประจำตัวผู้เสียภาษี", "str", "", "ข้อมูลกิจการ",
                   help="13 หลัก (เว้นว่างได้)", pattern=r"^(\d{13})?$"),
        SettingDef("tax.vat_rate", "อัตราภาษีมูลค่าเพิ่ม (%)", "decimal", "7.00", "ภาษี", min=0, max=100),
        SettingDef("tax.price_includes_vat", "ราคาที่กรอกรวม VAT แล้ว", "bool", False, "ภาษี"),
        SettingDef("repair.stale_days", "จำนวนวันที่ถือว่างานค้างนาน", "int", 7, "งานซ่อม", min=1, max=365),
    ]
}


def _coerce(defn: SettingDef, raw: Any) -> Any:
    if defn.type == "bool":
        return raw in (True, "1", "true", "on", "yes")
    text = "" if raw is None else str(raw).strip()
    if defn.type in ("str", "text"):
        if len(text) > defn.max_length:
            raise ValidationError(f"{defn.label}: ยาวเกิน {defn.max_length} ตัวอักษร", field=defn.key)
        if defn.pattern and not re.match(defn.pattern, text):
            raise ValidationError(f"{defn.label}: รูปแบบไม่ถูกต้อง", field=defn.key)
        return text
    if defn.type == "int":
        try:
            value = int(text)
        except ValueError:
            raise ValidationError(f"{defn.label}: ต้องเป็นตัวเลขจำนวนเต็ม", field=defn.key) from None
    elif defn.type == "decimal":
        try:
            value = Decimal(text)
        except InvalidOperation:
            raise ValidationError(f"{defn.label}: ต้องเป็นตัวเลข", field=defn.key) from None
    else:
        raise ValueError(f"unknown setting type {defn.type}")
    if defn.min is not None and value < defn.min:
        raise ValidationError(f"{defn.label}: ต้องไม่น้อยกว่า {defn.min:g}", field=defn.key)
    if defn.max is not None and value > defn.max:
        raise ValidationError(f"{defn.label}: ต้องไม่เกิน {defn.max:g}", field=defn.key)
    # decimal เก็บเป็น string ใน JSON เพื่อไม่ให้ความแม่นยำเพี้ยน
    return f"{value:.2f}" if defn.type == "decimal" else value


def _all_values() -> dict[str, Any]:
    if has_request_context() and "_settings_cache" in g:
        return g._settings_cache
    values = {s.key: s.value for s in db.session.execute(select(SystemSetting)).scalars()}
    if has_request_context():
        g._settings_cache = values
    return values


def get(key: str) -> Any:
    defn = REGISTRY[key]
    value = _all_values().get(key, defn.default)
    if defn.type == "decimal":
        return Decimal(str(value))
    return value


def grouped() -> dict[str, list[tuple[SettingDef, Any]]]:
    values = _all_values()
    groups: dict[str, list] = {}
    for defn in REGISTRY.values():
        groups.setdefault(defn.group, []).append((defn, values.get(defn.key, defn.default)))
    return groups


def update(raw_values: dict[str, Any], actor_id: int) -> int:
    """บันทึกเฉพาะ key ที่อยู่ใน REGISTRY คืนจำนวนรายการที่เปลี่ยน"""
    cleaned = {key: _coerce(defn, raw_values.get(key)) for key, defn in REGISTRY.items()}
    changed = 0
    with transaction():
        rows = {s.key: s for s in db.session.execute(select(SystemSetting).with_for_update()).scalars()}
        before, after = {}, {}
        for key, value in cleaned.items():
            row = rows.get(key)
            old = row.value if row else REGISTRY[key].default
            if old == value:
                continue
            if row is None:
                row = SystemSetting(key=key, description=REGISTRY[key].label)
                db.session.add(row)
            row.value = value
            row.updated_by_id = actor_id
            before[key], after[key] = old, value
            changed += 1
        if changed:
            audit.log(AuditAction.UPDATE, "system_settings", None, before=before, after=after,
                      summary=f"แก้ไขการตั้งค่า {changed} รายการ", actor_id=actor_id, only_changes=False)
    if has_request_context():
        g.pop("_settings_cache", None)
    return changed


def sync_defaults() -> int:
    added = 0
    with transaction():
        existing = set(db.session.execute(select(SystemSetting.key)).scalars())
        for key, defn in REGISTRY.items():
            if key not in existing:
                db.session.add(SystemSetting(key=key, value=defn.default, description=defn.label))
                added += 1
    return added
