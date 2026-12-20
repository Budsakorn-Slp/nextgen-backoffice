"""Role & permission service"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import DuplicateError, NotFound, PermissionDenied, ValidationError
from app.core.permissions_catalog import (
    ACTION_ORDER,
    ACTION_LABELS,
    DEFAULT_ROLES,
    MODULES,
    ROLE_TEMPLATES,
    SUPER_ADMIN,
    all_permission_keys,
    describe,
)
from app.core.rbac import invalidate_cache, is_super_admin
from app.extensions import db
from app.modules.rbac.models import Permission, Role, RolePermission
from app.modules.users.models import User

ROLE_AUDIT_FIELDS = ["code", "name", "description", "is_active"]


@dataclass
class RoleData:
    name: str
    description: str | None = None
    is_active: bool = True
    code: str | None = None  # รหัสแม่แบบที่เลือก (ใช้ตอนสร้างเท่านั้น) ว่าง/ซ้ำ = ระบบเรียงเลขให้
    template: str | None = None  # แม่แบบสิทธิ์เริ่มต้น (ROLE_TEMPLATES) ใช้ตอนสร้างเท่านั้น


# ---------- queries ----------

def list_roles_with_counts() -> list[tuple[Role, int]]:
    counts = dict(
        db.session.execute(
            select(User.role_id, func.count(User.id)).where(User.is_active.is_(True)).group_by(User.role_id)
        ).all()
    )
    roles = db.session.execute(select(Role).order_by(Role.id)).scalars().all()
    return [(r, counts.get(r.id, 0)) for r in roles]


def get_role(role_id: int) -> Role:
    role = db.session.get(Role, role_id)
    if role is None:
        raise NotFound("ไม่พบบทบาท")
    return role


def role_permission_keys(role: Role) -> set[str]:
    return {f"{rp.permission.module}:{rp.permission.action}" for rp in role.role_permissions}


def templates() -> list[dict]:
    """แม่แบบบทบาทสำหรับ dropdown: รหัส ชื่อ คำอธิบาย สิทธิ์ (key + คำอ่าน) และมีบทบาทรหัสนี้แล้วหรือยัง"""
    used = set(db.session.execute(select(Role.code).where(Role.code.in_(ROLE_TEMPLATES))).scalars())
    out = []
    for code, spec in ROLE_TEMPLATES.items():
        by_module: dict[str, list[str]] = {}
        for module, action in spec["permissions"]:
            by_module.setdefault(module, []).append(action)
        out.append({
            "code": code, "name": spec["name"], "description": spec["description"], "used": code in used,
            "keys": [f"{m}:{a}" for m, a in spec["permissions"]],
            "summary": [(MODULES[m][0], [ACTION_LABELS[a] for a in ACTION_ORDER if a in actions])
                        for m, (_, _known) in MODULES.items() if (actions := by_module.get(m))],
        })
    return out


def permission_matrix() -> list[dict]:
    """โครงสำหรับแสดงตาราง: [{module, label, actions: [action|None ...]}]"""
    existing = {(p.module, p.action) for p in db.session.execute(select(Permission)).scalars()}
    rows = []
    for module, (label, actions) in MODULES.items():
        rows.append({
            "module": module,
            "label": label,
            "actions": [a if a in actions and (module, a) in existing else None for a in ACTION_ORDER],
        })
    return rows


# ---------- guards ----------

def _assert_can_edit(role: Role, actor: User) -> None:
    if role.code == SUPER_ADMIN and not is_super_admin(actor):
        raise PermissionDenied("เฉพาะผู้ดูแลระบบสูงสุดเท่านั้นที่แก้ไขบทบาทนี้ได้")
    if role.id == actor.role_id and not is_super_admin(actor):
        # กันการเพิ่มสิทธิ์ให้ตัวเอง
        raise PermissionDenied("ไม่สามารถแก้ไขบทบาทที่ตัวเองใช้อยู่ได้")


# ---------- commands ----------

def _new_code(wanted: str | None) -> str:
    """รหัสภายในของบทบาท: ใช้รหัสแม่แบบถ้ายังว่าง ไม่งั้นเรียงเลข ROLE01, ROLE02, …"""
    used = set(db.session.execute(select(Role.code)).scalars())
    if wanted and wanted not in used:
        return wanted
    numbers = [int(m.group(1)) for c in used if (m := re.fullmatch(r"ROLE(\d+)", c))]
    return f"ROLE{max(numbers, default=0) + 1:02d}"


def create_role(data: RoleData, actor: User) -> Role:
    """เพิ่มบทบาทด้วยชื่อตำแหน่งอย่างเดียว — รหัสระบบตั้งให้ (data.code = รหัสแม่แบบที่เลือก)"""
    name = " ".join((data.name or "").split())
    if not name:
        raise ValidationError("กรุณากรอกชื่อตำแหน่ง", field="name")
    if (data.code and data.code not in ROLE_TEMPLATES) or (data.template and data.template not in ROLE_TEMPLATES):
        raise ValidationError("ไม่พบแม่แบบบทบาทที่เลือก", field="template")
    if db.session.execute(select(Role.id).where(Role.name == name)).first():
        raise DuplicateError("มีตำแหน่งชื่อนี้อยู่แล้ว", field="name")
    try:
        with transaction():
            role = Role(code=_new_code(data.code), name=name, description=(data.description or "").strip() or None,
                        is_active=True, is_system=False)
            db.session.add(role)
            db.session.flush()
            audit.log(AuditAction.CREATE, "role", role.id, after=audit.snapshot(role, ROLE_AUDIT_FIELDS),
                      summary=f"สร้างบทบาท {name}", only_changes=False, actor_id=actor.id)
            if data.template:
                _replace_permissions(role, {f"{m}:{a}" for m, a in ROLE_TEMPLATES[data.template]["permissions"]}, actor)
    except IntegrityError as e:  # เพิ่มพร้อมกันสองคน
        raise DuplicateError("มีคนเพิ่มบทบาทพร้อมกัน กรุณากดอีกครั้ง", field="name") from e
    return role


def update_role(role_id: int, data: RoleData, permission_keys: set[str] | None, actor: User) -> Role:
    """แก้ข้อมูลบทบาท และ (ถ้าส่งมา) ชุดสิทธิ์ทั้งหมดของบทบาท"""
    with transaction():
        role = db.session.execute(select(Role).where(Role.id == role_id).with_for_update()).scalar_one_or_none()
        if role is None:
            raise NotFound("ไม่พบบทบาท")
        _assert_can_edit(role, actor)

        name = (data.name or "").strip()
        if not name:
            raise ValidationError("กรุณากรอกชื่อบทบาท", field="name")
        if role.code == SUPER_ADMIN and not data.is_active:
            raise ValidationError("ไม่สามารถปิดการใช้งานบทบาทผู้ดูแลระบบสูงสุดได้", field="is_active")
        if role.is_active and not data.is_active:
            in_use = db.session.execute(
                select(func.count(User.id)).where(User.role_id == role.id, User.is_active.is_(True))
            ).scalar_one()
            if in_use:
                raise ValidationError(f"ยังมีผู้ใช้ {in_use} คนใช้บทบาทนี้อยู่ กรุณาย้ายผู้ใช้ก่อนปิดการใช้งาน",
                                      field="is_active")

        before = audit.snapshot(role, ROLE_AUDIT_FIELDS)
        role.name = name
        role.description = (data.description or "").strip() or None
        role.is_active = data.is_active
        db.session.flush()
        audit.log(AuditAction.UPDATE, "role", role.id, before=before, after=audit.snapshot(role, ROLE_AUDIT_FIELDS),
                  summary=f"แก้ไขบทบาท {role.code}", actor_id=actor.id)

        if permission_keys is not None and role.code != SUPER_ADMIN:
            _replace_permissions(role, permission_keys, actor)

    invalidate_cache()
    return role


def _replace_permissions(role: Role, permission_keys: set[str], actor: User) -> None:
    valid = {f"{m}:{a}" for m, a in all_permission_keys()}
    unknown = permission_keys - valid
    if unknown:
        raise ValidationError("พบสิทธิ์ที่ไม่รู้จัก: " + ", ".join(sorted(unknown)))

    perms = {f"{p.module}:{p.action}": p for p in db.session.execute(select(Permission)).scalars()}
    current = {f"{rp.permission.module}:{rp.permission.action}": rp for rp in role.role_permissions}

    added = permission_keys - set(current)
    removed = set(current) - permission_keys
    if not added and not removed:
        return

    for key in removed:
        role.role_permissions.remove(current[key])
    for key in added:
        if key not in perms:
            raise ValidationError(f"ยังไม่ได้ sync สิทธิ์ {key} (รัน flask rbac sync)")
        role.role_permissions.append(RolePermission(permission_id=perms[key].id, granted_by_id=actor.id))

    audit.log(
        AuditAction.PERMISSION_CHANGE, "role", role.id,
        before={"removed": sorted(removed)}, after={"added": sorted(added)},
        summary=f"แก้สิทธิ์บทบาท {role.code}: +{len(added)} / -{len(removed)}",
        only_changes=False, actor_id=actor.id,
    )


# ---------- seed ----------

def sync_catalog() -> dict[str, int]:
    """เพิ่ม permission/role เริ่มต้นที่ยังไม่มี (ไม่แก้สิทธิ์ของ role ที่มีอยู่แล้ว)"""
    stats = {"permissions_added": 0, "roles_added": 0}
    with transaction():
        existing = {(p.module, p.action): p for p in db.session.execute(select(Permission)).scalars()}
        new_keys: set[tuple[str, str]] = set()
        for order, (module, action) in enumerate(all_permission_keys()):
            if (module, action) not in existing:
                p = Permission(module=module, action=action, description=describe(module, action), sort_order=order)
                db.session.add(p)
                existing[(module, action)] = p
                new_keys.add((module, action))
                stats["permissions_added"] += 1
            else:
                existing[(module, action)].sort_order = order
        db.session.flush()

        for code, spec in DEFAULT_ROLES.items():
            role = db.session.execute(select(Role).where(Role.code == code)).scalar_one_or_none()
            if role is not None:
                # permission ที่เพิ่งเพิ่มเข้าระบบ → ให้ role ระบบที่ค่าเริ่มต้นมีสิทธิ์นี้ (สิทธิ์เดิมไม่แตะ)
                for key in spec["permissions"]:
                    if key in new_keys:
                        role.role_permissions.append(RolePermission(permission_id=existing[key].id))
                continue
            role = Role(code=code, name=spec["name"], description=spec["description"], is_system=True, is_active=True)
            for key in spec["permissions"]:
                role.role_permissions.append(RolePermission(permission_id=existing[key].id))
            db.session.add(role)
            stats["roles_added"] += 1
    return stats
