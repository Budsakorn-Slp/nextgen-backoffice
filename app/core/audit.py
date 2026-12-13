"""Audit service — บันทึกว่าใครทำอะไร เมื่อไร ข้อมูลก่อน/หลังเป็นอย่างไร

ทุกการบันทึกอยู่ใน transaction เดียวกับการเปลี่ยนแปลงข้อมูลจริง
(ถ้าบันทึกข้อมูลไม่สำเร็จ audit ก็ไม่ถูกบันทึก และกลับกัน)
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from flask import g, has_request_context, request
from flask_login import current_user

from app.extensions import db

# ฟิลด์ที่ห้ามบันทึกลง audit log เด็ดขาด
SENSITIVE_FIELDS = {"password", "password_hash", "secret", "token", "api_key", "session_version"}


class AuditAction:
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    ACTIVATE = "ACTIVATE"
    DEACTIVATE = "DEACTIVATE"
    STATUS_CHANGE = "STATUS_CHANGE"
    PERMISSION_CHANGE = "PERMISSION_CHANGE"
    PASSWORD_RESET = "PASSWORD_RESET"
    PASSWORD_CHANGE = "PASSWORD_CHANGE"
    UNLOCK = "UNLOCK"
    IMPORT = "IMPORT"
    EXPORT = "EXPORT"


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (set, frozenset, tuple)):
        return sorted(_jsonable(v) for v in value)
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def _clean(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if data is None:
        return None
    return {k: _jsonable(v) for k, v in data.items() if k not in SENSITIVE_FIELDS}


def diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """คืนเฉพาะฟิลด์ที่เปลี่ยน (before, after)"""
    keys = set(before) | set(after)
    changed = {k for k in keys if _jsonable(before.get(k)) != _jsonable(after.get(k))}
    return ({k: before.get(k) for k in changed}, {k: after.get(k) for k in changed})


def snapshot(obj: Any, fields: list[str]) -> dict[str, Any]:
    return {f: getattr(obj, f) for f in fields}


def log(
    action: str,
    entity_type: str,
    entity_id: Any = None,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    summary: str | None = None,
    actor_id: int | None = None,
    only_changes: bool = True,
) -> None:
    """เพิ่ม audit record เข้า session (commit พร้อม transaction ของผู้เรียก)"""
    from app.modules.audit.models import AuditLog

    if only_changes and before is not None and after is not None:
        before, after = diff(before, after)
        if not before and not after:
            return  # ไม่มีอะไรเปลี่ยน

    if actor_id is None and has_request_context() and current_user.is_authenticated:
        actor_id = current_user.id

    ip = ua = req_id = None
    if has_request_context():
        ip = request.remote_addr
        ua = (request.user_agent.string or "")[:255]
        req_id = g.get("request_id")

    db.session.add(
        AuditLog(
            actor_user_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            summary=(summary or "")[:255] or None,
            before_data=_clean(before),
            after_data=_clean(after),
            ip_address=ip,
            user_agent=ua,
            request_id=req_id,
        )
    )
