"""User management service — กฎทางธุรกิจทั้งหมดอยู่ที่นี่ (route แค่รับ/ส่งข้อมูล)"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import DuplicateError, NotFound, PermissionDenied, ValidationError
from app.core.passwords import hash_password, validate_password_policy
from app.core.permissions_catalog import SUPER_ADMIN
from app.core.rbac import is_super_admin
from app.core.timeutil import utcnow
from app.extensions import db
from app.modules.rbac.models import Role
from app.modules.users import repository as repo
from app.modules.users.models import User

AUDIT_FIELDS = ["username", "email", "full_name", "phone", "role_id", "is_active", "must_change_password"]
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")
PHONE_RE = re.compile(r"^[0-9+\-\s]{6,20}$")


@dataclass
class UserData:
    full_name: str
    role_id: int
    email: str | None = None
    phone: str | None = None
    username: str | None = None  # ใช้ตอนสร้างเท่านั้น (username แก้ไม่ได้)


def _clean(data: UserData) -> UserData:
    data.full_name = (data.full_name or "").strip()
    data.email = (data.email or "").strip().lower() or None
    data.phone = (data.phone or "").strip() or None
    if data.username is not None:
        data.username = data.username.strip().lower()
    if not data.full_name:
        raise ValidationError("กรุณากรอกชื่อ-นามสกุล", field="full_name")
    if data.phone and not PHONE_RE.match(data.phone):
        raise ValidationError("รูปแบบเบอร์โทรศัพท์ไม่ถูกต้อง", field="phone")
    return data


def _get_role(role_id: int) -> Role:
    role = db.session.get(Role, role_id)
    if role is None or not role.is_active:
        raise ValidationError("กรุณาเลือกบทบาทที่ใช้งานอยู่", field="role_id")
    return role


def _assert_can_manage(actor: User, target: User | None = None, role: Role | None = None) -> None:
    """เฉพาะ SUPER_ADMIN เท่านั้นที่จัดการผู้ใช้ SUPER_ADMIN หรือมอบ role SUPER_ADMIN ได้"""
    if is_super_admin(actor):
        return
    if target is not None and target.role.code == SUPER_ADMIN:
        raise PermissionDenied("เฉพาะผู้ดูแลระบบสูงสุดเท่านั้นที่จัดการบัญชีนี้ได้")
    if role is not None and role.code == SUPER_ADMIN:
        raise PermissionDenied("เฉพาะผู้ดูแลระบบสูงสุดเท่านั้นที่มอบบทบาทนี้ได้", field="role_id")


def _lock_super_admin_count(exclude_user_id: int) -> int:
    """นับ SUPER_ADMIN ที่ยัง active (ล็อกแถวไว้ กันสองคนลดสิทธิ์กันเองพร้อมกัน)"""
    ids = db.session.execute(
        select(User.id)
        .join(Role, Role.id == User.role_id)
        .where(Role.code == SUPER_ADMIN, User.is_active.is_(True), User.id != exclude_user_id)
        .with_for_update()
    ).scalars().all()
    return len(ids)


def _check_duplicates(username: str | None, email: str | None, exclude_id: int | None = None) -> None:
    if username:
        found = repo.get_by_username(username)
        if found and found.id != exclude_id:
            raise DuplicateError("ชื่อผู้ใช้นี้มีอยู่แล้ว", field="username")
    if email:
        found = repo.get_by_email(email)
        if found and found.id != exclude_id:
            raise DuplicateError("อีเมลนี้ถูกใช้แล้ว", field="email")


def _get_locked(user_id: int, *, allow_deleted: bool = False) -> User:
    user = repo.get_for_update(user_id)
    if user is None:
        raise NotFound("ไม่พบผู้ใช้")
    if user.deleted_at is not None and not allow_deleted:
        raise ValidationError("บัญชีนี้ถูกลบแล้ว แก้ไขไม่ได้")
    return user


def create_user(data: UserData, password: str, actor: User) -> User:
    data = _clean(data)
    if not data.username or not USERNAME_RE.match(data.username):
        raise ValidationError(
            "ชื่อผู้ใช้ต้องยาว 3-50 ตัว ใช้ได้เฉพาะ a-z, 0-9, จุด, ขีดกลาง, ขีดล่าง", field="username"
        )
    role = _get_role(data.role_id)
    _assert_can_manage(actor, role=role)
    validate_password_policy(password, username=data.username)
    _check_duplicates(data.username, data.email)

    try:
        with transaction():
            user = User(
                username=data.username,
                email=data.email,
                full_name=data.full_name,
                phone=data.phone,
                role_id=role.id,
                password_hash=hash_password(password),
                is_active=True,
                must_change_password=True,
                created_by_id=actor.id,
                updated_by_id=actor.id,
            )
            db.session.add(user)
            db.session.flush()
            audit.log(AuditAction.CREATE, "user", user.id, after=audit.snapshot(user, AUDIT_FIELDS),
                      summary=f"สร้างผู้ใช้ {user.username}", only_changes=False)
    except IntegrityError as e:  # กันกรณีสร้างพร้อมกัน (unique constraint ใน DB)
        raise DuplicateError("ชื่อผู้ใช้หรืออีเมลนี้มีอยู่แล้ว", field="username") from e
    return user


def update_user(user_id: int, data: UserData, actor: User) -> User:
    data = _clean(data)
    try:
        with transaction():
            user = _get_locked(user_id)
            role = _get_role(data.role_id)
            _assert_can_manage(actor, target=user, role=role)
            _check_duplicates(None, data.email, exclude_id=user.id)

            role_changed = role.id != user.role_id
            if role_changed and user.id == actor.id:
                raise PermissionDenied("ไม่สามารถเปลี่ยนบทบาทของตัวเองได้", field="role_id")
            if role_changed and user.role.code == SUPER_ADMIN and user.is_active and _lock_super_admin_count(user.id) == 0:
                raise ValidationError("ต้องมีผู้ดูแลระบบสูงสุดที่ใช้งานอยู่อย่างน้อย 1 คน", field="role_id")

            before = audit.snapshot(user, AUDIT_FIELDS)
            user.full_name = data.full_name
            user.email = data.email
            user.phone = data.phone
            user.role_id = role.id
            user.updated_by_id = actor.id
            if role_changed:
                user.session_version += 1  # บังคับ login ใหม่ด้วยสิทธิ์ใหม่
            db.session.flush()
            audit.log(AuditAction.UPDATE, "user", user.id, before=before, after=audit.snapshot(user, AUDIT_FIELDS),
                      summary=f"แก้ไขผู้ใช้ {user.username}")
    except IntegrityError as e:
        raise DuplicateError("อีเมลนี้ถูกใช้แล้ว", field="email") from e
    return user


def set_active(user_id: int, active: bool, actor: User) -> User:
    with transaction():
        user = _get_locked(user_id)
        _assert_can_manage(actor, target=user)
        if user.is_active == active:
            return user
        if not active:
            if user.id == actor.id:
                raise PermissionDenied("ไม่สามารถปิดการใช้งานบัญชีของตัวเองได้")
            if user.role.code == SUPER_ADMIN and _lock_super_admin_count(user.id) == 0:
                raise ValidationError("ต้องมีผู้ดูแลระบบสูงสุดที่ใช้งานอยู่อย่างน้อย 1 คน")
            user.session_version += 1  # ตัด session ที่ค้างอยู่
        user.is_active = active
        user.updated_by_id = actor.id
        audit.log(AuditAction.ACTIVATE if active else AuditAction.DEACTIVATE, "user", user.id,
                  before={"is_active": not active}, after={"is_active": active},
                  summary=f"{'เปิด' if active else 'ปิด'}การใช้งาน {user.username}")
    return user


def reset_password(user_id: int, new_password: str, actor: User, force_change: bool = True) -> User:
    with transaction():
        user = _get_locked(user_id)
        _assert_can_manage(actor, target=user)
        if user.id == actor.id:
            raise PermissionDenied("กรุณาเปลี่ยนรหัสผ่านของตัวเองที่เมนู 'เปลี่ยนรหัสผ่าน'")
        validate_password_policy(new_password, username=user.username)
        user.password_hash = hash_password(new_password)
        user.must_change_password = force_change
        user.failed_login_count = 0
        user.locked_until = None
        user.session_version += 1
        user.updated_by_id = actor.id
        audit.log(AuditAction.PASSWORD_RESET, "user", user.id, summary=f"รีเซ็ตรหัสผ่าน {user.username}",
                  only_changes=False)
    return user


def unlock(user_id: int, actor: User) -> User:
    with transaction():
        user = _get_locked(user_id)
        _assert_can_manage(actor, target=user)
        before = {"locked_until": user.locked_until, "failed_login_count": user.failed_login_count}
        user.locked_until = None
        user.failed_login_count = 0
        user.updated_by_id = actor.id
        audit.log(AuditAction.UNLOCK, "user", user.id, before=before,
                  after={"locked_until": None, "failed_login_count": 0}, summary=f"ปลดล็อก {user.username}")
    return user


DELETED_MARK = "__deleted_"


def _reference_count(user_id: int) -> int:
    """นับแถวในทุกตารางที่มี FK ชี้มาที่ users.id (ไม่นับแถวของผู้ใช้คนนี้เอง)"""
    users_id = User.__table__.c.id
    total = 0
    for table in db.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if fk.column is not users_id:
                continue
            stmt = select(func.count()).select_from(table).where(fk.parent == user_id)
            if table is User.__table__:
                stmt = stmt.where(users_id != user_id)
            total += db.session.execute(stmt).scalar_one()
    return total


def _released_username(username: str, user_id: int) -> str:
    """ชื่อใหม่ที่ไม่ชนใคร เช่น adminkaew__deleted_12 (ยาวไม่เกิน 50 ตัว)"""
    n = 0
    while True:
        suffix = f"{DELETED_MARK}{user_id}" + (f"_{n}" if n else "")
        candidate = username[: 50 - len(suffix)] + suffix
        found = repo.get_by_username(candidate)
        if found is None or found.id == user_id:
            return candidate
        n += 1


def delete_user(user_id: int, actor: User) -> tuple[str, bool]:
    """ลบบัญชีผู้ใช้ (เฉพาะ SUPER_ADMIN) — คืน (ชื่อผู้ใช้เดิม, ลบแถวจริงหรือไม่)

    - ไม่มีข้อมูลใดอ้างอิง → ลบแถวจริง
    - มีประวัติอ้างอิง (audit / หมายเหตุ / งานซ่อม ฯลฯ ซึ่งแก้/ลบไม่ได้) → เก็บแถวไว้ แต่ปิดใช้งาน
      ปลดชื่อผู้ใช้และอีเมล ตัด session และซ่อนจากรายการ — ประวัติเดิมยังชี้ id เดิม และชื่อเดิมสร้างใหม่ได้
    """
    if not is_super_admin(actor):
        raise PermissionDenied("เฉพาะผู้ดูแลระบบสูงสุดเท่านั้นที่ลบผู้ใช้ได้")
    with transaction():
        user = _get_locked(user_id, allow_deleted=True)
        if user.deleted_at is not None:
            raise ValidationError("บัญชีนี้ถูกลบไปแล้ว")
        if user.id == actor.id:
            raise PermissionDenied("ไม่สามารถลบบัญชีของตัวเองได้")
        if user.role.code == SUPER_ADMIN and user.is_active and _lock_super_admin_count(user.id) == 0:
            raise ValidationError("ต้องมีผู้ดูแลระบบสูงสุดที่ใช้งานอยู่อย่างน้อย 1 คน")

        original = user.username
        before = audit.snapshot(user, AUDIT_FIELDS)
        hard = False
        if _reference_count(user.id) == 0:
            try:
                with db.session.begin_nested():
                    db.session.delete(user)
                    db.session.flush()
                hard = True
            except IntegrityError:  # FK จากตารางที่ไม่อยู่ใน metadata — ถอยไปปลดชื่อแทน
                user = _get_locked(user_id, allow_deleted=True)
        if not hard:
            user.username = _released_username(original, user.id)
            user.email = None
            user.is_active = False
            user.deleted_at = utcnow()
            user.session_version += 1  # ตัด session ที่ค้างอยู่
            user.updated_by_id = actor.id
            db.session.flush()
        audit.log(AuditAction.DELETE, "user", user_id, before=before,
                  after={"deleted": True, "mode": "hard" if hard else "released",
                         "username": None if hard else user.username},
                  summary=f"ลบผู้ใช้ {original}" + ("" if hard else " (เก็บประวัติไว้ ปลดชื่อผู้ใช้ให้สร้างใหม่ได้)"),
                  only_changes=False)
    return original, hard


def assignable_roles(actor: User) -> list[Role]:
    stmt = select(Role).where(Role.is_active.is_(True)).order_by(Role.id)
    roles = db.session.execute(stmt).scalars().all()
    if not is_super_admin(actor):
        roles = [r for r in roles if r.code != SUPER_ADMIN]
    return roles


def user_count() -> int:
    return db.session.execute(select(func.count(User.id))).scalar_one()
