"""Password hashing (Argon2id) และนโยบายรหัสผ่าน"""
from __future__ import annotations

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from flask import current_app

from app.core.exceptions import ValidationError


def _hasher() -> PasswordHasher:
    cfg = current_app.config
    return PasswordHasher(
        time_cost=cfg["ARGON2_TIME_COST"],
        memory_cost=cfg["ARGON2_MEMORY_COST"],
        parallelism=cfg["ARGON2_PARALLELISM"],
    )


def hash_password(password: str) -> str:
    return _hasher().hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher().verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher().check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


_DUMMY_HASH: str | None = None


def dummy_verify(password: str) -> None:
    """ใช้เมื่อไม่พบ username เพื่อให้เวลาตอบสนองใกล้เคียงกัน (กันการเดา username จากเวลา)"""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-for-timing")
    verify_password(_DUMMY_HASH, password)


def validate_password_policy(password: str, *, username: str | None = None) -> None:
    min_len = current_app.config["PASSWORD_MIN_LENGTH"]
    if len(password) < min_len:
        raise ValidationError(f"รหัสผ่านต้องมีอย่างน้อย {min_len} ตัวอักษร", field="password")
    if len(password) > 128:
        raise ValidationError("รหัสผ่านยาวเกินไป (สูงสุด 128 ตัวอักษร)", field="password")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValidationError("รหัสผ่านต้องมีทั้งตัวอักษรภาษาอังกฤษและตัวเลข", field="password")
    if username and username.lower() in password.lower():
        raise ValidationError("รหัสผ่านต้องไม่มีชื่อผู้ใช้อยู่ในนั้น", field="password")
