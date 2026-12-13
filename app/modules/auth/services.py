"""Authentication service: ตรวจรหัสผ่าน, ล็อกบัญชี, บันทึก login log"""
from __future__ import annotations

from datetime import timedelta

from flask import current_app

from app.core import audit
from app.core.audit import AuditAction
from app.core.db import transaction
from app.core.exceptions import ValidationError
from app.core.passwords import (
    dummy_verify,
    hash_password,
    needs_rehash,
    validate_password_policy,
    verify_password,
)
from app.core.timeutil import utcnow
from app.extensions import db, login_manager
from app.modules.auth.models import LoginLog
from app.modules.users import repository as user_repo
from app.modules.users.models import User

GENERIC_LOGIN_ERROR = "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง หรือบัญชีถูกระงับการใช้งาน"


@login_manager.user_loader
def load_user(token: str) -> User | None:
    """session เก็บ "<id>:<session_version>" — ถ้า version ไม่ตรง (เปลี่ยนรหัส/ถูกปิดบัญชี) จะหลุดทันที"""
    try:
        user_id, version = (int(p) for p in token.split(":", 1))
    except (ValueError, AttributeError):
        return None
    user = db.session.get(User, user_id)
    if user is None or not user.is_active or user.session_version != version:
        return None
    return user


def normalize_username(username: str) -> str:
    return (username or "").strip().lower()


def _log_login(*, username: str, user: User | None, success: bool, reason: str | None, ip: str | None,
               ua: str | None, event: str = "LOGIN") -> None:
    db.session.add(
        LoginLog(
            user_id=user.id if user else None,
            username_attempted=username[:100],
            event=event,
            success=success,
            failure_reason=reason,
            ip_address=ip,
            user_agent=(ua or "")[:255],
        )
    )


def authenticate(username: str, password: str, *, ip: str | None, ua: str | None) -> User | None:
    """คืน User เมื่อ login สำเร็จ, คืน None เมื่อไม่สำเร็จ (ข้อความ error เป็นแบบกลาง ไม่บอกสาเหตุ)"""
    username = normalize_username(username)
    cfg = current_app.config
    now = utcnow()

    with transaction():
        user = user_repo.get_by_username(username) if username else None

        if user is None:
            dummy_verify(password or "")
            _log_login(username=username, user=None, success=False, reason="unknown_user", ip=ip, ua=ua)
            return None

        # ล็อกแถวเพื่อให้นับจำนวนครั้งที่ผิดได้ถูกต้องเมื่อมี request พร้อมกัน
        user = user_repo.get_for_update(user.id)

        if user.locked_until and user.locked_until > now:
            dummy_verify(password or "")
            _log_login(username=username, user=user, success=False, reason="locked", ip=ip, ua=ua)
            return None

        if not verify_password(user.password_hash, password or ""):
            user.failed_login_count += 1
            reason = "bad_password"
            if user.failed_login_count >= cfg["LOGIN_MAX_FAILED"]:
                user.locked_until = now + timedelta(minutes=cfg["LOGIN_LOCK_MINUTES"])
                user.failed_login_count = 0
                reason = "bad_password_locked"
            _log_login(username=username, user=user, success=False, reason=reason, ip=ip, ua=ua)
            return None

        if not user.is_active or (user.role is not None and not user.role.is_active):
            _log_login(username=username, user=user, success=False, reason="inactive", ip=ip, ua=ua)
            return None

        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        _log_login(username=username, user=user, success=True, reason=None, ip=ip, ua=ua)
        return user


def record_logout(user: User, *, ip: str | None, ua: str | None) -> None:
    with transaction():
        _log_login(username=user.username, user=user, success=True, reason=None, ip=ip, ua=ua, event="LOGOUT")


def change_own_password(user: User, current_password: str, new_password: str) -> User:
    if not verify_password(user.password_hash, current_password or ""):
        raise ValidationError("รหัสผ่านปัจจุบันไม่ถูกต้อง", field="current_password")
    if current_password == new_password:
        raise ValidationError("รหัสผ่านใหม่ต้องไม่ซ้ำกับรหัสผ่านเดิม", field="new_password")
    validate_password_policy(new_password, username=user.username)

    with transaction():
        locked = user_repo.get_for_update(user.id)
        locked.password_hash = hash_password(new_password)
        locked.must_change_password = False
        locked.session_version += 1  # ตัด session อื่นทั้งหมดของผู้ใช้นี้
        locked.updated_by_id = user.id
        audit.log(AuditAction.PASSWORD_CHANGE, "user", locked.id, summary=f"{locked.username} เปลี่ยนรหัสผ่าน",
                  only_changes=False)
    return locked
